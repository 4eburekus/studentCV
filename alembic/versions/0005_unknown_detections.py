"""Кадры с нераспознанным лицом: журнал пропусков CV-модуля.

Revision ID: 0005_unknown_detections
Revises: 0004_admin_reference_data
Create Date: 2026-11-19

AC к требованию №2 требует, чтобы кадр помечался как нераспознанный. В
журнале такого места не было: attendance_records.student_id NOT NULL, и
придумывать студента для «не узнали» нельзя.

Без отдельной таблицы метрика точности неверифицируема: знаменатель (сколько
вообще было лиц в кадре) не сохраняется, и «95%» нельзя ни подтвердить, ни
опровергнуть. Это единственная причина, по которой таблица появляется сейчас,
а не вместе с CV-модулем.

Причина хранится varchar с CHECK, а не нативным enum: список причин будет
расти, и ALTER TYPE на живой базе дороже drop/create констрейнта.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0005_unknown_detections"
down_revision: Union[str, None] = "0004_admin_reference_data"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# Тот же текст, что FRAME_KEY_REGEX в db/models.py - см. комментарий в 0003:
# в миграции локальная копия неизбежна, импорт приложения связал бы историю
# схемы с кодом, который меняется быстрее.
FRAME_KEY_REGEX = (
    r"^frames/[0-9]+/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}"
    r"-[0-9a-f]{4}-[0-9a-f]{12}\.jpg$"
)

# Список причин должен совпадать с db.enums.DetectionReason.values().
REASONS = ("no_match", "below_threshold", "multiple_faces", "low_quality")


def upgrade() -> None:
    op.create_table(
        "unknown_detections",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("lesson_id", sa.Integer(), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("frame_object_key", sa.String(length=512), nullable=False),
        sa.Column("reason", sa.String(length=24), nullable=False),
        sa.Column("confidence", sa.Numeric(precision=4, scale=3), nullable=True),
        # Только created_at: TimestampMixin (db/models.py) даёт именно её,
        # и одна колонка, а не две. Строка этого журнала никогда не
        # редактируется - она описывает факт детекции, а не состояние.
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["lesson_id"],
            ["lessons.id"],
            # ON DELETE CASCADE: детекция без пары бессмысленна, и удалять
            # пару не должен блокировать журнал пропусков.
            name="fk_unknown_detections_lesson_id_lessons",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_unknown_detections")),
        # Имена CHECK передаются без префикса ck_: naming_convention
        # (db/base.py) подставляет его сам - см. 0002/0003.
        sa.CheckConstraint(
            f"frame_object_key ~ '{FRAME_KEY_REGEX}'",
            name="frame_key_format",
        ),
        sa.CheckConstraint(
            "reason IN (" + ", ".join(f"'{r}'" for r in REASONS) + ")",
            name="reason_known",
        ),
        # 0..1 иначе это не косинусная близость, и порог по ней не подбирается.
        sa.CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name="confidence_normalized",
        ),
        # Идемпотентность повторной доставки: uuid4 в ключе уникален сам,
        # поэтому ретрай CV-процесса после сетевого сбоя упирается в конфликт,
        # а не удваивает знаменатель метрики.
        sa.UniqueConstraint(
            "lesson_id", "frame_object_key", name="uq_unknown_detections_lesson_frame"
        ),
    )
    op.create_index(
        "ix_unknown_detections_lesson_time",
        "unknown_detections",
        ["lesson_id", "captured_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_unknown_detections_lesson_time", table_name="unknown_detections")
    op.drop_table("unknown_detections")
