"""Отчёт «пары × студенты» за период (GET /api/v1/attendance/report).

Эндпоинт появился из-за замера: /journal привязан к одной паре, поэтому
страница за семестр стоила бы 60+ запросов, а параллельность их не ускоряет
(uvicorn один, запросы сериализуются на БД; замерено - при concurrency=20
медленнее, чем последовательно).

Главное, что проверяют эти тесты, - решение от 19.11.2026: строки берутся из
ЖУРНАЛА, а не из текущего состава группы. Студент, переведённый после закрытия
пары, обязан остаться в старых парах, иначе сданная история исчезала бы из
отчёта при каждом переводе. Это дороже, чем «лишняя» строка в таблице.
"""

from datetime import date, datetime, time as dtime, timedelta, timezone

import httpx
import pytest

from test_api_flow import (  # noqa: F401 - фикстуры и хелперы переиспользуются
    captured_for,
    client,
    make_frame_key,
    make_student,
    unique_group,
    unique_suffix,
)


def first_discipline(client: httpx.Client) -> int:
    items = client.get("/api/v1/disciplines", params={"limit": 1}).json()["items"]
    assert items, "нет дисциплин - выполните python -m db.seeds"
    return items[0]["id"]


def make_pair_span(client: httpx.Client, discipline_id: int, group: str, days: int = 3) -> list[dict]:
    """Несколько пар одной группы на будущие дни - колонки отчёта.

    Даты в будущем обязательны: планировщик закрывает истёкшие пары, и его
    вмешательство сделало бы содержимое отчёта зависимым от времени запуска
    теста (та же причина, по которой make_lesson_group берёт «завтра»).
    """
    import asyncio

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
    from db.models import Lesson
    from db.session import DATABASE_URL

    start = date.today() + timedelta(days=30)

    async def create() -> list[tuple[int, date]]:
        engine = create_async_engine(DATABASE_URL, pool_size=1, max_overflow=0)
        try:
            async with async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)() as s:
                out = []
                for i in range(days):
                    lesson = Lesson(
                        discipline_id=discipline_id,
                        group_number=group,
                        lesson_date=start + timedelta(days=i),
                        start_time=dtime(8, 30),
                        end_time=dtime(10, 0),
                    )
                    s.add(lesson)
                    await s.flush()
                    out.append((lesson.id, lesson.lesson_date))
                await s.commit()
                return out
        finally:
            await engine.dispose()

    created = asyncio.run(create())
    return [{"id": i, "lesson_date": str(d), "start_time": "08:30", "end_time": "10:00"} for i, d in created]


def report(client: httpx.Client, group: str, date_from: str, date_to: str, **extra) -> httpx.Response:
    return client.get(
        "/api/v1/attendance/report",
        params={"group_number": group, "date_from": date_from, "date_to": date_to, **extra},
    )


# --- базовая форма -------------------------------------------------------------


def test_report_returns_matrix(client: httpx.Client) -> None:
    """Отчёт отдаёт колонки, строки и ячейки одним ответом.

    Проверяется структура, а не только 200: фронт строит таблицу по lessons
    (колонки) и rows[].cells (ячейки), и поломка формы ответа для него так же
    фатальна, как пустые данные.
    """
    group = unique_group()
    discipline_id = first_discipline(client)
    pairs = make_pair_span(client, discipline_id, group, days=3)
    student = make_student(client, group=group)

    # отметка в первой паре
    client.post(
        "/api/v1/attendance/events",
        json={
            "lesson_id": pairs[0]["id"],
            "student_id": student["id"],
            "captured_at": captured_for(pairs[0], 12),
            "frame_object_key": make_frame_key(pairs[0]["id"]),
        },
    )

    start = date.today() + timedelta(days=30)
    r = report(client, group, str(start), str(start + timedelta(days=5)))
    assert r.status_code == 200, r.text
    body = r.json()

    assert body["group_number"] == group
    assert body["total_lessons"] == 3, body["total_lessons"]
    assert [l["id"] for l in body["lessons"]] == [p["id"] for p in pairs], "колонки не по порядку"
    # имя дисциплины приходит (иначе колонку подписать нечем)
    assert body["lessons"][0]["discipline_name"], body["lessons"][0]

    assert body["total_students"] == 1, body["rows"]
    row = body["rows"][0]
    assert row["student_id"] == student["id"], row
    assert row["full_name"] == student["full_name"], row
    assert row["group_number"] == group, row

    cells = row["cells"]
    assert str(pairs[0]["id"]) in cells, cells
    assert cells[str(pairs[0]["id"])]["status"] == "LATE", cells
    assert cells[str(pairs[0]["id"])]["delay_minutes"] == 12, cells
    # пар без отметки в cells нет: пустая ячейка = отсутствие ключа, а не null
    assert str(pairs[1]["id"]) not in cells, cells


