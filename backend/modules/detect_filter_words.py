from pathlib import Path
from datetime import datetime
import json
import re


# ==========================================================
# KONFIGURACJA
# ==========================================================

BASE_DIR = Path(__file__).resolve().parent.parent

FILTER_WORDS_FILE = (
    BASE_DIR / "filter_words.json"
)


# ==========================================================
# WCZYTANIE SŁÓW
# ==========================================================

def load_filter_words() -> dict[tuple[str, ...], str]:
    """
    Zwraca słownik:

        {
            ("znormalizowane_slowo",): "pl",
            ("several", "word", "phrase"): "en"
        }

    """

    if not FILTER_WORDS_FILE.exists():
        raise FileNotFoundError(
            f"Nie znaleziono pliku: {FILTER_WORDS_FILE}"
        )

    data = json.loads(
        FILTER_WORDS_FILE.read_text(
            encoding="utf-8"
        )
    )

    words: dict[tuple[str, ...], str] = {}

    for language, language_words in data.items():

        if not isinstance(language_words, list):
            continue

        for word in language_words:

            if not isinstance(word, str):
                continue

            normalized = tuple(
                part
                for part in map(normalize_word, word.split())
                if part
            )

            if not normalized:
                continue

            words[normalized] = language

    return words


# ==========================================================
# NORMALIZACJA
# ==========================================================

def normalize_word(word: str) -> str:
    word = word.lower().strip()

    word = re.sub(
        r"[^\wąćęłńóśźż]",
        "",
        word,
        flags=re.UNICODE,
    )

    return word


# ==========================================================
# WCZYTANIE TRANSKRYPCJI
# ==========================================================

def load_transcription(
    transcription_file: Path,
) -> dict:

    if not transcription_file.exists():
        raise FileNotFoundError(
            f"Nie znaleziono transkrypcji: "
            f"{transcription_file.name}"
        )

    if not transcription_file.is_file():
        raise ValueError(
            f"Ścieżka nie wskazuje na plik: "
            f"{transcription_file.name}"
        )

    try:
        return json.loads(
            transcription_file.read_text(
                encoding="utf-8"
            )
        )

    except json.JSONDecodeError as error:
        raise ValueError(
            f"Nieprawidłowy plik JSON: "
            f"{transcription_file.name}"
        ) from error


# ==========================================================
# WYKRYWANIE
# ==========================================================

def detect_filter_words(
    project_path: Path,
    transcription_file: Path,
) -> Path:

    filter_words = load_filter_words()

    transcription = load_transcription(
        transcription_file
    )

    segments = transcription.get("segments", [])

    if segments and not any(
        segment.get("words") for segment in segments
    ):
        raise ValueError(
            "Transkrypcja nie zawiera znaczników czasu dla słów. "
            "Wykonaj ją ponownie z włączoną opcją "
            "„Znaczniki czasu dla słów”."
        )

    detected_words = []
    max_length = max(map(len, filter_words), default=0)

    # ------------------------------------------------------
    # Przeszukanie segmentów i słów z timestampami
    # ------------------------------------------------------

    for segment in segments:
        # (oryginalne słowo, znormalizowane, start, koniec)
        words = []

        for word_data in segment.get("words", []):
            original = str(word_data.get("word", "")).strip()
            normalized = normalize_word(original)
            start = word_data.get("start")
            end = word_data.get("end")

            if normalized and start is not None and end is not None:
                words.append((original, normalized, start, end))

        index = 0

        while index < len(words):
            # Najpierw najdłuższe wyrażenia, na końcu pojedyncze słowa.
            for length in range(
                min(max_length, len(words) - index), 0, -1
            ):
                group = words[index:index + length]
                language = filter_words.get(
                    tuple(word[1] for word in group)
                )

                if language is not None:
                    break
            else:
                index += 1
                continue

            start = group[0][2]
            end = group[-1][3]

            match = {
                "word": " ".join(word[0] for word in group),
                "normalized_word": " ".join(word[1] for word in group),
                "language": language,
                "start": start,
                "end": end,
                "duration": end - start,
            }

            if length > 1:
                # Potrzebne do cenzurowania pojedynczych słów wyrażenia.
                match["words"] = [
                    {"word": word[0], "start": word[2], "end": word[3]}
                    for word in group
                ]

            detected_words.append(match)
            index += length

    # ------------------------------------------------------
    # Zapis wyniku
    # ------------------------------------------------------

    timestamp = datetime.now().strftime(
        "%d-%m-%Y_%H-%M-%S"
    )

    output_file = (
        project_path
        / f"detected_words_{timestamp}.json"
    )

    output_data = {
        "source_transcription": (
            transcription_file.name
        ),
        "filter_words_file": (
            FILTER_WORDS_FILE.name
        ),
        "detected_count": len(
            detected_words
        ),
        "matches": detected_words,
    }

    output_file.write_text(
        json.dumps(
            output_data,
            ensure_ascii=False,
            indent=4,
        ),
        encoding="utf-8",
    )

    return output_file