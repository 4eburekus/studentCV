
import numpy as np


class FaceMatcher:
    def __init__(self, threshold=0.40):
        self.threshold = threshold

    def compare(self, embedding1, embedding2):
        return float(np.dot(embedding1, embedding2))

    def is_match(self, similarity):
        return similarity >= self.threshold

    def find_best_match(self, face_embedding, gallery):
        """
        Сравнивает лицо с эталонами всех студентов.

        gallery:
            student_id -> список эталонных эмбеддингов
        """

        best_student_id = None
        best_similarity = -1.0

        for student_id, embeddings in gallery.items():
            for reference_embedding in embeddings:
                similarity = self.compare(
                    face_embedding,
                    reference_embedding,
                )

                if similarity > best_similarity:
                    best_similarity = similarity
                    best_student_id = student_id

        if best_student_id is None:
            return None, best_similarity

        if not self.is_match(best_similarity):
            return None, best_similarity

        return best_student_id, best_similarity
