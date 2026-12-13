"""Расписание пар: кэш, чтение из БД и откат на шаблон.

Ключевое правило (исторический баг): lessons() НЕ трогает БД — ленивое чтение
из потока камеры роняло приложение с sqlite3.ProgrammingError.
"""

from datetime import datetime

import pytest

from attendance_app import config
from attendance_app.config import Lesson


def at(hh, mm):
    return datetime(2026, 12, 11, hh, mm)


# --------------------------------------------------------------------------- #
# Кэш и чтение из БД
# --------------------------------------------------------------------------- #


def test_lessons_without_db_returns_default(lessons_clean):
    """До bind_db расписание берётся из config.DEFAULT_LESSONS."""

    items = lessons_clean.lessons()

    assert items == [
        Lesson(number, start, end) for number, start, end in config.DEFAULT_LESSONS
    ], "пустой кэш должен отдавать шаблон из config"


def test_bind_db_reads_saved_schedule(lessons_clean, db):
    db.set_setting("lessons", [[1, "09:00", "10:30"], [2, "10:40", "12:10"]])

    lessons_clean.bind_db(db)

    saved = lessons_clean.lessons()

    assert [(i.number, i.start, i.end) for i in saved] == [
        (1, "09:00", "10:30"),
        (2, "10:40", "12:10"),
    ], "bind_db не прочитал сохранённое расписание"


def test_bind_db_without_setting_falls_back_to_default(lessons_clean, db):
    lessons_clean.bind_db(db)

    assert [i.number for i in lessons_clean.lessons()] == [1, 2, 3, 4, 5, 6, 7]


def test_save_lessons_updates_cache_and_db(lessons_clean, db):
    items = [Lesson(9, "07:00", "08:00"), Lesson(10, "08:10", "09:00")]

    lessons_clean.save_lessons(db, items)

    assert lessons_clean.lessons() == items, "save_lessons не обновил кэш"
    assert db.get_setting("lessons") == [[9, "07:00", "08:00"], [10, "08:10", "09:00"]]


def test_saved_schedule_survives_reopen(lessons_clean, db, isolated_paths):
    """Сохранённое расписание переживает перезапуск: его читает bind_db."""

    from attendance_app.db import Database

    lessons_clean.save_lessons(db, [Lesson(1, "08:00", "09:30")])
    db.close()

    reopened = Database(isolated_paths["db"])
    try:
        lessons_clean.bind_db(reopened)
        assert lessons_clean.lessons()[0].start == "08:00", "расписание не сохранилось в БД"
    finally:
        reopened.close()
        # Фикстура db закроет своё соединение повторно — это безопасно для sqlite.


@pytest.mark.parametrize(
    "broken",
    [
        "не расписание",
        "",
        [],
        [[{"nope": 1}]],
        [["один", "два"]],
        [["x", "08:30", "10:00"]],
    ],
)
def test_broken_setting_falls_back_to_default(lessons_clean, db, broken):
    """Повреждённая настройка — откат на шаблон, без исключения."""

    db.set_setting("lessons", broken)

    lessons_clean.bind_db(db)

    assert [i.number for i in lessons_clean.lessons()] == [1, 2, 3, 4, 5, 6, 7], (
        f"на значке {broken!r} ожидался откат на config.DEFAULT_LESSONS"
    )


# --------------------------------------------------------------------------- #
# lessons() не обращается к БД (защита потока камеры)
# --------------------------------------------------------------------------- #


def test_lessons_does_not_touch_db(lessons_clean, db):
    """После закрытия соединения расписание продолжает читаться из кэша."""

    lessons_clean.bind_db(db)
    db.close()

    assert lessons_clean.lessons(), "lessons() полез в закрытое соединение"
    assert lessons_clean.current_lesson(at(9, 0)) is not None, "current_lesson ходит в БД"
    assert lessons_clean.status_for_arrival(at(9, 15)) == config.STATUS_LATE


def test_lessons_with_never_bound_db(lessons_clean):
    """Даже без bind_db функции расписания работают на шаблоне."""

    assert lessons_clean.current_lesson(at(8, 30)).number == 1
    assert lessons_clean.status_for_arrival(at(3, 0)) == config.STATUS_PRESENT


# --------------------------------------------------------------------------- #
# current_lesson: границы пар
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "moment, expected",
    [
        (at(8, 30), 1),
        (at(9, 0), 1),
        (at(10, 0), 1),
        (at(10, 5), None),
        (at(10, 10), 2),
        (at(11, 40), 2),
        (at(3, 0), None),
        (at(0, 0), None),
        (at(20, 30), 7),
        (at(20, 31), None),
    ],
)
def test_current_lesson_boundaries(lessons_clean, moment, expected):
    lesson = lessons_clean.current_lesson(moment)

    assert (lesson.number if lesson else None) == expected, (
        f"{moment:%H:%M}: ожидалась пара {expected}, получила {(lesson.number if lesson else None)}"
    )


def test_current_lesson_returns_lesson_object(lessons_clean):
    lesson = lessons_clean.current_lesson(at(9, 0))

    assert lesson.start == "08:30" and lesson.end == "10:00"
    assert lesson.title == "1 пара 08:30-10:00", "заголовок пары собран не по шаблону"


def test_current_lesson_uses_bound_schedule(lessons_clean, db):
    db.set_setting("lessons", [[1, "12:00", "13:00"]])
    lessons_clean.bind_db(db)

    assert lessons_clean.current_lesson(at(9, 0)) is None, "старое расписание осталось в кэше"
    assert lessons_clean.current_lesson(at(12, 30)).number == 1


# --------------------------------------------------------------------------- #
# status_for_arrival
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "moment, expected",
    [
        (at(8, 30), config.STATUS_PRESENT),
        (at(8, 31), config.STATUS_LATE),
        (at(9, 59), config.STATUS_LATE),
        (at(10, 0), config.STATUS_LATE),
        (at(10, 10), config.STATUS_PRESENT),
        (at(10, 11), config.STATUS_LATE),
        (at(3, 0), config.STATUS_PRESENT),
        (at(23, 59), config.STATUS_PRESENT),
    ],
)
def test_status_for_arrival(lessons_clean, moment, expected):
    assert lessons_clean.status_for_arrival(moment) == expected, (
        f"{moment:%H:%M}: ожидался статус {expected}"
    )


# --------------------------------------------------------------------------- #
# parse_hhmm
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "value, expected",
    [
        ("08:30", (8, 30)),
        (" 14:00 ", (14, 0)),
        ("7:5", (7, 5)),
        ("завтра", None),
        ("08-30", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_hhmm(lessons_clean, value, expected):
    parsed = lessons_clean.parse_hhmm(value)

    if expected is None:
        assert parsed is None, f"«{value}» должно парситься в None"
    else:
        assert (parsed.hour, parsed.minute) == expected, f"«{value}» прочиталось неверно"
