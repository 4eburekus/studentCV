"""Геометрия PDF-таблицы.

Исторический баг: шаг координат считался от одной ширины для колонок 2+, а две
первые имели другой шаг — при 10+ датах ФИО печатались поверх столбцов. Плюс
метрики брались до setFont, поэтому ширины считались для системного 12pt, а
рисовались 8pt.
"""

from datetime import date

import pytest
from PySide6.QtGui import QFont, QImage, QPainter
from PySide6.QtWidgets import QApplication

from attendance_app import config, import_export

PAGE = 1100  # ширина альбомного A4 в px при 203 dpi
MARGIN = 18


@pytest.fixture
def painter(qapp):
    """QPainter на QImage с тем же шрифтом, что использует export_pdf.

    Шрифт ставится ДО расчёта ширин: QFontMetrics берётся из painter.font(), и
    без этого ширины считались бы для системного 12pt, а рисовались 8pt.
    """

    image = QImage(200, 100, QImage.Format.Format_RGB32)
    instance = QPainter(image)
    instance.setFont(QFont("Segoe UI", 8))

    yield instance

    if instance.isActive():
        instance.end()


def check_geometry(name, header, rows, painter, limit=PAGE - 2 * MARGIN):
    columns = import_export._column_widths(painter, header, rows, limit)
    blocks = import_export._column_blocks(columns, limit)

    assert len(columns) == len(header), (name, len(columns), len(header))
    assert all(value >= import_export.MIN_COLUMN for value in columns), (
        f"{name}: колонка уже читаемого минимума {import_export.MIN_COLUMN}px: {columns}"
    )

    # Каждое поле обязано попасть ровно в один блок (служебные колонки — в каждый).
    data_columns = list(range(len(header)))[2:]
    placed = [index for block in blocks for index in block if index >= 2]
    assert sorted(placed) == data_columns, (name, sorted(placed), data_columns)
    assert len(placed) == len(set(placed)), f"{name}: колонка попала в два блока"

    expected_labels = [0, 1] if len(header) >= 2 else [0]

    for block in blocks:
        assert block[: len(expected_labels)] == expected_labels, (
            f"{name}: блок без служебных колонок: {block}"
        )
        used = sum(columns[index] for index in block)
        assert used <= limit + 1, f"{name}: блок шириной {used}px не влезает в {limit}px"

    return columns, blocks


def test_journal_with_many_dates(painter):
    """Журнал: две широкие колонки + много узких дат. Тот самый сломанный случай."""

    dates = [f"{day:02d}.12" for day in range(1, 21)]
    header = ["Группа", "ФИО"] + dates
    rows = [
        ["23-ИСбо-4б", "Грушевский Максим Станиславович"] + ["+ 08:30"] * len(dates),
        ["23-ИСбо-4б", "Иванов Иван Иванович"] + ["О"] * len(dates),
    ]

    columns, blocks = check_geometry("журнал 20 дат", header, rows, painter)

    assert columns[1] > columns[-1], "колонка ФИО должна быть шире колонки отметки"
    assert len(blocks) >= 1


def test_arrivals_report_seven_text_columns(painter):
    """Отчёт прибытий: семь текстовых колонок — старый расчёт их ломал."""

    header = [
        "Дисциплина", "Группа", "ФИО", "Дата", "Статус", "Время прибытия",
        "Отредактировано вручную",
    ]
    rows = [
        ["Математический анализ", "23-ИСбо-4б", "Грушевский Максим Станиславович",
         "12.12.2026", "Присутствовал", "08:29:10", ""],
        ["Физика", "23-ИСбо-4б", "Петров Пётр Петрович", "12.12.2026", "Опоздал",
         "10:20:00", "да"],
    ]

    check_geometry("отчёт прибытий", header, rows, painter)


def test_single_date_table(painter):
    check_geometry("минимум", ["Группа", "ФИО", "01.01"], [["А", "Б", "+"]], painter)


def test_header_only(painter):
    check_geometry("без строк", ["Группа", "ФИО", "01.01"], [], painter)


def test_very_long_names_stay_inside_page(painter):
    check_geometry(
        "длинные имена",
        ["Дисциплина", "ФИО"],
        [["Основы проектирования распределённых высоконагруженных систем",
          "Чайка-Баталова-Эльбрусидиановна Константинина Константинович"]],
        painter,
    )


def test_semester_journal_splits_into_blocks(painter):
    """Семестровый журнал (110 дат) остаётся читаемым и режется на блоки.

    Сжать всё в одну страницу здесь нельзя: колонки по 9px не читаются.
    """

    dates = [f"{day:02d}.{month:02d}" for month in (9, 10, 11, 12) for day in range(1, 29)]
    header = ["Группа", "ФИО"] + dates

    columns, blocks = check_geometry("много колонок", header, [["Г", "Ф"] + ["+"] * len(dates)], painter)

    assert len(blocks) > 1, "таблица шире страницы — блоки обязаны появиться"
    assert all(value >= import_export.MIN_COLUMN for value in columns)


