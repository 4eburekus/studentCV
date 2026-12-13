"""Общая инфраструктура тестов.

Три вещи, без которых здесь не обойтись:

1. Изоляция путей. config.DB_PATH / PHOTOS_DIR / EXPORT_DIR указывают в реальный
   data/ проекта, где лежат боевые студенты и эталоны. Каждый тест получает свой
   tmp_path, иначе прогон записей тер бы данные пользователя.

2. Offscreen-режим Qt. Ставится ДО импорта PySide6: иначе QApplication не
   создаётся без рабочего стола.

3. Никаких модальных окон и реальных запусков. exec(), QFileDialog и
   os.startfile в тестах недоступны по построению — они вешают процесс или
   открывают окна на экране пользователя. Вместо этого фикстуры подменяют
   диалоги и viewer.* на записывающие двойники.
"""

from __future__ import annotations

import gc
import os
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

# Корень проекта: tests/ -> studentCV/. Импорт приложения должен работать без
# установки пакета.
ROOT = Path(__file__).resolve().parents[1]


def pytest_addoption(parser):
    """Живая камера включается только явно: иначе обычный прогон ждёт человека."""

    parser.addoption(
        "--live-camera",
        action="store_true",
        default=False,
        help="разрешить тесты, требующие веб-камеры и человека перед ней",
    )

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Обязательно до импорта PySide6.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from attendance_app import config  # noqa: E402


# --------------------------------------------------------------------------- #
# Пути и база
# --------------------------------------------------------------------------- #


@pytest.fixture(autouse=True)
def isolated_paths(tmp_path, monkeypatch):
    """Переводит все пути приложения в tmp_path.

    autouse: ни один тест не должен случайно написать в боевой data/.
    """

    data = tmp_path / "data"
    photos = data / "photos"
    exports = data / "exports"
    photos.mkdir(parents=True)
    exports.mkdir(parents=True)

    monkeypatch.setattr(config, "DATA_DIR", data, raising=False)
    monkeypatch.setattr(config, "PHOTOS_DIR", photos, raising=False)
    monkeypatch.setattr(config, "EXPORT_DIR", exports, raising=False)
    monkeypatch.setattr(config, "DB_PATH", data / "attendance.db", raising=False)

    return {
        "data": data,
        "photos": photos,
        "exports": exports,
        "db": data / "attendance.db",
    }


@pytest.fixture
def db(isolated_paths):
    """Чистая база в tmp_path, закрытая после теста.

    Закрытие обязательно: Windows не даёт удалить файл открытой SQLite, а
    неубранное соединение оставляет мусор между прогонами.
    """

    from attendance_app.db import Database

    database = Database(isolated_paths["db"])

    try:
        yield database
    finally:
        database.close()


@pytest.fixture
def lessons_clean():
    """Сбрасывает глобальный кэш расписания между тестами.

    attendance_app.lessons держит _SCHEDULE и _SETTINGS_DB на уровне модуля:
    без сброса тест, поменявший расписание, отравил бы следующие.
    """

    from attendance_app import lessons

    lessons._SCHEDULE = None
    lessons._SETTINGS_DB = None

    yield lessons

    lessons._SCHEDULE = None
    lessons._SETTINGS_DB = None


# --------------------------------------------------------------------------- #
# Qt
# --------------------------------------------------------------------------- #


@pytest.fixture(scope="session")
def qapp():
    """Один QApplication на сессию: создавать его на тест нельзя, Qt это не любит."""

    app = QApplication.instance() or QApplication([])

    return app


# --------------------------------------------------------------------------- #
# Наполнение базы
# --------------------------------------------------------------------------- #

STUDENTS = (
    ("ИС-21", "Иванов Иван Иванович"),
    ("ИС-21", "Петров Пётр Петрович"),
    ("ИС-21", "Сидорова Анна Михайловна"),
    ("ИС-22", "Кузнецов Дмитрий Сергеевич"),
    ("ИС-22", "Смирнова Екатерина Олеговна"),
)


