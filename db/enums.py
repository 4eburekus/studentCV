"""Перечисления предметной области."""

from enum import Enum


class AttendanceStatus(str, Enum):
    """Статус посещения, который фиксируется в журнале."""

    PRESENT = "PRESENT"
    LATE = "LATE"
    ABSENT = "ABSENT"

    @classmethod
    def values(cls) -> list[str]:
        """Значения для нативного PG-enum (совпадают с именами элементов)."""
        return [member.name for member in cls]


class DetectionReason(str, Enum):
    """Почему кадр с лицом не был опознан.

    Хранится как varchar с CHECK, а не как нативный PG-enum: список причин
    заведомо будет расти (качество, ракурс, скрытое лицо), а ALTER TYPE на
    живой базе дороже одного drop/create констрейнта.

    Отличается от статуса посещаемости тем, что это НЕ отметка: строка в
    attendance_records требует студента, а здесь студента нет - именно этот
    случай и требует отдельной таблицы (AC к требованию №2: «кадр помечается
    как нераспознанный»).
    """

    NO_MATCH = "no_match"
    BELOW_THRESHOLD = "below_threshold"
    MULTIPLE_FACES = "multiple_faces"
    LOW_QUALITY = "low_quality"

    @classmethod
    def values(cls) -> list[str]:
        """Значения для CHECK. Единственный список: эндпоинт, схема и
        миграция берут его отсюда, чтобы не разъехаться."""
        return [member.value for member in cls]
