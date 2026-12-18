from pathlib import Path
from typing import Any
from services.face_recognition import get_face_analyzer
from services.module_jobs import update_job
from services.project_files import resolve_project_file

from modules.transcription import transcribe_audio
from modules.detect_filter_words import detect_filter_words
from modules.censor_transcription import censor_transcription

from main import load_project_info, save_project_info


def run_transcription_job(
    *,
    job_id: str,
    project_path: Path,
    input_file: Path,
    parameters: dict[str, Any],
) -> None:
    try:
        update_job(
            job_id,
            status="running",
            progress=0.0,
            message="Ładowanie modelu Whisper...",
        )

        def progress_callback(progress: float) -> None:
            update_job(
                job_id,
                status="running",
                progress=progress,
                message="Trwa transkrypcja...",
            )

        output_paths = transcribe_audio(
            project_path=project_path,
            input_file=input_file,
            progress_callback=progress_callback,
            language=parameters.get("language", "pl"),
            beam_size=int(parameters.get("beam_size", 5)),
            vad_filter=bool(parameters.get("vad_filter", True)),
            word_timestamps=bool(
                parameters.get("word_timestamps", True)
            ),
        )

        # ---------------------------------------------------------
        # Dodanie plików wynikowych do project_info.json
        # ---------------------------------------------------------

        project_info = load_project_info(project_path)

        existing_files = project_info.get("files", [])

        existing_names = {
            file_entry.get("name")
            for file_entry in existing_files
        }

        for output_path in output_paths:
            if output_path.name in existing_names:
                continue

            existing_files.append(
                {
                    "name": output_path.name,
                    "size": output_path.stat().st_size,
                    "type": (
                        "text/plain"
                        if output_path.suffix.lower() == ".txt"
                        else "application/json"
                    ),
                    "source": "result",
                }
            )

        project_info["files"] = existing_files

        save_project_info(
            project_path,
            project_info,
        )

        # ---------------------------------------------------------
        # Zakończenie zadania
        # ---------------------------------------------------------

        update_job(
            job_id,
            status="completed",
            progress=1.0,
            message="Transkrypcja zakończona.",
            output_files=[
                output_path.name
                for output_path in output_paths
            ],
        )

    except Exception as error:
        update_job(
            job_id,
            status="failed",
            progress=0.0,
            message="Transkrypcja zakończyła się błędem.",
            error=str(error),
        )


def run_filter_words_job(
    *,
    job_id: str,
    project_path: Path,
    input_file: Path,
    parameters: dict[str, Any],
) -> None:

    try:
        update_job(
            job_id,
            status="running",
            progress=0.0,
            message="Wczytywanie transkrypcji...",
        )

        update_job(
            job_id,
            status="running",
            progress=0.2,
            message="Wczytywanie słownika...",
        )

        output_file = detect_filter_words(
            project_path=project_path,
            transcription_file=input_file,
        )

        update_job(
            job_id,
            status="running",
            progress=0.9,
            message="Zapisywanie wyników...",
        )

        # ------------------------------------------------------
        # Dodanie wyniku do project_info.json
        # ------------------------------------------------------

        # Te funkcje powinny pochodzić z istniejącego
        # modułu obsługi projektów.

        project_info = load_project_info(
            project_path
        )

        files = project_info.get(
            "files",
            []
        )

        existing_names = {
            file_entry.get("name")
            for file_entry in files
        }

        if output_file.name not in existing_names:

            files.append(
                {
                    "name": output_file.name,
                    "size": output_file.stat().st_size,
                    "type": "application/json",
                    "source": "result",
                }
            )

        project_info["files"] = files

        save_project_info(
            project_path,
            project_info,
        )

        update_job(
            job_id,
            status="completed",
            progress=1.0,
            message="Wykrywanie słów zakończone.",
            output_files=[
                output_file.name
            ],
        )

    except Exception as error:

        update_job(
            job_id,
            status="failed",
            progress=0.0,
            message="Wykrywanie słów zakończyło się błędem.",
            error=str(error),
        )
