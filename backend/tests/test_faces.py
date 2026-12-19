import shutil
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from api import profiles as profiles_api
from modules import registry
from modules.face_blur import (
    HOLD_FRAMES,
    FaceTracker,
    blur_face,
    get_parameters,
    selective_face_blur,
)
from services import face_recognition, profiles
from test_media import codecs

KNOWN = np.array([1.0, 0.0], dtype=np.float32)
STRANGER = np.array([0.0, 1.0], dtype=np.float32)
FRAME = np.zeros((100, 200, 3), dtype=np.uint8)


class FakeAnalyzer:
    """Zwraca zadane twarze: listę (x, embedding) dla każdej klatki."""

    def __init__(self, *frames):
        self._frames = iter(frames)
        self.det_model = SimpleNamespace(detect=self._detect)
        self.models = {"recognition": SimpleNamespace(get=self._recognize)}

    def _detect(self, frame):
        self._faces = next(self._frames, [])
        boxes = [[x, 10, x + 40, 50, 0.9] for x, _ in self._faces]
        return np.array(boxes).reshape(-1, 5), list(range(len(boxes)))

    def _recognize(self, frame, face):
        return self._faces[face.kps][1]


def track(*frames, every=5, images=None):
    tracker = FaceTracker(FakeAnalyzer(*frames), [KNOWN], 0.45, every)
    images = images or [FRAME] * len(frames)
    blurred = [
        [bbox[0] for bbox in tracker.update(image)] for image in images
    ]
    return blurred, tracker.recognitions


def test_only_strangers_are_blurred():
    blurred, recognitions = track(
        [(0, KNOWN), (100, STRANGER)],
        [(2, KNOWN), (102, STRANGER)],
        [(4, KNOWN), (104, STRANGER)],
    )

    assert blurred == [[100], [102], [104]]
    assert recognitions == 2


def test_new_face_is_recognized_immediately():
    blurred, _ = track([], [(100, STRANGER)], [(0, KNOWN), (100, STRANGER)])

    assert blurred == [[], [100], [100]]


def test_recognition_is_repeated_every_n_frames():
    _, recognitions = track(*[[(0, KNOWN)]] * 6, every=3)

    assert recognitions == 2


def test_scene_change_does_not_transfer_identity():
    white = np.full_like(FRAME, 255)

    blurred, _ = track(
        [(0, KNOWN)], [(0, STRANGER)], images=[FRAME, white]
    )

    assert blurred == [[], [0]]


def test_lost_stranger_stays_blurred_for_a_moment():
    blurred, _ = track(
        [(100, STRANGER)], *[[]] * (HOLD_FRAMES + 2), every=1
    )

    assert blurred == [[100]] * (HOLD_FRAMES + 1) + [[], []]


