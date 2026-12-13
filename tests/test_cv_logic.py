"""Логика распознавания: матчинг, связывание лиц между кадрами, отметки, эталоны.

Модель InsightFace здесь не загружается: processor и matcher подменены
двойниками из conftest. Проверяется алгоритм приложения, а не качество SCRFD.
"""

from datetime import date

import numpy as np
import pytest

from attendance_app import config
from doubles import FakeFace, SizedFaceProcessor


# --------------------------------------------------------------------------- #
# Матчинг
# --------------------------------------------------------------------------- #


def test_match_finds_own_reference(service, gallery):
    student_id, score = service._match(gallery["ivan_ref"])

    assert student_id == gallery["ivan"]
    assert score > 0.99


def test_match_distinguishes_people(service, gallery):
    assert service._match(gallery["petr_ref"])[0] == gallery["petr"]
    assert service._match(gallery["ivan_ref"])[0] == gallery["ivan"]


def test_match_rejects_noise(service, gallery):
    student_id, score = service._match(gallery["noise"])

    assert student_id is None, f"шум опознан как {student_id} ({score:+.3f})"


def test_match_without_gallery(service, db):
    service.gallery = {}

    assert service._match(np.ones(512, dtype=np.float32)) == (None, -1.0)


def test_threshold_decides_match(service, gallery):
    """Порог — единственное, что отделяет «похоже» от «совпало»."""

    mixed = (gallery["ivan_ref"] + gallery["petr_ref"]) / np.sqrt(2)
    service.set_threshold(0.1)
    weak_id, weak_score = service._match(mixed)
    assert weak_id is not None and weak_score < 0.9

    service.set_threshold(0.95)
    assert service._match(mixed)[0] is None


def test_ambiguous_flags_close_second_match(service, db, seeded):
    """Если второй кандидат идёт вплотную, имя считать ненадёжным."""

    ivan = seeded["ids"]["Иванов Иван Иванович"]
    petr = seeded["ids"]["Петров Пётр Петрович"]

    base = np.zeros(512, dtype=np.float32)
    base[0] = 1.0
    near = np.zeros(512, dtype=np.float32)
    near[0] = 0.95
    near[1] = np.sqrt(1 - 0.95**2)

    db.add_reference(ivan, "a.jpg", base, 120)
    db.add_reference(petr, "b.jpg", near, 120)
    service.reload_gallery()

    # Порог неоднозначности — 0.10, сравнение строгое: 0.95 даёт разрыв 0.05,
    # а ровно 0.90 упёрся бы в границу и зависел бы от float-округления.
    assert service._ambiguous(base, ivan, 1.0) is True


def test_not_ambiguous_when_second_is_far(service, gallery):
    assert service._ambiguous(gallery["ivan_ref"], gallery["ivan"], 1.0) is False


# --------------------------------------------------------------------------- #
# Подписи
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "student_id, similarity, ambiguous, expect",
    [
        (None, 0.12, False, "не опознан 12%"),
        (1, 0.72, False, "72%"),
        (1, 0.55, True, "55%?"),
    ],
)
def test_label_formats(service, gallery, student_id, similarity, ambiguous, expect):
    label = service._label(student_id if student_id is None else gallery["ivan"], similarity, ambiguous)

    if student_id is None:
        assert label == expect
    else:
        assert label.endswith(expect)


def test_label_uses_full_name(service, gallery):
    assert "Иванов" in service._label(gallery["ivan"], 0.7, False)


# --------------------------------------------------------------------------- #
# Связывание лиц между кадрами
# --------------------------------------------------------------------------- #


class Box:
    def __init__(self, bbox):
        self.bbox = np.array(bbox, dtype=float)


@pytest.fixture
def loader(db, service, isolated_paths):
    from attendance_app.cv_service import ReferenceLoader

    def build(processor, folder=None):
        return ReferenceLoader(db, processor, folder or isolated_paths["photos"])

    return build


def cached(bbox, student_id):
    return {"bbox": bbox, "student_id": student_id, "label": "x", "similarity": 0.6, "ambiguous": False}


def test_link_keeps_results_when_faces_move(service):
    """Лицо сместилось между кадрами — подпись обязана остаться на нём."""

    faces = [Box([0, 0, 50, 50]), Box([200, 200, 260, 260])]
    cached_items = [cached((201, 202, 259, 258), 5), cached((1, 2, 49, 48), 4)]

    linked = service._link(faces, cached_items)

    assert [item["student_id"] for item in linked] == [4, 5]