def run_censor_transcription_job(
    *,
    job_id: str,
    project_path: Path,
    input_file: Path,
    parameters: dict[str, Any],
) -> None:
    try:
        update_job(
            job_id,
            status="running",
            progress=0.0,
            message="Wczytywanie transkrypcji...",
        )

        detected_words_filename = parameters.get(
            "detected_words_file"
        )

        if not detected_words_filename:
            raise ValueError(
                "Nie wskazano pliku z wykrytymi słowami."
            )

        detected_words_file = (
            resolve_project_file(project_path, detected_words_filename)
        )

        if not detected_words_file.exists():
            raise FileNotFoundError(
                "Nie znaleziono pliku z wykrytymi słowami: "
                f"{detected_words_filename}"
            )

        update_job(
            job_id,
            status="running",
            progress=0.3,
            message="Zamiana wykrytych słów na gwiazdki...",
        )

        output_files = censor_transcription(
            project_path=project_path,
            transcription_file=input_file,
            detected_words_file=detected_words_file,
        )

        update_job(
            job_id,
            status="running",
            progress=0.9,
            message="Zapisywanie wyników...",
        )

        # ------------------------------------------------------
        # Dodanie wyników do project_info.json
        # ------------------------------------------------------

        project_info = load_project_info(
            project_path
        )

        files = project_info.get(
            "files",
            []
        )

        existing_names = {
            file_entry.get("name")
            for file_entry in files
        }

        for output_file in output_files:
            if output_file.name not in existing_names:
                files.append(
                    {
                        "name": output_file.name,
                        "size": output_file.stat().st_size,
                        "type": (
                            "text/plain"
                            if output_file.suffix.lower() == ".txt"
                            else "application/json"
                        ),
                        "source": "result",
                    }
                )

        project_info["files"] = files

        save_project_info(
            project_path,
            project_info,
        )

        update_job(
            job_id,
            status="completed",
            progress=1.0,
            message="Transkrypcja została ocenzurowana.",
            output_files=[
                output_file.name
                for output_file in output_files
            ],
        )

    except Exception as error:
        update_job(
            job_id,
            status="failed",
            progress=0.0,
            message="Cenzurowanie transkrypcji zakończyło się błędem.",
            error=str(error),
        )


from modules.subtitles import add_subtitles

def run_add_subtitles_job(
    *,
    job_id: str,
    project_path: Path,
    input_file: Path,
    parameters: dict[str, Any],
) -> None:

    try:
        update_job(
            job_id,
            status="running",
            progress=0.0,
            message="Wczytywanie ustawień napisów...",
        )

        transcription_filename = parameters.get(
            "transcription_file"
        )

        if not transcription_filename:
            raise ValueError(
                "Nie wskazano pliku transkrypcji."
            )

        transcription_file = (
            resolve_project_file(project_path, transcription_filename)
        )

        if not transcription_file.exists():
            raise FileNotFoundError(
                "Nie znaleziono pliku transkrypcji: "
                f"{transcription_filename}"
            )

        if transcription_file.suffix.lower() != ".json":
            raise ValueError(
                "Plik transkrypcji musi być plikiem JSON."
            )

        font_size = int(
            parameters.get(
                "font_size",
                24,
            )
        )

        font_color = str(
            parameters.get(
                "font_color",
                "#FFFFFF",
            )
        )

        update_job(
            job_id,
            status="running",
            progress=0.1,
            message="Generowanie napisów...",
        )

        output_file, srt_file = add_subtitles(
            project_path=project_path,
            video_file=input_file,
            transcription_file=transcription_file,
            font_size=font_size,
            font_color=font_color,
            progress_callback=lambda progress: update_job(
                job_id,
                status="running",
                progress=progress,
                message="Wtapianie napisów do filmu...",
            ),
        )

        update_job(
            job_id,
            status="running",
            progress=0.9,
            message="Zapisywanie wyniku...",
        )

        project_info = load_project_info(
            project_path
        )

        files = project_info.get(
            "files",
            []
        )

        existing_names = {
            file_entry.get("name")
            for file_entry in files
        }

        result_files = [ ( output_file, "video/mp4", ), ( srt_file, "application/x-subrip", ), ]
        for file_path, file_type in result_files:
            if file_path.name not in existing_names:
                files.append(
                    {
                        "name": file_path.name,
                        "size": file_path.stat().st_size,
                        "type": file_type,
                        "source": "result",
                    }
                )

        project_info["files"] = files

        save_project_info(
            project_path,
            project_info,
        )

        update_job(
            job_id,
            status="completed",
            progress=1.0,
            message="Napisy zostały dodane do filmu.",
            output_files=[
                srt_file.name,
                output_file.name
            ],
        )

    except Exception as error:

        update_job(
            job_id,
            status="failed",
            progress=0.0,
            message=(
                "Dodawanie napisów "
                "zakończyło się błędem."
            ),
            error=str(error),
        )


