"""Живая веб-камера. Прогоняется только по явному запросу.

По умолчанию пропускается: тест требует человека перед камерой и не может быть
частью обычного набора — иначе каждый прогон ждал бы 15 секунд или падал из-за
освещения.

Запуск:  pytest tests/test_live_camera.py --live-camera
"""

import time
from datetime import date

import pytest

from attendance_app import config

pytestmark = pytest.mark.camera

SECONDS = 12


@pytest.fixture(autouse=True)
def require_live(request):
    if not request.config.getoption("--live-camera"):
        pytest.skip("живая камера не запрошена (добавь --live-camera)")


def open_camera():
    import cv2

    camera = cv2.VideoCapture(config.DEFAULT_CAMERA_INDEX)

    if not camera.isOpened():
        camera.release()
        return None

    return camera


def cv2_const(name: str) -> int:
    import cv2

    return getattr(cv2, name)


def test_camera_captures_frames():
    """Камера отдаёт кадры нужного размера — то, что не проверить двойником."""

    camera = open_camera()

    if camera is None:
        pytest.skip("камера недоступна (занята приложением или её нет)")

    try:
        camera.set(cv2_const("CAP_PROP_FRAME_WIDTH"), 1280)
        camera.set(cv2_const("CAP_PROP_FRAME_HEIGHT"), 720)

        ok, frame = camera.read()
        assert ok, "первый кадр не получен"
        assert frame.shape[0] > 100 and frame.shape[1] > 100, frame.shape
    finally:
        camera.release()


def cv2_const(name: str) -> int:
    import cv2

    return getattr(cv2, name)


def test_cameras_are_discovered_and_switchable(db, isolated_paths):
    """Список камер и переключение на ходу — то, что двойником не проверить.

    Индексы Windows выдаёт подряд, но какие из них реально открываются, узнаётся
    только пробным открытием конкретного железа.
    """

    from attendance_app import cv_service
    from attendance_app.cv_service import RecognitionService

    found = cv_service.find_cameras()

    if len(found) < 2:
        pytest.skip(f"нужны две камеры, найдено {len(found)} (возможно, одну держит приложение)")

    first, second = found[0].index, found[1].index

    service = RecognitionService(db)
    frames: list = []
    service.on_frame = frames.append

    try:
        assert service.start(first), service.failed

        # start() только поднимает поток: первый кадр приходит через секунду-другую.
        deadline = time.time() + 15

        while not frames and time.time() < deadline:
            time.sleep(0.2)

        assert service.running and frames, "поток кадров не идёт"
        assert service.camera_size, "размер кадра не определён из живого кадра"

        before = len(frames)
        service.set_camera(second)
        deadline = time.time() + 15

        while service.camera_index != second and time.time() < deadline:
            time.sleep(0.2)

        assert service.camera_index == second, "выбранная камера не применилась"
        assert service.running and service.failed is None, f"поток умер: {service.failed}"
        assert len(frames) > before, "после переключения кадры не идут"

        # Занятая нашим же приложением камера не должна лезть в перебор: иначе она
        # на время опроса пропала бы из списка как «недоступная».
        rescan = cv_service.find_cameras(skip=service.camera_index)
        assert service.camera_index not in [camera.index for camera in rescan]
    finally:
        service.stop()

    assert service.camera is None and service.camera_backend is None


def test_recognition_marks_real_face(db, seeded, face_processor, isolated_paths, lessons_clean, test_photos):
    """Полный путь с настоящей камерой: кадр -> узнавание -> отметка в журнале.

    Эталон берётся из test_photos/, так что проверять нужно именно его владельца.
    Если лицо не найдено или не опознано — skip, а не fail: освещение, ракурс и
    отсутствие человека перед камерой не относятся к качеству кода.
    """

    from attendance_app.cv_service import RecognitionService, ReferenceLoader

    if not test_photos:
        pytest.skip("нет test_photos/ для эталона")

    ivan = seeded["ids"]["Иванов Иван Иванович"]
    (isolated_paths["photos"] / "Иванов Иван Иванович.jpg").write_bytes(test_photos[0].read_bytes())

    service = RecognitionService(db)
    service.processor = face_processor
    ReferenceLoader(db, face_processor, isolated_paths["photos"]).scan()
    service.reload_gallery()
    service.set_journal(seeded["journal_id"])
    service.set_auto_mark(True)

    camera = open_camera()

    if camera is None:
        pytest.skip("камера недоступна")

    best = None
    deadline = time.time() + SECONDS

    try:
        while time.time() < deadline:
            ok, frame = camera.read()

            if not ok:
                continue

            detections = service._process(frame)

            for detection in detections:
                if detection.student_id is not None:
                    best = detection
                    break

            if best is not None:
                break
    finally:
        camera.release()

    if best is None:
        pytest.skip("лицо не опознано за отведённое время (нужен человек перед камерой)")

    assert best.similarity >= config.DEFAULT_THRESHOLD, best
    assert best.student_id == ivan, f"опознан как {best.student_id}, ожидался Иванов"

    cell = db.get_mark(seeded["journal_id"], ivan, date.today())
    assert cell is not None and cell["arrival_time"], "отметка не попала в журнал"
