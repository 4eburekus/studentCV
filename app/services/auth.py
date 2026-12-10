"""Вход преподавателя: проверка пароля и выдача токена.

Что здесь реально закрыто, а что нет - важно понимать, читая код:

- пароль проверяется по-настоящему (bcrypt, та же схема хэша, что в
  db/seeds.py и app/services/teachers.py);
- токен подписывается HS256 и проверяется по подписи и сроку - подделать его,
  зная только структуру, нельзя;
- НО в dev (AUTH_STUB_ENABLED=true) неразобранный токен всё равно принимается
  как «клиент представился» и резолвится в AUTH_STUB_LOGIN. Это нужно, чтобы
  125 существующих интеграционных тестов и CV-процесс (ходит с `Bearer dev`)
  не сломались одним включением проверки. Режим отключается переменной, и
  validate_settings() в dist не даёт приложению стартовать с заглушкой.

Смысл такой слоистости: код входа существует и работает уже сейчас, а
переход на «только JWT» - одна переменная окружения (AUTH_STUB_ENABLED=
false в compose.dist.yaml), а не переписывание эндпоинтов; вместе с ней
обязательна замена JWT_SECRET (см. validate_settings).
"""

from datetime import datetime, timedelta, timezone
from typing import Any

import bcrypt
import jwt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from db.models import Teacher


class InvalidCredentials(Exception):
    """Неверный логин или пароль.

    Единый текст для обоих случаев намеренно: различение «такого логина нет» и
    «неверный пароль» превращает эндпоинт входа в оракул для подбора учётных
    записей.
    """

    def __init__(self) -> None:
        super().__init__("incorrect login or password")


class TokenError(Exception):
    """Токен не прошёл проверку (подпись истёк или повреждён)."""


async def authenticate(session: AsyncSession, login: str, password: str) -> Teacher:
    """Найти преподавателя по логину и проверить пароль.

    Возвращает объект Teacher (id нужен для claim `sub`).

    Одно и то же исключение на «нет такого логина» и на «неверный пароль» -
    не лень, а требование: иначе эндпоинт становится оракулом существования
    учётных записей.
    """
    teacher = await session.scalar(select(Teacher).where(Teacher.login == login))
    if teacher is None or not verify_password(password, teacher.password_hash):
        raise InvalidCredentials()
    return teacher


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        # Хэш не в формате bcrypt (ручная правка строки в БД). Это не «неверный
        # пароль»: молча вернуть False означало бы, что преподаватель не может
        # войти и никто не знает почему.
        raise


def create_token(teacher_id: int, login: str) -> tuple[str, datetime]:
    """Подписанный токен и момент его истечения."""
    settings = get_settings()
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=settings.jwt_ttl_minutes)
    payload = {
        "sub": str(teacher_id),
        "login": login,
        "exp": expires_at,
        # iat нужен, чтобы отличить «токен просрочен» от «токен из будущего»
        # при разборе; сами мы его не проверяем.
        "iat": datetime.now(timezone.utc),
    }
    token = jwt.encode(payload, settings.jwt_secret, algorithm="HS256")
    # PyJWT >=2 возвращает str, старые версии - bytes. Приводим явно, иначе в
    # ответе появится "token": "b'eyJ...'", и фронт не разберёт его.
    if isinstance(token, bytes):  # pragma: no cover - зависит от версии
        token = token.decode("utf-8")
    return token, expires_at


def decode_token(token: str) -> dict[str, Any] | None:
    """Разобрать токен по подписи. None - если это не наш токен.

    Намеренно возвращает None, а не бросает: вызывающий код (зависимость
    авторизации) должен различать «это JWT от нас» и «это произвольная строка
    от клиента, живущего на заглушке».
    """
    settings = get_settings()
    try:
        return jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError:
        # ExpiredSignature, InvalidSignature, DecodeError и прочее - всё один
        # случай для вызывающего: токен не настоящий.
        return None


def looks_like_jwt(token: str) -> bool:
    """Похожа ли строка на JWT (три base64url-секции через точку).

    Нужна, чтобы различать два совершенно разных случая:

    - «клиент прислал НАШ токен, но он истёк или испорчен» - это отказ. Если
      в dev пропустить его дальше, запрос молча резолвится в AUTH_STUB_LOGIN,
      и преподаватель с двумя учётками увидит журнал чужого, считая своим;
    - «клиент прислал произвольную строку» (тесты шлют "smoke", CV-процесс -
      "dev") - это заглушка в том виде, в каком она задумана.

    Формат JWT проверяется структурно, а не подписью: подпись проверяет
    decode_token(), здесь мы лишь решаем, кто вообще претендует на неё.
    """
    parts = token.split(".")
    if len(parts) != 3:
        return False
    return all(p and all(c in _JWT_ALPHABET for c in p) for p in parts)


_JWT_ALPHABET = set(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
)


def token_expires_at(payload: dict[str, Any]) -> datetime | None:
    exp = payload.get("exp")
    if not isinstance(exp, (int, float)):
        return None
    return datetime.fromtimestamp(exp, tz=timezone.utc)
