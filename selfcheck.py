"""Быстрая проверка без GUI: импорт всех модулей, схема БД, импорт и выгрузка."""

import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from attendance_app import config, import_export
from attendance_app.db import Database
from attendance_app import lessons
from attendance_app.names import NameIndex, normalize


def check_names() -> None:
    assert normalize("  ИВАНОВ   Иван ё ") == "иванов иван е", normalize("  ИВАНОВ   Иван ё ")

    class Row(dict):
        pass

    index = NameIndex([Row(id=1, full_name="Иванов Иван Иванович")])
    assert index.find("иванов иван иванович") == 1
    assert index.find("Иванов_Иван_Иванович") == 1, index.find("Иванов_Иван_Иванович")
    assert index.find("Петров Пётр") is None


def check_lessons() -> None:
    from datetime import datetime

    assert lessons.current_lesson(datetime(2026, 12, 11, 9, 0)) is not None
    assert lessons.current_lesson(datetime(2026, 12, 11, 3, 0)) is None
    assert lessons.status_for_arrival(datetime(2026, 12, 11, 8, 30)) == config.STATUS_PRESENT
    assert lessons.status_for_arrival(datetime(2026, 12, 11, 9, 15)) == config.STATUS_LATE


def check_db(tmp: Path) -> None:
    db = Database(tmp / "test.db")

    ivan = db.add_student("Иванов Иван Иванович", "ИС-21")
    assert ivan is not None
    assert db.add_student("Иванов Иван Иванович", "ИС-21") is None, "дубликат не должен создаваться"

    petr = db.add_student("Петров Пётр Петрович", "ИС-21")

    today = date.today()
    yesterday = today - timedelta(days=1)

    db.mark(ivan, today, config.STATUS_PRESENT, "08:29:10", manual=False)
    db.mark(ivan, today, config.STATUS_LATE, "10:20:00", manual=True)
    cell = db.get_mark(ivan, today)
    assert cell["status"] == config.STATUS_LATE and cell["manual"] == 1, dict(cell)

    # Ручная смена статуса без времени не должна затирать время прихода.
    db.mark(ivan, today, config.STATUS_PRESENT, None, manual=True, keep_time=True)
    assert db.get_mark(ivan, today)["arrival_time"] == "10:20:00"

    db.add_day(yesterday)
    students, dates, cells = db.journal()
    assert yesterday in dates, "добавленная дата обязана стать столбцом"
    assert len(students) == 2

    db.mark(petr, yesterday, config.STATUS_ABSENT, None, manual=True)
    db.remove_day(yesterday)
    assert yesterday not in db.journal()[1], "после удаления даты столбца быть не должно"

    db.delete_student(petr)
    assert len(db.students()) == 1

    db.close()

def check_import_export(tmp: Path) -> None:
    # PDF рисует Qt, ему нужен созданный QGuiApplication (в тесте — без окна).
    from PySide6.QtWidgets import QApplication

    if QApplication.instance() is None:
        QApplication([])

    source = tmp / "students.csv"
    # Типичный экспорт из Excel: точка с запятой и cp1251.
    source.write_bytes("группа;ФИО\r\nИС-21;Иванов Иван Иванович\r\nИС-21;Петров Пётр Петрович\r\n".encode("cp1251"))

    result = import_export.import_students(source)
    assert result.total == 2, (result.total, result.skipped)
    assert result.rows[0].full_name == "Иванов Иван Иванович", result.rows[0]
    assert result.rows[0].group_number == "ИС-21"

    db = Database(tmp / "io.db")

    for row in result.rows:
        db.add_student(row.full_name, row.group_number)

    student = db.students()[0]
    today = date.today()
    db.add_day(today)
    db.mark(student["id"], today, config.STATUS_LATE, "10:20:00", manual=False)

    for suffix in (".csv", ".xlsx", ".pdf"):
        target = tmp / f"journal{suffix}"
        report = import_export.export_journal(db, target)
        assert target.is_file(), f"файл {suffix} не создан"
        assert target.stat().st_size > 0, f"пустой файл {suffix}"
        print(f"  {suffix}: {target.stat().st_size} байт, строк {report['rows']}")

    # .xls Excel-библиотекой не пишется — должны quietly отдать .xlsx
    report = import_export.export_journal(db, tmp / "journal.xls")
    assert report["path"].suffix == ".xlsx", report["path"]

    header, rows = import_export.arrival_report(db)
    assert rows and rows[0][4] == "10:20:00", rows

    # Windows не даёт удалить temp-папку, пока соединение с БД открыто.
    db.close()


def main() -> int:
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        check_names()
        check_lessons()
        check_db(tmp)
        print("db ok")
        check_import_export(tmp)
        print("import/export ok")

    print("ALL OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
