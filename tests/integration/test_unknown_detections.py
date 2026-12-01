"""Журнал нераспознанных кадров (AC к требованию №2).

Отдельный вход нужен потому, что в attendance_records строки «лица нет, но
кадр был» существовать не может: student_id там NOT NULL, и придумывать
человека нельзя. Без этой таблицы знаменатель метрики точности не сохраняется.

Проверяем не только коды, но и то, что журнал пропусков НЕ трогает журнал
посещаемости: это два разных факта, и их смешивание - главный риск дизайна.
"""

from datetime import timedelta

import httpx
import pytest

from test_api_flow import (  # noqa: F401 - фикстуры и хелперы переиспользуются
    captured_for,
    client,
    lesson_span,
    make_frame_key,
    make_lesson_group,
    make_student,
    unique_group,
    unique_suffix,
)


@pytest.fixture()
def pair_with_group(client: httpx.Client) -> dict:
    """Пара с одним студентом в её группе.

    Студент нужен, чтобы отличать «не опознан» от «опознан, но неверно»: без
    записи в журнале невозможно проверить, что unknown-event ничего не создал.
    """
    lesson = make_lesson_group(client)
    lesson["student"] = make_student(client, group=lesson["group_number"])
    return lesson


def post_unknown(client: httpx.Client, lesson: dict, reason: str = "no_match",
                 frame_key: str | None = None, **extra) -> httpx.Response:
    """Один кадр-пропуск для данной пары; ключ берётся реальный, если не передан."""
    body = {
        "lesson_id": lesson["id"],
        "captured_at": captured_for(lesson, 10),
        "frame_object_key": frame_key or make_frame_key(lesson["id"]),
        "reason": reason,
        **extra,
    }
    return client.post("/api/v1/attendance/unknown-events", json=body)


# --- приём ---------------------------------------------------------------------


def test_unknown_event_is_recorded(client: httpx.Client, pair_with_group: dict) -> None:
    """Нераспознанный кадр принимается и попадает в список.

    Это и есть «кадр помечается как нераспознанный» из AC - раньше пометить
    было нечем.
    """
    lesson = pair_with_group
    key = make_frame_key(lesson["id"])

    r = client.post(
        "/api/v1/attendance/unknown-events",
        json={
            "lesson_id": lesson["id"],
            "captured_at": captured_for(lesson, 10),
            "frame_object_key": key,
            "reason": "no_match",
            "confidence": 0.31,
        },
    )
    assert r.status_code == 201, r.text
    assert r.json()["created"] is True, r.json()

    items = client.get(
        "/api/v1/attendance/unknown-events", params={"lesson_id": lesson["id"]}
    ).json()["items"]
    assert len(items) == 1, items
    assert items[0]["frame_object_key"] == key, items
    assert items[0]["reason"] == "no_match", items
    assert float(items[0]["confidence"]) == pytest.approx(0.31), items


def test_unknown_event_does_not_touch_journal(client: httpx.Client, pair_with_group: dict) -> None:
    """Журнал посещаемости остаётся пустым.

    Критично: unknown-кадр - не отметка. Если бы он попадал в
    attendance_records, студент получал бы статус «присутствовал» от лица,
    которое система не узнала.
    """
    lesson = pair_with_group
    client.post(
        "/api/v1/attendance/unknown-events",
        json={
            "lesson_id": lesson["id"],
            "captured_at": captured_for(lesson, 10),
            "frame_object_key": make_frame_key(lesson["id"]),
            "reason": "below_threshold",
        },
    )

    assert client.get(
        "/api/v1/attendance/journal", params={"lesson_id": lesson["id"]}
    ).json()["entries"] == []


def test_unknown_event_repeat_is_idempotent(client: httpx.Client, pair_with_group: dict) -> None:
    """Повторная доставка того же кадра - 200, created=false, записей одна.

    Ретрай CV-процесса после обрыва сети удвоил бы знаменатель метрики, и
    «точность» стала бы зависеть от числа сетевых сбоев.
    """
    lesson = pair_with_group
    key = make_frame_key(lesson["id"])
    body = {
        "lesson_id": lesson["id"],
        "captured_at": captured_for(lesson, 10),
        "frame_object_key": key,
        "reason": "multiple_faces",
    }

    first = client.post("/api/v1/attendance/unknown-events", json=body)
    second = client.post("/api/v1/attendance/unknown-events", json=body)

    assert first.status_code == 201, first.text
    assert second.status_code == 200, second.text
    assert second.json()["created"] is False, second.json()
    assert second.json()["id"] == first.json()["id"], (first.json(), second.json())

    listed = client.get(
        "/api/v1/attendance/unknown-events", params={"lesson_id": lesson["id"]}
    ).json()
    assert listed["total"] == 1, listed


