"""Uruchamianie modułów oraz podgląd i anulowanie zadań."""

from pathlib import Path

from fastapi import APIRouter, HTTPException

from modules.registry import MODULES, JobContext
from schemas import ModuleJobStatus, ModuleRunRequest
from services import module_jobs
from services.project_files import resolve_project_file
from services.projects import add_result_files, find_project_by_id

router = APIRouter(prefix="/api", tags=["modules"])


def find_input_file(
    project_path: Path,
    filename: str,
    extensions: frozenset[str],
) -> Path:
    path = resolve_project_file(project_path, filename)

    if not path.is_file():
        raise HTTPException(
            status_code=404,
            detail=f"Nie znaleziono pliku: {filename}",
        )

    if path.suffix.lower() not in extensions:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Moduł nie obsługuje pliku {filename}. "
                f"Dozwolone formaty: {', '.join(sorted(extensions))}."
            ),
        )

    return path


@router.post("/modules/{module_id}/run", response_model=ModuleJobStatus)
def run_module(module_id: str, request: ModuleRunRequest):
    module = MODULES.get(module_id)

    if module is None:
        raise HTTPException(
            status_code=404, detail="Nie znaleziono modułu."
        )

    project_path = find_project_by_id(request.project_id)

    if project_path is None:
        raise HTTPException(
            status_code=404, detail="Nie znaleziono projektu."
        )

    input_file = find_input_file(
        project_path, request.filename, module.extensions
    )
    files = {}

    for name, extensions in module.file_parameters.items():
        filename = request.parameters.get(name)

        if not filename:
            raise HTTPException(
                status_code=400,
                detail=f"Nie wskazano wymaganego pliku ({name}).",
            )

        files[name] = find_input_file(project_path, filename, extensions)

    def work(report) -> list[str]:
        outputs = module.run(JobContext(
            project_path, input_file, request.parameters, files, report
        ))
        add_result_files(project_path, outputs)
        return [path.name for path in outputs]

    return module_jobs.submit_job(
        module_id, request.project_id, input_file.name, work
    )


@router.get("/jobs", response_model=list[ModuleJobStatus])
def get_jobs(project_id: int | None = None, module_id: str | None = None):
    return module_jobs.list_jobs(project_id, module_id)


@router.get("/jobs/{job_id}", response_model=ModuleJobStatus)
def get_job(job_id: str):
    job = module_jobs.get_job(job_id)

    if job is None:
        raise HTTPException(
            status_code=404, detail="Nie znaleziono zadania."
        )

    return job


@router.post("/jobs/{job_id}/cancel", response_model=ModuleJobStatus)
def cancel_job(job_id: str):
    job = module_jobs.cancel_job(job_id)

    if job is None:
        raise HTTPException(
            status_code=404, detail="Nie znaleziono zadania."
        )

    return job
