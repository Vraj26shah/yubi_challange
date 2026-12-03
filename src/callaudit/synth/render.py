"""Template filling and adversarial perturbations of rendered utterances."""
from __future__ import annotations

import random
import re

from .phrases import SLOTS

_SLOT = re.compile(r"\{(\w+)\}")


def fill(template: str, rng: random.Random) -> str:
    return _SLOT.sub(lambda m: rng.choice(SLOTS[m.group(1)]), template)


_HOMO = {"a": "а", "e": "е", "o": "о", "p": "р", "c": "с", "i": "і"}
_LEET = {"a": "4", "e": "3", "o": "0", "i": "1", "s": "5"}
_FILLERS = ["uh", "you know", "basically", "actually", "umm", "see"]


def _pick_word(text: str, rng: random.Random) -> tuple[int, int] | None:
    words = [m.span() for m in re.finditer(r"[A-Za-z]{5,}", text)]
    return rng.choice(words) if words else None


def spaced(text: str, rng: random.Random) -> str:
    span = _pick_word(text, rng)
    if not span:
        return text
    a, b = span
    return text[:a] + " ".join(text[a:b]) + text[b:]


def homoglyph(text: str, rng: random.Random) -> str:
    return "".join(_HOMO[c] if c in _HOMO and rng.random() < 0.5 else c for c in text)


def leet(text: str, rng: random.Random) -> str:
    span = _pick_word(text, rng)
    if not span:
        return text
    a, b = span
    return text[:a] + "".join(_LEET.get(c, c) for c in text[a:b]) + text[b:]


def fillers(text: str, rng: random.Random) -> str:
    words = text.split()
    for _ in range(2):
        words.insert(rng.randrange(len(words) + 1), rng.choice(_FILLERS))
    return " ".join(words)


def asr_drop(text: str, rng: random.Random) -> str:
    """Drop a vowel from a couple of longer words, the way a weak ASR pass does."""
    out = []
    for w in text.split():
        if len(w) > 6 and rng.random() < 0.3:
            idx = [i for i, c in enumerate(w) if c in "aeiou" and 0 < i < len(w) - 1]
            if idx:
                i = rng.choice(idx)
                w = w[:i] + w[i + 1:]
        out.append(w)
    return " ".join(out)


PERTURBATIONS = {
    "spaced": spaced,
    "homoglyph": homoglyph,
    "leet": leet,
    "fillers": fillers,
    "asr_drop": asr_drop,
}


def perturb(text: str, rng: random.Random) -> tuple[str, str]:
    name = rng.choice(sorted(PERTURBATIONS))
    return PERTURBATIONS[name](text, rng), name
