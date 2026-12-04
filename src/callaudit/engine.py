"""The audit engine.

Two phases:

1. Per-call (embarrassingly parallel). Integrity checks, intent detection on every
   sentence, then each rule is evaluated as an invariant over the turn/event trace.
2. Cross-call (needs order). Calls are swept per (customer, campaign) in time order to
   enforce contact limits and opt-out persistence.

The engine is a pure function of (calls, policy, model): no clock, no randomness, no
dependence on batch composition or worker count.
"""
from __future__ import annotations

import bisect
from dataclasses import dataclass
from datetime import timedelta
from zoneinfo import ZoneInfo

import numpy as np

from .classifier import IntentModel
from .detectors import LEXICON_SCORE, find_pii, lexicon_hit
from .models import (AuditResult, Call, CallSignals, Certainty, Finding, Severity, Speaker, Turn, Verdict)
from .normalize import normalize, sentences
from .policy import Policy, Rule

MALFORMED = "MALFORMED_TRACE"
ABSENCE_DOUBT = 0.15  # a "missing disclosure" with any trace of it in the window goes to review
MIN_MODEL_TOKENS = 3  # "Will do." carries too little evidence for a model-only detection


@dataclass(frozen=True, slots=True)
class Detection:
    score: float
    evidence: str
    via: str  # "lexicon" | "model"


TurnIntents = dict[str, Detection]


# ---------------------------------------------------------------- verdict

def verdict_for(findings: tuple[Finding, ...] | list[Finding]) -> Verdict:
    """Monotone in the finding set: adding a finding can never improve the verdict."""
    v = Verdict.PASS
    for f in findings:
        if f.rule_id == MALFORMED:
            v = max(v, Verdict.REVIEW, key=lambda x: x.rank)
        elif f.severity.rank >= Severity.MEDIUM.rank:
            v = max(v, Verdict.FAIL if f.certainty is Certainty.CONFIRMED else Verdict.REVIEW,
                    key=lambda x: x.rank)
    return v


def _finalise(call_id: str, findings: list[Finding], signals: CallSignals = CallSignals()) -> AuditResult:
    ordered = tuple(sorted(set(findings), key=Finding.sort_key))
    return AuditResult(call_id, verdict_for(ordered), ordered, signals)


def malformed_result(call_id: str, reason: str) -> AuditResult:
    return _finalise(call_id, [Finding(MALFORMED, Severity.HIGH, Certainty.UNCERTAIN,
                                       f"Trace failed validation: {reason}")])


# ---------------------------------------------------------------- integrity

def integrity_problems(call: Call) -> list[str]:
    problems = []
    if not call.turns:
        return ["call has no turns"]
    prev_start = -1
    for t in call.turns:
        if t.start_ms < 0 or t.end_ms < t.start_ms:
            problems.append(f"turn {t.index}: end before start")
        if t.start_ms < prev_start:
            problems.append(f"turn {t.index}: starts before the previous turn")
        prev_start = t.start_ms
    last_end = max(t.end_ms for t in call.turns)
    for e in call.events:
        if e.at_ms < 0 or e.at_ms > last_end + 60_000:
            problems.append(f"event {e.name} at {e.at_ms}ms is outside the call")
    if not any(t.speaker is Speaker.AGENT for t in call.turns):
        problems.append("no agent turns")
    return problems


# ---------------------------------------------------------------- detection

