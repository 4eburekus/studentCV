"""Вход преподавателя.

Подключается к приложению ДО api_router (см. app/main.py), потому что сам
api_router закрыт зависимостью get_current_teacher - а логиниться нужно именно
без токена.

Здесь же /auth/me: фронт проверяет им живость сессии при загрузке. Без него
приложение не может понять, валиден ли сохранённый в localStorage токен, пока
не дёрнет какой-нибудь список, и не знает момент истечения.
"""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies import get_current_teacher, get_session
from app.schemas import auth as schemas
from app.services import auth as auth_service

router = APIRouter()


@router.post(
    "/login",
    response_model=schemas.LoginResponse,
    responses={
        401: {
            "description": "Неверный логин или пароль",
            "content": {"application/json": {"example": {"detail": "incorrect login or password"}}},
        }
    },
)
async def login(
    payload: schemas.LoginRequest,
    session: AsyncSession = Depends(get_session),
) -> schemas.LoginResponse:
    """Выдать токен существующему преподавателю.

    401 на любую неудачу, включая «такого логина нет» - иначе по разным кодам
    можно перебирать имена учётных записей.
    """
    try:
        teacher = await auth_service.authenticate(session, payload.login, payload.password)
    except auth_service.InvalidCredentials as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from exc

    token, expires_at = auth_service.create_token(teacher.id, teacher.login)
    return schemas.LoginResponse(
        token=token,
        expires_at=expires_at,
        teacher=schemas.AuthTeacher(
            id=teacher.id, full_name=teacher.full_name, login=teacher.login
        ),
    )


@router.get("/me", response_model=schemas.MeResponse)
async def me(
    teacher=Depends(get_current_teacher),
) -> schemas.MeResponse:
    """Кто я. Работает и с JWT, и с тем, что принимает get_current_teacher.

    Ответ не возвращает токен: фронт уже имеет его и хранит сам.
    """
    return schemas.MeResponse(
        teacher=schemas.AuthTeacher(
            id=teacher.id, full_name=teacher.full_name, login=teacher.login
        )
    )
