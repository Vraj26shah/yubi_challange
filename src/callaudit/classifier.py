"""Sentence-level intent model.

One-vs-rest logistic regression over word (1-2) and character (2-5, word-bounded)
TF-IDF features, one model per speaker. Character n-grams carry most of the weight on
ASR text: they survive misspellings, Hinglish inflection ("bataiye"/"batao") and
partial words that a word-level model would treat as unseen.

Chosen over a transformer on purpose: it trains in about a second, runs at tens of
thousands of sentences per second on one core, is fully deterministic, and costs nothing
to host. The lexicon handles the precision end; this handles paraphrase.
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from pathlib import Path

import joblib
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.multiclass import OneVsRestClassifier
from sklearn.pipeline import FeatureUnion

from .models import Speaker
from .normalize import normalize
from .synth.phrases import AGENT, CUSTOMER, SLOTS
from .synth.render import fill

TRAIN_FAMILIES = ("a", "b")
HOLDOUT_FAMILY = "c"


@dataclass
class _SpeakerModel:
    labels: list[str]
    features: FeatureUnion
    clf: OneVsRestClassifier


def _bank(speaker: Speaker) -> dict[str, dict[str, list[str]]]:
    return AGENT if speaker is Speaker.AGENT else CUSTOMER


def labelled_sentences(speaker: Speaker, families: tuple[str, ...], seed: int,
                       fills_per_template: int = 6) -> list[tuple[str, str]]:
    rng = random.Random(seed)
    out: list[tuple[str, str]] = []
    for intent, fams in sorted(_bank(speaker).items()):
        for fam in families:
            for tmpl in fams.get(fam, []):
                n = fills_per_template if "{" in tmpl else 2
                for _ in range(n):
                    out.append((fill(tmpl, rng), intent))
    return out


class IntentModel:
    def __init__(self, models: dict[Speaker, _SpeakerModel]):
        self._models = models
        self._cache: dict[tuple[Speaker, str], np.ndarray] = {}
        self.cache_hits = 0
        self.cache_misses = 0

    @classmethod
    def train(cls, seed: int = 13) -> "IntentModel":
        models = {}
        for speaker in (Speaker.AGENT, Speaker.CUSTOMER):
            data = labelled_sentences(speaker, TRAIN_FAMILIES, seed)
            labels = sorted({i for _, i in data if i != "NEUTRAL"})
            x = [normalize(s) for s, _ in data]
            y = np.array([[1 if i == lab else 0 for lab in labels] for _, i in data])
            features = FeatureUnion([
                ("word", TfidfVectorizer(ngram_range=(1, 2), min_df=1, sublinear_tf=True)),
                ("char", TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), min_df=1, sublinear_tf=True)),
            ])
            xm = features.fit_transform(x)
            # Plain L2 logistic regression. Platt scaling on CV folds lowered ECE (0.055 -> 0.044)
            # but pushed neutral sentences over the confirm threshold: end-to-end precision fell
            # from 1.00 to 0.73. Under-confidence fails safe here (borderline -> human review).
            clf = OneVsRestClassifier(LogisticRegression(C=4.0, max_iter=2000, solver="liblinear"))
            clf.fit(xm, y)
            models[speaker] = _SpeakerModel(labels, features, clf)
        return cls(models)

    def labels(self, speaker: Speaker) -> list[str]:
        return self._models[speaker].labels

    def predict(self, speaker: Speaker, norm_sentences: list[str]) -> np.ndarray:
        """Probabilities, shape (len(norm_sentences), len(labels)). Input must be normalised."""
        m = self._models[speaker]
        todo = sorted({s for s in norm_sentences if (speaker, s) not in self._cache})
        self.cache_misses += len(todo)
        self.cache_hits += len(norm_sentences) - len(todo)
        if todo:
            probs = m.clf.predict_proba(m.features.transform(todo))
            for s, p in zip(todo, probs):
                self._cache[(speaker, s)] = p
        if not norm_sentences:
            return np.zeros((0, len(m.labels)))
        return np.vstack([self._cache[(speaker, s)] for s in norm_sentences])

    def clear_cache(self) -> None:
        self._cache.clear()
        self.cache_hits = self.cache_misses = 0

    def save(self, path: str | Path) -> None:
        joblib.dump(self._models, path)

    @classmethod
    def load(cls, path: str | Path) -> "IntentModel":
        return cls(joblib.load(path))


__all__ = ["IntentModel", "labelled_sentences", "TRAIN_FAMILIES", "HOLDOUT_FAMILY", "SLOTS"]
