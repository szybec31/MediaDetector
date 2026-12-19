from pathlib import Path

from services.ffmpeg import (
    ProgressCallback,
    get_audio_codec,
    get_duration,
    run_ffmpeg,
    run_keeping_video,
)
from services.project_files import new_output_paths


def split_media(
    project_path: Path,
    input_file: Path,
    on_progress: ProgressCallback,
) -> list[Path]:
    """Rozdziela film na obraz (MP4) i dźwięk (M4A)."""
    audio_codec = get_audio_codec(input_file)

    if audio_codec is None:
        raise ValueError(
            "Film nie zawiera ścieżki audio, więc nie ma czego rozdzielić."
        )

    duration = get_duration(input_file)
    [video_output] = new_output_paths(project_path, "video", ".mp4")
    [audio_output] = new_output_paths(project_path, "audio", ".m4a")

    run_keeping_video(
        lambda video: [
            "-i", str(input_file), "-map", "0:v:0", "-an", *video,
        ],
        video_output,
        duration,
        lambda progress: on_progress(progress * 0.8),
    )

    try:
        run_ffmpeg(
            [
                "-i", str(input_file), "-map", "0:a:0", "-vn",
                # Np. Opus i PCM nie mieszczą się w pliku M4A.
                "-c:a", "copy" if audio_codec == "aac" else "aac",
            ],
            audio_output,
            duration,
            lambda progress: on_progress(0.8 + progress * 0.2),
        )
    except BaseException:
        # Nie zostawiamy połowy wyniku.
        video_output.unlink(missing_ok=True)
        raise

    return [video_output, audio_output]
