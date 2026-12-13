"""Вкладка журнала: выбор журнала, колонки-даты, ручная правка ячеек.

Модальные диалоги и QMessageBox заглушены фикстурами stub_dialogs/dialogs —
реальный exec() под тестом не проходит никогда.
"""

from datetime import date, timedelta

import pytest
from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import QMessageBox

from attendance_app import config
from attendance_app.ui import journal_tab

ROLE_STUDENT = Qt.ItemDataRole.UserRole
ROLE_DATE = Qt.ItemDataRole.UserRole + 1


@pytest.fixture
def journal_window(window, seeded, qapp):
    """Окно с наполненной базой и открытым журналом дисциплины."""

    window.journal.reload()
    qapp.processEvents()

    return window


def column_of(tab, day):
    return 2 + tab.dates.index(day)


# --------------------------------------------------------------------------- #
# Разметка таблицы
# --------------------------------------------------------------------------- #


def test_rows_are_group_students(journal_window, seeded):
    assert journal_window.journal.journal_id == seeded["journal_id"]
    assert journal_window.journal.table.rowCount() == 3


def test_columns_are_dates(journal_window, seeded):
    table = journal_window.journal.table
    headers = [table.horizontalHeaderItem(index).text() for index in range(table.columnCount())]

    assert headers[:2] == ["Группа", "ФИО"]
    assert len(headers) == 2 + len(seeded["days"])
    # Сегодня в выборке нет (даты фикстуры — today-6/-4/-2), поэтому все подписи
    # вида дд.мм.
    assert all(len(value) == 5 and value[2] == "." for value in headers[2:]), headers


def test_name_cell_carries_student_id(journal_window, seeded):
    item = journal_window.journal.table.item(0, 1)

    assert item.data(ROLE_STUDENT) == seeded["ids"][item.text()]


def test_label_cells_are_not_editable(journal_window):
    for column in (0, 1):
        flags = journal_window.journal.table.item(0, column).flags()
        assert not flags & Qt.ItemFlag.ItemIsEditable


def test_date_cell_carries_date(journal_window, seeded):
    item = journal_window.journal.table.item(0, 2)

    assert item.data(ROLE_DATE) == seeded["days"][0].isoformat()


def test_status_colors(journal_window, seeded):
    """Ячейка раскрашена по статусу — иначе таблица читается как набор знаков."""

    cells = {
        item.data(ROLE_STUDENT): item for item in
        (journal_window.journal.table.item(row, 2) for row in range(3))
    }
    painted = [cells[key].background().color().name() for key in cells]

    assert all(color != "" for color in painted)
    assert set(painted) <= {value.name() for value in journal_tab.COLORS.values()}


# --------------------------------------------------------------------------- #
# Выбор журнала
# --------------------------------------------------------------------------- #


def test_switching_journal_changes_rows_and_target(journal_window, seeded, qapp):
    box = journal_window.journal.journal_box

    box.setCurrentIndex(box.findData(seeded["second_journal_id"]))
    qapp.processEvents()

    assert journal_window.journal.table.rowCount() == 2
    assert journal_window.service.journal_id == seeded["second_journal_id"]


def test_journal_box_labels_show_counters(journal_window, seeded):
    index = journal_window.journal.journal_box.findData(seeded["journal_id"])
    label = journal_window.journal.journal_box.itemText(index)

    assert "Математический анализ" in label and "ИС-21" in label, label
    assert "отметок" in label, label


def test_no_journal_means_empty_table(window, db, qapp):
    assert window.journal.journal_id is None
    assert window.journal.table.rowCount() == 0
    assert "Журналов нет" in window.status_label.text() or "создать" in window.status_label.text()


def test_journal_title_format(journal_window, seeded):
    assert journal_window.journal.journal_title == "Математический анализ — ИС-21"


def test_bind_service_journal_syncs(window, db, seeded, qapp):
    """Цель отметок камеры обязана совпадать с открытым журналом."""

    db.add_journal("Химия", "ИС-21")
    window.journal.reload()
    window.journal.journal_box.setCurrentIndex(
        window.journal.journal_box.findData(seeded["other_journal_id"])
    )
    qapp.processEvents()
    window.journal.bind_service_journal()

    assert window.service.journal_id == seeded["other_journal_id"]


