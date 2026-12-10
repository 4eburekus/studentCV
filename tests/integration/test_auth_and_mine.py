"""Вход преподавателя и «мои» списки (требование №11, частичное закрытие).

Что проверяется и почему именно это:

- пароль проверяет сервер, а не фронтенд (раньше LoginPage сравнивал строку в
  JS, и пароль лежал в собранном бандле);
- ГЛАВНОЕ: истёкший или поддельный JWT отвергается даже при включённой
  заглушке. Иначе такой токен молча резолвится в AUTH_STUB_LOGIN, и при двух
  преподавателях человек видит чужой журнал, считая своим;
- /mine берут преподавателя из токена: подставить чужой teacher_id нельзя;
- отчёт отдаёт record_id, без которого правка ячейки из матрицы невозможна.

Пары создаются через POST /lessons - реальный API, а не прямая вставка в БД.
Тесты не зависят от сидов: каждый входит своим преподавателем.
"""

from datetime import date, datetime, timedelta, timezone

import httpx
import jwt as pyjwt
import pytest

from app.core.config import get_settings
from test_api_flow import (  # noqa: F401 - фикстуры переиспользуются
    client,
    make_student,
    unique_group,
    unique_suffix,
)

PASSWORD = "Secret123!"


@pytest.fixture()
def teacher_account(client: httpx.Client) -> dict:
    """Живой преподаватель с известным паролем."""
    login = f"auth.{unique_suffix()}"
    r = client.post(
        "/api/v1/teachers",
        json={"full_name": f"Тест Автор {unique_suffix()}", "login": login, "password": PASSWORD},
    )
    assert r.status_code == 201, r.text
    return {"id": r.json()["id"], "login": login, "password": PASSWORD}


def auth_client(client: httpx.Client, login: str, password: str) -> httpx.Client:
    """Клиент с настоящим токеном из POST /auth/login."""
    r = client.post("/api/v1/auth/login", json={"login": login, "password": password})
    assert r.status_code == 200, r.text
    return httpx.Client(
        base_url=client.base_url,
        headers={"Authorization": f"Bearer {r.json()['token']}"},
        timeout=20,
    )


def my_discipline(auth: httpx.Client, teacher_id: int) -> dict:
    """Дисциплина вошедшего преподавателя."""
    r = auth.post(
        "/api/v1/disciplines",
        json={"name": f"Моя {unique_suffix()}", "teacher_id": teacher_id},
    )
    assert r.status_code == 201, r.text
    return r.json()


