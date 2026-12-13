"""Двойники CV-стека для тестов.

Реальная модель InsightFace (buffalo_l, ~280 МБ, десятки секунд на загрузку)
для проверки логики приложения не нужна: здесь важны алгоритмы — выбор лучшего
совпадения, связывание лиц между кадрами, отметки, дедупликация. Инференс
проверяется отдельно, медленным тестом с маркером slow.
"""

from __future__ import annotations

import numpy as np

from attendance_app import config


def unit_vector(seed: int, dim: int = 512) -> np.ndarray:
    """Нормализованный эмбеддинг: скалярное произведение таких = косинус."""

    vector = np.random.default_rng(seed).standard_normal(dim).astype(np.float32)

    return vector / np.linalg.norm(vector)


class FakeFace:
    """face.Face из cv_module: тестам нужны только bbox и эмбеддинг."""

    def __init__(self, bbox, embedding):
        self.bbox = np.array(bbox, dtype=float)
        self.embedding = np.asarray(embedding, dtype=np.float32)


class MockMatcher:
    """FaceMatcher на скалярном произведении.

    Поведение совпадает с оригиналом: compare — косинус (эмбеддинги
    нормализованы), is_match — сравнение с порогом.
    """

    def __init__(self, threshold: float = config.DEFAULT_THRESHOLD):
        self.threshold = threshold

    def compare(self, a, b) -> float:
        return float(np.dot(np.asarray(a, dtype=np.float32), np.asarray(b, dtype=np.float32)))

    def is_match(self, score: float) -> bool:
        return score >= self.threshold


class FakeProcessor:
    """FaceProcessor без InsightFace.

    detect/get_faces отдают то, что положили в .faces; recognize считает
    вызовы — на этом проверяется троттлинг по RECOGNITION_INTERVAL и лимит
    MAX_RECOGNIZED_FACES.
    """

    def __init__(self, faces=()):
        self.faces = list(faces)
        self.loaded = False
        self.recognized = 0

    def load_model(self):
        self.loaded = True

    def detect(self, frame):
        return list(self.faces)

    def get_faces(self, image):
        return list(self.faces)

    def recognize(self, frame, face):
        self.recognized += 1
        return face

    def get_embedding(self, face):
        return face.embedding


class SizedFaceProcessor:
    """Размер лица берётся из кадра: так проверяется фильтр MIN_FACE_PIXELS."""

    def __init__(self, seed: int = 1):
        self.embedding = unit_vector(seed)
        self.calls = 0

    def get_faces(self, image):
        size = max(0, image.shape[0] - 20)
        return [FakeFace([10, 10, 10 + size, 10 + size], self.embedding)]

    def get_embedding(self, face):
        self.calls += 1
        return self.embedding
