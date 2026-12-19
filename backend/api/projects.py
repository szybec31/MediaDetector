"""Projekty i ich pliki."""

import re
import shutil
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

from fastapi import (
    APIRouter,
    BackgroundTasks,
    File,
    HTTPException,
    UploadFile,
)
from fastapi.responses import FileResponse

from schemas import Project, ProjectCreate, ProjectDetails
from services import projects
from services.module_jobs import has_active_jobs
from services.project_files import resolve_project_file

router = APIRouter(prefix="/api/projects", tags=["projects"])


def get_project_dir(project_id: int) -> Path:
    project_dir = projects.find_project_by_id(project_id)

    if project_dir is None:
        raise HTTPException(
            status_code=404, detail="Projekt nie istnieje."
        )

    return project_dir


def find_listed_file(project_dir: Path, filename: str) -> Path:
    """Zwraca plik, który jest na liście projektu i na dysku."""
    path = resolve_project_file(project_dir, filename)
    files = projects.load_project_info(project_dir).get("files", [])

    if not any(file.get("name") == filename for file in files):
        raise HTTPException(
            status_code=404, detail="Plik nie należy do tego projektu."
        )

    if not path.is_file():
        raise HTTPException(
            status_code=404, detail="Plik nie istnieje na dysku."
        )

    return path


@router.get("", response_model=list[Project])
def get_projects():
    return [info for _, info in projects.list_projects()]


@router.post("", response_model=Project, status_code=201)
def create_project(project_data: ProjectCreate):
    name = project_data.name.strip()

    if not name:
        raise HTTPException(
            status_code=400,
            detail="Nazwa projektu nie może być pusta.",
        )

    # Windows po cichu usuwa kropki z końca nazwy katalogu.
    if name.endswith(".") or not re.fullmatch(
        r"[a-zA-Z0-9ąćęłńóśźżĄĆĘŁŃÓŚŹŻ _.-]+", name
    ):
        raise HTTPException(
            status_code=400,
            detail="Nazwa projektu zawiera niedozwolone znaki.",
        )

    with projects.projects_lock:
        project = Project(
            id=projects.get_next_project_id(),
            name=name,
            created_at=datetime.now(),
        )
        project_dir = projects.PROJECTS_DIR / name

        try:
            project_dir.mkdir()
        except FileExistsError as error:
            raise HTTPException(
                status_code=409,
                detail="Projekt o takiej nazwie już istnieje.",
            ) from error

        projects.save_project_info(
            project_dir, project.model_dump(mode="json") | {"files": []}
        )

    return project


@router.get("/{project_id}", response_model=ProjectDetails)
def get_project(project_id: int):
    return projects.load_project_info(get_project_dir(project_id))


@router.delete("/{project_id}")
def delete_project(project_id: int):
    project_dir = get_project_dir(project_id)

    if has_active_jobs(project_id):
        raise HTTPException(
            status_code=409,
            detail=(
                "Projekt jest przetwarzany. "
                "Poczekaj na koniec zadania albo je anuluj."
            ),
        )

    shutil.rmtree(project_dir)

    return {"message": "Projekt został usunięty."}


@router.post("/{project_id}/files")
def upload_project_files(
    project_id: int,
    files: list[UploadFile] = File(...),
):
    project_dir = get_project_dir(project_id)

    # Najpierw sprawdzamy wszystkie pliki, dopiero potem zapisujemy.
    # Dzięki temu błędny plik nie zostawia połowy uploadu na dysku.
    uploads: dict[str, UploadFile] = {}

    for uploaded_file in files:
        filename = Path(uploaded_file.filename or "").name

        if not filename:
            continue

        content_type = uploaded_file.content_type or ""

        if not content_type.startswith(("audio/", "video/")):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Plik '{filename}' nie jest plikiem "
                    "audio ani video."
                ),
            )

        if filename in uploads or (project_dir / filename).exists():
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Plik o nazwie '{filename}' "
                    "już istnieje w projekcie."
                ),
            )

        uploads[filename] = uploaded_file

    if not uploads:
        raise HTTPException(
            status_code=400, detail="Nie przesłano żadnych plików."
        )

    saved_files = []
    created_paths = []

    try:
        for filename, uploaded_file in uploads.items():
            destination = project_dir / filename

            # Tryb "x" nie nadpisze pliku dodanego w międzyczasie.
            with destination.open("xb") as output_file:
                created_paths.append(destination)
                shutil.copyfileobj(uploaded_file.file, output_file)

            saved_files.append({
                "name": filename,
                "size": destination.stat().st_size,
                "type": uploaded_file.content_type,
                "source": "original",
            })

        projects.add_project_files(project_dir, saved_files)

    except (OSError, projects.ProjectStorageError) as error:
        for path in created_paths:
            path.unlink(missing_ok=True)

        raise HTTPException(
            status_code=500, detail="Nie udało się zapisać plików."
        ) from error

    return {"message": "Pliki zostały dodane.", "files": saved_files}


@router.get("/{project_id}/files/download-all")
def download_all_project_files(
    project_id: int,
    background_tasks: BackgroundTasks,
):
    project_dir = get_project_dir(project_id)
    info = projects.load_project_info(project_dir)
    paths = [
        path
        for file in info.get("files", [])
        if (path := project_dir / file["name"]).is_file()
    ]

    if not paths:
        raise HTTPException(
            status_code=404,
            detail="Nie znaleziono plików do pobrania.",
        )

    with tempfile.NamedTemporaryFile(
        delete=False, suffix=".zip"
    ) as temporary_file:
        zip_path = Path(temporary_file.name)

    try:
        # Filmy i dźwięk są już skompresowane, więc tylko je pakujemy.
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_STORED) as archive:
            for path in paths:
                archive.write(path, arcname=path.name)
    except OSError as error:
        zip_path.unlink(missing_ok=True)

        raise HTTPException(
            status_code=500,
            detail="Nie udało się przygotować archiwum ZIP.",
        ) from error

    background_tasks.add_task(zip_path.unlink, missing_ok=True)

    return FileResponse(
        path=zip_path,
        filename=f"{info['name']}.zip",
        media_type="application/zip",
    )


@router.get("/{project_id}/files/download/{filename}")
def download_project_file(project_id: int, filename: str):
    path = find_listed_file(get_project_dir(project_id), filename)

    return FileResponse(
        path=path,
        filename=path.name,
        media_type="application/octet-stream",
    )


@router.delete("/{project_id}/files/{filename}")
def delete_project_file(project_id: int, filename: str):
    project_dir = get_project_dir(project_id)
    path = resolve_project_file(project_dir, filename)

    with projects.projects_lock:
        info = projects.load_project_info(project_dir)
        files = info.get("files", [])
        remaining = [file for file in files if file.get("name") != filename]

        if len(remaining) == len(files):
            raise HTTPException(
                status_code=404,
                detail="Plik nie należy do tego projektu.",
            )

        try:
            # Wpis bez pliku na dysku też można usunąć z listy.
            path.unlink(missing_ok=True)
        except OSError as error:
            raise HTTPException(
                status_code=409,
                detail="Nie udało się usunąć pliku. Może być używany.",
            ) from error

        info["files"] = remaining
        projects.save_project_info(project_dir, info)

    return {"message": "Plik został usunięty.", "filename": filename}
