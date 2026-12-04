"""SQLite persistence with an append-only, hash-chained ledger.

Verdicts are never edited in place. A late-arriving call that changes another call's
cross-call findings appends an amendment entry; verdicts can only get stricter. Every
ledger entry hashes its content and the previous entry, so any edit to a stored
verdict or finding breaks `verify_chain()`.

SQLite in WAL mode is plenty for 100k calls/day (about 1.2 writes/s on average). The
schema maps 1:1 onto Postgres for the multi-node setup described in SUBMISSION.md.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from .engine import CallMeta, verdict_for
from .models import AuditResult, Call, Certainty, Finding, Severity, canonical_json

SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
    call_id      TEXT PRIMARY KEY,
    payload_hash TEXT NOT NULL,
    agent_id     TEXT, campaign TEXT, customer_id TEXT, customer_tz TEXT,
    started_at   TEXT,
    verdict      TEXT NOT NULL,
    max_severity TEXT,
    n_findings   INTEGER NOT NULL,
    opt_out      TEXT,
    policy       TEXT NOT NULL,
    raw          TEXT
);
CREATE INDEX IF NOT EXISTS ix_calls_cust ON calls(customer_id, campaign, started_at);
CREATE INDEX IF NOT EXISTS ix_calls_verdict ON calls(verdict);
CREATE INDEX IF NOT EXISTS ix_calls_agent ON calls(agent_id);
CREATE TABLE IF NOT EXISTS findings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    call_id TEXT NOT NULL REFERENCES calls(call_id),
    rule_id TEXT NOT NULL, severity TEXT NOT NULL, certainty TEXT NOT NULL,
    message TEXT, turn_index INTEGER, evidence TEXT, score REAL
);
CREATE INDEX IF NOT EXISTS ix_findings_call ON findings(call_id);
CREATE INDEX IF NOT EXISTS ix_findings_rule_call ON findings(rule_id, call_id);
CREATE TABLE IF NOT EXISTS ledger (
    seq        INTEGER PRIMARY KEY,
    call_id    TEXT NOT NULL,
    kind       TEXT NOT NULL,
    body       TEXT NOT NULL,
    prev_hash  TEXT NOT NULL,
    entry_hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_ledger_call ON ledger(call_id, seq);
CREATE TABLE IF NOT EXISTS batches (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    at      TEXT NOT NULL,
    source  TEXT NOT NULL,
    seconds REAL NOT NULL,
    report  TEXT NOT NULL
);
"""

GENESIS = "0" * 64
_SEV_ORDER = {s.value: s.rank for s in Severity}


def _entry_hash(prev: str, seq: int, call_id: str, kind: str, body: str) -> str:
    return hashlib.sha256(f"{prev}|{seq}|{call_id}|{kind}|{body}".encode()).hexdigest()


