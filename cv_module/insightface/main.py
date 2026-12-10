
import time

import cv2
import numpy as np

from face import DET_SIZE, FaceProcessor


# Эмбеддинг нужен только для вывода в консоль, поэтому он считается не на
# каждом кадре, а раз в RECOGNIZE_INTERVAL секунд. Остальные кадры стоят
# только работу детектора.
RECOGNIZE_INTERVAL = 1.0


def main():
    print("=" * 50)
    print("ЗАПУСК CV-МОДУЛЯ")
    print("=" * 50)

    print("\nЗагрузка модели InsightFace...")

    processor = FaceProcessor()
    processor.load_model()

    print("Детектор: SCRFD")
    print("Распознавание признаков: ArcFace")
    print(f"Размер входа детектора: {DET_SIZE[0]}x{DET_SIZE[1]}")

    print("\nЗапуск веб-камеры...")

    camera = cv2.VideoCapture(0)

    if not camera.isOpened():
        print("Ошибка: не удалось открыть веб-камеру.")
        return

    camera.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
    camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)

    print("Камера успешно подключена.")
    print("Нажми Q для выхода.\n")

    previous_time = time.time()
    fps = 0.0
    frame_count = 0
    last_recognition = 0.0

    try:
        while True:
            ret, frame = camera.read()

            if not ret:
                print("Не удалось получить кадр с камеры.")
                break

            now = time.time()

            # Быстрый путь: только детекция.
            faces = processor.detect(frame)

            need_embedding = bool(faces) and (
                now - last_recognition >= RECOGNIZE_INTERVAL
            )

            for index, face in enumerate(faces):
                x1, y1, x2, y2 = map(int, face.bbox)

                if need_embedding and index == 0:
                    processor.recognize(frame, face)

                    embedding = processor.get_embedding(face)

                    print("\nЛицо обнаружено!")
                    print("Размер эмбеддинга:", embedding.shape)
                    print("Первые 5 значений:", embedding[:5])
                    print("Норма эмбеддинга:", np.linalg.norm(embedding))
                    print("-" * 40)

                    last_recognition = now

                cv2.rectangle(
                    frame,
                    (x1, y1),
                    (x2, y2),
                    (0, 255, 0),
                    2
                )

                label = f"Face #{index + 1}"
                if getattr(face, "normed_embedding", None) is not None:
                    label += " [emb]"

                cv2.putText(
                    frame,
                    label,
                    (x1, max(y1 - 10, 20)),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.7,
                    (0, 255, 0),
                    2
                )

            delta = now - previous_time

            if delta > 0:
                current_fps = 1 / delta
                fps = current_fps if fps == 0 else fps * 0.9 + current_fps * 0.1

            previous_time = now

            cv2.putText(
                frame,
                f"FPS: {fps:.1f}",
                (20, 35),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.8,
                (255, 255, 0),
                2
            )

            cv2.putText(
                frame,
                f"Faces: {len(faces)}",
                (20, 70),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.8,
                (255, 255, 0),
                2
            )

            cv2.imshow(
                "InsightFace - Face Detection",
                frame
            )

            frame_count += 1

            if cv2.waitKey(1) & 0xFF == ord("q"):
                break

    except KeyboardInterrupt:
        print("\nОстановка пользователем.")

    except Exception as error:
        print("Ошибка CV-модуля:", error)

    finally:
        camera.release()
        cv2.destroyAllWindows()
        print("\nКамера остановлена.")
        print("CV-модуль завершил работу.")
        print(f"Всего кадров обработано: {frame_count}")


if __name__ == "__main__":
    main()
