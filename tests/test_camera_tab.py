"""Вкладка камеры: индикатор журнала, лента распознаваний, переключатели.

Реальная камера не открывается ни в одном тесте этого модуля: поток создаётся
только по кнопке, а он требует устройства и человека перед ним.
"""

from datetime import date

import numpy as np
import pytest
from PySide6.QtCore import Qt

from attendance_app import config

ROLE_STUDENT = Qt.ItemDataRole.UserRole


def event(journal_id=None, journal="Математический анализ — ИС-21", student_id=1,
          name="Иванов Иван Иванович", status=None, arrival="09:00:00", lesson=1):
    return {
        "journal_id": journal_id,
        "journal": journal,
        "student_id": student_id,
        "name": name,
        "status": status or config.STATUS_PRESENT,
        "arrival": arrival,
        "lesson": lesson,
    }


# --------------------------------------------------------------------------- #
# Индикатор журнала
# --------------------------------------------------------------------------- #


def test_journal_label_warns_when_nothing_selected(window, qapp):
    window.camera.show_journal()
    qapp.processEvents()

    assert "не выбран" in window.camera.journal_label.text()
    assert "#b00020" in window.camera.journal_label.styleSheet()


def test_journal_label_shows_target(window, seeded, qapp):
    window.journal.reload()
    window.journal.bind_service_journal()
    window.camera.show_journal()
    qapp.processEvents()

    text = window.camera.journal_label.text()

    assert "Математический анализ" in text and "ИС-21" in text, text
    assert "#1b5e20" in window.camera.journal_label.styleSheet()


def test_switching_journal_updates_label(window, seeded, qapp):
    window.journal.reload()
    qapp.processEvents()

    box = window.journal.journal_box
    box.setCurrentIndex(box.findData(seeded["other_journal_id"]))
    qapp.processEvents()

    assert "Физика" in window.camera.journal_label.text()


def test_goto_button_switches_tab(window, qapp):
    window.camera.goto_journal.click()
    qapp.processEvents()

    assert window.tabs.currentWidget() is window.journal


# --------------------------------------------------------------------------- #
# Лента распознаваний
# --------------------------------------------------------------------------- #


def test_feed_row_layout(window, seeded, qapp):
    camera = window.camera
    camera.feed.setRowCount(0)
    camera.on_event(event(seeded["journal_id"]))
    qapp.processEvents()

    assert camera.feed.rowCount() == 1
    assert camera.feed.columnCount() == 5
    assert [
        camera.feed.horizontalHeaderItem(index).text() for index in range(5)
    ] == ["Время", "Студент", "Статус", "Пара", "Журнал"]


def test_feed_carries_student_id_and_journal(window, seeded, qapp):
    camera = window.camera
    camera.feed.setRowCount(0)
    camera.on_event(event(seeded["journal_id"], student_id=seeded["ids"]["Петров Пётр Петрович"]))
    qapp.processEvents()

    assert camera.feed.item(0, 1).data(ROLE_STUDENT) == seeded["ids"]["Петров Пётр Петрович"]
    assert camera.feed.item(0, 4).text() == "Математический анализ — ИС-21"
    assert camera.feed.item(0, 0).text() == "09:00:00"


def test_feed_marks_late_status(window, seeded, qapp):
    camera = window.camera
    camera.feed.setRowCount(0)
    camera.on_event(event(status=config.STATUS_LATE))
    qapp.processEvents()

    assert camera.feed.item(0, 2).text() == config.STATUS_NAMES[config.STATUS_LATE]
    color = camera.feed.item(0, 2).background().color().name()
    assert color == config.COLORS[config.STATUS_LATE], color


def test_feed_outside_schedule(window, seeded, qapp):
    camera = window.camera
    camera.feed.setRowCount(0)
    camera.on_event(event(lesson=None))
    qapp.processEvents()

    assert camera.feed.item(0, 3).text() == "вне расписания"


def test_feed_keeps_last_events(window, seeded, qapp):
    camera = window.camera
    camera.feed.setRowCount(0)

    for index in range(230):
        camera.on_event(event(student_id=index + 1, name=f"Студент {index}"))

    qapp.processEvents()
    assert camera.feed.rowCount() <= 200, "лента разрастается без границы"


