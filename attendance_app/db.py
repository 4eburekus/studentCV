"""Хранение данных: SQLite в одном файле.

Схема намеренно плоская: студенты, эталоны лиц, журнал на (студент, дата) и
таблица настроек. Эмбеддинги лежат BLOB-ом (float32), чтобы не тянуть numpy-
файлы и не пересчитывать их при каждом запуске.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime
from pathlib import Path

import numpy as np

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS students (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    group_number TEXT NOT NULL,
    full_name    TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    UNIQUE (group_number, full_name)
);

CREATE TABLE IF NOT EXISTS references_ (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL REFERENCES students (id) ON DELETE CASCADE,
    file_name  TEXT NOT NULL,
    embedding  BLOB NOT NULL,
    face_px    INTEGER NOT NULL DEFAULT 0,
    added_at   TEXT NOT NULL,
    UNIQUE (student_id, file_name)
);

CREATE TABLE IF NOT EXISTS attendance (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id   INTEGER NOT NULL REFERENCES students (id) ON DELETE CASCADE,
    lesson_date  TEXT NOT NULL,
    status       TEXT NOT NULL,
    arrival_time TEXT,
    manual       INTEGER NOT NULL DEFAULT 0,
    updated_at   TEXT NOT NULL,
    UNIQUE (student_id, lesson_date)
);

CREATE TABLE IF NOT EXISTS lesson_days (
    lesson_date TEXT PRIMARY KEY,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_attendance_date ON attendance (lesson_date);
CREATE INDEX IF NOT EXISTS idx_references_student ON references_ (student_id);
"""