@pytest.fixture
def seeded(db):
    """База со студентами, журналом, датами и отметками.

    Возвращает dict с id'шниками — тесты не должны пересоздавать это сами.
    """

    journal_id = db.add_journal("Математический анализ", "ИС-21")
    other_journal_id = db.add_journal("Физика", "ИС-21")
    second_journal_id = db.add_journal("Математический анализ", "ИС-22")

    ids = {}

    for group, name in STUDENTS:
        ids[name] = db.add_student(name, group)

    today = date.today()
    days = [today - timedelta(days=offset) for offset in (6, 4, 2)]

    for day in days:
        db.add_day(journal_id, day)

    statuses = (config.STATUS_PRESENT, config.STATUS_LATE, config.STATUS_ABSENT)

    # Отметки пишутся только студентам ГРУППЫ журнала: журнал ИС-21 не может
    # содержать отметок ИС-22, иначе фикстура сама противоречит правилу,
    # которое проверяют тесты.
    group_students = [name for group, name in STUDENTS if group == "ИС-21"]

    for index, name in enumerate(group_students):
        for offset, day in enumerate(days):
            status = statuses[(index + offset) % len(statuses)]
            arrival = f"0{8 + offset}:{10 + index * 7:02d}:00"
            db.mark(
                journal_id,
                ids[name],
                day,
                status,
                arrival if status != config.STATUS_ABSENT else None,
            )

    return {
        "journal_id": journal_id,
        "other_journal_id": other_journal_id,
        "second_journal_id": second_journal_id,
        "ids": ids,
        "days": days,
        "today": today,
        # Числа, а не константы в тестах: отметки есть только у студентов ГРУППЫ
        # журнала, и это легко потерять при правке фикстуры.
        "group_students": group_students,
        "marks": len(group_students) * len(days),
    }


# --------------------------------------------------------------------------- #
# Файлы-эталоны
# --------------------------------------------------------------------------- #


@pytest.fixture
def make_image(isolated_paths):
    """Пишет картинку в папку эталонов.

    cv2.imencode + запись байтами: cv2.imwrite не работает с кириллическими
    путями на Windows, а имена эталонов у нас именно такие.
    """

    import cv2
    import numpy as np

    photos = isolated_paths["photos"]

    def factory(name: str, size: int = 200) -> Path:
        image = np.zeros((size, size, 3), dtype=np.uint8)
        ok, buffer = cv2.imencode(".jpg", image)
        assert ok, "не удалось закодировать изображение"
        path = photos / name
        path.write_bytes(buffer.tobytes())
        return path

    return factory


# --------------------------------------------------------------------------- #
# Подмены диалогов и системных запусков
# --------------------------------------------------------------------------- #


class DialogSpy:
    """Записывает вызовы QMessageBox и отвечает на подтверждения.

    Подменяет собой имя QMessageBox в модулях приложения: код вызывает
    QMessageBox.question(...) как метод класса, поэтому замена whole-имени
    надёжнее, чем патч отдельного метода.

    StandardButton отдаётся настоящий: код вкладки сравнивает ответ именно с ним.
    """

    StandardButton = QMessageBox.StandardButton

    def __init__(self):
        self.calls: list[tuple[str, str]] = []
        self.answer = QMessageBox.StandardButton.Yes

    def _record(self, kind: str, args, kwargs) -> str:
        text = kwargs.get("text") or (args[2] if len(args) > 2 else "")
        self.calls.append((kind, text))
        return text

    def information(self, *args, **kwargs):
        self._record("information", args, kwargs)

    def warning(self, *args, **kwargs):
        self._record("warning", args, kwargs)

    def critical(self, *args, **kwargs):
        self._record("critical", args, kwargs)

    def question(self, *args, **kwargs):
        self._record("question", args, kwargs)
        return self.answer

    # удобства для ассертов
    def texts(self, kind: str | None = None) -> list[str]:
        return [text for name, text in self.calls if kind is None or name == kind]

    def last(self) -> str:
        return self.calls[-1][1] if self.calls else ""

    def clear(self) -> None:
        self.calls.clear()


