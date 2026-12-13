"""Переход к эталону по клику на ФИО и работа с shell.

Фикстура launches глушит только точки запуска (os.startfile, subprocess,
проводник), поэтому open_file / show_in_folder / форма команды проверяются
настоящим кодом: именно форма команды и была дефектом.
"""

import subprocess

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from attendance_app import config, viewer

EMBEDDING = np.ones(512, dtype=np.float32) / np.sqrt(512)


@pytest.fixture
def etalons(db, seeded, make_image, isolated_paths):
    """Два эталона Иванова в базе (в обратном порядке вставки) и файл Петра."""

    ivan = seeded["ids"]["Иванов Иван Иванович"]
    petr = seeded["ids"]["Петров Пётр Петрович"]

    make_image("Иванов Иван Иванович 2.png")
    make_image("Иванов Иван Иванович 10.jpg")
    make_image("Петров Пётр Петрович.jpeg")
    make_image("Иванов Иван Ивановичевич.jpg")  # похоже, но не то же имя
    (isolated_paths["photos"] / "Иванов Иван Иванович.txt").write_text("не картинка", encoding="utf-8")

    db.add_reference(ivan, "Иванов Иван Иванович 10.jpg", EMBEDDING, 120)
    db.add_reference(ivan, "Иванов Иван Иванович 2.png", EMBEDDING, 130)

    return {"ivan": ivan, "petr": petr, "photos": isolated_paths["photos"]}


# --------------------------------------------------------------------------- #
# Поиск файлов
# --------------------------------------------------------------------------- #


def test_first_reference_is_natural_order(etalons, db):
    """«2» раньше «10» — как в проводнике, а не как в лексикографии.

    Иначе «первый эталон» не совпадал бы с первым файлом, который видит человек.
    """

    files = viewer.reference_files(db, etalons["ivan"])

    assert [p.name for p in files] == [
        "Иванов Иван Иванович 2.png",
        "Иванов Иван Иванович 10.jpg",
    ], files


def test_reference_order_is_stable(etalons, db):
    assert viewer.reference_files(db, etalons["ivan"]) == viewer.reference_files(db, etalons["ivan"])


def test_reference_found_by_file_name_without_db(etalons, db):
    """Файл лежит в папке, но в базе его нет — кликнуть всё равно можно."""

    assert [p.name for p in viewer.reference_files(db, etalons["petr"])] == [
        "Петров Пётр Петрович.jpeg"
    ]


def test_translit_file_from_db_is_used(db, etalons):
    """Реальный случай: файл «kuznetsov_pavel.jpg», ФИО кириллицей.

    Имя не совпадает, но запись в БД указывает на файл — клик обязан открыть его.
    """

    lonely = db.add_student("Кузнецов Павел Михайлович", "23-ИСбо-4б")
    (etalons["photos"] / "kuznetsov_pavel.jpg").write_bytes(b"\xff\xd8\xff\xd0fake")
    db.add_reference(lonely, "kuznetsov_pavel.jpg", EMBEDDING, 110)

    assert [p.name for p in viewer.reference_files(db, lonely)] == ["kuznetsov_pavel.jpg"]


def test_translit_does_not_match_cyrillic_name(etalons, db):
    """Нормализация не перекодирует кириллицу в латиницу — это не опечатка кода."""

    (etalons["photos"] / "ivanov_ivan_ivanovich.jpg").write_bytes(b"\xff\xd8\xff\xd0fake")
    names = [p.name for p in viewer.reference_files(db, etalons["ivan"])]

    assert "ivanov_ivan_ivanovich.jpg" not in names, names


def test_non_images_and_similar_names_ignored(etalons, db):
    names = [p.name for p in viewer.reference_files(db, etalons["ivan"])]

    assert all(not name.endswith(".txt") for name in names), names
    assert "Иванов Иван Ивановичевич.jpg" not in names, names


def test_missing_file_in_db_is_skipped(db, etalons):
    """Запись есть, файла нет: молча открывать несуществующий путь нельзя."""

    ghost = db.add_student("Призраков Пётр", "ИС-21")
    db.add_reference(ghost, "нет_такого.jpg", EMBEDDING, 100)

    assert viewer.reference_files(db, ghost) == []


def test_no_files_and_unknown_student(db, etalons):
    lonely = db.add_student("Пустов Пётр Петрович", "ИС-99")

    assert viewer.reference_files(db, lonely) == []
    assert viewer.reference_files(db, 999999) == []


# --------------------------------------------------------------------------- #
# Открытие из интерфейса
# --------------------------------------------------------------------------- #