def make_lesson(client: httpx.Client, discipline_id: int, day_offset: int = 1) -> dict:
    """Пара своей дисциплины на указанное число дней вперёд.

    Дата в будущем обязательна: планировщик закрывает истёкшие пары, и его
    вмешательство сделало бы содержимое журнала зависимым от времени запуска.
    """
    r = client.post(
        "/api/v1/lessons",
        json={
            "discipline_id": discipline_id,
            "group_number": unique_group(),
            "lesson_date": str(date.today() + timedelta(days=day_offset)),
            "start_time": "08:30",
            "end_time": "10:00",
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


# --- вход ----------------------------------------------------------------------


def test_login_returns_signed_token(client: httpx.Client, teacher_account: dict) -> None:
    r = client.post(
        "/api/v1/auth/login",
        json={"login": teacher_account["login"], "password": teacher_account["password"]},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"token", "expires_at", "teacher"}, body
    assert body["teacher"]["id"] == teacher_account["id"], body

    payload = pyjwt.decode(body["token"], get_settings().jwt_secret, algorithms=["HS256"])
    assert payload["sub"] == str(teacher_account["id"]), payload

    expires = datetime.fromisoformat(body["expires_at"].replace("Z", "+00:00"))
    assert expires > datetime.now(timezone.utc), body


def test_login_never_leaks_password_hash(client: httpx.Client, teacher_account: dict) -> None:
    r = client.post(
        "/api/v1/auth/login",
        json={"login": teacher_account["login"], "password": teacher_account["password"]},
    )
    assert "password_hash" not in r.text, r.text


def test_login_failure_is_one_indistinguishable_401(
    client: httpx.Client, teacher_account: dict
) -> None:
    """Неверный пароль и несуществующий логин дают ОДИНАКОВЫЙ ответ.

    Различие по коду или тексту превращает эндпоинт входа в оракул
    существования учётных записей.
    """
    wrong_password = client.post(
        "/api/v1/auth/login",
        json={"login": teacher_account["login"], "password": "WrongPass1!"},
    )
    no_such_user = client.post(
        "/api/v1/auth/login",
        json={"login": f"ghost.{unique_suffix()}", "password": PASSWORD},
    )
    assert wrong_password.status_code == no_such_user.status_code == 401
    assert wrong_password.json()["detail"] == no_such_user.json()["detail"]
    assert wrong_password.json()["detail"] == "incorrect login or password"


def test_login_rejects_empty_password(client: httpx.Client) -> None:
    """Пустой пароль отсекается схемой - до обращения к bcrypt."""
    assert client.post("/api/v1/auth/login", json={"login": "x", "password": ""}).status_code == 422


# --- проверка подписи: защита от подмены персоны -------------------------------


def test_expired_jwt_rejected_even_with_stub(client: httpx.Client, teacher_account: dict) -> None:
    """ИСТЁКШий JWT -> 401, несмотря на AUTH_STUB_ENABLED=true.

    Главный тест файла. Без различения «формат JWT» / «произвольная строка»
    истёкший токен упал бы в заглушку и резолвился в AUTH_STUB_LOGIN: при двух
    преподавателях человек увидел бы чужой журнал без единой ошибки.
    """
    expired = pyjwt.encode(
        {"sub": str(teacher_account["id"]),
         "exp": datetime.now(timezone.utc) - timedelta(hours=1)},
        get_settings().jwt_secret,
        algorithm="HS256",
    )
    r = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {expired}"})
    assert r.status_code == 401, r.text


def test_forged_jwt_rejected(client: httpx.Client, teacher_account: dict) -> None:
    """Токен, подписанный чужим секретом, не принимается даже в dev."""
    forged = pyjwt.encode(
        {"sub": str(teacher_account["id"]),
         "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
        "attacker-secret-not-ours-at-all",
        algorithm="HS256",
    )
    assert client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {forged}"}
    ).status_code == 401


def test_token_of_deleted_teacher_rejected(
    client: httpx.Client, teacher_account: dict
) -> None:
    """Удалили преподавателя - его токен перестаёт работать (401, не 500)."""
    auth = auth_client(client, teacher_account["login"], teacher_account["password"])
    assert auth.get("/api/v1/auth/me").status_code == 200

    assert client.delete(f"/api/v1/teachers/{teacher_account['id']}").status_code == 204
    assert auth.get("/api/v1/auth/me").status_code == 401


def test_arbitrary_stub_token_still_works(client: httpx.Client) -> None:
    """Произвольная непустая строка в dev проходит, как и раньше.

    Проверяется намеренно: 125 существующих тестов шлют "Bearer smoke",
    CV-процесс - "Bearer dev", и эта ветка не должна отвалиться при входе.

    Значение обязано быть НЕ формата JWT: трёхсекционник ушёл бы в отказ
    (см. test_expired_jwt_rejected_even_with_stub), и тест проверял бы другую
    ветку, чем заявляет.
    """
    for token in ("smoke", "not-a-jwt-at-all", "abc123"):
        r = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 200, (token, r.text)
        assert r.json()["teacher"]["login"] == get_settings().auth_stub_login, r.json()


def test_cv_service_token_resolves(client: httpx.Client) -> None:
    """Сервисный токен CV-процесса резолвится в AUTH_STUB_LOGIN."""
    r = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {get_settings().cv_service_token}"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["teacher"]["login"] == get_settings().auth_stub_login


def test_missing_header_is_401(client: httpx.Client) -> None:
    bare = httpx.Client(base_url=client.base_url, timeout=20)
    assert bare.get("/api/v1/auth/me").status_code == 401


# --- /mine ---------------------------------------------------------------------


def test_my_disciplines_are_cards_of_discipline_and_group(
    client: httpx.Client, teacher_account: dict
) -> None:
    """Карточка журнала = пара (дисциплина, группа).

    Одна дисциплина ведётся многими группами; список одних дисциплин оставил бы
    вопрос «журнал какой группы открыть» без ответа.
    """
    auth = auth_client(client, teacher_account["login"], teacher_account["password"])
    discipline = my_discipline(auth, teacher_account["id"])
    lesson = make_lesson(client, discipline["id"])

    body = auth.get("/api/v1/disciplines/mine").json()
    assert body["teacher_id"] == teacher_account["id"], body
    assert body["teacher_full_name"], body

    counts = {(c["discipline_id"], c["group_number"]): c["lessons"] for c in body["items"]}
    assert (discipline["id"], lesson["group_number"]) in counts, body["items"][:5]
    assert counts[(discipline["id"], lesson["group_number"])] == 1, counts


def test_my_disciplines_are_scoped_to_the_token(
    client: httpx.Client, teacher_account: dict
) -> None:
    """Чужие дисциплины через /mine недоступны, и teacher_id в query не помогает."""
    other = client.post(
        "/api/v1/teachers",
        json={"full_name": "Другой", "login": f"oth.{unique_suffix()}", "password": PASSWORD},
    ).json()
    other_disc = client.post(
        "/api/v1/disciplines", json={"name": f"Чужая {unique_suffix()}", "teacher_id": other["id"]}
    ).json()

    auth = auth_client(client, teacher_account["login"], teacher_account["password"])

    mine = auth.get("/api/v1/disciplines/mine").json()
    assert other_disc["id"] not in {c["discipline_id"] for c in mine["items"]}, mine

    # Неизвестный query-параметр игнорируется: ответ всё равно про того, в токене.
    forced = auth.get("/api/v1/disciplines/mine", params={"teacher_id": other["id"]}).json()
    assert forced["teacher_id"] == teacher_account["id"], forced


def test_my_lessons_only_own_pairs(client: httpx.Client, teacher_account: dict) -> None:
    """Чужая пара не попадает в /lessons/mine, даже если дисциплины похожи."""
    other = client.post(
        "/api/v1/teachers",
        json={"full_name": "Чужой", "login": f"ch.{unique_suffix()}", "password": PASSWORD},
    ).json()
    other_disc = client.post(
        "/api/v1/disciplines", json={"name": f"Чужая {unique_suffix()}", "teacher_id": other["id"]}
    ).json()
    other_lesson = make_lesson(client, other_disc["id"])

    auth = auth_client(client, teacher_account["login"], teacher_account["password"])
    my_lesson = make_lesson(client, my_discipline(auth, teacher_account["id"])["id"])

    today = date.today()
    week = auth.get(
        "/api/v1/lessons/mine",
        params={"date_from": str(today), "date_to": str(today + timedelta(days=30))},
    ).json()
    ids = {l["id"] for l in week["items"]}
    assert my_lesson["id"] in ids, sorted(ids)[:10]
    assert other_lesson["id"] not in ids, "чужая пара попала в /lessons/mine"


def test_my_lessons_date_range(client: httpx.Client, teacher_account: dict) -> None:
    """Диапазон включителен и не выдаёт пар вне него.

    Без date_from/date_to страница за неделю тянула бы всё и резала на клиенте,
    а при limit=500 на живой базе это уже не полная выборка.
    """
    auth = auth_client(client, teacher_account["login"], teacher_account["password"])
    disc = my_discipline(auth, teacher_account["id"])
    near = make_lesson(client, disc["id"], day_offset=1)
    far = make_lesson(client, disc["id"], day_offset=120)

    today = date.today()
    window = auth.get(
        "/api/v1/lessons/mine",
        params={"date_from": str(today), "date_to": str(today + timedelta(days=7))},
    ).json()
    ids = {l["id"] for l in window["items"]}
    assert near["id"] in ids and far["id"] not in ids, sorted(ids)[:10]
    dates = [l["lesson_date"] for l in window["items"]]
    assert all(str(today) <= d <= str(today + timedelta(days=7)) for d in dates), dates


def test_lessons_teacher_id_filter_matches_mine(
    client: httpx.Client, teacher_account: dict
) -> None:
    """/lessons?teacher_id= и /lessons/mine согласованы.

    Разойдутся - и админка увидит одно, а преподаватель другое.
    """
    auth = auth_client(client, teacher_account["login"], teacher_account["password"])
    make_lesson(client, my_discipline(auth, teacher_account["id"])["id"])

    today = date.today()
    params = {"date_from": str(today), "date_to": str(today + timedelta(days=365)), "limit": 500}
    mine = auth.get("/api/v1/lessons/mine", params=params).json()
    by_id = client.get(
        "/api/v1/lessons", params={**params, "teacher_id": teacher_account["id"]}
    ).json()
    assert mine["total"] == by_id["total"], (mine["total"], by_id["total"])
    assert {l["id"] for l in mine["items"]} == {l["id"] for l in by_id["items"]}


def test_lessons_unknown_teacher_id_is_empty(client: httpx.Client) -> None:
    body = client.get("/api/v1/lessons", params={"teacher_id": 10**9, "limit": 1}).json()
    assert body["total"] == 0, body


def test_mine_routes_are_not_swallowed_by_id_pattern(
    client: httpx.Client, teacher_account: dict
) -> None:
    """/mine обязан объявляться до /{id}, иначе «mine» уйдёт в int-параметр.

    Симптом - 422 на заведомо корректный запрос, и заметен он не сразу, потому
    что /{id} продолжает работать.
    """
    auth = auth_client(client, teacher_account["login"], teacher_account["password"])
    for path in ("/api/v1/disciplines/mine", "/api/v1/lessons/mine"):
        r = auth.get(path)
        assert r.status_code == 200, (path, r.text[:200])


# --- отчёт: record_id ----------------------------------------------------------


def test_report_cell_carries_record_id_for_patch(client: httpx.Client) -> None:
    """В ячейке отчёта есть record_id, и по нему проходит PATCH.

    Без поля страница не может отправить правку: PATCH принимает только id
    записи, а из lesson_id+student_id он не выводится.
    """
    from test_api_flow import first_lesson_any

    base = first_lesson_any(client)
    lesson = make_lesson(client, base["discipline_id"])
    student = make_student(client, group=lesson["group_number"])

    assert client.post(f"/api/v1/attendance/lessons/{lesson['id']}/close").status_code == 200

    body = client.get(
        "/api/v1/attendance/report",
        params={"group_number": lesson["group_number"],
                "date_from": lesson["lesson_date"], "date_to": lesson["lesson_date"]},
    ).json()
    cell = body["rows"][0]["cells"][str(lesson["id"])]
    assert "record_id" in cell, cell

    patched = client.patch(
        f"/api/v1/attendance/records/{cell['record_id']}",
        json={"status": "PRESENT", "entry_time": f"{lesson['lesson_date']}T08:40:00+00:00"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["record"]["is_manually_edited"] is True, patched.json()
