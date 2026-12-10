"""Формат номера группы: 99-ААаа-9 (решение заказчика от 19.11.2026).

Revision ID: 0006_group_number_format
Revises: 0005_unknown_detections
Create Date: 2026-11-19

Заказчик на тестировании уточнил формат. Прежний вариант (08.11.2026) допускал
3-4 заглавные, 0-3 строчные и номер курса ДВУМЯ цифрами, то есть и ФИИтт (3+2),
и ТИПП (4+0), и 01-ФИИтт-01. Новый: 2-3 заглавные, ровно 2 строчные, номер курса
ОДНОЙ цифрой - 23-ИСбо-1, 23-СПОбо-1. ТИПП больше не нужен, и это осознанная
отмена решения, зафиксированного в «Файлы проекта.md».

Что здесь опасно и почему сделано именно так:

1. Ни одно существующее значение новому формату не удовлетворяет (проверено:
   0 из 1778 уникальных групп). Значит create_check_constraint на живой базе
   упал бы с "constraint ... of relation ... does not validate" без объяснения,
   что делать. Поэтому сначала явная проверка с текстом про очистку.

2. CHECK переписывается на ДВУХ таблицах: students (0001) и lessons (0003).
   Забыть одну - способ получить базу, где студент заведётся, а пара для его
   группы нет, и наоборот.

3. Regex в SQL обязан совпасть с db/models.GROUP_NUMBER_REGEX. Как и в 0003,
   локальная копия неизбежна: импорт приложения в миграции связывает историю
   схемы с кодом, который меняется быстрее.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0006_group_number_format"
down_revision: Union[str, None] = "0005_unknown_detections"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# Совпадает с GROUP_NUMBER_REGEX в db/models.py - синхронизация обязательна.
NEW_REGEX = r"^\d{2}-[А-ЯЁ]{2,3}[а-яё]{2}-\d$"

# Прежний формат - для downgrade. Он НЕ шире нового: требует две цифры в
# конце, поэтому 23-ИСбо-1 отвергает. Откат после этого среза данных не
# сохраняет, и guard в downgrade на этом падает внятно (см. ниже).
OLD_REGEX = r"^\d{2}-[А-ЯЁ]{3,4}[а-яё]{0,3}-\d{2}$"

# Таблицы, где переписывается CHECK о формате группы.
#
# Имя констрейнта передаётся КОРОТКИМ (group_number_format): naming_convention
# в db/base.py для ck раскрывается как ck_<таблица>_<имя> и подставляет префикс
# сам. Полное имя из pg_constraint дало бы ck_students_ck_students_... - тот же
# принцип уже использован в 0002 и 0003.
TARGETS = ("students", "lessons")
CONSTRAINT_NAME = "group_number_format"


def _stale_rows(bind, table: str, regex: str) -> int:
    return bind.execute(
        sa.text(
            f"select count(*) from {table} where group_number !~ :regex"
        ),
        {"regex": regex},
    ).scalar()


def _swap(bind, regex: str, direction: str, stale_hint: str) -> None:
    """Пересоздаёт CHECK на обеих таблицах, падая на невалидных данных внятно."""
    for table in TARGETS:
        stale = _stale_rows(bind, table, regex)
        if stale:
            raise RuntimeError(
                f"cannot {direction} the group-number format: {stale} row(s) in "
                f"{table} do not match the new pattern. {stale_hint}"
            )

    for table in TARGETS:
        op.drop_constraint(CONSTRAINT_NAME, table, type_="check")
        op.create_check_constraint(
            CONSTRAINT_NAME, table, f"group_number ~ '{regex}'"
        )


CLEANUP_HINT = (
    "This is expected for a stand built before 19.11.2026: no existing group "
    "number matches the new format. Recreate the data instead of editing rows "
    "by hand - truncate the tables and re-run the seeds (see README, "
    "'Данные'): docker compose exec db psql -U studentcv -d studentcv -c "
    "\"truncate attendance_records, unknown_detections, lessons, student_photos, "
    "students, disciplines, teachers restart identity cascade\" && "
    "docker compose run --rm backend python -m db.seeds"
)


def upgrade() -> None:
    _swap(op.get_bind(), NEW_REGEX, "apply", CLEANUP_HINT)


def downgrade() -> None:
    # Откат ПОСЛЕ этого среза данных не сохраняет: старый формат требует две
    # цифры в конце и минимум три заглавные, поэтому 23-ИСбо-1 ему НЕ
    # удовлетворяет. Guard выше это поймает и попросит решить вручную -
    # молча портить строки или тихо откатывать констрейнт хуже обоих.
    _swap(
        op.get_bind(),
        OLD_REGEX,
        "restore",
        "rows carry group numbers in the 19.11.2026 format (single trailing "
        "digit), which the previous pattern rejected; rewrite them or drop the "
        "data before downgrading",
    )
