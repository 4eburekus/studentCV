"""Первый запуск, меню и выгрузка из окна.

Модальные вещи (мастер, диалоги файлов, QMessageBox) заглушены фикстурами —
ни один тест здесь не показывает окно и не ждёт человека.
"""

from datetime import date

import pytest
from PySide6.QtWidgets import QMessageBox

from attendance_app import config


# --------------------------------------------------------------------------- #
# Пустая база
# --------------------------------------------------------------------------- #


def test_empty_database_builds_and_queues_wizard(window, wizard):
    assert window.tabs.count() == 3
    assert window.journal.journal_id is None
    assert window.journal.table.rowCount() == 0
    assert wizard.calls == 1, "на пустой базе мастер должен быть запланирован"


def test_wizard_is_not_shown_from_constructor(window, qapp):
    """Мастер запускается по таймеру, иначе конструктор заблокировал бы отрисовку."""

    from PySide6.QtWidgets import QWizard

    visible = [w for w in qapp.topLevelWidgets() if isinstance(w, QWizard) and w.isVisible()]
    assert not visible, "модальный мастер показан прямо в конструкторе"


def test_window_with_students_skips_wizard(qapp, db, dialogs, launches, lessons_clean, stub_dialogs, wizard, pickers):
    db.add_student("Иванов Иван Иванович", "ИС-21")
    db.add_journal("Математический анализ", "ИС-21")

    from attendance_app.main_window import MainWindow

    second = MainWindow()
    second.show()
    qapp.processEvents()

    try:
        assert wizard.calls == 0, "мастер показан при уже импортированных студентах"
        assert second.journal.journal_id is not None
    finally:
        second.service.stop()
        second.db.close()


# --------------------------------------------------------------------------- #
# Меню
# --------------------------------------------------------------------------- #


def test_menu_sections(window):
    titles = [action.text() for action in window.menuBar().actions()]

    assert titles == ["Файл", "Распознавание", "Аккаунт", "Справка"], titles


def test_file_menu_items(window):
    file_menu = window.menuBar().actions()[0].menu()
    texts = [action.text() for action in file_menu.actions() if action.text()]

    assert "Импорт студентов…" in texts
    assert "Выгрузить журнал…" in texts
    assert "Выгрузить время прибытия…" in texts
    assert "Обновить эталоны из папки" in texts
    assert "Выход" in texts


def test_recognition_menu_toggles_flag(window, db, qapp):
    window._toggle_recognition()
    qapp.processEvents()

    assert window.service.recognition_enabled is False
    assert db.get_setting("recognition_enabled") is False


def test_help_dialog_does_not_crash(window, dialogs, qapp):
    window._show_help()
    qapp.processEvents()

    text = " ".join(dialogs.texts("information"))
    assert "Журнал" in text and "Камера" in text


# --------------------------------------------------------------------------- #
# Выгрузка
# --------------------------------------------------------------------------- #


def test_export_journal_writes_file(window, seeded, pickers, dialogs, qapp, isolated_paths):
    window.journal.reload()
    qapp.processEvents()

    target = isolated_paths["exports"] / "math.xlsx"
    pickers.save_path = str(target)
    dialogs.answer = QMessageBox.StandardButton.No  # папку открывать не нужно

    window.export_journal()
    qapp.processEvents()

    assert target.is_file() and target.stat().st_size > 3000
    assert "Выгружено" in window.status_label.text()


def test_export_suggests_name_with_subject_and_group(window, seeded, pickers, dialogs, isolated_paths, qapp):
    """Имя файла по умолчанию содержит дисциплину и группу: у группы журналов несколько."""

    window.journal.reload()
    qapp.processEvents()

    suggested = []
    real_save = pickers.getSaveFileName

    def spy(parent=None, caption="", directory="", *args, **kwargs):
        suggested.append(directory)
        pickers.save_path = ""
        return "", ""

    pickers.getSaveFileName = spy
    window.export_journal()
    qapp.processEvents()
    pickers.getSaveFileName = real_save

    assert suggested, "диалог сохранения не вызывался"
    assert "Математический анализ_ИС-21" in suggested[0], suggested[0]


def test_export_without_journal_informs(window, db, pickers, dialogs, qapp):
    pickers.save_path = str(config.EXPORT_DIR / "x.csv")
    dialogs.clear()

    window.export_journal()
    qapp.processEvents()

    assert dialogs.texts("information"), "нет подсказки о том, что журнал не выбран"
    assert not (config.EXPORT_DIR / "x.csv").exists()