def test_name_cell_carries_student_id(window, etalons, qapp):
    window.journal.reload()
    qapp.processEvents()

    row = next(
        index for index in range(window.journal.table.rowCount())
        if window.journal.table.item(index, 1).text().startswith("Иванов")
    )

    assert window.journal.table.item(row, 1).data(Qt.ItemDataRole.UserRole) == etalons["ivan"]


def test_double_click_on_name_opens_reference(window, etalons, launches, qapp):
    window.journal.reload()
    qapp.processEvents()

    row = next(
        index for index in range(window.journal.table.rowCount())
        if window.journal.table.item(index, 1).text().startswith("Иванов")
    )

    window.journal._on_double_click(window.journal.table.item(row, 1))

    assert launches.started, "двойной клик по ФИО ничего не открыл"
    path, operation = launches.started[-1]
    assert path.name == "Иванов Иван Иванович 2.png"
    assert operation is None, "обычное открытие не должно требовать openas"


def test_double_click_on_date_does_not_open(window, etalons, launches, qapp):
    """Клик по дате остаётся правкой отметки, а не переходом к фото."""

    window.journal.reload()
    qapp.processEvents()

    item = window.journal.table.item(0, 2)
    assert item is not None and item.data(Qt.ItemDataRole.UserRole + 1)

    window.journal._on_double_click(item)

    assert not launches.started


def test_feed_click_opens_and_other_columns_do_not(window, seeded, etalons, launches, qapp):
    camera = window.camera
    camera.feed.setRowCount(0)
    camera.on_event({
        "journal_id": seeded["journal_id"],
        "journal": "тест",
        "student_id": etalons["ivan"],
        "name": "Иванов Иван Иванович",
        "status": config.STATUS_PRESENT,
        "arrival": "09:00:00",
        "lesson": 1,
    })
    qapp.processEvents()

    named = camera.feed.item(0, 1)
    assert named.data(Qt.ItemDataRole.UserRole) == etalons["ivan"]

    camera._on_reference_click(named)
    assert launches.started, "клик в ленте не открыл эталон"

    launches.started.clear()
    camera._on_reference_click(camera.feed.item(0, 2))
    assert not launches.started, "клик по статусу открыл фото"


def test_choose_app_requests_openas(window, etalons, launches):
    window.open_reference(etalons["ivan"], choose_app=True)

    assert launches.started[-1][1] == "openas"


def test_status_reports_opened_file(window, etalons, launches):
    window.open_reference(etalons["ivan"])

    assert "Иванов Иван Иванович 2.png" in window.status_label.text()


def test_no_reference_asks_about_folder(window, db, launches, dialogs):
    lonely = db.add_student("Пустов Пётр", "ИС-99")
    dialogs.answer = QMessageBox.StandardButton.No
    dialogs.clear()

    window.open_reference(lonely)

    assert not launches.started, "открылся файл, которого нет"
    assert any("нет фотографии" in text for text in dialogs.texts("question")), dialogs.calls


def test_no_reference_can_open_folder(window, db, launches, dialogs):
    lonely = db.add_student("Пустов Пётр", "ИС-99")
    dialogs.answer = QMessageBox.StandardButton.Yes

    window.open_reference(lonely)

    assert launches.explorer == [config.PHOTOS_DIR], launches.explorer


# --------------------------------------------------------------------------- #
# Меню
# --------------------------------------------------------------------------- #


def test_menu_lists_all_references(window, etalons):
    actions = [a.text() for a in window.build_reference_menu(etalons["ivan"]).actions() if a.text()]

    assert any(text.startswith("Открыть эталон — ") and "2.png" in text for text in actions), actions
    assert "Выбрать приложение…" in actions, actions
    assert "Открыть Иванов Иван Иванович 10.jpg" in actions, actions
    assert "Показать в папке" in actions, actions


def test_menu_without_references(window, db):
    lonely = db.add_student("Пустов Пётр", "ИС-99")
    menu = window.build_reference_menu(lonely)
    actions = [a for a in menu.actions() if a.text()]
    texts = [a.text() for a in actions]

    assert "Эталонов нет" in texts, texts
    assert "Выбрать приложение…" not in texts, texts
    assert texts.count("Открыть папку эталонов") == 1, f"дубль пункта меню: {texts}"

    disabled = [a for a in actions if a.text() == "Эталонов нет"]
    assert disabled and not disabled[0].isEnabled()


# --------------------------------------------------------------------------- #
# Форма команды проводника — исторический баг «открываются Документы»
# --------------------------------------------------------------------------- #


@pytest.mark.windows
def test_explorer_select_command_quoting(etalons):
    path = etalons["photos"] / "Иванов Иван Иванович 2.png"
    command = viewer.explorer_select_command(path)

    # Кавычки ВНУТРИ аргумента: explorer.exe /select,"путь"
    assert command == f'explorer.exe /select,"{path}"', command
    assert command.startswith('explorer.exe /select,"')