from modules.mute_detected_words import (
    mute_detected_words,
)


def run_mute_detected_words_job(
    *,
    job_id: str,
    project_path: Path,
    input_file: Path,
    parameters: dict[str, Any],
) -> None:

    try:
        # ==================================================
        # START
        # ==================================================

        update_job(
            job_id,
            status="running",
            progress=0.0,
            message="Wczytywanie ustawień wyciszania...",
        )

        # ==================================================
        # PLIK DETECTED WORDS
        # ==================================================

        detected_words_filename = parameters.get(
            "detected_words_file"
        )

        if not detected_words_filename:
            raise ValueError(
                "Nie wskazano pliku wykrytych słów."
            )

        detected_words_file = (
            resolve_project_file(project_path, detected_words_filename)
        )

        if not detected_words_file.exists():
            raise FileNotFoundError(
                "Nie znaleziono pliku wykrytych słów: "
                f"{detected_words_filename}"
            )

        if detected_words_file.suffix.lower() != ".json":
            raise ValueError(
                "Plik wykrytych słów musi być plikiem JSON."
            )

        # ==================================================
        # PLIK WEJŚCIOWY
        # ==================================================

        if not input_file.exists():
            raise FileNotFoundError(
                "Nie znaleziono pliku wejściowego:\n"
                f"{input_file}"
            )

        # ==================================================
        # WYLICZANIE / PRZETWARZANIE
        # ==================================================

        update_job(
            job_id,
            status="running",
            progress=0.05,
            message="Wyciszanie wykrytych słów...",
        )

        output_file = mute_detected_words(
            project_path=project_path,
            input_file=input_file,
            detected_words_file=detected_words_file,
            progress_callback=lambda progress: update_job(
                job_id,
                status="running",
                progress=progress,
                message="Wyciszanie wykrytych słów...",
            ),
        )

        # ==================================================
        # ZAPIS DO PROJECT_INFO
        # ==================================================

        update_job(
            job_id,
            status="running",
            progress=0.95,
            message="Zapisywanie wyniku...",
        )

        project_info = load_project_info(
            project_path
        )

        files = project_info.get(
            "files",
            []
        )

        existing_names = {
            file_entry.get("name")
            for file_entry in files
        }

        # ==================================================
        # TYP PLIKU
        # ==================================================

        if output_file.suffix.lower() == ".mp4":
            output_type = "video/mp4"

        elif output_file.suffix.lower() == ".wav":
            output_type = "audio/wav"

        else:
            output_type = "application/octet-stream"

        # ==================================================
        # DODANIE WYNIKU
        # ==================================================

        if output_file.name not in existing_names:

            files.append(
                {
                    "name": output_file.name,
                    "size": output_file.stat().st_size,
                    "type": output_type,
                    "source": "result",
                }
            )

        project_info["files"] = files

        save_project_info(
            project_path,
            project_info,
        )

        # ==================================================
        # ZAKOŃCZENIE
        # ==================================================

        update_job(
            job_id,
            status="completed",
            progress=1.0,
            message="Wykryte słowa zostały wyciszone.",
            output_files=[
                output_file.name
            ],
        )

    except Exception as error:

        update_job(
            job_id,
            status="failed",
            progress=0.0,
            message=(
                "Wyciszanie wykrytych słów "
                "zakończyło się błędem."
            ),
            error=str(error),
        )

