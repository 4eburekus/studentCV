"""Учётные записи преподавателей: хеширование и проверка пароля.

Пароль не хранится открытым текстом. Причина не в строгости, а в том, что вся
база лежит одним файлом data/attendance.db рядом с ФИО студентов: его копируют,
кладут на флешку, прикладывают к отчёту. Открытый пароль в таком файле достаётся
кому угодно, кто получил файл, — при этом он же у человека где-то ещё.

При этом никаких внешних зависимостей (bcrypt/argon2) не появляется: pbkdf2
берётся из hashlib, он же stdlib.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

ALGORITHM = "sha256"
ITERATIONS = 200_000
SALT_BYTES = 16
PREFIX = f"pbkdf2_{ALGORITHM}"

# Локальное приложение на кафедральной машине: жёсткие требования к длине только
# мешают, а пароль здесь держат от случайного просмотра, а не от атакующего с
# доступом к файлу базы (тому хватит и sqlite3).
MIN_PASSWORD = 4


def normalize_login(value: str) -> str:
    """Логин для записи и сравнения: без пробелов, в нижнем регистре.

    casefold, а не lower: для кириллицы в Python оба работают, но casefold
    корректнее складывает «ß» и подобные. SQL здесь не используется намеренно:
    в SQLite NOCASE/lower() кириллицу не складывают, поэтому сравнение ведём в
    Python, как и с номерами групп.
    """

    return " ".join(str(value or "").split()).casefold()


def hash_password(password: str) -> str:
    """Хеш в формате pbkdf2_sha256$итерации$соль$хеш.

    Соль в строке: проверки не требуют хранить её отдельно, а формат с
    алгоритмом и итерациями позволяет поднять стоимость позже, не ломая
    уже записанные хеши.
    """

    salt = secrets.token_hex(SALT_BYTES)
    digest = _derive(password, salt, ITERATIONS)

    return f"{PREFIX}${ITERATIONS}${salt}${digest}"


def _derive(password: str, salt: str, iterations: int) -> str:
    return hashlib.pbkdf2_hmac(
        ALGORITHM,
        str(password).encode("utf-8"),
        bytes.fromhex(salt),
        iterations,
    ).hex()


def verify_password(password: str, stored: str) -> bool:
    """Сверяет пароль с хешом. False при любом несоответствии формата."""

    if not stored or not password:
        return False

    try:
        prefix, iterations, salt, digest = stored.split("$")
    except ValueError:
        return False

    if prefix != PREFIX:
        return False

    # compare_digest, а не ==: сравнение по времени не должно зависеть от числа
    # совпавших символов.
    return hmac.compare_digest(_derive(password, salt, int(iterations)), digest)


def password_problem(password: str, confirmation: str = None) -> str | None:
    """Текст проблемы с паролем или None, если всё в порядке."""

    if not password:
        return "Введите пароль."

    if len(password) < MIN_PASSWORD:
        return f"Пароль короче {MIN_PASSWORD} символов."

    if confirmation is not None and password != confirmation:
        return "Пароли не совпадают."

    return None


def login_problem(login: str) -> str | None:
    """Текст проблемы с логином или None.

    Регистр не проверяем: normalize_login приводит его сам, и требовать от
    человека «печатай строчными» — значит портить вход без всякой пользы.
    """

    if not login or not login.strip():
        return "Введите логин."

    if len(login.split()) > 1:
        return "В логине не должно быть пробелов."

    return None