@pytest.fixture
def dialogs(qapp, monkeypatch):
    """Глушит все QMessageBox в слоях UI и возвращает записывающий двойник."""

    from attendance_app.ui import camera_tab, journal_tab, students_tab
    from attendance_app import main_window

    spy = DialogSpy()

    for module in (journal_tab, camera_tab, students_tab, main_window):
        monkeypatch.setattr(module, "QMessageBox", spy, raising=False)

    return spy


class DayDialogStub:
    """Замена модального AddDayDialog: задаёт список дат без показа окна."""

    days: list[date] = []
    accepted = True
    seen: list[tuple] = []

    def __init__(self, parent=None, initial=None, taken=None):
        DayDialogStub.seen.append((initial, list(taken or ())))

    def exec(self):
        return (
            QMessageBox.DialogCode.Accepted
            if DayDialogStub.accepted
            else QMessageBox.DialogCode.Rejected
        )

    def selected_days(self):
        return list(DayDialogStub.days)


class JournalDialogStub:
    """Замена модального JournalDialog: возвращает готовую пару (дисциплина, группа)."""

    values: tuple[str, str] = ("", "")
    accepted = True
    seen: list[dict] = []

    def __init__(self, parent=None, subject="", group="", groups=(), students_in_group=None):
        JournalDialogStub.seen.append(
            {"subject": subject, "group": group, "groups": list(groups)}
        )

    def exec(self):
        return (
            QMessageBox.DialogCode.Accepted
            if JournalDialogStub.accepted
            else QMessageBox.DialogCode.Rejected
        )

    def values_tuple(self):
        return JournalDialogStub.values

    def values(self):  # noqa: D102 - имя задано кодом вкладки
        return JournalDialogStub.values


@pytest.fixture
def stub_dialogs(monkeypatch):
    """Подменяет оба модальных диалога вкладки журнала."""

    from attendance_app.ui import journal_tab

    DayDialogStub.days = []
    DayDialogStub.accepted = True
    DayDialogStub.seen = []
    JournalDialogStub.values = ("", "")
    JournalDialogStub.accepted = True
    JournalDialogStub.seen = []

    monkeypatch.setattr(journal_tab, "AddDayDialog", DayDialogStub, raising=True)
    monkeypatch.setattr(journal_tab, "JournalDialog", JournalDialogStub, raising=True)

    return {"day": DayDialogStub, "journal": JournalDialogStub}


class LaunchSpy:
    """Записывает попытки запустить что-либо в shell, ничего не запуская.

    Глушатся ТОЛЬКО точки побочного эффекта (os.startfile, subprocess), а
    open_file/show_in_folder/explorer_select_command работают по-настоящему:
    иначе тесты не проверяли бы форму команды проводника — ровно тот дефект,
    из-за которого «Показать в папке» открывало «Документы».
    """

    def __init__(self):
        self.started: list[tuple[Path, str | None]] = []
        self.spawned: list = []
        self.explorer: list[Path] = []
        self.error: str | None = None

    def startfile(self, path, operation=None):
        self.started.append((Path(path), operation))

        if self.error:
            raise OSError(22, self.error)

    def spawn(self, args):
        self.spawned.append(args)
        return None

    def explorer_open(self, folder):
        self.explorer.append(Path(folder))


@pytest.fixture
def launches(monkeypatch):
    """Тихий shell: ни окон проводника, ни диалогов «Как открыть этот файл?».

    Патчится и MainWindow._open_in_explorer: его вызывают ответы на вопросы
    («открыть папку эталонов»), и без подмены тест реально открыл бы окно.
    """

    from attendance_app import main_window, viewer

    spy = LaunchSpy()

    monkeypatch.setattr(viewer.os, "startfile", spy.startfile, raising=True)
    monkeypatch.setattr(viewer, "_spawn", spy.spawn, raising=True)
    monkeypatch.setattr(main_window.MainWindow, "_open_in_explorer", staticmethod(spy.explorer_open), raising=True)

    return spy


