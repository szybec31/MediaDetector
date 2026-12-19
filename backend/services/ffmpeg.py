"""Wspólne uruchamianie FFmpeg i FFprobe."""

import re
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path

ProgressCallback = Callable[[float], None]

H264 = [
    "-c:v", "libx264", "-preset", "medium", "-crf", "18",
    "-pix_fmt", "yuv420p",
]


class FfmpegError(RuntimeError):
    pass


def _start(command: list[str], **options) -> subprocess.Popen:
    try:
        return subprocess.Popen(command, **options)
    except FileNotFoundError as error:
        raise FfmpegError(
            f"Nie znaleziono programu {command[0]}. "
            "Zainstaluj FFmpeg i dodaj go do zmiennej PATH."
        ) from error


def probe(input_file: Path, *arguments: str) -> str:
    process = _start(
        [
            "ffprobe", "-v", "error", *arguments,
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(input_file),
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",
    )
    output, errors = process.communicate()

    if process.returncode != 0:
        raise FfmpegError(
            f"Nie udało się odczytać pliku {input_file.name}.\n\n{errors}"
        )

    return output.strip()


def get_duration(input_file: Path) -> float:
    try:
        return float(probe(input_file, "-show_entries", "format=duration"))
    except ValueError:
        return 0.0


def get_audio_codec(input_file: Path) -> str | None:
    """Zwraca kodek pierwszej ścieżki audio albo None, gdy jej nie ma."""
    return probe(
        input_file,
        "-select_streams", "a:0",
        "-show_entries", "stream=codec_name",
    ) or None


def run_ffmpeg(
    arguments: list[str],
    output: Path,
    duration: float = 0.0,
    on_progress: ProgressCallback | None = None,
) -> Path:
    """
    Uruchamia FFmpeg i raportuje postęp w zakresie 0-1.

    Wyjątek z on_progress (np. anulowanie zadania) zatrzymuje proces.
    Po każdym niepowodzeniu niedokończony plik jest usuwany.
    """
    process = _start(
        [
            "ffmpeg", "-y", "-v", "error", "-nostats",
            "-progress", "pipe:1", *arguments, str(output),
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        encoding="utf-8",
        errors="replace",
    )
    errors = []
    progress = 0.0

    try:
        for line in process.stdout:
            match = re.fullmatch(r"(\w+)=\s*(\S*)\s*", line)

            if match is None:
                errors.append(line.rstrip())
                continue

            key, value = match.groups()

            if key == "out_time_us" and value.isdigit() and duration > 0:
                progress = min(int(value) / 1_000_000 / duration, 1.0)

            # FFmpeg kończy tym wpisem każdą paczkę danych o postępie.
            if key == "progress" and on_progress is not None:
                on_progress(progress)

        if process.wait() != 0:
            raise FfmpegError(
                "FFmpeg zakończył się błędem.\n\n" + "\n".join(errors[-20:])
            )

        if not output.is_file() or output.stat().st_size == 0:
            raise FfmpegError("FFmpeg nie utworzył pliku wynikowego.")

    except BaseException:
        process.kill()
        process.wait()
        output.unlink(missing_ok=True)
        raise
    finally:
        process.stdout.close()

    return output


def run_keeping_video(
    build_arguments: Callable[[list[str]], list[str]],
    output: Path,
    duration: float = 0.0,
    on_progress: ProgressCallback | None = None,
) -> Path:
    """
    Kopiuje obraz bez straty jakości, a gdy kodek nie mieści się w MP4,
    koduje go do H.264.
    """
    try:
        return run_ffmpeg(
            build_arguments(["-c:v", "copy"]), output, duration, on_progress
        )
    except FfmpegError:
        return run_ffmpeg(
            build_arguments(H264), output, duration, on_progress
        )


class FrameEncoder:
    """Koduje klatki BGR do H.264 i dołącza dźwięk z pliku źródłowego."""

    def __init__(
        self,
        output: Path,
        source: Path,
        width: int,
        height: int,
        fps: float,
        preset: str,
        crf: int,
    ):
        self.output = output
        # Plik zamiast potoku: pełny potok błędów zablokowałby FFmpeg.
        self._errors = tempfile.TemporaryFile()

        try:
            self._process = _start(
                [
                    "ffmpeg", "-y", "-v", "error",
                    "-f", "rawvideo", "-pix_fmt", "bgr24",
                    "-s", f"{width}x{height}", "-r", str(fps),
                    "-i", "pipe:0",
                    "-i", str(source),
                    "-map", "0:v:0", "-map", "1:a:0?",
                    # H.264 w yuv420p wymaga parzystych wymiarów.
                    "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2",
                    "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
                    "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "192k",
                    str(output),
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=self._errors,
            )
        except BaseException:
            self._errors.close()
            raise

    def write(self, frame) -> None:
        try:
            self._process.stdin.write(frame.tobytes())
        except OSError as error:
            self._process.wait()
            raise FfmpegError(self._error_message()) from error

    def finish(self) -> Path:
        try:
            self._process.stdin.close()
        except OSError:
            pass

        if self._process.wait() != 0:
            message = self._error_message()
            self.abort()
            raise FfmpegError(message)

        self._errors.close()
        return self.output

    def abort(self) -> None:
        self._process.kill()
        self._process.wait()

        try:
            self._process.stdin.close()
        except OSError:
            pass

        self._errors.close()
        self.output.unlink(missing_ok=True)

    def _error_message(self) -> str:
        self._errors.seek(0)
        details = self._errors.read().decode("utf-8", "replace")
        return f"Błąd podczas kodowania filmu.\n\n{details[-4000:]}"
