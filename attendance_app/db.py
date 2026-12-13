"""Хранение данных: SQLite в одном файле.

Журнал — отдельная сущность: пара (дисциплина, группа). Отметки и даты
занятий принадлежат журналу, а не студенту и не календарю вообще, поэтому
одна группа может вести сколько угодно дисциплин независимо.

Эмбеддинги лежат BLOB-ом (float32), чтобы не пересчитывать их при каждом
запуске.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
from datetime import date, datetime
from pathlib import Path

import numpy as np

from . import auth, config, names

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

CREATE TABLE IF NOT EXISTS journals (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    subject      TEXT NOT NULL,
    group_number TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    UNIQUE (subject, group_number)
);

CREATE TABLE IF NOT EXISTS attendance (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    journal_id   INTEGER NOT NULL REFERENCES journals (id) ON DELETE CASCADE,
    student_id   INTEGER NOT NULL REFERENCES students (id) ON DELETE CASCADE,
    lesson_date  TEXT NOT NULL,
    status       TEXT NOT NULL,
    arrival_time TEXT,
    manual       INTEGER NOT NULL DEFAULT 0,
    updated_at   TEXT NOT NULL,
    UNIQUE (journal_id, student_id, lesson_date)
);

CREATE TABLE IF NOT EXISTS lesson_days (
    journal_id  INTEGER NOT NULL REFERENCES journals (id) ON DELETE CASCADE,
    lesson_date TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    PRIMARY KEY (journal_id, lesson_date)
);

CREATE TABLE IF NOT EXISTS teachers (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    login      TEXT NOT NULL UNIQUE,
    full_name  TEXT NOT NULL,
    password   TEXT NOT NULL,
    created_at TEXT NOT NULL,
    last_login TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_attendance_journal ON attendance (journal_id, lesson_date);
CREATE INDEX IF NOT EXISTS idx_references_student ON references_ (student_id);
CREATE INDEX IF NOT EXISTS idx_journals_group ON journals (group_number);
"""

# Колонка, появление которой означает «схема уже с журналами».
_MARKER_COLUMN = "journal_id"


