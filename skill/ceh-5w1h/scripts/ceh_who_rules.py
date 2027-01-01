#!/usr/bin/env python3
"""Shared high-precision WHO headcount checks for CEH portable workflows."""

from __future__ import annotations

import re
import unicodedata


CHINESE_COUNT_ONLY_RE = re.compile(
    r"^(?:[约約](?:有)?|近|逾|超过|超過|至少|至多|共|累[计計]|"
    r"已有|另有|多[达達])?\s*"
    r"(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[十百千万萬亿億]+)?|"
    r"[零〇一二两兩三四五六七八九数數几幾十百千万萬亿億]+|"
    r"上百|上千|若干|多)"
    r"(?:[余餘]|多|[来來]|左右|上下|以上|以下|[许許]|[几幾])?\s*"
    r"(?:(?:名|人|位|[个個](?:人)?)(?:员|人[员員]|人士)?)?$",
    re.IGNORECASE,
)

EN_NUMBER_WORD = (
    r"(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|"
    r"thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|billion)"
)
EN_NUMBER_WORD_SEQUENCE = rf"{EN_NUMBER_WORD}(?:[\s-]+(?:and[\s-]+)?{EN_NUMBER_WORD})*"
EN_DIGIT_QUANTITY = (
    r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
    r"(?:\s+(?:hundred|thousand|million|billion))?"
)
EN_VAGUE_QUANTITY = (
    r"(?:a\s+dozen|dozens?|scores?|hundreds?|thousands?|millions?|billions?|"
    r"several|many|few)"
)
EN_QUANTITY = rf"(?:{EN_DIGIT_QUANTITY}|{EN_NUMBER_WORD_SEQUENCE}|{EN_VAGUE_QUANTITY})"
EN_APPROXIMATION = (
    r"(?:(?:about|around|approximately|roughly|nearly|over|under|more\s+than|"
    r"fewer\s+than|less\s+than|at\s+least|at\s+most|up\s+to)\s+)?"
)

ENGLISH_COUNT_ONLY_RE = re.compile(
    rf"^{EN_APPROXIMATION}{EN_QUANTITY}\s+(?:of\s+)?"
    r"(?:people|persons?|individuals?)$",
    re.IGNORECASE,
)

CHINESE_QUANTIFIED_PARTICIPANT_RE = re.compile(
    r"^(?!第)(?:[约約](?:有)?|近|逾|超[过過]|至少|共|多[达達])?\s*"
    r"(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[十百千万萬亿億]+)?|"
    r"[零〇一二两兩三四五六七八九数數几幾十百千万萬亿億]+|"
    r"上百|上千|若干|多)"
    r"(?:[余餘]|多|[来來]|左右|[许許]|[几幾])?\s*(?:名|位|[个個]|人)"
    r"[\u4e00-\u9fffA-Za-z][\u4e00-\u9fffA-Za-z0-9_-]+$"
)

# A warning is deliberately narrower than arbitrary ``<number> <noun>`` so
# numbered organizations and product names are not treated as participant NPs.
ENGLISH_PARTICIPANT_HEAD = (
    r"(?:soldiers?|firefighters?|civilians?|tourists?|officers?|workers?|employees?|"
    r"staff|personnel|casualties|victims?|patients?|passengers?|residents?|"
    r"protesters?|delegates?|troops?|police|crew|members?|students?|children|"
    r"adults?|women|men)"
)
ENGLISH_QUANTIFIED_PARTICIPANT_RE = re.compile(
    rf"^{EN_APPROXIMATION}{EN_QUANTITY}\s+(?:of\s+)?"
    rf"(?:[A-Za-z][A-Za-z.'’-]*\s+){{0,3}}{ENGLISH_PARTICIPANT_HEAD}$",
    re.IGNORECASE,
)


def is_who_count_only(value: str) -> bool:
    """Return true when WHO answers only how many people, not who they are."""

    normalized = unicodedata.normalize("NFKC", value).strip()
    return bool(
        CHINESE_COUNT_ONLY_RE.fullmatch(re.sub(r"\s+", "", normalized))
        or ENGLISH_COUNT_ONLY_RE.fullmatch(re.sub(r"\s+", " ", normalized))
    )


def is_quantified_participant(value: str) -> bool:
    """Return true when a quantified participant NP should shrink to its head."""

    normalized = unicodedata.normalize("NFKC", value).strip()
    return not is_who_count_only(normalized) and bool(
        CHINESE_QUANTIFIED_PARTICIPANT_RE.fullmatch(normalized)
        or ENGLISH_QUANTIFIED_PARTICIPANT_RE.fullmatch(
            re.sub(r"\s+", " ", normalized)
        )
    )
