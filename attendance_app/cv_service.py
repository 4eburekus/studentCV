"""Обёртка над cv_module: модель, камера, поток распознавания.

CV-модуль остаётся как есть — здесь только то, что нужно интерфейсу: загрузка
моделей вне потока Qt, чтение камеры по таймеру и отметка присутствия, когда
лицо уверенно опознано.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import cv2
import numpy as np

from . import config, lessons, names
from .db import Database


@dataclass
class Detection:
    """Одно лицо в кадре: рамка, подпись, сходство."""

    bbox: tuple[int, int, int, int]
    student_id: int | None
    label: str
    similarity: float
    ambiguous: bool = False


@dataclass
class FrameResult:
    frame: np.ndarray
    detections: list[Detection]
    fps: float
    faces: int


# Порядок перебора бэкендов. MediaFoundation первым: DirectShow договаривается с
# многими веб-камерами о несжатом YUY2, и на 720p такая камера упирается в
# пропускную способность USB — на живом железе это дало 10 fps вместо 29 при том же
# разрешении. MSMF отдаёт тот же индекс в сжатом формате и полную частоту.
#
# Номера индексов у MSMF и DirectShow совпадают (сверяли кадры одного индекса двумя
# бэкендами: корреляция 0.99 против 0.12 у разных камер), поэтому перестановка
# устройства не путает.
#
# DirectShow остаётся вторым: он догоняет устройства, которые MSMF не видит.
CAMERA_BACKENDS = (
    ("MSMF", "CAP_MSMF"),
    ("DirectShow", "CAP_DSHOW"),
    ("авто", "CAP_ANY"),
)

# Чем опрашивать индексы при поиске камер. Ветки «авто» здесь намеренно нет:
# CAP_ANY перебирает бэкенды внутри OpenCV, и по несуществующему индексу FFmpeg
# печатает предупреждение в обход cv2.setLogLevel (проверено). Для самого открытия
# камеры «авто» остаётся запасным вариантом в CAMERA_BACKENDS.
CAMERA_SCAN_BACKENDS = CAMERA_BACKENDS[:2]


def _silence_videoio_logs() -> None:
    """Гасит предупреждения OpenCV при опросе камер.

    Промах по индексу — штатная ситуация (камеры перебираются пробным открытием),
    но DSHOW/MSMF и obsensor пишут об этом в консоль на каждую попытку. Вызывается
    при импорте модуля: все открытия камеры идут отсюда, а порядок важен — уровень
    надо поставить до первого VideoCapture.
    """

    logging = getattr(cv2, "utils", None)
    logging = getattr(logging, "logging", None)

    if logging is None:  # сборка OpenCV без модуля логирования
        return

    try:
        logging.setLogLevel(logging.LOG_LEVEL_SILENT)
    except Exception:  # noqa: BLE001 — логирование не должно ронять приложение
        pass


_silence_videoio_logs()


def _backend(name: str):
    """Константа cv2 по имени: в другой сборке OpenCV её может не быть."""

    return getattr(cv2, name, None)


def open_camera(
    index: int, backends: tuple = CAMERA_BACKENDS
) -> tuple[object, str] | tuple[None, None]:
    """Открывает камеру, перебирая бэкенды. Возвращает (capture, имя бэкенда).

    Один бэкенд умеет проваливаться на устройстве, которое другой открывает без
    вопросов, поэтому «камеры нет» мы говорим только после полного перебора.
    """

    for label, constant in backends:
        backend = _backend(constant)

        try:
            camera = (cv2.VideoCapture(index) if backend is None
                      else cv2.VideoCapture(index, backend))
        except Exception:  # noqa: BLE001 — редкие бэкенды бросают на открытии
            continue

        if camera.isOpened():
            return camera, label

        camera.release()

    return None, None


@dataclass
class CameraInfo:
    """Камера, найденная пробным открытием: индекс и размер реального кадра."""

    index: int
    width: int
    height: int

    @property
    def title(self) -> str:
        if not self.width:
            return f"#{self.index} (работает)"

        return f"#{self.index} · {self.width}×{self.height}"


def probe_camera(index: int) -> CameraInfo | None:
    """Живая ли камера по индексу: открывается и отдаёт непустой кадр.

    isOpened() сам по себе врёт — устройство может открыться и не отдать ни
    одного кадра, если его уже держит другое приложение. Размер берём из кадра,
    а не из CAP_PROP: свойства у виртуальных камер (iVCam) отдают чужие значения.

    Опрос идёт только явными бэкендами (CAMERA_SCAN_BACKENDS): «авто» по пустому
    индексу поднимает FFmpeg и печатает предупреждение, которое не глушится
    cv2.setLogLevel, а толку от него при поиске нет — список камер всё равно
    составляется по открытому кадру.
    """

    camera, _ = open_camera(index, CAMERA_SCAN_BACKENDS)

    if camera is None:
        return None

    try:
        # Первые кадры у некоторых камер пустые, даём несколько попыток.
        for _ in range(3):
            ok, frame = camera.read()

            if ok and frame is not None and frame.size:
                height, width = frame.shape[0], frame.shape[1]

                return CameraInfo(index, width, height)
    finally:
        camera.release()

    return None


def find_cameras(
    limit: int | None = None,
    gap: int | None = None,
    skip: int | None = None,
) -> list[CameraInfo]:
    """Камеры, реально доступные на этом устройстве.

    Windows не отдаёт список камер без COM-перечисления, зато нумерует их подряд,
    поэтому перебираем индексы пробным открытием. После двух пустых индексов
    подряд останавливаемся: дальше камеры быть не может, а каждое промахнувшееся
    открытие стоит времени.

    skip — индекс, уже открытый нашим приложением: трогать его нельзя, иначе
    активная камера на время опроса пропала бы из потока кадров.
    """

    limit = config.CAMERA_SCAN_LIMIT if limit is None else limit
    gap = config.CAMERA_SCAN_GAP if gap is None else gap

    found: list[CameraInfo] = []
    misses = 0

    for index in range(limit):
        if index == skip:
            continue

        camera = probe_camera(index)

        if camera is None:
            misses += 1

            if misses >= gap:
                break

            continue

        misses = 0
        found.append(camera)

    return found


class ReferenceLoader:
    """Эталоны из папки с фотографиями: эмбеддинги кэшируются в БД.

    compare.py пересчитывал эмбеддинги при каждом запуске — на сотню фото это
    минуты. Здесь фото даёт эмбеддинг один раз, дальше он берётся из SQLite.
    """

    def __init__(self, db, processor, photos_dir: Path | None = None):
        self.db = db
        self.processor = processor
        # None, а не config.PHOTOS_DIR в сигнатуре: иначе папка «замерла» бы на
        # момент импорта модуля и её нельзя было подменить в тесте.
        self.photos_dir = Path(photos_dir) if photos_dir is not None else config.PHOTOS_DIR

    def scan(self, progress=None) -> dict:
        """Обходит папку и складывает новые эмбеддинги в БД.

        Имя файла сопоставляется со студентами; файл, который ни на кого не
        похож, остаётся без привязки и попадает в report['unmatched'].
        """

        photos = self._photos()
        index = names.NameIndex(self.db.students())

        added = updated = skipped = 0
        unmatched: list[str] = []
        weak: list[str] = []

        seen: dict[int, set[str]] = {}

        for photo in photos:
            student_id = index.find(photo.stem)

            if student_id is None:
                unmatched.append(photo.name)
                continue

            seen.setdefault(student_id, set()).add(photo.name)

            existing = {row["file_name"] for row in self.db.references_for(student_id)}

            if photo.name in existing:
                # Эмбеддинг уже в базе — пересчитывать ~60 мс на кадр бессмысленно.
                skipped += 1
                continue

            embedding, face_px, quality = self._embedding(photo)

            if embedding is None:
                (weak if quality == "small" else unmatched).append(photo.name)
                continue

            if self.db.add_reference(student_id, photo.name, embedding, face_px):
                added += 1
            else:
                skipped += 1  # достигнут предел эталонов

            if progress:
                progress(photo.name)

        return {
            "photos": len(photos),
            "added": added,
            "skipped": skipped,
            "unmatched": unmatched,
            "weak": weak,
            "stale": self._prune_stale(seen) if photos else 0,
        }

    def _photos(self) -> list[Path]:
        if not self.photos_dir.is_dir():
            return []

        return sorted(
            path
            for path in self.photos_dir.iterdir()
            if path.is_file() and path.suffix.lower() in config.IMAGE_EXTENSIONS
        )

    def _embedding(self, photo: Path):
        """(эмбеддинг, размер лица, статус качества) для одного файла."""

        image = cv2.imdecode(np.fromfile(str(photo), dtype=np.uint8), cv2.IMREAD_COLOR)

        if image is None:
            return None, 0, "unreadable"

        faces = self.processor.get_faces(image)

        if not faces:
            return None, 0, "no_face"

        face = max(
            faces,
            key=lambda item: (item.bbox[2] - item.bbox[0]) * (item.bbox[3] - item.bbox[1]),
        )

        width = int(face.bbox[2] - face.bbox[0])
        height = int(face.bbox[3] - face.bbox[1])

        if min(width, height) < config.MIN_FACE_PIXELS:
            return None, min(width, height), "small"

        return self.processor.get_embedding(face), min(width, height), "ok"

    def _prune_stale(self, seen: dict[int, set[str]]) -> int:
        """Удаляет эталоны, чьё фото исчезло из папки.

        Иначе студент остаётся «узнаваемым» по снимку, который пользователь
        уже убрал, и это невозможно заметить глазами.
        """

        removed = 0

        for student in self.db.students():
            student_id = student["id"]
            keep = seen.get(student_id, set())

            for row in self.db.references_for(student_id):
                if row["file_name"] not in keep:
                    removed += 1

        if removed:
            # Удаляем выборочно: у студента может остаться часть валидных фото.
            for student in self.db.students():
                student_id = student["id"]
                keep = seen.get(student_id, set())

                for row in self.db.references_for(student_id):
                    if row["file_name"] not in keep:
                        self.db.delete_reference(row["id"])

        return removed


class RecognitionService:
    """Камера + распознавание в отдельном потоке, чтобы GUI не подвисал.

    Поток читает кадры, рисует рамки и присылает готовый кадр в GUI через
    callback. Отметки о присутствии пишутся в БД из этого же потока: SQLite
    открыт в режиме «по одному соединению на поток», записи короткие.
    """

    def __init__(self, db, on_frame=None, on_event=None, on_status=None):
        self.db = db
        # Отдельное соединение для потока камеры: sqlite3 запрещает писать
        # в одно соединение из двух потоков сразу.
        self.write_db = None
        self.on_frame = on_frame
        self.on_event = on_event
        self.on_status = on_status

        self.processor = None
        self.camera = None
        self.gallery: dict[int, list[np.ndarray]] = {}
        self.index: names.NameIndex | None = None
        self.threshold = float(db.get_setting("threshold", config.DEFAULT_THRESHOLD))
        self.recognition_enabled = bool(db.get_setting("recognition_enabled", True))
        self.auto_mark = bool(db.get_setting("auto_mark", True))

        # Активный журнал: в него пишет камера. Берётся из настроек, чтобы после
        # перезапуска преподаватель попал в ту же дисциплину.
        self._journal_id: int | None = db.get_setting("active_journal_id")
        self._journal_title: str = ""
        self._journal_group: str | None = None
        self._no_journal_warned = False
        self._other_group: set[int] = set()

        self.camera_index = int(db.get_setting("camera_index", config.DEFAULT_CAMERA_INDEX))
        # Как открылась камера (DirectShow/MSMF/авто) — это видно на вкладке,
        # потому что на одном устройстве один бэкенд работает, а другой нет.
        self.camera_backend: str | None = None
        # Реальный размер кадра активной камеры: свойства устройства (CAP_PROP_*)
        # у виртуальных камер врут, поэтому берём из первого полученного кадра.
        self.camera_size: tuple[int, int] | None = None

        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        # Индекс, на который просим переключиться; обрабатывается потоком камеры.
        self._pending_camera: int | None = None
        # Ключ (journal_id, student_id): один студент отмечается отдельно в
        # каждом журнале своей группы, иначе второй журнал той же группы был бы пуст.
        self._marked_today: set[tuple[int, int]] = set()
        self._cached: list[dict] = []
        self._last_recognition = 0.0
        self._fps = 0.0
        self._matcher = None
        self.provider_used = "—"
        self.failed: str | None = None

    # ------------------------------------------------------------------ #
    # Модель
    # ------------------------------------------------------------------ #

    def available_providers(self) -> list[str]:
        """Что реально поддерживает установленный onnxruntime."""

        try:
            import onnxruntime as ort

            return list(ort.get_available_providers())
        except Exception:  # noqa: BLE001
            return []

    def compute_mode(self) -> str:
        return str(self.db.get_setting("compute_mode", "auto"))

    def resolve_providers(self, mode: str | None = None) -> tuple[list[str], str]:
        """Список провайдеров и человекочитаемое объяснение выбора.

        «gpu» просит CUDA/DirectML; если такого провайдера в onnxruntime нет,
        возвращаемся на CPU и честно об этом говорим — иначе приложение
        молча считает на ядрах, а пользователь думает, что у него GPU.
        """

        mode = mode or self.compute_mode()
        available = self.available_providers()

        if mode == "cpu":
            return [config.CPU_PROVIDER], "CPU (выбрано вручную)"

        gpu = [item for item in config.GPU_PROVIDERS if item in available]

        if not gpu:
            return [config.CPU_PROVIDER], "CPU: GPU-провайдер в onnxruntime отсутствует"

        return gpu + [config.CPU_PROVIDER], gpu[0]

    def set_compute_mode(self, mode: str) -> str:
        """Меняет режим; модели перезагружаются при следующем запуске камеры."""

        self.db.set_setting("compute_mode", mode)
        self._status(
            f"Режим вычислений: {mode}. Перезапустите камеру, чтобы применить."
        )

        return mode

    def load_model(self) -> None:
        if self.processor is not None:
            return

        self._status("Загрузка модели InsightFace…")

        config.add_cv_to_path()

        import face as cv_face  # noqa: WPS433 — плоский импорт cv_module
        from matcher import FaceMatcher  # noqa: WPS433

        providers, description = self.resolve_providers()

        # face.PROVIDERS читается внутри load_app() при каждом вызове.
        cv_face.PROVIDERS = list(providers)

        self.provider_used = description

        processor = cv_face.FaceProcessor()
        processor.load_model()

        self.processor = processor
        self._matcher = FaceMatcher(threshold=self.threshold)

        self._status(f"Модель загружена ({description})")

    def reload_gallery(self) -> int:
        """Перечитывает эталоны из БД. Возвращает число людей с эталонами.

        Матчер появляется только в load_model(), а этот метод вызывают и до
        запуска камеры (вкладка «Студенты» — после импорта и удаления), поэтому
        без проверки тут летит AttributeError.
        """

        self.gallery = self.db.gallery()
        self.index = names.NameIndex(self.db.students())

        if self._matcher is not None:
            self._matcher.threshold = self.threshold

        return len(self.gallery)

    # ------------------------------------------------------------------ #
    # Управление
    # ------------------------------------------------------------------ #

    def set_recognition(self, enabled: bool) -> None:
        self.recognition_enabled = bool(enabled)
        self.db.set_setting("recognition_enabled", self.recognition_enabled)

        if not self.recognition_enabled:
            with self._lock:
                self._cached = []

        self._status("Распознавание включено" if enabled else "Распознавание выключено")

    def set_threshold(self, value: float) -> None:
        self.threshold = float(value)
        self.db.set_setting("threshold", self.threshold)

        if self._matcher is not None:
            self._matcher.threshold = self.threshold

    def set_auto_mark(self, enabled: bool) -> None:
        self.auto_mark = bool(enabled)
        self.db.set_setting("auto_mark", self.auto_mark)

    def start(self, camera_index: int | None = None) -> bool:
        if self._thread is not None and self._thread.is_alive():
            return True

        try:
            self.load_model()
        except Exception as error:  # noqa: BLE001
            self._status(f"Модель не загрузилась: {error}")
            return False

        self.reload_gallery()

        index = self.camera_index if camera_index is None else int(camera_index)

        camera, backend = open_camera(index)

        if camera is None:
            self._status(f"Камера {index} не открывается")
            return False

        camera.set(cv2.CAP_PROP_FRAME_WIDTH, config.CAMERA_WIDTH)
        camera.set(cv2.CAP_PROP_FRAME_HEIGHT, config.CAMERA_HEIGHT)

        self.camera = camera
        self.camera_index = index
        self.camera_backend = backend
        self.camera_size = None
        self._pending_camera = None
        self.db.set_setting("camera_index", index)

        self._stop.clear()
        self.failed = None
        self._thread = threading.Thread(target=self._loop, name="camera", daemon=True)
        self._thread.start()

        self._status("Камера запущена")
        return True

    def stop(self) -> None:
        self._stop.set()

        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

        if self.camera is not None:
            self.camera.release()
            self.camera = None

        self.camera_backend = None
        self.camera_size = None
        self._pending_camera = None
        self._status("Камера остановлена")

    def set_camera(self, index: int) -> bool:
        """Переключает камеру, не останавливая распознавание.

        Просьба кладётся в поле, а capture пересоздаёт поток камеры: открывать
        устройство из GUI-потока нельзя — на живой камере это секунды, и окно
        застыло бы без ответа. Возвращает False, если камера не открылась,
        при этом старая продолжает работать.
        """

        index = int(index)

        if index == self.camera_index and self.running:
            return True

        if not self.running:
            self.camera_index = index
            self.db.set_setting("camera_index", index)
            return True

        self._pending_camera = index

        return True

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def marked_count(self) -> int:
        """Сколько студентов отмечено автоматикой сегодня в открытом журнале."""

        if self._journal_id is None:
            return 0

        return sum(1 for journal_id, _ in self._marked_today if journal_id == self._journal_id)

    # ------------------------------------------------------------------ #
    # Активный журнал
    # ------------------------------------------------------------------ #

    @property
    def journal_id(self) -> int | None:
        return self._journal_id

    @property
    def journal_title(self) -> str:
        return self._journal_title

    @property
    def journal_group(self) -> str | None:
        return self._journal_group

    def set_journal(self, journal_id: int | None) -> bool:
        """Переключает журнал, в который пишет камера.

        Возвращает False, если журнала нет (например, его удалили), — тогда
        отметки не пишутся вовсе, а не уходят в никуда.
        """

        row = self.db.get_journal(journal_id) if journal_id is not None else None

        self._journal_id = journal_id if row is not None else None
        self._journal_title = Database.journal_title(row) if row is not None else ""
        self._journal_group = row["group_number"] if row is not None else None

        self.db.set_setting("active_journal_id", self._journal_id)

        return self._journal_id is not None

    def reset_daily_marks(self) -> None:
        """Сбрасывает «уже отмеченных сегодня», чтобы можно было отметить заново."""

        self._marked_today.clear()
        self._other_group.clear()
        self._no_journal_warned = False

    def forget_mark(self, student_id: int, day: date) -> None:
        """Журнал снял отметку — убираем студента из «уже отмеченных», иначе
        автоматика больше не поставит ему присутствия в этот день."""

        if day == date.today() and self._journal_id is not None:
            self._marked_today.discard((self._journal_id, student_id))

    def forget_day(self, day: date) -> None:
        if day == date.today() and self._journal_id is not None:
            self._marked_today = {
                key for key in self._marked_today if key[0] != self._journal_id
            }

    def ensure_day_fresh(self) -> None:
        if getattr(self, "_mark_day", None) != date.today():
            self._marked_today.clear()
            self._other_group.clear()
            self._no_journal_warned = False
            self._mark_day = date.today()

    # ------------------------------------------------------------------ #
    # Поток
    # ------------------------------------------------------------------ #

    def _loop(self) -> None:
        previous = time.time()
        self._mark_day = date.today()
        self.write_db = self.db.fork()

        try:
            self._frames_loop(previous)
        except Exception as error:
            # Без этой обработки исключение печаталось только в консоль, а окно
            # продолжало показывать картинку: распознавание мёртво, вид не имеет.
            self.failed = f"{type(error).__name__}: {error}"
            self._status(f"Распознавание остановлено: {self.failed}")
        finally:
            # Поток владеет камерой, поэтому освобождает её сам: иначе после
            # падения Windows считает устройство занятым и индикатор не гаснет.
            camera, self.camera = self.camera, None

            if camera is not None:
                camera.release()

            write_db, self.write_db = self.write_db, None

            if write_db is not None:
                write_db.close()

    def _switch_camera(self) -> None:
        """Пересоздаёт capture на запрошенный индекс. Выполняется в потоке камеры."""

        index, self._pending_camera = self._pending_camera, None
        camera, backend = open_camera(index)

        if camera is None:
            self._status(f"Камера {index} не открылась, осталась {self.camera_index}")
            self.camera_backend = f"ошибка: камера {index} не открылась"
            return

        camera.set(cv2.CAP_PROP_FRAME_WIDTH, config.CAMERA_WIDTH)
        camera.set(cv2.CAP_PROP_FRAME_HEIGHT, config.CAMERA_HEIGHT)

        old, self.camera = self.camera, camera

        if old is not None:
            old.release()

        self.camera_index = index
        self.camera_backend = backend
        self.camera_size = None
        # Пишем через write_db: это соединение потока камеры. self.db создано в
        # GUI-потоке, и SQLite запрещает трогать его из другого — падение здесь
        # убило бы весь поток распознавания.
        (self.write_db or self.db).set_setting("camera_index", index)
        # Лица со старой камеры к новой не относятся: без сброса висели бы
        # подписи человека, который уже вышел из кадра.
        self._reset_tracking()
        self._status(f"Камера {index} ({backend})")

    def _frames_loop(self, previous: float) -> None:
        while not self._stop.is_set():
            started = time.time()

            if self._pending_camera is not None:
                self._switch_camera()

            ok, frame = self.camera.read()

            if self.camera_size is None and ok and frame is not None and frame.size:
                self.camera_size = (frame.shape[1], frame.shape[0])

            if not ok:
                self._status("Камера отдала пустой кадр — останавливаюсь")
                break

            self.ensure_day_fresh()

            detections = self._process(frame)
            self._draw(frame, detections)

            delta = time.time() - previous

            if delta > 0:
                current = 1 / delta
                self._fps = current if self._fps == 0 else self._fps * 0.9 + current * 0.1

            previous = time.time()

            if self.on_frame:
                self.on_frame(FrameResult(frame, detections, self._fps, len(detections)))

            # Держим частоту около 25 к/с, но не крутим CPU вхолостую, если
            # кадр уже обработан быстрее.
            elapsed = time.time() - started

            if elapsed < 0.04:
                self._stop.wait(0.04 - elapsed)

    def _process(self, frame) -> list[Detection]:
        faces = self.processor.detect(frame)
        now = time.time()

        with self._lock:
            if not self.recognition_enabled:
                self._cached = []
                return [
                    Detection(
                        bbox=self._bbox(face),
                        student_id=None,
                        label="распознавание выключено",
                        similarity=-1.0,
                    )
                    for face in faces
                ]

            due = (now - self._last_recognition) >= config.RECOGNITION_INTERVAL

            if due and faces:
                self._cached = self._recognize(frame, faces)
                self._last_recognition = now
            elif not faces:
                self._cached = []

            linked = self._link(faces, self._cached)

        return [
            Detection(
                bbox=self._bbox(face),
                student_id=item["student_id"] if item else None,
                label=item["label"] if item else "…",
                similarity=item["similarity"] if item else -1.0,
                ambiguous=item["ambiguous"] if item else False,
            )
            for face, item in zip(faces, linked)
        ]

    def _recognize(self, frame, faces) -> list[dict]:
        results = []

        ranked = sorted(
            faces,
            key=lambda item: (item.bbox[2] - item.bbox[0]) * (item.bbox[3] - item.bbox[1]),
            reverse=True,
        )

        recognized = set()

        for face in ranked[: config.MAX_RECOGNIZED_FACES]:
            self.processor.recognize(frame, face)
            embedding = self.processor.get_embedding(face)

            student_id, similarity = self._match(embedding)
            ambiguous = False

            if student_id is not None and self.gallery:
                ambiguous = self._ambiguous(embedding, student_id, similarity)

            label = self._label(student_id, similarity, ambiguous)
            results.append(
                {
                    "bbox": self._bbox(face),
                    "student_id": student_id,
                    "label": label,
                    "similarity": similarity,
                    "ambiguous": ambiguous,
                }
            )

            if student_id is not None:
                recognized.add(student_id)

        for face in ranked[config.MAX_RECOGNIZED_FACES :]:
            results.append(
                {
                    "bbox": self._bbox(face),
                    "student_id": None,
                    "label": "…",
                    "similarity": -1.0,
                    "ambiguous": False,
                }
            )

        if self.auto_mark:
            for student_id in recognized:
                self.mark_present(student_id)

        return results

    def _match(self, embedding) -> tuple[int | None, float]:
        if not self.gallery or self._matcher is None:
            return None, -1.0

        best_id, best_score = None, -1.0

        for student_id, references in self.gallery.items():
            for reference in references:
                score = self._matcher.compare(embedding, reference)

                if score > best_score:
                    best_score = score
                    best_id = student_id

        if best_id is None or not self._matcher.is_match(best_score):
            return None, best_score

        return best_id, best_score

    def _ambiguous(self, embedding, student_id: int, score: float) -> bool:
        """Второй человек идёт вплотную к лучшему — имя ненадёжно."""

        runner_up = -1.0

        for other_id, references in self.gallery.items():
            if other_id == student_id:
                continue

            best_other = max(self._matcher.compare(embedding, ref) for ref in references)
            runner_up = max(runner_up, best_other)

        return score - runner_up < 0.10

    def _label(self, student_id: int | None, similarity: float, ambiguous: bool) -> str:
        percent = f"{similarity * 100:.0f}%"

        if student_id is None:
            return f"не опознан {percent}"

        who = self.index.display_name(student_id) if self.index else f"#{student_id}"

        return f"{who} {percent}?" if ambiguous else f"{who} {percent}"

    @staticmethod
    def _bbox(face) -> tuple[int, int, int, int]:
        return tuple(int(value) for value in face.bbox[:4])

    def _reset_tracking(self) -> None:
        """Забывает распознавания прошлого кадра. Кадр с другой камеры к ним
        отношения не имеет: рамки не пересекаются, и подпись человека, который
        уже вышел, висела бы до следующего интервала распознавания."""

        with self._lock:
            self._cached = []

        self._last_recognition = 0.0
        self._fps = 0.0

    def _link(self, faces, cached: list[dict]) -> list[dict | None]:
        """Разносит прошлые результаты по текущим лицам по пересечению рамок."""

        pairs = []

        for face_index, face in enumerate(faces):
            box = self._bbox(face)

            for item_index, item in enumerate(cached):
                if iou(box, item["bbox"]) > 0.1:
                    pairs.append((iou(box, item["bbox"]), face_index, item_index))

        pairs.sort(reverse=True)

        assigned: dict[int, dict] = {}
        used: set[int] = set()

        for _overlap, face_index, item_index in pairs:
            if face_index in assigned or item_index in used:
                continue

            assigned[face_index] = cached[item_index]
            used.add(item_index)

        return [assigned.get(index) for index in range(len(faces))]

    def _draw(self, frame, detections: list[Detection]) -> None:
        """Рисует рамки и подписи. Подписи с кириллицей — через overlay.py."""

        config.add_cv_to_path()

        from overlay import label_face, put_text  # noqa: WPS433

        for detection in detections:
            x1, y1, x2, y2 = detection.bbox

            if detection.student_id is None:
                color = (0, 0, 255) if detection.similarity >= 0 else (0, 200, 255)
            elif detection.ambiguous:
                color = (0, 165, 255)
            else:
                color = (0, 255, 0)

            cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
            label_face(frame, (x1, y1, x2, y2), detection.label, color=color)

        state = "включено" if self.recognition_enabled else "выключено"
        put_text(frame, f"FPS {self._fps:.1f}", (16, 12), size=20, color=(255, 255, 0))
        put_text(
            frame,
            f"Лиц: {len(detections)}   распознавание {state}   порог {self.threshold * 100:.0f}%",
            (16, 44),
            size=20,
            color=(255, 255, 0),
        )

    # ------------------------------------------------------------------ #
    # Отметки
    # ------------------------------------------------------------------ #

    def mark_present(self, student_id: int) -> bool:
        """Пишет «присутствовал/опоздал» в открытый журнал. Повтор — no-op."""

        journal_id = self._journal_id

        if journal_id is None:
            # Отметка без журнала не имеет смысла: непонятно, по какой дисциплине
            # пришёл студент. Молча писать в первый попавшийся — хуже.
            self._warn_no_journal()
            return False

        key = (journal_id, student_id)

        if key in self._marked_today:
            return False

        moment = datetime.now()
        today = moment.date()

        db = self.write_db or self.db

        group = db.student_group(student_id)

        if self._journal_group is not None and names.group_key(group) != names.group_key(
            self._journal_group
        ):
            # Узнавание работает по всей базе, а журнал — только своей группы.
            # Сравнение регистронезависимое: SQLite lower()/NOCASE складывают
            # только ASCII, а номера групп у нас кириллицей.
            self._skip_other_group(student_id, group)
            return False

        existing = db.get_mark(journal_id, student_id, today)

        # Уже отмеченный вручную студент не перезаписывается автоматикой.
        if existing is not None and existing["manual"]:
            self._marked_today.add(key)
            return False

        status = lessons.status_for_arrival(moment)
        arrival = moment.strftime("%H:%M:%S")

        # При повторном появлении время не обновляем — важно именно первое.
        if existing is not None and existing["arrival_time"]:
            arrival = existing["arrival_time"]
            status = existing["status"] if status == config.STATUS_PRESENT else status

        db.mark(journal_id, student_id, today, status, arrival, manual=False)
        self._marked_today.add(key)

        if self.on_event:
            who = self.index.display_name(student_id) if self.index else f"#{student_id}"
            lesson = lessons.current_lesson(moment)
            self.on_event(
                {
                    "journal_id": journal_id,
                    "journal": self._journal_title,
                    "student_id": student_id,
                    "name": who,
                    "status": status,
                    "arrival": arrival,
                    "lesson": lesson.number if lesson else None,
                }
            )

        return True

    def _warn_no_journal(self) -> None:
        if self._no_journal_warned:
            return

        self._no_journal_warned = True
        self._status("Журнал не выбран — отметки не пишутся. Выберите журнал на вкладке «Журнал».")

    def _skip_other_group(self, student_id: int, group: str | None) -> None:
        """Сообщаем об узнавании вне журнала один раз на человека."""

        if student_id in self._other_group:
            return

        self._other_group.add(student_id)

        who = self.index.display_name(student_id) if self.index else f"#{student_id}"
        self._status(
            f"{who} — группа {group or '?'}, а журнал «{self._journal_title}» для "
            f"{self._journal_group or '?'}: отметка не поставлена"
        )

    def _status(self, message: str) -> None:
        if self.on_status:
            self.on_status(message)


def iou(box_a, box_b, min_overlap: float = 0.0) -> float:
    ax1, ay1, ax2, ay2 = box_a
    bx1, by1, bx2, by2 = box_b

    ix1 = max(ax1, bx1)
    iy1 = max(ay1, by1)
    ix2 = min(ax2, bx2)
    iy2 = min(ay2, by2)

    inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)

    if inter == 0:
        return 0.0

    area_a = (ax2 - ax1) * (ay2 - ay1)
    area_b = (bx2 - bx1) * (by2 - by1)

    value = inter / float(area_a + area_b - inter)

    return value if value >= min_overlap else 0.0
