"""Profile osób zapisane w backend/profiles/profiles.json."""

import json
from pathlib import Path
from threading import RLock

from services.projects import write_json

PROFILES_DIR = Path(__file__).resolve().parents[1] / "profiles"

# Chroni sekwencje "odczytaj, zmień, zapisz" przed równoległymi żądaniami.
profiles_lock = RLock()


class ProfileStorageError(RuntimeError):
    """Nie można odczytać lub zapisać profili."""


def load_profiles_data() -> dict:
    path = PROFILES_DIR / "profiles.json"

    try:
        content = path.read_text(encoding="utf-8").strip()
        data = json.loads(content) if content else {}
    except FileNotFoundError:
        data = {}
    except (OSError, ValueError) as error:
        raise ProfileStorageError(
            "Nie można odczytać pliku profiles.json. "
            "Nie został automatycznie nadpisany."
        ) from error

    if not isinstance(data, dict) or not isinstance(
        data.setdefault("profiles", []), list
    ):
        raise ProfileStorageError("Nieprawidłowa struktura profiles.json.")

    data.setdefault("version", 1)

    # W starszym pliku może nie być next_profile_id.
    if not isinstance(data.get("next_profile_id"), int):
        data["next_profile_id"] = 1 + max(
            (profile["id"] for profile in data["profiles"]), default=0
        )

    return data


def save_profiles_data(data: dict) -> None:
    try:
        PROFILES_DIR.mkdir(parents=True, exist_ok=True)
        write_json(PROFILES_DIR / "profiles.json", data)
    except OSError as error:
        raise ProfileStorageError(
            "Nie można zapisać pliku profiles.json."
        ) from error
