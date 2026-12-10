"""Схемы входа.

Ответ никогда не содержит password_hash - по той же причине, что и схемы
преподавателя (app/schemas/teacher.py): хэш в JSON утекает в логи прокси, кэш
браузера и скриншоты поддержки.
"""

from datetime import datetime

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    login: str = Field(min_length=1, max_length=100)
    # Верх - 128, а не 72: bcrypt обрезает пароль по 72 байту, и ограничение
    # ровно на 72 создавало бы иллюзию, что 73-й символ учитывается.
    password: str = Field(min_length=1, max_length=128)


class AuthTeacher(BaseModel):
    """Кто вошёл. Фронт использует id и ФИО, логин - для отображения."""

    id: int
    full_name: str
    login: str


class LoginResponse(BaseModel):
    token: str = Field(description="JWT; класть в Authorization: Bearer <token>")
    expires_at: datetime = Field(
        description="Момент истечения из claim exp - фронт может предупредить "
        "о выходе заранее, а не ловить 401 на первом же запросе после"
    )
    teacher: AuthTeacher


class MeResponse(BaseModel):
    """Проверка живости сессии: тот же преподаватель, что и в токене."""

    teacher: AuthTeacher
    expires_at: datetime | None = None
