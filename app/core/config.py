"""Настройки приложения из переменных окружения.

Единственный источник значений конфигурации: модули не читают os.getenv
напрямую (кроме db/session.py, где DSN нужен для Alembic и сидов).
"""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Приложение ------------------------------------------------------------
    api_port: int = Field(default=8000, alias="API_PORT")
    sql_echo: bool = Field(default=False, alias="SQL_ECHO")

    # --- Хранилище S3 (SeaweedFS) ---------------------------------------------
    # s3_endpoint - адрес ВНУТРИ сети compose (http://storage:8333). Для
    # нативного CV-процесса с хост-машины это http://127.0.0.1:8333.
    s3_endpoint: str = Field(default="http://storage:8333", alias="S3_ENDPOINT")
    # Ключи называются STORAGE_ADMIN_*: это ровно та же пара, из которой
    # entrypoint хранилища генерирует s3.json. Второй пары (S3_ACCESS_KEY) в
    # .env быть не должно - иначе провижининг и приложение живут разными
    # учётками, и расхождение всплывёт как AccessDenied в рантайме.
    s3_access_key: str = Field(
        default="studentcv-backend", alias="STORAGE_ADMIN_ACCESS_KEY"
    )
    s3_secret_key: str = Field(
        default="change_me_storage_secret", alias="STORAGE_ADMIN_SECRET_KEY"
    )
    # Region для SigV4 обязателен, но SeaweedFS его содержательно не
    # интерпретирует - оставили us-east-1 как нейтральное значение.
    s3_region: str = Field(default="us-east-1", alias="S3_REGION")
    s3_bucket_biometrics: str = Field(
        default="biometrics", alias="S3_BUCKET_BIOMETRICS"
    )
    s3_bucket_frames: str = Field(default="frames", alias="S3_BUCKET_FRAMES")

    # ЗАГОТОВКА (не включена): подпись содержит хост endpoint_public -
    # internal http://storage:8333 браузер не достанет. Срез presigned-загрузки
    # начнётся с решения о топологии фронта, тогда же задаём http://127.0.0.1:8333.
    s3_endpoint_public: str | None = Field(
        default=None, alias="S3_ENDPOINT_PUBLIC"
    )

    # --- CORS -------------------------------------------------------------------
    # Фронтенд (Vite, порт 5173) ходит в API с другого origin и с заголовком
    # Authorization: без этого списка браузер снимает каждый запрос на preflight.
    # Список через запятую. Разрешения "*" здесь нет намеренно: wildcard вместе
    # с учётными данными - способ случайно открыть API кому угодно.
    cors_allow_origins: str = Field(
        default="http://localhost:5173,http://127.0.0.1:5173",
        alias="CORS_ALLOW_ORIGINS",
    )

    # --- Авторизация ------------------------------------------------------------
    # Вход реализован (app/services/auth.py, POST /api/v1/auth/login), но в dev
    # остаётся включённой ветка, принимающая произвольную строку вместо JWT, -
    # иначе 143 существующих теста и CV-процесс (шлют Bearer smoke / Bearer dev)
    # сломались бы одним переключением. См. app/dependencies.get_current_teacher.
    # Разграничения прав между преподавателями пока нет (часть требования №11).
    auth_stub_login: str = Field(default="teacher", alias="AUTH_STUB_LOGIN")
    auth_stub_enabled: bool = Field(default=True, alias="AUTH_STUB_ENABLED")

    # Подпись JWT (HS256). Проверка включена ВСЕГДА, когда токен не проходит по
    # двум исключениям ниже, - так код входа существует и работает, а не лежит
    # за флагом, который в dev никогда не включают.
    jwt_secret: str = Field(
        default="dev-only-secret-change-me",
        alias="JWT_SECRET",
        min_length=16,
        description="HS256-секрет. В dist ОБЯЗАТЕЛЬНО заменить: значение по "
        "умолчанию лежит в открытом репозитории, и подпись с ним может "
        "подделать кто угодно",
    )
    jwt_ttl_minutes: int = Field(
        default=720,
        alias="JWT_TTL_MINUTES",
        description="Срок жизни токена входа; 720 = 12 часов (учебный день)",
    )

    # Сервисный токен CV-процесса. cv_module ходит с `Authorization: Bearer dev`
    # (cv_module/insightface/gallery.py), и требовать от нативного процесса
    # пользовательский вход - способ однажды потерять распознавание из-за
    # истёкшего токена. Значение по умолчанию совпадает с тем, что уже в коде CV.
    cv_service_token: str = Field(default="dev", alias="CV_SERVICE_TOKEN")

    # --- Бизнес-правила ---------------------------------------------------------
    # Требование №8: эталонных фото на студента от 1 до 5.
    # Нижняя граница НЕ блокирует удаление последнего: согласовано 10.11.2026
    # «разрешить и предупреждать». Состояние «эталонов меньше min_photos»
    # отдаётся полем warning в GET-списке фото - там, где фронтенд его и покажет;
    # в ответ DELETE (204 без тела) предупреждение поместить некуда.
    min_photos: int = Field(default=1, alias="MIN_PHOTOS")
    max_photos: int = Field(default=5, alias="MAX_PHOTOS")

    # --- Фоновое закрытие пар --------------------------------------------------
    # ABSENT проставляется автоматически, без нажатия кнопки: см.
    # app/services/lesson_closer. Выключается переменной для тестов и для
    # отладки журнала на известных данных: с включённым планировщиком журнал
    # истёкшей пары меняется между запросами.
    lesson_close_enabled: bool = Field(default=True, alias="LESSON_CLOSE_ENABLED")
    lesson_close_interval_seconds: int = Field(
        default=60,
        alias="LESSON_CLOSE_INTERVAL_SECONDS",
        description="Как часто проверять истёкшие незакрытые пары",
    )


@lru_cache
def get_settings() -> Settings:
    """Кэш значений: окружение не меняется между запросами."""
    return Settings()


def validate_settings(settings: Settings) -> None:
    """Проверка конфигурации при старте.

    Заглушка авторизации не имеет права уехать в прод по невнимательности:
    при AUTH_STUB_ENABLED=false приложение поднимается только с реальным входом.

    Вход (POST /auth/login, проверка подписи JWT) существует, поэтому false
    - рабочий режим, а не запрет на старт. Проверяется другое: что задан не
    дефолтный секрет. Смысл в том, что AUTH_STUB_ENABLED=false со значением
    JWT_SECRET из репозитория опаснее заглушки: приложение выглядит
    защищённым, а подписать токен сможет любой, кто прочитал README.
    """
    if not settings.auth_stub_enabled and settings.jwt_secret == "dev-only-secret-change-me":
        raise RuntimeError(
            "AUTH_STUB_ENABLED=false, но JWT_SECRET оставлен значением по "
            "умолчанию из репозитория: подписать токен сможет кто угодно. "
            "Задайте криптостойкий JWT_SECRET (или верните AUTH_STUB_ENABLED=true "
            "для разработки)."
        )
