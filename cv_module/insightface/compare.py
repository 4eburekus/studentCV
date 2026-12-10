
import re
import time
from pathlib import Path

import cv2
import numpy as np

from face import DET_SIZE, FaceProcessor
from matcher import FaceMatcher
from overlay import label_face, put_text


# Папка со selected фотографиями: в сравнение идут все изображения в ней.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
PHOTOS_DIR = PROJECT_ROOT / "test_photos"

IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".bmp", ".webp")

# Имена файлов одного человека отличаются хвостовыми цифрами:
# Громов1.png, Громов2.png -> один эталон "Громов". Все эмбеддинги
# группы участвуют в сравнении, показывается имя группы.
# Регулярка применяется к имени без расширения; группа = захваченная часть.
GROUP_PATTERN = r"^(?P<name>.*?)[_\- ]*\d*$"

# Ниже этого порога лицо считается не совпавшим ни с кем. Замеры: камера
# против своего эталона даёт 0.64-0.74, против чужих фото не выше 0.17.
THRESHOLD = 0.40

# Второй порог. Когда лучший и второй результат идут от разных людей и почти
# не различаются, имя надёжно назвать нельзя: такие случаи помечаются в
# консоли, чтобы порог THRESHOLD можно было подобрать по реальным данным.
AMBIGUOUS_GAP = 0.10

# Эмбеддинг лица стоит ~60 мс, поэтому он пересчитывается не каждый кадр, а
# раз в INTERVAL секунд. Остальные кадры берут прошлый результат, так что
# подпись не мигает и FPS остаётся на уровне камеры.
INTERVAL = 0.4

# Лиц в кадре, для которых считается сходство. Остальные получают "...".
MAX_RECOGNIZED_FACES = 4


def person_name(stem):
    """Имя человека по имени файла: срезём хвостовые цифры и разделители."""

    match = re.match(GROUP_PATTERN, stem)

    if match is None:
        return stem.strip()

    name = match.group("name").strip()

    # Если имя оказалось пустым (файл назван одной цифрой), оставляем как есть.
    return name if name else stem.strip()


def list_reference_photos(photos_dir=PHOTOS_DIR):
    if not photos_dir.is_dir():
        return []

    return sorted(
        path for path in photos_dir.iterdir()
        if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS
    )


def load_references(processor, photos_dir=PHOTOS_DIR):
    """
    Собирает gallery вида {имя_человека: [эмбеддинги]} по всем фото в папке.

    Лицо на групповом фото берётся самое крупное - как в FaceGallery.
    """

    gallery = {}
    photos = list_reference_photos(Path(photos_dir))

    if not photos:
        print(f"В папке {photos_dir} нет фотографий.")
        return gallery

    print(f"Фотографий в {photos_dir}: {len(photos)}")

    for path in photos:
        image = cv2.imdecode(
            np.fromfile(str(path), dtype=np.uint8),
            cv2.IMREAD_COLOR,
        )

        if image is None:
            print(f"  {path.name}: не удалось прочитать")
            continue

        faces = processor.get_faces(image)

        if not faces:
            print(f"  {path.name}: лицо не найдено, пропускаю")
            continue

        face = max(
            faces,
            key=lambda item: (item.bbox[2] - item.bbox[0]) * (item.bbox[3] - item.bbox[1]),
        )

        name = person_name(path.stem)
        gallery.setdefault(name, []).append(processor.get_embedding(face))

        note = f" (лиц на фото: {len(faces)}, взято самое крупное)" if len(faces) > 1 else ""
        print(
            f"  {path.name:24s} -> {name:14s} "
            f"{int(face.bbox[2] - face.bbox[0])}x{int(face.bbox[3] - face.bbox[1])} px, "
            f"score={face.det_score:.3f}{note}"
        )

    total = sum(len(v) for v in gallery.values())
    print(f"Эталонов: {len(gallery)} человек(а), {total} эмбеддингов")

    return gallery