# --------------------------------------------------------------------------- #
# Окно
# --------------------------------------------------------------------------- #


class WizardSpy:
    """Заглушка мастера первого запуска.

    MainWindow планирует мастер через QTimer.singleShot(0), и первый же
    processEvents() входит в модальный wizard.exec() — тест виснет навсегда.

    Объект вызываемый, а не метод: в атрибут КЛАССА кладётся сам spy, а
    связанный метод (spy.show) дескриптором не является, поэтому self в него не
    прилетает и вызов давал TypeError — заглушка молча не работала.
    """

    def __init__(self):
        self.calls = 0

    def __call__(self, *_args, **_kwargs):
        self.calls += 1


class PickerStub:
    """Замена QFileDialog и QInputDialog: модальные окна под тестом недопустимы.

    Патчится имя модуля, а не метод класса: код делает `from PySide6.QtWidgets
    import QFileDialog` на уровне модуля, поэтому подмена атрибута модуля её и
    перехватывает.
    """

    def __init__(self):
        self.save_path: str = ""
        self.open_path: str = ""
        self.folder: str = ""
        self.text: tuple[str, bool] = ("", False)
        self.calls: list[str] = []

    def getSaveFileName(self, *args, **kwargs):
        self.calls.append("save")
        return self.save_path, "Excel (*.xlsx)"

    def getOpenFileName(self, *args, **kwargs):
        self.calls.append("open")
        return self.open_path, "Таблицы (*.csv *.xlsx)"

    def getExistingDirectory(self, *args, **kwargs):
        self.calls.append("directory")
        return self.folder


@pytest.fixture
def pickers(monkeypatch):
    """Глушит выбор файлов и папок в окне и на вкладке студентов."""

    from attendance_app import main_window
    from attendance_app.ui import students_tab

    stub = PickerStub()

    monkeypatch.setattr(main_window, "QFileDialog", stub, raising=True)
    monkeypatch.setattr(students_tab, "QFileDialog", stub, raising=True)

    return stub


@pytest.fixture
def wizard(qapp, monkeypatch):
    """Глушит мастер первого запуска и считает обращения к нему."""

    from attendance_app import main_window

    spy = WizardSpy()
    monkeypatch.setattr(main_window.MainWindow, "_show_first_run", spy, raising=True)

    return spy


@pytest.fixture
def window(qapp, db, dialogs, launches, lessons_clean, stub_dialogs, wizard):
    """Собранное MainWindow на изолированной базе.

    Все модальные элементы уже заглушены фикстурами выше — окно строится без
    зависания, и ни один тест не должен звать exec() вживую.

    Окно создаётся без teacher: это допустимое состояние (run() создаёт окно
    после входа, тесты — напрямую), и привязка к учётке проверяется отдельно,
    фикстурой logged_window.
    """

    from attendance_app.main_window import MainWindow

    main = MainWindow()
    main.resize(1280, 820)
    main.show()
    qapp.processEvents()

    try:
        yield main
    finally:
        main.service.stop()
        main.db.close()


@pytest.fixture
def teacher(db):
    """Одна учётная преподавателя в изолированной базе."""

    from attendance_app import auth

    teacher_id = db.add_teacher("ivanov", "Иванов Иван Иванович", auth.hash_password("testpass"))

    return db.get_teacher(teacher_id)


@pytest.fixture
def logged_window(qapp, db, teacher, dialogs, launches, lessons_clean, stub_dialogs, wizard):
    """MainWindow, построенный «после входа» — с конкретным преподавателем."""

    from attendance_app.main_window import MainWindow

    main = MainWindow(teacher=teacher)
    main.resize(1280, 820)
    main.show()
    qapp.processEvents()

    try:
        yield main
    finally:
        main.service.stop()
        main.db.close()


