
import cv2
import numpy as np
from pathlib import Path

from face import FaceProcessor
from matcher import FaceMatcher


def main():
    # Путь к эталонной фотографии
    project_root = Path(__file__).resolve().parents[2]
    reference_path = project_root / "test_photos" / "Громов1.png"

    # Инициализация модулей
    face_processor = FaceProcessor()
    matcher = FaceMatcher(threshold=0.40)

    # Загрузка модели
    face_processor.load_model()

    # Загрузка эталонной фотографии
    print("\nЗагрузка эталона:", reference_path)

    if not reference_path.exists():
        print("Ошибка: эталонная фотография не найдена.")
        return

    try:
        image_data = np.fromfile(
            str(reference_path),
            dtype=np.uint8
        )

        reference_image = cv2.imdecode(
            image_data,
            cv2.IMREAD_COLOR
        )

    except Exception as error:
        print("Ошибка чтения фотографии:", error)
        return

    if reference_image is None:
        print("Ошибка: не удалось прочитать фотографию.")
        return

    reference_faces = face_processor.get_faces(reference_image)

    if len(reference_faces) != 1:
        print(
            "На эталонном фото должно быть ровно одно лицо. "
            f"Найдено: {len(reference_faces)}"
        )
        return

    reference_embedding = face_processor.get_embedding(
        reference_faces[0]
    )

    print("Эталон успешно обработан!")
    print("Размер эмбеддинга:", reference_embedding.shape)

    # Запуск камеры
    camera = cv2.VideoCapture(0)

    if not camera.isOpened():
        print("Ошибка: не удалось открыть камеру.")
        return

    print("\nСравнение запущено.")
    print("Нажми Q для выхода.")

    try:
        while True:
            ret, frame = camera.read()

            if not ret:
                print("Ошибка получения кадра.")
                break

            faces = face_processor.get_faces(frame)

            if len(faces) == 1:
                face = faces[0]

                camera_embedding = face_processor.get_embedding(
                    face
                )

                similarity = matcher.compare(
                    reference_embedding,
                    camera_embedding
                )

                is_match = matcher.is_match(similarity)

                x1, y1, x2, y2 = map(int, face.bbox)

                color = (
                    (0, 255, 0)
                    if is_match
                    else (0, 0, 255)
                )

                label = (
                    f"MATCH: {similarity:.3f}"
                    if is_match
                    else f"NO MATCH: {similarity:.3f}"
                )

                cv2.rectangle(
                    frame,
                    (x1, y1),
                    (x2, y2),
                    color,
                    2
                )

                cv2.putText(
                    frame,
                    label,
                    (x1, max(y1 - 10, 20)),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.7,
                    color,
                    2
                )

            elif len(faces) > 1:
                cv2.putText(
                    frame,
                    "Multiple faces - skipped",
                    (20, 40),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.7,
                    (0, 0, 255),
                    2
                )

            else:
                cv2.putText(
                    frame,
                    "No face detected",
                    (20, 40),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.7,
                    (0, 0, 255),
                    2
                )

            cv2.imshow(
                "InsightFace - Face Comparison",
                frame
            )

            if cv2.waitKey(1) & 0xFF == ord("q"):
                break

    finally:
        camera.release()
        cv2.destroyAllWindows()
        print("Сравнение завершено.")


if __name__ == "__main__":
    main()
