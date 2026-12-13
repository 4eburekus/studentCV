"""Вкладка камеры: живой поток, рамки лиц, включение/выключение распознавания."""

from __future__ import annotations

from datetime import date, datetime

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSlider,
    QSpinBox,
    QSplitter,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import config

COLORS = {status: QColor(value) for status, value in config.COLORS.items()}

ROLE_STUDENT = Qt.ItemDataRole.UserRole

# Предел строк ленты. Сам список событий тоже ограничен, и без усечения таблицы
# виджет разрастался бы до бесконечности: строки в него добавлялись, но не
# удалялись, а за учебный день их сотни.
MAX_FEED_ROWS = 200


class CameraTab(QWidget):
    """Отдельная вкладка с изображением с камеры и лентой распознаваний."""

    def __init__(self, window, parent=None):
        super().__init__(parent)

        self.window = window
        self.db = window.db
        self.service = window.service
        self.pixmap = QPixmap()
        self._events: list[dict] = []
        self._fps = 0.0
        self._faces = 0

        self._build()
        self._show_providers()

        # Кадры приходят из потока камеры; рисуем их не чаще, чем экран успевает.
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._repaint)

    # ------------------------------------------------------------------ #

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.addLayout(self._controls())
        root.addWidget(self._journal_bar())

        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(self._view())
        splitter.addWidget(self._feed())
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 1)
        root.addWidget(splitter)

    def _journal_bar(self) -> QWidget:
        """Отдельная строка над видео: в какой журнал пишет камера.

        Отмечать студентов теперь можно в несколько журналов одной группы,
        поэтому цель отметки должна быть видна постоянно, а не только в статусе.
        """

        bar = QWidget()
        row = QHBoxLayout(bar)
        row.setContentsMargins(0, 0, 0, 0)

        row.addWidget(QLabel("Отметки идут в:"))

        self.journal_label = QLabel("журнал не выбран")
        self.journal_label.setStyleSheet("color: #b00020; font-weight: bold;")
        row.addWidget(self.journal_label)

        row.addStretch()

        self.goto_journal = QPushButton("Выбрать журнал")
        self.goto_journal.clicked.connect(
            lambda: self.window.tabs.setCurrentWidget(self.window.journal)
        )
        row.addWidget(self.goto_journal)

        return bar

    def _controls(self) -> QHBoxLayout:
        row = QHBoxLayout()

        self.start_button = QPushButton("Запустить камеру")
        self.start_button.clicked.connect(self._on_start)
        row.addWidget(self.start_button)

        self.stop_button = QPushButton("Остановить")
        self.stop_button.clicked.connect(self._on_stop)
        self.stop_button.setEnabled(False)
        row.addWidget(self.stop_button)

        row.addWidget(QLabel("Камера:"))

        self.camera_box = QComboBox()
        self.camera_box.setMinimumWidth(90)
        for index in range(4):
            self.camera_box.addItem(f"№{index}", index)
        row.addWidget(self.camera_box)

        self.camera_index = QSpinBox()
        self.camera_index.setRange(0, 12)
        self.camera_index.setValue(int(self.db.get_setting("camera_index", config.DEFAULT_CAMERA_INDEX)))
        self.camera_index.valueChanged.connect(lambda value: self.camera_box.setCurrentIndex(value % 4))
        row.addWidget(self.camera_index)

        row.addWidget(QLabel("Вычисления:"))

        # Нативный конвейер Windows: onnxruntime может считать на CUDA/DirectML,
        # а может только на CPU — выбор виден сразу, чтобы не гадать.
        self.mode_box = QComboBox()
        self.mode_box.addItem("авто", "auto")
        self.mode_box.addItem("GPU", "gpu")
        self.mode_box.addItem("CPU", "cpu")
        self.mode_box.setCurrentIndex(max(0, self.mode_box.findData(self.service.compute_mode())))
        self.mode_box.currentIndexChanged.connect(self._on_mode)
        row.addWidget(self.mode_box)

        self.provider_label = QLabel()
        self.provider_label.setToolTip("Какие провайдеры видит установленный onnxruntime")
        row.addWidget(self.provider_label)

        row.addStretch()

        # Главная кнопка требования «включение/отключение распознавания».
        self.recognition_box = QCheckBox("Распознавание включено")
        self.recognition_box.setChecked(bool(self.db.get_setting("recognition_enabled", True)))
        self.recognition_box.setToolTip(
            "Выключено: камера показывает рамки лиц, но в журнал ничего не пишется."
        )
        self.recognition_box.toggled.connect(self._on_toggle_recognition)
        row.addWidget(self.recognition_box)

        self.auto_mark_box = QCheckBox("Отмечать автоматически")
        self.auto_mark_box.setChecked(bool(self.db.get_setting("auto_mark", True)))
        self.auto_mark_box.toggled.connect(self.service.set_auto_mark)
        row.addWidget(self.auto_mark_box)

        self.load_button = QPushButton("Загрузить эталоны")
        self.load_button.setToolTip("Пересчитать эмбеддинги из папки photos и перечитать БД.")
        self.load_button.clicked.connect(lambda: self.window.load_references())
        row.addWidget(self.load_button)

        return row

    def _view(self) -> QWidget:
        box = QWidget()
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)

        self.view = QLabel("Камера не запущена")
        self.view.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.view.setMinimumSize(480, 270)
        self.view.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.view.setStyleSheet("background-color: #202020; color: #d0d0d0;")
        layout.addWidget(self.view)

        threshold = QHBoxLayout()
        threshold.addWidget(QLabel("Порог похожести:"))

        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(20, 70)
        self.slider.setValue(int(round(float(self.db.get_setting("threshold", config.DEFAULT_THRESHOLD)) * 100)))
        self.slider.setToolTip(
            "Ниже — больше ложных совпадений, выше — студент может не опознаться. "
            "Замеры cv_module: свои 0.64-0.74, чужие не выше 0.17."
        )
        self.slider.valueChanged.connect(self._on_threshold)
        threshold.addWidget(self.slider)

        self.threshold_label = QLabel(f"{self.slider.value()} %")
        self.threshold_label.setMinimumWidth(52)
        threshold.addWidget(self.threshold_label)

        self.stats_label = QLabel("Ожидание…")
        threshold.addWidget(self.stats_label)
        threshold.addStretch()

        layout.addLayout(threshold)

        return box

    def _feed(self) -> QWidget:
        box = QWidget()
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)

        title = QLabel(
            "Кто прошёл перед камерой — двойной клик по ФИО открывает эталон, "
            "правая кнопка — выбор приложения"
        )
        layout.addWidget(title)

        self.feed = QTableWidget(0, 5)
        self.feed.setHorizontalHeaderLabels(["Время", "Студент", "Статус", "Пара", "Журнал"])
        self.feed.verticalHeader().setVisible(False)
        self.feed.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.feed.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.feed.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.feed.setMaximumHeight(200)
        self.feed.itemDoubleClicked.connect(self._on_reference_click)
        self.feed.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.feed.customContextMenuRequested.connect(self._on_reference_menu)
        layout.addWidget(self.feed)

        return box

    def _student_of(self, item) -> int | None:
        """Id студента по ячейке строки ленты."""

        if item is None:
            return None

        row = item.row()
        named = self.feed.item(row, 1)

        return named.data(ROLE_STUDENT) if named is not None else None

    def _on_reference_click(self, item) -> None:
        # Реагируем только на ФИО: двойной клик по статусу или паре не должен
        # открывать фотографию.
        if item is None or item.column() != 1:
            return

        student_id = self._student_of(item)

        if student_id is not None:
            self.window.open_reference(student_id)

    def _on_reference_menu(self, position) -> None:
        student_id = self._student_of(self.feed.itemAt(position))

        if student_id is not None:
            self.window.reference_menu(student_id, self.feed.viewport().mapToGlobal(position))

    # ------------------------------------------------------------------ #

    def _show_providers(self) -> None:
        available = self.service.available_providers()
        names = ", ".join(item.replace("ExecutionProvider", "") for item in available) or "нет данных"
        self.provider_label.setText(names)

    def _on_mode(self) -> None:
        mode = self.mode_box.currentData()
        self.service.set_compute_mode(mode)
        providers, description = self.service.resolve_providers(mode)
        self.window.set_status(f"Режим вычислений: {description} ({', '.join(providers)})")

    def _on_start(self) -> None:
        index = int(self.camera_index.value())

        self.stats_label.setText("Запуск…")
        self.window.set_status(f"Запускаю камеру {index} (модель грузится при первом запуске)…")

        # Первая загрузка моделей занимает секунды, поэтому запускаем вне UI.
        QTimer.singleShot(0, lambda: self._start_async(index))
        self._timer.start()

    def _start_async(self, index: int) -> None:
        if self.service.start(index):
            self.start_button.setEnabled(False)
            self.stop_button.setEnabled(True)
            self.camera_box.setCurrentIndex(index % 4)
            self.window.set_status(f"Камера {index} запущена, эталонов: {len(self.service.gallery)}")
        else:
            self.stats_label.setText("Камера недоступна")
            self._timer.stop()

    def _on_stop(self) -> None:
        self.service.stop()
        self._timer.stop()
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.view.setPixmap(QPixmap())
        self.view.setText("Камера остановлена")
        self.stats_label.setText("Остановлено")

    def _on_toggle_recognition(self, enabled: bool) -> None:
        self.service.set_recognition(enabled)
        self.window.set_status("Распознавание включено" if enabled else "Распознавание выключено")

    def _on_threshold(self, value: int) -> None:
        self.threshold_label.setText(f"{value} %")
        self.service.set_threshold(value / 100.0)

    # ------------------------------------------------------------------ #

    def on_frame(self, result) -> None:
        """Вызывается из потока камеры. Кадры складываем, рисуем по таймеру."""

        frame = result.frame

        if frame is None or frame.size == 0:
            return

        height, width, channels = frame.shape
        image = QImage(frame.data, width, height, channels * width, QImage.Format.Format_BGR888)

        self.pixmap = QPixmap.fromImage(image)
        self._fps = result.fps
        self._faces = len(result.detections)

    def _repaint(self) -> None:
        # Поток камеры мог умереть от исключения: картинка замирает, но кнопки
        # остаются в положении «работает». Показываем причину прямо на вкладке.
        if self.stop_button.isEnabled() and not self.service.running:
            reason = self.service.failed or "поток камеры завершился"
            self._on_stop()
            self.view.setText(f"Распознавание остановлено\n\n{reason}")
            self.stats_label.setText("Ошибка")
            self.window.set_status(f"Распознавание остановлено: {reason}")
            return

        if self.pixmap.isNull():
            return

        size = self.view.size()
        self.view.setPixmap(self.pixmap.scaled(size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))

        gallery = len(self.service.gallery)
        self.stats_label.setText(
            f"FPS {self._fps:.1f} · лиц {self._faces} · эталонов {gallery} · "
            f"отмечено сегодня {self.service.marked_count}"
        )

    def on_event(self, event: dict) -> None:
        """Распознавание записало студента — добавляем строку в ленту и журнал."""

        self._events.append(event)
        self._events = self._events[-200:]

        row = self.feed.rowCount()
        self.feed.insertRow(row)

        for column, value in enumerate(
            [
                event["arrival"],
                event["name"],
                config.STATUS_NAMES.get(event["status"], event["status"]),
                f"пара {event['lesson']}" if event.get("lesson") else "вне расписания",
                event.get("journal", ""),
            ]
        ):
            item = QTableWidgetItem(value)

            if column == 1:
                item.setData(ROLE_STUDENT, event["student_id"])
                item.setToolTip("Двойной клик — открыть эталон")

            if column == 2:
                color = COLORS.get(event["status"])

                if color is not None:
                    item.setBackground(color)

            self.feed.setItem(row, column, item)

        while self.feed.rowCount() > MAX_FEED_ROWS:
            self.feed.removeRow(0)

        if self.feed.rowCount() > 1:
            self.feed.scrollToBottom()

        self.window.journal.reload()
        journal = event.get("journal") or "журнал не выбран"
        self.window.set_status(
            f"{event['name']} — {config.STATUS_NAMES.get(event['status'])} в {event['arrival']} "
            f"({journal})"
        )

    def on_status(self, message: str) -> None:
        self.window.set_status(message)

    def show_message(self, text: str) -> None:
        self.view.setText(text)

    def show_journal(self) -> None:
        """Показывает, в какой журнал пишет камера.

        Журналов у группы теперь несколько, и без названия нельзя понять, кому
        из студентов ставится отметка.
        """

        journal_id = self.service.journal_id
        row = self.db.get_journal(journal_id) if journal_id is not None else None

        if row is None:
            self.journal_label.setText("журнал не выбран — отметки не пишутся")
            self.journal_label.setStyleSheet("color: #b00020; font-weight: bold;")
            self.journal_label.setToolTip(
                "Выберите или создайте журнал на вкладке «Журнал»."
            )
            return

        title = self.db.journal_title(row)
        self.journal_label.setText(f"пишет в журнал: {title}")
        self.journal_label.setStyleSheet("color: #1b5e20; font-weight: bold;")
        self.journal_label.setToolTip(
            "Отметки с камеры идут в этот журнал. Сменить — на вкладке «Журнал»."
        )
