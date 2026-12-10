"""Общие зависимости FastAPI: БД, текущий преподаватель, пагинация.

Именно этот файл подключается к каждому роутеру как зависимость, поэтому
вход реализован (app/services/auth.py), а разграничение прав между
преподавателями - правка того же одного места.
"""

from dataclasses import dataclass

from fastapi import Depends, HTTPException, Query, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.services import auth as auth_service
from db.models import Teacher
from db.session import get_db


def get_session(db: AsyncSession = Depends(get_db)) -> AsyncSession:
    """Прозрачная обёртка над db.session.get_db.

    Нужна, чтобы эндпоинты зависели от app-слоя, а не импортировали db напрямую:
    тогда смена источника сессии (например, на транзакционный middleware)
    не трогает обработчики.
    """
    return db


# auto_error=False принципиально: встроенный режим HTTPBearer при пустом
# заголовке бросает 403 (проверено в этой же версии FastAPI), а нам нужен 401 -
# «не представился», а не «представился неправильно». Схема при этом всё равно
# регистрируется в OpenAPI, поэтому security появляется в контракте.
bearer_scheme = HTTPBearer(
    auto_error=False,
    scheme_name="BearerAuth",
    description=(
        "Authorization: Bearer <token>. Токен выдаёт POST /api/v1/auth/login "
        "(подпись HS256, срок жизни JWT_TTL_MINUTES). В dev дополнительно "
        "принимаются произвольные непустые строки (AUTH_STUB_ENABLED) и "
        "сервисный токен CV-процесса (CV_SERVICE_TOKEN); в dist остаётся "
        "только настоящий JWT. См. get_current_teacher."
    ),
)


async def _teacher_by_id(session: AsyncSession, teacher_id: int) -> Teacher:
    teacher = await session.get(Teacher, teacher_id)
    if teacher is None:
        # Удалён после выпуска токена. 401, а не 404: для клиента это значит
        # «войди заново», и фронт корректно сбросит сессию.
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Teacher from token no longer exists",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return teacher


async def _stub_teacher(session: AsyncSession, settings) -> Teacher:
    """Преподаватель из AUTH_STUB_LOGIN - общий финал для заглушки и CV-токена."""
    teacher = await session.scalar(
        select(Teacher).where(Teacher.login == settings.auth_stub_login)
    )
    if teacher is None:
        # Отдельная ошибка, а не 401: пропавший stub-логин - это поломка
        # окружения/сидов, а не неудачная попытка входа.
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=(
                f"Stub teacher '{settings.auth_stub_login}' not found. "
                "Run db.seeds or fix AUTH_STUB_LOGIN."
            ),
        )
    return teacher


async def get_current_teacher(
    session: AsyncSession = Depends(get_session),
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> Teacher:
    """Текущий преподаватель.

    Порядок разбора токена:

    1. Подписанный JWT от POST /auth/login -> преподаватель из claim `sub`.
       Настоящий вход: проверяются и подпись, и срок.
    2. Служебный токен CV-процесса (CV_SERVICE_TOKEN) -> AUTH_STUB_LOGIN. У
       нативного модуля нет учётной записи, и гонять его через пользовательский
       вход означало бы терять распознавание, когда токен истечёт.
    3. Строка ФОРМАТА JWT, но не прошедшая проверку -> 401 ВСЕГДА, даже с
       включённой заглушкой. Иначе истёкший токен молча резолвится в
       AUTH_STUB_LOGIN, и при двух преподавателях человек увидел бы чужой
       журнал, считая своим.
    4. AUTH_STUB_ENABLED=true и произвольная строка -> фиксированный
       преподаватель (прежнее поведение заглушки).

    Пункт 4 - причина, по которой 125 существующих тестов (они шлют "smoke")
    живут без правок. В dist AUTH_STUB_ENABLED=false, и остаётся путь 1-3.
    """
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="No Authorization header",
            headers={"WWW-Authenticate": "Bearer"},
        )

    settings = get_settings()
    token = credentials.credentials

    payload = auth_service.decode_token(token)
    if payload is not None:
        sub = payload.get("sub")
        try:
            return await _teacher_by_id(session, int(sub))
        except (TypeError, ValueError):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Token has no valid subject",
                headers={"WWW-Authenticate": "Bearer"},
            ) from None

    # Служебный токен CV-процесса резолвится в AUTH_STUB_LOGIN: у процесса нет
    # учётной записи, и это единственное, чем он может представиться.
    is_service_token = bool(settings.cv_service_token) and token == settings.cv_service_token
    if is_service_token:
        return await _stub_teacher(session, settings)

    if auth_service.looks_like_jwt(token):
        # Формат JWT, но подпись или срок не прошли. Отказываем ВСЕГДА, даже с
        # включённой заглушкой: иначе истёкший токен молча резолвится в
        # AUTH_STUB_LOGIN, и при двух преподавателях человек увидит чужой
        # журнал, считая его своим. Заглушка предназначена для произвольных
        # строк (тесты шлют "smoke"), а не для испорченных подписей.
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not settings.auth_stub_enabled:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return await _stub_teacher(session, settings)


@dataclass(frozen=True)
class Pagination:
    """Пагинация списков. limit ограничен сверху, чтобы не выгружали всю базу."""

    offset: int
    limit: int
    page: int


def pagination_params(
    page: int = Query(1, ge=1, description="Номер страницы, начиная с 1"),
    limit: int = Query(50, ge=1, le=500, description="Элементов на странице"),
) -> Pagination:
    """Стандартные параметры постраничной выдачи для всех списков."""
    return Pagination(offset=(page - 1) * limit, limit=limit, page=page)