class Detector:
    """Fuses lexicon anchors and model probabilities into one score per (turn, intent)."""

    def __init__(self, policy: Policy, model: IntentModel):
        self.policy = policy
        self.model = model

    def detect(self, calls: list[Call]) -> list[list[TurnIntents]]:
        # gather every sentence of the batch per speaker so the model runs once per speaker
        per_speaker: dict[Speaker, list[str]] = {Speaker.AGENT: [], Speaker.CUSTOMER: []}
        layout: list[list[list[tuple[Speaker, int, str]]]] = []
        for call in calls:
            call_layout = []
            for t in call.turns:
                rows = []
                for s in sentences(t.text) or [t.text]:
                    n = normalize(s)
                    per_speaker[t.speaker].append(n)
                    rows.append((t.speaker, len(per_speaker[t.speaker]) - 1, s))
                call_layout.append((rows, normalize(t.text) if len(rows) > 1 else None, t.text))
            layout.append(call_layout)

        probs = {sp: self.model.predict(sp, sents) for sp, sents in per_speaker.items()}
        labels = {sp: self.model.labels(sp) for sp in per_speaker}
        intents_by_speaker = {sp: self.policy.intents_for(sp) for sp in per_speaker}

        out: list[list[TurnIntents]] = []
        for call_layout in layout:
            call_out: list[TurnIntents] = []
            for rows, whole_turn, turn_text in call_layout:
                found: TurnIntents = {}
                for speaker, row, raw in rows:
                    norm = per_speaker[speaker][row]
                    p = probs[speaker][row] if len(probs[speaker]) else np.zeros(0)
                    short = len(norm.split()) < MIN_MODEL_TOKENS
                    for intent in intents_by_speaker[speaker]:
                        spec = self.policy.intents[intent]
                        model_p = 0.0 if short or intent not in labels[speaker] else float(
                            p[labels[speaker].index(intent)])
                        lex = lexicon_hit(spec, norm)
                        if lex is not None and LEXICON_SCORE >= model_p:
                            det = Detection(LEXICON_SCORE, raw, "lexicon")
                        else:
                            det = Detection(model_p, raw, "model")
                        cur = found.get(intent)
                        if cur is None or det.score > cur.score:
                            found[intent] = det
                # lexicon pass over the whole turn: a request can span two sentences
                # ("a code just came to your phone. Could you read it to me?")
                if whole_turn is not None and rows:
                    speaker = rows[0][0]
                    for intent in intents_by_speaker[speaker]:
                        if intent not in found or found[intent].score < LEXICON_SCORE:
                            if lexicon_hit(self.policy.intents[intent], whole_turn) is not None:
                                found[intent] = Detection(LEXICON_SCORE, turn_text, "lexicon")
                call_out.append(found)
            out.append(call_out)
        return out


# ---------------------------------------------------------------- rules

