"""Импорт студентов и выгрузка журнала.

Чтение таблиц — то, что пользователь делает чаще всего и где легче всего
поймать молчаливую потерю строк: другой разделитель, cp1251, заголовок не на
своём месте.
"""

from datetime import date, timedelta

import pytest

from attendance_app import config, import_export


# --------------------------------------------------------------------------- #
# Импорт: форматы и кодировки
# --------------------------------------------------------------------------- #


def write_csv(path, text, encoding="utf-8-sig"):
    path.write_bytes(text.encode(encoding))
    return path


@pytest.mark.parametrize(
    "delimiter, encoding",
    [
        (";", "utf-8-sig"),
        (";", "cp1251"),
        (",", "utf-8"),
        ("\t", "utf-8-sig"),
    ],
    ids=["Excel-semicolon", "cp1251", "comma", "tab"],
)
def test_import_csv_delimiters_and_encodings(tmp_path, delimiter, encoding):
    path = write_csv(
        tmp_path / "s.csv",
        delimiter.join(["группа", "ФИО"]) + "\r\n"
        + delimiter.join(["ИС-21", "Иванов Иван Иванович"]) + "\r\n"
        + delimiter.join(["ИС-21", "Петров Пётр Петрович"]) + "\r\n",
        encoding=encoding,
    )

    result = import_export.import_students(path)

    assert result.total == 2, result.skipped
    assert result.rows[0].full_name == "Иванов Иван Иванович"
    assert result.rows[0].group_number == "ИС-21"


@pytest.mark.parametrize(
    "headers",
    [["ФИО", "Группа"], ["Группа", "ФИО"], ["фио", "группа"], ["Фамилия", "Группировка"], ["student", "group"]],
)
def test_import_column_order_and_case(tmp_path, headers):
    """Порядок и регистр заголовков не важны — значения идут по своим колонкам."""

    # Значения подставляются в том же порядке, что заголовки: иначе тест сам
    # противоречит себе, а парсер обязан доверять шапке, а не угадывать.
    row = []

    for header in headers:
        low = header.lower()
        row.append("Иванов И. И." if any(key in low for key in ("фио", "фамилия", "student")) else "ИС-21")

    path = write_csv(tmp_path / "s.csv", "\t".join(headers) + "\n" + "\t".join(row) + "\n")

    result = import_export.import_students(path)

    assert result.total == 1, result.skipped
    assert result.rows[0].full_name == "Иванов И. И."
    assert result.rows[0].group_number == "ИС-21"


def test_import_without_header(tmp_path):
    """Таблица без шапки: колонки угадываются, первая строка не теряется."""

    path = write_csv(tmp_path / "s.csv", "ИС-21;Иванов Иван Иванович\nИС-21;Петров Пётр Петрович\n")

    result = import_export.import_students(path)

    assert result.total == 2, result.skipped


def test_import_skips_group_when_absent(tmp_path):
    path = write_csv(tmp_path / "s.csv", "ФИО\nИванов Иван Иванович\n")

    result = import_export.import_students(path)

    assert result.total == 1
    assert result.rows[0].group_number == "без группы"
    assert any("не указана группа" in text for text in result.skipped), result.skipped


def test_import_ignores_blank_and_header_like_lines(tmp_path):
    path = write_csv(
        tmp_path / "s.csv",
        "Группа;ФИО\n\nИС-21;Иванов Иван Иванович\nГруппа;ФИО\nИС-21;  \n",
    )

    result = import_export.import_students(path)

    assert [row.full_name for row in result.rows] == ["Иванов Иван Иванович"], result.rows


def test_import_empty_file(tmp_path):
    path = tmp_path / "empty.csv"
    path.write_text("", encoding="utf-8")

    result = import_export.import_students(path)

    assert result.total == 0
    assert result.skipped, "пустой файл должен объяснить, что не так"


