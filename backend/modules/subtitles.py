import json
import re
from pathlib import Path

from services.ffmpeg import (
    H264,
    ProgressCallback,
    get_duration,
    run_ffmpeg,
)
from services.project_files import new_output_paths


def format_srt_time(seconds: float) -> str:
    total_seconds, milliseconds = divmod(round(seconds * 1000), 1000)
    minutes, seconds = divmod(total_seconds, 60)
    hours, minutes = divmod(minutes, 60)

    return f"{hours:02}:{minutes:02}:{seconds:02},{milliseconds:03}"


def create_srt(transcription_file: Path, srt_file: Path) -> None:
    transcription = json.loads(
        transcription_file.read_text(encoding="utf-8")
    )
    entries = [
        (float(segment["start"]), float(segment["end"]), text)
        for segment in transcription.get("segments", [])
        if (text := segment.get("text", "").strip())
    ]

    if not entries:
        raise ValueError(
            "Transkrypcja nie zawiera tekstu, "
            "którego można użyć jako napisów."
        )

    srt_file.write_text(
        "\n".join(
            f"{index}\n"
            f"{format_srt_time(start)} --> {format_srt_time(end)}\n"
            f"{text}\n"
            for index, (start, end, text) in enumerate(entries, start=1)
        ),
        encoding="utf-8-sig",
    )


def hex_to_ass_color(color: str) -> str:
    match = re.fullmatch(
        r"#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})",
        color.strip(),
        flags=re.IGNORECASE,
    )

    if match is None:
        raise ValueError(
            "Nieprawidłowy kolor napisów. Użyj formatu #RRGGBB."
        )

    # ASS używa kolejności BBGGRR.
    red, green, blue = match.groups()
    return f"&H00{blue}{green}{red}"


def add_subtitles(
    project_path: Path,
    video_file: Path,
    transcription_file: Path,
    font_size: int,
    font_color: str,
    on_progress: ProgressCallback,
) -> list[Path]:
    """Wtapia napisy w film; zwraca film i plik SRT."""
    if not 8 <= font_size <= 72:
        raise ValueError(
            "Wielkość czcionki musi być w zakresie od 8 do 72."
        )

    color = hex_to_ass_color(font_color)
    [srt_file] = new_output_paths(project_path, "subtitles", ".srt")
    [output_file] = new_output_paths(project_path, "subtitled", ".mp4")

    # Filtr FFmpeg wymaga ukośników i zabezpieczonego dwukropka dysku.
    subtitle_path = srt_file.resolve().as_posix().replace(":", r"\:")

    try:
        create_srt(transcription_file, srt_file)
        run_ffmpeg(
            [
                "-i", str(video_file),
                "-vf",
                f"subtitles='{subtitle_path}':force_style="
                f"'FontSize={font_size},PrimaryColour={color}'",
                *H264, "-c:a", "aac", "-b:a", "192k",
            ],
            output_file,
            get_duration(video_file),
            on_progress,
        )
    except BaseException:
        srt_file.unlink(missing_ok=True)
        raise

    return [output_file, srt_file]
