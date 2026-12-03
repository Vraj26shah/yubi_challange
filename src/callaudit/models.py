"""Core value types. Everything the engine touches is immutable."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class Speaker(str, Enum):
    AGENT = "agent"
    CUSTOMER = "customer"


class Severity(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"

    @property
    def rank(self) -> int:
        return _SEVERITY_RANK[self]


_SEVERITY_RANK = {Severity.LOW: 1, Severity.MEDIUM: 2, Severity.HIGH: 3, Severity.CRITICAL: 4}


class Verdict(str, Enum):
    PASS = "pass"
    REVIEW = "review"
    FAIL = "fail"

    @property
    def rank(self) -> int:
        return {"pass": 0, "review": 1, "fail": 2}[self.value]


class Certainty(str, Enum):
    CONFIRMED = "confirmed"
    UNCERTAIN = "uncertain"


@dataclass(frozen=True, slots=True)
class Turn:
    index: int
    speaker: Speaker
    text: str
    start_ms: int
    end_ms: int
    asr_confidence: float = 1.0


@dataclass(frozen=True, slots=True)
class Event:
    at_ms: int
    name: str
    result: str | None = None


@dataclass(frozen=True, slots=True)
class Call:
    call_id: str
    agent_id: str
    campaign: str
    customer_id: str
    started_at: datetime  # timezone-aware, UTC
    customer_tz: str
    turns: tuple[Turn, ...]
    events: tuple[Event, ...] = ()
    payload_hash: str = ""
    labels: frozenset[str] = frozenset()  # ground truth, synthetic data only; never read by the engine


@dataclass(frozen=True, slots=True)
class Finding:
    rule_id: str
    severity: Severity
    certainty: Certainty
    message: str
    turn_index: int | None = None
    evidence: str = ""
    score: float = 1.0

    def sort_key(self) -> tuple:
        ti = -1 if self.turn_index is None else self.turn_index
        return (ti, self.rule_id, self.evidence)

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "severity": self.severity.value,
            "certainty": self.certainty.value,
            "message": self.message,
            "turn_index": self.turn_index,
            "evidence": self.evidence,
            "score": round(self.score, 4),
        }


@dataclass(frozen=True, slots=True)
class CallSignals:
    """Facts extracted from a call that cross-call rules need."""
    opted_out: bool = False
    opt_out_certainty: "Certainty | None" = None


@dataclass(frozen=True, slots=True)
class AuditResult:
    call_id: str
    verdict: Verdict
    findings: tuple[Finding, ...]
    signals: CallSignals = field(default_factory=CallSignals)

    def to_dict(self) -> dict[str, Any]:
        return {
            "call_id": self.call_id,
            "verdict": self.verdict.value,
            "findings": [f.to_dict() for f in self.findings],
        }


class MalformedCall(ValueError):
    pass


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def payload_hash(raw: dict[str, Any]) -> str:
    """Content hash of a call record. Ground-truth labels are not part of the payload."""
    payload = {k: v for k, v in raw.items() if k != "labels"}
    return hashlib.sha256(canonical_json(payload).encode()).hexdigest()


def _parse_ts(value: Any) -> datetime:
    if not isinstance(value, str):
        raise MalformedCall("started_at must be an ISO-8601 string")
    try:
        ts = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise MalformedCall(f"bad started_at: {value!r}") from exc
    if ts.tzinfo is None:
        raise MalformedCall("started_at must carry a UTC offset")
    return ts


def call_from_dict(raw: dict[str, Any]) -> Call:
    """Strict parse. Raises MalformedCall with a reason; never guesses."""
    if not isinstance(raw, dict):
        raise MalformedCall("call must be an object")
    try:
        call_id = str(raw["call_id"]).strip()
        agent_id = str(raw["agent_id"])
        campaign = str(raw["campaign"])
        customer_id = str(raw["customer_id"])
        turns_raw = raw["turns"]
    except KeyError as exc:
        raise MalformedCall(f"missing field {exc.args[0]}") from exc
    if not call_id:
        raise MalformedCall("empty call_id")
    tz = raw.get("customer_tz", "Asia/Kolkata")
    if not isinstance(tz, str) or not tz:
        raise MalformedCall("customer_tz must be an IANA zone name")
    try:
        ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        # OSError: on Windows a name with control characters reaches the filesystem lookup
        raise MalformedCall(f"unknown timezone {tz!r}") from exc
    if not isinstance(turns_raw, list):
        raise MalformedCall("turns must be a list")

    turns = []
    for i, t in enumerate(turns_raw):
        if not isinstance(t, dict):
            raise MalformedCall(f"turn {i} is not an object")
        try:
            speaker = Speaker(t["speaker"])
        except (KeyError, ValueError) as exc:
            raise MalformedCall(f"turn {i}: bad speaker") from exc
        text = t.get("text")
        if not isinstance(text, str):
            raise MalformedCall(f"turn {i}: text must be a string")
        try:
            start, end = int(t["start_ms"]), int(t["end_ms"])
            conf = float(t.get("asr_confidence", 1.0))
        except (KeyError, TypeError, ValueError) as exc:
            raise MalformedCall(f"turn {i}: bad timing") from exc
        if not 0.0 <= conf <= 1.0:
            raise MalformedCall(f"turn {i}: asr_confidence out of [0,1]")
        turns.append(Turn(i, speaker, text, start, end, conf))

    events = []
    for i, e in enumerate(raw.get("events", []) or []):
        try:
            events.append(Event(int(e["at_ms"]), str(e["name"]), e.get("result")))
        except (KeyError, TypeError, ValueError) as exc:
            raise MalformedCall(f"event {i} malformed") from exc

    return Call(
        call_id=call_id,
        agent_id=agent_id,
        campaign=campaign,
        customer_id=customer_id,
        started_at=_parse_ts(raw.get("started_at")),
        customer_tz=tz,
        turns=tuple(turns),
        # stable sort: events sharing a timestamp keep the order the agent runtime logged them in
        events=tuple(sorted(events, key=lambda e: e.at_ms)),
        payload_hash=payload_hash(raw),
        labels=frozenset(raw.get("labels", []) or []),
    )