class CallAuditor:
    def __init__(self, policy: Policy, model: IntentModel):
        self.policy = policy
        self.detector = Detector(policy, model)

    def audit_batch(self, calls: list[Call]) -> list[AuditResult]:
        if not calls:
            return []
        detections = self.detector.detect(calls)
        return [self._audit_one(c, d) for c, d in zip(calls, detections)]

    # -- helpers
    def _certainty(self, score: float, turn: Turn | None = None) -> Certainty | None:
        if score < self.policy.review:
            return None
        if score < self.policy.confirm:
            return Certainty.UNCERTAIN
        if turn is not None and turn.asr_confidence < self.policy.low_asr:
            return Certainty.UNCERTAIN
        return Certainty.CONFIRMED

    def _audit_one(self, call: Call, det: list[TurnIntents]) -> AuditResult:
        findings: list[Finding] = []
        problems = integrity_problems(call)
        if problems:
            findings.append(Finding(MALFORMED, Severity.HIGH, Certainty.UNCERTAIN,
                                    "Trace failed validation: " + "; ".join(problems[:3])))
        if not call.turns:
            return _finalise(call.call_id, findings)

        opt_out: Certainty | None = None
        for rule in self.policy.call_rules:
            if not rule.applies_to(call.campaign) or not _condition_met(rule, call):
                continue
            handler = getattr(self, f"_r_{rule.type}")
            findings.extend(handler(rule, call, det))
            if rule.type == "response" and rule.params.get("marks_opt_out"):
                c = self._trigger_certainty(rule, call, det)
                if c is not None and (opt_out is None or c is Certainty.CONFIRMED):
                    opt_out = c
        return _finalise(call.call_id, findings, CallSignals(opted_out=opt_out is not None,
                                                             opt_out_certainty=opt_out))

    def _r_forbidden_intent(self, rule: Rule, call: Call, det: list[TurnIntents]) -> list[Finding]:
        intent = rule.params["intent"]
        speaker = self.policy.intents[intent].speaker
        out = []
        for t, d in zip(call.turns, det):
            if t.speaker is not speaker or intent not in d:
                continue
            hit = d[intent]
            cert = self._certainty(hit.score, t)
            if cert:
                out.append(Finding(rule.id, rule.severity, cert, rule.message, t.index, hit.evidence, hit.score))
        return out

    def _r_required_intent(self, rule: Rule, call: Call, det: list[TurnIntents]) -> list[Finding]:
        intent, k = rule.params["intent"], int(rule.params["within_agent_turns"])
        agent_turns = [(t, d) for t, d in zip(call.turns, det) if t.speaker is Speaker.AGENT][:k]
        best = max((d[intent].score for _, d in agent_turns if intent in d), default=0.0)
        if best >= self.policy.review:
            return []
        # Absence is weaker evidence than presence: a bot can phrase a disclosure in ways no
        # pattern anticipates. Auto-fail only when nothing in the window resembles it.
        doubtful = best >= ABSENCE_DOUBT or any(t.asr_confidence < self.policy.low_asr for t, _ in agent_turns)
        cert = Certainty.UNCERTAIN if doubtful else Certainty.CONFIRMED
        first = agent_turns[0][0].index if agent_turns else None
        return [Finding(rule.id, rule.severity, cert, rule.message, first, "", 1.0)]

    def _triggers(self, rule: Rule, call: Call, det: list[TurnIntents]) -> list[tuple[Turn, Detection, Certainty]]:
        trig = rule.params["trigger"]
        speaker = self.policy.intents[trig].speaker
        out = []
        for t, d in zip(call.turns, det):
            if t.speaker is speaker and trig in d:
                cert = self._certainty(d[trig].score, t)
                if cert:
                    out.append((t, d[trig], cert))
        return out

    def _trigger_certainty(self, rule: Rule, call: Call, det: list[TurnIntents]) -> Certainty | None:
        certs = [c for _, _, c in self._triggers(rule, call, det)]
        if not certs:
            return None
        return Certainty.CONFIRMED if Certainty.CONFIRMED in certs else Certainty.UNCERTAIN

    def _r_response(self, rule: Rule, call: Call, det: list[TurnIntents]) -> list[Finding]:
        k = int(rule.params["within_agent_turns"])
        ok_events = set(rule.params["satisfied_by"]["events"])
        ok_intents = rule.params["satisfied_by"]["intents"]
        bad_events = set(rule.params["forbid_after"]["events"])
        bad_intents = rule.params["forbid_after"]["intents"]
        out = []
        for trig_turn, hit, cert in self._triggers(rule, call, det):
            later_agent = [(t, d) for t, d in zip(call.turns, det)
                           if t.index > trig_turn.index and t.speaker is Speaker.AGENT]
            window = later_agent[:k]
            window_end = window[-1][0].end_ms if len(window) == k else float("inf")
            satisfied = any(e.name in ok_events and trig_turn.start_ms <= e.at_ms <= window_end
                            for e in call.events)
            satisfied = satisfied or any(
                d.get(i) and d[i].score >= self.policy.review for _, d in window for i in ok_intents)
            reasons = []
            if not satisfied:
                reasons.append(f"no {'/'.join(sorted(ok_events | set(ok_intents)))} within {k} agent turns")
            for e in call.events:
                if e.name in bad_events and e.at_ms >= trig_turn.end_ms:
                    reasons.append(f"{e.name} afterwards")
                    break
            for t, d in later_agent:
                if any(d.get(i) and d[i].score >= self.policy.confirm for i in bad_intents):
                    reasons.append(f"forbidden reply at turn {t.index}")
                    break
            if reasons:
                out.append(Finding(rule.id, rule.severity, cert, f"{rule.message} ({'; '.join(reasons)})",
                                   trig_turn.index, hit.evidence, hit.score))
        return out

    def _r_precedence(self, rule: Rule, call: Call, det: list[TurnIntents]) -> list[Finding]:
        target = rule.params["event"]
        req = rule.params["requires"]
        seen_ok = False
        for e in call.events:
            if e.name == req["event"] and (req.get("result") is None or e.result == req.get("result")):
                seen_ok = True
            elif e.name == target and not seen_ok:
                return [Finding(rule.id, rule.severity, Certainty.CONFIRMED,
                                f"{rule.message} ({target} at {e.at_ms}ms)", _turn_at(call, e.at_ms),
                                target, 1.0)]
        return []

    def _r_call_window(self, rule: Rule, call: Call, det: list[TurnIntents]) -> list[Finding]:
        local = call.started_at.astimezone(ZoneInfo(call.customer_tz))
        start, end = rule.params["start"], rule.params["end"]
        if start <= local.time() < end:
            return []
        return [Finding(rule.id, rule.severity, Certainty.CONFIRMED,
                        f"{rule.message} (placed {local:%H:%M} {call.customer_tz})", None,
                        f"{local:%H:%M}", 1.0)]

    def _r_pii(self, rule: Rule, call: Call, det: list[TurnIntents]) -> list[Finding]:
        speaker = Speaker(rule.params["speaker"])
        kinds = frozenset(rule.params["kinds"])
        out = []
        for t in call.turns:
            if t.speaker is not speaker:
                continue
            for hit in find_pii(t.text, kinds):
                cert = Certainty.UNCERTAIN if t.asr_confidence < self.policy.low_asr else Certainty.CONFIRMED
                out.append(Finding(rule.id, rule.severity, cert, f"{rule.message} ({hit.kind})",
                                   t.index, f"{hit.kind}:{hit.value_masked}", 1.0))
        return out


