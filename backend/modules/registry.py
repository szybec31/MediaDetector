"""
Rejestr modułów przetwarzania.

Nowy moduł wymaga funkcji przyjmującej JobContext i zwracającej listę
utworzonych plików oraz wpisu w MODULES. Endpointy, kolejka, walidacja
plików i zapis wyników są wspólne.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from modules.censor_transcription import censor_transcription
from modules.detect_filter_words import detect_filter_words
from modules.face_blur import (
    get_parameters,
    load_profile_embeddings,
    selective_face_blur,
)
from modules.merge_media import merge_media
from modules.mute_detected_words import mute_detected_words
from modules.split_media import split_media
from modules.subtitles import add_subtitles
from modules.transcription import transcribe_audio
from services.face_recognition import get_face_analyzer
from services.profiles import load_profiles_data

VIDEO = frozenset({".mp4", ".mov", ".avi", ".mkv", ".webm"})
AUDIO = frozenset({
    ".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac", ".wma",
})
JSON = frozenset({".json"})


@dataclass(frozen=True)
class JobContext:
    project_path: Path
    input_file: Path
    parameters: dict[str, Any]
    # Dodatkowe pliki wskazane w parametrach, już sprawdzone.
    files: dict[str, Path]
    # report(postęp 0-1, opcjonalny komunikat); przerywa anulowane zadanie.
    report: Callable[..., None]


@dataclass(frozen=True)
class ModuleSpec:
    run: Callable[[JobContext], list[Path]]
    extensions: frozenset[str]
    file_parameters: dict[str, frozenset[str]] = field(default_factory=dict)


def run_transcription(context: JobContext) -> list[Path]:
    context.report(0.0, "Ładowanie modelu Whisper...")
    parameters = context.parameters

    return transcribe_audio(
        context.project_path,
        context.input_file,
        lambda progress: context.report(progress, "Trwa transkrypcja..."),
        language=str(parameters.get("language", "pl")),
        model_size=str(parameters.get("model_size", "small")),
        device=str(parameters.get("device", "auto")),
        beam_size=int(parameters.get("beam_size", 5)),
        vad_filter=bool(parameters.get("vad_filter", True)),
        word_timestamps=bool(parameters.get("word_timestamps", True)),
    )


def run_filter_words(context: JobContext) -> list[Path]:
    context.report(0.1, "Wyszukiwanie słów ze słownika...")
    return [detect_filter_words(context.project_path, context.input_file)]


def run_censor_transcription(context: JobContext) -> list[Path]:
    context.report(0.1, "Zamiana wykrytych słów na gwiazdki...")
    return censor_transcription(
        context.project_path,
        context.input_file,
        context.files["detected_words_file"],
    )


def run_add_subtitles(context: JobContext) -> list[Path]:
    context.report(0.0, "Wtapianie napisów do filmu...")
    return add_subtitles(
        context.project_path,
        context.input_file,
        context.files["transcription_file"],
        font_size=int(context.parameters.get("font_size", 24)),
        font_color=str(context.parameters.get("font_color", "#FFFFFF")),
        on_progress=context.report,
    )


def run_mute_detected_words(context: JobContext) -> list[Path]:
    context.report(0.0, "Wyciszanie wykrytych słów...")
    return mute_detected_words(
        context.project_path,
        context.input_file,
        context.files["detected_words_file"],
        context.report,
    )


def run_split_media(context: JobContext) -> list[Path]:
    context.report(0.0, "Rozdzielanie audio i video...")
    return split_media(
        context.project_path, context.input_file, context.report
    )


def run_merge_media(context: JobContext) -> list[Path]:
    context.report(0.0, "Łączenie video i audio...")
    return merge_media(
        context.project_path,
        context.input_file,
        context.files["audio_file"],
        context.report,
    )


def run_face_blur(context: JobContext) -> list[Path]:
    parameters = get_parameters(context.parameters)
    embeddings = load_profile_embeddings(
        load_profiles_data()["profiles"],
        context.parameters.get("selected_profile_ids") or [],
    )

    context.report(0.0, "Ładowanie modelu rozpoznawania twarzy...")
    analyzer = get_face_analyzer(
        parameters["provider"], parameters["det_size"]
    )

    def on_progress(frame: int, total: int) -> None:
        context.report(
            frame / total if total > 0 else 0.0,
            f"Przetwarzanie klatek {frame}/{total or '?'}...",
        )

    return [selective_face_blur(
        context.project_path,
        context.input_file,
        embeddings,
        analyzer,
        parameters,
        on_progress,
    )]


MODULES: dict[str, ModuleSpec] = {
    "transcription": ModuleSpec(run_transcription, AUDIO | VIDEO),
    "filter-words": ModuleSpec(run_filter_words, JSON),
    "censor-transcription": ModuleSpec(
        run_censor_transcription, JSON, {"detected_words_file": JSON}
    ),
    "add-subtitles": ModuleSpec(
        run_add_subtitles, VIDEO, {"transcription_file": JSON}
    ),
    "mute-detected-words": ModuleSpec(
        run_mute_detected_words, AUDIO | VIDEO,
        {"detected_words_file": JSON},
    ),
    "split-media": ModuleSpec(run_split_media, VIDEO),
    "merge-media": ModuleSpec(
        run_merge_media, VIDEO, {"audio_file": AUDIO}
    ),
    "face-blur": ModuleSpec(run_face_blur, VIDEO),
}
