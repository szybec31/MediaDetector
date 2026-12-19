"""Przechowywanie projektów w katalogach z plikiem project_info.json."""

import json
from pathlib import Path
from threading import RLock

PROJECTS_DIR = Path(__file__).resolve().parents[2] / "data"
PROJECTS_DIR.mkdir(parents=True, exist_ok=True)

INFO_FILENAME = "project_info.json"

MEDIA_TYPES = {
    ".txt": "text/plain",
    ".json": "application/json",
    ".srt": "application/x-subrip",
    ".mp4": "video/mp4",
    ".m4a": "audio/mp4",
    ".wav": "audio/wav",
}

# Chroni sekwencje "odczytaj, zmień, zapisz" przed równoległymi żądaniami.
projects_lock = RLock()


class ProjectStorageError(RuntimeError):
    """Nie można odczytać lub zapisać informacji o projekcie."""


def write_json(path: Path, data) -> None:
    """Zapisuje JSON tak, by przerwany zapis nie uszkodził pliku."""
    temp_file = path.with_name(f"{path.name}.tmp")

    with temp_file.open("w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)

    temp_file.replace(path)


def load_project_info(project_dir: Path) -> dict:
    try:
        return json.loads(
            (project_dir / INFO_FILENAME).read_text(encoding="utf-8")
        )
    except (OSError, ValueError) as error:
        raise ProjectStorageError(
            "Nie można odczytać informacji o projekcie."
        ) from error


def save_project_info(project_dir: Path, project_info: dict) -> None:
    try:
        write_json(project_dir / INFO_FILENAME, project_info)
    except OSError as error:
        raise ProjectStorageError(
            "Nie można zapisać informacji o projekcie."
        ) from error


def list_projects() -> list[tuple[Path, dict]]:
    """Zwraca poprawne projekty; uszkodzony nie blokuje pozostałych."""
    projects = []

    for project_dir in PROJECTS_DIR.iterdir():
        if not (project_dir / INFO_FILENAME).is_file():
            continue

        try:
            projects.append((project_dir, load_project_info(project_dir)))
        except ProjectStorageError:
            continue

    return projects


def find_project_by_id(project_id: int) -> Path | None:
    return next(
        (
            project_dir
            for project_dir, info in list_projects()
            if info.get("id") == project_id
        ),
        None,
    )


def get_next_project_id() -> int:
    return 1 + max(
        (
            info["id"]
            for _, info in list_projects()
            if isinstance(info.get("id"), int)
        ),
        default=0,
    )


def add_project_files(project_dir: Path, files: list[dict]) -> None:
    with projects_lock:
        info = load_project_info(project_dir)
        existing = info.setdefault("files", [])
        names = {file.get("name") for file in existing}
        existing.extend(
            file for file in files if file["name"] not in names
        )
        save_project_info(project_dir, info)


def add_result_files(project_dir: Path, paths: list[Path]) -> None:
    add_project_files(project_dir, [
        {
            "name": path.name,
            "size": path.stat().st_size,
            "type": MEDIA_TYPES.get(
                path.suffix.lower(), "application/octet-stream"
            ),
            "source": "result",
        }
        for path in paths
    ])
