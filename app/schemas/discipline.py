"""Схемы дисциплины.

teacher_name есть только в ответах: он приходит JOIN'ом из teachers и нужен
списку, чтобы не дёргать преподавателя отдельным запросом на каждую строку.
"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class DisciplineRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    teacher_id: int
    teacher_name: str | None = None
    created_at: datetime


class DisciplineList(BaseModel):
    items: list[DisciplineRead]
    total: int


class DisciplineCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    teacher_id: int = Field(ge=1)


class TeacherDiscipline(BaseModel):
    """Карточка журнала: дисциплина + группа.

    Именно пара, а не одна дисциплина: у одной дисциплины могут быть пары
    многих групп (на стенде у id=1 их 191), и журнал «по дисциплине» без группы
    не определён.

    lessons - число пар, чтобы список показывал объём до перехода; group_number
    = None у дисциплины без расписания (преподаватель её ведёт, пары ещё не
    заведены) - такие карточки тоже отдаются, иначе преподаватель увидел бы
    «дисциплин нет» вместо «расписание не заведено».
    """

    discipline_id: int
    name: str
    group_number: str | None = None
    lessons: int = 0


class TeacherDisciplines(BaseModel):
    teacher_id: int
    teacher_full_name: str
    items: list[TeacherDiscipline]
    total: int


class DisciplineUpdate(BaseModel):
    """Частичная правка; не переданное поле остаётся как было."""

    name: str | None = Field(default=None, min_length=1, max_length=255)
    teacher_id: int | None = Field(default=None, ge=1)
