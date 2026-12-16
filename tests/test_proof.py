import json
from pathlib import Path

import pytest

from src.policy import compile_policy

pytest.importorskip("z3")
from src import proof

SOURCE = (Path(__file__).parents[1] / "policies/refunds.txt").read_text()


@pytest.mark.parametrize(
    ("text", "cap", "review", "ttl"),
    [
        (SOURCE, 50000, 10000, 300),
        (SOURCE.replace("would exceed", "would reach at least"), 50000, 9999, 300),
        (
            SOURCE.replace("500.00", "0.02")
            .replace("100.00", "0.01")
            .replace("5 minutes", "1 second"),
            2,
            1,
            1,
        ),
    ],
)
def test_minimal_witnesses(text, cap, review, ttl):
    policy = compile_policy(text)
    result = proof.witnesses(policy)
    assert json.loads(json.dumps(result))["digest"] == policy["digest"]
    assert result["ir_vs_normalized_limits_counterexample"] == "unsat"
    for name, clause, field, x, y in [
        ("cap", "CAP", "projected_cents", cap, cap + 1),
        ("threshold", "REVIEW", "projected_cents", review, review + 1),
        ("expiry", "REVIEW", "approval_age", ttl - 1, ttl),
        ("route", "ROUTE", "original", True, False),
    ]:
        pair = result["pairs"][name]
        allow, deny = pair["allow"], pair["deny"]
        assert allow["failed"] == [] and allow[field] == x
        assert deny == {**allow, "failed": [clause], field: y}
    split = result["split"]
    a, b = (case["projected_cents"] for case in split["individually"])
    assert a + b == split["cumulative"]["projected_cents"] == review + 1
    assert 0 <= b - a <= 1
    assert split["cumulative"]["failed"] == ["REVIEW"]


def test_solver_detects_wrong_normalization(monkeypatch):
    monkeypatch.setattr(proof, "limits", lambda _: (50000, 9999, 300))
    with pytest.raises(ValueError, match="IR agreement"):
        proof.witnesses(compile_policy(SOURCE))


def test_concrete_replay_detects_broken_evaluator(monkeypatch):
    monkeypatch.setattr(proof, "evaluate", lambda *args, **kwargs: [])
    with pytest.raises(ValueError, match="Evaluator failed"):
        proof.witnesses(compile_policy(SOURCE))


def test_published_witnesses_reproduce():
    path = Path(__file__).parents[1] / "experiments" / "data" / "witnesses.json"
    assert json.loads(path.read_bytes()) == proof.witnesses(compile_policy(SOURCE))
