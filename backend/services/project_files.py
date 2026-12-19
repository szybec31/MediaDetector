from datetime import datetime
from pathlib import Path


class InvalidFilenameError(ValueError):
    """Nazwa pliku wskazuje poza katalog projektu."""


def resolve_project_file(project_path: Path, filename: str) -> Path:
    """
    Zwraca ścieżkę pliku leżącego bezpośrednio w katalogu projektu.

    Przyjmuje wyłącznie samą nazwę pliku, bez katalogów, dzięki czemu
    wartości takie jak "../../plik.mp4" nie wyjdą poza projekt.
    """
    if (
        not isinstance(filename, str)
        or filename in {"", ".", ".."}
        or "/" in filename
        or "\\" in filename
        or Path(filename).name != filename
    ):
        raise InvalidFilenameError(
            f"Nieprawidłowa nazwa pliku: {filename!r}"
        )

    return project_path / filename


def new_output_paths(
    project_path: Path,
    prefix: str,
    *suffixes: str,
) -> list[Path]:
    """
    Tworzy wolne nazwy plików wynikowych ze znacznikiem czasu.

    Pliki z jednego wywołania mają wspólną nazwę i różne rozszerzenia.
    """
    base = f"{prefix}_{datetime.now():%d-%m-%Y_%H-%M-%S}"
    name = base
    number = 2

    while True:
        paths = [project_path / f"{name}{suffix}" for suffix in suffixes]

        if not any(path.exists() for path in paths):
            return paths

        name = f"{base}_{number}"
        number += 1