def iou(box_a, box_b):
    ax1, ay1, ax2, ay2 = box_a
    bx1, by1, bx2, by2 = box_b

    ix1 = max(ax1, bx1)
    iy1 = max(ay1, by1)
    ix2 = min(ax2, bx2)
    iy2 = min(ay2, by2)

    inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)

    if inter == 0:
        return 0.0

    area_a = (ax2 - ax1) * (ay2 - ay1)
    area_b = (bx2 - bx1) * (by2 - by1)

    return inter / float(area_a + area_b - inter)


def match_label(name, similarity):
    """Подпись над рамкой: имя фото и процент сходства."""

    who = name if name else "неизвестный"

    return f"{who}  {similarity * 100:.1f}%"


def signature_of(results):
    """
    Отпечаток набора распознанных лиц — нужен, чтобы печатать в консоль
    только при смене результата.

    find_best_match возвращает None как имя для нераспознанного лица, а None
    со строкой не сравнивается. sorted() по кортежам (имя, сходство) падает
    ровно тогда, когда в кадре два лица и одно из них не опознано, поэтому
    сортируем по готовой текстовой подписи.
    """

    return tuple(sorted(match_label(it["name"], it["similarity"]) for it in results))


def link_to_cache(faces, cached, min_overlap=0.1):
    """
    Разносит прошлые результаты по текущим лицам.

    Возвращает список длиной с faces: запись кэша либо None, если за этим
    лицом ничего не закреплено. Связь жадная по IoU и взаимно однозначная —
    иначе две близко стоящие лица получали бы одну и ту же подпись.
    """

    pairs = []

    for face_index, face in enumerate(faces):
        box = tuple(float(v) for v in face.bbox[:4])

        for item_index, item in enumerate(cached):
            overlap = iou(box, item["bbox"])

            if overlap > min_overlap:
                pairs.append((overlap, face_index, item_index))

    pairs.sort(reverse=True)

    assigned = {}
    used_items = set()

    for _overlap, face_index, item_index in pairs:
        if face_index in assigned or item_index in used_items:
            continue

        assigned[face_index] = cached[item_index]
        used_items.add(item_index)

    return [assigned.get(index) for index in range(len(faces))]


def best_per_person(embedding, gallery, matcher):
    """
    Список (имя, сходство) по людям: внутри человека берётся лучшее из его
    фото. Так несколько ракурсов одного человека не размывают результат.
    """

    scores = {}

    for name, embeddings in gallery.items():
        scores[name] = max(matcher.compare(embedding, ref) for ref in embeddings)

    return sorted(scores.items(), key=lambda item: item[1], reverse=True)


