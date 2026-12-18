import pytest

import main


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

    monkeypatch.setattr(main.shutil, "copyfileobj", fail)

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


@pytest.mark.parametrize("module, parameter", [
    ("censor-transcription", "detected_words_file"),
    ("mute-detected-words", "detected_words_file"),
    ("merge-media", "audio_file"),
])
def test_parameters_reject_paths_outside_project(project, module, parameter):
    (project.path / "a.json").write_text("{}", encoding="utf-8")

    response = project.run(module, "a.json", **{parameter: "../b.json"})

    assert response.status_code == 400
    assert "Nieprawidłowa nazwa pliku" in response.json()["detail"]


def test_subtitles_reject_transcription_outside_project(project):
    (project.path / "a.mp4").write_bytes(b"x")

    job = project.run_job(
        "add-subtitles", "a.mp4", transcription_file="../b.json"
    )

    assert job["status"] == "failed"
    assert "Nieprawidłowa nazwa pliku" in job["error"]


def test_mute_in_missing_project_returns_404(project):
    response = project.client.post(
        "/api/modules/mute-detected-words/run",
        json={"project_id": 999, "filename": "a.mp4"},
    )

    assert response.status_code == 404
