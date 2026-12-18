import json
import shutil
import subprocess
from types import SimpleNamespace

import pytest

import main
from modules import runner, transcription
from modules.face_blur import selective_face_blur
from services import face_recognition


def codecs(path):
    result = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "stream=codec_name",
            "-of", "csv=p=0", str(path),
        ],
        capture_output=True, text=True, check=True,
    )
    return result.stdout.split()


def add(project, source):
    shutil.copy(source, project.path / source.name)
    return source.name


# ---------------- rozdzielanie ----------------

@pytest.mark.parametrize("name, audio, video", [
    ("aac.mp4", "aac", "libx264"),
    ("opus.mkv", "libopus", "libx264"),
    ("pcm.mov", "pcm_s16le", "libx264"),
    ("vp8.webm", "libvorbis", "libvpx"),
])
def test_split_supports_common_codecs(project, make_video, name, audio, video):
    filename = add(project, make_video(name, audio, video))

    job = project.run_job("split-media", filename)

    assert job["status"] == "completed", job["error"]
    video_file, audio_file = job["output_files"]
    assert codecs(project.path / video_file) == ["h264"]
    assert codecs(project.path / audio_file) == ["aac"]
    assert project.file_names() == [video_file, audio_file]


def test_split_explains_missing_audio(project, make_video):
    filename = add(project, make_video("silent.mp4", None))

    job = project.run_job("split-media", filename)

    assert job["status"] == "failed"
    assert "nie zawiera ścieżki audio" in job["error"]
    assert project.file_names() == []


# ---------------- twarze ----------------

@pytest.mark.parametrize("name, audio, expected", [
    ("aac.mp4", "aac", ["h264", "aac"]),
    ("silent.mp4", None, ["h264"]),
])
def test_face_blur_keeps_audio(project, make_video, name, audio, expected):
    filename = add(project, make_video(name, audio))

    output = selective_face_blur(
        project.path,
        project.path / filename,
        references=[],
        analyzer=SimpleNamespace(get=lambda frame: []),
        providers=[],
    )

    assert codecs(output) == expected


def test_face_blur_uses_selected_device_and_size(
    project, make_video, monkeypatch, tmp_path
):
    profiles = tmp_path / "profiles.json"
    profiles.write_text(json.dumps({"profiles": [{
        "id": 1,
        "photos": [{
            "id": 1, "filename": "a.jpg", "embedding": {"vector": [1, 0]},
        }],
    }]}), encoding="utf-8")
    monkeypatch.setattr(runner, "PROFILES_FILE", profiles)

    requested = []

    def fake_analyzer(provider, det_size):
        requested.append((provider, det_size))
        return SimpleNamespace(get=lambda frame: []), []

    monkeypatch.setattr(runner, "get_face_analyzer", fake_analyzer)
    filename = add(project, make_video("aac.mp4"))

    job = project.run_job(
        "face-blur", filename,
        provider="cpu", det_size="640", selected_profile_ids=[1],
    )

    assert job["status"] == "completed", job["error"]
    assert requested == [("cpu", 640)]


@pytest.fixture
def fake_models(monkeypatch):
    """Podmienia ładowanie InsightFace i zapisuje, co zostało załadowane."""
    state = SimpleNamespace(loaded=[], gpu_works=True)

    def create(parameters):
        provider = parameters["provider"]
        state.loaded.append((provider, parameters["det_size"]))
        active = (
            ["CUDAExecutionProvider"]
            if provider == "cuda" and state.gpu_works
            else ["CPUExecutionProvider"]
        )
        session = SimpleNamespace(get_providers=lambda: active)
        analyzer = SimpleNamespace(
            det_model=SimpleNamespace(session=session)
        )
        return analyzer, active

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

    assert get("auto", 960)[0] is get("cuda", 960)[0]
    get("cpu", 640)

    assert fake_models.loaded == [("cuda", 960), ("cpu", 640)]


def test_unavailable_gpu_falls_back_only_in_auto_mode(fake_models):
    fake_models.gpu_works = False

    _, providers = face_recognition.get_face_analyzer("auto", 960)
    assert providers == ["CPUExecutionProvider"]

    with pytest.raises(RuntimeError, match="CUDA"):
        face_recognition.get_face_analyzer("cuda", 960)


# ---------------- transkrypcja ----------------

@pytest.mark.parametrize("selected, expected", [
    ("auto", None), ("pl", "pl"),
])
def test_transcription_language(tmp_path, monkeypatch, selected, expected):
    received = {}

    def transcribe(path, **options):
        received.update(options)
        return [], SimpleNamespace(
            language="pl", language_probability=1.0, duration=1.0
        )

    monkeypatch.setattr(
        transcription, "get_model",
        lambda: SimpleNamespace(transcribe=transcribe),
    )
    source = tmp_path / "a.wav"
    source.write_bytes(b"x")

    transcription.transcribe_audio(tmp_path, source, language=selected)

    assert received["language"] == expected


@pytest.mark.parametrize("extension", ["mp4", "mkv", "mov", "avi", "webm"])
def test_transcription_accepts_video(project, monkeypatch, extension):
    monkeypatch.setattr(main, "run_transcription_job", lambda **kwargs: None)
    (project.path / f"a.{extension}").write_bytes(b"x")

    response = project.run("transcription", f"a.{extension}")

    assert response.status_code == 200
