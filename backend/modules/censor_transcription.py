from pathlib import Path
from datetime import datetime
import json
import re


def load_json_file(file_path: Path) -> dict:
    if not file_path.exists():
        raise FileNotFoundError(
            f"Nie znaleziono pliku: {file_path.name}"
        )

    if not file_path.is_file():
        raise ValueError(
            f"Ścieżka nie wskazuje na plik: {file_path.name}"
        )

    try:
        return json.loads(
            file_path.read_text(encoding="utf-8")
        )
    except json.JSONDecodeError as error:
        raise ValueError(
            f"Nieprawidłowy plik JSON: {file_path.name}"
        ) from error


def normalize_word(word: str) -> str:
    return (
        word
        .strip()
        .lower()
        .strip(".,!?;:\"'()[]{}")
    )

def mask_word(word: str) -> str:
    """Zamienia słowo na gwiazdki, zachowując spacje i interpunkcję."""
    core = word.strip().strip(".,!?;:\"'()[]{}")
    return word.replace(core, "*" * len(core), 1) if core else word


def mask_words_in_text(text: str, words: set[str]) -> str:
    """Cenzuruje tekst segmentu, który nie ma znaczników słów."""
    for word in sorted(words, key=len, reverse=True):
        text = re.sub(
            rf"(?<!\w){re.escape(word)}(?!\w)",
            "*" * len(word),
            text,
            flags=re.IGNORECASE,
        )

    return text


def format_timestamp(seconds: float) -> str:
    total_ms = round(seconds * 1000)
    minutes, remainder = divmod(total_ms, 60_000)
    seconds, milliseconds = divmod(remainder, 1000)

    return f"{minutes:02}:{seconds:02}.{milliseconds:03}"

def censor_transcription(
    project_path: Path,
    transcription_file: Path,
    detected_words_file: Path,
) -> list[Path]:

    transcription = load_json_file(transcription_file)
    detected_words_data = load_json_file(detected_words_file)

    detected_words = detected_words_data.get("matches", [])

    # Zbiór wykrytych słów wraz ze znacznikami czasu.
    # Wyrażenia wielowyrazowe mają listę "words" ze składowymi słowami.
    detected = {
        (
            normalize_word(str(word.get("word", ""))),
            word.get("start"),
            word.get("end"),
        )
        for item in detected_words
        for word in (item.get("words") or [item])
    }
    detected_texts = {
        normalize_word(str(item.get("word", "")))
        for item in detected_words
    } - {""}

    corrected_segments = []

    for segment in transcription.get("segments", []):
        corrected_words = []

        for word_data in segment.get("words", []):
            word = str(word_data.get("word", ""))

            is_detected = (
                normalize_word(word),
                word_data.get("start"),
                word_data.get("end"),
            ) in detected

            corrected_words.append({
                **word_data,
                "word": mask_word(word) if is_detected else word,
            })

        if corrected_words:
            corrected_text = "".join(
                word["word"] for word in corrected_words
            ).strip()
        else:
            corrected_text = mask_words_in_text(
                str(segment.get("text", "")),
                detected_texts,
            )

        corrected_segment = {
            **segment,
            "text": corrected_text,
            "words": corrected_words,
        }

        corrected_segments.append(corrected_segment)

    txt_lines = []

    for segment in corrected_segments:
        start = format_timestamp(segment["start"])
        end = format_timestamp(segment["end"])
        text = segment["text"]

        txt_lines.append(f"{start}-{end}    {text}")

    corrected_full_text = "\n".join(txt_lines)

    timestamp = datetime.now().strftime("%d-%m-%Y_%H-%M-%S")

    output_file = (
        project_path
        / f"censored_transcription_{timestamp}.json"
    )
    txt_file = project_path / f"censored_transcription_{timestamp}.txt"

    output_data = {
        "source_transcription": transcription_file.name,
        "source_detected_words": detected_words_file.name,
        "created_at": datetime.now().isoformat(),
        "detected_count": len(detected_words),
        "segments": corrected_segments,
    }

    txt_file.write_text(
        corrected_full_text,
        encoding="utf-8",
    )

    output_file.write_text(
        json.dumps(
            output_data,
            ensure_ascii=False,
            indent=4,
        ),
        encoding="utf-8",
    )

    return [txt_file, output_file]