"""Profile osób i zdjęcia używane do rozpoznawania twarzy."""

import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse

from schemas import ProfileName
from services import profiles
from services.face_recognition import (
    FACE_MODEL_NAME,
    generate_face_embedding,
    get_face_analyzer,
)
from services.project_files import resolve_project_file

router = APIRouter(prefix="/api/profiles", tags=["profiles"])

PHOTO_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
MAX_PHOTO_SIZE = 15 * 1024 * 1024


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def make_safe_name(name: str) -> str:
    """Uproszczona nazwa do nazw plików zdjęć."""
    # NFKD nie rozkłada litery "ł".
    normalized = unicodedata.normalize(
        "NFKD", name.replace("ł", "l").replace("Ł", "L")
    )
    ascii_name = normalized.encode("ascii", "ignore").decode("ascii")
    safe_name = re.sub(r"[^a-zA-Z0-9]+", "_", ascii_name)
    return safe_name.strip("_").lower() or "profil"


def public_photo(photo: dict) -> dict:
    """Zdjęcie bez embeddingu, który jest daną biometryczną."""
    return {
        "id": photo.get("id"),
        "filename": photo.get("filename", ""),
        "uploaded_at": photo.get("uploaded_at"),
        "embedding_status": (photo.get("embedding") or {}).get("status"),
    }


def public_profile(profile: dict) -> dict:
    return {
        "id": profile.get("id"),
        "name": profile.get("name", ""),
        "created_at": profile.get("created_at"),
        "photos": [
            public_photo(photo) for photo in profile.get("photos", [])
        ],
    }


def find_profile(data: dict, profile_id: int) -> dict:
    for profile in data["profiles"]:
        if profile.get("id") == profile_id:
            return profile

    raise HTTPException(
        status_code=404, detail="Nie znaleziono profilu."
    )


def validate_name(
    data: dict,
    name: str,
    profile_id: int | None = None,
) -> str:
    """Porządkuje nazwę i sprawdza, czy nie należy do innego profilu."""
    cleaned = " ".join(name.split())

    if not cleaned:
        raise HTTPException(
            status_code=422, detail="Nazwa profilu nie może być pusta."
        )

    if any(
        profile.get("id") != profile_id
        and profile.get("name", "").casefold() == cleaned.casefold()
        for profile in data["profiles"]
    ):
        raise HTTPException(
            status_code=409,
            detail="Profil o takiej nazwie już istnieje.",
        )

    return cleaned


def read_photo(upload: UploadFile) -> tuple[str, bytes]:
    """Sprawdza przesłane zdjęcie; zwraca rozszerzenie i zawartość."""
    name = upload.filename or ""
    extension = Path(name).suffix.lower()

    if extension not in PHOTO_EXTENSIONS or not (
        upload.content_type or ""
    ).startswith("image/"):
        raise HTTPException(
            status_code=400,
            detail=(
                f"Nieobsługiwany format pliku: {name}. "
                "Dozwolone formaty: JPG, PNG, WEBP."
            ),
        )

    content = upload.file.read(MAX_PHOTO_SIZE + 1)

    if not content:
        raise HTTPException(
            status_code=400, detail=f"Plik jest pusty: {name}"
        )

    if len(content) > MAX_PHOTO_SIZE:
        raise HTTPException(
            status_code=413, detail=f"Plik przekracza limit 15 MB: {name}"
        )

    return extension, content


@router.get("")
def get_profiles():
    return {
        "profiles": [
            public_profile(profile)
            for profile in profiles.load_profiles_data()["profiles"]
        ]
    }


@router.post("", status_code=201)
def create_profile(request: ProfileName):
    with profiles.profiles_lock:
        data = profiles.load_profiles_data()
        name = validate_name(data, request.name)
        # Numer rośnie zawsze, więc ID usuniętego profilu nie wraca.
        profile_id = data["next_profile_id"]
        data["next_profile_id"] = profile_id + 1
        profile = {
            "id": profile_id,
            "name": name,
            "safe_name": make_safe_name(name),
            "created_at": now_iso(),
            "photos": [],
        }
        data["profiles"].append(profile)
        profiles.save_profiles_data(data)

    return public_profile(profile)


