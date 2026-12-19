import ctypes
import importlib.util
import json
import logging
from datetime import datetime
from functools import lru_cache
from pathlib import Path

import numpy as np
from faster_whisper import WhisperModel

from services.ffmpeg import ProgressCallback
from services.project_files import new_output_paths

logger = logging.getLogger(__name__)

MODEL_SIZES = {"base", "small", "medium", "large-v3-turbo"}
DEVICES = {"auto", "cuda", "cpu"}


def preload_cuda_blas() -> None:
    """
    Wczytuje bibliotekę cuBLAS 12 zainstalowaną przez pip.

    Whisper (CTranslate2) jest zbudowany dla CUDA 12, a ONNX Runtime
    dla CUDA 13, dlatego potrzebują różnych wersji tej biblioteki.
    """
    spec = importlib.util.find_spec("nvidia")

    for root in (spec.submodule_search_locations or []) if spec else []:
        for name in ("cublasLt64_12.dll", "cublas64_12.dll"):
            library = Path(root) / "cublas" / "bin" / name

            if library.is_file():
                ctypes.CDLL(str(library))


# W pamięci trzymamy jeden model, bo karty graficzne mają jej niewiele.
@lru_cache(maxsize=1)
def load_model(model_size: str, device: str) -> WhisperModel:
    if device == "cuda":
        preload_cuda_blas()

    model = WhisperModel(
        model_size,
        device=device,
        compute_type="int8_float16" if device == "cuda" else "int8",
    )

    if device == "cuda":
        # Brak bibliotek CUDA wychodzi na jaw dopiero przy obliczeniach,
        # więc sprawdzamy model na sekundzie ciszy.
        segments, _ = model.transcribe(
            np.zeros(16_000, dtype=np.float32), language="en"
        )
        list(segments)

    logger.info("Model Whisper: %s, %s", model_size, device)
    return model


def get_model(model_size: str, device: str) -> WhisperModel:
    if model_size not in MODEL_SIZES:
        raise ValueError(f"Nieobsługiwany model Whisper: {model_size}.")

    if device not in DEVICES:
        raise ValueError("Urządzenie musi mieć wartość auto, cuda lub cpu.")

    if device != "auto":
        return load_model(model_size, device)

    try:
        return load_model(model_size, "cuda")
    except (RuntimeError, ValueError, OSError) as error:
        logger.warning("Whisper nie działa na GPU (%s). Używam CPU.", error)
        return load_model(model_size, "cpu")


def format_timestamp(seconds: float) -> str:
    total_ms = round(seconds * 1000)
    minutes, remainder = divmod(total_ms, 60_000)
    seconds, milliseconds = divmod(remainder, 1000)

    return f"{minutes:02}:{seconds:02}.{milliseconds:03}"


def format_segments(segments: list[dict]) -> str:
    return "\n".join(
        f"{format_timestamp(segment['start'])}-"
        f"{format_timestamp(segment['end'])}    {segment['text']}"
        for segment in segments
    )


def transcribe_audio(
    project_path: Path,
    input_file: Path,
    on_progress: ProgressCallback,
    language: str = "pl",
    model_size: str = "small",
    device: str = "auto",
    beam_size: int = 5,
    vad_filter: bool = True,
    word_timestamps: bool = True,
) -> list[Path]:
    """Wykonuje transkrypcję i zapisuje ją jako TXT oraz JSON."""
    segments, info = get_model(model_size, device).transcribe(
        str(input_file),
        # None oznacza automatyczne wykrywanie języka.
        language=None if language == "auto" else language,
        beam_size=beam_size,
        vad_filter=vad_filter,
        word_timestamps=word_timestamps,
    )
    results = []

    for index, segment in enumerate(segments):
        results.append({
            "id": index,
            "start": segment.start,
            "end": segment.end,
            "text": segment.text.strip(),
            "words": [
                {"word": word.word, "start": word.start, "end": word.end}
                for word in segment.words or []
            ],
        })

        if info.duration:
            on_progress(min(segment.end / info.duration, 1.0))

    txt_path, json_path = new_output_paths(
        project_path, "transcription", ".txt", ".json"
    )
    txt_path.write_text(format_segments(results), encoding="utf-8")
    json_path.write_text(
        json.dumps(
            {
                "source_file": input_file.name,
                "language": info.language,
                "language_probability": info.language_probability,
                "duration": info.duration,
                "model": model_size,
                "created_at": datetime.now().isoformat(),
                "segments": results,
            },
            ensure_ascii=False,
            indent=4,
        ),
        encoding="utf-8",
    )

    return [txt_path, json_path]