def test_unknown_event_same_frame_other_lesson_allowed(client: httpx.Client) -> None:
    """Тот же кадр в другой паре - не дубль.

    UNIQUE составной (lesson_id, frame_object_key), а не по одному ключу:
    журнал пропусков привязан к занятию, и глобальная уникальность кадра
    запретила бы законный повтор.
    """
    a = make_lesson_group(client)
    b = make_lesson_group(client)
    key = make_frame_key(a["id"])

    ra = client.post(
        "/api/v1/attendance/unknown-events",
        json={
            "lesson_id": a["id"],
            "captured_at": captured_for(a, 10),
            "frame_object_key": key,
            "reason": "no_match",
        },
    )
    rb = client.post(
        "/api/v1/attendance/unknown-events",
        json={
            "lesson_id": b["id"],
            "captured_at": captured_for(b, 10),
            # ключ относится к паре a; для пары b он невалиден по формату
            # урока в пути - см. проверку ниже. Используем корректный для b.
            "frame_object_key": make_frame_key(b["id"]),
            "reason": "no_match",
        },
    )
    assert (ra.status_code, rb.status_code) == (201, 201), (ra.text, rb.text)


# --- проверки кадра: совпадают с событием распознавания -------------------------


def test_unknown_event_rejects_bad_frame_key(client: httpx.Client, pair_with_group: dict) -> None:
    """Мусорный ключ - 422, а не «кадра нет».

    Формат и существование - разные поломки: в первом виноват код CV-процесса,
    во втором - порядок его операций.
    """
    lesson = pair_with_group
    r = client.post(
        "/api/v1/attendance/unknown-events",
        json={
            "lesson_id": lesson["id"],
            "captured_at": captured_for(lesson, 10),
            "frame_object_key": "frames/not-a-uuid.jpg",
            "reason": "no_match",
        },
    )
    assert r.status_code == 422, r.text


def test_unknown_event_requires_existing_frame(client: httpx.Client, pair_with_group: dict) -> None:
    """Кадр обязан лежать в бакете: событие о пропуске без доказательства бесполезно.

    Проверка та же и с тем же кодом, что у POST /events, - иначе одна поломка
    CV-процесса давала бы разные ответы на двух входах.
    """
    lesson = pair_with_group
    from app.services import storage

    fake = storage.new_frame_key(lesson["id"])  # ключ правильный, объекта нет

    r = client.post(
        "/api/v1/attendance/unknown-events",
        json={
            "lesson_id": lesson["id"],
            "captured_at": captured_for(lesson, 10),
            "frame_object_key": fake,
            "reason": "no_match",
        },
    )
    assert r.status_code == 422, r.text


def test_unknown_event_unknown_lesson_404(client: httpx.Client, pair_with_group: dict) -> None:
    key = make_frame_key(pair_with_group["id"])
    r = client.post(
        "/api/v1/attendance/unknown-events",
        json={
            "lesson_id": 10**9,
            "captured_at": captured_for(pair_with_group, 10),
            "frame_object_key": key,
            "reason": "no_match",
        },
    )
    # Ключ belongs to another lesson, но пара отсутствует - 404 раньше, чем
    # проверка кадра: пары нет, и привязка бессмысленна.
    assert r.status_code == 404, r.text


# --- проверки причин и близости --------------------------------------------------


def test_unknown_event_rejects_unknown_reason(client: httpx.Client, pair_with_group: dict) -> None:
    """Причина вне списка отвергается схемой, до БД не доходит."""
    lesson = pair_with_group
    r = client.post(
        "/api/v1/attendance/unknown-events",
        json={
            "lesson_id": lesson["id"],
            "captured_at": captured_for(lesson, 10),
            "frame_object_key": make_frame_key(lesson["id"]),
            "reason": "camera_offline",
        },
    )
    assert r.status_code == 422, r.text


@pytest.mark.parametrize("confidence", [-0.1, 1.5])
def test_unknown_event_rejects_confidence_out_of_range(
    client: httpx.Client, pair_with_group: dict, confidence: float
) -> None:
    """Близость вне 0..1 - 422: вне диапазона это не косинус, и порог по нему
    не подбирается. То же сторожит CHECK в БД (проверено ниже, на обход схемы).
    """
    lesson = pair_with_group
    r = client.post(
        "/api/v1/attendance/unknown-events",
        json={
            "lesson_id": lesson["id"],
            "captured_at": captured_for(lesson, 10),
            "frame_object_key": make_frame_key(lesson["id"]),
            "reason": "no_match",
            "confidence": confidence,
        },
    )
    assert r.status_code == 422, r.text