def test_link_leaves_new_face_unassigned(service):
    faces = [Box([0, 0, 50, 50]), Box([400, 400, 450, 450])]

    linked = service._link(faces, [cached((1, 2, 49, 48), 4)])

    assert linked[0]["student_id"] == 4
    assert linked[1] is None


def test_link_does_not_reuse_one_result_twice(service):
    faces = [Box([0, 0, 50, 50]), Box([5, 5, 55, 55])]

    linked = service._link(faces, [cached((0, 0, 50, 50), 4)])

    assigned = [item for item in linked if item is not None]
    assert len(assigned) == 1


@pytest.mark.parametrize(
    "box_a, box_b, expected",
    [
        ((0, 0, 10, 10), (0, 0, 10, 10), 1.0),
        ((0, 0, 10, 10), (50, 50, 60, 60), 0.0),
        ((0, 0, 10, 10), (5, 0, 15, 10), 1 / 3),
    ],
)
def test_iou(box_a, box_b, expected):
    from attendance_app.cv_service import iou

    assert iou(box_a, box_b) == pytest.approx(expected)


# --------------------------------------------------------------------------- #
# Отметки в журнал
# --------------------------------------------------------------------------- #


def test_mark_without_journal_writes_nothing(service, db, seeded):
    messages = []
    service.on_status = messages.append
    service.set_journal(None)

    assert service.mark_present(seeded["ids"]["Иванов Иван Иванович"]) is False
    assert db.record_count() == len(seeded["days"]) * 3  # только то, что создал seeded
    assert any("не выбран" in text for text in messages)


def test_mark_without_journal_warns_once(service, seeded):
    messages = []
    service.on_status = messages.append

    service.mark_present(seeded["ids"]["Иванов Иван Иванович"])
    service.mark_present(seeded["ids"]["Петров Пётр Петрович"])

    assert sum("не выбран" in text for text in messages) == 1


def test_mark_writes_arrival_time(service, db, seeded):
    service.set_journal(seeded["journal_id"])
    ivan = seeded["ids"]["Иванов Иван Иванович"]

    assert service.mark_present(ivan) is True

    cell = db.get_mark(seeded["journal_id"], ivan, date.today())
    assert cell is not None and cell["arrival_time"]
    assert cell["manual"] == 0


def test_mark_is_deduplicated(service, db, seeded):
    service.set_journal(seeded["journal_id"])
    ivan = seeded["ids"]["Иванов Иван Иванович"]

    assert service.mark_present(ivan) is True
    assert service.mark_present(ivan) is False


def test_mark_is_independent_per_journal(service, db, seeded):
    """Один студент отмечается отдельно в каждом журнале своей группы."""

    ivan = seeded["ids"]["Иванов Иван Иванович"]

    service.set_journal(seeded["journal_id"])
    assert service.mark_present(ivan) is True

    service.set_journal(seeded["other_journal_id"])
    service._marked_today.clear()
    assert service.mark_present(ivan) is True

    assert db.get_mark(seeded["journal_id"], ivan, date.today()) is not None
    assert db.get_mark(seeded["other_journal_id"], ivan, date.today()) is not None


def test_manual_mark_is_not_overwritten(service, db, seeded):
    service.set_journal(seeded["journal_id"])
    ivan = seeded["ids"]["Иванов Иван Иванович"]
    today = date.today()

    db.mark(seeded["journal_id"], ivan, today, config.STATUS_ABSENT, None, manual=True)
    service._marked_today.clear()

    assert service.mark_present(ivan) is False
    assert db.get_mark(seeded["journal_id"], ivan, today)["status"] == config.STATUS_ABSENT


def test_first_arrival_time_is_kept(service, db, seeded):
    """Повное появление не сдвигает время прихода — важно первое."""

    service.set_journal(seeded["journal_id"])
    ivan = seeded["ids"]["Иванов Иван Иванович"]
    today = date.today()

    db.mark(seeded["journal_id"], ivan, today, config.STATUS_PRESENT, "08:29:00")
    service._marked_today.clear()
    service.mark_present(ivan)

    assert db.get_mark(seeded["journal_id"], ivan, today)["arrival_time"] == "08:29:00"


