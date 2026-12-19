import json
from threading import Event

import pytest

from modules import registry
from services import module_jobs


@pytest.fixture
def slow_module(project, monkeypatch):
    """Moduł, który pracuje do anulowania."""
    started = Event()

    def run(context):
        while True:
            context.report(0.5, "Praca...")
            started.set()
            started.wait(0.01)

    monkeypatch.setitem(
        registry.MODULES, "slow",
        registry.ModuleSpec(run, frozenset({".mp4"})),
    )
    (project.path / "a.mp4").write_bytes(b"x")

    def start():
        return project.run("slow", "a.mp4").json()["job_id"]

    return start


def test_jobs_run_one_at_a_time_and_can_be_cancelled(project, slow_module):
    first, second = slow_module(), slow_module()
    project.wait(first, "running")

    assert project.wait(second, "pending")
    assert project.client.post(
        f"/api/jobs/{second}/cancel"
    ).json()["status"] == "cancelled"

    project.client.post(f"/api/jobs/{first}/cancel")
    assert project.wait(first)["status"] == "cancelled"
    assert project.client.get(
        f"/api/jobs/{second}"
    ).json()["status"] == "cancelled"


def test_active_job_can_be_found_after_page_refresh(project, slow_module):
    job_id = slow_module()
    project.wait(job_id, "running")

    def find(**params):
        response = project.client.get("/api/jobs", params=params)
        return [job["job_id"] for job in response.json()]

    assert find(project_id=project.id, module_id="slow") == [job_id]
    assert find(project_id=project.id, module_id="other") == []
    assert find(project_id=999) == []


def test_project_with_active_job_cannot_be_deleted(project, slow_module):
    job_id = slow_module()
    project.wait(job_id, "running")

    assert project.client.delete(project.url).status_code == 409

    project.client.post(f"/api/jobs/{job_id}/cancel")
    project.wait(job_id)

    assert project.client.delete(project.url).status_code == 200


def test_history_survives_restart(project, slow_module):
    job_id = slow_module()
    project.wait(job_id, "running")
    saved = module_jobs.JOBS_FILE.read_text(encoding="utf-8")
    project.client.post(f"/api/jobs/{job_id}/cancel")
    project.wait(job_id)

    # Stan z dysku w chwili nagłego zatrzymania serwera.
    module_jobs._jobs.clear()
    module_jobs.JOBS_FILE.write_text(saved, encoding="utf-8")
    module_jobs.load_jobs()

    job = module_jobs.get_job(job_id)
    assert job.status == "failed"
    assert "zatrzymany" in job.error


def test_damaged_history_does_not_block_start():
    module_jobs.JOBS_FILE.write_text("{", encoding="utf-8")

    module_jobs.load_jobs()

    assert module_jobs.list_jobs() == []


def test_old_jobs_are_removed(monkeypatch):
    monkeypatch.setattr(module_jobs, "MAX_FINISHED_JOBS", 2)

    for _ in range(4):
        module_jobs.submit_job("m", 1, "a", lambda report: [])

    module_jobs._executor.submit(lambda: None).result(timeout=10)

    assert len(module_jobs.list_jobs()) == 2
    assert len(json.loads(
        module_jobs.JOBS_FILE.read_text(encoding="utf-8")
    )) == 2
