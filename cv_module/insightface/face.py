
import onnxruntime as ort
from insightface.app import FaceAnalysis


# Что реально читает этот модуль: bbox и normed_embedding.
# landmark_2d_106, landmark_3d_68 и genderage не используются нигде,
# но на каждом кадре стоили примерно 120 мс.
DETECT_MODULES = ["detection"]
RECOGNIZE_MODULES = ["detection", "recognition"]

# 416 находит то же лицо, что и 640 (bbox совпадает, score даже выше),
# но стоит вдвое дешевле.
DET_SIZE = (416, 416)
DET_THRESH = 0.5
PROVIDERS = ["CPUExecutionProvider"]
INTRA_THREADS = 8


def session_options(intra_threads=INTRA_THREADS):
    """
    ONNX Runtime по умолчанию берёт на каждую модель все ядра и крутит
    потоки в busy-wait. Потоки разных моделей дерутся между собой, и от
    этого каждая модель работает медленнее, чем в одиночку.
    """
    options = ort.SessionOptions()
    options.intra_op_num_threads = intra_threads
    options.inter_op_num_threads = 1
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    return options


def load_app(modules, det_size=DET_SIZE):
    app = FaceAnalysis(
        name="buffalo_l",
        allowed_modules=list(modules),
        providers=list(PROVIDERS),
        sess_options=session_options(),
    )

    app.prepare(
        ctx_id=-1,
        det_size=det_size,
        det_thresh=DET_THRESH,
    )

    return app


class FaceProcessor:
    def __init__(self):
        # Полный конвейер: детекция + эмбеддинг.
        self.app = None

        # Только детектор: для видеопотока, где эмбеддинг нужен не каждый кадр.
        self.det_app = None

    def load_model(self):
        print("Загрузка InsightFace...")

        self.app = load_app(RECOGNIZE_MODULES)
        self.det_app = load_app(DETECT_MODULES)

        print("Модель InsightFace загружена!")

    def detect(self, image):
        """Быстрый путь для камеры: рамки лиц без эмбеддинга."""

        if self.det_app is None:
            raise RuntimeError("Модель InsightFace ещё не загружена.")

        return self.det_app.get(image)

    def recognize(self, image, face):
        """Дописывает эмбеддинг к лицу, полученному из detect()."""

        if self.app is None:
            raise RuntimeError("Модель InsightFace ещё не загружена.")

        self.app.models["recognition"].get(image, face)

        return face

    def get_faces(self, image, recognize=True):
        if self.app is None:
            raise RuntimeError("Модель InsightFace ещё не загружена.")

        if recognize:
            return self.app.get(image)

        return self.detect(image)

    def get_embedding(self, face):
        return face.normed_embedding
