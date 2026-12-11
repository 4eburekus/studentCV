"""Расписание пар: к какой паре относится время и опоздал ли студент."""

from __future__ import annotations

from datetime import datetime, time

from . import config

# Расписание пар спрашивает каждый кадр, поэтому оно держится в памяти, а не
# читается из БД по требованию.
#
# Важно: SQLite-соединение живёт в том потоке, где его открыли (поток GUI).
# Ленивое чтение из lessons() означало бы, что первый же вопрос из потока
# камеры лезет в чужое соединение и роняет приложение с
# sqlite3.ProgrammingError. Поэтому БД здесь трогают только bind_db() и
# save_lessons() — оба вызываются из GUI-потока.
_SCHEDULE: list[config.Lesson] | None = None


def _default() -> list[config.Lesson]:
    return [config.Lesson(number, start, end) for number, start, end in config.DEFAULT_LESSONS]


def bind_db(db) -> None:
    """Загружает сохранённое расписание. Вызывать только из GUI-потока."""

    global _SCHEDULE

    _SCHEDULE = _from_db(db)


def lessons() -> list[config.Lesson]:
    """Расписание из кэша. К БД не обращается, потокобезопасно."""

    global _SCHEDULE

    if _SCHEDULE is None:
        _SCHEDULE = _default()

    return _SCHEDULE


def save_lessons(db, items: list[config.Lesson]) -> None:
    """Сохраняет расписание в БД и обновляет кэш. Только из GUI-потока."""

    global _SCHEDULE

    db.set_setting("lessons", [[item.number, item.start, item.end] for item in items])
    _SCHEDULE = list(items)


def _from_db(db) -> list[config.Lesson]:
    saved = db.get_setting("lessons") if db is not None else None

    if not saved:
        return _default()

    try:
        items = [config.Lesson(int(row[0]), str(row[1]), str(row[2])) for row in saved]
    except (TypeError, ValueError, IndexError):
        # Повреждённая настройка не должна ломать учёт: откатываемся на шаблон.
        return _default()

    return items or _default()


def parse_hhmm(value: str) -> time | None:
    try:
        hours, minutes = value.strip().split(":")
        return time(int(hours), int(minutes))
    except (ValueError, AttributeError):
        return None


def current_lesson(moment: datetime | None = None) -> config.Lesson | None:
    """Пара, в интервале которой находится момент. Вне расписания — None."""

    moment = moment or datetime.now()

    for lesson in lessons():
        start = parse_hhmm(lesson.start)
        end = parse_hhmm(lesson.end)

        if start and end and start <= moment.time() <= end:
            return lesson

    return None


def status_for_arrival(moment: datetime | None = None) -> str:
    """Присутствовал, если пришёл к началу пары, иначе опоздание.

    Вне расписания считаем присутствием: время всё равно зафиксировано, и
    преподаватель поправит статус вручную при необходимости.
    """

    moment = moment or datetime.now()
    lesson = current_lesson(moment)

    if lesson is None:
        return config.STATUS_PRESENT

    start = parse_hhmm(lesson.start)

    if start is None:
        return config.STATUS_PRESENT

    return config.STATUS_PRESENT if moment.time() <= start else config.STATUS_LATE
