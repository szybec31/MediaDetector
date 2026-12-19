import io
import zipfile

import pytest

from api import projects


def test_deleted_original_file_disappears_from_project(project):
    assert project.upload(("a.mp4", b"x", "video/mp4")).status_code == 200
    assert project.file_names() == ["a.mp4"]

    response = project.client.delete(f"{project.url}/files/a.mp4")

    assert response.status_code == 200
    assert project.file_names() == []
    assert not (project.path / "a.mp4").exists()


def test_invalid_file_rejects_whole_upload(project):
    good = ("a.mp4", b"x", "video/mp4")

    response = project.upload(good, ("b.txt", b"x", "text/plain"))

    assert response.status_code == 400
    assert not (project.path / "a.mp4").exists()
    assert project.upload(good).status_code == 200


def test_failed_write_leaves_no_files(project, monkeypatch):
    def fail(*args):
        raise OSError("brak miejsca")

    monkeypatch.setattr(projects.shutil, "copyfileobj", fail)

    assert project.upload(("a.mp4", b"x", "video/mp4")).status_code == 500
    assert not (project.path / "a.mp4").exists()
    assert project.file_names() == []


def test_duplicate_names_are_rejected(project):
    file = ("a.mp4", b"x", "video/mp4")

    assert project.upload(file, file).status_code == 409
    assert project.upload(file).status_code == 200
    assert project.upload(file).status_code == 409


@pytest.mark.parametrize("module", [
    "transcription", "filter-words", "censor-transcription",
    "add-subtitles", "mute-detected-words", "split-media",
    "merge-media", "face-blur",
])
@pytest.mark.parametrize("filename", [
    "../outside.mp4", "..\\outside.mp4", "..",
])
def test_modules_reject_paths_outside_project(project, module, filename):
    (project.path.parent / "outside.mp4").write_bytes(b"x")

    response = project.run(module, filename)

    assert response.status_code == 400
    assert "Nieprawidłowa nazwa pliku" in response.json()["detail"]


@pytest.mark.parametrize("module, filename, parameter", [
    ("censor-transcription", "a.json", "detected_words_file"),
    ("mute-detected-words", "a.mp4", "detected_words_file"),
    ("merge-media", "a.mp4", "audio_file"),
    ("add-subtitles", "a.mp4", "transcription_file"),
])
def test_parameters_reject_paths_outside_project(
    project, module, filename, parameter
):
    (project.path / filename).write_text("{}", encoding="utf-8")

    response = project.run(module, filename, **{parameter: "../b.json"})

    assert response.status_code == 400
    assert "Nieprawidłowa nazwa pliku" in response.json()["detail"]


def test_invalid_module_requests_are_rejected(project):
    (project.path / "a.mp4").write_bytes(b"x")
    missing_project = project.client.post(
        "/api/modules/mute-detected-words/run",
        json={"project_id": 999, "filename": "a.mp4"},
    )

    assert missing_project.status_code == 404
    assert project.run("unknown", "a.mp4").status_code == 404
    assert project.run("split-media", "missing.mp4").status_code == 404
    assert project.run("filter-words", "a.mp4").status_code == 400
    assert project.run("merge-media", "a.mp4").status_code == 400


def test_damaged_project_does_not_hide_others(project):
    broken = project.path.parent / "broken"
    broken.mkdir()
    (broken / "project_info.json").write_text("{", encoding="utf-8")

    response = project.client.get("/api/projects")

    assert [item["name"] for item in response.json()] == ["test"]


def test_download_all_contains_project_files(project):
    project.upload(("a.mp4", b"film", "video/mp4"))

    response = project.client.get(f"{project.url}/files/download-all")

    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.read("a.mp4") == b"film"
