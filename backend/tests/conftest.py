import subprocess
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import main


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


@pytest.fixture
def project(tmp_path, monkeypatch):
    """Projekt w katalogu tymczasowym wraz z klientem API."""
    monkeypatch.setattr(main, "PROJECTS_DIR", tmp_path)

    # Bez "with", więc modele AI nie są ładowane przy starcie.
    client = TestClient(main.app, raise_server_exceptions=False)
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

    def run_job(module, filename, **parameters):
        response = run(module, filename, **parameters)
        assert response.status_code == 200, response.text
        job_id = response.json()["job_id"]
        return client.get(
            f"/api/modules/{module}/status/{job_id}"
        ).json()

    return SimpleNamespace(
        client=client,
        url=url,
        path=tmp_path / "test",
        upload=upload,
        run=run,
        run_job=run_job,
        file_names=lambda: [
            file["name"] for file in client.get(url).json()["files"]
        ],
    )
