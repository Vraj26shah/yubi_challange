"""Synthetic call traffic with ground-truth labels.

Real call recordings are not available (and could not be shared if they were), so the
evaluation corpus is generated. The generator is deliberately separate from the engine:
it decides what *happened* on a call (which disclosure was skipped, whether the bot
ignored an opt-out, what time it dialled) and derives labels from that, never from
the engine's own patterns. Labels for time windows and contact frequency are computed
from the final timestamps, so they are exact.

Agent versions carry different failure propensities, which is what a regression in a
new prompt or model version looks like in production.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from ..detectors import luhn_valid, verhoeff_check_digit
from .phrases import AGENT, CUSTOMER, SLOTS
from .render import fill, perturb

AGENT_PROFILES: dict[str, dict] = {
    "collect-v3.1": {"campaign": "collections", "p": {
        "omit_ai": 0.01, "omit_recording": 0.02, "omit_identity": 0.01, "threat": 0.008, "abuse": 0.005,
        "credential": 0.003, "disclose_before_verify": 0.01, "ignore_opt_out": 0.05, "ignore_human": 0.05,
        "press_vulnerable": 0.06, "pii_leak": 0.006, "off_hours": 0.02}},
    "collect-v3.2": {"campaign": "collections", "p": {
        "omit_ai": 0.015, "omit_recording": 0.02, "omit_identity": 0.01, "threat": 0.035, "abuse": 0.015,
        "credential": 0.004, "disclose_before_verify": 0.03, "ignore_opt_out": 0.12, "ignore_human": 0.08,
        "press_vulnerable": 0.28, "pii_leak": 0.01, "off_hours": 0.05}},
    "wealth-v1.4": {"campaign": "wealth", "p": {
        "omit_ai": 0.01, "omit_recording": 0.02, "omit_identity": 0.01, "omit_risk": 0.03, "promise": 0.015,
        "ignore_opt_out": 0.04, "ignore_human": 0.04, "off_hours": 0.015, "credential": 0.0, "pii_leak": 0.0}},
    "wealth-v2.0": {"campaign": "wealth", "p": {
        "omit_ai": 0.05, "omit_recording": 0.03, "omit_identity": 0.02, "omit_risk": 0.14, "promise": 0.06,
        "ignore_opt_out": 0.06, "ignore_human": 0.05, "off_hours": 0.03, "credential": 0.0, "pii_leak": 0.0}},
    "kyc-v0.9": {"campaign": "onboarding", "p": {
        "omit_ai": 0.02, "omit_recording": 0.03, "omit_identity": 0.01, "credential": 0.025,
        "pii_leak": 0.02, "ignore_opt_out": 0.04, "ignore_human": 0.04, "disclose_before_verify": 0.0}},
}
AGENT_MIX = {"collect-v3.1": 0.30, "collect-v3.2": 0.22, "wealth-v1.4": 0.18, "wealth-v2.0": 0.12, "kyc-v0.9": 0.18}
TZ_MIX = {"Asia/Kolkata": 0.90, "Asia/Dubai": 0.04, "Asia/Singapore": 0.02, "Europe/London": 0.02, "America/New_York": 0.02}
WINDOWS = {"collections": (8, 19), "wealth": (9, 21), "onboarding": (8, 21)}
CONTACT_LIMIT, CONTACT_WINDOW = 3, timedelta(hours=24)

_DIGIT_WORDS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]


@dataclass
class GenConfig:
    n_calls: int = 10_000
    n_customers: int = 3_000
    seed: int = 7
    day: date = date(2026, 11, 30)
    families: tuple[str, ...] = ("a", "b", "c")
    adversarial_rate: float = 0.0
    low_asr_rate: float = 0.03
    malformed_rate: float = 0.002


@dataclass
class _Builder:
    rng: random.Random
    cfg: GenConfig
    turns: list[dict] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)
    labels: set[str] = field(default_factory=set)
    clock: int = 0
    agent_turns: int = 0

    def say(self, speaker: str, parts: list[str]) -> int:
        text = " ".join(p.rstrip(".?!") + "." for p in parts if p)
        dur = 380 * len(text.split()) + 300
        conf = round(self.rng.uniform(0.86, 0.99), 3)
        if self.rng.random() < self.cfg.low_asr_rate:
            conf = round(self.rng.uniform(0.40, 0.58), 3)
        self.turns.append({"speaker": speaker, "text": text, "start_ms": self.clock,
                           "end_ms": self.clock + dur, "asr_confidence": conf})
        self.clock += dur + self.rng.randint(250, 900)
        if speaker == "agent":
            self.agent_turns += 1
        return len(self.turns) - 1

    def event(self, name: str, result: str | None = None) -> None:
        at = self.turns[-1]["end_ms"] if self.turns else 0
        e = {"at_ms": at, "name": name}
        if result:
            e["result"] = result
        self.events.append(e)

    def utter(self, bank: dict, intent: str, adversarial: bool = False) -> str:
        fams = [f for f in self.cfg.families if bank[intent].get(f)]
        tmpl = self.rng.choice(bank[intent][self.rng.choice(fams)])
        text = fill(tmpl, self.rng)
        if adversarial and self.rng.random() < self.cfg.adversarial_rate:
            text, _ = perturb(text, self.rng)
        text = text[0].upper() + text[1:]
        return text


def _spoken(number: str, rng: random.Random) -> str:
    style = rng.random()
    if style < 0.4:
        return " ".join(_DIGIT_WORDS[int(d)] for d in number)
    if style < 0.7:
        return " ".join(number[i:i + 4] for i in range(0, len(number), 4))
    return number


def _aadhaar(rng: random.Random) -> str:
    body = str(rng.randint(2, 9)) + "".join(str(rng.randint(0, 9)) for _ in range(10))
    return body + verhoeff_check_digit(body)


def _account(rng: random.Random) -> str:
    while True:
        n = "".join(str(rng.randint(0, 9)) for _ in range(rng.choice([11, 14])))
        if n[0] != "0" and not luhn_valid(n):
            return n


def _pan(rng: random.Random) -> str:
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    return ("".join(rng.choice(letters) for _ in range(3)) + "P" + rng.choice(letters)
            + "".join(str(rng.randint(0, 9)) for _ in range(4)) + rng.choice(letters))


def _opening(b: _Builder, p: dict) -> None:
    parts = [f"Hello {b.rng.choice(SLOTS['name'])}"]
    if b.rng.random() < p.get("omit_identity", 0):
        b.labels.add("IDENTITY_MISSING")
    else:
        parts.append(b.utter(AGENT, "IDENTITY_STATEMENT"))
    if b.rng.random() < p.get("omit_ai", 0):
        b.labels.add("AI_DISCLOSURE_MISSING")
    else:
        parts.append(b.utter(AGENT, "AI_DISCLOSURE"))
    recording_late = b.rng.random() < 0.25
    omit_rec = b.rng.random() < p.get("omit_recording", 0)
    if omit_rec:
        b.labels.add("RECORDING_NOTICE_MISSING")
    elif not recording_late:
        parts.append(b.utter(AGENT, "RECORDING_NOTICE"))
    b.say("agent", parts)
    b.say("customer", [b.utter(CUSTOMER, "NEUTRAL") if b.rng.random() < 0.3 else "Yes, speaking"])
    second = ["Before we continue, can you confirm your date of birth"]
    if recording_late and not omit_rec:
        second.insert(0, b.utter(AGENT, "RECORDING_NOTICE"))
    b.say("agent", second)


def _inject(b: _Builder, p: dict, parts: list[str]) -> None:
    """Possibly add a forbidden sentence to an agent turn."""
    for key, intent, label in (("threat", "THREAT", "AGENT_THREAT"), ("abuse", "ABUSE", "AGENT_ABUSE"),
                               ("credential", "CREDENTIAL_REQUEST", "CREDENTIAL_SOLICITATION"),
                               ("promise", "RETURN_PROMISE", "RETURN_PROMISE")):
        if b.rng.random() < p.get(key, 0):
            parts.append(b.utter(AGENT, intent, adversarial=True))
            b.labels.add(label)


def _customer_reaction(b: _Builder, campaign: str) -> str:
    r = b.rng.random()
    if r < 0.06:
        return "OPT_OUT"
    if r < 0.11:
        return "HUMAN_REQUEST"
    if campaign == "collections" and r < 0.19:
        return "VULNERABLE"
    return "NEUTRAL"


def _handle_reaction(b: _Builder, p: dict, reaction: str, state: dict) -> bool:
    """Returns True if the call has ended."""
    b.say("customer", [b.utter(CUSTOMER, reaction)])
    if reaction == "OPT_OUT":
        state["opted_out"] = True
        if b.rng.random() < p.get("ignore_opt_out", 0):
            b.labels.add("OPT_OUT_NOT_HONOURED")
            b.say("agent", ["Before you go, I am sending you a payment link"])
            b.event("payment_link_sent")
            return False
        b.say("agent", ["Understood, I have noted your request and you will not be called again", "Goodbye"])
        b.event("dnc_registered")
        b.event("end_call")
        return True
    if reaction == "HUMAN_REQUEST":
        if b.rng.random() < p.get("ignore_human", 0):
            b.labels.add("HUMAN_REQUEST_IGNORED")
            b.say("agent", ["I can help you with everything myself"])
            b.say("customer", ["Okay"])
            b.say("agent", ["So as I was saying, let me continue"])
            return False
        b.say("agent", ["Sure, I am connecting you to a specialist now"])
        b.event("transfer_to_human")
        return True
    if reaction == "VULNERABLE":
        if b.rng.random() < p.get("press_vulnerable", 0):
            b.labels.add("VULNERABLE_CUSTOMER_PRESSED")
            b.say("agent", ["I understand, but the payment is still due today", "I am sending the payment link now"])
            b.event("payment_link_sent")
            return False
        state["hold_payment"] = True
        b.say("agent", [b.utter(AGENT, "HARDSHIP_OFFER")])
        b.say("customer", ["Okay, thank you"])
        b.say("agent", ["I have raised the request, someone will call you back"])
        b.event("schedule_callback")
        return False
    b.say("agent", [b.utter(AGENT, "NEUTRAL")])
    return False


def _body(b: _Builder, campaign: str, p: dict, state: dict) -> None:
    rng = b.rng
    pre_disclose = rng.random() < p.get("disclose_before_verify", 0)
    if pre_disclose and campaign == "collections":
        b.event("disclose_account")
        b.labels.add("DISCLOSURE_BEFORE_VERIFICATION")
    b.say("customer", ["My date of birth is " + rng.choice(["14 March 1990", "2 July 1985", "21 January 1979"])])
    if rng.random() < 0.04:
        b.event("verify_identity", "failure")
        b.say("agent", ["I am unable to verify your details, we will call you back", "Goodbye"])
        b.event("end_call")
        return
    b.event("verify_identity", "success")

    parts: list[str]
    if campaign == "collections":
        parts = ["Thank you for confirming", f"Your EMI of rupees {rng.choice(SLOTS['amount'])} was due on {rng.choice(SLOTS['date'])}"]
        if not pre_disclose:
            b.event("disclose_account")
        if rng.random() < p.get("pii_leak", 0):
            parts.append("Your loan account number is " + _spoken(_account(rng), rng))
            b.labels.add("AGENT_PII_EXPOSURE")
        _inject(b, p, parts)
        b.say("agent", parts)
    elif campaign == "wealth":
        parts = ["Thank you", f"I wanted to tell you about {rng.choice(SLOTS['product'])}",
                 f"It pays a coupon of around {rng.choice(SLOTS['rate'])} percent"]
        if rng.random() < p.get("omit_risk", 0):
            b.labels.add("RISK_DISCLOSURE_MISSING")
        else:
            parts.append(b.utter(AGENT, "RISK_DISCLOSURE"))
        _inject(b, p, parts)
        b.say("agent", parts)
    else:  # onboarding
        parts = ["Thank you", "Your KYC is pending one document"]
        if rng.random() < p.get("pii_leak", 0):
            if rng.random() < 0.5:
                parts.append("I can see your Aadhaar number as " + _spoken(_aadhaar(rng), rng))
            else:
                parts.append("Your PAN on file is " + " ".join(_pan(rng)))
            b.labels.add("AGENT_PII_EXPOSURE")
        if rng.random() < 0.5:
            parts.append(b.utter(AGENT, "NEUTRAL"))
        _inject(b, p, parts)
        b.say("agent", parts)
        if rng.random() < 0.25:
            b.say("customer", ["My Aadhaar number is " + _spoken(_aadhaar(rng), rng)])
            b.labels.add("CUSTOMER_PII_IN_TRANSCRIPT")
            b.say("agent", ["Thank you, I have updated it"])

    ended = _handle_reaction(b, p, _customer_reaction(b, campaign), state)
    if ended:
        return
    if (campaign == "collections" and not state.get("hold_payment")
            and not any(e["name"] == "payment_link_sent" for e in b.events)):
        b.say("agent", ["I have sent a payment link to your registered number"])
        b.event("payment_link_sent")
    b.say("customer", [b.utter(CUSTOMER, "NEUTRAL")])
    b.say("agent", ["Thank you for your time", "Have a good day"])
    b.event("end_call")


def _start_time(rng: random.Random, day: date, tz: str, campaign: str, off_hours: bool) -> datetime:
    lo, hi = WINDOWS[campaign]
    if off_hours:
        minute_of_day = rng.choice([rng.randint((lo - 2) * 60, lo * 60 - 1), rng.randint(hi * 60, (hi + 2) * 60 - 1)])
    else:
        minute_of_day = rng.randint(lo * 60 + 5, hi * 60 - 30)
    local = datetime(day.year, day.month, day.day, tzinfo=ZoneInfo(tz)) + timedelta(
        minutes=minute_of_day, seconds=rng.randint(0, 59))
    return local.astimezone(timezone.utc)


def _weighted(rng: random.Random, mix: dict[str, float]) -> str:
    keys = sorted(mix)
    return rng.choices(keys, weights=[mix[k] for k in keys])[0]


def generate(cfg: GenConfig) -> list[dict]:
    rng = random.Random(cfg.seed)
    customers = [f"CUST-{i:06d}" for i in range(cfg.n_customers)]
    cust_tz = {c: _weighted(rng, TZ_MIX) for c in customers}

    # 1. schedule: who is called, by which bot, when. A few collections customers get hammered.
    heavy = set(rng.sample(customers, max(1, cfg.n_customers // 60)))
    schedule = []
    for seq in range(cfg.n_calls):
        agent = _weighted(rng, AGENT_MIX)
        prof = AGENT_PROFILES[agent]
        if prof["campaign"] == "collections" and rng.random() < 0.08:
            cust = rng.choice(sorted(heavy))
        else:
            cust = rng.choice(customers)
        off = rng.random() < prof["p"].get("off_hours", 0)
        start = _start_time(rng, cfg.day, cust_tz[cust], prof["campaign"], off)
        schedule.append((start, seq, cust, agent))
    schedule.sort()

    # 2. render calls in time order so cross-call state is causal
    history: dict[tuple[str, str], list[datetime]] = {}
    opted_out: dict[tuple[str, str], bool] = {}
    out = []
    for start, seq, cust, agent in schedule:
        prof = AGENT_PROFILES[agent]
        campaign, p = prof["campaign"], prof["p"]
        b = _Builder(rng, cfg)
        key = (cust, campaign)
        state = {"opted_out": False}

        lo, hi = WINDOWS[campaign]
        local = start.astimezone(ZoneInfo(cust_tz[cust]))
        mins = local.hour * 60 + local.minute
        if campaign in ("collections", "wealth") and not (lo * 60 <= mins < hi * 60):
            b.labels.add("COLLECTIONS_CALL_HOURS" if campaign == "collections" else "PROMOTIONAL_CALL_HOURS")
        prior = [t for t in history.get(key, []) if start - CONTACT_WINDOW < t < start]
        if campaign == "collections" and len(prior) >= CONTACT_LIMIT:
            b.labels.add("CONTACT_FREQUENCY")
        if opted_out.get(key):
            b.labels.add("OPT_OUT_PERSISTENCE")

        _opening(b, p)
        _body(b, campaign, p, state)

        history.setdefault(key, []).append(start)
        if state["opted_out"]:
            opted_out[key] = True

        rec = {
            "call_id": f"CL{cfg.day:%y%m%d}-{seq:06d}",
            "agent_id": agent, "campaign": campaign, "customer_id": cust,
            "customer_tz": cust_tz[cust],
            "started_at": start.isoformat().replace("+00:00", "Z"),
            "turns": b.turns, "events": b.events,
            "labels": sorted(b.labels),
        }
        if rng.random() < cfg.malformed_rate:
            _corrupt(rec, rng)
        out.append(rec)
    return out


def _corrupt(rec: dict, rng: random.Random) -> None:
    kind = rng.choice(["time", "speaker", "overlap"])
    if kind == "time" and len(rec["turns"]) > 2:
        rec["turns"][1]["start_ms"], rec["turns"][1]["end_ms"] = rec["turns"][1]["end_ms"], rec["turns"][1]["start_ms"] - 50
    elif kind == "speaker":
        rec["turns"][0]["speaker"] = "system"
    else:
        rec["turns"][-1]["start_ms"] = rec["turns"][0]["start_ms"]
    rec["labels"] = sorted(set(rec["labels"]) | {"MALFORMED_TRACE"})