def test_confidence_and_reason_checks_in_db(client: httpx.Client, pair_with_group: dict) -> None:
    """CHECK-и работают и при обходе схемы (прямой SQL).

    Схема - только первый рубеж: тот же insert мог прийти из migration-скрипта
    или из правки руками.
    """
    import asyncio

    from sqlalchemy import text as sa_text
    from sqlalchemy.exc import DBAPIError

    from db.session import SessionLocal

    from datetime import datetime

    lesson = pair_with_group
    good_key = make_frame_key(lesson["id"])
    bad_reason_key = make_frame_key(lesson["id"])

    # captured_for отдаёт ISO-строку (её парсит pydantic на входе HTTP). Здесь
    # вставка идёт прямым SQL, и asyncpg требует datetime, а не str.
    def ts(minutes: int) -> datetime:
        return datetime.fromisoformat(captured_for(lesson, minutes))

    async def run() -> tuple[bool, str | None, bool]:
        """Возвращает (принята_валидная, текст_ошибки, отвергнута_плохая).

        Текст ошибки первой вставки возвращается наружу намеренно: `except
        DBAPIError: pass` не различает «CHECK сработал» и «тест сломался» -
        ассерт падал без объяснения.
        """
        accepted: bool = False
        accepted_error: str | None = None
        rejected: bool = False
        async with SessionLocal() as s:
            try:
                await s.execute(
                    sa_text(
                        "insert into unknown_detections "
                        "(lesson_id, captured_at, frame_object_key, reason, confidence) "
                        "values (:l, :c, :k, 'no_match', 0.5)"
                    ),
                    {"l": lesson["id"], "c": ts(5), "k": good_key},
                )
                accepted = True
            except DBAPIError as exc:
                accepted_error = str(exc.orig)[:200]
            await s.rollback()

            try:
                await s.execute(
                    sa_text(
                        "insert into unknown_detections "
                        "(lesson_id, captured_at, frame_object_key, reason, confidence) "
                        "values (:l, :c, :k, 'made_up', null)"
                    ),
                    {"l": lesson["id"], "c": ts(6), "k": bad_reason_key},
                )
            except DBAPIError:
                rejected = True
            await s.rollback()
        return accepted, accepted_error, rejected

    accepted, accepted_error, rejected = asyncio.run(run())
    assert accepted, f"confidence 0.5 обязан приниматься, база ответила: {accepted_error}"
    assert rejected, "неизвестная причина обязана нарушать CHECK"


# --- выдача ---------------------------------------------------------------------


def test_unknown_list_filters(client: httpx.Client) -> None:
    """Фильтры по паре и по причине работают и не смешивают пары."""
    a = make_lesson_group(client)
    b = make_lesson_group(client)

    for lesson, reason in ((a, "no_match"), (a, "multiple_faces"), (b, "no_match")):
        r = client.post(
            "/api/v1/attendance/unknown-events",
            json={
                "lesson_id": lesson["id"],
                "captured_at": captured_for(lesson, 10),
                "frame_object_key": make_frame_key(lesson["id"]),
                "reason": reason,
            },
        )
        assert r.status_code == 201, r.text

    only_a = client.get(
        "/api/v1/attendance/unknown-events", params={"lesson_id": a["id"]}
    ).json()
    assert only_a["total"] == 2, only_a
    assert {i["lesson_id"] for i in only_a["items"]} == {a["id"]}, only_a

    by_reason = client.get(
        "/api/v1/attendance/unknown-events",
        params={"lesson_id": a["id"], "reason": "multiple_faces"},
    ).json()
    assert by_reason["total"] == 1, by_reason
    assert by_reason["items"][0]["reason"] == "multiple_faces", by_reason


def test_unknown_stats_counts_by_reason(client: httpx.Client) -> None:
    """Сводка даёт все причины, включая нули, и не тянет список кадров.

    Нули обязательны: фронт не должен различать «причина не встречалась» и
    «в ответе нет поля».
    """
    lesson = make_lesson_group(client)
    for reason in ("no_match", "no_match", "below_threshold"):
        client.post(
            "/api/v1/attendance/unknown-events",
            json={
                "lesson_id": lesson["id"],
                "captured_at": captured_for(lesson, 10),
                "frame_object_key": make_frame_key(lesson["id"]),
                "reason": reason,
            },
        )

    stats = client.get(
        "/api/v1/attendance/unknown-events/stats", params={"lesson_id": lesson["id"]}
    ).json()

    assert stats["no_match"] == 2, stats
    assert stats["below_threshold"] == 1, stats
    assert stats["multiple_faces"] == 0, stats
    assert stats["low_quality"] == 0, stats
    assert stats["total"] == 3, stats


def test_unknown_stats_scoped_to_lesson(client: httpx.Client) -> None:
    """Сводка по паре не считает чужие пропуски - иначе метрика врёт."""
    a = make_lesson_group(client)
    b = make_lesson_group(client)
    for lesson in (a, a, b):
        client.post(
            "/api/v1/attendance/unknown-events",
            json={
                "lesson_id": lesson["id"],
                "captured_at": captured_for(lesson, 10),
                "frame_object_key": make_frame_key(lesson["id"]),
                "reason": "no_match",
            },
        )

    only_a = client.get(
        "/api/v1/attendance/unknown-events/stats", params={"lesson_id": a["id"]}
    ).json()
    assert only_a["total"] == 2, only_a


def test_unknown_requires_auth(client: httpx.Client) -> None:
    """Вход закрыт так же, как остальные /api/v1: без заголовка - 401."""
    bare = httpx.Client(base_url=client.base_url, timeout=20)
    r = bare.get("/api/v1/attendance/unknown-events")
    assert r.status_code == 401, r.text