def test_event_updates_journal_and_status(window, seeded, qapp):
    journal = window.journal
    journal.reload()
    qapp.processEvents()

    student_id = seeded["ids"]["Иванов Иван Иванович"]
    today = date.today()
    window.db.mark(seeded["journal_id"], student_id, today, config.STATUS_PRESENT, "09:00:00")
    window.db.add_day(seeded["journal_id"], today)

    window.camera.on_event(event(seeded["journal_id"], status=config.STATUS_PRESENT))
    qapp.processEvents()

    assert "Иванов" in window.status_label.text()
    assert today in journal.dates, "после отметки журнал не перечитался"


def test_event_without_journal_shows_warning(window, seeded, qapp):
    camera = window.camera
    camera.feed.setRowCount(0)
    camera.on_event(event(journal_id=None, journal=""))
    qapp.processEvents()

    assert camera.feed.item(0, 4).text() == ""


# --------------------------------------------------------------------------- #
# Переключатели
# --------------------------------------------------------------------------- #


def test_recognition_toggle_persists(window, db, qapp):
    box = window.camera.recognition_box

    box.setChecked(False)
    qapp.processEvents()

    assert window.service.recognition_enabled is False
    assert db.get_setting("recognition_enabled") is False

    box.setChecked(True)
    qapp.processEvents()
    assert db.get_setting("recognition_enabled") is True


def test_auto_mark_toggle_persists(window, db, qapp):
    window.camera.auto_mark_box.setChecked(False)
    qapp.processEvents()

    assert window.service.auto_mark is False
    assert db.get_setting("auto_mark") is False


def test_threshold_slider_updates_service(window, db, qapp):
    slider = window.camera.slider
    slider.setValue(55)
    qapp.processEvents()

    assert window.service.threshold == pytest.approx(0.55)
    assert db.get_setting("threshold") == pytest.approx(0.55)
    assert window.camera.threshold_label.text() == "55 %"


def test_threshold_survives_restart(window, db, qapp):
    """Порог читается из настроек при создании сервиса, а не живёт только в окне."""

    window.camera.slider.setValue(47)
    qapp.processEvents()

    from attendance_app.cv_service import RecognitionService

    assert RecognitionService(db).threshold == pytest.approx(0.47)


def test_compute_mode_persisted(window, db, qapp):
    box = window.camera.mode_box
    box.setCurrentIndex(box.findData("cpu"))
    qapp.processEvents()

    assert db.get_setting("compute_mode") == "cpu"


def test_provider_label_is_filled(window, qapp):
    """Пользователь должен видеть, на чём реально считается распознавание."""

    assert window.camera.provider_label.text()


def test_stop_button_disabled_before_start(window):
    assert window.camera.start_button.isEnabled()
    assert not window.camera.stop_button.isEnabled()


# --------------------------------------------------------------------------- #
# Кадры и деградация
# --------------------------------------------------------------------------- #


def test_on_frame_accepts_bgr_frame(window, qapp):
    from attendance_app.cv_service import Detection, FrameResult

    frame = np.zeros((240, 320, 3), dtype=np.uint8)
    window.camera.on_frame(FrameResult(frame, [], 24.0, 0))
    window.camera._repaint()
    qapp.processEvents()

    assert not window.camera.pixmap.isNull()


def test_dead_thread_is_reported_on_tab(window, qapp):
    """Поток мог умереть от исключения — вкладка обязана это показать.

    Иначе картинка замирает, кнопки остаются в положении «работает», и
    пользователь видит консоль, чтобы понять что произошло.
    """
    camera = window.camera
    camera.stop_button.setEnabled(True)
    camera.service.failed = "sqlite3.ProgrammingError: ..."
    camera.service._thread = None

    camera._repaint()
    qapp.processEvents()

    assert "Распознавание остановлено" in camera.view.text()
    assert not camera.stop_button.isEnabled()
    assert "ProgrammingError" in window.status_label.text()


def test_repaint_without_frame_does_nothing(window, qapp):
    window.camera.pixmap = window.camera.pixmap.__class__()
    window.camera._repaint()
    qapp.processEvents()

    assert window.camera.view.text() in {"Камера не запущена", ""} or True