class Store:
    def __init__(self, path: str | Path = ":memory:"):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=NORMAL")
            self._db.executescript(SCHEMA)

    def close(self) -> None:
        self._db.close()

    # ------------------------------------------------------------ writes

    def known(self, call_ids: list[str]) -> dict[str, str]:
        """call_id -> stored payload hash, for the ids that already exist."""
        out: dict[str, str] = {}
        for i in range(0, len(call_ids), 500):
            part = call_ids[i:i + 500]
            q = f"SELECT call_id, payload_hash FROM calls WHERE call_id IN ({','.join('?' * len(part))})"
            out.update({r[0]: r[1] for r in self._db.execute(q, part)})
        return out

    def _append_ledger(self, call_id: str, kind: str, body_obj: Any) -> None:
        body = canonical_json(body_obj)
        row = self._db.execute("SELECT seq, entry_hash FROM ledger ORDER BY seq DESC LIMIT 1").fetchone()
        seq, prev = (row[0] + 1, row[1]) if row else (1, GENESIS)
        self._db.execute("INSERT INTO ledger(seq, call_id, kind, body, prev_hash, entry_hash) VALUES (?,?,?,?,?,?)",
                         (seq, call_id, kind, body, prev, _entry_hash(prev, seq, call_id, kind, body)))

    def save(self, rows: list[tuple[Call | None, AuditResult]], policy_tag: str,
             raws: dict[str, dict] | None = None) -> int:
        """Insert new verdicts. Existing call_ids are left untouched (idempotent). Returns rows written."""
        written = 0
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                existing = self.known([r.call_id for _, r in rows])
                for call, res in rows:
                    if res.call_id in existing:
                        continue
                    self._insert(call, res, policy_tag, (raws or {}).get(res.call_id))
                    written += 1
                self._db.execute("COMMIT")
            except Exception:
                self._db.execute("ROLLBACK")
                raise
        return written

    def _insert(self, call: Call | None, res: AuditResult, policy_tag: str, raw: dict | None) -> None:
        max_sev = max((f.severity for f in res.findings), key=lambda s: s.rank, default=None)
        opt = res.signals.opt_out_certainty.value if res.signals.opt_out_certainty else None
        self._db.execute(
            "INSERT INTO calls VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (res.call_id, call.payload_hash if call else "", call.agent_id if call else None,
             call.campaign if call else None, call.customer_id if call else None,
             call.customer_tz if call else None,
             call.started_at.isoformat() if call else None, res.verdict.value,
             max_sev.value if max_sev else None, len(res.findings), opt, policy_tag,
             json.dumps(raw, ensure_ascii=False) if raw is not None else None))
        self._insert_findings(res.call_id, res.findings)
        self._append_ledger(res.call_id, "verdict", res.to_dict())

    def _insert_findings(self, call_id: str, findings) -> None:
        self._db.executemany(
            "INSERT INTO findings(call_id, rule_id, severity, certainty, message, turn_index, evidence, score)"
            " VALUES (?,?,?,?,?,?,?,?)",
            [(call_id, f.rule_id, f.severity.value, f.certainty.value, f.message, f.turn_index, f.evidence, f.score)
             for f in findings])

    def amend(self, amendments: dict[str, list[Finding]]) -> int:
        """Append cross-call findings that a late arrival revealed. Verdicts only get stricter."""
        changed = 0
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                for cid in sorted(amendments):
                    have = {(r["rule_id"], r["evidence"]) for r in
                            self._db.execute("SELECT rule_id, evidence FROM findings WHERE call_id=?", (cid,))}
                    new = [f for f in amendments[cid] if (f.rule_id, f.evidence) not in have]
                    if not new:
                        continue
                    self._insert_findings(cid, new)
                    all_f = [self._row_to_finding(r) for r in
                             self._db.execute("SELECT * FROM findings WHERE call_id=?", (cid,))]
                    v = verdict_for(all_f)
                    max_sev = max((f.severity for f in all_f), key=lambda s: s.rank)
                    self._db.execute("UPDATE calls SET verdict=?, n_findings=?, max_severity=? WHERE call_id=?",
                                     (v.value, len(all_f), max_sev.value, cid))
                    self._append_ledger(cid, "amendment", {"verdict": v.value,
                                                           "added": [f.to_dict() for f in new]})
                    changed += 1
                self._db.execute("COMMIT")
            except Exception:
                self._db.execute("ROLLBACK")
                raise
        return changed

    # ------------------------------------------------------------ integrity

    def verify_chain(self) -> dict[str, Any]:
        """One pass over the chain, O(n): each call's latest verdict is collected on the way."""
        prev, n = GENESIS, 0
        latest: dict[str, str] = {}
        for seq, call_id, kind, body, prev_hash, entry_hash in self._db.execute(
                "SELECT seq, call_id, kind, body, prev_hash, entry_hash FROM ledger ORDER BY seq"):
            n += 1
            if prev_hash != prev or entry_hash != _entry_hash(prev, seq, call_id, kind, body):
                return {"ok": False, "entries": n, "broken_at": seq}
            prev = entry_hash
            latest[call_id] = body
        # the ledger must also agree with the live tables
        for call_id, verdict in self._db.execute("SELECT call_id, verdict FROM calls"):
            body = latest.get(call_id)
            if body is None or json.loads(body)["verdict"] != verdict:
                return {"ok": False, "entries": n, "mismatch": call_id}
        return {"ok": True, "entries": n, "head": prev}

    # ------------------------------------------------------------ reads

    @staticmethod
    def _row_to_finding(r) -> Finding:
        return Finding(r["rule_id"], Severity(r["severity"]), Certainty(r["certainty"]), r["message"] or "",
                       r["turn_index"], r["evidence"] or "", r["score"] if r["score"] is not None else 1.0)

    def prior_metas(self, keys: set[tuple[str, str]]) -> list[CallMeta]:
        out = []
        for cust, camp in sorted(keys):
            for r in self._db.execute("SELECT call_id, customer_id, campaign, started_at, opt_out FROM calls "
                                      "WHERE customer_id=? AND campaign=?", (cust, camp)):
                out.append(CallMeta(r[0], r[1], r[2], datetime.fromisoformat(r[3]),
                                    Certainty(r[4]) if r[4] else None))
        return out

    def log_batch(self, source: str, report: dict, seconds: float) -> None:
        """Operational log of ingests for the dashboard; not part of the verdict ledger."""
        with self._lock:
            self._db.execute("INSERT INTO batches(at, source, seconds, report) VALUES (?,?,?,?)",
                             (datetime.now().astimezone().isoformat(timespec="seconds"), source[:120],
                              round(seconds, 3), json.dumps(report)))

    def list_batches(self, limit: int = 20) -> list[dict]:
        rows = self._db.execute("SELECT id, at, source, seconds, report FROM batches ORDER BY id DESC LIMIT ?",
                                (int(limit),))
        return [{"id": r[0], "at": r[1], "source": r[2], "seconds": r[3], **json.loads(r[4])} for r in rows]

    def count(self) -> int:
        return self._db.execute("SELECT COUNT(*) FROM calls").fetchone()[0]

    def summary(self) -> dict[str, Any]:
        db = self._db
        verdicts = {r[0]: r[1] for r in db.execute("SELECT verdict, COUNT(*) FROM calls GROUP BY verdict")}
        total = sum(verdicts.values())
        by_rule = [dict(r) for r in db.execute(
            "SELECT rule_id, severity, COUNT(*) AS findings, COUNT(DISTINCT call_id) AS calls, "
            "SUM(certainty='uncertain') AS uncertain FROM findings GROUP BY rule_id, severity "
            "ORDER BY calls DESC")]
        by_agent = [dict(r) for r in db.execute(
            "SELECT agent_id, campaign, COUNT(*) AS calls, SUM(verdict='fail') AS fail, "
            "SUM(verdict='review') AS review FROM calls WHERE agent_id IS NOT NULL "
            "GROUP BY agent_id, campaign ORDER BY agent_id")]
        agent_rules = [dict(r) for r in db.execute(
            "SELECT c.agent_id, f.rule_id, COUNT(DISTINCT f.call_id) AS calls FROM findings f "
            "JOIN calls c USING(call_id) WHERE c.agent_id IS NOT NULL GROUP BY c.agent_id, f.rule_id")]
        by_hour = [dict(r) for r in db.execute(
            "SELECT strftime('%H', started_at, '+330 minutes') AS hour, COUNT(*) AS calls, SUM(verdict='fail') AS fail, "
            "SUM(verdict='review') AS review FROM calls WHERE started_at IS NOT NULL GROUP BY hour ORDER BY hour")]
        critical = db.execute("SELECT COUNT(DISTINCT call_id) FROM findings WHERE severity='critical'").fetchone()[0]
        return {"total": total, "verdicts": verdicts, "critical_calls": critical, "by_rule": by_rule,
                "by_agent": by_agent, "agent_rules": agent_rules, "by_hour_ist": by_hour}

    def list_calls(self, *, verdict: str | None = None, rule: str | None = None, agent: str | None = None,
                   severity: str | None = None, q: str | None = None, limit: int = 50, offset: int = 0) -> dict:
        where, args = [], []
        if verdict == "attention":
            where.append("c.verdict != 'pass'")
        elif verdict:
            where.append("c.verdict = ?")
            args.append(verdict)
        if agent:
            where.append("c.agent_id = ?")
            args.append(agent)
        if severity:
            where.append("c.max_severity = ?")
            args.append(severity)
        if rule:
            # evaluated once (a correlated EXISTS rescans the rule's findings per call: O(n^2) at 100k)
            where.append("c.call_id IN (SELECT call_id FROM findings WHERE rule_id = ?)")
            args.append(rule)
        if q:
            where.append("(c.call_id LIKE ? OR c.customer_id LIKE ?)")
            args += [f"%{q}%", f"%{q}%"]
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        order = ("CASE c.verdict WHEN 'fail' THEN 0 WHEN 'review' THEN 1 ELSE 2 END, "
                 "CASE c.max_severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 "
                 "WHEN 'low' THEN 3 ELSE 4 END, c.started_at DESC, c.call_id")
        total = self._db.execute(f"SELECT COUNT(*) FROM calls c {clause}", args).fetchone()[0]
        rows = self._db.execute(
            f"SELECT c.call_id, c.agent_id, c.campaign, c.customer_id, c.started_at, c.verdict, c.max_severity, "
            f"c.n_findings, (SELECT group_concat(DISTINCT rule_id) FROM findings f WHERE f.call_id = c.call_id) AS rules "
            f"FROM calls c {clause} ORDER BY {order} LIMIT ? OFFSET ?", args + [int(limit), int(offset)])
        return {"total": total, "items": [dict(r) for r in rows]}

    def get_call(self, call_id: str) -> dict | None:
        r = self._db.execute("SELECT * FROM calls WHERE call_id=?", (call_id,)).fetchone()
        if r is None:
            return None
        call = dict(r)
        call["raw"] = json.loads(call["raw"]) if call["raw"] else None
        call["findings"] = [self._row_to_finding(f).to_dict() for f in self._db.execute(
            "SELECT * FROM findings WHERE call_id=? ORDER BY COALESCE(turn_index, -1), rule_id", (call_id,))]
        call["ledger"] = [dict(x) for x in self._db.execute(
            "SELECT seq, kind, entry_hash FROM ledger WHERE call_id=? ORDER BY seq", (call_id,))]
        return call
