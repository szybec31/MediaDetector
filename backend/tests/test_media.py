import json
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from modules import transcription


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


def volume(path, start, end):
    """Średnia głośność fragmentu w dB."""
    result = subprocess.run(
        [
            "ffmpeg", "-v", "info", "-ss", str(start), "-to", str(end),
            "-i", str(path), "-vn", "-af", "volumedetect",
            "-f", "null", "-",
        ],
        capture_output=True, text=True, check=True,
    )
    return float(
        result.stderr.split("mean_volume:")[1].split("dB")[0]
    )


def add(project, source):
    shutil.copy(source, project.path / source.name)
    return source.name


def add_json(project, name, data):
    (project.path / name).write_text(json.dumps(data), encoding="utf-8")
    return name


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


def test_split_and_merge_back(project, make_video):
    filename = add(project, make_video("aac.mp4"))
    video, audio = project.run_job("split-media", filename)["output_files"]

    job = project.run_job("merge-media", video, audio_file=audio)

    assert job["status"] == "completed", job["error"]
    assert codecs(project.path / job["output_files"][0]) == ["h264", "aac"]


def test_mute_silences_only_detected_words(project, make_video):
    filename = add(project, make_video("aac.mp4"))
    words = add_json(project, "detected_words_1.json", {
        "matches": [{"word": "x", "start": 0.0, "end": 0.5}],
    })

    job = project.run_job(
        "mute-detected-words", filename, detected_words_file=words
    )

    assert job["status"] == "completed", job["error"]
    output = project.path / job["output_files"][0]
    assert codecs(output) == ["h264", "aac"]
    assert volume(output, 0.1, 0.4) < -60 < volume(output, 0.6, 0.9)


def test_subtitles_create_video_and_srt(project, make_video):
    filename = add(project, make_video("aac.mp4"))
    source = add_json(project, "transcription_1.json", {
        "segments": [{"start": 0, "end": 3661.5, "text": " Cześć "}],
    })

    job = project.run_job(
        "add-subtitles", filename, transcription_file=source
    )

    assert job["status"] == "completed", job["error"]
    video, srt = job["output_files"]
    assert codecs(project.path / video) == ["h264", "aac"]
    assert (project.path / srt).read_text(encoding="utf-8-sig") == (
        "1\n00:00:00,000 --> 01:01:01,500\nCześć\n"
    )


def test_broken_media_reports_error_and_leaves_no_output(project):
    (project.path / "a.mp4").write_bytes(b"to nie jest film")

    job = project.run_job("split-media", "a.mp4")

    assert job["status"] == "failed"
    assert job["error"]
    assert sorted(path.name for path in project.path.iterdir()) == [
        "a.mp4", "project_info.json",
    ]


# ---------------- transkrypcja ----------------

@pytest.mark.parametrize("selected, expected", [
    ("auto", None), ("pl", "pl"),
])
@pytest.mark.parametrize("extension", ["wav", "mp4", "mkv", "webm"])
def test_transcription(project, monkeypatch, selected, expected, extension):
    received = {}

    def transcribe(path, **options):
        received.update(options)
        segment = SimpleNamespace(
            start=0.0, end=1.0, text=" Cześć", words=None
        )
        return [segment], SimpleNamespace(
            language="pl", language_probability=1.0, duration=1.0
        )

    def get_model(model_size, device):
        received.update(model_size=model_size, device=device)
        return SimpleNamespace(transcribe=transcribe)

    monkeypatch.setattr(transcription, "get_model", get_model)
    (project.path / f"a.{extension}").write_bytes(b"x")

    job = project.run_job(
        "transcription", f"a.{extension}",
        language=selected, model_size="medium", device="cpu",
    )

    assert job["status"] == "completed", job["error"]
    assert received["language"] == expected
    assert (received["model_size"], received["device"]) == ("medium", "cpu")
    txt, data = job["output_files"]
    assert (project.path / txt).read_text(encoding="utf-8") == (
        "00:00.000-00:01.000    Cześć"
    )
    assert data == txt.replace(".txt", ".json")


def test_whisper_falls_back_to_cpu_only_in_auto_mode(monkeypatch):
    def load(model_size, device):
        if device == "cuda":
            raise RuntimeError("brak biblioteki")
        return device

    monkeypatch.setattr(transcription, "load_model", load)

    assert transcription.get_model("small", "auto") == "cpu"

    with pytest.raises(RuntimeError, match="brak biblioteki"):
        transcription.get_model("small", "cuda")

    with pytest.raises(ValueError, match="model"):
        transcription.get_model("nieznany", "cpu")