@pytest.mark.parametrize("size", [40, 400])
def test_blur_removes_details_regardless_of_face_size(size):
    """Wzór o skali rysów twarzy ma zniknąć także w zbliżeniu."""
    cell = size // 20
    pattern = (np.indices((size, size)) // cell).sum(axis=0) % 2 * 255
    frame = cv2.merge([pattern.astype(np.uint8)] * 3)
    before = frame.std()

    blur_face(frame, (0, 0, size, size), 0.35, 51)

    assert frame.std() < before * 0.2


def test_blur_leaves_rest_of_frame_untouched():
    frame = np.random.default_rng(0).integers(
        0, 255, (100, 100, 3), dtype=np.uint8
    )
    original = frame.copy()

    blur_face(frame, (40, 40, 60, 60), 0.5, 51)

    changed = np.argwhere((frame != original).any(axis=2))
    assert changed.min() >= 30 and changed.max() < 70


@pytest.mark.parametrize("parameters", [
    {"det_size": 100}, {"provider": "tpu"}, {"recognition_frames": 0},
    {"recognition_threshold": 2}, {"ffmpeg_crf": "x"},
])
def test_invalid_parameters_are_rejected(parameters):
    with pytest.raises(ValueError):
        get_parameters(parameters)


@pytest.mark.parametrize("name, audio, expected", [
    ("aac.mp4", "aac", ["h264", "aac"]),
    ("silent.mp4", None, ["h264"]),
])
def test_face_blur_keeps_audio(tmp_path, make_video, name, audio, expected):
    output = selective_face_blur(
        tmp_path, make_video(name, audio), [KNOWN], FakeAnalyzer()
    )

    assert codecs(output) == expected


def test_interrupted_face_blur_leaves_no_file(tmp_path, make_video):
    def stop(frame, total):
        raise KeyboardInterrupt

    before = set(tmp_path.iterdir())

    with pytest.raises(KeyboardInterrupt):
        selective_face_blur(
            tmp_path, make_video("aac.mp4"), [KNOWN], FakeAnalyzer(),
            on_progress=stop,
        )

    assert set(tmp_path.iterdir()) == before


def test_module_uses_selected_device_size_and_profiles(
    project, make_video, monkeypatch
):
    profiles.save_profiles_data({"profiles": [{
        "id": 1, "name": "A",
        "photos": [{"id": 1, "embedding": {"vector": [1, 0]}}],
    }]})
    requested = []

    def get_analyzer(provider, det_size):
        requested.append((provider, det_size))
        return FakeAnalyzer()

    monkeypatch.setattr(registry, "get_face_analyzer", get_analyzer)
    shutil.copy(make_video("aac.mp4"), project.path)

    def run(**parameters):
        return project.run_job(
            "face-blur", "aac.mp4",
            provider="cpu", det_size="640", **parameters,
        )

    job = run(selected_profile_ids=[1])
    assert job["status"] == "completed", job["error"]
    assert requested == [("cpu", 640)]
    assert "Nie wybrano" in run(selected_profile_ids=[])["error"]
    assert "nie mają zdjęć" in run(selected_profile_ids=[2])["error"]


# ---------------- ładowanie modelu ----------------

@pytest.fixture
def fake_models(monkeypatch):
    """Podmienia ładowanie InsightFace i zapisuje, co załadowano."""
    state = SimpleNamespace(loaded=[], gpu_works=True)

    def create(provider, det_size):
        state.loaded.append((provider, det_size))
        active = (
            "CUDAExecutionProvider"
            if provider == "cuda" and state.gpu_works
            else "CPUExecutionProvider"
        )
        session = SimpleNamespace(get_providers=lambda: [active])
        return SimpleNamespace(det_model=SimpleNamespace(session=session))

    monkeypatch.setattr(face_recognition, "create_face_analyzer", create)
    monkeypatch.setattr(
        face_recognition.ort, "get_available_providers",
        lambda: ["CUDAExecutionProvider", "CPUExecutionProvider"],
    )
    face_recognition._load_face_analyzer.cache_clear()
    yield state
    face_recognition._load_face_analyzer.cache_clear()


def test_analyzer_is_loaded_once_per_configuration(fake_models):
    get = face_recognition.get_face_analyzer

    assert get("auto", 960) is get("cuda", 960)
    get("cpu", 640)

    assert fake_models.loaded == [("cuda", 960), ("cpu", 640)]


def test_unavailable_gpu_falls_back_only_in_auto_mode(fake_models):
    fake_models.gpu_works = False
    get = face_recognition.get_face_analyzer

    assert get("auto", 960) is get("cpu", 960)

    with pytest.raises(RuntimeError, match="CUDA"):
        get("cuda", 960)


# ---------------- profile ----------------

@pytest.fixture
def faces_on_photo(monkeypatch):
    faces = [SimpleNamespace(embedding=[3.0, 4.0])]
    monkeypatch.setattr(
        profiles_api, "get_face_analyzer",
        lambda: SimpleNamespace(get=lambda image: faces),
    )
    return faces


def photo(name="a.png"):
    content = cv2.imencode(".png", FRAME)[1].tobytes()
    return "files", (name, content, "image/png")


def test_profile_lifecycle(client, faces_on_photo):
    created = client.post("/api/profiles", json={"name": " Łucja  Żak "})
    profile_id = created.json()["id"]
    url = f"/api/profiles/{profile_id}"

    assert created.json()["name"] == "Łucja Żak"
    assert client.post(
        "/api/profiles", json={"name": "łucja żak"}
    ).status_code == 409

    added = client.post(f"{url}/photos", files=[photo(), photo("b.png")])
    assert added.status_code == 201, added.text
    names = [item["filename"] for item in added.json()["photos"]]
    assert names == [
        f"lucja_zak_{profile_id}_1.png", f"lucja_zak_{profile_id}_2.png",
    ]
    # Embedding jest daną biometryczną i nie opuszcza serwera.
    assert "vector" not in added.text
    assert "vector" not in client.get("/api/profiles").text
    assert client.get(f"/api/profiles/photos/{names[0]}").status_code == 200
    assert client.get(
        "/api/profiles/photos/profiles.json"
    ).status_code == 404

    assert client.delete(f"{url}/photos/1").status_code == 200
    assert not (profiles.PROFILES_DIR / names[0]).exists()
    assert client.delete(url).status_code == 200
    assert not (profiles.PROFILES_DIR / names[1]).exists()
    assert client.get("/api/profiles").json() == {"profiles": []}


@pytest.mark.parametrize("count", [0, 2])
def test_photo_must_contain_one_face(client, faces_on_photo, count):
    faces_on_photo[:] = faces_on_photo * count
    client.post("/api/profiles", json={"name": "A"})

    response = client.post("/api/profiles/1/photos", files=[photo()])

    assert response.status_code == 400
    assert [path.name for path in profiles.PROFILES_DIR.iterdir()] == [
        "profiles.json"
    ]


def test_close_up_photo_is_retried_with_margin(tmp_path):
    path = tmp_path / "zbliżenie.png"
    path.write_bytes(cv2.imencode(".png", FRAME)[1].tobytes())
    face = SimpleNamespace(embedding=[3.0, 4.0])
    analyzer = SimpleNamespace(
        get=lambda image: [face] if image.shape[1] > 200 else []
    )

    embedding = face_recognition.generate_face_embedding(path, analyzer)

    assert embedding == pytest.approx([0.6, 0.8])


def test_dictionary_is_saved(client, tmp_path, monkeypatch):
    from modules import detect_filter_words

    monkeypatch.setattr(
        detect_filter_words, "FILTER_WORDS_FILE", tmp_path / "words.json"
    )
    words = {"pl": ["źle"], "en": ["bad"]}

    assert client.get("/api/profanity-dictionary").status_code == 404
    assert client.put(
        "/api/profanity-dictionary", json=words
    ).status_code == 200
    assert client.get("/api/profanity-dictionary").json() == words
