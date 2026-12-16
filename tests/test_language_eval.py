"""Scope, reproducibility and sensitivity of the controlled-English evidence."""

import json

import pytest

from experiments.scenarios import language_eval
from src.demo import SOURCE
from src.policy import compile_policy

CAP, REVIEW, ROUTE = SOURCE.read_text(encoding="ascii").splitlines()


@pytest.mark.parametrize(
    ("trigger", "first_reviewed"),
    [("exceed $600", "$600.01"), ("be at least $600", "$600.00"), ("exceed $500", "$500.01")],
)
def test_conflict_reports_both_lines_and_first_reviewed_cent(trigger, first_reviewed):
    review = REVIEW.replace("exceed $100.00", trigger)
    with pytest.raises(ValueError) as error:
        compile_policy(f"{ROUTE}\n{review}\n\n{CAP}")
    assert f"line 2: REVIEW first applies at {first_reviewed}" in str(error.value)
    assert "CAP on line 4 blocks every total above $500.00" in str(error.value)
    assert "between $0.02 and $500.00" in str(error.value)


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        (REVIEW.replace("$100.00", "$0"), "line 2: REVIEW requires approval even at $0.01"),
        (CAP.replace("$500.00", "$0.01"), "line 2: CAP of $0.01 leaves no room"),
        (REVIEW.replace("exceed", "roughly equal"), "line 2: unsupported condition"),
        (REVIEW + "\x0c", "line 2: use printable ASCII"),
    ],
)
def test_reject_invalid_drafts_with_actionable_location(line, expected):
    source = f"{ROUTE}\r\n{line}\r\n" + (REVIEW if line.startswith("Agents") else CAP)
    with pytest.raises(ValueError) as error:
        compile_policy(source)
    assert expected in str(error.value)


def test_duplicate_has_no_implicit_precedence():
    with pytest.raises(ValueError, match="line 4: duplicate REVIEW.*line 2"):
        compile_policy("\n".join((ROUTE, REVIEW, CAP, REVIEW.replace("100", "99"))))


def test_language_evidence_reproduces():
    result = language_eval.measure()
    assert json.loads(language_eval.RESULTS.read_bytes()) == result
    assert result["generated"] == {"unique_documents": 3240, "predicate_checks": 194400}
    assert result["labeled"]["accepted"] == {"changed": 10, "equivalent": 10}
    assert result["labeled"]["rejected"] == {"ambiguous": 3, "unsupported": 3, "invalid": 4}
    assert result["labeled"]["gateway"] == {
        "refund_calls": 200,
        "payments": 80,
        "approvals": 80,
        "replayed_ledgers": 60,
    }


@pytest.mark.parametrize(
    "intent",
    [(50001, 10000, 300), (50000, 9999, 300), (50000, 10000, 301)],
)
def test_independent_intent_detects_one_unit_mismatch(intent):
    # Keep the implementation intact and move one boundary in the reference.
    artifact = compile_policy(SOURCE.read_text(encoding="ascii"))
    with pytest.raises(ValueError, match="Expected"):
        language_eval.gateway_parity(artifact, intent)


def test_evaluation_checks_committed_money_not_only_receipts(monkeypatch):
    call = language_eval.Gateway.call

    def drop_payment(self, agent, raw):
        event = call(self, agent, raw)
        self.db.execute("DELETE FROM refunds")
        return event

    monkeypatch.setattr(language_eval.Gateway, "call", drop_payment)
    with pytest.raises(ValueError, match="SQLite payments"):
        language_eval.labeled_cases(language_eval.CASES)
