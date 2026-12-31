"""Recognizes short phrases in a language the wearer does not speak, which are nearly always misheard noise."""

import re
import unicodedata
from dataclasses import dataclass

MAX_WORDS = 2
MAX_LETTERS = 20  # Some languages have no spaces, so a whole sentence can look like one word.
MIN_PROBABILITY = 0.6

# Common answers and requests. One word is too little to detect a language reliably, so these always count.
_KEEP = re.compile(
    r"(?:stop|cancel|never\s*mind|yes|no|okay|ok|new\s+(?:conversation|chat)|reset|sí|oui|non|ja|nein"
    r"|بس\s*کن|ولش\s*کن|آره|بله|نه|باشه)[.!؟?\s]*",
    re.I,
)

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


# Codes for close relatives that speech services mix up or name differently.
_SAME = {"nb": "no", "nn": "no", "fil": "tl", "ckb": "ku", "yue": "zh"}


@dataclass(frozen=True, slots=True)
class SpokenLanguages:
    """The languages the wearer speaks. With none, nothing is filtered."""

    codes: frozenset[str] = frozenset()
    scripts: frozenset[str] = frozenset()

    @classmethod
    def parse(cls, languages: str) -> "SpokenLanguages":
        """Reads a list such as "en, fa". Raises `ValueError` for an unknown code."""
        codes = [part.strip().lower().split("-")[0] for part in languages.split(",") if part.strip()]
        if unknown := [code for code in codes if code not in _SCRIPTS]:
            raise ValueError(f"unknown language code {', '.join(unknown)}")
        # Every entry includes Latin: names and words like "OK" are written in it everywhere.
        scripts = frozenset().union(*(_SCRIPTS[code] for code in codes))
        return cls(frozenset(_SAME.get(code, code) for code in codes), scripts)

    def is_stray(self, text: str, language: str | None = None, probability: float | None = None) -> bool:
        """Whether a very short phrase is probably noise.

        `language` and `probability` are what the speech service detected. Hermes 1.1.2 and older do not pass
        them on, and some services never report them; then only the alphabet counts.
        """
        letters = [char for char in text if char.isalpha()]
        if not self.codes or not letters or len(letters) > MAX_LETTERS or len(text.split()) > MAX_WORDS:
            return False
        if _KEEP.fullmatch(text.strip()):
            return False
        if language is not None and _SAME.get(language, language) not in self.codes:
            return True
        if probability is not None and probability < MIN_PROBABILITY:
            return True
        used = {unicodedata.name(char, "").split(" ")[0] for char in letters}
        return used <= {"LATIN", *_OTHER} and not used & self.scripts