# --------------------------------------------------------------------------- #
# Ручная правка
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "raw, status, arrival",
    [
        ("+", config.STATUS_PRESENT, ""),
        ("-", config.STATUS_ABSENT, ""),
        ("О", config.STATUS_LATE, ""),
        ("опоздал", config.STATUS_LATE, ""),
        ("пришёл", config.STATUS_PRESENT, ""),
        ("+ 10:20", config.STATUS_PRESENT, "10:20:00"),
        ("О 09:15:30", config.STATUS_LATE, "09:15:30"),
        ("10:20", config.STATUS_PRESENT, "10:20:00"),
        ("", config.STATUS_ABSENT, ""),
    ],
)
def test_parse_cell_accepts(journal_window, raw, status, arrival):
    assert journal_tab.parse_cell(raw) == (status, arrival), raw


@pytest.mark.parametrize("raw", ["abc", "кряква", "5", "привет", "отлично", "х"])
def test_parse_cell_rejects(journal_window, raw):
    """Обычные слова не должны засчитываться как отметки.

    Префикс «пр» ловил «привет» и ставил присутствие тому, кого на паре не было.
    """

    assert journal_tab.parse_cell(raw)[0] is None, raw


def test_parse_cell_last_token_wins(journal_window):
    """Несколько знаков в одной ячейке: правый перекрывает левый."""

    assert journal_tab.parse_cell("+ -") == (config.STATUS_ABSENT, "")


@pytest.mark.parametrize(
    "value, expected",
    [("09:15", "09:15:00"), ("9:15", "09:15:00"), ("08:30:00", "08:30:00"), ("23:59:59", "23:59:59")],
)
def test_normalize_time(journal_window, value, expected):
    assert journal_tab.normalize_time(value) == expected


@pytest.mark.parametrize(
    "value",
    ["", "9", "чч:мм", "09:70", "09:15:99", "24:00", "25:10", "09:15:100", "1:2:3:4"],
)
def test_normalize_time_rejects(journal_window, value):
    """Синтаксис ещё не значит «такое время бывает»: 09:70 уходило в журнал."""

    assert journal_tab.normalize_time(value) is None, value


def test_typing_plus_marks_present(journal_window, seeded, qapp):
    table = journal_window.journal.table
    item = table.item(0, 2)
    student_id = item.data(ROLE_STUDENT)
    day = date.fromisoformat(item.data(ROLE_DATE))

    item.setText("+")
    qapp.processEvents()

    mark = journal_window.db.get_mark(seeded["journal_id"], student_id, day)
    assert mark["status"] == config.STATUS_PRESENT
    assert mark["manual"] == 1


def test_typing_garbage_is_rejected(journal_window, seeded, dialogs, qapp):
    table = journal_window.journal.table
    item = table.item(0, 2)
    student_id = item.data(ROLE_STUDENT)
    day = date.fromisoformat(item.data(ROLE_DATE))
    before = journal_window.db.get_mark(seeded["journal_id"], student_id, day)

    item.setText("кряква")
    qapp.processEvents()

    assert dialogs.texts("warning"), "мусор принят молча"
    after = journal_window.db.get_mark(seeded["journal_id"], student_id, day)
    assert (after["status"], after["arrival_time"]) == (before["status"], before["arrival_time"])


def test_apply_writes_status_and_time(journal_window, seeded, qapp):
    table = journal_window.journal.table
    table.setCurrentCell(0, 2)
    item = table.item(0, 2)
    student_id = item.data(ROLE_STUDENT)
    day = date.fromisoformat(item.data(ROLE_DATE))

    journal_window.journal.status_box.setCurrentIndex(
        journal_window.journal.status_box.findData(config.STATUS_LATE)
    )
    journal_window.journal.time_edit.setCurrentText("10:20")
    journal_window.journal._on_apply()
    qapp.processEvents()

    mark = journal_window.db.get_mark(seeded["journal_id"], student_id, day)
    assert mark["status"] == config.STATUS_LATE
    assert mark["arrival_time"] == "10:20:00"
    assert mark["manual"] == 1


