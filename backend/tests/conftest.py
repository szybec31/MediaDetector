import subprocess
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import main
from services import module_jobs, profiles, projects


@pytest.fixture(scope="session")
def media_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("media")


@pytest.fixture(scope="session")
def make_video(media_dir):
    """Tworzy krótki film testowy z wybranymi kodekami."""

    def make(name, audio_codec="aac", video_codec="libx264"):
        path = media_dir / name

        if path.exists():
            return path

        command = [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc=d=1:s=160x120:r=10",
        ]

        if audio_codec:
            command += [
                "-f", "lavfi", "-i", "sine=d=1", "-c:a", audio_codec,
            ]

        subprocess.run(
            [*command, "-c:v", video_codec, str(path)], check=True
        )
        return path

    return make


@pytest.fixture(autouse=True)
def isolated_storage(tmp_path, monkeypatch):
    """Żaden test nie może dotknąć prawdziwych projektów i profili."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(projects, "PROJECTS_DIR", data_dir)
    monkeypatch.setattr(profiles, "PROFILES_DIR", tmp_path / "profiles")
    monkeypatch.setattr(module_jobs, "JOBS_FILE", data_dir / "jobs.json")
    module_jobs._jobs.clear()

    yield data_dir

    # Zadanie nie może przeżyć testu, który je uruchomił.
    module_jobs.cancel_all_jobs()
    module_jobs._executor.submit(lambda: None).result(timeout=30)


@pytest.fixture
def client():
    # Bez "with", więc modele AI nie są ładowane przy starcie.
    return TestClient(main.app, raise_server_exceptions=False)


@pytest.fixture
def project(client, isolated_storage):
    """Projekt w katalogu tymczasowym wraz z pomocnikami API."""
    project_id = client.post(
        "/api/projects", json={"name": "test"}
    ).json()["id"]
    url = f"/api/projects/{project_id}"

    def upload(*files):
        return client.post(
            f"{url}/files",
            files=[("files", file) for file in files],
        )

    def run(module, filename, **parameters):
        return client.post(
            f"/api/modules/{module}/run",
            json={
                "project_id": project_id,
                "filename": filename,
                "parameters": parameters,
            },
        )

    def wait(job_id, *statuses):
        statuses = statuses or ("completed", "failed", "cancelled")
        deadline = time.monotonic() + 30

        while time.monotonic() < deadline:
            job = client.get(f"/api/jobs/{job_id}").json()

            if job["status"] in statuses:
                return job

            time.sleep(0.02)

        raise AssertionError(f"Zadanie nie osiągnęło stanu {statuses}")

    def run_job(module, filename, **parameters):
        response = run(module, filename, **parameters)
        assert response.status_code == 200, response.text
        return wait(response.json()["job_id"])

    return SimpleNamespace(
        client=client,
        url=url,
        id=project_id,
        path=isolated_storage / "test",
        upload=upload,
        run=run,
        wait=wait,
        run_job=run_job,
        file_names=lambda: [
            file["name"] for file in client.get(url).json()["files"]
        ],
    )
