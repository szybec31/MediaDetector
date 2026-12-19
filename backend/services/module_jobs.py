"""
Kolejka zadań modułów.

Zadania wykonują się po kolei w jednym wątku, żeby kilka modeli naraz
nie przeciążyło karty graficznej. Historia jest zapisywana na dysku.
"""

import json
import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import datetime, timezone
from threading import RLock
from uuid import uuid4

from services.projects import PROJECTS_DIR, write_json

logger = logging.getLogger(__name__)

JOBS_FILE = PROJECTS_DIR / "jobs.json"
MAX_FINISHED_JOBS = 100
ACTIVE = {"pending", "running"}


class JobCancelled(Exception):
    """Użytkownik anulował zadanie."""


@dataclass
class ModuleJob:
    job_id: str
    module_id: str
    project_id: int
    filename: str
    created_at: str

    status: str = "pending"
    progress: float = 0.0
    message: str = "Zadanie czeka w kolejce."
    output_files: list[str] = field(default_factory=list)
    error: str | None = None


# report(postęp 0-1, opcjonalny komunikat)
Report = Callable[..., None]
Work = Callable[[Report], list[str]]

_jobs: dict[str, ModuleJob] = {}
_cancelled: set[str] = set()
_lock = RLock()
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="module-job")


def _save() -> None:
    finished = [
        job_id for job_id, job in _jobs.items() if job.status not in ACTIVE
    ]

    for job_id in finished[:-MAX_FINISHED_JOBS]:
        del _jobs[job_id]

    try:
        write_json(JOBS_FILE, [asdict(job) for job in _jobs.values()])
    except OSError:
        # Brak historii na dysku nie może przerwać przetwarzania.
        logger.exception("Nie udało się zapisać historii zadań.")


def load_jobs() -> None:
    """Wczytuje historię; zadania sprzed restartu oznacza jako przerwane."""
    try:
        data = json.loads(JOBS_FILE.read_text(encoding="utf-8"))
        names = {item.name for item in fields(ModuleJob)}
        jobs = [
            ModuleJob(**{k: v for k, v in job.items() if k in names})
            for job in data
        ]
    except FileNotFoundError:
        return
    except (OSError, ValueError, TypeError, AttributeError):
        logger.exception("Nie udało się wczytać historii zadań.")
        return

    with _lock:
        for job in jobs:
            if job.status in ACTIVE:
                job.status = "failed"
                job.message = "Zadanie zostało przerwane."
                job.error = "Serwer został zatrzymany w trakcie zadania."

            _jobs.setdefault(job.job_id, job)

        _save()


def submit_job(
    module_id: str,
    project_id: int,
    filename: str,
    work: Work,
) -> ModuleJob:
    job = ModuleJob(
        job_id=str(uuid4()),
        module_id=module_id,
        project_id=project_id,
        filename=filename,
        created_at=datetime.now(timezone.utc).isoformat(),
    )

    with _lock:
        _jobs[job.job_id] = job
        _save()
        snapshot = replace(job)

    _executor.submit(_run, job, work)
    return snapshot


def get_job(job_id: str) -> ModuleJob | None:
    with _lock:
        job = _jobs.get(job_id)
        return replace(job) if job else None


def list_jobs(
    project_id: int | None = None,
    module_id: str | None = None,
) -> list[ModuleJob]:
    """Zwraca zadania od najnowszego."""
    with _lock:
        return [
            replace(job)
            for job in reversed(_jobs.values())
            if project_id in (None, job.project_id)
            and module_id in (None, job.module_id)
        ]


def has_active_jobs(project_id: int) -> bool:
    return any(job.status in ACTIVE for job in list_jobs(project_id))


def cancel_job(job_id: str) -> ModuleJob | None:
    with _lock:
        job = _jobs.get(job_id)

        if job is None:
            return None

        if job.status == "pending":
            _finish(job, "cancelled", "Zadanie zostało anulowane.")
        elif job.status == "running":
            # Wątek zadania zauważy to przy najbliższym raporcie postępu.
            _cancelled.add(job_id)
            job.message = "Anulowanie zadania..."

        return replace(job)


def cancel_all_jobs() -> None:
    for job in list_jobs():
        if job.status in ACTIVE:
            cancel_job(job.job_id)


def _finish(job: ModuleJob, status: str, message: str, **changes) -> None:
    with _lock:
        job.status = status
        job.message = message

        for name, value in changes.items():
            setattr(job, name, value)

        _cancelled.discard(job.job_id)
        _save()


def _run(job: ModuleJob, work: Work) -> None:
    with _lock:
        if job.status != "pending":
            return

        job.status = "running"
        job.message = "Uruchamianie modułu..."
        _save()

    def report(progress: float, message: str | None = None) -> None:
        with _lock:
            if job.job_id in _cancelled:
                raise JobCancelled

            job.progress = min(max(progress, 0.0), 1.0)

            if message is not None:
                job.message = message

    try:
        output_files = work(report)
    except JobCancelled:
        _finish(job, "cancelled", "Zadanie zostało anulowane.")
    except Exception as error:
        logger.exception("Moduł %s zakończył się błędem.", job.module_id)
        _finish(
            job, "failed", "Moduł zakończył się błędem.",
            error=str(error) or type(error).__name__,
        )
    else:
        _finish(
            job, "completed", "Przetwarzanie zakończone.",
            progress=1.0, output_files=output_files,
        )