def test_apply_rejects_bad_time(journal_window, seeded, dialogs, qapp):
    table = journal_window.journal.table
    table.setCurrentCell(0, 2)
    item = table.item(0, 2)
    student_id = item.data(ROLE_STUDENT)
    day = date.fromisoformat(item.data(ROLE_DATE))
    before = journal_window.db.get_mark(seeded["journal_id"], student_id, day)["status"]

    journal_window.journal.time_edit.setCurrentText("уже не время")
    journal_window.journal._on_apply()
    qapp.processEvents()

    assert dialogs.texts("warning"), "плохое время принято молча"
    assert journal_window.db.get_mark(seeded["journal_id"], student_id, day)["status"] == before


def test_clear_removes_mark_and_cache(journal_window, seeded, qapp):
    """Снятие сегодняшней отметки чистит кэш «уже отмечен».

    Для прошлой даты кэш не существует (он только за сегодня), поэтому и
    forget_mark там намеренно ничего не делает.
    """

    table = journal_window.journal.table
    table.setCurrentCell(0, 2)
    item = table.item(0, 2)
    student_id = item.data(ROLE_STUDENT)
    today = date.today()

    journal_window.db.mark(seeded["journal_id"], student_id, today, config.STATUS_PRESENT, "09:00:00")
    journal_window.service._marked_today = {(seeded["journal_id"], student_id)}

    day = date.fromisoformat(item.data(ROLE_DATE))
    journal_window.journal.table.setCurrentCell(0, column_of(journal_window.journal, day))
    journal_window.journal._on_clear()
    qapp.processEvents()

    assert journal_window.db.get_mark(seeded["journal_id"], student_id, day) is None

    # Снятие сегодняшней отметки освобождает кэш.
    journal_window.service._marked_today = {(seeded["journal_id"], student_id)}
    journal_window.journal.table.setCurrentCell(0, column_of(journal_window.journal, today) if today in journal_window.journal.dates else 2)
    if today in journal_window.journal.dates:
        journal_window.journal._on_clear()
        qapp.processEvents()
        assert (seeded["journal_id"], student_id) not in journal_window.service._marked_today


def test_forget_mark_ignores_past_days(service, seeded):
    """Кэш относится к сегодняшнему дню: прошлые отметки его не касаются.

    Без выбранного журнала forget_mark тоже ничего не делает — нечего и снимать.
    """

    past = date.today() - timedelta(days=5)
    service.set_journal(seeded["journal_id"])
    service._marked_today = {(seeded["journal_id"], 1)}

    service.forget_mark(1, past)
    assert service._marked_today == {(seeded["journal_id"], 1)}

    service.forget_mark(1, date.today())
    assert service._marked_today == set()


def test_forget_mark_without_journal_is_noop(service, seeded):
    service.set_journal(None)
    service._marked_today = {(seeded["journal_id"], 1)}

    service.forget_mark(1, date.today())
    assert service._marked_today == {(seeded["journal_id"], 1)}


def test_selection_survives_reload(journal_window, seeded, qapp):
    """После перестройки таблицы выделение возвращается.

    Иначе «Применить» нельзя нажать дважды: правка вызывает reload(), ячейка
    пересоздаётся, и вторая правка ушла бы в никуда.
    """

    table = journal_window.journal.table
    table.setCurrentCell(1, 3)
    wanted = table.currentRow(), table.currentColumn()

    journal_window.journal.reload()
    qapp.processEvents()

    assert (table.currentRow(), table.currentColumn()) == wanted


def test_select_updates_editor_fields(journal_window, seeded, qapp):
    table = journal_window.journal.table
    table.setCurrentCell(0, 2)
    qapp.processEvents()

    assert "—" in journal_window.journal.cell_info.text()
    assert journal_window.journal.cell_info.text() != "Ячейка не выбрана"


def test_actions_without_journal_are_blocked(window, db, dialogs, qapp):
    """Действия без выбранного журнала не пишут в пустоту."""

    dialogs.clear()
    window.journal._on_apply()
    window.journal._on_clear()
    window.journal._on_add_day()
    window.journal._on_remove_day()
    qapp.processEvents()

    assert dialogs.texts("information"), "нет подсказки о том, что журнал не выбран"
    assert db.record_count() == 0


# --------------------------------------------------------------------------- #
# Колонки-даты
# --------------------------------------------------------------------------- #


def test_add_future_day_widens_period(journal_window, seeded, stub_dialogs, qapp):
    journal = journal_window.journal
    since_before = journal.since.date().toPython()
    future = date.today() + timedelta(days=2)

    stub_dialogs["day"].days = [future]
    journal._on_add_day()
    qapp.processEvents()

    assert future in journal.dates
    assert journal.until.date().toPython() >= future, "период не расширен — столбец не видно"
    assert journal.since.date().toPython() == since_before, "нижняя граница задета зря"


