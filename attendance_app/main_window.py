"""Главное окно: журнал, камера и студенты тремя вкладками."""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
    QWizard,
    QWizardPage,
)

from . import config, import_export, lessons, viewer
from .cv_service import RecognitionService
from .db import Database
from .ui.camera_tab import CameraTab
from .ui.journal_tab import JournalTab
from .ui.login_tab import AddTeacherDialog, ChangePasswordDialog, LoginDialog
from .ui.students_tab import StudentsTab


class FirstRunPage(QWizardPage):
    """Первый запуск: куда положить фотографии и где взять список студентов."""

    def __init__(self, window):
        super().__init__()

        self.window = window
        self.setTitle("Быстрый старт")

        layout = QVBoxLayout(self)

        layout.addWidget(
            QLabel(
                "1. Импортируйте список студентов (колонки «ФИО» и «группа»).\n"
                "2. Создайте журнал: дисциплина + группа. Отметки и даты\n"
                "   принадлежат журналу, у одной группы их может быть несколько.\n"
                "3. Положите фотографии лиц в папку "
                f"{config.PHOTOS_DIR}\n"
                "   Имя файла должно совпадать с ФИО студента.\n"
                "4. Нажмите «Загрузить эталоны» — приложение посчитает эмбеддинги один раз.\n"
                "5. Включите камеру: отметки пойдут в выбранный журнал."
            )
        )

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setVisible(False)
        layout.addWidget(self.progress)

        self.result = QLabel("")
        self.result.setWordWrap(True)
        layout.addWidget(self.result)

        button = QPushButton("Скопировать фотографии в папку эталонов")
        button.clicked.connect(self._pick_folder)
        layout.addWidget(button)

        layout.addStretch()

    def _pick_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Папка с фотографиями", str(config.PHOTOS_DIR))

        if not folder:
            return

        config.PHOTOS_DIR.mkdir(parents=True, exist_ok=True)

        import shutil

        for path in Path(folder).iterdir():
            if path.suffix.lower() in config.IMAGE_EXTENSIONS:
                shutil.copy2(path, config.PHOTOS_DIR / path.name)

        self.result.setText(f"Скопировано файлов: {sum(1 for _ in config.PHOTOS_DIR.iterdir())}")