from modules.split_media import split_media
def run_split_media_job(
    *,
    job_id: str,
    project_path: Path,
    input_file: Path,
    parameters: dict[str, Any],
) -> None:

    try:
        update_job(
            job_id,
            status="running",
            progress=0.05,
            message="Rozdzielanie audio i video...",
        )

        if not input_file.exists():
            raise FileNotFoundError(
                "Nie znaleziono pliku wejściowego:\n"
                f"{input_file}"
            )

        update_job(
            job_id,
            status="running",
            progress=0.10,
            message="Wyodrębnianie strumieni...",
        )

        video_output, audio_output = split_media(
            project_path=project_path,
            input_file=input_file,
        )

        update_job(
            job_id,
            status="running",
            progress=0.90,
            message="Zapisywanie informacji o plikach...",
        )

        project_info = load_project_info(project_path)
        files = project_info.get("files", [])

        existing_names = {
            file_entry.get("name")
            for file_entry in files
        }

        result_files = [
            (video_output, "video/mp4"),
            (audio_output, "audio/mp4"),
        ]

        output_files = []

        for file_path, file_type in result_files:
            if file_path.name not in existing_names:
                files.append({
                    "name": file_path.name,
                    "size": file_path.stat().st_size,
                    "type": file_type,
                    "source": "result",
                })

            output_files.append(file_path.name)

        project_info["files"] = files

        save_project_info(
            project_path,
            project_info,
        )

        update_job(
            job_id,
            status="completed",
            progress=1.0,
            message="Audio i video zostały rozdzielone.",
            output_files=output_files,
        )

    except Exception as error:
        update_job(
            job_id,
            status="failed",
            progress=0.0,
            message="Rozdzielanie audio i video zakończyło się błędem.",
            error=str(error),
        )


from modules.merge_media import merge_media


def run_merge_media_job(
    *,
    job_id: str,
    project_path: Path,
    input_file: Path,
    parameters: dict[str, Any],
) -> None:

    try:
        update_job(
            job_id,
            status="running",
            progress=0.05,
            message="Wczytywanie ustawień łączenia...",
        )

        audio_filename = parameters.get(
            "audio_file"
        )

        if not audio_filename:
            raise ValueError(
                "Nie wskazano pliku audio."
            )

        audio_file = (
            resolve_project_file(project_path, audio_filename)
        )

        if not input_file.exists():
            raise FileNotFoundError(
                "Nie znaleziono pliku video:\n"
                f"{input_file}"
            )

        if not audio_file.exists():
            raise FileNotFoundError(
                "Nie znaleziono pliku audio:\n"
                f"{audio_file}"
            )

        update_job(
            job_id,
            status="running",
            progress=0.10,
            message="Łączenie video i audio...",
        )

        output_file = merge_media(
            project_path=project_path,
            video_file=input_file,
            audio_file=audio_file,
        )

        update_job(
            job_id,
            status="running",
            progress=0.90,
            message="Zapisywanie informacji o pliku...",
        )

        project_info = load_project_info(
            project_path
        )

        files = project_info.get(
            "files",
            []
        )

        existing_names = {
            file_entry.get("name")
            for file_entry in files
        }

        if output_file.name not in existing_names:
            files.append({
                "name": output_file.name,
                "size": output_file.stat().st_size,
                "type": "video/mp4",
                "source": "result",
            })

        project_info["files"] = files

        save_project_info(
            project_path,
            project_info,
        )

        update_job(
            job_id,
            status="completed",
            progress=1.0,
            message="Video i audio zostały połączone.",
            output_files=[
                output_file.name
            ],
        )

    except Exception as error:
        update_job(
            job_id,
            status="failed",
            progress=0.0,
            message="Łączenie video i audio zakończyło się błędem.",
            error=str(error),
        )

