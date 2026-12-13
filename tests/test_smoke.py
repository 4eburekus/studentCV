"""Дымовая проверка самой инфраструктуры: фикстуры работают и не виснут."""

from datetime import date

from attendance_app import config


def test_db_fixture_isolated(db, isolated_paths):
    assert db.path == isolated_paths["db"]
    assert db.path.parent.exists()
    assert db.students() == []


def test_seeded_fixture(seeded, db):
    assert seeded["journal_id"] is not None
    assert len(db.students()) == 5
    assert db.journal_count() == 3

    students, days, cells = db.journal(seeded["journal_id"])
    assert len(students) == 3
    assert len(days) == 3
    assert cells


def test_window_fixture_does_not_hang(window):
    assert window.tabs.count() == 3
    assert window.journal.journal_id is None


def test_window_with_journal(window, seeded, qapp):
    window.journal.reload()
    qapp.processEvents()

    assert window.journal.journal_id == seeded["journal_id"]
    assert window.journal.table.rowCount() == 3


def test_dialogs_stub(window, dialogs, seeded, qapp):
    window.journal._on_remove_day()
    qapp.processEvents()
    assert dialogs.calls, "подмена QMessageBox не перехватила вызов"


def test_lessons_reset(lessons_clean):
    assert len(lessons_clean.lessons()) == len(config.DEFAULT_LESSONS)


def test_make_image(make_image, isolated_paths):
    path = make_image("Иванов Иван Иванович.jpg")
    assert path.is_file() and path.stat().st_size > 0
    assert path.parent == isolated_paths["photos"]
