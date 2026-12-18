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