@router.patch("/{profile_id}")
def update_profile(profile_id: int, request: ProfileName):
    with profiles.profiles_lock:
        data = profiles.load_profiles_data()
        profile = find_profile(data, profile_id)
        profile["name"] = validate_name(data, request.name, profile_id)
        profile["safe_name"] = make_safe_name(profile["name"])
        profiles.save_profiles_data(data)

    return public_profile(profile)


@router.delete("/{profile_id}")
def delete_profile(profile_id: int):
    with profiles.profiles_lock:
        data = profiles.load_profiles_data()
        profile = find_profile(data, profile_id)

        for photo in profile.get("photos", []):
            delete_photo_file(photo)

        data["profiles"].remove(profile)
        profiles.save_profiles_data(data)

    return {
        "message": "Profil został usunięty.",
        "profile_id": profile_id,
    }


def delete_photo_file(photo: dict) -> None:
    path = resolve_project_file(
        profiles.PROFILES_DIR, photo.get("filename")
    )

    try:
        path.unlink(missing_ok=True)
    except OSError as error:
        raise HTTPException(
            status_code=500,
            detail=f"Nie można usunąć zdjęcia: {path.name}",
        ) from error


@router.post("/{profile_id}/photos", status_code=201)
def add_profile_photos(
    profile_id: int,
    files: list[UploadFile] = File(...),
):
    photos = [read_photo(upload) for upload in files]
    analyzer = get_face_analyzer()
    saved_paths = []
    added = []

    with profiles.profiles_lock:
        data = profiles.load_profiles_data()
        profile = find_profile(data, profile_id)
        existing = profile.setdefault("photos", [])
        photo_id = profile.get("next_photo_id") or 1 + max(
            (photo["id"] for photo in existing), default=0
        )

        try:
            for extension, content in photos:
                safe_name = make_safe_name(profile["name"])
                path = profiles.PROFILES_DIR / (
                    f"{safe_name}_{profile_id}_{photo_id}{extension}"
                )
                saved_paths.append(path)
                path.write_bytes(content)
                added.append({
                    "id": photo_id,
                    "filename": path.name,
                    "uploaded_at": now_iso(),
                    "embedding": {
                        "model": FACE_MODEL_NAME,
                        "model_version": None,
                        "vector": generate_face_embedding(path, analyzer),
                        "status": "ready",
                    },
                })
                photo_id += 1

            existing.extend(added)
            profile["next_photo_id"] = photo_id
            profiles.save_profiles_data(data)

        except Exception as error:
            for path in saved_paths:
                path.unlink(missing_ok=True)

            # ValueError opisuje problem ze zdjęciem, np. brak twarzy.
            if isinstance(error, ValueError):
                raise HTTPException(
                    status_code=400, detail=str(error)
                ) from error

            raise

    return {
        "message": "Zdjęcia zostały dodane.",
        "profile_id": profile_id,
        "photos": [public_photo(photo) for photo in added],
    }


@router.delete("/{profile_id}/photos/{photo_id}")
def delete_profile_photo(profile_id: int, photo_id: int):
    with profiles.profiles_lock:
        data = profiles.load_profiles_data()
        profile = find_profile(data, profile_id)
        photo = next(
            (
                photo
                for photo in profile.get("photos", [])
                if photo.get("id") == photo_id
            ),
            None,
        )

        if photo is None:
            raise HTTPException(
                status_code=404, detail="Nie znaleziono zdjęcia."
            )

        delete_photo_file(photo)
        profile["photos"].remove(photo)
        profiles.save_profiles_data(data)

    return {
        "message": "Zdjęcie zostało usunięte.",
        "profile_id": profile_id,
        "photo_id": photo_id,
    }


@router.get("/photos/{filename}")
def get_profile_photo(filename: str):
    path = resolve_project_file(profiles.PROFILES_DIR, filename)

    # W tym samym katalogu leży profiles.json z embeddingami.
    if path.suffix.lower() not in PHOTO_EXTENSIONS or not path.is_file():
        raise HTTPException(
            status_code=404, detail="Nie znaleziono zdjęcia."
        )

    return FileResponse(path)