def test_add_day_dialog_cancelled_changes_nothing(journal_window, stub_dialogs, qapp):
    before = list(journal_window.journal.dates)

    stub_dialogs["day"].days = [date.today() + timedelta(days=9)]
    stub_dialogs["day"].accepted = False
    journal_window.journal._on_add_day()
    qapp.processEvents()

    assert journal_window.journal.dates == before


def test_add_batch_of_days(journal_window, seeded, stub_dialogs, qapp):
    block = [date.today() + timedelta(days=offset) for offset in range(3, 8)]

    stub_dialogs["day"].days = block
    journal_window.journal._on_add_day()
    qapp.processEvents()

    assert all(day in journal_window.journal.dates for day in block)
    assert journal_window.db.registered_days(seeded["journal_id"])


def test_add_existing_day_reports(journal_window, seeded, stub_dialogs, dialogs, qapp):
    dialogs.clear()
    stub_dialogs["day"].days = [seeded["days"][0]]
    journal_window.journal._on_add_day()
    qapp.processEvents()

    assert dialogs.texts("information"), "о повторе не сообщено"


def test_add_past_day_moves_lower_bound(journal_window, stub_dialogs, qapp):
    past = date.today() - timedelta(days=40)

    stub_dialogs["day"].days = [past]
    journal_window.journal._on_add_day()
    qapp.processEvents()

    assert past in journal_window.journal.dates
    assert journal_window.journal.since.date().toPython() <= past


def test_days_are_per_journal(journal_window, seeded, stub_dialogs, qapp):
    """Даты принадлежат журналу: добавленные в одном не появляются в другом."""

    day = date.today() + timedelta(days=11)
    stub_dialogs["day"].days = [day]
    journal_window.journal._on_add_day()
    qapp.processEvents()

    assert day in journal_window.journal.dates
    assert day not in journal_window.db.registered_days(seeded["second_journal_id"])


def test_remove_day_clears_marks_only_here(journal_window, seeded, dialogs, qapp):
    journal = journal_window.journal
    day = seeded["days"][0]
    student_id = journal.table.item(0, 2).data(ROLE_STUDENT)
    other_days_before = journal.db.registered_days(seeded["other_journal_id"])

    journal.table.setCurrentCell(0, column_of(journal, day))
    dialogs.answer = QMessageBox.StandardButton.Yes
    journal._on_remove_day()
    qapp.processEvents()

    assert day not in journal.dates
    assert journal.db.get_mark(seeded["journal_id"], student_id, day) is None
    # Чужой журнал не затронут.
    assert journal.db.registered_days(seeded["other_journal_id"]) == other_days_before


def test_remove_day_cancelled(journal_window, seeded, dialogs, qapp):
    journal = journal_window.journal
    journal.table.setCurrentCell(0, 2)
    dialogs.answer = QMessageBox.StandardButton.No

    journal._on_remove_day()
    qapp.processEvents()

    assert len(journal.dates) == len(seeded["days"])


def test_remove_day_needs_selection(journal_window, dialogs, qapp):
    dialogs.clear()
    journal_window.journal.table.clearSelection()
    journal_window.journal.table.setCurrentCell(-1, -1)
    journal_window.journal._on_remove_day()
    qapp.processEvents()

    assert dialogs.texts("information")


def test_add_day_needs_students(journal_window, db, dialogs, qapp):
    """Пустая группа: столбец создать можно, но он будет бесполезен."""

    journal_id = db.add_journal("Химия", "Пустая-группа")
    journal_window.journal.reload()
    journal_window.journal.journal_box.setCurrentIndex(journal_window.journal.journal_box.findData(journal_id))
    qapp.processEvents()

    dialogs.clear()
    journal_window.journal._on_add_day()
    qapp.processEvents()

    assert dialogs.texts("information"), "нет предупреждения про пустую группу"


# --------------------------------------------------------------------------- #
# Сводка
# --------------------------------------------------------------------------- #


def test_summary_counts(journal_window, seeded, qapp):
    journal_window.journal.reload()
    qapp.processEvents()

    text = journal_window.status_label.text()

    assert "Математический анализ" in text
    assert "опозданий" in text