def test_forget_mark_touches_only_own_journal(service, db, seeded):
    service.set_journal(seeded["journal_id"])
    ivan = seeded["ids"]["Иванов Иван Иванович"]
    today = date.today()

    service._marked_today = {(seeded["journal_id"], ivan), (seeded["other_journal_id"], ivan)}
    service.forget_mark(ivan, today)

    assert (seeded["journal_id"], ivan) not in service._marked_today
    assert (seeded["other_journal_id"], ivan) in service._marked_today


def test_forget_day_touches_only_own_journal(service, seeded):
    service.set_journal(seeded["journal_id"])
    today = date.today()

    service._marked_today = {(seeded["journal_id"], 1), (seeded["other_journal_id"], 2)}
    service.forget_day(today)

    assert service._marked_today == {(seeded["other_journal_id"], 2)}


def test_student_of_other_group_is_skipped(service, db, seeded):
    service.set_journal(seeded["journal_id"])
    outsider = db.add_student("Чужаков Чучело", "ДР-99")
    messages = []
    service.on_status = messages.append

    assert service.mark_present(outsider) is False
    assert db.get_mark(seeded["journal_id"], outsider, date.today()) is None
    assert any("отметка не поставлена" in text for text in messages)


def test_other_group_message_once_per_student(service, db, seeded):
    service.set_journal(seeded["journal_id"])
    outsider = db.add_student("Чужаков Чучело", "ДР-99")
    messages = []
    service.on_status = messages.append

    service.mark_present(outsider)
    service.mark_present(outsider)

    assert sum("отметка не поставлена" in text for text in messages) == 1


def test_group_case_mismatch_still_marks(service, db, seeded):
    """SQLite не сворачивает кириллицу в lower()/NOCASE — сравнение в Python."""

    ivan = seeded["ids"]["Иванов Иван Иванович"]
    lowercase_journal = db.add_journal("История", "  ис-21  ")
    service.set_journal(lowercase_journal)

    assert db.get_journal(lowercase_journal)["group_number"] == "ИС-21"
    assert service.mark_present(ivan) is True
    assert db.get_mark(lowercase_journal, ivan, date.today()) is not None


def test_marked_count_only_open_journal(service, db, seeded):
    ivan = seeded["ids"]["Иванов Иван Иванович"]
    service._marked_today.clear()

    service.set_journal(seeded["journal_id"])
    service.mark_present(ivan)
    assert service.marked_count == 1

    service.set_journal(seeded["other_journal_id"])
    assert service.marked_count == 0


def test_event_reports_journal(service, db, seeded):
    events = []
    service.on_event = events.append
    service.set_journal(seeded["journal_id"])

    service.mark_present(seeded["ids"]["Иванов Иван Иванович"])

    assert events[0]["journal_id"] == seeded["journal_id"]
    assert "Математический анализ" in events[0]["journal"]
    assert events[0]["name"] == "Иванов Иван Иванович"


def test_set_journal_rejects_missing(db, service):
    assert service.set_journal(999999) is False
    assert service.journal_id is None


def test_set_journal_persists(service, db, seeded):
    service.set_journal(seeded["journal_id"])

    assert db.get_setting("active_journal_id") == seeded["journal_id"]


# --------------------------------------------------------------------------- #
# Включение/выключение распознавания
# --------------------------------------------------------------------------- #


def test_recognition_off_shows_faces_without_names(service, gallery, seeded):
    service.processor.faces = [FakeFace([10, 10, 120, 130], gallery["ivan_ref"])]
    service.set_recognition(False)

    detections = service._process(np.zeros((240, 320, 3), dtype=np.uint8))

    assert len(detections) == 1
    assert detections[0].student_id is None
    assert detections[0].similarity < 0
    assert detections[0].label == "распознавание выключено"


def test_recognition_off_is_persisted(service, db):
    service.set_recognition(False)

    assert db.get_setting("recognition_enabled") is False


def test_recognition_on_back_after_off(service, gallery, seeded):
    service.set_journal(seeded["journal_id"])
    service.processor.faces = [FakeFace([10, 10, 120, 130], gallery["ivan_ref"])]

    service.set_recognition(False)
    service._last_recognition = 0.0
    service.set_recognition(True)
    service._last_recognition = 0.0

    detections = service._process(np.zeros((240, 320, 3), dtype=np.uint8))

    assert detections[0].student_id == gallery["ivan"]