def test_report_lessons_sorted_by_date(client: httpx.Client) -> None:
    """Колонки упорядочены (дата, начало) - иначе таблица переставляется."""
    group = unique_group()
    pairs = make_pair_span(client, first_discipline(client), group, days=3)
    start = date.today() + timedelta(days=30)

    body = report(client, group, str(start), str(start + timedelta(days=5))).json()
    dates = [l["lesson_date"] for l in body["lessons"]]
    assert dates == sorted(dates), dates


# --- ГЛАВНОЕ: строки из журнала, а не из текущего состава ----------------------


def test_report_keeps_student_transferred_after_close(client: httpx.Client) -> None:
    """Переведённый в другую группу остаётся в отчёте прежней группы.

    Это и есть принятое решение (история целая). Альтернатива - фильтровать
    строки по текущему составу - молча стирала бы отметки о посещении при
    каждом переводе, и отчёт переставал бы быть документом.
    """
    group, other = unique_group(), unique_group()
    discipline_id = first_discipline(client)
    pairs = make_pair_span(client, discipline_id, group, days=1)
    student = make_student(client, group=group)

    start = date.today() + timedelta(days=30)
    closed = client.post(f"/api/v1/attendance/lessons/{pairs[0]['id']}/close")
    assert closed.status_code == 200, closed.text
    assert closed.json()["absent_created"] == 1, closed.json()

    # переводим в другую группу
    patched = client.patch(f"/api/v1/students/{student['id']}", json={"group_number": other})
    assert patched.status_code == 200, patched.text

    body = report(client, group, str(start), str(start + timedelta(days=2))).json()
    rows = {r["student_id"]: r for r in body["rows"]}
    assert student["id"] in rows, "переведённый студент исчез из отчёта прежней группы"
    assert rows[student["id"]]["group_number"] == other, rows[student["id"]]
    # и его ячейка на месте
    cell = rows[student["id"]]["cells"][str(pairs[0]["id"])]
    assert cell["status"] == "ABSENT", cell


def test_report_excludes_students_without_records(client: httpx.Client) -> None:
    """Студент без единой отметки в отчёте НЕ появляется.

    Обратная сторона того же решения: строки = журнал. Иначе список группы
    раздувал бы таблицу пустыми строками (на стенде с накопленными тестовыми
    студентами это 200+ пустых строк на 2 реальных отметки).
    """
    group = unique_group()
    pairs = make_pair_span(client, first_discipline(client), group, days=2)
    marked = make_student(client, group=group)
    make_student(client, group=group)  # этот не отметится никогда

    start = date.today() + timedelta(days=30)
    client.post(
        "/api/v1/attendance/events",
        json={
            "lesson_id": pairs[0]["id"],
            "student_id": marked["id"],
            "captured_at": captured_for(pairs[0], 5),
            "frame_object_key": make_frame_key(pairs[0]["id"]),
        },
    )

    body = report(client, group, str(start), str(start + timedelta(days=3))).json()
    assert body["total_students"] == 1, body["rows"]
    assert body["rows"][0]["student_id"] == marked["id"], body


