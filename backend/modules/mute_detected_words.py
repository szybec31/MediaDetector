import json
from pathlib import Path

from services.ffmpeg import (
    ProgressCallback,
    get_audio_codec,
    get_duration,
    run_ffmpeg,
    run_keeping_video,
)
from services.project_files import new_output_paths

VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v"}


def load_detected_words(detected_words_file: Path) -> list[dict]:
    try:
        matches = json.loads(
            detected_words_file.read_text(encoding="utf-8")
        )["matches"]
    except (ValueError, KeyError, TypeError) as error:
        raise ValueError(
            f"{detected_words_file.name} nie jest plikiem wykrytych słów."
        ) from error

    if not matches:
        raise ValueError("Plik nie zawiera żadnych wykrytych słów.")

    return matches


def merge_intervals(matches: list[dict]) -> list[tuple[float, float]]:
    """Zwraca posortowane przedziały czasu, łącząc nachodzące na siebie."""
    try:
        intervals = sorted(
            (max(0.0, float(match["start"])), float(match["end"]))
            for match in matches
        )
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError(
            "Nieprawidłowy przedział czasowy w pliku wykrytych słów."
        ) from error

    merged: list[tuple[float, float]] = []

    for start, end in intervals:
        if end <= start:
            continue

        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))

    return merged


def mute_detected_words(
    project_path: Path,
    input_file: Path,
    detected_words_file: Path,
    on_progress: ProgressCallback,
) -> list[Path]:
    """Wycisza wykryte słowa; obraz filmu pozostaje bez zmian."""
    intervals = merge_intervals(load_detected_words(detected_words_file))

    if not intervals:
        raise ValueError("Nie znaleziono prawidłowych przedziałów czasowych.")

    if get_audio_codec(input_file) is None:
        raise ValueError("Wybrany plik nie zawiera dźwięku.")

    audio_filter = ",".join(
        f"volume=enable='between(t,{start},{end})':volume=0"
        for start, end in intervals
    )
    source = ["-i", str(input_file)]
    duration = get_duration(input_file)

    if input_file.suffix.lower() in VIDEO_EXTENSIONS:
        [output_file] = new_output_paths(project_path, "muted", ".mp4")
        run_keeping_video(
            lambda video: [
                *source, "-map", "0:v:0", "-map", "0:a:0", *video,
                "-af", audio_filter, "-c:a", "aac", "-b:a", "192k",
            ],
            output_file, duration, on_progress,
        )
    else:
        [output_file] = new_output_paths(project_path, "muted", ".wav")
        run_ffmpeg(
            [
                *source, "-map", "0:a:0",
                "-af", audio_filter, "-c:a", "pcm_s16le",
            ],
            output_file, duration, on_progress,
        )

    return [output_file]
