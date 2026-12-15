"""Вкладка журнала: выбор дисциплины, таблица «студенты × даты» со + / -."""

from __future__ import annotations

import re
from datetime import date, timedelta

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCalendarWidget,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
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

# Ширины колонок зафиксированной части.
#
# NAME_WIDTH — стартовое значение: фактическая ширина пересчитывается по самому
# длинному ФИО в _fit_name_column(). Жёсткой константы не хватает: имена вида
# «Грушевский Максим Станиславович» требуют ~370px, а 250px резали их на
# многоточие. NAME_MAX нужен, чтобы одно аномально длинное имя не съело половину
# окна — сверх него включается elide.
GROUP_WIDTH = 96
NAME_WIDTH = 250
NAME_MIN = 180
NAME_MAX = 420
DATE_WIDTH = 72
ROW_HEIGHT = 28

# Поля ячейки, которые Qt отнимает от ширины секции: 2*margin + 2*padding + буфер.
# Без запаса QFontMetrics() говорит «влезает», а таблица всё равно режет имя.
CELL_EXTRA = 14

TIME_RE = re.compile(r"^\d{1,2}:\d{2}(:\d{2})?$")

# Что пользователь может напечатать в ячейке вместо «+»/«-».
# Короткие знаки («о», «оп») требуют точного совпадения, длинные слова
# допускают префикс: иначе «отлично» считалось опозданием, а «привет» —
# присутствием человека, которого на паре не было.
STATUS_TOKENS = {
    "+": config.STATUS_PRESENT,
    "прис": config.STATUS_PRESENT,
    "приш": config.STATUS_PRESENT,
    "плюс": config.STATUS_PRESENT,
    "-": config.STATUS_ABSENT,
    "нет": config.STATUS_ABSENT,
    "отс": config.STATUS_ABSENT,
    "минус": config.STATUS_ABSENT,
    "о": config.STATUS_LATE,
    "оп": config.STATUS_LATE,
    "опозд": config.STATUS_LATE,
}

# Токены короче этого значения understood только целиком.
EXACT_LENGTH = 3


def is_time(value: str) -> bool:
    return bool(TIME_RE.match(value.strip()))


def normalize_time(value: str) -> str | None:
    """чч:мм -> чч:мм:сс, чтобы в БД лежал один формат.

    Формат по регэкспу ещё не значит «время»: 09:70 синтаксически верно, но
    такого часа нет, а в журнал и в выгрузку он ушёл бы как настоящий.
    """

    value = value.strip()

    if not is_time(value):
        return None

    parts = value.split(":")

    if len(parts) == 2:
        parts.append("00")

    hours, minutes, seconds = (int(part) for part in parts)

    if not (0 <= hours < 24 and 0 <= minutes < 60 and 0 <= seconds < 60):
        return None

    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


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
            normalized = normalize_time(token)

            if normalized is None:
                # Похоже на время, но такого часа/минуты нет — молча ставить
                # отметку по такому вводу нельзя.
                return None, ""

            arrival = normalized
            continue

        matched = None

        for key, value in STATUS_TOKENS.items():
            # Короткие знаки understood только целиком: иначе «о» цеплялось к
            # «отлично», а «пр» — к «привет».
            acceptable = token == key if len(key) < EXACT_LENGTH else token.startswith(key)

            if acceptable:
                matched = value
                break

        if matched is None:
            return None, ""

        status = matched

    if status is None:
        status = config.STATUS_PRESENT if arrival else None

    return status, arrival


