"""Rozmywanie twarzy osób spoza wybranych profili."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from insightface.app.common import Face

from services.face_recognition import normalize_embedding
from services.ffmpeg import FrameEncoder
from services.project_files import new_output_paths

logger = logging.getLogger(__name__)

DEFAULT_PARAMETERS = {
    "provider": "auto",             # auto | cuda | cpu
    "det_size": 960,                # 640 | 800 | 960 | 1280
    "recognition_threshold": 0.45,  # 0.0 - 1.0
    "blur_padding": 0.35,           # 0.0 - 1.0
    "blur_kernel": 51,              # 3 - 101, więcej = mocniejsze rozmycie
    "ffmpeg_preset": "veryfast",    # ultrafast ... veryslow
    "ffmpeg_crf": 20,               # 0 - 51, niżej = lepsza jakość
    "recognition_frames": 3,        # 1 - 10, rozpoznawanie osób co N klatek
}

ALLOWED_VALUES = {
    "provider": {"auto", "cuda", "cpu"},
    "det_size": {640, 800, 960, 1280},
    "ffmpeg_preset": {
        "ultrafast", "superfast", "veryfast", "faster", "fast",
        "medium", "slow", "slower", "veryslow",
    },
}

ALLOWED_RANGES = {
    "recognition_threshold": (0.0, 1.0),
    "blur_padding": (0.0, 1.0),
    "blur_kernel": (3, 101),
    "ffmpeg_crf": (0, 51),
    "recognition_frames": (1, 10),
}

# Minimalne nakładanie się ramek, by uznać je za tę samą twarz.
MIN_OVERLAP = 0.5

# Średnia zmiana piksela (0-255), od której klatka jest nowym ujęciem.
SCENE_CHANGE = 30.0

# Przez tyle klatek rozmywamy miejsce, w którym detektor zgubił twarz.
HOLD_FRAMES = 5

BBox = tuple[int, int, int, int]


def get_parameters(parameters: dict | None) -> dict:
    """Uzupełnia parametry domyślnymi wartościami i sprawdza zakresy."""
    result = {}

    for name, default in DEFAULT_PARAMETERS.items():
        value = (parameters or {}).get(name, default)

        try:
            value = type(default)(value)
        except (TypeError, ValueError) as error:
            raise ValueError(
                f"Nieprawidłowa wartość parametru {name}: {value!r}."
            ) from error

        if name in ALLOWED_VALUES and value not in ALLOWED_VALUES[name]:
            raise ValueError(
                f"{name} musi mieć jedną z wartości: "
                f"{sorted(ALLOWED_VALUES[name])}."
            )

        if name in ALLOWED_RANGES:
            low, high = ALLOWED_RANGES[name]

            if not low <= value <= high:
                raise ValueError(f"{name} musi być z zakresu {low}-{high}.")

        result[name] = value

    return result


def load_profile_embeddings(
    profiles: list[dict],
    selected_profile_ids: list[str | int],
) -> list[np.ndarray]:
    selected = {str(profile_id) for profile_id in selected_profile_ids}

    if not selected:
        raise ValueError("Nie wybrano żadnych profili do rozpoznawania.")

    embeddings = []

    for profile in profiles:
        if str(profile.get("id")) not in selected:
            continue

        for photo in profile.get("photos", []):
            vector = (photo.get("embedding") or {}).get("vector")
            embedding = normalize_embedding(vector) if vector else None

            if embedding is not None:
                embeddings.append(embedding)

    if not embeddings:
        raise ValueError(
            "Wybrane profile nie mają zdjęć z rozpoznaną twarzą."
        )

    return embeddings


def overlap(a: BBox, b: BBox) -> float:
    """Stosunek części wspólnej dwóch ramek do ich sumy (IoU)."""
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])

    if width <= 0 or height <= 0:
        return 0.0

    common = width * height
    area_a = (a[2] - a[0]) * (a[3] - a[1])
    area_b = (b[2] - b[0]) * (b[3] - b[1])

    return common / (area_a + area_b - common)


@dataclass
class Track:
    bbox: BBox
    known: bool
    missed: int = 0


class FaceTracker:
    """
    Wskazuje twarze do rozmycia.

    Detekcja działa w każdej klatce, więc nowa twarz nigdy nie czeka na
    rozmycie. Kosztowne rozpoznawanie wykonujemy co N klatek, dla nowych
    twarzy i po zmianie ujęcia; pomiędzy wynik przechodzi na ramkę, która
    pokrywa się z ramką z poprzedniej klatki.
    """

    def __init__(
        self,
        analyzer,
        embeddings: list[np.ndarray],
        threshold: float,
        recognize_every: int,
    ):
        self._detector = analyzer.det_model
        self._recognizer = analyzer.models["recognition"]
        self._embeddings = embeddings
        self._threshold = threshold
        self._recognize_every = recognize_every
        self._tracks: list[Track] = []
        self._thumbnail = None
        self._frame_index = 0
        self.recognitions = 0

    def update(self, frame) -> list[BBox]:
        if self._is_new_scene(frame):
            self._tracks = []

        refresh = self._frame_index % self._recognize_every == 0
        self._frame_index += 1

        boxes, keypoints = self._detector.detect(frame)
        height, width = frame.shape[:2]
        faces = []

        for box, points in zip(boxes, keypoints):
            x1, y1, x2, y2 = (int(value) for value in box[:4])
            bbox = (
                max(0, x1), max(0, y1), min(width, x2), min(height, y2)
            )

            if bbox[2] > bbox[0] and bbox[3] > bbox[1]:
                faces.append((bbox, points))

        previous = self._match_previous([bbox for bbox, _ in faces])
        tracks = []

        for index, (bbox, points) in enumerate(faces):
            track = previous.get(index)
            known = (
                self._is_known(frame, points)
                if track is None or refresh
                else track.known
            )
            tracks.append(Track(bbox, known))

        found = {id(track) for track in previous.values()}

        for track in self._tracks:
            if (
                id(track) not in found
                and not track.known
                and track.missed < HOLD_FRAMES
            ):
                tracks.append(Track(track.bbox, False, track.missed + 1))

        self._tracks = tracks
        return [track.bbox for track in tracks if not track.known]

    def _is_new_scene(self, frame) -> bool:
        thumbnail = cv2.resize(
            frame, (64, 36), interpolation=cv2.INTER_AREA
        )
        previous, self._thumbnail = self._thumbnail, thumbnail

        return (
            previous is not None
            and cv2.absdiff(previous, thumbnail).mean() > SCENE_CHANGE
        )

    def _match_previous(self, bboxes: list[BBox]) -> dict[int, Track]:
        """Łączy ramki z poprzednimi, zaczynając od najlepszych par."""
        pairs = sorted(
            (
                (overlap(bbox, track.bbox), index, number)
                for index, bbox in enumerate(bboxes)
                for number, track in enumerate(self._tracks)
            ),
            reverse=True,
        )
        result = {}
        used = set()

        for score, index, number in pairs:
            if score < MIN_OVERLAP:
                break

            if index not in result and number not in used:
                result[index] = self._tracks[number]
                used.add(number)

        return result

    def _is_known(self, frame, keypoints) -> bool:
        self.recognitions += 1
        embedding = normalize_embedding(
            self._recognizer.get(frame, Face(kps=keypoints))
        )

        # Brak poprawnego embeddingu oznacza osobę nieznaną.
        return embedding is not None and any(
            float(np.dot(embedding, known)) >= self._threshold
            for known in self._embeddings
        )


def blur_face(frame, bbox: BBox, padding: float, strength: int) -> None:
    """
    Rozmywa twarz proporcjonalnie do jej wielkości.

    Obszar jest zmniejszany do kilkunastu punktów i z powrotem
    powiększany, więc duże zbliżenie traci tyle samo szczegółów co mała
    twarz w tle.
    """
    x1, y1, x2, y2 = bbox
    face_width, face_height = x2 - x1, y2 - y1
    pad_x, pad_y = int(face_width * padding), int(face_height * padding)

    region = frame[
        max(0, y1 - pad_y):y2 + pad_y,
        max(0, x1 - pad_x):x2 + pad_x,
    ]
    height, width = region.shape[:2]

    if height == 0 or width == 0:
        return

    # Siła 31, 51 i 71 to ok. 13, 8 i 6 punktów na szerokość twarzy.
    points = max(2.0, min(400 / strength, 16.0, face_width / 3))
    scale = points / face_width
    small = cv2.resize(
        region,
        (max(1, round(width * scale)), max(1, round(height * scale))),
        interpolation=cv2.INTER_AREA,
    )
    small = cv2.GaussianBlur(small, (3, 3), 0)
    region[:] = cv2.resize(
        small, (width, height), interpolation=cv2.INTER_LINEAR
    )


def selective_face_blur(
    project_path: Path,
    input_file: Path,
    embeddings: list[np.ndarray],
    analyzer,
    parameters: dict | None = None,
    on_progress: Callable[[int, int], None] | None = None,
) -> Path:
    """
    Rozmywa twarze niedopasowane do podanych embeddingów.

    on_progress otrzymuje numer klatki i szacowaną liczbę klatek.
    """
    params = get_parameters(parameters)
    tracker = FaceTracker(
        analyzer,
        embeddings,
        params["recognition_threshold"],
        params["recognition_frames"],
    )
    [output_file] = new_output_paths(project_path, "face_blur", ".mp4")
    started = time.monotonic()
    capture = cv2.VideoCapture(str(input_file))
    encoder = None
    frame_index = 0

    try:
        if not capture.isOpened():
            raise RuntimeError("Nie można otworzyć pliku wideo.")

        fps = capture.get(cv2.CAP_PROP_FPS)
        total_frames = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))

        while True:
            success, frame = capture.read()

            if not success:
                break

            frame_index += 1

            if encoder is None:
                height, width = frame.shape[:2]
                encoder = FrameEncoder(
                    output_file, input_file, width, height,
                    fps if fps > 0 else 25.0,
                    params["ffmpeg_preset"], params["ffmpeg_crf"],
                )

            for bbox in tracker.update(frame):
                blur_face(
                    frame, bbox,
                    params["blur_padding"], params["blur_kernel"],
                )

            encoder.write(frame)

            if on_progress is not None and frame_index % 10 == 0:
                on_progress(frame_index, total_frames)

        if encoder is None:
            raise RuntimeError("Film nie zawiera żadnej klatki.")

        encoder.finish()

    except BaseException:
        if encoder is not None:
            encoder.abort()
        raise
    finally:
        capture.release()

    logger.info(
        "Rozmywanie: %d klatek, %d rozpoznań, %.1f s",
        frame_index, tracker.recognitions, time.monotonic() - started,
    )
    return output_file
