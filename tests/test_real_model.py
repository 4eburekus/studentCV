"""Реальная модель InsightFace на фото из test_photos/ (медленно, ~40 с).

Это единственные проверки, где работает настоящий инференс: качество детекции и
эмбеддингов, порог сходства, выгрузка после автоотметки. Двойники из
test_cv_logic.py эту часть покрыть не могут по определению.

test_photos/ читается, но не изменяется; база и папка эталонов — изолированные.
"""

from datetime import date
from pathlib import Path

import numpy as np
import pytest

from attendance_app import config

pytestmark = pytest.mark.slow


def load_image(path: Path):
    """cv2.imread не читает кириллические пути на Windows."""

    import cv2

    data = np.fromfile(str(path), dtype=np.uint8)
    return cv2.imdecode(data, cv2.IMREAD_COLOR)


@pytest.fixture(scope="module")
def photos(test_photos):
    if not test_photos:
        pytest.skip("нет test_photos/")

    return test_photos


@pytest.fixture
def real_service(db, seeded, face_processor, lessons_clean):
    """RecognitionService на настоящей модели и настоящем матчере, без камеры.

    _matcher в приложении появляется внутри load_model(), которое здесь не
    вызывается (модель уже загружена сессионной фикстурой). FaceMatcher при этом
    — чистый numpy.dot, он берётся из cv_module, чтобы тест проверял рабочий код,
    а не двойник.
    """

    from attendance_app.cv_service import RecognitionService

    config.add_cv_to_path()
    from matcher import FaceMatcher

    service = RecognitionService(db)
    service.processor = face_processor
    service._matcher = FaceMatcher(threshold=service.threshold)
    service.reload_gallery()

    return service


def test_model_detects_faces(real_service, photos):
    """Во всех тестовых снимках находится ровно одно лицо достаточного размера."""

    for path in photos:
        image = load_image(path)
        assert image is not None, path

        faces = real_service.processor.detect(image)
        assert faces, f"{path.name}: лицо не найдено"

        largest = max(faces, key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]))
        size = min(largest.bbox[2] - largest.bbox[0], largest.bbox[3] - largest.bbox[1])

        assert size >= config.MIN_FACE_PIXELS, f"{path.name}: лицо {size}px, эталон не годится"


def test_embedding_shape_and_norm(real_service, photos):
    """Эмбеддинг — 512 float32 единичной длины: на этом держится порог 0.40."""

    face = real_service.processor.detect(load_image(photos[0]))[0]
    real_service.processor.recognize(load_image(photos[0]), face)
    embedding = real_service.processor.get_embedding(face)

    assert embedding.shape == (512,), embedding.shape
    assert embedding.dtype == np.float32, embedding.dtype
    assert np.linalg.norm(embedding) == pytest.approx(1.0, abs=1e-3)


def test_self_similarity_is_high(real_service, photos):
    """Одно и то же лицо против себя: существенно выше порога."""

    image = load_image(photos[0])
    face = real_service.processor.detect(image)[0]
    real_service.processor.recognize(image, face)
    embedding = real_service.processor.get_embedding(face)

    score = real_service._matcher.compare(embedding, embedding)

    assert score > 0.99
    assert real_service._matcher.is_match(score)


def test_different_people_do_not_match(real_service, photos):
    """Порог 0.40 разделяет людей с запасом: чужие лица не должны совпадать.

    Замеры cv_module/insightface/compare.py на этой камере: своё 0.64-0.74,
    чужое не выше 0.17.
    """

    embeddings = []

    for path in photos:
        image = load_image(path)
        face = real_service.processor.detect(image)[0]
        real_service.processor.recognize(image, face)
        embeddings.append((path.name, real_service.processor.get_embedding(face)))

    worst = 0.0

    for i, (first_name, first) in enumerate(embeddings):
        for second_name, second in embeddings[i + 1 :]:
            score = real_service._matcher.compare(first, second)
            worst = max(worst, score)
            assert not real_service._matcher.is_match(score), (
                f"ложное совпадение {first_name} / {second_name}: {score:.3f}"
            )

    assert worst < 0.40, f"максимальное сходство чужих лиц {worst:.3f} слишком близко к порогу"


def test_reference_loader_with_real_model(db, seeded, face_processor, photos, isolated_paths):
    """Эталон из файла попадает в БД и узнаёт того же человека."""

    from attendance_app.cv_service import ReferenceLoader

    folder = isolated_paths["photos"]

    source = photos[0]
    target = folder / "Иванов Иван Иванович.jpg"
    target.write_bytes(source.read_bytes())

    loader = ReferenceLoader(db, face_processor, folder)
    report = loader.scan()

    ivan = seeded["ids"]["Иванов Иван Иванович"]

    assert report["added"] == 1, report
    references = db.references_for(ivan)
    assert len(references) == 1
    assert len(references[0]["embedding"]) // 4 == 512
    assert references[0]["face_px"] >= config.MIN_FACE_PIXELS


def test_end_to_end_mark_and_export(db, seeded, face_processor, photos, isolated_paths, real_service):
    """Полный путь: эталон -> кадр -> отметка в журнале -> выгрузка."""

    from attendance_app import import_export
    from attendance_app.cv_service import ReferenceLoader

    folder = isolated_paths["photos"]
    source = photos[0]

    # Эталон и «кадр» — один и тот же снимок: студент прошёл перед камерой.
    (folder / "Иванов Иван Иванович.jpg").write_bytes(source.read_bytes())
    ReferenceLoader(db, face_processor, folder).scan()
    real_service.reload_gallery()

    journal_id = seeded["journal_id"]
    ivan = seeded["ids"]["Иванов Иван Иванович"]
    real_service.set_journal(journal_id)
    real_service.set_auto_mark(True)

    image = load_image(source)
    detections = real_service._process(image)

    assert detections, "лицо в кадре не найдено"
    best = max(detections, key=lambda item: item.similarity)
    assert best.student_id == ivan, f"опознан как {best.student_id} ({best.similarity:+.3f})"
    assert best.similarity >= config.DEFAULT_THRESHOLD

    cell = db.get_mark(journal_id, ivan, date.today())
    assert cell is not None and cell["arrival_time"]
    assert cell["manual"] == 0, "автоотметка помечена как ручная"

    db.add_day(journal_id, date.today())

    for suffix, floor in ((".pdf", 1500), (".xlsx", 3000), (".csv", 300)):
        path = isolated_paths["exports"] / f"journal{suffix}"
        report = import_export.export_journal(db, path, journal_id)

        assert path.is_file(), suffix
        assert path.stat().st_size > floor, (suffix, path.stat().st_size)
        assert "Математический анализ" in report["journal"]