# --------------------------------------------------------------------------- #
# Тяжёлые проверки
# --------------------------------------------------------------------------- #


@pytest.fixture(scope="session")
def face_processor():
    """Реальная модель InsightFace, загруженная один раз на сессию.

    Первая загрузка качает buffalo_l (~280 МБ) и занимает десятки секунд,
    поэтому фикстура session-scoped и помечена маркером slow.

    Освобождение — явно в финализаторе, а не на снятии интерпретатора: сессия
    onnxruntime, умершая после старта teardown Python 3.13, роняет процесс с
    0xC0000409, и тест выглядит упавшим, хотя все проверки прошли.
    """

    pytest.importorskip("insightface", reason="нужен пакет insightface")

    config.add_cv_to_path()

    import face as cv_face

    processor = cv_face.FaceProcessor()
    processor.load_model()

    try:
        yield processor
    finally:
        # face.py держит ДВЕ onnxruntime-сессии: app (полная) и det_app
        # (только детектор). Освобождать надо обе — иначе вторая умирает уже
        # после начала снятия интерпретатора и роняет процесс с 0xC0000409.
        for attribute in ("app", "det_app"):
            if hasattr(processor, attribute):
                setattr(processor, attribute, None)

        gc.collect()


# --------------------------------------------------------------------------- #
# CV: сервис на двойниках модели (сами двойники — в tests/doubles.py)
# --------------------------------------------------------------------------- #

from doubles import FakeProcessor, MockMatcher, unit_vector  # noqa: E402


@pytest.fixture
def unit_vectors():
    return unit_vector


@pytest.fixture
def service(db, seeded, lessons_clean):
    """RecognitionService на изолированной базе с заглушённым матчером.

    Журнал НЕ выбран: это осознанно — отметка без журнала не пишется, и тесты
    сами решают, привязывать журнал или проверить отказ.
    """

    from attendance_app.cv_service import RecognitionService

    instance = RecognitionService(db)
    instance._matcher = MockMatcher(threshold=instance.threshold)
    instance.processor = FakeProcessor()
    instance.set_journal(None)

    # reload_gallery заполняет index (ФИО по student_id): без него подписи и
    # события дают «#id» вместо имени — корректно, но неудобно для проверок.
    instance.reload_gallery()

    return instance


@pytest.fixture
def gallery(service, db, seeded, unit_vectors):
    """Галерея из двух человек с ортогональными эталонами.

    Векторы намеренно близки к базисным: косинус между «Ивановым» и «Петровым»
    выходит ~0, поэтому ложное совпадение в тестах невозможно по построению.
    """

    import numpy as np

    ivan = seeded["ids"]["Иванов Иван Иванович"]
    petr = seeded["ids"]["Петров Пётр Петрович"]

    ivan_ref = np.zeros(512, dtype=np.float32)
    ivan_ref[0] = 1.0
    petr_ref = np.zeros(512, dtype=np.float32)
    petr_ref[1] = 1.0

    db.add_reference(ivan, "Иванов Иван Иванович.jpg", ivan_ref, 120)
    db.add_reference(petr, "Петров Пётр Петрович.jpg", petr_ref, 130)

    service.reload_gallery()

    return {
        "ivan": ivan,
        "petr": petr,
        "ivan_ref": ivan_ref,
        "petr_ref": petr_ref,
        "noise": unit_vector(7),
    }


@pytest.fixture(scope="session")
def test_photos():
    """Реальные фото из test_photos/ (только чтение).

    Сессионная: список файлов не меняется и ничего не хранит, а module-scoped
    фикстурам она иначе недоступна (ScopeMismatch).

    Пусто, если папки нет: тогда зависимые тесты пропускаются, а не падают.
    """

    source = ROOT / "test_photos"

    if not source.is_dir():
        return []

    return [
        path
        for path in sorted(source.iterdir())
        if path.is_file() and path.suffix.lower() in config.IMAGE_EXTENSIONS
    ]
