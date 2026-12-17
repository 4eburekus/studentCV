"""Пути, значения по умолчанию и подключение cv_module.

Все данные приложения лежат в папке data/ рядом с кодом: один файл SQLite
плюс папка эталонных фотографий. Это даёт требование «быстрое развертывание» —
перенос папки проекта на другую машину переносит и базу.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

APP_NAME = "Учёт посещаемости"

# Корень проекта — папка, в которой лежат main.py, cv_module и data/.
# Родитель, а не cwd: приложение должно находить свои файлы при запуске из
# любой папки (ярлык, проводник, «python main.py» из cmd).
BASE_DIR = Path(__file__).resolve().parents[1]

DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "attendance.db"
PHOTOS_DIR = DATA_DIR / "photos"
EXPORT_DIR = DATA_DIR / "exports"

# Готовый CV-модуль. Его файлы импортируют друг друга плоскими импортами
# (from face import ...), поэтому в sys.path добавляется сама папка.
CV_DIR = BASE_DIR / "cv_module" / "insightface"

# Порог сходства из замеров cv_module/insightface/compare.py: камера против
# своего эталона даёт 0.64-0.74, против чужих фото не выше 0.17.
DEFAULT_THRESHOLD = 0.40

# Эмбеддинг лица стоит ~60 мс, поэтому он пересчитывается раз в интервал,
# а не на каждом кадре.
RECOGNITION_INTERVAL = 0.4
MAX_RECOGNIZED_FACES = 4

# Требование 8: от 1 до 5 эталонных фото на студента.
MAX_REFERENCES = 5

# Лицо мельче этой рамки не годится в эталоны — эмбеддинг по нему нестабилен.
MIN_FACE_PIXELS = 56

DEFAULT_CAMERA_INDEX = 0

# Размер, который просим у камеры. 720p — компромисс: лицо в кадре остаётся
# крупнее MIN_FACE_PIXELS, а embedding ещё успевает считаться в реальном времени.
CAMERA_WIDTH = 1280
CAMERA_HEIGHT = 720

# Перебор индексов при поиске камер. Windows нумерует устройства подряд, поэтому
# после двух пустых индексов смысла продолжать нет — а каждое промахнувшееся
# открытие стоит доли секунды.
CAMERA_SCAN_LIMIT = 10
CAMERA_SCAN_GAP = 2

# Как часто разрешён автоматический поиск камер (сек). Кнопка «Обновить» работает
# в обход задержки.
CAMERA_SCAN_COOLDOWN = 20.0

# Провайдеры onnxruntime по убыванию желательности. face.py читает PROVIDERS
# в момент вызова load_app(), поэтому приложение может выбрать режим, не
# редактируя cv_module.
GPU_PROVIDERS = ("CUDAExecutionProvider", "DmlExecutionProvider")
CPU_PROVIDER = "CPUExecutionProvider"

# Расписание пар по умолчанию — из README.md («Шаблонное расписание времени пар»).
DEFAULT_LESSONS: tuple[tuple[int, str, str], ...] = (
    (1, "08:30", "10:00"),
    (2, "10:10", "11:40"),
    (3, "11:50", "13:20"),
    (4, "14:00", "15:30"),
    (5, "15:40", "17:10"),
    (6, "17:20", "18:50"),
    (7, "19:00", "20:30"),
)

STATUS_PRESENT = "present"
STATUS_LATE = "late"
STATUS_ABSENT = "absent"

STATUS_LABELS = {
    STATUS_PRESENT: "+",
    STATUS_LATE: "О",
    STATUS_ABSENT: "-",
}

STATUS_NAMES = {
    STATUS_PRESENT: "Присутствовал",
    STATUS_LATE: "Опоздал",
    STATUS_ABSENT: "Отсутствовал",
}

# Даты столбцов журнала и порядок статусов при ручной правке.
STATUS_ORDER = (STATUS_PRESENT, STATUS_LATE, STATUS_ABSENT)

# Подсветка ячеек журнала и ленты распознаваний.
COLORS = {
    STATUS_PRESENT: "#dff6df",
    STATUS_LATE: "#fff3cd",
    STATUS_ABSENT: "#fadede",
}

IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".bmp", ".webp")


@dataclass(frozen=True)
class Lesson:
    number: int
    start: str
    end: str

    @property
    def title(self) -> str:
        return f"{self.number} пара {self.start}-{self.end}"


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    PHOTOS_DIR.mkdir(parents=True, exist_ok=True)
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)


def add_cv_to_path() -> None:
    """Делает модули cv_module/insightface импортируемыми по плоским именам."""

    path = str(CV_DIR)

    if path not in sys.path:
        sys.path.insert(0, path)
