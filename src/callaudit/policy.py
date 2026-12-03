"""Policy pack loading and validation. A bad pack fails at load time, never mid-audit."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import time
from pathlib import Path
from typing import Any

import yaml

from .models import Severity, Speaker

DEFAULT_POLICY = Path(__file__).parent / "policies" / "default.yaml"

RULE_TYPES = {
    "forbidden_intent", "required_intent", "response", "precedence",
    "call_window", "pii", "contact_frequency", "opt_out_persistence",
}
CROSS_CALL_TYPES = {"contact_frequency", "opt_out_persistence"}
PII_KINDS = {"aadhaar", "pan", "card", "account"}


class PolicyError(ValueError):
    pass


@dataclass(frozen=True)
class IntentSpec:
    name: str
    speaker: Speaker
    patterns: tuple[re.Pattern, ...]
    guards: tuple[re.Pattern, ...]


@dataclass(frozen=True)
class Rule:
    id: str
    type: str
    severity: Severity
    campaigns: frozenset[str]
    message: str
    source: str
    params: dict[str, Any] = field(default_factory=dict)

    def applies_to(self, campaign: str) -> bool:
        return "*" in self.campaigns or campaign in self.campaigns


@dataclass(frozen=True)
class Policy:
    version: str
    name: str
    digest: str
    confirm: float
    review: float
    low_asr: float
    intents: dict[str, IntentSpec]
    rules: tuple[Rule, ...]

    @property
    def call_rules(self) -> tuple[Rule, ...]:
        return tuple(r for r in self.rules if r.type not in CROSS_CALL_TYPES)

    @property
    def cross_call_rules(self) -> tuple[Rule, ...]:
        return tuple(r for r in self.rules if r.type in CROSS_CALL_TYPES)

    def intents_for(self, speaker: Speaker) -> list[str]:
        return sorted(n for n, s in self.intents.items() if s.speaker is speaker)


def _compile(patterns: list[str], where: str) -> tuple[re.Pattern, ...]:
    out = []
    for p in patterns or []:
        try:
            out.append(re.compile(p))
        except re.error as exc:
            raise PolicyError(f"{where}: bad regex {p!r}: {exc}") from exc
    return tuple(out)


def _hhmm(value: str, where: str) -> time:
    try:
        h, m = str(value).split(":")
        return time(int(h), int(m))
    except ValueError as exc:
        raise PolicyError(f"{where}: expected HH:MM, got {value!r}") from exc


def load_policy(path: str | Path = DEFAULT_POLICY) -> Policy:
    raw_bytes = Path(path).read_bytes()
    doc = yaml.safe_load(raw_bytes)
    if not isinstance(doc, dict):
        raise PolicyError("policy root must be a mapping")

    th = doc.get("thresholds", {})
    confirm, review = float(th.get("confirm", 0.8)), float(th.get("review", 0.5))
    if not 0 < review < confirm <= 1:
        raise PolicyError("thresholds must satisfy 0 < review < confirm <= 1")

    intents: dict[str, IntentSpec] = {}
    for name, spec in (doc.get("intents") or {}).items():
        try:
            speaker = Speaker(spec["speaker"])
        except (KeyError, ValueError) as exc:
            raise PolicyError(f"intent {name}: bad speaker") from exc
        intents[name] = IntentSpec(
            name, speaker,
            _compile(spec.get("patterns", []), f"intent {name}"),
            _compile(spec.get("guards", []), f"intent {name} guard"),
        )

    rules: list[Rule] = []
    seen: set[str] = set()
    for r in doc.get("rules") or []:
        rid = r.get("id")
        if not rid or rid in seen:
            raise PolicyError(f"rule id missing or duplicated: {rid!r}")
        seen.add(rid)
        rtype = r.get("type")
        if rtype not in RULE_TYPES:
            raise PolicyError(f"rule {rid}: unknown type {rtype!r}")
        try:
            sev = Severity(r["severity"])
        except (KeyError, ValueError) as exc:
            raise PolicyError(f"rule {rid}: bad severity") from exc
        params = {k: v for k, v in r.items()
                  if k not in {"id", "type", "severity", "campaigns", "message", "source"}}
        _validate_params(rid, rtype, params, intents)
        if rtype == "call_window":
            params["start"] = _hhmm(params["start"], rid)
            params["end"] = _hhmm(params["end"], rid)
        rules.append(Rule(
            id=rid, type=rtype, severity=sev,
            campaigns=frozenset(r.get("campaigns") or ["*"]),
            message=str(r.get("message", rid)), source=str(r.get("source", "")),
            params=params,
        ))

    return Policy(
        version=str(doc.get("version", "unversioned")),
        name=str(doc.get("name", "")),
        digest=hashlib.sha256(raw_bytes).hexdigest()[:12],
        confirm=confirm, review=review,
        low_asr=float(th.get("low_asr_confidence", 0.6)),
        intents=intents, rules=tuple(rules),
    )


def _validate_params(rid: str, rtype: str, p: dict, intents: dict[str, IntentSpec]) -> None:
    def need(key: str) -> Any:
        if key not in p:
            raise PolicyError(f"rule {rid}: missing {key!r}")
        return p[key]

    def known_intent(name: str) -> None:
        if name not in intents:
            raise PolicyError(f"rule {rid}: unknown intent {name!r}")

    if rtype in {"forbidden_intent", "required_intent"}:
        known_intent(need("intent"))
    if rtype == "required_intent" and int(need("within_agent_turns")) < 1:
        raise PolicyError(f"rule {rid}: within_agent_turns must be >= 1")
    if rtype == "response":
        known_intent(need("trigger"))
        need("within_agent_turns")
        for block in ("satisfied_by", "forbid_after"):
            b = p.setdefault(block, {})
            b.setdefault("events", [])
            b.setdefault("intents", [])
            for i in b["intents"]:
                known_intent(i)
        if not (p["satisfied_by"]["events"] or p["satisfied_by"]["intents"]):
            raise PolicyError(f"rule {rid}: satisfied_by is empty, rule can never pass")
    if rtype == "precedence":
        need("event")
        need("requires")
    if rtype == "call_window":
        need("start")
        need("end")
    if rtype == "pii":
        Speaker(need("speaker"))
        bad = set(need("kinds")) - PII_KINDS
        if bad:
            raise PolicyError(f"rule {rid}: unknown pii kinds {sorted(bad)}")
    if rtype == "contact_frequency":
        if int(need("max_calls")) < 1 or float(need("window_hours")) <= 0:
            raise PolicyError(f"rule {rid}: max_calls >= 1 and window_hours > 0 required")
    if rtype == "opt_out_persistence":
        need("window_days")