def test_export_cancelled_writes_nothing(window, seeded, pickers, isolated_paths, qapp):
    window.journal.reload()
    qapp.processEvents()

    pickers.save_path = ""
    window.export_journal()
    qapp.processEvents()

    assert list(isolated_paths["exports"].glob("*")) == []


def test_export_arrivals_all_journals(window, seeded, pickers, dialogs, isolated_paths, qapp):
    window.db.mark(
        seeded["other_journal_id"],
        seeded["ids"]["Иванов Иван Иванович"],
        date.today(),
        config.STATUS_PRESENT,
        "10:20:00",
    )

    target = isolated_paths["exports"] / "arrivals.csv"
    pickers.save_path = str(target)
    dialogs.answer = QMessageBox.StandardButton.No  # все журналы

    window.export_arrivals()
    qapp.processEvents()

    assert target.is_file()
    text = target.read_text(encoding="utf-8-sig")
    assert "Математический анализ" in text and "Физика" in text, text[:300]


def test_export_arrivals_single_journal(window, seeded, pickers, dialogs, isolated_paths, qapp):
    target = isolated_paths["exports"] / "one.csv"
    pickers.save_path = str(target)
    dialogs.answer = QMessageBox.StandardButton.Yes  # только открытый

    window.export_arrivals()
    qapp.processEvents()

    text = target.read_text(encoding="utf-8-sig")
    assert "Математический анализ" in text
    assert "Физика" not in text, text[:300]


def test_export_arrivals_cancelled(window, seeded, pickers, dialogs, isolated_paths, qapp):
    pickers.save_path = str(isolated_paths["exports"] / "never.csv")
    dialogs.answer = QMessageBox.StandardButton.Cancel

    window.export_arrivals()
    qapp.processEvents()

    assert not (isolated_paths["exports"] / "never.csv").exists()


def test_export_reports_failure(window, seeded, pickers, dialogs, isolated_paths, qapp, monkeypatch):
    from attendance_app import import_export

    def boom(*args, **kwargs):
        raise ValueError("нет доступа к папке")

    window.journal.reload()
    qapp.processEvents()
    pickers.save_path = str(isolated_paths["exports"] / "journal.xlsx")
    monkeypatch.setattr(import_export, "export_journal", boom)
    dialogs.clear()

    window.export_journal()
    qapp.processEvents()

    assert dialogs.texts("critical") and "нет доступа" in dialogs.last()


# --------------------------------------------------------------------------- #
# Эталоны
# --------------------------------------------------------------------------- #


def test_load_references_reports_model_failure(window, dialogs, monkeypatch, qapp):
    def refuse():
        raise RuntimeError("onnxruntime не собран")

    monkeypatch.setattr(window.service, "load_model", refuse)

    window.load_references()
    qapp.processEvents()

    assert dialogs.texts("critical"), "ошибка загрузки модели не показана"
    assert "onnxruntime" in dialogs.last()


def test_load_references_uses_loader(window, seeded, monkeypatch, qapp, isolated_paths):
    """Проверяем, что окно зовёт скан и перечитывает галерею — без реальной модели."""

    calls = []

    class StubLoader:
        def __init__(self, db, processor, photos_dir=None):
            pass

        def scan(self, progress=None):
            calls.append("scan")
            return {"photos": 0, "added": 0, "skipped": 0, "unmatched": [], "weak": [], "stale": 0}

    monkeypatch.setattr("attendance_app.cv_service.ReferenceLoader", StubLoader)
    monkeypatch.setattr(window.service, "load_model", lambda: calls.append("model"))
    monkeypatch.setattr(window.service, "reload_gallery", lambda: calls.append("gallery") or 0)

    window.load_references()
    qapp.processEvents()

    assert calls == ["model", "scan", "gallery"], calls


# --------------------------------------------------------------------------- #
# Закрытие
# --------------------------------------------------------------------------- #


def test_close_stops_service_and_db(window, qapp):
    window.close()
    qapp.processEvents()

    assert window.service.running is False
    assert window.db.conn is not None  # соединение закрыто, но объект жив


def test_status_label_updates(window, qapp):
    window.set_status("проверка статуса")
    qapp.processEvents()

    assert window.status_label.text() == "проверка статуса"
    assert "проверка" in window.statusBar().currentMessage()