class JournalDialog(QDialog):
    """Создание или правка журнала: дисциплина + группа.

    Группа — редактируемый combobox: обычно берут уже импортированную, но можно
    написать и новую, студентов в неё загрузят позже.
    """

    def __init__(
        self,
        parent=None,
        subject: str = "",
        group: str = "",
        groups=(),
        students_in_group=None,
    ):
        super().__init__(parent)

        self.setWindowTitle("Журнал дисциплины")
        self._count = students_in_group or (lambda group: 0)

        form = QFormLayout(self)

        self.subject = QLineEdit(subject)
        self.subject.setPlaceholderText("например: Математический анализ")
        self.subject.setToolTip("Название задаёшь ты; оно попадёт в заголовки выгрузок.")
        form.addRow("Дисциплина:", self.subject)

        self.group = QComboBox()
        self.group.setEditable(True)
        self.group.addItems(list(groups))
        self.group.setCurrentText(group)
        self.group.setToolTip(
            "Группа определяет, чьи ФИО попадут в строки таблицы. "
            "Список берётся из импортированных студентов."
        )
        form.addRow("Группа:", self.group)

        self.hint = QLabel("")
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color: #8a6d00;")
        form.addRow(self.hint)

        box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        form.addRow(box)

        self.group.currentTextChanged.connect(self._refresh_hint)
        self._refresh_hint()
        self.subject.setFocus()

    def _refresh_hint(self, _text: str = "") -> None:
        group = self.group.currentText().strip()

        if not group:
            self.hint.setText("Укажите группу — по ней определяются студенты в строках.")
            return

        count = len(self._count(group))

        if count:
            self.hint.setText(f"Студентов в группе «{group}»: {count}")
        else:
            self.hint.setText(
                f"В группе «{group}» пока нет студентов — импортируйте их на вкладке «Студенты»."
            )

    def values(self) -> tuple[str, str]:
        return self.subject.text().strip(), self.group.currentText().strip()


class AddDayDialog(QDialog):
    """Выбор даты занятия.

    QInputDialog.getDate в PySide 6.12 отсутствует (есть только getText/getInt/
    getItem), поэтому календарь собран на QCalendarWidget вручную.
    """

    def __init__(self, parent=None, initial: date | None = None, taken: list[date] | None = None):
        super().__init__(parent)

        self.setWindowTitle("Дата занятия")

        layout = QVBoxLayout(self)

        hint = QLabel("Выберите день, для которого в журнале нужен отдельный столбец.")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.calendar = QCalendarWidget(self)
        self.calendar.setNavigationBarVisible(True)
        self.calendar.setSelectedDate(QDate.currentDate())
        self.calendar.setGridVisible(True)
        layout.addWidget(self.calendar)

        if initial is not None:
            self.calendar.setSelectedDate(QDate(initial.year, initial.month, initial.day))

        # QCalendarWidget умеет только одиночный выбор (selectedDates/
        # setSelectionRange в PySide 6.12 нет), поэтому колонки пачкой задаются
        # счётчиком дней подряд от выбранной даты.
        counter = QHBoxLayout()
        counter.addWidget(QLabel("Дней подряд:"))

        self.count = QSpinBox()
        self.count.setRange(1, 31)
        self.count.setValue(1)
        self.count.setToolTip("Сколько колонок создать, начиная с выбранного дня.")
        counter.addWidget(self.count)

        self.weekdays_only = QCheckBox("только будни")
        self.weekdays_only.setToolTip(
            "Пропускать субботу и воскресенье: счётчик считает занятия, а не календарные дни."
        )
        counter.addWidget(self.weekdays_only)

        counter.addStretch()
        layout.addLayout(counter)

        self.taken = {item.isoformat() for item in taken or ()}
        self.warning_label = QLabel("")
        self.warning_label.setStyleSheet("color: #8a6d00;")
        self.warning_label.setWordWrap(True)
        layout.addWidget(self.warning_label)

        self.buttonbox = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttonbox.accepted.connect(self.accept)
        self.buttonbox.rejected.connect(self.reject)
        layout.addWidget(self.buttonbox)

        # Предупреждение пересчитывается на любое изменение: без valueChanged и
        # toggled подсказка оставалась про одну дату, даже когда просили 5 колонок.
        self.calendar.selectionChanged.connect(self._refresh)
        self.count.valueChanged.connect(self._refresh)
        self.weekdays_only.toggled.connect(self._refresh)
        self._refresh()

    def _refresh(self) -> None:
        days = self.selected_days()
        already = [item for item in days if item.isoformat() in self.taken]

        if already:
            listed = ", ".join(f"{item:%d.%m}" for item in already[:5])
            tail = " …" if len(already) > 5 else ""
            self.warning_label.setText(
                f"Уже есть в журнале: {listed}{tail} — отметки там останутся как были."
            )
        elif len(days) > 1:
            self.warning_label.setText(
                f"Будет создано {len(days)} колонок: {days[0]:%d.%m} — {days[-1]:%d.%m.%Y}"
            )
        else:
            self.warning_label.setText(f"Будет создан столбец {days[0]:%d.%m.%Y}")

    def selected(self) -> date:
        return self.calendar.selectedDate().toPython()

    def selected_days(self) -> list[date]:
        """Даты колонок: столько-то занятий, начиная с выбранного дня."""

        start = self.selected()
        wanted = self.count.value()
        skip_weekend = self.weekdays_only.isChecked()

        days: list[date] = []
        cursor = start

        # Верхняя граница нужна, чтобы «31 занятие по будням» не перебрало
        # полгода, если в календаре выбрана дальняя дата.
        limit = start + timedelta(days=wanted * 2 + 14)

        while len(days) < wanted and cursor <= limit:
            if not skip_weekend or cursor.weekday() < 5:
                days.append(cursor)
            cursor += timedelta(days=1)

        return days