class Database:
    def __init__(self, path: Path | None = None, shared: sqlite3.Connection | None = None):
        # Путь берётся в момент вызова, а не как значение по умолчанию: дефолт
        # вычислялся бы при импорте модуля, и подменить базу в тесте (или при
        # переносе папки data/) было бы нельзя.
        self.path = Path(path) if path is not None else config.DB_PATH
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
            self._migrate()
            self.conn.executescript(SCHEMA)

        self.conn.commit()

    def fork(self) -> "Database":
        """Новое соединение с той же базой — для другого потока."""

        return Database(self.path, shared=sqlite3.connect(str(self.path), timeout=10.0))
    def close(self) -> None:
        self.conn.close()

    # ------------------------------------------------------------------ #
    # Миграция со схемы «один журнал на всех»
    # ------------------------------------------------------------------ #

    def _migrate(self) -> None:
        """Готовит базу к журналу как сущности.

        Старая `attendance` имела UNIQUE(student_id, lesson_date): снять это
        ограничение ALTER TABLE нельзя, поэтому таблица пересоздаётся. Отметки
        и даты при этом обнуляются — они не были привязаны к дисциплине, и
        придумывать за пользователя, в какой журнал их положить, хуже, чем
        честно их снять. Перед удалением делаем резервную копию файла.
        """

        columns = {
            row["name"]
            for row in self.conn.execute("PRAGMA table_info(attendance)").fetchall()
        }

        if not columns or _MARKER_COLUMN in columns:
            # Таблицы ещё нет (чистая база) или схема уже новая.
            return

        self._backup("pre_journals")

        self.conn.execute("DROP TABLE IF EXISTS attendance")
        self.conn.execute("DROP TABLE IF EXISTS lesson_days")
        self.conn.commit()

    def _backup(self, tag: str) -> Path | None:
        """Копия файла базы рядом с ним же — чтобы миграцию можно было откатить."""

        try:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            target = self.path.with_name(f"{self.path.stem}.{tag}_{stamp}.db")
            self.conn.commit()
            shutil.copy2(self.path, target)
            return target
        except OSError:
            # Копия — страховка, а не условие работы: без неё не отказываемся.
            return None

    # ------------------------------------------------------------------ #
    # Настройки
    # ------------------------------------------------------------------ #

    # ------------------------------------------------------------------ #
    # Учётные записи преподавателей
    #
    # Логин сохраняется уже нормализованным (см. auth.normalize_login),
    # поэтому точное сравнение в SQL корректно и для кириллицы: NOCASE и
    # lower() в SQLite её не складывают, но нам они и не нужны.
    # ------------------------------------------------------------------ #

    def add_teacher(self, login: str, full_name: str, password: str) -> int | None:
        """Создаёт учётку. None, если такой логин занят.

        Пароль принимается уже хешем — вызывающий код зовёт auth.hash_password.
        """

        login = auth.normalize_login(login)
        full_name = (full_name or "").strip() or login

        if not login or not password:
            raise ValueError("Нужно указать логин и пароль")

        try:
            cursor = self.conn.execute(
                "INSERT INTO teachers (login, full_name, password, created_at) "
                "VALUES (?, ?, ?, ?)",
                (login, full_name, password, _now()),
            )
        except sqlite3.IntegrityError:
            return None

        self.conn.commit()
        return int(cursor.lastrowid)

    def teacher_by_login(self, login: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM teachers WHERE login = ?", (auth.normalize_login(login),)
        ).fetchone()

    def get_teacher(self, teacher_id: int | None) -> sqlite3.Row | None:
        if teacher_id is None:
            return None

        return self.conn.execute(
            "SELECT * FROM teachers WHERE id = ?", (teacher_id,)
        ).fetchone()

    def teachers(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT id, login, full_name, created_at, last_login FROM teachers ORDER BY login"
        ).fetchall()

    def teacher_count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) AS n FROM teachers").fetchone()["n"]

    def touch_login(self, teacher_id: int) -> None:
        self.conn.execute(
            "UPDATE teachers SET last_login = ? WHERE id = ?", (_now(), teacher_id)
        )
        self.conn.commit()

    def set_password(self, teacher_id: int, password_hash: str) -> None:
        self.conn.execute(
            "UPDATE teachers SET password = ? WHERE id = ?", (password_hash, teacher_id)
        )
        self.conn.commit()

    def rename_teacher(self, teacher_id: int, full_name: str) -> bool:
        full_name = (full_name or "").strip()

        if not full_name:
            return False

        self.conn.execute("UPDATE teachers SET full_name = ? WHERE id = ?", (full_name, teacher_id))
        self.conn.commit()
        return True

    def delete_teacher(self, teacher_id: int) -> bool:
        """False, если это последняя учётка.

        Удаление последней учётки закрыло бы доступ к приложению: войти было
        бы некем, а журнал и эталоны остались бы в файле базы.
        """

        if self.teacher_count() <= 1:
            return False

        self.conn.execute("DELETE FROM teachers WHERE id = ?", (teacher_id,))
        self.conn.commit()
        return True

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
    # Журналы (дисциплина + группа)
    # ------------------------------------------------------------------ #

    def add_journal(self, subject: str, group_number: str) -> int | None:
        """Создаёт журнал. None, если такая пара (дисциплина, группа) уже есть."""

        subject = (subject or "").strip()
        group_number = self.canonical_group(group_number)

        if not subject or not group_number:
            raise ValueError("Нужно указать и дисциплину, и группу")

        try:
            cursor = self.conn.execute(
                "INSERT INTO journals (subject, group_number, created_at) VALUES (?, ?, ?)",
                (subject, group_number, _now()),
            )
        except sqlite3.IntegrityError:
            return None

        self.conn.commit()
        return int(cursor.lastrowid)

    def canonical_group(self, group_number: str) -> str:
        """Написание группы, как оно записано у студентов.

        Сравнение групп в SQL не работает для кириллицы: NOCASE и lower()
        складывают только ASCII, поэтому «ис-21» и «ИС-21» были бы разными
        группами, и журнал показал бы пустой список. Приводим написание к тому,
        что уже лежит в справочнике студентов, если совпадает без учёта регистра.
        """

        cleaned = names.clean_group(group_number)
        wanted = names.group_key(cleaned)

        if not wanted:
            return cleaned

        for row in self.conn.execute("SELECT DISTINCT group_number FROM students").fetchall():
            if names.group_key(row["group_number"]) == wanted:
                return row["group_number"]

        return cleaned

    def rename_journal(self, journal_id: int, subject: str, group_number: str) -> bool:
        """False, если новая пара уже занята другим журналом.

        Смена группы отдельно не предлагается: у журнала свой набор дат, а
        студенты берутся по группе, поэтому перенос журнала между группами
        сделал бы существующие отметки висячими на чужих людях.
        """

        subject = (subject or "").strip()
        group_number = self.canonical_group(group_number)

        if not subject or not group_number:
            raise ValueError("Нужно указать и дисциплину, и группу")

        try:
            self.conn.execute(
                "UPDATE journals SET subject = ?, group_number = ? WHERE id = ?",
                (subject, group_number, journal_id),
            )
        except sqlite3.IntegrityError:
            self.conn.rollback()
            return False

        self.conn.commit()
        return True

    def delete_journal(self, journal_id: int) -> dict:
        """Удаляет журнал вместе с его датами и отметками. Студенты остаются."""

        marks = self.conn.execute(
            "SELECT COUNT(*) AS n FROM attendance WHERE journal_id = ?", (journal_id,)
        ).fetchone()["n"]
        days = self.conn.execute(
            "SELECT COUNT(*) AS n FROM lesson_days WHERE journal_id = ?", (journal_id,)
        ).fetchone()["n"]

        self.conn.execute("DELETE FROM journals WHERE id = ?", (journal_id,))
        self.conn.commit()

        return {"marks": marks, "days": days}

    def get_journal(self, journal_id: int | None) -> sqlite3.Row | None:
        """Один журнал. Поля совпадают с journals(), включая счётчики.

        Иначе вызывающий код, написанный под journals(), падает на row['mark_count']
        при чтении через get_journal() — различие двух методов заметит только в рантайме.
        """

        if journal_id is None:
            return None

        return self.conn.execute(
            "SELECT j.*, "
            "       (SELECT COUNT(*) FROM lesson_days d WHERE d.journal_id = j.id) AS day_count, "
            "       (SELECT COUNT(*) FROM attendance a WHERE a.journal_id = j.id) AS mark_count, "
            "       (SELECT COUNT(*) FROM students s WHERE s.group_number = j.group_number) AS student_count "
            "FROM journals j WHERE j.id = ?",
            (journal_id,),
        ).fetchone()

    def journal_by_name(self, subject: str, group_number: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM journals WHERE subject = ? AND group_number = ?",
            (subject.strip(), self.canonical_group(group_number)),
        ).fetchone()

    def journals(self, group_number: str | None = None) -> list[sqlite3.Row]:
        """Журналы со счётчиками: список для выпадающего фильтра."""

        sql = (
            "SELECT j.id, j.subject, j.group_number, "
            "       (SELECT COUNT(*) FROM lesson_days d WHERE d.journal_id = j.id) AS day_count, "
            "       (SELECT COUNT(*) FROM attendance a WHERE a.journal_id = j.id) AS mark_count, "
            "       (SELECT COUNT(*) FROM students s WHERE s.group_number = j.group_number) AS student_count "
            "FROM journals j "
        )
        params: list = []

        if group_number:
            sql += "WHERE j.group_number = ? "
            params.append(group_number)

        sql += "ORDER BY j.group_number, j.subject"

        return self.conn.execute(sql, params).fetchall()

    def journal_groups(self) -> list[str]:
        """Группы, для которых уже есть журналы (для фильтра списка)."""

        rows = self.conn.execute(
            "SELECT DISTINCT group_number FROM journals ORDER BY group_number"
        ).fetchall()

        return [row["group_number"] for row in rows]

    @staticmethod
    def journal_title(row) -> str:
        return f"{row['subject']} — {row['group_number']}"

    # ------------------------------------------------------------------ #
    # Студенты
    # ------------------------------------------------------------------ #

    def add_student(self, full_name: str, group_number: str) -> int | None:
        """Возвращает id студента; None, если такая карточка уже есть."""

        try:
            cursor = self.conn.execute(
                "INSERT INTO students (group_number, full_name, created_at) "
                "VALUES (?, ?, ?)",
                (names.clean_group(group_number), full_name, _now()),
            )
        except sqlite3.IntegrityError:
            return None

        self.conn.commit()
        return int(cursor.lastrowid)

    def update_student(self, student_id: int, full_name: str, group_number: str) -> bool:
        try:
            self.conn.execute(
                "UPDATE students SET group_number = ?, full_name = ? WHERE id = ?",
                (names.clean_group(group_number), full_name, student_id),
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

    def students_of_journal(self, journal_id: int) -> list[sqlite3.Row]:
        """Студенты группы, для которой заведён журнал."""

        journal = self.get_journal(journal_id)

        if journal is None:
            return []

        return self.students(group_number=journal["group_number"])

    def student_group(self, student_id: int) -> str | None:
        row = self.conn.execute(
            "SELECT group_number FROM students WHERE id = ?", (student_id,)
        ).fetchone()

        return row["group_number"] if row else None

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
    # Отметки журнала
    # ------------------------------------------------------------------ #

    def mark(
        self,
        journal_id: int,
        student_id: int,
        lesson_date: date,
        status: str,
        arrival_time: str | None = None,
        manual: bool = False,
        keep_time: bool = False,
    ) -> None:
        """Ставит отметку на (журнал, студент, дата).

        keep_time нужен для ручной правки статуса: если время не указано,
        оставшееся в записи значение не затирается.
        """

        if keep_time and arrival_time is None:
            self.conn.execute(
                "INSERT INTO attendance "
                "    (journal_id, student_id, lesson_date, status, arrival_time, manual, updated_at) "
                "VALUES (?, ?, ?, ?, NULL, ?, ?) "
                "ON CONFLICT (journal_id, student_id, lesson_date) DO UPDATE SET "
                "    status = excluded.status, "
                "    manual = excluded.manual, "
                "    updated_at = excluded.updated_at",
                (
                    journal_id,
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
                "    (journal_id, student_id, lesson_date, status, arrival_time, manual, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (journal_id, student_id, lesson_date) DO UPDATE SET "
                "    status = excluded.status, "
                "    arrival_time = excluded.arrival_time, "
                "    manual = excluded.manual, "
                "    updated_at = excluded.updated_at",
                (
                    journal_id,
                    student_id,
                    lesson_date.isoformat(),
                    status,
                    arrival_time,
                    int(manual),
                    _now(),
                ),
            )

        self.conn.commit()

    def get_mark(
        self, journal_id: int, student_id: int, lesson_date: date
    ) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM attendance WHERE journal_id = ? AND student_id = ? AND lesson_date = ?",
            (journal_id, student_id, lesson_date.isoformat()),
        ).fetchone()

    def delete_mark(self, journal_id: int, student_id: int, lesson_date: date) -> None:
        self.conn.execute(
            "DELETE FROM attendance WHERE journal_id = ? AND student_id = ? AND lesson_date = ?",
            (journal_id, student_id, lesson_date.isoformat()),
        )
        self.conn.commit()

    def journal(
        self,
        journal_id: int,
        since: date | None = None,
        until: date | None = None,
    ) -> tuple[list[sqlite3.Row], list[date], dict[tuple[int, str], sqlite3.Row]]:
        """Студенты, даты столбцов и ячейки одного журнала.

        Столбцы — добавленные дни занятий плюс даты, по которым уже есть
        записи (иначе отметка осталась бы невидимой). День, когда не пришёл
        никто, при этом никуда не пропадает: он добавлен как дата занятия.
        """

        journal = self.get_journal(journal_id)

        if journal is None:
            return [], [], {}

        students = self.students(group_number=journal["group_number"])

        params = [journal_id]
        conditions = ["a.journal_id = ?"]

        if since:
            conditions.append("a.lesson_date >= ?")
            params.append(since.isoformat())

        if until:
            conditions.append("a.lesson_date <= ?")
            params.append(until.isoformat())

        where = "WHERE " + " AND ".join(conditions)

        rows = self.conn.execute(
            f"SELECT a.* FROM attendance a {where}",
            params,
        ).fetchall()

        cells: dict[tuple[int, str], sqlite3.Row] = {}
        days: set[str] = {row["lesson_date"] for row in rows}

        for row in rows:
            cells[(row["student_id"], row["lesson_date"])] = row

        for row in self.conn.execute(
            "SELECT lesson_date FROM lesson_days WHERE journal_id = ?", (journal_id,)
        ).fetchall():
            days.add(row["lesson_date"])

        ordered = sorted(date.fromisoformat(item) for item in days)

        if since:
            ordered = [item for item in ordered if item >= since]

        if until:
            ordered = [item for item in ordered if item <= until]

        return students, ordered, cells

    # ------------------------------------------------------------------ #
    # Даты занятий (столбцы конкретного журнала)
    # ------------------------------------------------------------------ #

    def add_day(self, journal_id: int, lesson_date: date) -> bool:
        """True, если дата добавлена, False — если в этом журнале она уже есть."""

        try:
            self.conn.execute(
                "INSERT INTO lesson_days (journal_id, lesson_date, created_at) VALUES (?, ?, ?)",
                (journal_id, lesson_date.isoformat(), _now()),
            )
        except sqlite3.IntegrityError:
            return False

        self.conn.commit()
        return True

    def remove_day(self, journal_id: int, lesson_date: date) -> int:
        """Убирает дату и отметки по ней в этом журнале. Возвращает их число."""

        cursor = self.conn.execute(
            "DELETE FROM attendance WHERE journal_id = ? AND lesson_date = ?",
            (journal_id, lesson_date.isoformat()),
        )
        removed = cursor.rowcount

        self.conn.execute(
            "DELETE FROM lesson_days WHERE journal_id = ? AND lesson_date = ?",
            (journal_id, lesson_date.isoformat()),
        )
        self.conn.commit()

        return removed

    def registered_days(self, journal_id: int) -> list[date]:
        rows = self.conn.execute(
            "SELECT lesson_date FROM lesson_days WHERE journal_id = ? ORDER BY lesson_date",
            (journal_id,),
        ).fetchall()

        return [date.fromisoformat(row["lesson_date"]) for row in rows]

    def dates_with_records(self, journal_id: int) -> list[date]:
        rows = self.conn.execute(
            "SELECT DISTINCT lesson_date FROM attendance WHERE journal_id = ? ORDER BY lesson_date",
            (journal_id,),
        ).fetchall()

        return [date.fromisoformat(row["lesson_date"]) for row in rows]

    def record_count(self, journal_id: int | None = None) -> int:
        if journal_id is None:
            return self.conn.execute("SELECT COUNT(*) AS n FROM attendance").fetchone()["n"]

        return self.conn.execute(
            "SELECT COUNT(*) AS n FROM attendance WHERE journal_id = ?", (journal_id,)
        ).fetchone()["n"]

    def journal_count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) AS n FROM journals").fetchone()["n"]


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")