import json
from pathlib import Path
from typing import Any

from modules.face_blur import (
    get_parameters,
    selective_face_blur,
    load_profile_embeddings,
)


def load_selected_profiles(
    profiles_file: Path,
    selected_profile_ids: list[str | int],
) -> list[dict]:
    with profiles_file.open("r", encoding="utf-8") as file:
        data = json.load(file)

    profiles = data.get("profiles", [])

    selected_ids = {str(profile_id) for profile_id in selected_profile_ids}

    references = []

    for profile in profiles:
        if str(profile.get("id")) not in selected_ids:
            continue

        references.extend(load_profile_embeddings(profile))

    if not references:
        raise ValueError(
            "Nie znaleziono embeddingów wybranych profili."
        )

    return references

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
PROFILES_FILE = BASE_DIR / "profiles" / "profiles.json"

def run_face_blur_job(
    *,
    job_id: str,
    project_path: Path,
    input_file: Path,
    parameters: dict[str, Any],
) -> None:
    try:
        update_job(
            job_id,
            status="running",
            progress=0.05,
            message="Wczytywanie ustawień rozpoznawania twarzy...",
        )

        if not input_file.exists():
            raise FileNotFoundError(
                f"Nie znaleziono pliku video:\n{input_file}"
            )

        selected_profile_ids = parameters.get(
            "selected_profile_ids",
            [],
        )

        if not selected_profile_ids:
            raise ValueError(
                "Nie wybrano żadnych profili do rozpoznawania."
            )

        references = load_selected_profiles(
            profiles_file=PROFILES_FILE,
            selected_profile_ids=selected_profile_ids,
        )

        update_job(
            job_id,
            status="running",
            progress=0.07,
            message="Ładowanie modelu rozpoznawania twarzy...",
        )

        # Urządzenie i rozmiar detekcji pochodzą z formularza modułu.
        face_parameters = get_parameters(parameters)
        analyzer, providers = get_face_analyzer(
            provider=face_parameters["provider"],
            det_size=face_parameters["det_size"],
        )

        update_job(
            job_id,
            status="running",
            progress=0.10,
            message="Rozpoznawanie twarzy i rozmywanie pozostałych...",
        )

        def update_progress(current_frame, total_frames):
            if total_frames <= 0:
                return

            progress = 0.10 + (
                0.75 * current_frame / total_frames
            )

            update_job(
                job_id,
                status="running",
                progress=min(progress, 0.85),
                message=(
                    f"Przetwarzanie klatek "
                    f"{current_frame}/{total_frames}..."
                ),
            )

        output_file = selective_face_blur(
            project_path=project_path,
            input_file=input_file,
            references=references,
            analyzer=analyzer,
            providers=providers,
            parameters=parameters,
            progress_callback=update_progress,
        )

        if not output_file:
            raise RuntimeError(
                "Moduł nie zwrócił ścieżki pliku wynikowego."
            )

        output_file = Path(output_file)

        if not output_file.is_file():
            raise RuntimeError(
                "Moduł nie zwrócił istniejącego pliku wynikowego."
            )

        update_job(
            job_id,
            status="running",
            progress=0.90,
            message="Zapisywanie informacji o pliku...",
        )

        project_info = load_project_info(project_path)
        files = project_info.get("files", [])

        existing_names = {
            file_entry.get("name")
            for file_entry in files
        }

        if output_file.name not in existing_names:
            files.append({
                "name": output_file.name,
                "size": output_file.stat().st_size,
                "type": "video/mp4",
                "source": "result",
            })

        project_info["files"] = files

        save_project_info(project_path, project_info)

        update_job(
            job_id,
            status="completed",
            progress=1.0,
            message="Rozpoznawanie i rozmywanie twarzy zakończone.",
            output_files=[output_file.name],
        )

    except Exception as error:
        update_job(
            job_id,
            status="failed",
            progress=0.0,
            message=(
                "Rozpoznawanie i rozmywanie twarzy "
                "zakończyło się błędem."
            ),
            error=str(error),
        )