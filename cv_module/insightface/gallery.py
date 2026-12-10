
import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin
from urllib.request import Request, urlopen

import cv2
import numpy as np


class FaceGallery:
    def __init__(
        self,
        face_processor,
        api_url="http://127.0.0.1:8000",
        token="dev",
    ):
        self.face_processor = face_processor
        self.api_url = api_url.rstrip("/") + "/"
        self.token = token

        # student_id -> данные студента и список эталонных эмбеддингов
        self.students = {}
        self.embeddings = {}

        # Кэш обработанных фотографий по content_hash
        self.photo_cache = {}

    def _get(self, path, params=None, binary=False):
        url = urljoin(self.api_url, path.lstrip("/"))

        if params:
            url += "?" + urlencode(params)

        request = Request(
            url,
            headers={"Authorization": f"Bearer {self.token}"},
        )

        try:
            with urlopen(request, timeout=30) as response:
                data = response.read()

            if binary:
                return data

            return json.loads(data.decode("utf-8"))

        except HTTPError as error:
            raise RuntimeError(
                f"Ошибка API {error.code}: {error.read().decode('utf-8', errors='replace')}"
            ) from error

        except URLError as error:
            raise RuntimeError(
                f"Не удалось подключиться к API: {error.reason}"
            ) from error

    def load(self, group_number):
        """Загружает активных студентов группы и их эталонные фото."""

        self.students.clear()
        self.embeddings.clear()

        print(f"Загрузка студентов группы {group_number}...")

        students_data = self._get(
            "/api/v1/students",
            params={
                "group": group_number,
                "is_active": "true",
                "page": 1,
                "limit": 500,
            },
        )

        students = students_data["items"]

        print(f"Найдено студентов: {len(students)}")

        for student in students:
            student_id = student["id"]

            self.students[student_id] = {
                "full_name": student["full_name"],
                "group_number": student["group_number"],
            }

            self.embeddings[student_id] = []

            photos_data = self._get(
                f"/api/v1/students/{student_id}/photos"
            )

            for photo in photos_data["items"]:
                content_hash = photo.get("content_hash")
                photo_id = photo["id"]

                # Повторно используем уже обработанное фото,
                # если его содержимое не изменилось.
                cache_key = content_hash or f"photo_{photo_id}"

                if cache_key in self.photo_cache:
                    embedding = self.photo_cache[cache_key]
                    if embedding is not None:
                        self.embeddings[student_id].append(embedding)
                    continue

                content_path = photo.get("content_path")

                if not content_path:
                    print(f"Фото {photo_id}: отсутствует content_path")
                    continue

                image_bytes = self._get(
                    content_path,
                    binary=True,
                )

                image_array = np.frombuffer(
                    image_bytes,
                    dtype=np.uint8,
                )

                image = cv2.imdecode(
                    image_array,
                    cv2.IMREAD_COLOR,
                )

                if image is None:
                    print(f"Фото {photo_id}: не удалось прочитать изображение")
                    self.photo_cache[cache_key] = None
                    continue

                faces = self.face_processor.get_faces(image)

                if not faces:
                    print(f"Фото {photo_id}: лицо не обнаружено")
                    self.photo_cache[cache_key] = None
                    continue

                # Если обнаружено несколько лиц, выбираем наиболее крупное.
                face = max(
                    faces,
                    key=lambda item: (
                        item.bbox[2] - item.bbox[0]
                    ) * (
                        item.bbox[3] - item.bbox[1]
                    ),
                )

                embedding = self.face_processor.get_embedding(face)

                self.photo_cache[cache_key] = embedding
                self.embeddings[student_id].append(embedding)

            print(
                f"{student['full_name']}: "
                f"{len(self.embeddings[student_id])} эталонных фото"
            )

        print("Загрузка галереи завершена.")

        return self.embeddings
