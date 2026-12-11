"""Импорт студентов и выгрузка журнала.

Чтение: .csv/.tsv (csv из stdlib, кодировку подбираем), .xlsx (openpyxl),
старый .xls (xlrd). Запись: .csv, .xlsx, .pdf — PDF рисуется через Qt, чтобы
кириллица не требовала отдельного пакета со шрифтами.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from . import config, lessons

# Строки, которые не должны попасть в импорт как студенты.
HEADER_HINTS = ("фио", "фамилия", "групп", "student", "name", "г/п")

NAME_COLUMNS = ("фио", "фамилия", "студент", "name", "full_name")
GROUP_COLUMNS = ("групп", "группа", "group")

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass
class StudentRow:
    full_name: str
    group_number: str


@dataclass
class ImportResult:
    rows: list[StudentRow]
    skipped: list[str]
    source: str

    @property
    def total(self) -> int:
        return len(self.rows)


def _decode_cell(value) -> str:
    if value is None:
        return ""

    if isinstance(value, float) and value.is_integer():
        return str(int(value))

    return str(value).strip()


def _pick_columns(headers: list[str]) -> tuple[int | None, int | None]:
    """Номера колонок ФИО и группы по первой строке таблицы."""

    name_index = group_index = None

    for index, header in enumerate(headers):
        low = header.strip().lower()

        if name_index is None and any(hint in low for hint in NAME_COLUMNS):
            name_index = index

        if group_index is None and any(hint in low for hint in GROUP_COLUMNS):
            group_index = index

    return name_index, group_index


def _looks_like_header(cells: list[str]) -> bool:
    lowered = [cell.strip().lower() for cell in cells]

    return any(hint in cell for cell in lowered for hint in HEADER_HINTS)


def _rows_from_grid(grid: list[list[str]], source: str) -> ImportResult:
    rows: list[StudentRow] = []
    skipped: list[str] = []

    if not grid:
        return ImportResult(rows, ["Файл пуст"], source)

    name_index, group_index = _pick_columns(grid[0])
    start = 1

    if name_index is None:
        # Шапки нет: считаем, что колонки идут как «группа, ФИО» или «ФИО, группа».
        name_index, group_index = 0, 1
        start = 0

        if len(grid[0]) >= 2 and grid[0][1].strip():
            # Если вторая колонка больше похожа на ФИО, чем первая, меняем местами.
            if len(_decode_cell(grid[0][1])) > len(_decode_cell(grid[0][0])):
                name_index, group_index = 1, 0

    for line_no, cells in enumerate(grid[start:], start=start + 1):
        if not cells:
            continue

        if start == 0 and line_no == start + 1 and _looks_like_header(cells):
            continue

        name = _decode_cell(cells[name_index]) if name_index < len(cells) else ""
        group = _decode_cell(cells[group_index]) if group_index is not None and group_index < len(cells) else ""

        if not name:
            continue

        if _looks_like_header([name, group]):
            continue

        if not group:
            skipped.append(f"строка {line_no}: не указана группа — «{name}»")
            group = "без группы"

        rows.append(StudentRow(full_name=name, group_number=group))

    if not rows:
        skipped.append("Ни одной строки с ФИО не найдено")

    return ImportResult(rows, skipped, source)


def _read_csv(path: Path) -> list[list[str]]:
    last_error: Exception | None = None

    for encoding in ("utf-8-sig", "cp1251", "utf-8"):
        try:
            with path.open("r", encoding=encoding, newline="") as handle:
                dialect = csv.Sniffer().sniff(handle.read(4096), delimiters=";,\t")
                handle.seek(0)
                return [[_decode_cell(cell) for cell in row] for row in csv.reader(handle, dialect)]
        except UnicodeDecodeError as error:
            last_error = error
        except csv.Error:
            with path.open("r", encoding=encoding, newline="") as handle:
                return [[_decode_cell(cell) for cell in row] for row in csv.reader(handle)]
        except Exception as error:  # noqa: BLE001
            last_error = error

    raise ValueError(f"Не удалось прочитать CSV ({last_error})")


def _read_xlsx(path: Path) -> list[list[str]]:
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True)
    sheet = workbook.active
    grid = [[_decode_cell(cell) for cell in row] for row in sheet.iter_rows(values_only=True)]
    workbook.close()

    return grid


def _read_xls(path: Path) -> list[list[str]]:
    try:
        import xlrd
    except ImportError as error:
        raise ValueError(
            "Формат .xls читается через пакет xlrd. Установи его "
            "(pip install xlrd) или сохрани файл как .xlsx / .csv."
        ) from error

    book = xlrd.open_workbook(str(path))
    sheet = book.sheet_by_index(0)

    return [[_decode_cell(sheet.cell_value(r, c)) for c in range(sheet.ncols)] for r in range(sheet.nrows)]


def import_students(path: str | Path) -> ImportResult:
    """Читает файл со студентами: колонки «ФИО» и «группа» в любом порядке."""

    path = Path(path)

    if not path.is_file():
        raise FileNotFoundError(f"Файл не найден: {path}")

    suffix = path.suffix.lower()

    if suffix in (".csv", ".tsv", ".txt"):
        grid = _read_csv(path)
    elif suffix == ".xlsx":
        grid = _read_xlsx(path)
    elif suffix == ".xls":
        grid = _read_xls(path)
    else:
        raise ValueError(f"Неподдерживаемый формат: {suffix} (нужен csv, xls или xlsx)")

    return _rows_from_grid(grid, path.name)


# --------------------------------------------------------------------------- #
# Выгрузка
# --------------------------------------------------------------------------- #


def _journal_matrix(db, group_number: str | None, since: date | None, until: date | None):
    students, dates, cells = db.journal(group_number=group_number, since=since, until=until)

    header = ["Группа", "ФИО"] + [item.strftime("%d.%m.%Y") for item in dates]
    rows: list[list[str]] = []

    for student in students:
        row = [student["group_number"], student["full_name"]]

        for day in dates:
            cell = cells.get((student["id"], day.isoformat()))
            row.append(_cell_text(cell))

        rows.append(row)

    return header, rows, students, dates, cells


def _cell_text(cell) -> str:
    if cell is None:
        return config.STATUS_LABELS[config.STATUS_ABSENT]

    label = config.STATUS_LABELS.get(cell["status"], cell["status"])
    arrival = cell["arrival_time"]

    if arrival and cell["status"] != config.STATUS_ABSENT:
        return f"{label} {arrival}"

    return label


def export_csv(path: Path, header: list[str], rows: list[list[str]]) -> None:
    # Excel по умолчанию открывает csv в cp1251; utf-8-sig с BOM читается верно.
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, delimiter=";")
        writer.writerow(header)
        writer.writerows(rows)


def export_xlsx(path: Path, header: list[str], rows: list[list[str]]) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Журнал"

    sheet.append(header)

    for cell in sheet[1]:
        cell.font = Font(bold=True)

    for row in rows:
        sheet.append(row)

    for column in range(1, len(header) + 1):
        width = max(
            len(str(sheet.cell(row=line, column=column).value or ""))
            for line in range(1, sheet.max_row + 1)
        )
        sheet.column_dimensions[sheet.cell(row=1, column=column).column_letter].width = min(
            28, max(10, width + 2)
        )

    sheet.freeze_panes = "C2"
    workbook.save(path)


def export_pdf(path: Path, title: str, header: list[str], rows: list[list[str]]) -> None:
    """PDF рисует Qt: системные шрифты дают кириллицу без отдельного пакета."""

    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import (
        QColor,
        QFont,
        QPainter,
        QPageLayout,
        QPageSize,
        QPen,
        QPdfWriter,
    )

    writer = QPdfWriter(str(path))
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setPageOrientation(QPageLayout.Orientation.Landscape)
    writer.setResolution(203)
    writer.setTitle(title)

    painter = QPainter(writer)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    width = painter.viewport().width()
    height = painter.viewport().height()
    margin = 18
    row_height = 20

    body = QFont("Segoe UI", 8)
    bold = QFont("Segoe UI", 8, QFont.Weight.Bold)
    title_font = QFont("Segoe UI", 12, QFont.Weight.Bold)

    # Две первые колонки (группа, ФИО) шире остальных с их "+"/"-".
    label_width = max(60, int(width * 0.16))
    cell_width = max(26, (width - 2 * margin - 2 * label_width) // max(1, len(header) - 2))

    center = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignHCenter
    left = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft

    def draw_header(y: int) -> int:
        painter.setFont(bold)

        for index, text in enumerate(header):
            x = margin + index * cell_width

            if index < 2:
                x = margin + index * label_width

            painter.drawText(QRectF(x, y, cell_width if index > 1 else label_width, row_height), center, text)

        return y + row_height

    y = margin
    painter.setFont(title_font)
    painter.drawText(QRectF(margin, y, width - 2 * margin, 26), left, title)
    y += 34

    y = draw_header(y)

    pen = QPen(QColor(190, 190, 190))
    pen.setWidthF(0.4)

    for row in rows:
        if y + row_height > height - margin:
            painter.end()
            painter.begin(writer)
            y = margin
            y = draw_header(y)

        painter.setFont(body)

        for index, text in enumerate(row):
            x = margin + index * cell_width
            column_width = cell_width

            if index < 2:
                x = margin + index * label_width
                column_width = label_width

            painter.setPen(QPen(QColor(20, 20, 20)))
            painter.drawText(QRectF(x, y, column_width - 4, row_height), center, text)

        painter.setPen(pen)
        painter.drawLine(margin, y + row_height, width - margin, y + row_height)
        y += row_height

    painter.end()


def export_journal(
    db,
    path: str | Path,
    group_number: str | None = None,
    since: date | None = None,
    until: date | None = None,
    with_times: bool = True,
) -> dict:
    """Выгружает журнал (группа, ФИО, отметки и время прибытия) в выбранный формат."""

    path = Path(path)
    header, rows, students, dates, _cells = _journal_matrix(db, group_number, since, until)

    if not with_times:
        rows = [[cell.split(" ")[0] if " " in cell else cell for cell in row] for row in rows]

    suffix = path.suffix.lower()
    title = "Журнал посещаемости"

    if group_number:
        title += f" — группа {group_number}"

    if dates:
        title += f" ({dates[0].strftime('%d.%m.%Y')} — {dates[-1].strftime('%d.%m.%Y')})"

    if suffix == ".csv":
        export_csv(path, header, rows)
    elif suffix in (".xlsx", ".xlsm"):
        export_xlsx(path, header, rows)
    elif suffix == ".xls":
        # Excel-библиотека пишет только .xlsx: пишем рядом и говорим об этом.
        path = path.with_suffix(".xlsx")
        export_xlsx(path, header, rows)
    elif suffix == ".pdf":
        export_pdf(path, title, header, rows)
    else:
        raise ValueError(f"Неподдерживаемый формат выгрузки: {suffix}")

    return {"path": path, "students": len(students), "dates": len(dates), "rows": len(rows)}


def arrival_report(db, group_number: str | None = None, day: date | None = None) -> tuple[list[str], list[list[str]]]:
    """Плоская таблица «группа, ФИО, дата, статус, время прибытия»."""

    day = day or date.today()
    students, dates, cells = db.journal(group_number=group_number)

    header = ["Группа", "ФИО", "Дата", "Статус", "Время прибытия", "Отредактировано вручную"]
    rows = []

    for student in students:
        for item in dates:
            if day and item != day:
                continue

            cell = cells.get((student["id"], item.isoformat()))

            if cell is None:
                continue

            rows.append(
                [
                    student["group_number"],
                    student["full_name"],
                    item.strftime("%d.%m.%Y"),
                    config.STATUS_NAMES.get(cell["status"], cell["status"]),
                    cell["arrival_time"] or "",
                    "да" if cell["manual"] else "",
                ]
            )

    return header, rows


def lessons_summary() -> str:
    """Строка расписания для подсказки в интерфейсе."""

    return ", ".join(f"{item.number}: {item.start}-{item.end}" for item in lessons())
