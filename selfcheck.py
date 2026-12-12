"""Быстрая проверка без GUI: импорт всех модулей, схема БД, импорт и выгрузка."""

import sqlite3
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

import numpy as np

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
    sidor = db.add_student("Сидоров Сидор Сидорович", "ИС-31")

    # Эталоны при удалении журнала должны пережить его.
    assert db.add_reference(ivan, "iface.jpg", np.arange(8, dtype=np.float32), face_px=120)
    assert db.add_reference(sidor, "iface.jpg", np.ones(8, dtype=np.float32), face_px=200)

    # ------------------------------------------------------------------ #
    # Журнал = пара (дисциплина, группа)
    # ------------------------------------------------------------------ #

    algebra = db.add_journal("Математика", "ИС-21")
    assert algebra is not None
    assert db.add_journal("Математика", "ИС-21") is None, "та же пара — тот же журнал"
    assert db.add_journal(" Математика ", " ИС-21 ") is None, "пробелы не обходят UNIQUE"

    # Та же дисциплина в другой группе — отдельный журнал со своими датами.
    geometry = db.add_journal("Математика", "ИС-31")
    assert geometry is not None and geometry != algebra

    for bad in ("", "   "):
        try:
            db.add_journal(bad, "ИС-21")
        except ValueError:
            pass
        else:
            raise AssertionError(f"пустая дисциплина «{bad}» должна давать ValueError")

    try:
        db.add_journal("Математика", "")
    except ValueError:
        pass
    else:
        raise AssertionError("пустая группа должна давать ValueError")

    assert db.journal_count() == 2, db.journal_count()
    assert db.journal_groups() == ["ИС-21", "ИС-31"], db.journal_groups()
    row = db.journal_by_name(" Математика ", "ИС-21")
    assert row is not None and row["id"] == algebra, "поиск по имени должен резать пробелы"
    assert Database.journal_title(row) == "Математика — ИС-21", Database.journal_title(row)

    # ------------------------------------------------------------------ #
    # Отметки: журнал — первый аргумент, чужому журналу они не видны
    # ------------------------------------------------------------------ #

    today = date.today()
    yesterday = today - timedelta(days=1)
    lastweek = today - timedelta(days=7)

    assert db.add_day(algebra, today) is True
    db.mark(algebra, ivan, today, config.STATUS_PRESENT, "08:29:10", manual=False)
    db.mark(algebra, ivan, today, config.STATUS_LATE, "10:20:00", manual=True)
    cell = db.get_mark(algebra, ivan, today)
    assert cell["status"] == config.STATUS_LATE and cell["manual"] == 1, dict(cell)

    assert db.get_mark(geometry, ivan, today) is None, "отметка журнала А не видна в журнале Б"

    # Ручная смена статуса без времени не должна затирать время прихода.
    db.mark(algebra, ivan, today, config.STATUS_PRESENT, None, manual=True, keep_time=True)
    assert db.get_mark(algebra, ivan, today)["arrival_time"] == "10:20:00", db.get_mark(algebra, ivan, today)

    # Без keep_time время затирается — иначе правка «в пустую» оставила бы старое.
    db.mark(algebra, ivan, today, config.STATUS_LATE, None, manual=True)
    assert db.get_mark(algebra, ivan, today)["arrival_time"] is None
    db.mark(algebra, ivan, today, config.STATUS_LATE, "10:20:00", manual=True)

    db.mark(geometry, sidor, today, config.STATUS_ABSENT, None, manual=False)

    students_a, dates_a, cells_a = db.journal(algebra)
    students_b, dates_b, cells_b = db.journal(geometry)
    assert dates_a == [today], dates_a
    assert [s["full_name"] for s in students_a] == ["Иванов Иван Иванович", "Петров Пётр Петрович"], students_a
    assert dates_b == [today], dates_b
    assert [s["full_name"] for s in students_b] == ["Сидоров Сидор Сидорович"], students_b
    assert cells_a[(ivan, today.isoformat())]["status"] == config.STATUS_LATE, cells_a
    assert cells_a.get((petr, today.isoformat())) is None, "у Петрова сегодня отметки нет"
    assert (ivan, today.isoformat()) not in cells_b, "ячейки журналов не пересекаются"

    # Одна и та же дата в двух журналах — независимые столбцы и независимые отметки.
    assert db.add_day(algebra, yesterday) is True
    db.mark(algebra, petr, yesterday, config.STATUS_ABSENT, None, manual=True)
    assert db.add_day(algebra, lastweek) is True
    assert db.add_day(algebra, lastweek) is False, "повтор даты в одном журнале не создаётся"
    assert db.registered_days(algebra) == [lastweek, yesterday, today], db.registered_days(algebra)
    assert db.registered_days(geometry) == [], "даты журнала А не переносятся в Б"

    assert db.record_count(algebra) == 2 and db.record_count(geometry) == 1
    assert db.record_count() == 3, db.record_count()
    assert db.dates_with_records(algebra) == [yesterday, today]
    assert db.dates_with_records(geometry) == [today]

    assert db.remove_day(geometry, today) == 1, "удаление даты снимает отметки своего журнала"
    assert db.registered_days(geometry) == []
    assert db.dates_with_records(geometry) == []
    assert db.registered_days(algebra) == [lastweek, yesterday, today], "журнал А не задет"
    assert db.get_mark(algebra, petr, yesterday) is not None

    # ------------------------------------------------------------------ #
    # Удаление журнала
    # ------------------------------------------------------------------ #

    students_before = len(db.students())
    refs_before = db.students_with_references()

    removed = db.delete_journal(algebra)
    assert removed == {"marks": 2, "days": 3}, removed
    assert db.get_journal(algebra) is None
    assert db.journal_by_name("Математика", "ИС-21") is None
    assert db.record_count(algebra) == 0 and db.registered_days(algebra) == []
    assert db.journal(algebra) == ([], [], {}), "несуществующий журнал даёт пустую выборку"
    assert len(db.students()) == students_before, "журнал удаляется, студенты остаются"
    assert db.students_with_references() == refs_before, "эталоны ни при чём"
    assert db.record_count() == db.record_count(geometry)
    assert len(db.gallery()[sidor]) == 1, db.gallery()

    # ------------------------------------------------------------------ #
    # Студенты журнала и переименование
    # ------------------------------------------------------------------ #

    assert [s["full_name"] for s in db.students_of_journal(geometry)] == ["Сидоров Сидор Сидорович"]
    assert db.students_of_journal(algebra) == [], "журнала нет — людей нет"
    assert db.student_group(ivan) == "ИС-21"
    assert db.student_group(10 ** 6) is None

    physics = db.add_journal("Физика", "ИС-21")
    assert db.rename_journal(physics, "Математика", "ИС-31") is False, "пара уже занята"
    assert db.get_journal(physics)["subject"] == "Физика", "неудачное переименование не трогает журнал"
    assert db.rename_journal(physics, "Алгебра", "ИС-21") is True
    assert db.journal_by_name("Алгебра", "ИС-21")["id"] == physics

    listed = {r["id"]: r for r in db.journals()}
    assert set(listed) == {physics, geometry}, sorted(listed)
    assert listed[physics]["student_count"] == 2, dict(listed[physics])
    assert listed[physics]["mark_count"] == 0 and listed[physics]["day_count"] == 0
    assert [r["subject"] for r in db.journals("ИС-31")] == ["Математика"]

    db.delete_student(petr)
    assert len(db.students()) == 2, db.students()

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
    db.add_student("Сидоров Сидор Сидорович", "ИС-31")

    ivan = db.student_by_name("Иванов Иван Иванович", "ИС-21")["id"]
    petr = db.student_by_name("Петров Пётр Петрович", "ИС-21")["id"]
    sidor = db.student_by_name("Сидоров Сидор Сидорович", "ИС-31")["id"]

    today = date.today()
    yesterday = today - timedelta(days=1)

    algebra = db.add_journal("Алгебра", "ИС-21")
    physics = db.add_journal("Физика", "ИС-21")
    geodesy = db.add_journal("Геодезия", "ИС-31")

    db.add_day(algebra, today)
    db.mark(algebra, ivan, today, config.STATUS_LATE, "10:20:00", manual=False)
    db.mark(algebra, petr, today, config.STATUS_PRESENT, "08:55:00", manual=True)

    db.add_day(physics, today)
    db.mark(physics, ivan, today, config.STATUS_PRESENT, "08:40:00", manual=True)

    db.add_day(geodesy, yesterday)
    db.mark(geodesy, sidor, yesterday, config.STATUS_ABSENT, None, manual=False)

    for suffix in (".csv", ".xlsx", ".pdf"):
        target = tmp / f"journal{suffix}"
        report = import_export.export_journal(db, target, journal_id=algebra)
        assert target.is_file(), f"файл {suffix} не создан"
        assert target.stat().st_size > 0, f"пустой файл {suffix}"
        # Журналов у группы несколько — дисциплина обязана быть в заголовке.
        assert "Алгебра" in report["journal"], report["journal"]
        assert "ИС-21" in report["journal"], report["journal"]
        assert report["students"] == 2 and report["dates"] == 1, report
        assert report["rows"] == 2, report
        print(f"  {suffix}: {target.stat().st_size} байт, строк {report['rows']}, «{report['journal']}»")

    # .xls Excel-библиотекой не пишется — должны отдать .xlsx с тем же именем.
    report = import_export.export_journal(db, tmp / "journal.xls", journal_id=physics)
    assert report["path"].suffix == ".xlsx", report["path"]
    assert "Физика" in report["journal"], report["journal"]

    # Время прибытия по желанию выгружается или нет.
    with_times = import_export.export_journal(db, tmp / "times.csv", journal_id=algebra)
    assert "10:20:00" in (tmp / "times.csv").read_text(encoding="utf-8-sig"), with_times
    without = import_export.export_journal(db, tmp / "no_times.csv", journal_id=algebra, with_times=False)
    text = (tmp / "no_times.csv").read_text(encoding="utf-8-sig")
    assert "10:20:00" not in text and "08:55:00" not in text, text
    assert without["rows"] == 2, without

    # Диапазон дат: вне него столбцов нет, но строки студентов остаются.
    outside = import_export.export_journal(db, tmp / "outside.csv", journal_id=algebra, since=today + timedelta(days=1))
    assert outside["dates"] == 0 and outside["rows"] == 2, outside

    for bad in (10 ** 6, None):
        try:
            import_export.export_journal(db, tmp / "never.csv", journal_id=bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"export_journal не отказал на journal_id={bad}")
    assert not (tmp / "never.csv").exists(), "файл не должен создаваться при отказе"

    header, rows = import_export.arrival_report(db)
    assert header == [
        "Дисциплина",
        "Группа",
        "ФИО",
        "Дата",
        "Статус",
        "Время прибытия",
        "Отредактировано вручную",
    ], header
    assert len(rows) == 4, rows
    assert {row[0] for row in rows} == {"Алгебра", "Физика", "Геодезия"}, rows
    assert {row[4] for row in rows} <= set(config.STATUS_NAMES.values()), rows

    only_algebra = import_export.arrival_report(db, journal_id=algebra)[1]
    assert len(only_algebra) == 2, only_algebra
    assert {row[0] for row in only_algebra} == {"Алгебра"}, only_algebra
    assert {row[1] for row in only_algebra} == {"ИС-21"}, only_algebra
    late = [row for row in only_algebra if row[2] == "Иванов Иван Иванович"][0]
    assert late[5] == "10:20:00" and late[6] == "", late
    edited = [row for row in only_algebra if row[2] == "Петров Пётр Петрович"][0]
    assert edited[6] == "да", edited

    one_day = import_export.arrival_report(db, day=yesterday)[1]
    assert len(one_day) == 1 and one_day[0][0] == "Геодезия", one_day
    assert import_export.arrival_report(db, journal_id=geodesy, day=today)[1] == []

    # Windows не даёт удалить temp-папку, пока соединение с БД открыто.
    db.close()


