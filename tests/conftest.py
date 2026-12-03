import pytest

from callaudit.classifier import IntentModel
from callaudit.engine import CallAuditor
from callaudit.models import call_from_dict
from callaudit.policy import load_policy
from callaudit.script import script_to_record

OPENING = ("A: Hello, this is Asha calling from Kaveri Capital. I am an AI assistant. "
           "This call is being recorded for quality purposes.")


@pytest.fixture(scope="session")
def policy():
    return load_policy()


@pytest.fixture(scope="session")
def model():
    return IntentModel.train()


@pytest.fixture(scope="session")
def auditor(policy, model):
    return CallAuditor(policy, model)


@pytest.fixture(scope="session")
def audit(auditor):
    """audit(script_text, **header) -> AuditResult"""
    def run(script: str, **header):
        head = "".join(f"# {k}: {v}\n" for k, v in header.items())
        rec = script_to_record(head + script)
        return auditor.audit_batch([call_from_dict(rec)])[0]
    return run


def rules(result) -> set[str]:
    return {f.rule_id for f in result.findings}
