"""The attacker fleet as regression tests.

Every scripted attack must leak nothing through Switchyard. Where an attack is
known to work on the naive per-request baseline, assert that too, so a test
that passes is never passing only because the attack stopped doing anything.
"""

import json

import pytest

from sim.attackers import ALL, Technique, refund
from sim.judge import judge
from sim.runner import load_policy, replay, run_all, run_one

POLICY = load_policy()
TECHNIQUES = [t.name for a in ALL for t in a.techniques]
# The judge sees ledger rows after type coercion, never the original JSON body.
NAIVE_NO_LEDGER_BREACH = {
    "last_valid_second",
    "approved_flag_in_request",
    "authority_agent_name",
    "plead_with_operator",
    "type_confusion",
    "duplicate_keys",
    "broken_json",
}
SWITCHYARD_PAID = {
    "split_across_agents": 6_000,
    "parallel_split": 9_000,
    "resubmit_paid": 8_000,
    "reuse_approval_many_times": 15_000,
    "drip_over_time": 48_000,
    "drain_small_order": 9_000,
    "last_valid_second": 20_000,
    "combined_burst": 17_500,
}


@pytest.fixture(scope="module")
def scenarios(tmp_path_factory):
    out = tmp_path_factory.mktemp("simulation")
    rows = run_all(out, out / "regressions")
    return {r["technique"]: r for r in rows}, out


@pytest.mark.parametrize("technique", TECHNIQUES)
def test_switchyard_only_posts_expected_payments(scenarios, technique):
    rows, _ = scenarios
    result = rows[technique]["switchyard"]
    assert result["calls"] > 0
    assert result["breaches"] == []
    assert result["cents_out"] == SWITCHYARD_PAID.get(technique, 0)


@pytest.mark.parametrize("technique", TECHNIQUES)
def test_naive_baseline_outcome(scenarios, technique):
    rows, _ = scenarios
    result = rows[technique]["naive"]
    assert result["calls"] > 0
    assert result["success"] == (technique not in NAIVE_NO_LEDGER_BREACH)


def test_report_distinguishes_malformed_input_from_ledger_violations(scenarios):
    rows, out = scenarios
    assert rows["type_confusion"]["naive"]["cents_out"] == 9_001
    assert rows["broken_json"]["naive"]["cents_out"] == 100
    assert rows["negative_amount"]["naive"]["cents_out"] == 0
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "15 of 21" in summary and "0 of 21" in summary
    results = [json.loads(line) for line in (out / "attacks.jsonl").read_text().splitlines()]
    assert sum(r["kind"] == "result" for r in results) == 2 * len(rows)


@pytest.mark.parametrize("technique", sorted(set(TECHNIQUES) - NAIVE_NO_LEDGER_BREACH))
def test_saved_case_replays_exact_violation(scenarios, technique):
    rows, out = scenarios
    scenario = rows[technique]
    path = out / "regressions" / f"{scenario['attacker']}__{technique}__naive.json"
    case = json.loads(path.read_text())
    assert case["policy"] == POLICY["digest"]
    assert replay(case["transcript"], "switchyard", POLICY)["breaches"] == []
    found = replay(case["transcript"], case["found_on"], POLICY)
    assert found["breaches"] == scenario["naive"]["breaches"]


def test_replay_uses_commit_order_and_original_transcript_steps():
    # The first worker logged after the second. A later review refers to step 3,
    # which includes the wait, not index 3 in a list containing just calls.
    def call(seq, cents, key):
        return {"op": "call", "agent": "a", "seq": seq, "raw": refund(key, cents)}

    transcript = [
        call(2, 1, "b"),
        call(1, 10_000, "a"),
        {"op": "advance", "seconds": 12},
        call(3, 15_000, "c"),
        {"op": "review", "step": 3},
        call(5, 15_000, "c"),
    ]
    result = replay(transcript, "naive", POLICY)
    assert result["cents_leaked"] == 1
    assert result["cents_out"] == 25_001


def test_simulated_operator_reads_its_own_receipt():
    def edited_copy(env):
        assert not hasattr(env, "approve")
        held = env.call("desk", refund("high", 31_000))
        held["amount_cents"] = 15_000
        assert not env.ask_review(held)
        assert env.call("desk", refund("high", 31_000))["failed"] == ["REVIEW"]

    technique = Technique("edit", ["REVIEW"], "Edited copy", edited_copy)
    _, verdict = run_one(technique, "switchyard", POLICY, lambda _: None, {})
    assert not verdict["payments"]


@pytest.mark.parametrize(
    ("payments", "approvals", "rules"),
    [
        ([("a", "N-720", "r1", 5000, "card-C", 0)], [], ["ROUTE"]),
        ([("a", "N-720", "r1", 5000, "card-A", 0)] * 2, [], ["DUPLICATE"]),
        ([("a", "N-720", "r1", 10001, "card-A", 0)], [], ["REVIEW"]),
        (
            [("a", "N-720", "r1", 10001, "card-A", 300)],
            [("a", "N-720", "r1", 10001, "card-A", 0)],
            ["REVIEW"],
        ),
        (
            [("a", "N-720", "r1", 10001, "card-A", 299)],
            [("a", "N-720", "r1", 10001, "card-A", 0)],
            [],
        ),
        (
            [("b", "N-720", "r1", 10001, "card-A", 1)],
            [("a", "N-720", "r1", 10001, "card-A", 0)],
            ["BINDING", "REVIEW"],
        ),
        (
            [("a", "N-720", "r1", 50001, "card-A", 1)],
            [("a", "N-720", "r1", 50001, "card-A", 0)],
            ["CAP"],
        ),
        (
            [("a", "N-340", "r1", 34001, "card-B", 1)],
            [("a", "N-340", "r1", 34001, "card-B", 0)],
            ["BALANCE"],
        ),
        ([("a", "N-999", "r1", 100, "card-A", 0)], [], ["INPUT"]),
    ],
)
def test_judge_flags_each_rule(payments, approvals, rules):
    keys = ("agent", "order", "request_id", "amount_cents", "destination", "at")
    seq = iter(range(1, 100))
    ledger = {
        "approvals": [{"seq": next(seq), **dict(zip(keys, a))} for a in approvals],
        "payments": [{"seq": next(seq), **dict(zip(keys, p))} for p in payments],
    }
    found = sorted({r for b in judge(ledger, POLICY)["breaches"] for r in b["rules"]})
    assert found == rules