class JournalTab(QWidget):
    """Строки — студенты группы, столбцы — даты журнала, ячейка — отметка."""

    def __init__(self, window, parent=None):
        super().__init__(parent)

        self.window = window
        self.db = window.db
        self.dates: list[date] = []
        self.students: list = []
        self._loading = False
        self._syncing = False
        self._journal_id: int | None = None

        self._build()
        self.reload()

    # ------------------------------------------------------------------ #
    # Разметка
    # ------------------------------------------------------------------ #

    def _build(self) -> None:
        root = QVBoxLayout(self)

        root.addLayout(self._journal_row())
        root.addLayout(self._filters_row())
        root.addWidget(self._table())
        root.addWidget(self._legend())
        root.addWidget(self._editor_box())

    def _journal_row(self) -> QHBoxLayout:
        """Выбор журнала — над таблицей, как и просил пользователь."""

        row = QHBoxLayout()

        row.addWidget(QLabel("Журнал:"))

        self.journal_box = QComboBox()
        self.journal_box.setMinimumWidth(320)
        self.journal_box.setToolTip(
            "Один журнал = пара «дисциплина + группа». Отметки, даты и выгрузка "
            "относятся к выбранному журналу."
        )
        self.journal_box.currentIndexChanged.connect(self._on_journal_switch)
        row.addWidget(self.journal_box)

        self.new_journal = QPushButton("Создать…")
        self.new_journal.setToolTip("Новая дисциплина для группы.")
        self.new_journal.clicked.connect(self._on_new_journal)
        row.addWidget(self.new_journal)

        self.edit_journal = QPushButton("Переименовать")
        self.edit_journal.clicked.connect(self._on_rename_journal)
        row.addWidget(self.edit_journal)

        self.delete_journal = QPushButton("Удалить журнал")
        self.delete_journal.clicked.connect(self._on_delete_journal)
        row.addWidget(self.delete_journal)

        row.addStretch()

        return row

    def _filters_row(self) -> QHBoxLayout:
        row = QHBoxLayout()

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

        self.add_day = QPushButton("Добавить колонку…")
        self.add_day.setToolTip(
            "Создать столбец за(ов) по выбранной дате, даже если занятие ещё не было."
        )
        self.add_day.clicked.connect(self._on_add_day)
        row.addWidget(self.add_day)

        self.remove_day = QPushButton("Удалить дату")
        self.remove_day.setToolTip("Убрать столбец и все отметки по нему в этом журнале.")
        self.remove_day.clicked.connect(self._on_remove_day)
        row.addWidget(self.remove_day)

        self.refresh_button = QPushButton("Обновить")
        self.refresh_button.clicked.connect(self.reload)
        row.addWidget(self.refresh_button)

        return row

    def _table(self) -> QWidget:
        """Журнал: слева зафиксированные «Группа» и «ФИО», справа прокручиваемые даты.

        Штатной заморозки колонок в Qt нет (у QTableView отсутствуют
        setFrozenColumns/setPinnedColumns), поэтому слева стоит вторая таблица с
        теми же двумя колонками, а в основной они скрыты. Скрытие не трогает
        данные — columnCount и item() остаются на месте, поэтому индексы колонок
        и вся логика правки/выделения не меняются.

        Без этого колонка ФИО стояла в режиме Stretch: Qt делил на неё остаток
        ширины, а при 20+ датах растягивать было нечего, и ФИО сжималось до
        минимальных 44 пикселей.
        """

        container = QWidget()
        row = QHBoxLayout(container)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)

        self.names = self._panel()
        self.table = self._grid()

        row.addWidget(self.names)
        row.addWidget(self.table, 1)

        self._link_scrolling()

        return container

    def _panel(self) -> QTableWidget:
        """Левая часть: две колонки, фиксированная ширина, без своей прокрутки."""

        panel = QTableWidget(0, 2)
        panel.setAlternatingRowColors(True)
        panel.verticalHeader().setVisible(False)
        panel.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        panel.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        panel.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        panel.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        panel.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        panel.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerItem)

        header = panel.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header.setStretchLastSection(False)

        panel.setColumnWidth(0, GROUP_WIDTH)
        panel.setColumnWidth(1, NAME_WIDTH)
        panel.verticalHeader().setDefaultSectionSize(ROW_HEIGHT)

        panel.setFixedWidth(
            GROUP_WIDTH + NAME_WIDTH + 2 * panel.frameWidth() + 2
        )

        panel.itemDoubleClicked.connect(self._on_panel_click)
        panel.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        panel.customContextMenuRequested.connect(self._on_panel_menu)
        panel.currentCellChanged.connect(self._on_panel_current)

        return panel

    def _grid(self) -> QTableWidget:
        """Правая часть: колонки с датами, горизонтальная прокрутка."""

        table = QTableWidget(0, 0)
        table.setAlternatingRowColors(True)
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setDefaultSectionSize(DATE_WIDTH)
        table.horizontalHeader().setMinimumSectionSize(DATE_WIDTH)
        table.verticalHeader().setDefaultSectionSize(ROW_HEIGHT)
        table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerItem)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        table.currentItemChanged.connect(self._on_select)
        table.itemChanged.connect(self._on_edit)
        table.itemDoubleClicked.connect(self._on_double_click)
        table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        table.customContextMenuRequested.connect(self._on_context_menu)

        return table

    def _link_scrolling(self) -> None:
        """Прокрутка панели следует за таблицей дат.

        Прокрутка построчная (ScrollPerItem), поэтому значение полосы — номер
        строки, и таблицы не разъезжаются из-за разницы в высоте вьюпортов.
        """

        left = self.names.verticalScrollBar()
        right = self.table.verticalScrollBar()

        left.valueChanged.connect(lambda value: self._follow(right, value))
        right.valueChanged.connect(lambda value: self._follow(left, value))

    def _follow(self, bar, value: int) -> None:
        # setValue не эмитит valueChanged, если значение уже такое, — рекурсии нет.
        if bar.value() != value:
            bar.setValue(value)

    def _legend(self) -> QLabel:
        legend = QLabel(
            "Столбцы-даты создаются кнопкой «Добавить колонку…» (одна дата или "
            "несколько дней подряд, можно только будни). Двойной клик по ячейке — "
            "ручная правка: «+», «-», «О», время вида «09:15» или «+ 10:20». "
            "Жёлтым помечены опоздания."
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
    # Журналы
    # ------------------------------------------------------------------ #

    @property
    def journal_id(self) -> int | None:
        return self._journal_id

    @property
    def journal_row(self):
        return self.db.get_journal(self._journal_id)

    @property
    def journal_title(self) -> str:
        row = self.journal_row
        return self.db.journal_title(row) if row is not None else ""

    def _fill_journals(self, keep: int | None) -> None:
        """Наполняет выпадающий список, сохраняя выбранный журнал."""

        journals = self.db.journals()

        wanted = [
            (
                row["id"],
                f"{row['subject']} — {row['group_number']} "
                f"({row['day_count']} дат, {row['mark_count']} отметок, {row['student_count']} студ.)",
            )
            for row in journals
        ]

        existing = [
            (self.journal_box.itemData(index), self.journal_box.itemText(index))
            for index in range(self.journal_box.count())
        ]

        if existing == wanted:
            return

        self.journal_box.blockSignals(True)
        self.journal_box.clear()

        for data, label in wanted:
            self.journal_box.addItem(label, data)

        index = self.journal_box.findData(keep)

        if index < 0 and wanted:
            # Первый заход (или журнал удалили): берём первый доступный.
            index = 0

        self.journal_box.setCurrentIndex(index)
        self.journal_box.blockSignals(False)

        self._journal_id = self.journal_box.currentData()

        # currentIndexChanged здесь заблокирован, поэтому сервис синхронизируем
        # вручную: после удаления журнала он иначе продолжил бы писать в
        # несуществующий journal_id.
        if self._journal_id != self.window.service.journal_id:
            self.window.service.set_journal(self._journal_id)

            camera = getattr(self.window, "camera", None)

            if camera is not None:
                camera.show_journal()

    def _on_journal_switch(self) -> None:
        if self._loading:
            return

        self._journal_id = self.journal_box.currentData()
        self.window.service.set_journal(self._journal_id)
        self.window.camera.show_journal()
        self.reload()

    def bind_service_journal(self) -> None:
        """Согласует журнал сервиса с выбранным (после загрузки настроек)."""

        self.window.service.set_journal(self._journal_id)
        self.window.camera.show_journal()

    def _on_new_journal(self) -> None:
        groups = self.db.groups()

        if not groups:
            QMessageBox.information(
                self,
                "Новый журнал",
                "Сначала импортируйте студентов — группа журнала берётся из них.",
            )
            return

        dialog = JournalDialog(
            self, groups=groups, students_in_group=lambda g: self.db.students(group_number=g)
        )

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        subject, group = dialog.values()

        if not subject or not group:
            QMessageBox.warning(self, "Новый журнал", "Нужно заполнить и дисциплину, и группу.")
            return

        if self.db.journal_by_name(subject, group) is not None:
            QMessageBox.warning(
                self, "Такой журнал уже есть", f"«{subject}» для группы {group} уже существует."
            )
            return

        journal_id = self.db.add_journal(subject, group)

        self.reload()
        self.journal_box.setCurrentIndex(max(0, self.journal_box.findData(journal_id)))
        self._on_journal_switch()

        students = self.db.students_of_journal(journal_id)
        self.window.set_status(
            f"Создан журнал «{subject} — {group}» (студентов в группе: {len(students)})"
        )

    def _on_rename_journal(self) -> None:
        row = self.journal_row

        if row is None:
            QMessageBox.information(self, "Переименовать", "Сначала создайте журнал.")
            return

        dialog = JournalDialog(
            self,
            subject=row["subject"],
            group=row["group_number"],
            groups=self.db.groups(),
            students_in_group=lambda g: self.db.students(group_number=g),
        )

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        subject, group = dialog.values()

        if not subject or not group:
            QMessageBox.warning(self, "Переименовать", "Нужно заполнить и дисциплину, и группу.")
            return

        if group != row["group_number"]:
            # Отметки и даты принадлежат журналу, а студенты — группе. Перенос
            # между группами оставил бы отметки на чужих людях.
            QMessageBox.warning(
                self,
                "Группу менять нельзя",
                f"В журнале уже есть отметки ({row['mark_count']}), а студенты привязаны "
                f"к группе {row['group_number']}.\n\n"
                "Создайте отдельный журнал для другой группы.",
            )
            return

        if not self.db.rename_journal(row["id"], subject, group):
            QMessageBox.warning(
                self, "Такой журнал уже есть", f"«{subject}» для группы {group} уже существует."
            )
            return

        self.reload()
        self.window.camera.show_journal()
        self.window.set_status(f"Журнал переименован в «{subject} — {group}»")

    def _on_delete_journal(self) -> None:
        row = self.journal_row

        if row is None:
            QMessageBox.information(self, "Удалить журнал", "Журнал не выбран.")
            return

        answer = QMessageBox.question(
            self,
            "Удалить журнал",
            f"Удалить «{self.db.journal_title(row)}» вместе с его датами "
            f"({row['day_count']}) и отметками ({row['mark_count']})?\n\n"
            "Студенты и эталоны лиц останутся.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )

        if answer != QMessageBox.StandardButton.Yes:
            return

        report = self.db.delete_journal(row["id"])

        # Отметки этого журнала больше не существуют — кэш «уже отмечен» надо
        # сбросить, иначе камера решит, что студент уже отмечен.
        self.window.service.reset_daily_marks()

        self.reload()
        self.window.camera.show_journal()
        self.window.set_status(
            f"Журнал удалён (дат: {report['days']}, отметок: {report['marks']})"
        )

    # ------------------------------------------------------------------ #
    # Данные
    # ------------------------------------------------------------------ #

    def reload(self) -> None:
        """Перерисовывает таблицу из БД. Вызывается и после отметок с камеры."""

        self._loading = True
        selected = self._current_key()

        try:
            self._fill_journals(self._journal_id)

            since = self.since.date().toPython()
            until = self.until.date().toPython()

            if self._journal_id is None:
                students, dates, cells = [], [], {}
            else:
                students, dates, cells = self.db.journal(
                    self._journal_id, since=since, until=until
                )

            self.students = students
            self.dates = dates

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
        self._sync_panel_selection(row)

    def _fill_table(self, students, dates, cells) -> None:
        self._syncing = True

        try:
            self._fill_names(students)
            self._fill_grid(students, dates, cells)
        finally:
            self._syncing = False

    def _fit_name_column(self, students) -> int:
        """Ширина колонки ФИО по самому длинному имени.

        Считаем по содержимому, а не держим константу: 250px хватало для
        «Иванов Иван Иванович», но резали «Грушевский Максим Станиславович».
        Верхняя граница NAME_MAX оставляет место датам — сверх неё Qt поставит
        многоточие, и это единственный случай, когда имя не читается целиком.
        """

        from PySide6.QtGui import QFontMetrics

        metrics = QFontMetrics(self.names.font())
        widest = max(
            (metrics.horizontalAdvance(student["full_name"]) for student in students),
            default=0,
        )

        return min(NAME_MAX, max(NAME_MIN, widest + CELL_EXTRA))

    def _fill_names(self, students) -> None:
        """Зафиксированная часть: те же «Группа» и «ФИО», что и в начале таблицы."""

        self.names.blockSignals(True)
        self.names.clearContents()
        self.names.setRowCount(len(students))
        self.names.setHorizontalHeaderLabels(["Группа", "ФИО"])

        width = self._fit_name_column(students)
        self.names.setColumnWidth(1, width)
        self.names.setFixedWidth(
            GROUP_WIDTH + width + 2 * self.names.frameWidth() + 2
        )

        for row, student in enumerate(students):
            group = QTableWidgetItem(student["group_number"])
            group.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            group.setData(ROLE_STUDENT, student["id"])

            name = QTableWidgetItem(student["full_name"])
            name.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            name.setData(ROLE_STUDENT, student["id"])
            name.setToolTip(self._student_tooltip(student))

            self.names.setItem(row, 0, group)
            self.names.setItem(row, 1, name)

        self.names.blockSignals(False)

    def _fill_grid(self, students, dates, cells) -> None:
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
            name.setData(ROLE_STUDENT, student["id"])
            name.setToolTip(self._student_tooltip(student))

            self.table.setItem(row, 0, group)
            self.table.setItem(row, 1, name)

            for column, day in enumerate(dates, start=2):
                cell = cells.get((student["id"], day.isoformat()))
                self.table.setItem(row, column, self._cell_item(student["id"], day, cell))

        # Первая пара колонок живёт в зафиксированной панели. Скрываем, а не
        # удаляем: тогда индексы колонок-дат не меняются и вся логика правки,
        # выделения и перехода к эталону остаётся как была.
        self.table.setColumnHidden(0, True)
        self.table.setColumnHidden(1, True)

        self.table.blockSignals(False)

    def _student_tooltip(self, student) -> str:
        refs = student["ref_count"] if "ref_count" in student.keys() else 0

        return (
            f"{student['full_name']}, группа {student['group_number']}\n"
            f"Эталонов лица: {refs} из {config.MAX_REFERENCES}\n"
            "Двойной клик — открыть эталон, правая кнопка — выбор приложения"
        )

    # ------------------------------------------------------------------ #
    # Эталон по клику на ФИО
    # ------------------------------------------------------------------ #

    def _on_double_click(self, item) -> None:
        """Клик по ФИО открывает эталон; клик по дате остаётся правкой отметки."""

        if item.column() != 1:
            return

        student_id = item.data(ROLE_STUDENT)

        if student_id is None:
            return

        self.window.open_reference(student_id)

    def _on_panel_click(self, item) -> None:
        """Двойной клик по ФИО в зафиксированной колонке — тот же переход к эталону."""

        if item is not None:
            self._on_double_click(item)

    def _on_panel_menu(self, position) -> None:
        item = self.names.itemAt(position)

        if item is None:
            return

        student_id = item.data(ROLE_STUDENT)

        if student_id is not None:
            self.window.reference_menu(student_id, self.names.viewport().mapToGlobal(position))

    def _on_panel_current(self, row, _column, _previous_row, _previous_column) -> None:
        """Клик по ФИО слева выделяет всю строку и справа, иначе правая часть
        остаётся без текущей ячейки и «Применить» не знает, куда писать."""

        if self._syncing or row < 0 or row >= self.table.rowCount():
            return

        self._syncing = True

        try:
            column = self.table.currentColumn()
            self.table.setCurrentCell(row, column if column >= 2 else 2)
        finally:
            self._syncing = False

    def _sync_panel_selection(self, row: int) -> None:
        if self._syncing or row < 0:
            return

        self._syncing = True

        try:
            if row < self.names.rowCount():
                self.names.setCurrentCell(row, 1)
        finally:
            self._syncing = False

    def _on_context_menu(self, position) -> None:
        item = self.table.itemAt(position)

        if item is None or item.column() != 1:
            return

        student_id = item.data(ROLE_STUDENT)

        if student_id is not None:
            self.window.reference_menu(student_id, self.table.viewport().mapToGlobal(position))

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
        if self._journal_id is None:
            self.window.set_status("Журналов нет — нажмите «Создать…» и укажите дисциплину и группу")
            return

        if not students:
            row = self.journal_row
            self.window.set_status(
                f"{self.db.journal_title(row)}: в группе нет студентов — "
                "импортируйте список на вкладке «Студенты»"
            )
            return

        title = self.journal_title

        if not dates:
            self.window.set_status(f"{title}: нет дат — добавьте занятие кнопкой «Добавить колонку…»")
            return

        present = sum(1 for cell in cells.values() if cell["status"] != config.STATUS_ABSENT)
        late = sum(1 for cell in cells.values() if cell["status"] == config.STATUS_LATE)
        total = len(students) * len(dates)
        rate = 100.0 * present / total if total else 0.0

        self.window.set_status(
            f"{title}: {len(students)} студ. × {len(dates)} дн. — "
            f"пришли {present} из {total} ({rate:.1f} %), опозданий {late}"
        )

    # ------------------------------------------------------------------ #
    # Действия
    # ------------------------------------------------------------------ #

    def _on_today(self) -> None:
        today = QDate.currentDate()
        self.since.setDate(today.addDays(-30))
        self.until.setDate(today)

    def _require_journal(self) -> bool:
        if self._journal_id is not None:
            return True

        QMessageBox.information(
            self, "Нужен журнал", "Сначала создайте журнал: «Создать…» над таблицей."
        )
        return False

    def _on_select(self, current, _previous) -> None:
        if current is None or current.data(ROLE_DATE) is None:
            self.cell_info.setText("Ячейка не выбрана")
            return

        student_id = current.data(ROLE_STUDENT)
        day = date.fromisoformat(current.data(ROLE_DATE))
        cell = self.db.get_mark(self._journal_id, student_id, day)
        status, arrival = self._cell_state(cell)

        index = self.status_box.findData(status)

        if index >= 0:
            self.status_box.setCurrentIndex(index)

        self.time_edit.setCurrentText(arrival)

        name = ""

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
        self._sync_panel_selection(current.row())

    def _on_edit(self, item: QTableWidgetItem) -> None:
        """Ручной ввод прямо в ячейку."""

        if self._loading or item.data(ROLE_DATE) is None or self._journal_id is None:
            return

        student_id = item.data(ROLE_STUDENT)
        day = date.fromisoformat(item.data(ROLE_DATE))

        # Текст читаем ДО reload(): перестройка таблицы удаляет этот QTableWidgetItem,
        # и обращение к нему в тексте сообщения давало RuntimeError вместо подсказки.
        raw = item.text()
        status, arrival = parse_cell(raw)

        if status is None:
            QMessageBox.warning(
                self,
                "Не понял отметку",
                f"«{raw}» не является отметкой.\n\n"
                "Допустимо: + , - , О , «+ 09:15», «О 10:20:30», просто время «09:15».",
            )
            self.reload()
            return

        self.db.mark(
            self._journal_id, student_id, day, status, arrival or None,
            manual=True, keep_time=True,
        )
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
        if not self._require_journal():
            return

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

        self.db.mark(
            self._journal_id, student_id, day, status, arrival,
            manual=True, keep_time=True,
        )
        self.reload()

    def _on_clear(self) -> None:
        if not self._require_journal():
            return

        student_id, day = self._current_cell()

        if student_id is None:
            return

        self.db.delete_mark(self._journal_id, student_id, day)
        self.window.service.forget_mark(student_id, day)
        self.reload()

    def _on_add_day(self) -> None:
        if not self._require_journal():
            return

        if not self.db.students_of_journal(self._journal_id):
            row = self.journal_row
            QMessageBox.information(
                self,
                "Добавить колонку",
                f"В группе {row['group_number']} нет студентов. Импортируйте их "
                "на вкладке «Студенты».",
            )
            return

        dialog = AddDayDialog(self, initial=self.until.date().toPython(), taken=self.dates)

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        days = dialog.selected_days()

        if not days:
            QMessageBox.information(self, "Добавить колонку", "Не удалось прочитать выбранный диапазон дат.")
            return

        added = [day for day in days if self.db.add_day(self._journal_id, day)]
        skipped = [day for day in days if day not in added]

        # Новый столбец обязан сразу стать видимым: journal() отсекает даты вне
        # [Период], поэтому без расширения фильтра пользователь нажал бы «ОК»
        # и увидел бы ровно ту же таблицу.
        widened = self._widen_period(days)

        self.reload()

        if added:
            message = (
                f"Добавлено колонок: {len(added)} "
                f"({added[0]:%d.%m.%Y} — {added[-1]:%d.%m.%Y})"
                if len(added) > 1
                else f"Добавлено занятие {added[0]:%d.%m.%Y}"
            )
        else:
            message = f"Все выбранные даты уже есть в журнале ({len(skipped)})"

        if widened:
            message += " — период показан расширен"

        self.window.set_status(message)

        if not added and skipped:
            QMessageBox.information(self, "Добавить колонку", message)

    def _widen_period(self, days: list[date]) -> bool:
        """Раздвигает «Период», чтобы выбранные даты попали в видимый диапазон."""

        since = self.since.date().toPython()
        until = self.until.date().toPython()

        lowest = min(min(days), since)
        highest = max(max(days), until)

        if lowest == since and highest == until:
            return False

        # blockSignals: dateChanged сам по себе зовёт reload(), а перерисовка
        # нужна один раз — после обеих дат и записи в БД.
        for widget, value in ((self.since, lowest), (self.until, highest)):
            widget.blockSignals(True)
            widget.setDate(QDate(value.year, value.month, value.day))
            widget.blockSignals(False)

        return True

    def _on_remove_day(self) -> None:
        if not self._require_journal():
            return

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
            f"Убрать {day:%d.%m.%Y} и все отметки этого дня в журнале "
            f"«{self.journal_title}»?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )

        if answer != QMessageBox.StandardButton.Yes:
            return

        removed = self.db.remove_day(self._journal_id, day)
        self.window.service.forget_day(day)
        self.reload()
        self.window.set_status(f"Удалено занятие {day:%d.%m.%Y} (отметок: {removed})")
