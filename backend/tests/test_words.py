import json

import pytest

from modules import detect_filter_words as detection
from modules.censor_transcription import censor_transcription
from modules.mute_detected_words import merge_intervals


def make_transcription(path, text, timestamps=True):
    words = [
        {"word": f" {word}", "start": float(i), "end": i + 1.0}
        for i, word in enumerate(text.split())
    ]
    segment = {
        "id": 0,
        "start": 0.0,
        "end": float(len(words)),
        "text": text,
        "words": words if timestamps else [],
    }
    path.write_text(json.dumps({"segments": [segment]}), encoding="utf-8")
    return path


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def dictionary(tmp_path, monkeypatch):
    path = tmp_path / "dictionary.json"
    path.write_text(
        json.dumps({"pl": ["brzydkie"], "en": ["very bad", "bad"]}),
        encoding="utf-8",
    )
    monkeypatch.setattr(detection, "FILTER_WORDS_FILE", path)


def test_detects_words_and_phrases(tmp_path):
    source = make_transcription(
        tmp_path / "t.json", "Brzydkie, Very bad! bad very"
    )

    matches = read(detection.detect_filter_words(tmp_path, source))["matches"]

    assert [
        (m["normalized_word"], m["language"], m["start"], m["end"])
        for m in matches
    ] == [
        ("brzydkie", "pl", 0.0, 1.0),
        ("very bad", "en", 1.0, 3.0),
        ("bad", "en", 3.0, 4.0),
    ]


def test_detection_requires_word_timestamps(tmp_path):
    source = make_transcription(
        tmp_path / "t.json", "brzydkie", timestamps=False
    )

    with pytest.raises(ValueError, match="znaczników czasu"):
        detection.detect_filter_words(tmp_path, source)


def test_censoring_removes_words_from_text_and_word_list(tmp_path):
    source = make_transcription(
        tmp_path / "t.json", "ale brzydkie, i very bad koniec"
    )

    txt, result = censor_transcription(
        tmp_path, source, detection.detect_filter_words(tmp_path, source)
    )

    segment = read(result)["segments"][0]
    assert segment["text"] == "ale ********, i **** *** koniec"
    assert segment["words"][1]["word"] == " ********,"

    for path in (txt, result):
        content = path.read_text(encoding="utf-8")
        assert "brzydkie" not in content
        assert "bad" not in content


def test_censoring_without_word_timestamps_keeps_text(tmp_path):
    text = "Brzydkie slowo, niebrzydkie"
    timed = make_transcription(tmp_path / "timed.json", text)
    untimed = make_transcription(
        tmp_path / "untimed.json", text, timestamps=False
    )

    _, result = censor_transcription(
        tmp_path, untimed, detection.detect_filter_words(tmp_path, timed)
    )

    assert read(result)["segments"][0]["text"] == (
        "******** slowo, niebrzydkie"
    )


def test_overlapping_mute_intervals_are_merged():
    matches = [
        {"start": 3, "end": 4},
        {"start": 0, "end": 1},
        {"start": 0.5, "end": 2},
    ]

    assert merge_intervals(matches) == [(0.0, 2.0), (3.0, 4.0)]
