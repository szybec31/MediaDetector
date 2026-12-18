from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from threading import Lock

import cv2
import insightface
import numpy as np
import onnxruntime as ort


FACE_MODEL_NAME = "buffalo_l"

FACE_RECOGNITION_PARAMETERS = {
    "provider": "auto",
    "det_size": 960,
}


def create_face_analyzer(parameters: dict | None = None):
    parameters = parameters or FACE_RECOGNITION_PARAMETERS

    available = ort.get_available_providers()
    requested = parameters["provider"]

    if requested == "cuda":
        if "CUDAExecutionProvider" not in available:
            raise RuntimeError(
                "Wybrano CUDA, ale ONNX Runtime nie udostępnia "
                "CUDAExecutionProvider."
            )

        providers = [
            "CUDAExecutionProvider",
            "CPUExecutionProvider",
        ]
        ctx_id = 0

    elif requested == "cpu":
        providers = ["CPUExecutionProvider"]
        ctx_id = -1

    else:
        if "CUDAExecutionProvider" in available:
            providers = [
                "CUDAExecutionProvider",
                "CPUExecutionProvider",
            ]
            ctx_id = 0
        else:
            providers = ["CPUExecutionProvider"]
            ctx_id = -1

    analyzer = insightface.app.FaceAnalysis(
        name=FACE_MODEL_NAME,
        providers=providers,
    )

    det_size = int(parameters["det_size"])

    analyzer.prepare(
        ctx_id=ctx_id,
        det_size=(det_size, det_size),
    )

    return analyzer, providers


_analyzer_lock = Lock()


# Dwa ostatnio używane zestawy: domyślny (zdjęcia profili) i ten z modułu.
@lru_cache(maxsize=2)
def _load_face_analyzer(provider: str, det_size: int):
    analyzer, _ = create_face_analyzer({
        "provider": provider,
        "det_size": det_size,
    })

    # ONNX Runtime potrafi po cichu przejść na CPU, dlatego pytamy
    # załadowany model, z czego naprawdę korzysta.
    active = analyzer.det_model.session.get_providers()

    if provider == "cuda" and "CUDAExecutionProvider" not in active:
        raise RuntimeError(
            "Wybrano CUDA, ale modelu nie udało się uruchomić na GPU."
        )

    return analyzer, active


def get_face_analyzer(
    provider: str = FACE_RECOGNITION_PARAMETERS["provider"],
    det_size: int = FACE_RECOGNITION_PARAMETERS["det_size"],
):
    """Zwraca (analyzer, providers), ładując model tylko w razie potrzeby."""
    with _analyzer_lock:
        if provider != "auto":
            return _load_face_analyzer(provider, det_size)

        if "CUDAExecutionProvider" in ort.get_available_providers():
            try:
                return _load_face_analyzer("cuda", det_size)
            except RuntimeError as error:
                print(f"[FACE RECOGNITION] {error} Używam CPU.")

        return _load_face_analyzer("cpu", det_size)


def normalize_embedding(embedding) -> np.ndarray | None:
    embedding = np.asarray(
        embedding,
        dtype=np.float32,
    )

    norm = np.linalg.norm(embedding)

    if norm < 1e-8:
        return None

    return embedding / norm


def generate_face_embedding(
    image_path: Path,
    analyzer,
) -> list[float]:
    image = cv2.imread(str(image_path))

    if image is None:
        raise ValueError(
            f"Nie można odczytać zdjęcia: {image_path.name}"
        )

    faces = analyzer.get(image)

    if len(faces) == 0:
        raise ValueError(
            f"Nie wykryto twarzy na zdjęciu: "
            f"{image_path.name}"
        )

    if len(faces) > 1:
        raise ValueError(
            f"Na zdjęciu wykryto więcej niż jedną twarz: "
            f"{image_path.name}. "
            "Zdjęcie musi zawierać dokładnie jedną twarz."
        )

    embedding = normalize_embedding(
        faces[0].embedding
    )

    if embedding is None:
        raise ValueError(
            f"Nie udało się wygenerować embeddingu dla zdjęcia: "
            f"{image_path.name}"
        )

    return embedding.astype(float).tolist()