def test_auto_mark_off_does_not_write(service, db, gallery, seeded):
    service.set_journal(seeded["journal_id"])
    service.set_auto_mark(False)
    service.processor.faces = [FakeFace([10, 10, 120, 130], gallery["ivan_ref"])]
    service._last_recognition = 0.0

    detections = service._process(np.zeros((240, 320, 3), dtype=np.uint8))

    assert detections[0].student_id == gallery["ivan"]
    assert db.get_mark(seeded["journal_id"], gallery["ivan"], date.today()) is None


def test_auto_mark_on_writes(service, db, gallery, seeded):
    service.set_journal(seeded["journal_id"])
    service.set_auto_mark(True)
    service.processor.faces = [FakeFace([10, 10, 120, 130], gallery["ivan_ref"])]
    service._last_recognition = 0.0

    service._process(np.zeros((240, 320, 3), dtype=np.uint8))

    assert db.get_mark(seeded["journal_id"], gallery["ivan"], date.today()) is not None


def test_recognition_interval_throttles(service, gallery, seeded):
    """Дорогой recognize выполняется не чаще RECOGNITION_INTERVAL."""

    service.set_journal(seeded["journal_id"])
    service.processor.faces = [FakeFace([10, 10, 120, 130], gallery["ivan_ref"])]
    service._last_recognition = 0.0

    service._process(np.zeros((240, 320, 3), dtype=np.uint8))
    first = service.processor.recognized

    service._process(np.zeros((240, 320, 3), dtype=np.uint8))
    assert service.processor.recognized == first, "эмбеддинг пересчитан чаще интервала"


def test_limited_faces_recognized(service, gallery, seeded):
    """Распознаются только первые MAX_RECOGNIZED_FACES, остальные — без имени."""

    service.set_journal(seeded["journal_id"])
    service.set_auto_mark(False)
    service.processor.faces = [
        FakeFace([10 * index, 10, 10 * index + 90, 100], gallery["ivan_ref"])
        for index in range(config.MAX_RECOGNIZED_FACES + 2)
    ]
    service._last_recognition = 0.0

    detections = service._process(np.zeros((240, 640, 3), dtype=np.uint8))

    assert len(detections) == config.MAX_RECOGNIZED_FACES + 2
    assert service.processor.recognized == config.MAX_RECOGNIZED_FACES


# --------------------------------------------------------------------------- #
# Настройки
# --------------------------------------------------------------------------- #


def test_reload_gallery_without_matcher(db, seeded, lessons_clean):
    """Перечитать эталоны можно до загрузки модели.

    Вкладка «Студенты» зовёт reload_gallery() после импорта, переименования и
    удаления студента — то есть когда камера ещё не запускалась и _matcher равен
    None. Без проверки там летит AttributeError, и импорт не показывает отчёт.
    """

    from attendance_app.cv_service import RecognitionService

    service = RecognitionService(db)
    assert service._matcher is None

    count = service.reload_gallery()

    assert count == 0  # эталонов в фикстуре нет
    assert service.index is not None, "индекс ФИО не построен"
    assert service._matcher is None


def test_reload_gallery_fills_name_index(service, db, seeded):
    """Индекс имён строится независимо от галереи: подписи берутся из него."""

    count = service.reload_gallery()

    assert count == 0, "в фикстуре seeded эталонов быть не должно"
    name = service.index.display_name(seeded["ids"]["Иванов Иван Иванович"])
    assert name == "Иванов Иван Иванович"


def test_threshold_persisted_and_applied(service, db):
    service.set_threshold(0.55)

    assert db.get_setting("threshold") == pytest.approx(0.55)
    assert service._matcher.threshold == pytest.approx(0.55)


@pytest.mark.parametrize(
    "mode, expect_cpu_only",
    [("cpu", True), ("gpu", True), ("auto", True)],
)
def test_resolve_providers_without_gpu(service, mode, expect_cpu_only):
    """Без GPU-провайдера приложение честно говорит «CPU», а не молчит."""

    monkey_available = service.available_providers
    service.available_providers = lambda: [config.CPU_PROVIDER]

    providers, description = service.resolve_providers(mode)

    if mode == "cpu":
        assert providers == [config.CPU_PROVIDER]
    else:
        assert config.CPU_PROVIDER in providers
        assert "CPU" in description

    service.available_providers = monkey_available


