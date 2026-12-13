"""Работа с БД и камерой из чужого потока.

Исторический баг: поток камеры звал mark_present -> status_for_arrival ->
lessons(), а тот лениво читал настройки из соединения GUI-потока. SQLite это
запрещает, и приложение падало с sqlite3.ProgrammingError посреди пары.
"""

import sqlite3
import threading
from datetime import date, datetime

import numpy as np
import pytest

from attendance_app import config, lessons


def test_lessons_never_touches_db(lessons_clean, db):
    """После загрузки расписание читается без единого обращения к БД.

    Соединение закрываем намеренно: если lessons() снова станет ленивым,
    вызов упадёт ProgrammingError/InterfaceError вместо молчаливого кэша.
    """

    lessons_clean.bind_db(db)
    assert lessons_clean.lessons()

    db.conn.close()

    for _ in range(200):
        lessons_clean.lessons()
        lessons_clean.current_lesson()
        lessons_clean.status_for_arrival()


def test_status_for_arrival_from_other_thread(db, seeded, lessons_clean):
    """Точная копия пути, на котором было падение."""

    lessons.bind_db(db)
    student_id = seeded["ids"]["Иванов Иван Иванович"]

    from attendance_app.cv_service import RecognitionService
    from doubles import MockMatcher

    service = RecognitionService(db)
    service._matcher = MockMatcher(threshold=service.threshold)
    service.set_journal(seeded["journal_id"])

    errors = []

    def worker():
        try:
            service.write_db = db.fork()
            service.processor = object()

            for _ in range(5):
                service._marked_today.clear()
                service.mark_present(student_id)
        except Exception as error:  # noqa: BLE001
            errors.append(f"{type(error).__name__}: {error}")
        finally:
            service.write_db.close()
            service.write_db = None

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join(timeout=30)

    assert not thread.is_alive(), "поток завис"
    assert not errors, errors[0]

    mark = db.get_mark(seeded["journal_id"], student_id, date.today())
    assert mark is not None and mark["arrival_time"]


def test_fork_connection_has_foreign_keys_on(db):
    """Поток камеры пишет через fork(): FK там обязаны быть включены.

    Иначе ON DELETE CASCADE молча не срабатывает, и после удаления студента
    остаются сироты в references_ и attendance.
    """

    forked = db.fork()

    try:
        assert forked.conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert forked.conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    finally:
        forked.close()


def test_fork_sees_committed_data(db, seeded):
    student_id = seeded["ids"]["Иванов Иван Иванович"]
    forked = db.fork()

    try:
        assert forked.get_mark(seeded["journal_id"], student_id, seeded["days"][0]) is not None
    finally:
        forked.close()


def test_crash_frees_camera(db, monkeypatch):
    """Исключение в потоке: камера освобождается, причина сохраняется.

    Раньше поток умирал молча: картинка замирала, кнопки оставались в положении
    «работает», а устройство не освобождалось.
    """

    from attendance_app.cv_service import RecognitionService

    released = []

    class FakeCamera:
        def set(self, *args):
            return True

        def read(self):
            return True, np.zeros((240, 320, 3), dtype=np.uint8)

        def release(self):
            released.append(True)

    service = RecognitionService(db)
    service.load_model = lambda: None
    service.reload_gallery = lambda: 0
    service.camera = FakeCamera()
    service._process = lambda frame: (_ for _ in ()).throw(
        sqlite3.ProgrammingError("SQLite objects created in a thread ...")
    )

    thread = threading.Thread(target=service._loop)
    thread.start()
    thread.join(timeout=10)

    assert not thread.is_alive(), "поток не завершился после исключения"
    assert released, "камера не освобождена"
    assert service.camera is None
    assert service.failed and "ProgrammingError" in service.failed
    assert service.running is False, "сервис считает себя работающим после падения"


def test_status_from_thread_does_not_touch_widgets(db):
    """Поток камеры не трогает виджеты: on_status обязан лишь сложить сообщение.

    В окне колбэк попадает в очередь, которую обрабатывает GUI-поток.
    """

    collected = []
    from attendance_app.cv_service import RecognitionService

    service = RecognitionService(db, on_status=collected.append)
    service._status("из потока")

    assert collected == ["из потока"]


def test_schedule_reload_is_visible_without_db(lessons_clean, db):
    """Смена расписания из GUI доходит до рабочего потока без чтения БД."""

    lessons_clean.bind_db(db)
    custom = [config.Lesson(1, "09:00", "10:30"), config.Lesson(2, "10:40", "12:10")]
    lessons_clean.save_lessons(db, custom)

    assert [item.number for item in lessons_clean.lessons()] == [1, 2]

    assert lessons_clean.status_for_arrival(datetime(2026, 12, 11, 9, 0)) == config.STATUS_PRESENT
    assert lessons_clean.status_for_arrival(datetime(2026, 12, 11, 9, 45)) == config.STATUS_LATE
    assert lessons_clean.current_lesson(datetime(2026, 12, 11, 13, 0)) is None


def test_broken_schedule_falls_back(db, lessons_clean):
    """Повреждённая настройка не должна ронять учёт — откат на шаблон."""

    lessons_clean.bind_db(db)
    db.set_setting("lessons", [["не", "число"]])
    lessons_clean.bind_db(db)

    assert len(lessons_clean.lessons()) == len(config.DEFAULT_LESSONS)


def test_empty_schedule_falls_back(db, lessons_clean):
    lessons_clean.bind_db(db)
    db.set_setting("lessons", [])
    lessons_clean.bind_db(db)

    assert len(lessons_clean.lessons()) == len(config.DEFAULT_LESSONS)