def test_import_xlsx_roundtrip(tmp_path, db):
    """xlsx пишется и читается нашим же кодом."""

    path = tmp_path / "students.xlsx"
    import_export.export_xlsx(path, ["Группа", "ФИО"], [["ИС-21", "Иванов Иван Иванович"]])

    result = import_export.import_students(path)

    assert result.total == 1
    assert result.rows[0].full_name == "Иванов Иван Иванович"


def test_import_unknown_extension(tmp_path):
    path = tmp_path / "students.odt"
    path.write_text("текст", encoding="utf-8")

    with pytest.raises(ValueError, match="Неподдерживаемый формат"):
        import_export.import_students(path)


def test_import_missing_file():
    with pytest.raises(FileNotFoundError):
        import_export.import_students("Z:/нет_такого_файла.csv")


def test_import_old_xls_explains_xlrd(tmp_path):
    """Без xlrd — понятная инструкция, а не падение внутри библиотеки."""

    path = tmp_path / "students.xls"
    # Магические байты OLE2 (настоящий .xls), дальше — мусор.
    path.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"junk")

    try:
        import xlrd  # noqa: F401
    except ImportError:
        with pytest.raises(ValueError, match="xlrd"):
            import_export.import_students(path)
    else:
        pytest.skip("xlrd установлен — ветка с подсказкой неактуальна")


# --------------------------------------------------------------------------- #
# Выгрузка журнала
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("suffix, floor", [(".csv", 100), (".xlsx", 3000), (".pdf", 1500)])
def test_export_journal_formats(db, seeded, isolated_paths, qapp, suffix, floor):
    """Пороги разные: csv — голый текст, xlsx/pdf содержат упаковку."""

    path = isolated_paths["exports"] / f"journal{suffix}"
    report = import_export.export_journal(db, path, seeded["journal_id"])

    assert path.is_file()
    assert path.stat().st_size > floor, (suffix, path.stat().st_size)
    assert report["students"] == 3
    assert report["dates"] == len(seeded["days"])
    assert report["rows"] == 3


def test_export_journal_names_the_subject(db, seeded, isolated_paths, qapp):
    """Журналов у группы несколько — без дисциплины файл не опознать."""

    path = isolated_paths["exports"] / "journal.csv"
    report = import_export.export_journal(db, path, seeded["journal_id"])

    assert "Математический анализ" in report["journal"]
    assert "ИС-21" in report["journal"]


def test_export_journal_unknown_id(db, isolated_paths, qapp):
    with pytest.raises(ValueError, match="не найден"):
        import_export.export_journal(db, isolated_paths["exports"] / "x.csv", 999999)


def test_export_journal_xls_falls_back_to_xlsx(db, seeded, isolated_paths, qapp):
    """openpyxl пишет только xlsx: файл должен получиться, а не упасть."""

    requested = isolated_paths["exports"] / "journal.xls"
    report = import_export.export_journal(db, requested, seeded["journal_id"])

    assert report["path"].suffix == ".xlsx"
    assert report["path"].is_file()
    assert not requested.exists()


def test_export_journal_unknown_suffix(db, seeded, isolated_paths, qapp):
    with pytest.raises(ValueError, match="Неподдерживаемый формат"):
        import_export.export_journal(db, isolated_paths["exports"] / "journal.docx", seeded["journal_id"])


def test_export_csv_contains_marks_with_time(db, seeded, isolated_paths):
    path = isolated_paths["exports"] / "journal.csv"
    import_export.export_journal(db, path, seeded["journal_id"])

    text = path.read_text(encoding="utf-8-sig")

    assert "Иванов Иван Иванович" in text
    assert "+ 08:" in text or "О 08:" in text, text[:300]


def test_export_without_times_drops_clock(db, seeded, isolated_paths, qapp):
    path = isolated_paths["exports"] / "plain.csv"
    import_export.export_journal(db, path, seeded["journal_id"], with_times=False)

    text = path.read_text(encoding="utf-8-sig")

    assert "08:" not in text, text[:300]


