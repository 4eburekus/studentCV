
import os

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont


# cv2.putText рисует только латиницу: имена файлов вроде "Пиджак.png" он
# превращает в нечитаемые квадраты, поэтому подпись рисуем через PIL.
#
# Полный PIL-оверлей кадра 1280x720 стоит ~8 мс и съедает треть FPS, поэтому
# каждая подпись растеризуется только в своей небольшой области кадра (~2 мс).

FONT_CANDIDATES = (
    "arial.ttf",
    "tahoma.ttf",
    "segoeui.ttf",
    "lucon.ttf",
)

FONTS_DIR = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")

_font_cache = {}
_font_path = None


def _resolve_font_path():
    global _font_path

    if _font_path is not None:
        return _font_path

    for name in FONT_CANDIDATES:
        candidate = os.path.join(FONTS_DIR, name)

        if os.path.isfile(candidate):
            _font_path = candidate
            return _font_path

    raise RuntimeError(f"Не найден шрифт для кириллицы в {FONTS_DIR}")


def get_font(size):
    path = _resolve_font_path()
    key = (path, size)

    if key not in _font_cache:
        _font_cache[key] = ImageFont.truetype(path, size)

    return _font_cache[key]


def measure_text(text, size=22):
    """Размер плашки с подписью — нужен, чтобы ставить её над рамкой лица."""

    font = get_font(size)
    ascent, descent = font.getmetrics()
    padding = max(2, size // 8)

    width = int(font.getlength(text)) + padding * 2
    height = ascent + descent + padding * 2

    return width, height


def put_text(
    frame,
    text,
    top_left,
    size=22,
    color=(255, 255, 255),
    background=(0, 0, 0),
):
    """
    Рисует строку с кириллицей поверх кадра.

    Координаты и цвета — в привычном для OpenCV виде (BGR, начало в левом
    верхнем углу). Кадр меняется на месте, возвращать его не обязательно, но
    он возвращается для удобства цепочки вызовов.
    """

    if not text:
        return frame

    font = get_font(size)
    padding = max(2, size // 8)

    box_width, box_height = measure_text(text, size)

    left = int(top_left[0])
    top = int(top_left[1])

    frame_height, frame_width = frame.shape[:2]

    left = max(0, min(left, frame_width - 1))
    top = max(0, min(top, frame_height - 1))

    right = min(left + box_width, frame_width)
    bottom = min(top + box_height, frame_height)

    region = frame[top:bottom, left:right]

    if region.size == 0:
        return frame

    image = Image.new(
        "RGB",
        (right - left, bottom - top),
        tuple(int(c) for c in reversed(background)),
    )

    draw = ImageDraw.Draw(image)
    draw.text(
        (padding, padding),
        text,
        font=font,
        fill=tuple(int(c) for c in reversed(color)),
    )

    frame[top:bottom, left:right] = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR)

    return frame


def label_face(frame, bbox, text, color=(0, 255, 0), size=22):
    """
    Плашка с подписью над рамкой лица. Если сверху места нет — под рамку.
    """

    x1, y1, x2, y2 = (int(v) for v in bbox[:4])

    box_width, box_height = measure_text(text, size)
    frame_height = frame.shape[0]

    top = y1 - box_height - 4

    if top < 0:
        top = min(y2 + 4, frame_height - box_height - 1)

    put_text(
        frame,
        text,
        (x1, top),
        size=size,
        color=(255, 255, 255),
        background=tuple(int(c * 0.35) for c in color),
    )

    return frame
