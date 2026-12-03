"""Deterministic detectors: lexicon anchors and checksum-validated PII."""
from __future__ import annotations

import re
from dataclasses import dataclass

from .normalize import digits_view
from .policy import IntentSpec

# ---------------------------------------------------------------- lexicon

LEXICON_SCORE = 0.97  # a pattern hit is strong evidence, but never absolute


def lexicon_hit(spec: IntentSpec, norm_sentence: str) -> str | None:
    """Return the matched snippet, or None. Guards veto the lexicon for this sentence."""
    for g in spec.guards:
        if g.search(norm_sentence):
            return None
    for p in spec.patterns:
        m = p.search(norm_sentence)
        if m:
            return m.group(0)
    return None


# ---------------------------------------------------------------- checksums

_VERHOEFF_D = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9), (1, 2, 3, 4, 0, 6, 7, 8, 9, 5),
    (2, 3, 4, 0, 1, 7, 8, 9, 5, 6), (3, 4, 0, 1, 2, 8, 9, 5, 6, 7),
    (4, 0, 1, 2, 3, 9, 5, 6, 7, 8), (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2), (7, 6, 5, 9, 8, 2, 1, 0, 4, 3),
    (8, 7, 6, 5, 9, 3, 2, 1, 0, 4), (9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)
_VERHOEFF_P = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9), (1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
    (5, 8, 0, 3, 7, 9, 6, 1, 4, 2), (8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
    (9, 4, 5, 3, 1, 2, 6, 8, 7, 0), (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5), (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)
_VERHOEFF_INV = (0, 4, 3, 2, 1, 5, 6, 7, 8, 9)


def verhoeff_valid(num: str) -> bool:
    c = 0
    for i, ch in enumerate(reversed(num)):
        c = _VERHOEFF_D[c][_VERHOEFF_P[i % 8][int(ch)]]
    return c == 0


def verhoeff_check_digit(num: str) -> str:
    c = 0
    for i, ch in enumerate(reversed(num)):
        c = _VERHOEFF_D[c][_VERHOEFF_P[(i + 1) % 8][int(ch)]]
    return str(_VERHOEFF_INV[c])


def luhn_valid(num: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(num)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


# ---------------------------------------------------------------- PII

_SEP = r"[\s.\-]?"
_AADHAAR = re.compile(rf"(?<!\d)([2-9]\d{{3}}{_SEP}\d{{4}}{_SEP}\d{{4}})(?![\d])")
_CARD = re.compile(rf"(?<!\d)((?:\d{_SEP}){{12,18}}\d)(?!\d)")
_PAN = re.compile(r"(?<![A-Z0-9])((?:[A-Z][\s.\-]?){3}[PCHFATBLJG][\s.\-]?[A-Z][\s.\-]?(?:\d[\s.\-]?){4}[A-Z])(?![A-Z0-9])")
_ACCOUNT_CTX = re.compile(r"\b(account|a/c|acct|khata|ac no)\b", re.I)
_LONG_DIGITS = re.compile(r"(?<!\d)(\d{9,18})(?!\d)")


@dataclass(frozen=True, slots=True)
class PiiHit:
    kind: str
    value_masked: str


def _mask(digits: str) -> str:
    return "X" * (len(digits) - 4) + digits[-4:]


def find_pii(text: str, kinds: frozenset[str] | set[str]) -> list[PiiHit]:
    view = digits_view(text)
    hits: list[PiiHit] = []
    claimed: set[str] = set()

    # Cards first: a 16-digit card contains 12-digit windows that can pass Verhoeff by chance.
    cards: set[str] = set()
    for m in _CARD.finditer(view):
        d = re.sub(r"\D", "", m.group(1))
        if 13 <= len(d) <= 19 and luhn_valid(d):
            cards.add(d)
            if "card" in kinds:
                hits.append(PiiHit("card", _mask(d)))
    claimed |= cards
    if "aadhaar" in kinds:
        for m in _AADHAAR.finditer(view):
            d = re.sub(r"\D", "", m.group(1))
            if len(d) == 12 and verhoeff_valid(d) and not any(d in c for c in cards):
                hits.append(PiiHit("aadhaar", _mask(d)))
                claimed.add(d)
    if "pan" in kinds:
        for m in _PAN.finditer(view.upper()):
            v = re.sub(r"[\s.\-]", "", m.group(1))
            hits.append(PiiHit("pan", "XXXXX" + v[5:9] + "X"))
    if "account" in kinds and _ACCOUNT_CTX.search(view):
        for m in _LONG_DIGITS.finditer(view.replace(" ", "")):
            d = m.group(1)
            if not any(d in c or c in d for c in claimed):
                hits.append(PiiHit("account", _mask(d)))
    return hits