@pytest.mark.windows
def test_list_form_is_broken_and_must_not_be_used(etalons):
    """Список аргументов ставит кавычку ДО переключателя — проводник его не видит.

    Из-за этого «Показать в папке» открывало «Документы».
    """

    path = etalons["photos"] / "Иванов Иван 2.png"
    broken = subprocess.list2cmdline(["explorer", f"/select,{path}"])

    assert '"/select,' in broken, broken
    assert broken != viewer.explorer_select_command(path)


@pytest.mark.windows
def test_show_in_folder_passes_single_string(launches, etalons):
    path = etalons["photos"] / "Иванов Иван Иванович 2.png"
    launches.spawned.clear()

    assert viewer.show_in_folder(path) is None
    assert len(launches.spawned) == 1
    assert isinstance(launches.spawned[0], str), "список аргументов ломает форму команды"
    assert launches.spawned[0] == viewer.explorer_select_command(path)


@pytest.mark.windows
def test_show_in_folder_rejects_missing_file(launches, etalons):
    launches.spawned.clear()
    error = viewer.show_in_folder(etalons["photos"] / "нет.jpg")

    assert error and "не найден" in error
    assert not launches.spawned, "проводник запущен для несуществующего файла"


@pytest.mark.windows
def test_open_as_dialog_falls_back_to_rundll(launches, monkeypatch, etalons):
    """Глагола openas в реестре может не быть — тогда нужен OpenAs_RunDLLW.

    Проверено живьём: rundll32 shell32.dll,OpenAs_RunDLLW показывает выбор
    приложений Windows 10, а os.startfile(..., 'openas') падает с WinError 1155.
    """

    path = etalons["photos"] / "Иванов Иван Иванович 2.png"
    launches.spawned.clear()

    def refuse(file, operation=None):
        raise FileNotFoundError(2, "No such file or directory")

    monkeypatch.setattr(viewer.os, "startfile", refuse)

    assert viewer.open_as_dialog(path) is None
    args = launches.spawned[-1]
    assert args[0] == "rundll32.exe"
    assert args[1] == "shell32.dll,OpenAs_RunDLLW"
    # Путь — ОДНИМ элементом: list2cmdline закроет его сам, пробелы не разобьют.
    assert args[2] == str(path) and len(args) == 3


@pytest.mark.windows
def test_open_as_dialog_prefers_startfile(launches, etalons):
    path = etalons["photos"] / "Иванов Иван Иванович 2.png"
    launches.spawned.clear()
    launches.started.clear()

    assert viewer.open_as_dialog(path) is None
    assert launches.started == [(path, "openas")]
    assert not launches.spawned, "rundll32 вызван при рабочем openas"


def test_open_file_reports_error_without_crash(launches, etalons):
    """Отсутствующая ассоциация — OSError, его надо вернуть текстом, а не уронить окно."""

    launches.error = "нет ассоциации"
    path = etalons["photos"] / "Иванов Иван Иванович 2.png"

    error = viewer.open_file(path)

    assert error and "OSError" in error


# --------------------------------------------------------------------------- #
# Ошибка открытия не должна подменять действие
# --------------------------------------------------------------------------- #


def test_failure_does_not_silently_open_folder(window, etalons, dialogs, launches, monkeypatch):
    """Раньше «Выбрать приложение…» при отказе тихо открывало проводник.

    Теперь без согласия не делается ничего: пункт не подменяет сам себя.
    Отказ открывания моделируем у open_file — у open_as_dialog есть рабочий
    запасной путь через rundll32, и на нём ветка ошибки не проверяется.
    """

    from attendance_app import viewer

    monkeypatch.setattr(viewer, "open_file", lambda path, operation=None: "OSError: нет ассоциации")
    launches.spawned.clear()
    dialogs.answer = QMessageBox.StandardButton.No
    dialogs.clear()

    window.open_reference(etalons["ivan"], choose_app=True)

    assert not launches.spawned, "проводник запущен без согласия"
    assert any("Показать файл в папке" in text for text in dialogs.texts("question")), dialogs.calls


def test_failure_with_consent_shows_file(window, etalons, dialogs, launches, monkeypatch):
    from attendance_app import viewer

    monkeypatch.setattr(viewer, "open_file", lambda path, operation=None: "OSError: нет ассоциации")
    launches.spawned.clear()
    dialogs.answer = QMessageBox.StandardButton.Yes

    window.open_reference(etalons["ivan"], choose_app=True)

    assert len(launches.spawned) == 1, launches.spawned
    command = launches.spawned[0]
    # Форма команды проводника: /select,"путь" кавычками внутри аргумента.
    assert isinstance(command, str) and command.startswith('explorer.exe /select,"'), command
    assert "Иванов Иван Иванович 2.png" in command
