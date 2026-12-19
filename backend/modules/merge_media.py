from pathlib import Path

from services.ffmpeg import (
    ProgressCallback,
    get_audio_codec,
    get_duration,
    run_keeping_video,
)
from services.project_files import new_output_paths


def merge_media(
    project_path: Path,
    video_file: Path,
    audio_file: Path,
    on_progress: ProgressCallback,
) -> list[Path]:
    """Łączy obraz z jednego pliku z dźwiękiem z drugiego."""
    audio_codec = get_audio_codec(audio_file)

    if audio_codec is None:
        raise ValueError("Wybrany plik audio nie zawiera dźwięku.")

    [output_file] = new_output_paths(project_path, "merged", ".mp4")

    run_keeping_video(
        lambda video: [
            "-i", str(video_file), "-i", str(audio_file),
            "-map", "0:v:0", "-map", "1:a:0", *video,
            # Przeglądarki nie odtwarzają np. PCM w pliku MP4.
            "-c:a", "copy" if audio_codec == "aac" else "aac",
            "-shortest",
        ],
        output_file,
        get_duration(video_file),
        on_progress,
    )

    return [output_file]