class Database:
    def __init__(self, path: Path = config.DB_PATH, shared: sqlite3.Connection | None = None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

        # sqlite3 разрешает использовать соединение только в том потоке, где его
        # открыли. Поток камеры пишет отметки через отдельное соединение (fork()),
        # поэтому здесь check_same_thread остаётся включённым — он ловит ошибки.
        self.conn = shared or sqlite3.connect(str(self.path), timeout=10.0)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")

        if shared is None:
            # WAL нужен, чтобы поток камеры писал журнал, не блокируя чтение GUI.
            self.conn.execute("PRAGMA journal_mode = WAL")
            self.conn.executescript(SCHEMA)

        self.conn.commit()

    def fork(self) -> "Database":
        """Новое соединение с той же базой — для другого потока."""

        return Database(self.path, shared=sqlite3.connect(str(self.path), timeout=10.0))

    def close(self) -> None:
        self.conn.close()

    # ------------------------------------------------------------------ #
    # Настройки
    # ------------------------------------------------------------------ #

    def get_setting(self, key: str, default=None):
        row = self.conn.execute(
            "SELECT value FROM settings WHERE key = ?", (key,)
        ).fetchone()

        if row is None:
            return default

        try:
            return json.loads(row["value"])
        except json.JSONDecodeError:
            return row["value"]

    def set_setting(self, key: str, value) -> None:
        self.conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value, ensure_ascii=False)),
        )
        self.conn.commit()

    # ------------------------------------------------------------------ #
    # Студенты
    # ------------------------------------------------------------------ #

    def add_student(self, full_name: str, group_number: str) -> int | None:
        """Возвращает id студента; None, если такая карточка уже есть."""

        try:
            cursor = self.conn.execute(
                "INSERT INTO students (group_number, full_name, created_at) "
                "VALUES (?, ?, ?)",
                (group_number, full_name, _now()),
            )
        except sqlite3.IntegrityError:
            return None

        self.conn.commit()
        return int(cursor.lastrowid)

    def update_student(self, student_id: int, full_name: str, group_number: str) -> bool:
        try:
            self.conn.execute(
                "UPDATE students SET group_number = ?, full_name = ? WHERE id = ?",
                (group_number, full_name, student_id),
            )
        except sqlite3.IntegrityError:
            self.conn.rollback()
            return False

        self.conn.commit()
        return True

    def delete_student(self, student_id: int) -> None:
        self.conn.execute("DELETE FROM students WHERE id = ?", (student_id,))
        self.conn.commit()

    def students(self, group_number: str | None = None, query: str = "") -> list[sqlite3.Row]:
        sql = (
            "SELECT s.id, s.group_number, s.full_name, "
            "       COUNT(r.id) AS ref_count "
            "FROM students s "
            "LEFT JOIN references_ r ON r.student_id = s.id "
        )
        params: list = []
        conditions = []

        if group_number:
            conditions.append("s.group_number = ?")
            params.append(group_number)

        if query:
            conditions.append("s.full_name LIKE ?")
            params.append(f"%{query}%")

        if conditions:
            sql += "WHERE " + " AND ".join(conditions) + " "

        sql += "GROUP BY s.id ORDER BY s.group_number, s.full_name"

        return self.conn.execute(sql, params).fetchall()

    def groups(self) -> list[str]:
        rows = self.conn.execute(
            "SELECT DISTINCT group_number FROM students ORDER BY group_number"
        ).fetchall()

        return [row["group_number"] for row in rows]

    def student_by_name(self, full_name: str, group_number: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM students WHERE full_name = ? AND group_number = ?",
            (full_name, group_number),
        ).fetchone()

    # ------------------------------------------------------------------ #
    # Эталоны лиц
    # ------------------------------------------------------------------ #

    def add_reference(
        self,
        student_id: int,
        file_name: str,
        embedding: np.ndarray,
        face_px: int = 0,
    ) -> bool:
        """False, если для студента уже достигнут предел эталонов."""

        used = self.conn.execute(
            "SELECT COUNT(*) AS n FROM references_ WHERE student_id = ?",
            (student_id,),
        ).fetchone()["n"]

        if used >= config.MAX_REFERENCES:
            return False

        self.conn.execute(
            "INSERT INTO references_ (student_id, file_name, embedding, face_px, added_at) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (student_id, file_name) DO UPDATE SET "
            "    embedding = excluded.embedding, "
            "    face_px = excluded.face_px, "
            "    added_at = excluded.added_at",
            (
                student_id,
                file_name,
                np.asarray(embedding, dtype=np.float32).tobytes(),
                int(face_px),
                _now(),
            ),
        )
        self.conn.commit()
        return True

    def references_for(self, student_id: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM references_ WHERE student_id = ? ORDER BY file_name",
            (student_id,),
        ).fetchall()

    def clear_references(self, student_id: int) -> int:
        cursor = self.conn.execute(
            "DELETE FROM references_ WHERE student_id = ?", (student_id,)
        )
        self.conn.commit()
        return cursor.rowcount

    def delete_reference(self, reference_id: int) -> None:
        self.conn.execute("DELETE FROM references_ WHERE id = ?", (reference_id,))
        self.conn.commit()

    def gallery(self) -> dict[int, list[np.ndarray]]:
        """Эталоны в виде {student_id: [эмбеддинги]} — формат FaceMatcher."""

        gallery: dict[int, list[np.ndarray]] = {}

        for row in self.conn.execute("SELECT student_id, embedding FROM references_"):
            embedding = np.frombuffer(row["embedding"], dtype=np.float32)
            gallery.setdefault(row["student_id"], []).append(embedding)

        return gallery

    def students_with_references(self) -> int:
        return self.conn.execute(
            "SELECT COUNT(DISTINCT student_id) AS n FROM references_"
        ).fetchone()["n"]

    # ------------------------------------------------------------------ #
    # Журнал
    # ------------------------------------------------------------------ #

    def mark(
        self,
        student_id: int,
        lesson_date: date,
        status: str,
        arrival_time: str | None = None,
        manual: bool = False,
        keep_time: bool = False,
    ) -> None:
        """Ставит отметку на (студент, дата).

        keep_time нужен для ручной правки статуса: если время не указано,
        оставшееся в записи значение не затирается.
        """

        if keep_time and arrival_time is None:
            self.conn.execute(
                "INSERT INTO attendance "
                "    (student_id, lesson_date, status, arrival_time, manual, updated_at) "
                "VALUES (?, ?, ?, NULL, ?, ?) "
                "ON CONFLICT (student_id, lesson_date) DO UPDATE SET "
                "    status = excluded.status, "
                "    manual = excluded.manual, "
                "    updated_at = excluded.updated_at",
                (
                    student_id,
                    lesson_date.isoformat(),
                    status,
                    int(manual),
                    _now(),
                ),
            )
        else:
            self.conn.execute(
                "INSERT INTO attendance "
                "    (student_id, lesson_date, status, arrival_time, manual, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (student_id, lesson_date) DO UPDATE SET "
                "    status = excluded.status, "
                "    arrival_time = excluded.arrival_time, "
                "    manual = excluded.manual, "
                "    updated_at = excluded.updated_at",
                (
                    student_id,
                    lesson_date.isoformat(),
                    status,
                    arrival_time,
                    int(manual),
                    _now(),
                ),
            )

        self.conn.commit()

    def get_mark(self, student_id: int, lesson_date: date) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM attendance WHERE student_id = ? AND lesson_date = ?",
            (student_id, lesson_date.isoformat()),
        ).fetchone()

    def delete_mark(self, student_id: int, lesson_date: date) -> None:
        self.conn.execute(
            "DELETE FROM attendance WHERE student_id = ? AND lesson_date = ?",
            (student_id, lesson_date.isoformat()),
        )
        self.conn.commit()

    def journal(
        self,
        group_number: str | None = None,
        since: date | None = None,
        until: date | None = None,
    ) -> tuple[list[sqlite3.Row], list[date], dict[tuple[int, str], sqlite3.Row]]:
        """Возвращает студентов, даты столбцов и ячейки журнала.

        Столбцы — добавленные дни занятий плюс даты, по которым уже есть
        записи (иначе отметка осталась бы невидимой). День, когда не пришёл
        никто, при этом никуда не пропадает: он добавлен как дата занятия.
        """

        students = self.students(group_number=group_number)

        params: list = []
        conditions = []

        if group_number:
            conditions.append("s.group_number = ?")
            params.append(group_number)

        if since:
            conditions.append("a.lesson_date >= ?")
            params.append(since.isoformat())

        if until:
            conditions.append("a.lesson_date <= ?")
            params.append(until.isoformat())

        where = ("WHERE " + " AND ".join(conditions) + " ") if conditions else ""

        rows = self.conn.execute(
            f"SELECT a.* FROM attendance a JOIN students s ON s.id = a.student_id {where}",
            params,
        ).fetchall()

        cells: dict[tuple[int, str], sqlite3.Row] = {}
        days: set[str] = {row["lesson_date"] for row in rows}

        for row in rows:
            cells[(row["student_id"], row["lesson_date"])] = row

        for row in self.conn.execute("SELECT lesson_date FROM lesson_days").fetchall():
            days.add(row["lesson_date"])

        ordered = sorted(date.fromisoformat(item) for item in days)

        if since:
            ordered = [item for item in ordered if item >= since]

        if until:
            ordered = [item for item in ordered if item <= until]

        return students, ordered, cells

    # ------------------------------------------------------------------ #
    # Даты занятий (столбцы журнала)
    # ------------------------------------------------------------------ #

    def add_day(self, lesson_date: date) -> bool:
        """True, если дата добавлена, False — если она уже была."""

        try:
            self.conn.execute(
                "INSERT INTO lesson_days (lesson_date, created_at) VALUES (?, ?)",
                (lesson_date.isoformat(), _now()),
            )
        except sqlite3.IntegrityError:
            return False

        self.conn.commit()
        return True

    def remove_day(self, lesson_date: date) -> int:
        """Убирает дату и все отметки по ней. Возвращает число удалённых отметок."""

        cursor = self.conn.execute(
            "DELETE FROM attendance WHERE lesson_date = ?", (lesson_date.isoformat(),)
        )
        removed = cursor.rowcount

        self.conn.execute("DELETE FROM lesson_days WHERE lesson_date = ?", (lesson_date.isoformat(),))
        self.conn.commit()

        return removed

    def registered_days(self) -> list[date]:
        rows = self.conn.execute(
            "SELECT lesson_date FROM lesson_days ORDER BY lesson_date"
        ).fetchall()

        return [date.fromisoformat(row["lesson_date"]) for row in rows]

    def dates_with_records(self) -> list[date]:
        rows = self.conn.execute(
            "SELECT DISTINCT lesson_date FROM attendance ORDER BY lesson_date"
        ).fetchall()

        return [date.fromisoformat(row["lesson_date"]) for row in rows]

    def record_count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) AS n FROM attendance").fetchone()["n"]


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")
