"""Вкладка журнала: таблица «студенты × даты» со значениями + / -."""

from __future__ import annotations

import re
from datetime import date

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDateEdit,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import config

COLORS = {
    status: QColor(hex_value) for status, hex_value in config.COLORS.items()
}

ROLE_STUDENT = Qt.ItemDataRole.UserRole
ROLE_DATE = Qt.ItemDataRole.UserRole + 1

TIME_RE = re.compile(r"^\d{1,2}:\d{2}(:\d{2})?$")

# Что пользователь может напечатать в ячейке вместо «+»/«-».
STATUS_TOKENS = {
    "+": config.STATUS_PRESENT,
    "пр": config.STATUS_PRESENT,
    "пришел": config.STATUS_PRESENT,
    "пришёл": config.STATUS_PRESENT,
    "-": config.STATUS_ABSENT,
    "нет": config.STATUS_ABSENT,
    "о": config.STATUS_LATE,
    "оп": config.STATUS_LATE,
    "опозд": config.STATUS_LATE,
}


def is_time(value: str) -> bool:
    return bool(TIME_RE.match(value.strip()))


def normalize_time(value: str) -> str | None:
    """чч:мм -> чч:мм:сс, чтобы в БД лежал один формат."""

    value = value.strip()

    if not is_time(value):
        return None

    parts = value.split(":")

    if len(parts) == 2:
        parts.append("00")

    hours, minutes, seconds = parts

    return f"{int(hours):02d}:{int(minutes):02d}:{int(seconds):02d}"


def parse_cell(raw: str) -> tuple[str | None, str]:
    """Разбирает ввод в ячейке: «+», «-», «О 10:20», «09:15».

    Возвращает (статус, время). Статус None, если строку понять нельзя.
    Время без отметки означает присутствие — так быстрее вводить вручную.
    """

    text = (raw or "").strip().lower()

    if not text:
        return config.STATUS_ABSENT, ""

    tokens = re.split(r"[\s,;]+", text)
    status = None
    arrival = ""

    for token in tokens:
        if not token:
            continue

        if is_time(token):
            arrival = normalize_time(token) or ""
            continue

        matched = None

        for key, value in STATUS_TOKENS.items():
            if token == key or token.startswith(key):
                matched = value
                break

        if matched is None:
            return None, ""

        status = matched

    if status is None:
        status = config.STATUS_PRESENT if arrival else None

    return status, arrival


