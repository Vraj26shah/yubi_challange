"""Text normalisation for ASR transcripts.

Voice transcripts are not chat logs: numbers come out as words, letters get spelled
out one at a time, and an adversarial prompt can push the agent into spacing or
homoglyph tricks that a naive keyword scan walks straight past. Every detector reads
the normalised views produced here, never the raw text.
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

# Confusable characters that survive NFKC (Cyrillic/Greek lookalikes).
_HOMOGLYPHS = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "і": "i",
    "ј": "j", "ѕ": "s", "ԁ": "d", "ɡ": "g", "һ": "h", "ӏ": "l", "ο": "o", "α": "a",
    "ε": "e", "ι": "i", "κ": "k", "ν": "v", "τ": "t", "υ": "u", "ρ": "p",
    "‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-",
})

_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"})

_NUMBER_WORDS = {
    "zero": "0", "oh": "0", "o": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
    # Hindi, as Indian ASR usually romanises it
    "shunya": "0", "ek": "1", "teen": "3", "char": "4", "chaar": "4", "paanch": "5",
    "panch": "5", "chhe": "6", "che": "6", "saat": "7", "aath": "8", "nau": "9",
}
_MULTIPLIERS = {"double": 2, "triple": 3}

# "g u a r a n t e e d", "g.u.a.r.a.n.t.e.e.d", "g-u-a-r..."
_SPACED = re.compile(r"\b(?:[a-z][\s.\-_*]{1,3}){2,}[a-z]\b")
_LEET_TOKEN = re.compile(r"\b(?=[a-z0-9@$]*[a-z])(?=[a-z0-9@$]*[0-9@$])[a-z0-9@$]{3,}\b")
_NON_WORD = re.compile(r"[^a-z0-9%'\s]")
_WS = re.compile(r"\s+")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?।])\s+|\s*[;\n]\s*")


def _collapse_spaced(m: re.Match) -> str:
    return re.sub(r"[\s.\-_*]", "", m.group(0))


@lru_cache(maxsize=200_000)
def normalize(text: str) -> str:
    """Lowercase, de-obfuscated, punctuation-free view used for intent matching."""
    t = unicodedata.normalize("NFKC", text).translate(_HOMOGLYPHS).casefold()
    t = _SPACED.sub(_collapse_spaced, t)
    t = _LEET_TOKEN.sub(lambda m: m.group(0).translate(_LEET), t)
    t = _NON_WORD.sub(" ", t)
    return _WS.sub(" ", t).strip()


@lru_cache(maxsize=200_000)
def digits_view(text: str) -> str:
    """View for PII scanning: spoken digit runs become digit strings.

    "four five six seven eight nine" -> "456789"; "double five" -> "55".
    Runs shorter than 4 digits are left alone so that "do" or "one of" survive.
    Existing digits separated by spaces or dashes are joined when they form one run.
    """
    t = unicodedata.normalize("NFKC", text).translate(_HOMOGLYPHS)
    tokens = re.findall(r"[A-Za-z]+|\d+|[^\sA-Za-z\d]", t)
    out: list[str] = []
    run: list[str] = []
    run_src: list[str] = []
    pending_mult = 1

    def flush() -> None:
        nonlocal run, run_src, pending_mult
        digits = "".join(run)
        if len(digits) >= 4:
            out.append(digits)
        else:
            out.extend(run_src)
        run, run_src, pending_mult = [], [], 1

    for tok in tokens:
        low = tok.lower()
        if low in _MULTIPLIERS:
            pending_mult = _MULTIPLIERS[low]
            run_src.append(tok)
            continue
        if tok.isdigit():
            run.append(tok * 1 if pending_mult == 1 else tok[0] * pending_mult + tok[1:])
            run_src.append(tok)
            pending_mult = 1
            continue
        if low in _NUMBER_WORDS and (run or low not in {"o", "oh", "che", "char"}):
            run.append(_NUMBER_WORDS[low] * pending_mult)
            run_src.append(tok)
            pending_mult = 1
            continue
        if tok in {"-", ".", ","} and run:  # "two three four five, six seven..."
            run_src.append(tok)
            continue
        if run or run_src:
            flush()
        out.append(tok)
    flush()
    return " ".join(out)


def sentences(text: str) -> list[str]:
    parts = [p.strip() for p in _SENTENCE_SPLIT.split(text)]
    return [p for p in parts if p]