class MainWindow(QMainWindow):
    def __init__(self, teacher=None):
        super().__init__()

        # Кто вошёл. None допускается: тесты и скрипты строят окно без входа,
        # но боевой запуск идёт через run(), который вход требует.
        self.teacher = teacher
        self._relogin = False

        self.setWindowTitle(self._window_title())
        self.resize(1280, 820)

        config.ensure_dirs()

        self.db = Database()
        lessons.bind_db(self.db)
        self._pending_status: list[str] = []
        self.service = RecognitionService(
            self.db,
            on_frame=self._on_frame,
            on_event=self._on_event,
            on_status=self._queue_status,
        )

        # Вкладки при первой отрисовке пишут в статус, поэтому строка состояния
        # должна существовать до них.
        self.status_label = QLabel("Готово")
        self.statusBar().addPermanentWidget(self.status_label)
        self.statusBar().showMessage("Загрузка…")

        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)

        self.journal = JournalTab(self)
        self.camera = CameraTab(self)
        self.students = StudentsTab(self)

        self.tabs.addTab(self.journal, "Журнал")
        self.tabs.addTab(self.camera, "Камера")
        self.tabs.addTab(self.students, "Студенты")

        # Кадры идут из потока камеры; в GUI трогаем виджеты только через сигнал.
        self._pending_frames: list = []
        self._pending_events: list = []
        self._flush = QTimer(self)
        self._flush.setInterval(60)
        self._flush.timeout.connect(self._drain)
        self._flush.start()

        # Меню обращается к вкладкам, поэтому строится после них.
        self._build_menu()

        # Сервис помнит журнал из настроек, вкладка — свой выбор; приводим к
        # одному, иначе камера пишет не туда, что открыто на экране.
        self.journal.bind_service_journal()

        # Мастер запускаем по таймеру: exec() внутри __init__ заблокировал бы
        # отрисовку, и пользователь увидел бы пустое серое окно.
        if not self.db.students():
            QTimer.singleShot(0, self._show_first_run)

    # ------------------------------------------------------------------ #
    # Меню
    # ------------------------------------------------------------------ #

    def _window_title(self) -> str:
        """ФИО вошедшего в заголовке: на общей машине видно, чей журнал открыт."""

        if self.teacher is None:
            return config.APP_NAME

        return f"{config.APP_NAME} — {self.teacher['full_name']}"

    def _build_menu(self) -> None:
        menu = self.menuBar().addMenu("Файл")

        menu.addAction("Импорт студентов…", lambda: self.students._on_import())
        menu.addAction("Скачать шаблон csv…", lambda: self.students._on_template())
        menu.addSeparator()
        menu.addAction("Выгрузить журнал…", self.export_journal)
        menu.addAction("Выгрузить время прибытия…", self.export_arrivals)
        menu.addSeparator()
        menu.addAction("Обновить эталоны из папки", self.load_references)
        menu.addSeparator()
        menu.addAction("Выход", self.close)

        options = self.menuBar().addMenu("Распознавание")
        options.addAction("Включить / выключить", self._toggle_recognition)
        options.addAction("Запустить камеру", lambda: self.tabs.setCurrentWidget(self.camera))
        options.addAction("Остановить камеру", self.camera._on_stop)

        account = self.menuBar().addMenu("Аккаунт")
        account.addAction("Сменить пароль…", self._change_password)
        account.addAction("Добавить преподавателя…", self._add_teacher)
        account.addAction("Список преподавателей…", self._show_teachers)
        account.addSeparator()
        account.addAction("Сменить пользователя", self._logout)
        account.addAction("Завершить работу", self.close)

        help_menu = self.menuBar().addMenu("Справка")
        help_menu.addAction("Как пользоваться", self._show_help)
        help_menu.addAction("Папка данных", lambda: self._open_in_explorer(config.DATA_DIR))

    # ------------------------------------------------------------------ #
    # Аккаунт
    # ------------------------------------------------------------------ #

    def _change_password(self) -> None:
        if self.teacher is None:
            QMessageBox.information(self, "Аккаунт", "Ты вошёл без учётной записи.")
            return

        dialog = ChangePasswordDialog(self.db, self.teacher, self)

        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.set_status("Пароль изменён")

    def _add_teacher(self) -> None:
        dialog = AddTeacherDialog(self.db, self)

        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.created_id is None:
            return

        row = self.db.get_teacher(dialog.created_id)
        self.set_status(f"Добавлен преподаватель: {row['full_name']} ({row['login']})")

    def _show_teachers(self) -> None:
        rows = self.db.teachers()
        lines = [f"{row['login']:20s}  {row['full_name']}" for row in rows]
        lines.insert(0, f"Преподавателей: {len(rows)}\n")

        QMessageBox.information(self, "Преподаватели", "\n".join(lines))

    def _logout(self) -> None:
        """Закрывает окно с намерением вернуться к входу.

        Отдельный флаг нужен, чтобы run() отличил смену пользователя от
        обычного закрытия приложения.
        """

        self.service.stop()
        self._relogin = True
        self.close()

    def _toggle_recognition(self) -> None:
        self.camera.recognition_box.toggle()

    def _show_help(self) -> None:
        QMessageBox.information(
            self,
            "Как пользоваться",
            "Журнал — таблица: строки студенты, столбцы даты, значения + / О / -.\n"
            "Над таблицой выбирается журнал (дисциплина + группа), рядом — кнопки\n"
            "создать, переименовать и удалить. Двойной клик по ячейке — правка.\n\n"
            "Камера — отдельная вкладка. Над видео видно, в какой журнал идут\n"
            "отметки. Флажок «Распознавание включено» выключает узнавание, не\n"
            "выключая камеру: лица видны, но журнал не меняется.\n\n"
            "Студенты — импорт csv/xls/xlsx и состояние эталонов.\n\n"
            "Файл → Выгрузить журнал — xlsx, csv или pdf по открытому журналу;\n"
            "время прибытия — одним файлом по всем журналам.",
        )

    # ------------------------------------------------------------------ #
    # Эталон по клику на ФИО
    # ------------------------------------------------------------------ #

    def open_reference(self, student_id: int, choose_app: bool = False) -> None:
        """Открывает фото-эталон студента штатными средствами Windows.

        Если эталонов несколько, берётся первый по имени файла — тот же, что и
        при прошлом клике, иначе «первый» менялся бы от запуска к запуску.
        """

        files = viewer.reference_files(self.db, student_id)
        name = self._student_name(student_id)

        if not files:
            answer = QMessageBox.question(
                self,
                "Эталон не найден",
                f"У «{name}» нет фотографии-эталона в {config.PHOTOS_DIR}.\n\n"
                "Открыть папку эталонов?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )

            if answer == QMessageBox.StandardButton.Yes:
                self._open_in_explorer(config.PHOTOS_DIR)

            self.set_status(f"Эталон не найден: {name}")
            return

        path = files[0]
        operation = "openas" if choose_app else None
        error = viewer.open_file(path, operation)

        if error:
            # Раньше сюда попадал запасной «показать в папке», и пункт «Выбрать
            # приложение» тихо открывал проводник — то есть делал не то, о чём
            # просила подпись. Теперь говорим, что не вышло, и даём выбор.
            answer = QMessageBox.question(
                self,
                "Не удалось открыть",
                f"{path.name}: {error}\n\nПоказать файл в папке эталонов?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )

            if answer == QMessageBox.StandardButton.Yes:
                shown = viewer.show_in_folder(path)
                self.set_status(
                    f"Показан в папке: {path.name}" if not shown else f"Не удалось: {shown}"
                )
            else:
                self.set_status(f"Не удалось открыть {path.name}: {error}")

            return

        extra = f" (ещё {len(files) - 1})" if len(files) > 1 else ""
        self.set_status(
            f"Эталон: {path.name}{extra}" + (" — выбор приложения" if choose_app else "")
        )

    def build_reference_menu(self, student_id: int) -> QMenu:
        """Собирает меню по ФИО. Отдельно от показа: модальный exec() нельзя
        проверить без зависания, а логика пунктов интересна сама по себе."""

        files = viewer.reference_files(self.db, student_id)
        menu = QMenu(self)

        if not files:
            disabled = menu.addAction("Эталонов нет")
            disabled.setEnabled(False)
            menu.addSeparator()
            menu.addAction(
                "Открыть папку эталонов",
                lambda: self._open_in_explorer(config.PHOTOS_DIR),
            )
            return menu

        first = files[0]
        menu.addAction(
            f"Открыть эталон — {first.name}",
            lambda: self.open_reference(student_id),
        )
        menu.addAction(
            "Выбрать приложение…",
            lambda: self.open_reference(student_id, choose_app=True),
        )

        # Остальные эталоны того же человека: «первый» выбран по имени файла,
        # но посмотреть остальные тоже нужно.
        for path in files[1:]:
            menu.addAction(
                f"Открыть {path.name}",
                lambda checked=False, target=path: self._open_path(target),
            )

        menu.addSeparator()
        menu.addAction("Показать в папке", lambda: self._show_in_folder(first))

        return menu

    def reference_menu(self, student_id: int, global_pos) -> None:
        menu = self.build_reference_menu(student_id)
        menu.exec(global_pos if global_pos is not None else QPoint(0, 0))

    def _show_in_folder(self, path: Path) -> None:
        """Проводник с выделенным файлом: в папке эталонов десятки снимков."""

        error = viewer.show_in_folder(path)

        if error:
            self.set_status(f"Не удалось показать {path.name}: {error}")

    def _open_path(self, path: Path) -> None:
        error = viewer.open_file(path)

        if error:
            QMessageBox.critical(self, "Не удалось открыть", f"{path.name}: {error}")
            return

        self.set_status(f"Открыт эталон: {path.name}")

    def _student_name(self, student_id: int) -> str:
        row = self.db.conn.execute(
            "SELECT full_name FROM students WHERE id = ?", (student_id,)
        ).fetchone()

        return row["full_name"] if row else f"#{student_id}"

    # ------------------------------------------------------------------ #
    # Мост поток -> GUI
    # ------------------------------------------------------------------ #

    def _on_frame(self, result) -> None:
        self._pending_frames.append(result)

    def _on_event(self, event) -> None:
        self._pending_events.append(event)

    def _queue_status(self, message: str) -> None:
        """Поток камеры не трогает виджеты: сообщения копятся и печатаются в GUI."""

        self._pending_status.append(message)

    def _drain(self) -> None:
        frames, self._pending_frames = self._pending_frames, []
        events, self._pending_events = self._pending_events, []
        statuses, self._pending_status = self._pending_status, []

        if frames:
            self.camera.on_frame(frames[-1])

        for event in events:
            self.camera.on_event(event)

        if statuses:
            self.set_status(statuses[-1])

    # ------------------------------------------------------------------ #
    # Эталоны
    # ------------------------------------------------------------------ #

    def load_references(self) -> None:
        """Считает эмбеддинги из папки photos и обновляет галерею."""

        try:
            self.service.load_model()
        except Exception as error:  # noqa: BLE001
            QMessageBox.critical(
                self,
                "Модель не загрузилась",
                f"InsightFace не стартует: {error}\n\n"
                "Проверьте, что установлены пакеты из requirements.txt и скачана модель buffalo_l.",
            )
            return

        from .cv_service import ReferenceLoader

        loader = ReferenceLoader(self.db, self.service.processor)
        self.set_status("Считаю эталоны…")
        QApplication.processEvents()

        report = loader.scan()
        count = self.service.reload_gallery()

        self.students.reload()

        self.set_status(
            f"Эталонов: {count} студ. · фото {report['photos']} · новых {report['added']} · "
            f"уже было {report['skipped']} · без имени {len(report['unmatched'])}"
        )

        lines = [
            f"Фотографий в папке: {report['photos']}",
            f"Эмбеддингов в базе: {sum(len(v) for v in self.service.gallery.values())}",
            f"Студентов с эталонами: {count}",
        ]

        if report["unmatched"]:
            lines.append(f"Не сопоставлено с ФИО ({len(report['unmatched'])}): " + ", ".join(report["unmatched"][:8]))

        if report["weak"]:
            lines.append(f"Лицо слишком мелкое ({len(report['weak'])}): " + ", ".join(report["weak"][:8]))

        if report["stale"]:
            lines.append(f"Эталонов без файла в папке: {report['stale']}")

        QMessageBox.information(self, "Эталоны загружены", "\n".join(lines))

    # ------------------------------------------------------------------ #
    # Экспорт
    # ------------------------------------------------------------------ #

    def export_journal(self) -> None:
        journal_id = self.journal.journal_id

        if journal_id is None:
            QMessageBox.information(
                self, "Выгрузка", "Сначала создайте журнал на вкладке «Журнал»."
            )
            return

        row = self.db.get_journal(journal_id)
        stem = import_export.safe_filename(f"{row['subject']}_{row['group_number']}")

        path, chosen = QFileDialog.getSaveFileName(
            self,
            f"Выгрузить журнал: {self.db.journal_title(row)}",
            str(config.EXPORT_DIR / f"{stem}_{date.today():%Y-%m-%d}.xlsx"),
            "Excel (*.xlsx);;CSV (*.csv);;PDF (*.pdf);;Старый Excel (*.xls)",
        )

        if not path:
            return

        if not Path(path).suffix:
            path += {
                "CSV (*.csv)": ".csv",
                "PDF (*.pdf)": ".pdf",
                "Excel (*.xlsx)": ".xlsx",
                "Старый Excel (*.xls)": ".xls",
            }.get(chosen, ".xlsx")

        try:
            report = import_export.export_journal(
                self.db,
                path,
                journal_id,
                since=self.journal.since.date().toPython(),
                until=self.journal.until.date().toPython(),
            )
        except Exception as error:  # noqa: BLE001
            QMessageBox.critical(self, "Выгрузка не удалась", str(error))
            return

        self.set_status(
            f"Выгружено: {report['path']} ({report['rows']} строк, {report['dates']} дат)"
        )

        answer = QMessageBox.question(
            self,
            "Готово",
            f"Файл сохранён:\n{report['path']}\n\nОткрыть папку?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )

        if answer == QMessageBox.StandardButton.Yes:
            self._open_in_explorer(report["path"].parent)

    def export_arrivals(self) -> None:
        """Плоская таблица «время прибытия» — требование выгрузки по приходу.

        По умолчанию выгружает все журналы с отметками: отчёт по приходу обычно
        сдают сразу по всем дисциплинам, а не файлом на каждую.
        """

        path, _ = QFileDialog.getSaveFileName(
            self,
            "Выгрузить время прибытия",
            str(config.EXPORT_DIR / f"arrivals_{date.today():%Y-%m-%d}.csv"),
            "CSV (*.csv);;Excel (*.xlsx);;PDF (*.pdf)",
        )

        if not path:
            return

        answer = QMessageBox.question(
            self,
            "Объём выгрузки",
            "Выгрузить только открытый журнал или все журналы сразу?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            | QMessageBox.StandardButton.Cancel,
        )

        if answer == QMessageBox.StandardButton.Cancel:
            return

        journal_id = (
            self.journal.journal_id
            if answer == QMessageBox.StandardButton.Yes
            else None
        )

        header, rows = import_export.arrival_report(self.db, journal_id=journal_id)

        if not rows:
            QMessageBox.information(self, "Выгрузка", "Нет ни одной отметки за период.")
            return

        path = Path(path)

        if path.suffix == ".csv":
            import_export.export_csv(path, header, rows)
        elif path.suffix == ".pdf":
            import_export.export_pdf(path, "Время прибытия на занятие", header, rows)
        else:
            import_export.export_xlsx(path, header, rows)

        self.set_status(f"Выгружено: {path} ({len(rows)} записей)")

    @staticmethod
    def _open_in_explorer(folder: Path) -> None:
        import subprocess
        import sys

        if sys.platform == "win32":
            subprocess.Popen(["explorer", str(folder)])

    # ------------------------------------------------------------------ #

    def set_status(self, message: str) -> None:
        self.status_label.setText(message)
        self.statusBar().showMessage(message, 8000)

    def _show_first_run(self) -> None:
        if getattr(self, "_wizard_shown", False):
            return

        self._wizard_shown = True

        wizard = QWizard(self)
        wizard.setWindowTitle("Первый запуск")
        wizard.addPage(FirstRunPage(self))
        wizard.exec()

    def closeEvent(self, event) -> None:
        self.service.stop()
        self.db.close()
        super().closeEvent(event)


def login(db=None) -> sqlite3.Row | None:
    """Показывает окно входа и возвращает вошедшего преподавателя или None.

    Вынесено из run() и принимает готовое соединение: так проверяется вся логика
    (первая база → регистрация, отмена → None, закрытие probe-соединения) без
    запуска модального цикла приложения.

    Соединение db не закрывается — оно чужое; если не передано, открывается
    своё и закрывается перед выходом.
    """

    own = db is None
    probe = Database() if own else db

    try:
        dialog = LoginDialog(probe)
        return dialog.teacher if dialog.ask() else None
    finally:
        if own:
            probe.close()


def exec_app(app) -> int:
    """Один вызов цикла событий, вынесенный ради проверяемости run().

    Присвоить QApplication.exec нельзя: метод пришёл из Shiboken, присваивание
    проходит молча, а вызов всё равно уходит в C++ — подмена не сработала бы, и
    проверка зависла бы в настоящем модальном цикле. Тот же приём уже использован
    в LoginDialog.ask().
    """

    return app.exec()


def run(app=None) -> int:
    """Полный цикл: вход → работа → (смена пользователя → вход).

    Вход сделан на границе запуска, а не в конструкторе MainWindow: модальный
    диалог в конструкторе вешал бы любые автоматические проверки окна, а их в
    проекте несколько сотен.
    """

    app = app or QApplication.instance() or QApplication([])
    app.setApplicationName(config.APP_NAME)
    app.setStyle("Fusion")
    config.ensure_dirs()

    while True:
        teacher = login()

        if teacher is None:
            return 0

        window = MainWindow(teacher=teacher)
        window.show()
        exec_app(app)

        # «Сменить пользователя» возвращает нас к окну входа, обычное закрытие
        # завершает работу.
        if not window._relogin:
            return 0