class JournalTab(QWidget):
    """Строки — студенты, столбцы — даты, ячейка — отметка и время прихода."""

    def __init__(self, window, parent=None):
        super().__init__(parent)

        self.window = window
        self.db = window.db
        self.dates: list[date] = []
        self.students: list = []
        self._loading = False

        self._build()
        self.reload()

    # ------------------------------------------------------------------ #
    # Разметка
    # ------------------------------------------------------------------ #

    def _build(self) -> None:
        root = QVBoxLayout(self)

        root.addLayout(self._filters_row())
        root.addWidget(self._table())
        root.addWidget(self._legend())
        root.addWidget(self._editor_box())

    def _filters_row(self) -> QHBoxLayout:
        row = QHBoxLayout()

        row.addWidget(QLabel("Группа:"))

        self.group_box = QComboBox()
        self.group_box.setMinimumWidth(150)
        self.group_box.currentIndexChanged.connect(self.reload)
        row.addWidget(self.group_box)

        row.addWidget(QLabel("Период:"))

        self.since = QDateEdit(QDate.currentDate().addDays(-30))
        self.until = QDateEdit(QDate.currentDate())

        for widget in (self.since, self.until):
            widget.setCalendarPopup(True)
            widget.setDisplayFormat("dd.MM.yyyy")
            widget.dateChanged.connect(self.reload)
            row.addWidget(widget)

        self.today_button = QPushButton("Сегодня")
        self.today_button.clicked.connect(self._on_today)
        row.addWidget(self.today_button)

        row.addStretch()

        self.add_day = QPushButton("Добавить дату")
        self.add_day.setToolTip("Создать столбец занятия, ещё без отметок.")
        self.add_day.clicked.connect(self._on_add_day)
        row.addWidget(self.add_day)

        self.remove_day = QPushButton("Удалить дату")
        self.remove_day.setToolTip("Убрать столбец и все отметки по нему.")
        self.remove_day.clicked.connect(self._on_remove_day)
        row.addWidget(self.remove_day)

        self.refresh_button = QPushButton("Обновить")
        self.refresh_button.clicked.connect(self.reload)
        row.addWidget(self.refresh_button)

        return row

    def _table(self) -> QTableWidget:
        self.table = QTableWidget(0, 0)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setDefaultSectionSize(72)
        self.table.horizontalHeader().setMinimumSectionSize(44)
        self.table.verticalHeader().setDefaultSectionSize(28)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        self.table.currentItemChanged.connect(self._on_select)
        self.table.itemChanged.connect(self._on_edit)

        return self.table

    def _legend(self) -> QLabel:
        legend = QLabel(
            "Двойной клик по ячейке — ручная правка: «+», «-», «О», "
            "время вида «09:15» или «+ 10:20». Жёлтым помечены опоздания."
        )
        legend.setWordWrap(True)

        font = QFont(legend.font())
        font.setPointSize(max(8, font.pointSize() - 1))
        legend.setFont(font)

        return legend

    def _editor_box(self) -> QGroupBox:
        box = QGroupBox("Правка выбранной ячейки")
        form = QFormLayout(box)

        self.status_box = QComboBox()

        for status in config.STATUS_ORDER:
            self.status_box.addItem(
                f"{config.STATUS_LABELS[status]} — {config.STATUS_NAMES[status]}",
                status,
            )

        form.addRow("Статус:", self.status_box)

        self.time_edit = QComboBox()
        self.time_edit.setEditable(True)
        self.time_edit.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.time_edit.addItems(["", "08:30:00", "09:00:00", "10:15:00", "11:55:00", "14:05:00"])
        form.addRow("Время прибытия (чч:мм:сс):", self.time_edit)

        buttons = QHBoxLayout()

        save = QPushButton("Применить")
        save.clicked.connect(self._on_apply)
        buttons.addWidget(save)

        clear = QPushButton("Очистить отметку")
        clear.clicked.connect(self._on_clear)
        buttons.addWidget(clear)

        buttons.addStretch()
        form.addRow(buttons)

        self.cell_info = QLabel("Ячейка не выбрана")
        self.cell_info.setWordWrap(True)
        form.addRow(self.cell_info)

        return box

    # ------------------------------------------------------------------ #
    # Данные
    # ------------------------------------------------------------------ #

    def reload(self) -> None:
        """Перерисовывает таблицу из БД. Вызывается и после отметок с камеры."""

        self._loading = True
        selected = self._current_key()

        try:
            group = self.group_box.currentData()
            since = self.since.date().toPython()
            until = self.until.date().toPython()

            students, dates, cells = self.db.journal(group_number=group, since=since, until=until)

            self.students = students
            self.dates = dates

            self._fill_groups(group)
            self._fill_table(students, dates, cells)
            self._update_summary(students, dates, cells)
        finally:
            self._loading = False

            # Не даём правке выделения замаскировать исходную ошибку.
            try:
                self._restore_key(selected)
            except RuntimeError:
                pass

    def _current_key(self):
        """(id студента, дата) выбранной ячейки — чтобы вернуть выделение после
        перестройки таблицы, иначе «Применить» нельзя нажать дважды подряд."""

        item = self.table.currentItem()

        if item is None or item.data(ROLE_DATE) is None:
            return None

        return item.data(ROLE_STUDENT), item.data(ROLE_DATE)

    def _restore_key(self, key) -> None:
        if key is None:
            return

        student_id, iso = key

        row = next(
            (index for index, student in enumerate(self.students) if student["id"] == student_id),
            None,
        )

        try:
            column = 2 + [item.isoformat() for item in self.dates].index(iso)
        except ValueError:
            return

        if row is None:
            return

        self.table.setCurrentCell(row, column)
        self._on_select(self.table.item(row, column), None)

    def _fill_groups(self, current) -> None:
        groups = self.db.groups()
        wanted = [("", "все группы")] + [(item, item) for item in groups]
        existing = [
            (self.group_box.itemData(index), self.group_box.itemText(index))
            for index in range(self.group_box.count())
        ]

        if existing == wanted:
            return

        self.group_box.blockSignals(True)
        self.group_box.clear()

        for data, label in wanted:
            self.group_box.addItem(label, data or None)

        self.group_box.setCurrentIndex(max(0, self.group_box.findData(current)))
        self.group_box.blockSignals(False)

    def _fill_table(self, students, dates, cells) -> None:
        self.table.blockSignals(True)
        self.table.clear()

        headers = ["Группа", "ФИО"] + [item.strftime("%d.%m") for item in dates]
        self.table.setColumnCount(len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        self.table.setRowCount(len(students))

        today = date.today()

        for column, day in enumerate(dates, start=2):
            header_item = self.table.horizontalHeaderItem(column)

            if header_item is not None and day == today:
                header_item.setBackground(QColor(214, 232, 255))
                header_item.setToolTip("сегодня")

        for row, student in enumerate(students):
            group = QTableWidgetItem(student["group_number"])
            group.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)

            name = QTableWidgetItem(student["full_name"])
            name.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            name.setToolTip(self._student_tooltip(student))

            self.table.setItem(row, 0, group)
            self.table.setItem(row, 1, name)

            for column, day in enumerate(dates, start=2):
                cell = cells.get((student["id"], day.isoformat()))
                self.table.setItem(row, column, self._cell_item(student["id"], day, cell))

        self.table.resizeColumnToContents(0)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.blockSignals(False)

    def _student_tooltip(self, student) -> str:
        refs = student["ref_count"] if "ref_count" in student.keys() else 0

        return (
            f"{student['full_name']}, группа {student['group_number']}\n"
            f"Эталонов лица: {refs} из {config.MAX_REFERENCES}"
        )

    def _cell_item(self, student_id: int, day: date, cell) -> QTableWidgetItem:
        status, arrival = self._cell_state(cell)

        text = f"{config.STATUS_LABELS[status]} {arrival[:5]}" if arrival else config.STATUS_LABELS[status]

        item = QTableWidgetItem(text)
        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        item.setData(ROLE_STUDENT, student_id)
        item.setData(ROLE_DATE, day.isoformat())
        item.setToolTip(self._tooltip(status, arrival, cell, day))

        color = COLORS.get(status)

        if color is not None:
            item.setBackground(color)

        return item

    @staticmethod
    def _cell_state(cell) -> tuple[str, str]:
        if cell is None:
            return config.STATUS_ABSENT, ""

        return cell["status"], cell["arrival_time"] or ""

    @staticmethod
    def _tooltip(status: str, arrival: str, cell, day: date) -> str:
        lines = [day.strftime("%d.%m.%Y"), config.STATUS_NAMES.get(status, status)]

        if arrival:
            lines.append(f"Прибытие: {arrival}")

        if cell is not None and cell["manual"]:
            lines.append("Отредактировано вручную")

        return "\n".join(lines)

    def _update_summary(self, students, dates, cells) -> None:
        if not students:
            self.window.set_status("Нет студентов — импортируйте список на вкладке «Студенты»")
            return

        if not dates:
            self.window.set_status("Нет дат: добавьте занятие кнопкой «Добавить дату»")
            return

        present = sum(1 for cell in cells.values() if cell["status"] != config.STATUS_ABSENT)
        late = sum(1 for cell in cells.values() if cell["status"] == config.STATUS_LATE)
        total = len(students) * len(dates)
        rate = 100.0 * present / total if total else 0.0

        self.window.set_status(
            f"Журнал: {len(students)} студ. × {len(dates)} дн. — "
            f"пришли {present} из {total} ({rate:.1f} %), опозданий {late}"
        )

    # ------------------------------------------------------------------ #
    # Действия
    # ------------------------------------------------------------------ #

    def _on_today(self) -> None:
        today = QDate.currentDate()
        self.since.setDate(today.addDays(-30))
        self.until.setDate(today)

    def _on_select(self, current, _previous) -> None:
        if current is None or current.data(ROLE_DATE) is None:
            self.cell_info.setText("Ячейка не выбрана")
            return

        student_id = current.data(ROLE_STUDENT)
        day = date.fromisoformat(current.data(ROLE_DATE))
        cell = self.db.get_mark(student_id, day)
        status, arrival = self._cell_state(cell)

        index = self.status_box.findData(status)

        if index >= 0:
            self.status_box.setCurrentIndex(index)

        self.time_edit.setCurrentText(arrival)

        name = current.text() if current.column() == 1 else ""

        for row in range(self.table.rowCount()):
            item = self.table.item(row, 1)

            if item is not None and item.data(ROLE_STUDENT) == student_id:
                name = item.text()
                break

        manual = " (ручная правка)" if cell is not None and cell["manual"] else ""
        self.cell_info.setText(
            f"{name} — {day.strftime('%d.%m.%Y')}: "
            f"{config.STATUS_NAMES.get(status, status)}{manual}"
        )

    def _on_edit(self, item: QTableWidgetItem) -> None:
        """Ручной ввод прямо в ячейку."""

        if self._loading or item.data(ROLE_DATE) is None:
            return

        student_id = item.data(ROLE_STUDENT)
        day = date.fromisoformat(item.data(ROLE_DATE))

        status, arrival = parse_cell(item.text())

        if status is None:
            self.reload()
            QMessageBox.warning(
                self,
                "Не понял отметку",
                f"«{item.text()}» не является отметкой.\n\n"
                "Допустимо: + , - , О , «+ 09:15», «О 10:20:30», просто время «09:15».",
            )
            return

        self.db.mark(student_id, day, status, arrival or None, manual=True, keep_time=True)
        self.reload()

    def _current_cell(self):
        item = self.table.currentItem()

        if item is None or item.data(ROLE_DATE) is None:
            QMessageBox.information(
                self, "Правка", "Сначала выберите ячейку журнала (столбец с датой)."
            )
            return None, None

        return item.data(ROLE_STUDENT), date.fromisoformat(item.data(ROLE_DATE))

    def _on_apply(self) -> None:
        student_id, day = self._current_cell()

        if student_id is None:
            return

        status = self.status_box.currentData()
        arrival = self.time_edit.currentText().strip() or None

        if arrival:
            arrival = normalize_time(arrival)

            if arrival is None:
                QMessageBox.warning(self, "Время", "Время нужно вводить как чч:мм или чч:мм:сс.")
                return

        self.db.mark(student_id, day, status, arrival, manual=True, keep_time=True)
        self.reload()

    def _on_clear(self) -> None:
        student_id, day = self._current_cell()

        if student_id is None:
            return

        self.db.delete_mark(student_id, day)
        self.window.service.forget_mark(student_id, day)
        self.reload()

    def _on_add_day(self) -> None:
        if not self.db.students():
            QMessageBox.information(self, "Добавить дату", "Сначала импортируйте студентов.")
            return

        day = self.until.date().toPython()

        if not self.db.add_day(day):
            QMessageBox.information(self, "Добавить дату", f"{day:%d.%m.%Y} уже есть в журнале.")
            return

        self.reload()
        self.window.set_status(f"Добавлено занятие {day:%d.%m.%Y}")

    def _on_remove_day(self) -> None:
        item = self.table.currentItem()

        if item is None or item.data(ROLE_DATE) is None:
            QMessageBox.information(
                self, "Удалить дату", "Выберите любую ячейку в столбце даты, которую надо убрать."
            )
            return

        day = date.fromisoformat(item.data(ROLE_DATE))
        answer = QMessageBox.question(
            self,
            "Удалить дату",
            f"Убрать {day:%d.%m.%Y} и все отметки этого дня?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )

        if answer != QMessageBox.StandardButton.Yes:
            return

        removed = self.db.remove_day(day)
        self.window.service.forget_day(day)
        self.reload()
        self.window.set_status(f"Удалено занятие {day:%d.%m.%Y} (отметок: {removed})")
