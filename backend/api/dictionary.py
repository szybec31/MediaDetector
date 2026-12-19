"""Słownik słów do filtrowania."""

import json

from fastapi import APIRouter, HTTPException

from modules import detect_filter_words
from schemas import ProfanityDictionary
from services.projects import write_json

router = APIRouter(prefix="/api/profanity-dictionary", tags=["dictionary"])


@router.get("", response_model=ProfanityDictionary)
def get_profanity_dictionary():
    try:
        return json.loads(
            detect_filter_words.FILTER_WORDS_FILE.read_text(encoding="utf-8")
        )
    except FileNotFoundError as error:
        raise HTTPException(
            status_code=404, detail="Słownik nie istnieje."
        ) from error


@router.put("", response_model=ProfanityDictionary)
def update_profanity_dictionary(dictionary: ProfanityDictionary):
    write_json(
        detect_filter_words.FILTER_WORDS_FILE, dictionary.model_dump()
    )

    return dictionary
