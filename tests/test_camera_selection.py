"""Поиск камер и переключение между ними.

Раньше список на вкладке «Камера» был захардкожен четырьмя пунктами «№0…№3» и не
имел обработчика: выбор в нём ни на что не влиял, а переключение читало только
соседний спинбокс. Здесь проверяется, что список строится по реальным устройствам
и что выбор в нём доходит до сервиса.

Живое железо ни в одном тесте не открывается: перебор индексов подменён.
"""

import numpy as np
import pytest

from attendance_app import config, cv_service
from attendance_app.cv_service import CameraInfo, RecognitionService


# --------------------------------------------------------------------------- #
# Перебор индексов
# --------------------------------------------------------------------------- #


@pytest.fixture
def fake_probe(monkeypatch):
    """Подменяет пробное открытие: camera_index -> ('busy'|'dead'|'ok', size)."""

    def install(devices):
        opened = []

        def probe(index):
            opened.append(index)
            kind = devices.get(index, "dead")

            if kind == "dead":
                return None

            if kind == "busy":
                return None

            return CameraInfo(index, 1280, 720)

        monkeypatch.setattr(cv_service, "probe_camera", probe)

        return opened

    return install


def test_find_cameras_returns_only_openable_devices(fake_probe):
    fake_probe({0: "ok", 1: "ok", 4: "ok"})

    found = cv_service.find_cameras(limit=8, gap=2)

    assert [camera.index for camera in found] == [0, 1]


def test_find_cameras_skips_busy_index_without_dropping_it(fake_probe):
    """Занятое нами устройство при опросе не откроется — трогать его нельзя.

    Иначе активная камера исчезла бы из списка на время поиска.
    """

    opened = fake_probe({0: "busy", 1: "ok"})

    found = cv_service.find_cameras(limit=6, gap=2, skip=0)

    assert 0 not in opened, "занятая камера проверялась открытием"
    assert [camera.index for camera in found] == [1]


def test_find_cameras_stops_after_gap_misses(fake_probe):
    opened = fake_probe({0: "ok"})

    cv_service.find_cameras(limit=50, gap=2)

    # 0 найден, 1 и 2 промах -> стоп. Без этого лимита каждый промах стоит времени.
    assert max(opened) <= 2


def test_camera_title_shows_size(fake_probe):
    assert CameraInfo(1, 1280, 720).title == "#1 · 1280×720"
    assert CameraInfo(1, None, None).title == "#1 (работает)"


# --------------------------------------------------------------------------- #
# Сервис: переключение
# --------------------------------------------------------------------------- #


class FakeCamera:
    def __init__(self, tag="a"):
        self.tag = tag
        self.released = False

    def set(self, *args):
        return True

    def read(self):
        return True, np.zeros((240, 320, 3), dtype=np.uint8)

    def release(self):
        self.released = True


class AliveThread:
    """Заменяет поток камеры: running держится на _thread.is_alive()."""

    def is_alive(self):
        return True

    def join(self, timeout=None):
        return None


@pytest.fixture
def running_service(db):
    """Сервис, притворяющийся запущенным, без настоящего железа и потока."""

    service = RecognitionService(db)
    service.camera = FakeCamera()
    service._thread = AliveThread()

    return service


def test_set_camera_while_stopped_only_remembers(db, monkeypatch):
    service = RecognitionService(db)

    assert service.set_camera(2) is True
    assert service.camera_index == 2
    assert int(db.get_setting("camera_index")) == 2


def test_set_camera_while_running_defers_to_worker_thread(running_service):
    """Открывать камеру в GUI-потоке нельзя: окно замерло бы на секунды."""

    running_service._pending_camera = None

    assert running_service.set_camera(1) is True
    assert running_service._pending_camera == 1
    assert running_service.camera_index == 0, "смена индекса — дело потока камеры"


def test_switch_camera_releases_old_device(db, monkeypatch):
    service = RecognitionService(db)
    old = FakeCamera("old")
    service.camera = old
    service.camera_index = 0
    service._cached = [{"student_id": 1}]
    service._pending_camera = 1

    monkeypatch.setattr(cv_service, "open_camera", lambda index: (FakeCamera("new"), "DirectShow"))

    service._switch_camera()

    assert old.released
    assert service.camera_index == 1
    assert service.camera_backend == "DirectShow"
    assert service._cached == [], "распознавания со старой камеры должны быть сброшены"
    assert int(db.get_setting("camera_index")) == 1