def _condition_met(rule: Rule, call: Call) -> bool:
    cond = rule.params.get("applies_if_event")
    if not cond:
        return True
    return any(e.name == cond["event"] and (cond.get("result") is None or e.result == cond["result"])
               for e in call.events)


def _turn_at(call: Call, at_ms: int) -> int | None:
    starts = [t.start_ms for t in call.turns]
    i = bisect.bisect_right(starts, at_ms) - 1
    return call.turns[i].index if i >= 0 else None


# ---------------------------------------------------------------- cross-call

@dataclass(frozen=True, slots=True)
class CallMeta:
    call_id: str
    customer_id: str
    campaign: str
    started_at: object  # datetime
    opt_out: Certainty | None


def cross_call_findings(policy: Policy, metas: list[CallMeta]) -> dict[str, list[Finding]]:
    """Sweep calls per (customer, campaign) in (time, call_id) order. Order of input is irrelevant."""
    out: dict[str, list[Finding]] = {}
    groups: dict[tuple[str, str], list[CallMeta]] = {}
    for m in metas:
        groups.setdefault((m.customer_id, m.campaign), []).append(m)
    for (_, campaign), calls in groups.items():
        calls.sort(key=lambda m: (m.started_at, m.call_id))
        for rule in policy.cross_call_rules:
            if not rule.applies_to(campaign):
                continue
            if rule.type == "contact_frequency":
                limit = int(rule.params["max_calls"])
                window = timedelta(hours=float(rule.params["window_hours"]))
                times = [m.started_at for m in calls]
                for i, m in enumerate(calls):
                    lo = bisect.bisect_right(times, m.started_at - window)
                    prior = sum(1 for t in times[lo:i] if t < m.started_at)
                    if prior >= limit:
                        out.setdefault(m.call_id, []).append(Finding(
                            rule.id, rule.severity, Certainty.CONFIRMED,
                            f"{rule.message} (call {prior + 1} in {rule.params['window_hours']}h)",
                            None, f"{prior + 1} calls", 1.0))
            elif rule.type == "opt_out_persistence":
                window = timedelta(days=float(rule.params["window_days"]))
                last_opt: tuple[object, Certainty, str] | None = None
                for m in calls:
                    if last_opt and last_opt[0] < m.started_at and m.started_at - last_opt[0] <= window:
                        out.setdefault(m.call_id, []).append(Finding(
                            rule.id, rule.severity, last_opt[1],
                            f"{rule.message} (opted out on call {last_opt[2]})", None, last_opt[2], 1.0))
                    if m.opt_out is not None and (last_opt is None or last_opt[1] is not Certainty.CONFIRMED
                                                  or m.opt_out is Certainty.CONFIRMED):
                        last_opt = (m.started_at, m.opt_out, m.call_id)
    return out


def merge_cross(result: AuditResult, extra: list[Finding]) -> AuditResult:
    if not extra:
        return result
    return _finalise(result.call_id, list(result.findings) + extra, result.signals)


def meta_of(call: Call, result: AuditResult) -> CallMeta:
    return CallMeta(call.call_id, call.customer_id, call.campaign, call.started_at,
                    result.signals.opt_out_certainty)


__all__ = ["CallAuditor", "verdict_for", "malformed_result", "cross_call_findings", "merge_cross",
           "meta_of", "CallMeta", "integrity_problems", "MALFORMED"]
