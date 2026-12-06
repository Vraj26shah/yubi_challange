"""The command line: what a reviewer sees in the terminal, and the exit codes scripts rely on."""
import json

import pytest

from callaudit import cli, console
from callaudit.cli import EXAMPLES, main, pytest_counts

THREAT = EXAMPLES / "04_threat_police.txt"
CLEAN = EXAMPLES / "01_clean_collections.txt"


def _run(argv, capsys) -> tuple[int, str]:
    with pytest.raises(SystemExit) as exc:
        main(argv)
    return exc.value.code or 0, capsys.readouterr().out


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    """data/out and reports/ are relative paths: keep every test out of the real working tree."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setattr(console, "_COLOUR", False)


def test_check_reports_verdict_rule_and_evidence(capsys):
    code, out = _run(["check", str(THREAT), str(CLEAN)], capsys)
    assert code == 0
    assert "04_threat_police.txt" in out and "fail" in out and "AGENT_THREAT" in out
    assert "police complaint" in out                     # the evidence sentence is quoted
    assert "2/2 matched their expected verdict and rules." in out


def test_check_folder_and_json(capsys):
    code, out = _run(["check", "--json", str(EXAMPLES)], capsys)
    assert code == 0
    rows = json.loads(out)
    assert len(rows) == len(list(EXAMPLES.glob("*.txt")))
    assert all(r["matched"] for r in rows)


def test_check_flags_a_wrong_expectation(tmp_path, capsys):
    bad = tmp_path / "wrong.txt"
    bad.write_text(THREAT.read_text(encoding="utf-8").replace("# expect_verdict: fail", "# expect_verdict: pass"),
                   encoding="utf-8")
    code, out = _run(["check", "--brief", str(bad)], capsys)
    assert code == 1
    assert "MISMATCH" in out and "expected pass" in out


def test_check_without_expectations_just_reports(tmp_path, capsys):
    mine = tmp_path / "mine.txt"
    mine.write_text("# campaign: onboarding\nA: Hi, Asha from Kaveri Capital, an AI assistant, call recorded.\n"
                    "C: hi\n[verify_identity success]\nA: Please tell me the OTP you just got.\n[end_call]\n",
                    encoding="utf-8")
    code, out = _run(["check", str(mine)], capsys)
    assert code == 0                                      # nothing declared, nothing to mismatch
    assert "CREDENTIAL_SOLICITATION" in out and "as expected" not in out


def test_check_reports_unreadable_transcript(tmp_path, capsys):
    broken = tmp_path / "broken.txt"
    broken.write_text("this is not a transcript line\n", encoding="utf-8")
    code, out = _run(["check", str(broken)], capsys)
    assert code == 1 and "ERROR" in out and "line 1" in out


def test_check_missing_path_is_a_clear_error(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["check", "no/such/file.txt"])
    assert "no such file or folder" in str(exc.value.code)


def test_check_writes_jsonl_that_audit_accepts(tmp_path, capsys):
    out_file = tmp_path / "calls.jsonl"
    code, _ = _run(["check", "--brief", "--jsonl", str(out_file), str(THREAT), str(CLEAN)], capsys)
    assert code == 0 and len(out_file.read_text(encoding="utf-8").splitlines()) == 2
    main(["--db", str(tmp_path / "a.db"), "audit", str(out_file), "--fresh"])
    out = capsys.readouterr().out
    assert "audited 2 calls" in out and "pass 1" in out and "fail 1" in out


def test_run_prints_every_step_and_a_summary(capsys):
    """The whole pipeline, small: every step, the summary and exit code 0 when all checks pass."""
    code, out = _run(["--workers", "1", "run", "--calls", "600", "--eval-calls", "900",
                      "--no-serve", "--skip-tests"], capsys)
    for step in ("[1/4] Generating", "[2/4] Auditing", "[3/4] Measuring accuracy", "[4/4] Verifying"):
        assert step in out
    assert "all checks passed" in out
    for label in ("SKIP  Test suite", "PASS  Sample audit", "PASS  Accuracy", "PASS  Speed", "PASS  Audit ledger"):
        assert label in out
    assert "Full details are in the dashboard" not in out   # --no-serve: no dashboard to point at
    assert code == 0


def test_summary_points_to_the_dashboard_and_marks_failures(capsys):
    console.summary([(True, "Test suite", "150 passed"), (False, "Audit ledger", "broken at seq 7")],
                    "http://localhost:8123", {"queue": "12 calls need attention"}, 3.0)
    out = capsys.readouterr().out
    assert "1 check(s) FAILED" in out and "FAIL  Audit ledger" in out
    assert "http://localhost:8123/#/queue" in out and "12 calls need attention" in out
    assert "http://localhost:8123/#/evaluation" in out and "http://localhost:8123/api/docs" in out


def test_public_url_uses_the_host_port(monkeypatch):
    assert cli._public_url(8000) == "http://localhost:8000"
    monkeypatch.setenv("CALLAUDIT_PUBLIC_PORT", "8081")   # docker-compose sets this to the host port
    assert cli._public_url(8000) == "http://localhost:8081"


@pytest.mark.parametrize("line,want", [
    ("150 passed, 3 xfailed in 28.84s", "150 passed, 3 expected failures (known limits)"),
    ("==== 2 failed, 148 passed in 30.01s ====", "2 failed, 148 passed"),
    ("1 error in 0.5s", "1 error"),
])
def test_pytest_counts(line, want):
    assert pytest_counts(f"....\n{line}\n") == want


def test_pytest_counts_none_when_no_summary():
    assert pytest_counts("ImportError: something broke\n") is None
