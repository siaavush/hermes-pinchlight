"""Recognizes short phrases in an alphabet the wearer does not use, which are nearly always misheard noise."""

import unicodedata
from collections.abc import Iterable

MAX_WORDS = 2
MAX_LETTERS = 20  # Some languages have no spaces, so a whole sentence can look like one word.

_LATIN = (
    "af az bs ca cs cy da de en es et eu fi fil fr ga gl ha hr hu id ig is it jv lb lt lv mi ms mt nl no nb nn "
    "pl pt ro sk sl so sq sv sw tl tr uz vi xh yo zu"
)
_OTHER = {
    "ARABIC": "ar ckb fa ps sd ug ur",
    "ARMENIAN": "hy",
    "BENGALI": "as bn",
    "CJK": "ja yue zh",
    "CYRILLIC": "be bg kk ky mk mn ru sr tg uk",
    "DEVANAGARI": "hi mr ne",
    "ETHIOPIC": "am ti",
    "GEORGIAN": "ka",
    "GREEK": "el",
    "GUJARATI": "gu",
    "GURMUKHI": "pa",
    "HANGUL": "ko",
    "HEBREW": "he yi",
    "HIRAGANA": "ja",
    "KANNADA": "kn",
    "KATAKANA": "ja",
    "KHMER": "km",
    "LAO": "lo",
    "MALAYALAM": "ml",
    "MYANMAR": "my",
    "ORIYA": "or",
    "SINHALA": "si",
    "TAMIL": "ta",
    "TELUGU": "te",
    "THAI": "th",
}
_SCRIPTS = {code: {"LATIN"} for code in _LATIN.split()}
for _script, _codes in _OTHER.items():
    for _code in _codes.split():
        _SCRIPTS.setdefault(_code, {"LATIN"}).add(_script)


def scripts_for(languages: str) -> frozenset[str]:
    """The alphabets of a list such as "en, fa". Raises `ValueError` for an unknown code. Empty means no filter.

    Latin is always included: names and words like "OK" are written in it everywhere.
    """
    codes = [part.strip().lower().split("-")[0] for part in languages.split(",") if part.strip()]
    if unknown := [code for code in codes if code not in _SCRIPTS]:
        raise ValueError(f"unknown language code {', '.join(unknown)}")
    return frozenset().union(*(_SCRIPTS[code] for code in codes))


def is_stray(text: str, scripts: Iterable[str]) -> bool:
    """Whether a very short phrase has no letter from the wearer's alphabets."""
    allowed = set(scripts)
    letters = [char for char in text if char.isalpha()]
    if not allowed or not letters or len(letters) > MAX_LETTERS or len(text.split()) > MAX_WORDS:
        return False
    used = {unicodedata.name(char, "").split(" ")[0] for char in letters}
    known = {"LATIN", *_OTHER}
    return used <= known and not used & allowed