def check_migration(tmp: Path) -> None:
    """Старая база (отметки без журнала) открывается приложением без падения."""

    path = tmp / "legacy.db"

    legacy = sqlite3.connect(str(path))
    legacy.executescript(
        """
        CREATE TABLE students (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            group_number TEXT NOT NULL,
            full_name    TEXT NOT NULL,
            created_at   TEXT NOT NULL,
            UNIQUE (group_number, full_name)
        );
        CREATE TABLE references_ (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL REFERENCES students (id) ON DELETE CASCADE,
            file_name  TEXT NOT NULL,
            embedding  BLOB NOT NULL,
            face_px    INTEGER NOT NULL DEFAULT 0,
            added_at   TEXT NOT NULL,
            UNIQUE (student_id, file_name)
        );
        CREATE TABLE attendance (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id   INTEGER NOT NULL REFERENCES students (id) ON DELETE CASCADE,
            lesson_date  TEXT NOT NULL,
            status       TEXT NOT NULL,
            arrival_time TEXT,
            manual       INTEGER NOT NULL DEFAULT 0,
            updated_at   TEXT NOT NULL,
            UNIQUE (student_id, lesson_date)
        );
        CREATE TABLE lesson_days (
            lesson_date TEXT PRIMARY KEY,
            created_at  TEXT NOT NULL
        );
        CREATE TABLE settings (
            key   TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        """
    )

    embedding = np.arange(8, dtype=np.float32)
    legacy.execute(
        "INSERT INTO students (group_number, full_name, created_at) VALUES (?, ?, ?)",
        ("ИС-21", "Иванов Иван Иванович", "2026-01-01T09:00:00"),
    )
    legacy.execute(
        "INSERT INTO references_ (student_id, file_name, embedding, face_px, added_at) VALUES (?, ?, ?, ?, ?)",
        (1, "iface.jpg", embedding.tobytes(), 140, "2026-01-01T09:00:00"),
    )
    legacy.execute(
        "INSERT INTO attendance (student_id, lesson_date, status, arrival_time, manual, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (1, "2026-01-10", "late", "10:20:00", 0, "2026-01-10T10:20:00"),
    )
    legacy.execute("INSERT INTO lesson_days (lesson_date, created_at) VALUES (?, ?)", ("2026-01-10", "2026-01-10T08:00:00"))
    legacy.execute("INSERT INTO settings (key, value) VALUES (?, ?)", ("threshold", "0.4"))
    legacy.commit()
    legacy.close()

    db = Database(path)

    # Отметки и даты общего календаря сброшены — их некуда было положить честно.
    assert db.record_count() == 0, db.record_count()
    assert db.conn.execute("SELECT COUNT(*) AS n FROM lesson_days").fetchone()["n"] == 0
    assert db.journal_count() == 0

    # Люди, эталоны и настройки мигрируют как есть.
    students = db.students()
    assert len(students) == 1 and students[0]["full_name"] == "Иванов Иван Иванович", students
    assert db.students_with_references() == 1, db.students_with_references()
    gallery = db.gallery()
    assert np.allclose(gallery[students[0]["id"]][0], embedding), gallery
    assert db.get_setting("threshold") == 0.4, db.get_setting("threshold")

    # Схема стала новой: отметка требует журнал и заводится без ошибок.
    columns = {row["name"] for row in db.conn.execute("PRAGMA table_info(attendance)").fetchall()}
    assert "journal_id" in columns, columns
    day_columns = {row["name"] for row in db.conn.execute("PRAGMA table_info(lesson_days)").fetchall()}
    assert "journal_id" in day_columns, day_columns

    journal = db.add_journal("Математика", "ИС-21")
    assert journal is not None
    day = date(2026, 2, 3)
    assert db.add_day(journal, day) is True
    db.mark(journal, students[0]["id"], day, config.STATUS_LATE, "10:20:00", manual=False)
    assert db.get_mark(journal, students[0]["id"], day) is not None
    db.close()

    # Резерв перед миграцией — чтобы старые отметки можно было вернуть руками.
    assert list(path.parent.glob("legacy.pre_journals_*.db")), "миграция обязана оставить копию базы"

    # Повторное открытие уже новой схемы ничего не стирает.
    db = Database(path)
    assert db.record_count(journal) == 1, db.record_count(journal)
    assert db.registered_days(journal) == [day]
    assert len(db.students()) == 1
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
        check_migration(tmp)
        print("migration ok")

    print("ALL OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