def test_compute_mode_persisted(service, db):
    service.set_compute_mode("gpu")

    assert db.get_setting("compute_mode") == "gpu"


# --------------------------------------------------------------------------- #
# Загрузчик эталонов
# --------------------------------------------------------------------------- #


def test_scan_adds_and_caches(db, loader, make_image, seeded):
    processor = SizedFaceProcessor(1)
    make_image("Иванов Иван Иванович.jpg")

    report = loader(processor).scan()

    assert report["added"] == 1
    assert report["photos"] == 1
    assert len(db.references_for(seeded["ids"]["Иванов Иван Иванович"])) == 1

    calls = processor.calls
    again = loader(processor).scan()
    assert again["added"] == 0 and again["skipped"] == 1
    assert processor.calls == calls, "эмбеддинг пересчитан при повторном скане"


def test_scan_separates_unmatched_and_weak(db, loader, make_image, seeded):
    processor = SizedFaceProcessor(2)
    make_image("Неизвестный Человек.jpg")
    make_image("Смирнова Екатерина Олеговна.jpg", size=30)  # лицо 10px < MIN_FACE_PIXELS

    report = loader(processor).scan()

    assert "Неизвестный Человек.jpg" in report["unmatched"]
    assert "Смирнова Екатерина Олеговна.jpg" in report["weak"]
    assert report["added"] == 0


def test_scan_ignores_non_images(loader, make_image, isolated_paths, unit_vectors):
    (isolated_paths["photos"] / "Иванов Иван Иванович.txt").write_text("не картинка", encoding="utf-8")
    make_image("Иванов Иван Иванович.png")

    report = loader(SizedFaceProcessor(3)).scan()

    assert report["photos"] == 1


def test_scan_removes_orphaned_reference(db, loader, make_image, seeded):
    """Удалённый из папки файл убирает и свой эталон — но только если папка не пуста.

    Второй файл в прогоне обязателен: пустая папка намеренно ничего не затирает
    (защита от случайной потери всей базы), и на ней каскад не проверить.
    """

    processor = SizedFaceProcessor(4)
    petr = seeded["ids"]["Петров Пётр Петрович"]
    ivan = seeded["ids"]["Иванов Иван Иванович"]

    removed = make_image("Петров Пётр Петрович.jpg")
    make_image("Иванов Иван Иванович.jpg")
    loader(processor).scan()
    assert db.references_for(petr)

    removed.unlink()
    report = loader(processor).scan()

    assert report["stale"] == 1
    assert db.references_for(petr) == []
    assert db.references_for(ivan), "чистка задела не тот файл"


def test_empty_folder_does_not_wipe_gallery(db, loader, make_image, seeded, tmp_path):
    """Пустая папка не стирает загруженные эталоны.

    Иначе опечатка в пути или случайно очищенная папка молча лишаютrecognitions
    всей базы, и пользователь узнаёт об этом только на паре.
    """

    from attendance_app.cv_service import ReferenceLoader

    processor = SizedFaceProcessor(5)
    make_image("Иванов Иван Иванович.jpg")
    loader(processor).scan()

    ivan = seeded["ids"]["Иванов Иван Иванович"]
    assert db.references_for(ivan)

    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()

    report = ReferenceLoader(db, processor, empty_dir).scan()

    assert report["photos"] == 0
    assert report["stale"] == 0
    assert db.references_for(ivan), "пустая папка стёрла эталоны"


def test_reference_limit_respected(db, loader, make_image, seeded):
    processor = SizedFaceProcessor(6)
    ivan = seeded["ids"]["Иванов Иван Иванович"]

    for index in range(config.MAX_REFERENCES + 3):
        make_image(f"Иванов Иван Иванович {index + 1}.jpg")

    loader(processor).scan()

    assert len(db.references_for(ivan)) == config.MAX_REFERENCES


def test_scan_reports_progress(loader, make_image, seeded, unit_vectors):
    make_image("Иванов Иван Иванович.jpg")
    seen = []

    loader(SizedFaceProcessor(8)).scan(progress=seen.append)

    assert seen == ["Иванов Иван Иванович.jpg"]
