from pathlib import Path
from datetime import datetime
import subprocess
import shutil


if shutil.which("ffmpeg") is None:
    raise RuntimeError(
        "FFmpeg nie został znaleziony w PATH."
    )


def get_audio_codec(input_file: Path) -> str | None:
    """Zwraca kodek pierwszej ścieżki audio albo None, gdy jej nie ma."""
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=codec_name",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(input_file),
        ],
        capture_output=True,
        text=True,
    )

    if result.returncode != 0:
        raise RuntimeError(
            "Nie udało się odczytać pliku wejściowego.\n\n"
            + result.stderr
        )

    return result.stdout.strip() or None


def split_media(
    project_path: Path,
    input_file: Path,
) -> tuple[Path, Path]:

    if not input_file.exists():
        raise FileNotFoundError(
            "Nie znaleziono pliku wejściowego:\n"
            f"{input_file}"
        )

    audio_codec = get_audio_codec(input_file)

    if audio_codec is None:
        raise ValueError(
            "Film nie zawiera ścieżki audio, więc nie ma czego rozdzielić."
        )

    project_path.mkdir(exist_ok=True)

    timestamp = datetime.now().strftime(
        "%d-%m-%Y_%H-%M-%S"
    )

    video_output = (
        project_path
        / f"video_{timestamp}.mp4"
    )

    audio_output = (
        project_path
        / f"audio_{timestamp}.m4a"
    )

    # Tylko video — w miarę możliwości bez ponownego kodowania.
    video_command = [
        "ffmpeg",
        "-y",
        "-i",
        str(input_file),
        "-map",
        "0:v:0",
        "-an",
        "-c:v",
        "copy",
        str(video_output),
    ]

    video_result = subprocess.run(
        video_command,
        capture_output=True,
        text=True,
    )

    if video_result.returncode != 0:
        # Nie każdy kodek mieści się w MP4 — wtedy kodujemy do H.264.
        video_command[video_command.index("copy"):-1] = [
            "libx264",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
        ]
        video_result = subprocess.run(
            video_command,
            capture_output=True,
            text=True,
        )

    if video_result.returncode != 0:
        video_output.unlink(missing_ok=True)

        raise RuntimeError(
            "Nie udało się wyodrębnić strumienia video.\n\n"
            + video_result.stderr
        )

    if not video_output.exists():
        raise RuntimeError(
            "FFmpeg zakończył działanie, "
            "ale nie utworzył pliku video."
        )

    # Tylko audio — AAC kopiujemy, inne kodeki zamieniamy na AAC,
    # bo np. Opus i PCM nie mieszczą się w pliku M4A.
    audio_command = [
        "ffmpeg",
        "-y",
        "-i",
        str(input_file),
        "-map",
        "0:a:0",
        "-vn",
        "-c:a",
        "copy" if audio_codec == "aac" else "aac",
        str(audio_output),
    ]

    audio_result = subprocess.run(
        audio_command,
        capture_output=True,
        text=True,
    )

    if audio_result.returncode != 0:
        # Jeżeli video zostało już utworzone,
        # usuwamy je, żeby nie zostawić częściowego wyniku.
        if video_output.exists():
            video_output.unlink()

        audio_output.unlink(missing_ok=True)

        raise RuntimeError(
            "Nie udało się wyodrębnić strumienia audio.\n\n"
            + audio_result.stderr
        )

    if not audio_output.exists():
        if video_output.exists():
            video_output.unlink()

        raise RuntimeError(
            "FFmpeg zakończył działanie, "
            "ale nie utworzył pliku audio."
        )

    return video_output, audio_output