def test_export_respects_period(db, seeded, isolated_paths):
    """За пределами периода отметки не попадают в файл."""

    path = isolated_paths["exports"] / "one_day.csv"
    only = seeded["days"][0]
    report = import_export.export_journal(db, path, seeded["journal_id"], since=only, until=only)

    assert report["dates"] == 1


def test_journals_export_independently(db, seeded, isolated_paths):
    """Выгрузка второго журнала не содержит отметок первого."""

    other = seeded["other_journal_id"]
    path = isolated_paths["exports"] / "other.csv"
    report = import_export.export_journal(db, path, other)

    assert report["rows"] == 3
    text = path.read_text(encoding="utf-8-sig")
    # В журнале "Физика" отметок нет -> все ячейки "-", времени нет.
    assert "08:" not in text, text[:200]


# --------------------------------------------------------------------------- #
# Плоский отчёт прибытий
# --------------------------------------------------------------------------- #


def test_arrival_report_header(db, seeded):
    header, rows = import_export.arrival_report(db, journal_id=seeded["journal_id"])

    assert header == [
        "Дисциплина",
        "Группа",
        "ФИО",
        "Дата",
        "Статус",
        "Время прибытия",
        "Отредактировано вручную",
    ]
    assert rows, "в заполненном журнале нет строк"


def test_arrival_report_single_journal(db, seeded):
    header, rows = import_export.arrival_report(db, journal_id=seeded["journal_id"])

    assert {row[0] for row in rows} == {"Математический анализ"}
    assert len(rows) == seeded["marks"]


def test_arrival_report_all_journals(db, seeded):
    """Без journal_id — все журналы с отметками одним файлом."""

    today = date.today()
    db.mark(seeded["other_journal_id"], seeded["ids"]["Иванов Иван Иванович"], today,
            config.STATUS_PRESENT, "10:20:00")

    header, rows = import_export.arrival_report(db)

    subjects = {row[0] for row in rows}
    assert subjects == {"Математический анализ", "Физика"}, subjects
    assert header[0] == "Дисциплина"


def test_arrival_report_carries_time_and_manual_flag(db, seeded):
    db.mark(seeded["journal_id"], seeded["ids"]["Петров Пётр Петрович"], seeded["days"][0],
            config.STATUS_LATE, "10:20:00", manual=True)

    header, rows = import_export.arrival_report(db, journal_id=seeded["journal_id"])

    petrov = [row for row in rows if row[2] == "Петров Пётр Петрович" and row[3] == f"{seeded['days'][0]:%d.%m.%Y}"]
    assert petrov, rows
    assert petrov[0][5] == "10:20:00"
    assert petrov[0][6] == "да"


def test_arrival_report_empty_journal(db, isolated_paths, qapp):
    journal_id = db.add_journal("Химия", "ИС-77")

    header, rows = import_export.arrival_report(db, journal_id=journal_id)

    assert rows == []


# --------------------------------------------------------------------------- #
# Имена файлов
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "value, expected",
    [
        ("Математический анализ", "Математический анализ"),
        ("  spaced   name  ", "spaced name"),
        ("Дисциплина.1", "Дисциплина.1"),
    ],
)
def test_safe_filename_keeps_readable_names(value, expected):
    assert import_export.safe_filename(value) == expected


@pytest.mark.parametrize("value", ['Дисциплина: "тест"/2', "а<б>в|г\\д", "тест?*", "x\x01y"])
def test_safe_filename_removes_unsafe_characters(value):
    result = import_export.safe_filename(value)

    assert result
    for forbidden in '<>:"/\\|?*':
        assert forbidden not in result, (value, result)
    assert not any(ord(char) < 32 for char in result), result


@pytest.mark.parametrize("value", ["", None, "   ", "...", " . "])
def test_safe_filename_fallback(value):
    assert import_export.safe_filename(value) == "journal"


def test_safe_filename_limit():
    assert len(import_export.safe_filename("д" * 200, limit=40)) <= 40


def test_safe_filename_empty_variants():
    for value in ("", None, "   ", "..."):
        assert import_export.safe_filename(value) == "journal", value