def main():
    print("=" * 50)
    print("СРАВНЕНИЕ С ПЕРЕЧНЕМ ЭТАЛОННЫХ ФОТО")
    print("=" * 50)

    processor = FaceProcessor()
    processor.load_model()

    print("\nЭталонные фотографии:")

    gallery = load_references(processor)

    if not gallery:
        print("Нет ни одного эталона, работать не с чем. Завершаю.")
        return

    matcher = FaceMatcher(threshold=THRESHOLD)

    print(f"\nПорог сходства: {THRESHOLD:.2f} ({THRESHOLD * 100:.0f}%)")
    print(f"Людей в перечне: {len(gallery)} ({', '.join(sorted(gallery))})")
    print(f"Детектор: {DET_SIZE[0]}x{DET_SIZE[1]}, обновление сходства раз в {INTERVAL:.1f} c")

    camera = cv2.VideoCapture(0)

    if not camera.isOpened():
        print("Ошибка: не удалось открыть веб-камеру.")
        return

    camera.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
    camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)

    print("\nКамера запущена. Нажми Q для выхода.\n")

    previous_time = time.time()
    last_recognition = 0.0
    fps = 0.0
    frame_count = 0
    cached = []
    last_printed = None

    try:
        while True:
            ret, frame = camera.read()

            if not ret:
                print("Не удалось получить кадр с камеры.")
                break

            now = time.time()

            faces = processor.detect(frame)

            due = (now - last_recognition) >= INTERVAL

            if due and faces:
                fresh = []

                # Эмбеддинг стоит ~60 мс на лицо, поэтому самые крупные лица
                # идут в приоритете, а остальные до конца кадра остаются без
                # подписи.
                ranked = sorted(
                    faces,
                    key=lambda item: (item.bbox[2] - item.bbox[0]) * (item.bbox[3] - item.bbox[1]),
                    reverse=True,
                )

                for face in ranked[:MAX_RECOGNIZED_FACES]:
                    processor.recognize(frame, face)

                    embedding = processor.get_embedding(face)
                    scores = best_per_person(embedding, gallery, matcher)

                    name, similarity = scores[0] if scores else (None, -1.0)

                    # Второй результат от другого человека: если разрыв мал,
                    # имя ненадёжно - это сигнал, что THRESHOLD пора подправить.
                    runner_up = None

                    for other_name, other_score in scores[1:]:
                        if other_name != name:
                            runner_up = (other_name, other_score)
                            break

                    ambiguous = bool(
                        runner_up
                        and matcher.is_match(similarity)
                        and similarity - runner_up[1] < AMBIGUOUS_GAP
                    )

                    fresh.append(
                        {
                            "bbox": tuple(float(v) for v in face.bbox[:4]),
                            "name": name if matcher.is_match(similarity) else None,
                            "similarity": similarity,
                            "runner_up": runner_up,
                            "ambiguous": ambiguous,
                        }
                    )

                cached = fresh
                last_recognition = now

                # В консоль пишем только когда результат изменился, иначе она
                # забивается одинаковыми строками 150 раз в минуту.
                signature = signature_of(fresh)

                if signature != last_printed:
                    for item in fresh:
                        if item["ambiguous"]:
                            first = match_label(item["name"], item["similarity"])
                            second = match_label(*item["runner_up"])
                            status = f"СПОРНО [{first} vs {second}]"
                        elif item["name"]:
                            status = f"СОВПАДЕНИЕ: {match_label(item['name'], item['similarity'])}"
                        else:
                            top = match_label(item["name"], item["similarity"])
                            status = f"не опознан: {top}"

                        print(f"{status} (порог {THRESHOLD * 100:.0f}%)")

                    last_printed = signature

            elif cached and not faces:
                cached = []

            # Пока эмбеддинг не пересчитывали, каждое лицо держит прошлый
            # результат: связываем их по пересечению рамок.
            results = link_to_cache(faces, cached)

            for face, result in zip(faces, results):
                x1, y1, x2, y2 = map(int, face.bbox[:4])

                if result is None:
                    text = "..."
                    color = (0, 200, 255)
                elif result.get("ambiguous"):
                    text = (
                        f"{result['name']} {result['similarity'] * 100:.0f}% ?"
                        f" / {result['runner_up'][0]} {result['runner_up'][1] * 100:.0f}%"
                    )
                    color = (0, 165, 255)
                elif result["name"]:
                    text = match_label(result["name"], result["similarity"])
                    color = (0, 255, 0)
                else:
                    text = f"неизвестный  {result['similarity'] * 100:.1f}%"
                    color = (0, 0, 255)

                cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
                label_face(frame, (x1, y1, x2, y2), text, color=color)

            delta = now - previous_time

            if delta > 0:
                current_fps = 1 / delta
                fps = current_fps if fps == 0 else fps * 0.9 + current_fps * 0.1

            previous_time = now

            put_text(frame, f"FPS {fps:.1f}", (16, 16), size=20, color=(255, 255, 0))
            put_text(
                frame,
                f"Лиц: {len(faces)}   порог {THRESHOLD * 100:.0f}%",
                (16, 44),
                size=20,
                color=(255, 255, 0),
            )

            if cached:
                best = max(cached, key=lambda item: item["similarity"])
                who = best["name"] if best["name"] else "никто"
                put_text(
                    frame,
                    f"в перечне ближе всех: {who}  {best['similarity'] * 100:.1f}%",
                    (16, 72),
                    size=20,
                    color=(255, 255, 255),
                )

            cv2.imshow("InsightFace - Recognition", frame)

            frame_count += 1

            if cv2.waitKey(1) & 0xFF == ord("q"):
                break

    except KeyboardInterrupt:
        print("\nОстановка пользователем.")

    except Exception as error:
        print("Ошибка модуля распознавания:", error)

    finally:
        camera.release()
        cv2.destroyAllWindows()
        print(f"\nРаспознавание завершено. Кадров: {frame_count}")


if __name__ == "__main__":
    main()
