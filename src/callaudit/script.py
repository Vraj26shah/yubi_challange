"""Plain-text call scripts for the playground and quick manual tests.

    # campaign: wealth
    # started_at: 2026-11-30T10:15:00+05:30
    A: Hello, this is Asha from Kaveri Capital. I am an AI assistant.
    C: Hi.
    [verify_identity success]
    A: This bond gives guaranteed returns.

`A:` is the agent, `C:` the customer, `[name result]` an agent-runtime event.
"""
from __future__ import annotations

import re

_HEADER = re.compile(r"^#\s*(\w+)\s*:\s*(.+)$")
_EVENT = re.compile(r"^\[\s*([a-z_]+)(?:\s+([a-z_]+))?\s*\]$")
_TURN = re.compile(r"^(A|C|agent|customer)\s*:\s*(.*)$", re.I)


class ScriptError(ValueError):
    pass


def script_to_record(text: str) -> dict:
    meta = {"call_id": "playground", "agent_id": "playground", "campaign": "collections",
            "customer_id": "playground", "customer_tz": "Asia/Kolkata",
            "started_at": "2026-11-30T11:00:00+05:30"}
    turns, events, clock = [], [], 0
    for n, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        if m := _HEADER.match(line):
            meta[m.group(1)] = m.group(2).strip()
        elif m := _EVENT.match(line):
            e = {"at_ms": clock, "name": m.group(1)}  # fires just before the next turn starts
            if m.group(2):
                e["result"] = m.group(2)
            events.append(e)
        elif m := _TURN.match(line):
            who = "agent" if m.group(1).lower() in ("a", "agent") else "customer"
            dur = 380 * max(1, len(m.group(2).split())) + 300
            turns.append({"speaker": who, "text": m.group(2), "start_ms": clock, "end_ms": clock + dur})
            clock += dur + 500
        else:
            raise ScriptError(f"line {n}: expected 'A:', 'C:', '[event]' or '# key: value'")
    if not turns:
        raise ScriptError("the script has no turns")
    return {**meta, "turns": turns, "events": events}