def test_blocks_repeat_label_columns(painter):
    """В каждом блоке есть группа и ФИО: иначе продолжение не прочитать."""

    dates = [f"{day:02d}.12" for day in range(1, 60)]
    header = ["Группа", "ФИО"] + dates

    _columns, blocks = check_geometry("блоки", header, [["Г", "Ф"] + ["+"] * len(dates)], painter)

    assert all(block[0] == 0 and block[1] == 1 for block in blocks), blocks


def test_narrow_page_still_fits(painter):
    """Узкая область печати не должна порождать нечитаемые или нулевые ширины."""

    columns, _blocks = check_geometry(
        "узкая страница",
        ["Группа", "ФИО", "01.12", "02.12"],
        [["ИС-21", "Иванов Иван Иванович", "+", "-"]],
        painter,
        limit=400,
    )

    assert all(value > 0 for value in columns), columns


def test_single_column_header(painter):
    columns, blocks = check_geometry("одна колонка", ["ФИО"], [["Иванов"]], painter)

    assert columns == [columns[0]]
    assert blocks == [[0]]


def test_empty_header(painter):
    assert import_export._column_widths(painter, [], [], PAGE) == []


# --------------------------------------------------------------------------- #
# Обрезка текста
# --------------------------------------------------------------------------- #


def test_elide_keeps_short_text(painter):
    assert import_export._elide(painter, "Иванов", 100) == "Иванов"


def test_elide_cuts_long_text(painter):
    long_text = "Основы проектирования распределённых высоконагруженных систем"
    result = import_export._elide(painter, long_text, 90)

    assert result != long_text
    assert result.endswith("…")


@pytest.mark.parametrize("value", ["", None])
def test_elide_handles_empty(painter, value):
    assert import_export._elide(painter, value, 50) == ""


# --------------------------------------------------------------------------- #
# Фактические файлы
# --------------------------------------------------------------------------- #


def test_export_pdf_file_is_nonempty(db, seeded, isolated_paths, qapp):
    path = isolated_paths["exports"] / "journal.pdf"
    report = import_export.export_journal(db, path, seeded["journal_id"])

    assert path.is_file()
    assert path.stat().st_size > 1500
    assert path.read_bytes().startswith(b"%PDF-")
    assert "Математический анализ" in report["journal"]


def test_multipage_table_survives(isolated_paths, qapp):
    """60 строк x 22 колонки: перенос на новую страницу не роняет рисование."""

    header = ["Группа", "ФИО"] + [f"{index:02d}.12" for index in range(1, 21)]
    rows = [[f"Г{index}", f"Студент {index} И. И."] + ["+ 08:30"] * 20 for index in range(60)]

    path = isolated_paths["exports"] / "big.pdf"
    import_export.export_pdf(path, "Большая таблица", header, rows)

    assert path.stat().st_size > 5000


def test_arrivals_pdf_single_journal(db, seeded, isolated_paths, qapp):
    header, rows = import_export.arrival_report(db, journal_id=seeded["journal_id"])
    path = isolated_paths["exports"] / "arrivals.pdf"

    import_export.export_pdf(path, "Время прибытия", header, rows)

    assert path.stat().st_size > 1500
    assert rows


def test_arrivals_pdf_all_journals(db, seeded, isolated_paths, qapp):
    db.mark(
        seeded["other_journal_id"],
        seeded["ids"]["Иванов Иван Иванович"],
        date.today(),
        config.STATUS_PRESENT,
        "10:20:00",
    )

    header, rows = import_export.arrival_report(db)
    path = isolated_paths["exports"] / "arrivals_all.pdf"

    import_export.export_pdf(path, "Время прибытия", header, rows)

    assert path.stat().st_size > 1500
    assert {row[0] for row in rows} == {"Математический анализ", "Физика"}


def test_xlsx_freezes_header_and_sizes_columns(db, seeded, isolated_paths):
    from openpyxl import load_workbook

    path = isolated_paths["exports"] / "journal.xlsx"
    import_export.export_journal(db, path, seeded["journal_id"])

    book = load_workbook(path)
    sheet = book.active

    assert sheet.freeze_panes == "C2"
    assert sheet.cell(row=1, column=2).value == "ФИО"
    assert sheet.max_row == 1 + 3
    assert sheet.cell(row=2, column=2).value == "Иванов Иван Иванович"
    book.close()


def test_csv_uses_semicolon_and_bom(db, seeded, isolated_paths):
    """Excel по умолчанию читает csv в cp1251: без BOM кириллица превратится в кашу."""

    path = isolated_paths["exports"] / "journal.csv"
    import_export.export_journal(db, path, seeded["journal_id"])

    raw = path.read_bytes()

    assert raw.startswith(b"\xef\xbb\xbf")
    assert b";" in raw