# --- фильтры -------------------------------------------------------------------


def test_report_filter_by_discipline(client: httpx.Client) -> None:
    """discipline_id сужает колонки; без него - все пары группы за период."""
    group = unique_group()
    discipline_id = first_discipline(client)
    pairs = make_pair_span(client, discipline_id, group, days=2)
    start = date.today() + timedelta(days=30)
    end = str(start + timedelta(days=5))

    everything = report(client, group, str(start), end).json()
    assert everything["total_lessons"] == 2, everything

    filtered = report(client, group, str(start), end, discipline_id=discipline_id).json()
    assert filtered["total_lessons"] == 2, filtered

    foreign = report(client, group, str(start), end, discipline_id=10**9).json()
    assert foreign["total_lessons"] == 0 and foreign["rows"] == [], foreign


def test_report_period_boundaries(client: httpx.Client) -> None:
    """Границы периода включительно: без этого «неделя» теряла бы крайние дни."""
    group = unique_group()
    pairs = make_pair_span(client, first_discipline(client), group, days=3)
    start = date.today() + timedelta(days=30)

    # ровно первый день
    one = report(client, group, str(start), str(start)).json()
    assert [l["id"] for l in one["lessons"]] == [pairs[0]["id"]], one

    # ровно последний
    last = report(client, group, str(start + timedelta(days=2)), str(start + timedelta(days=2))).json()
    assert [l["id"] for l in last["lessons"]] == [pairs[2]["id"]], last


# --- отказы --------------------------------------------------------------------


def test_report_requires_group_and_dates(client: httpx.Client) -> None:
    """Все три параметра обязательны: без них запрос вернул бы матрицу на базу."""
    today = str(date.today())
    group = unique_group()

    # Пустая строка - это min_length, а НЕ «параметр отсутствует»; проверяем
    # отдельно, чтобы не принять одно за другое.
    empty = report(client, "", today, today)
    assert empty.status_code == 422, empty.text
    assert empty.json()["detail"][0]["type"] == "string_too_short", empty.json()

    # Собственно обязательность: type == missing, а не просто «422 на эту
    # группу». Иначе ассерт прошёл бы и при string_too_short, и проверка
    # «параметр требуется» превратилась бы в декорацию.
    r = client.get("/api/v1/attendance/report", params={"date_from": today, "date_to": today})
    assert r.status_code == 422, r.text
    missing = [e for e in r.json()["detail"] if e["loc"][-1] == "group_number"]
    assert missing and missing[0]["type"] == "missing", r.json()

    r = client.get("/api/v1/attendance/report", params={"group_number": group})
    assert r.status_code == 422, r.text
    types = {e["loc"][-1]: e["type"] for e in r.json()["detail"]}
    assert types.get("date_from") == "missing", r.json()
    assert types.get("date_to") == "missing", r.json()


def test_report_rejects_inverted_range(client: httpx.Client) -> None:
    today = date.today()
    r = report(client, unique_group(), str(today), str(today - timedelta(days=1)))
    assert r.status_code == 422, r.text
    assert "date_to" in str(r.json()["detail"]), r.text


def test_report_rejects_bad_group_format(client: httpx.Client) -> None:
    """Формат группы проверяется тем же валидатором, что и остальные входы.

    Здесь это ещё и защита от SQL-подобного мусора в параметре: без валидации
    запрос уходил бы в LIKE/равнение с произвольной строкой.
    """
    today = str(date.today())
    r = report(client, "любая строка", today, today)
    assert r.status_code == 422, r.text


