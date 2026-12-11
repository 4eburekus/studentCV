"""Вкладка студентов: импорт списка, состояние эталонов, ручная правка."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import config, import_export

OK_GREEN = QColor(223, 246, 223)
WARN_YELLOW = QColor(255, 243, 205)
BAD_RED = QColor(250, 222, 222)

ROLE_STUDENT = Qt.ItemDataRole.UserRole


class StudentsTab(QWidget):
    """Список студентов и управление эталонными фотографиями."""

    def __init__(self, window, parent=None):
        super().__init__(parent)

        self.window = window
        self.db = window.db
        self.photos_dir = config.PHOTOS_DIR

        self._build()
        self.reload()

    # ------------------------------------------------------------------ #

    def _build(self) -> None:
        root = QVBoxLayout(self)

        root.addLayout(self._import_row())
        root.addLayout(self._search_row())
        root.addWidget(self._table())
        root.addLayout(self._actions_row())
        root.addWidget(self._hint())

    def _import_row(self) -> QHBoxLayout:
        row = QHBoxLayout()

        self.import_button = QPushButton("Импорт студентов (csv / xls / xlsx)")
        self.import_button.setToolTip(
            "Нужны колонки «ФИО» и «группа». Порядок и регистр заголовков не важны."
        )
        self.import_button.clicked.connect(self._on_import)
        row.addWidget(self.import_button)

        self.template_button = QPushButton("Скачать шаблон csv")
        self.template_button.clicked.connect(self._on_template)
        row.addWidget(self.template_button)

        self.folder_button = QPushButton("Открыть папку эталонов")
        self.folder_button.clicked.connect(self._on_open_folder)
        row.addWidget(self.folder_button)

        self.sync_button = QPushButton("Обновить эталоны из папки")
        self.sync_button.setToolTip("Дочитать новые фотографии и пересчитать эмбеддинги.")
        self.sync_button.clicked.connect(lambda: self.window.load_references())
        row.addWidget(self.sync_button)

        row.addStretch()

        return row

    def _search_row(self) -> QHBoxLayout:
        row = QHBoxLayout()

        row.addWidget(QLabel("Поиск:"))

        self.search = QLineEdit()
        self.search.setPlaceholderText("фамилия или часть имени")
        self.search.textChanged.connect(self.reload)
        row.addWidget(self.search)

        self.stats = QLabel("")
        row.addWidget(self.stats)
        row.addStretch()

        return row

    def _table(self) -> QTableWidget:
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Группа", "ФИО", "Эталоны", "Готовность"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.itemDoubleClicked.connect(self._on_rename)

        return self.table

    def _actions_row(self) -> QHBoxLayout:
        row = QHBoxLayout()

        for label, slot in (
            ("Добавить студента", self._on_add),
            ("Переименовать", self._on_rename_current),
            ("Удалить", self._on_delete),
            ("Удалить эталоны", self._on_clear_refs),
        ):
            button = QPushButton(label)
            button.clicked.connect(slot)
            row.addWidget(button)

        row.addStretch()

        return row

    def _hint(self) -> QLabel:
        hint = QLabel(
            f"Эталоны лежат в {self.photos_dir}: один файл на студента, имя файла должно "
            f"совпадать с ФИО из таблицы (регистр, «ё/е» и лишние пробелы не важны). "
            f"Максимум {config.MAX_REFERENCES} фото на студента. "
            "Файлы .xls без пакета xlrd сохраняются как .csv или .xlsx."
        )
        hint.setWordWrap(True)

        return hint

    # ------------------------------------------------------------------ #

    def reload(self) -> None:
        query = self.search.text().strip()
        students = self.db.students(query=query)
        counts = {student["id"]: student["ref_count"] for student in students}

        self.table.blockSignals(True)
        self.table.setRowCount(0)

        for student in students:
            row = self.table.rowCount()
            self.table.insertRow(row)

            refs = counts.get(student["id"], 0)
            state, color = self._state(refs)

            values = [student["group_number"], student["full_name"], str(refs), state]

            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setData(ROLE_STUDENT, student["id"])

                if column >= 2:
                    item.setBackground(color)
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

                self.table.setItem(row, column, item)

        self.table.blockSignals(False)

        ready = sum(1 for value in counts.values() if value > 0)
        stored = self.db.students_with_references()

        self.stats.setText(
            f"Студентов: {len(students)} · с эталонами в списке: {ready} · "
            f"в базе эталонов: {stored} (готово к распознаванию)"
        )

    @staticmethod
    def _state(refs: int) -> tuple[str, QColor]:
        if refs == 0:
            return "нет эталонов", BAD_RED

        if refs < 2:
            return "можно лучше", WARN_YELLOW

        return "готово", OK_GREEN

    # ------------------------------------------------------------------ #

    def _on_import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Импорт студентов",
            str(Path.cwd()),
            "Таблицы (*.csv *.tsv *.txt *.xlsx *.xls);;Все файлы (*)",
        )

        if not path:
            return

        try:
            result = import_export.import_students(path)
        except Exception as error:  # noqa: BLE001
            QMessageBox.critical(self, "Импорт не удался", str(error))
            return

        added = updated = dupes = 0

        for row in result.rows:
            existing = self.db.student_by_name(row.full_name, row.group_number)

            if existing is None:
                if self.db.add_student(row.full_name, row.group_number) is not None:
                    added += 1
            else:
                dupes += 1

        self.reload()
        self.window.service.reload_gallery()

        report = [f"Файл: {result.source}", f"Добавлено: {added}", f"Уже были: {dupes}"]

        if result.skipped:
            report.append(f"Пропущено/замечания: {len(result.skipped)}")
            report.extend(result.skipped[:10])

        QMessageBox.information(self, "Импорт студентов", "\n".join(report))

    def _on_template(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Сохранить шаблон", str(config.EXPORT_DIR / "students_template.csv"), "CSV (*.csv)"
        )

        if not path:
            return

        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)

        import_export.export_csv(
            path,
            ["Группа", "ФИО"],
            [["ИС-21", "Иванов Иван Иванович"], ["ИС-21", "Петров Сергей Сергеевич"]],
        )

        self.window.set_status(f"Шаблон сохранён: {path}")

    def _on_open_folder(self) -> None:
        config.ensure_dirs()

        if sys.platform == "win32":
            subprocess.Popen(["explorer", str(self.photos_dir)])
        else:
            QMessageBox.information(self, "Папка эталонов", str(self.photos_dir))

    def _selected_id(self) -> int | None:
        item = self.table.currentItem()

        if item is None:
            QMessageBox.information(self, "Студент", "Выберите строку в таблице.")
            return None

        return item.data(ROLE_STUDENT)

    def _on_add(self) -> None:
        from PySide6.QtWidgets import QInputDialog

        name, ok = QInputDialog.getText(self, "Новый студент", "ФИО:")

        if not ok or not name.strip():
            return

        group, ok = QInputDialog.getText(self, "Новый студент", "Группа:")

        if not ok:
            return

        if self.db.add_student(name.strip(), group.strip() or "без группы") is None:
            QMessageBox.warning(self, "Дубликат", "Такой студент уже есть в списке.")
            return

        self.reload()

    def _on_rename(self, item) -> None:
        from PySide6.QtWidgets import QInputDialog

        student_id = item.data(ROLE_STUDENT)
        row = item.row()
        name = self.table.item(row, 1).text()
        group = self.table.item(row, 0).text()

        new_name, ok = QInputDialog.getText(self, "Переименовать", "ФИО:", text=name)

        if not ok or not new_name.strip():
            return

        new_group, ok = QInputDialog.getText(self, "Переименовать", "Группа:", text=group)

        if not ok:
            return

        if not self.db.update_student(student_id, new_name.strip(), new_group.strip() or "без группы"):
            QMessageBox.warning(self, "Дубликат", "Студент с таким ФИО и группой уже существует.")
            return

        self.reload()
        self.window.service.reload_gallery()

    def _on_rename_current(self) -> None:
        student_id = self._selected_id()

        if student_id is None:
            return

        row = self.table.currentRow()
        self._on_rename(self.table.item(row, 0))

    def _on_delete(self) -> None:
        student_id = self._selected_id()

        if student_id is None:
            return

        name = self.table.currentItem().text() if self.table.currentColumn() == 1 else self.table.item(self.table.currentRow(), 1).text()

        answer = QMessageBox.question(
            self,
            "Удалить студента",
            f"Удалить «{name}» вместе с эталонами и отметками журнала?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )

        if answer != QMessageBox.StandardButton.Yes:
            return

        self.db.delete_student(student_id)
        self.reload()
        self.window.service.reload_gallery()
        self.window.journal.reload()

    def _on_clear_refs(self) -> None:
        student_id = self._selected_id()

        if student_id is None:
            return

        removed = self.db.clear_references(student_id)
        self.reload()
        self.window.service.reload_gallery()
        self.window.set_status(f"Удалено эталонов: {removed} (файлы в папке остались)")
