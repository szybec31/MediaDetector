"""Ładowanie modelu InsightFace i obliczanie embeddingów."""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path
from threading import Lock

import cv2
import insightface
import numpy as np
import onnxruntime as ort

logger = logging.getLogger(__name__)

# Udostępnia biblioteki CUDA zainstalowane przez pip.
ort.preload_dlls()

FACE_MODEL_NAME = "buffalo_l"
DEFAULT_PROVIDER = "auto"
DEFAULT_DET_SIZE = 960

_analyzer_lock = Lock()


def create_face_analyzer(provider: str, det_size: int):
    use_cuda = provider == "cuda"
    analyzer = insightface.app.FaceAnalysis(
        name=FACE_MODEL_NAME,
        # Pozostałe modele pakietu (wiek, płeć, punkty twarzy) tylko
        # spowalniały przetwarzanie.
        allowed_modules=["detection", "recognition"],
        providers=(
            ["CUDAExecutionProvider", "CPUExecutionProvider"]
            if use_cuda
            else ["CPUExecutionProvider"]
        ),
    )
    analyzer.prepare(
        ctx_id=0 if use_cuda else -1,
        det_size=(det_size, det_size),
    )
    return analyzer


# Dwa ostatnio używane zestawy: domyślny (zdjęcia profili) i ten z modułu.
@lru_cache(maxsize=2)
def _load_face_analyzer(provider: str, det_size: int):
    if (
        provider == "cuda"
        and "CUDAExecutionProvider" not in ort.get_available_providers()
    ):
        raise RuntimeError(
            "Wybrano CUDA, ale ONNX Runtime nie udostępnia "
            "CUDAExecutionProvider."
        )

    analyzer = create_face_analyzer(provider, det_size)

    # ONNX Runtime potrafi po cichu przejść na CPU, dlatego pytamy
    # załadowany model, z czego naprawdę korzysta.
    active = analyzer.det_model.session.get_providers()

    if provider == "cuda" and "CUDAExecutionProvider" not in active:
        raise RuntimeError(
            "Wybrano CUDA, ale modelu nie udało się uruchomić na GPU."
        )

    logger.info("Model twarzy: %s, detekcja %s", active[0], det_size)
    return analyzer


def get_face_analyzer(
    provider: str = DEFAULT_PROVIDER,
    det_size: int = DEFAULT_DET_SIZE,
):
    """Zwraca model, ładując go tylko w razie potrzeby."""
    with _analyzer_lock:
        if provider != "auto":
            return _load_face_analyzer(provider, det_size)

        try:
            return _load_face_analyzer("cuda", det_size)
        except RuntimeError as error:
            logger.warning("%s Używam CPU.", error)
            return _load_face_analyzer("cpu", det_size)


def normalize_embedding(embedding) -> np.ndarray | None:
    embedding = np.asarray(embedding, dtype=np.float32)
    norm = np.linalg.norm(embedding)

    if norm < 1e-8:
        return None

    return embedding / norm


def generate_face_embedding(image_path: Path, analyzer) -> list[float]:
    """Oblicza embedding zdjęcia zawierającego dokładnie jedną twarz."""
    # cv2.imread na Windows nie obsługuje polskich znaków w ścieżce.
    data = np.frombuffer(image_path.read_bytes(), dtype=np.uint8)
    image = cv2.imdecode(data, cv2.IMREAD_COLOR)

    if image is None:
        raise ValueError(
            f"Nie można odczytać zdjęcia: {image_path.name}"
        )

    faces = analyzer.get(image)

    if not faces:
        # Detektor gubi twarze wypełniające cały kadr, więc przy
        # zbliżeniach próbujemy ponownie z marginesem wokół zdjęcia.
        margin = max(image.shape[:2]) // 2
        faces = analyzer.get(cv2.copyMakeBorder(
            image, margin, margin, margin, margin, cv2.BORDER_CONSTANT
        ))

    if not faces:
        raise ValueError(
            f"Nie wykryto twarzy na zdjęciu: {image_path.name}"
        )

    if len(faces) > 1:
        raise ValueError(
            f"Na zdjęciu wykryto więcej niż jedną twarz: "
            f"{image_path.name}. "
            "Zdjęcie musi zawierać dokładnie jedną twarz."
        )

    embedding = normalize_embedding(faces[0].embedding)

    if embedding is None:
        raise ValueError(
            f"Nie udało się wygenerować embeddingu dla zdjęcia: "
            f"{image_path.name}"
        )

    return embedding.astype(float).tolist()