def test_report_rejects_too_wide_period(client: httpx.Client) -> None:
    """Слишком широкое окно - 422 с числом, а не тихое усечение.

    Обязательность дат саму ширину не ограничивает: 2000..2099 валидно и
    вернуло бы матрицу на всю базу одним ответом. Молча обрезать выборку
    нельзя - фронт показал бы неполный отчёт как полный.
    """
    import asyncio

    from sqlalchemy import delete
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
    from db.models import Lesson
    from db.session import DATABASE_URL

    group = unique_group()
    discipline_id = first_discipline(client)
    start = date.today() + timedelta(days=60)

    async def create(count: int) -> None:
        engine = create_async_engine(DATABASE_URL, pool_size=1, max_overflow=0)
        try:
            async with async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)() as s:
                for i in range(count):
                    # start_time обязан различаться внутри дня: UNIQUE пары
                    # (discipline, group, date, start) иначе отвергает вставку,
                    # и тест падал бы на подготовке данных, а не на лимите.
                    s.add(
                        Lesson(
                            discipline_id=discipline_id,
                            group_number=group,
                            lesson_date=start + timedelta(days=i // 7),
                            start_time=dtime(8 + (i % 7), 30),
                            end_time=dtime(9 + (i % 7), 15),
                        )
                    )
                await s.commit()
        finally:
            await engine.dispose()

    async def drop() -> None:
        engine = create_async_engine(DATABASE_URL, pool_size=1, max_overflow=0)
        try:
            async with async_sessionmaker(engine, class_=AsyncSession)() as s:
                await s.execute(delete(Lesson).where(Lesson.group_number == group))
                await s.commit()
        finally:
            await engine.dispose()

    asyncio.run(create(205))
    try:
        r = report(client, group, str(start), str(start + timedelta(days=40)))
        assert r.status_code == 422, r.text
        detail = str(r.json()["detail"])
        assert "200" in detail, detail  # назван потолок, а не просто "ошибка"
    finally:
        asyncio.run(drop())


def test_report_empty_group_is_not_an_error(client: httpx.Client) -> None:
    """Нет пар - пустой отчёт, а не 404.

    Пустой период штатен (каникулы, ещё не заведённое расписание); 404 заставил
    бы фронт различать «нет данных» и «нет такой группы», не имея для второго
    отдельного сигнала.
    """
    today = str(date.today())
    body = report(client, unique_group(), today, today).json()
    assert body["lessons"] == [] and body["rows"] == [], body
    assert body["total_lessons"] == 0 and body["total_students"] == 0, body


def test_report_requires_auth(client: httpx.Client) -> None:
    """Как и остальные /api/v1: без заголовка - 401."""
    bare = httpx.Client(base_url=client.base_url, timeout=20)
    today = str(date.today())
    r = bare.get(
        "/api/v1/attendance/report",
        params={"group_number": unique_group(), "date_from": today, "date_to": today},
    )
    assert r.status_code == 401, r.text


# --- содержание ячейки ---------------------------------------------------------


def test_report_cell_carries_manual_edit_markers(client: httpx.Client) -> None:
    """В ячейке есть признаки ручной правки - иначе спорную отметку не найти.

    Отчёт и есть место, где такие отметки ищут; если признак теряется при
    агрегации, страница превращается в список цифр без объяснения причин.
    """
    group = unique_group()
    pairs = make_pair_span(client, first_discipline(client), group, days=1)
    student = make_student(client, group=group)
    start = date.today() + timedelta(days=30)

    event = client.post(
        "/api/v1/attendance/events",
        json={
            "lesson_id": pairs[0]["id"],
            "student_id": student["id"],
            "captured_at": captured_for(pairs[0], 15),
            "frame_object_key": make_frame_key(pairs[0]["id"]),
        },
    ).json()
    record_id = event["record"]["id"]

    client.patch(
        f"/api/v1/attendance/records/{record_id}",
        json={"status": "PRESENT", "entry_time": captured_for(pairs[0], 2)},
    )

    body = report(client, group, str(start), str(start + timedelta(days=1))).json()
    cell = body["rows"][0]["cells"][str(pairs[0]["id"])]
    assert cell["status"] == "PRESENT", cell
    assert cell["is_manually_edited"] is True, cell
    assert cell["edited_at"], cell
    # кадр снят вместе с правкой
    assert cell["frame_object_key"] is None, cell
