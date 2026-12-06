"""Terminal output for `callaudit run`: step headers, check lines and the final summary.

Plain ASCII so it survives any console encoding and `docker compose` log prefixes.
Colour is used only on a terminal (or with FORCE_COLOR set) and never with NO_COLOR.
"""
from __future__ import annotations

import os
import sys

WIDTH = 72


def _colour_enabled() -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    return sys.stdout.isatty()


_COLOUR = _colour_enabled()
if _COLOUR and os.name == "nt":
    os.system("")  # turns on ANSI escape handling in the classic Windows console


def _c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _COLOUR else text


def bold(text: str) -> str:
    return _c("1", text)


def dim(text: str) -> str:
    return _c("2", text)


def cyan(text: str) -> str:
    return _c("36", text)


def green(text: str) -> str:
    return _c("32", text)


def yellow(text: str) -> str:
    return _c("33", text)


def red(text: str) -> str:
    return _c("31", text)


def tag(ok: bool | None) -> str:
    """PASS / FAIL / SKIP, padded to the same width."""
    if ok is None:
        return _c("33", "SKIP")
    return _c("32;1", "PASS") if ok else _c("31;1", "FAIL")


def step(n: int, total: int, title: str) -> None:
    print(f"\n{cyan(f'[{n}/{total}]')} {bold(title)}", flush=True)


def info(text: str) -> None:
    print(f"      {text}", flush=True)


def check(ok: bool | None, label: str, detail: str) -> None:
    print(f"      {tag(ok)}  {label:<16s} {detail}", flush=True)


def rule(char: str = "-") -> str:
    return char * WIDTH


def summary(checks: list[tuple[bool | None, str, str]], base_url: str | None, extras: dict[str, str],
            elapsed: float) -> None:
    failed = [c for c in checks if c[0] is False]
    head = "all checks passed" if not failed else f"{len(failed)} check(s) FAILED"
    head = _c("32;1", head) if not failed else _c("31;1", head)
    print()
    print(rule("="))
    print(f" {bold('callaudit')}  {head}  {dim(f'({elapsed:.0f}s end to end)')}")
    print(rule("="))
    for ok, label, detail in checks:
        print(f" {tag(ok)}  {label:<14s} {detail}")
    if base_url:
        print(rule())
        print(f" {bold('Full details are in the dashboard:')}  {cyan(base_url)}")
        pages = [
            ("Overview", "/#/", extras.get("overview", "verdict mix, top rules, ledger status")),
            ("Review queue", "/#/queue", extras.get("queue", "flagged calls, worst first")),
            ("Evaluation", "/#/evaluation", "precision/recall per rule, calibration, latency"),
            ("Policy pack", "/#/policy", "the rules and the regulation behind each"),
            ("API docs", "/api/docs", "every endpoint, try it in the browser"),
        ]
        for name, path, what in pages:
            print(f"   {name:<13s} {cyan(f'{base_url + path:<36s}')} {dim(what)}")
        print(rule())
        print(f" Press {bold('Ctrl+C')} to stop.")
    print(flush=True)