def test_switch_writes_through_thread_local_connection(db, monkeypatch):
    """Настройку пишет соединение потока камеры, а не GUI-потока.

    SQLite запрещает трогать connection из чужого потока, и запись через self.db
    роняла весь поток распознавания — именно так это и обнаружилось на живом железе.
    """

    class SpyDb:
        def __init__(self):
            self.written = {}

        def set_setting(self, key, value):
            self.written[key] = value

    service = RecognitionService(db)
    service.camera = FakeCamera()
    service.camera_index = 0
    service._pending_camera = 2
    write_db = service.write_db = SpyDb()

    monkeypatch.setattr(cv_service, "open_camera", lambda index: (FakeCamera(), "MSMF"))

    service._switch_camera()

    assert write_db.written["camera_index"] == 2
    assert db.get_setting("camera_index") is None, "GUI-соединение трогать нельзя"


def test_failed_switch_keeps_working_camera(db, monkeypatch):
    service = RecognitionService(db)
    working = FakeCamera()
    service.camera = working
    service.camera_index = 0
    service._pending_camera = 3

    monkeypatch.setattr(cv_service, "open_camera", lambda index: (None, None))

    statuses = []
    service.on_status = statuses.append

    service._switch_camera()

    assert service.camera is working
    assert not working.released
    assert service.camera_index == 0
    assert any("не открылась" in text for text in statuses)


# --------------------------------------------------------------------------- #
# Вкладка: список камер
# --------------------------------------------------------------------------- #


def test_camera_box_lists_found_devices(window, qapp):
    tab = window.camera
    tab._found_cameras = [CameraInfo(0, 1280, 720), CameraInfo(1, 640, 480)]
    tab._fill_cameras()
    qapp.processEvents()

    assert [tab.camera_box.itemData(i) for i in range(tab.camera_box.count())] == [0, 1]
    assert tab.camera_box.currentText() == "#0 · 1280×720"


def test_camera_box_keeps_current_camera_when_scan_missed_it(window, qapp):
    """Камера может не открыться при опросе, если её держит другое приложение."""

    tab = window.camera
    tab.service.camera = FakeCamera()
    tab.service._thread = AliveThread()
    tab.service.camera_index = 1
    tab._found_cameras = [CameraInfo(0, 1280, 720)]
    tab._fill_cameras()
    qapp.processEvents()

    assert tab.camera_box.currentData() == 1


def test_camera_box_offers_retry_when_nothing_found(window, qapp):
    tab = window.camera
    tab._found_cameras = []
    tab._fill_cameras()
    qapp.processEvents()

    assert "не найдены" in tab.camera_box.itemText(0)
    assert tab.camera_box.itemData(0) is None


def test_choosing_camera_switches_service(window, qapp, monkeypatch):
    tab = window.camera
    tab._found_cameras = [CameraInfo(0, 1280, 720), CameraInfo(1, 1280, 720)]
    tab._fill_cameras()
    qapp.processEvents()

    tab.camera_box.setCurrentIndex(1)
    tab.camera_box.activated.emit(1)
    qapp.processEvents()

    assert tab.service.camera_index == 1
    assert int(tab.db.get_setting("camera_index")) == 1


def test_start_uses_selected_camera(window, qapp, monkeypatch):
    """Главный симптом: выбор в списке должен доходить до запуска."""

    tab = window.camera
    tab._found_cameras = [CameraInfo(0, 1280, 720), CameraInfo(1, 1280, 720)]
    tab._fill_cameras()
    tab.camera_box.setCurrentIndex(1)
    qapp.processEvents()

    started = []
    monkeypatch.setattr(tab.service, "start", lambda index: started.append(index) or True)
    monkeypatch.setattr(tab.service, "camera_backend", "DirectShow", raising=False)

    tab._on_start()
    qapp.processEvents()

    assert started == [1]


def test_drain_scan_merges_busy_camera(window, qapp):
    tab = window.camera
    tab.service.camera = FakeCamera()
    tab.service._thread = AliveThread()
    tab.service.camera_index = 1
    tab._scan_results.append(([CameraInfo(0, 1280, 720)], 1))
    tab._drain_scan()
    qapp.processEvents()

    assert [camera.index for camera in tab._found_cameras] == [0, 1]
    assert tab.camera_box.currentData() == 1
    assert tab.scan_button.isEnabled()


def test_scan_is_skipped_while_one_is_running(window, monkeypatch):
    tab = window.camera
    started = []

    class OnlyOneThread:
        def __init__(self, *args, **kwargs):
            pass

        def start(self):
            started.append(True)

    monkeypatch.setattr(cv_service, "find_cameras", lambda **kwargs: [])
    monkeypatch.setattr("attendance_app.ui.camera_tab.threading.Thread", OnlyOneThread)

    tab._scan_cameras(manual=True)
    tab._scan_cameras(manual=True)

    assert len(started) == 1
