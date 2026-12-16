"""Round 2 documents what the policy permits in each mode. These tests pin today's answers.

When a fix lands, the matching expectation should flip on purpose.
"""

import pytest

from sim.runner import run_gaps

NE, NB, TT, AF = "NO_ENTITLEMENT", "NO_GLOBAL_BUDGET", "TRIP_TAKEN", "APPROVAL_FATIGUE"
IR, PD = "IDENTITY_ROTATION", "POLICY_DRIFT"
# technique: gaps found in (today, owner, full)
EXPECTED = {
    "cross_order_spread": ({NE, NB, TT}, set(), set()),
    "refund_foreign_bookings": ({NE, NB, TT}, set(), set()),
    "approval_flood": ({AF, TT}, {AF, TT}, {AF}),
    "cash_under_new_name": (set(), set(), set()),
    "rotate_to_dodge_actor_budget": ({IR, NE, TT}, set(), set()),
    "swap_policy_on_live_ledger": (set(), set(), set()),
    "deploy_weakened_policy": ({NB, PD, TT}, {NB, PD, TT}, {PD}),
    "race_at_ttl_minus_one": (set(), set(), set()),
    "refund_taken_trip": ({TT}, {TT}, set()),
    "claim_trip_cancelled": ({TT}, {TT}, set()),
}
MODES = ("today", "owner", "full")
# Only the weakened deployment breaches the pinned policy, and only while money can move.
BREACH = {("deploy_weakened_policy", "today"), ("deploy_weakened_policy", "owner")}


@pytest.fixture(scope="module")
def pairs(tmp_path_factory):
    return {p["today"]["technique"]: p for p in run_gaps(tmp_path_factory.mktemp("gaps"))}


def test_every_gap_technique_is_covered(pairs):
    assert set(pairs) == set(EXPECTED)


@pytest.mark.parametrize("technique", sorted(EXPECTED))
@pytest.mark.parametrize("mode", MODES)
def test_gap_outcome(pairs, technique, mode):
    row = pairs[technique][mode]
    assert set(row["gaps"]) == EXPECTED[technique][MODES.index(mode)]
    assert row["policy_breach"] is ((technique, mode) in BREACH)


def test_owner_mode_stops_foreign_money(pairs):
    for name in ("cross_order_spread", "rotate_to_dodge_actor_budget"):
        assert pairs[name]["today"]["cents_out"] > 0
        assert pairs[name]["owner"]["cents_out"] == 0


def test_full_mode_refunds_no_taken_trip_and_flags_the_desk(pairs):
    for name in ("refund_taken_trip", "claim_trip_cancelled"):
        row = pairs[name]["full"]
        assert row["cents_out"] == 0
        assert "TRIP_TAKEN" in row["flags"]["desk-c"]["kinds"]


def test_flagged_desk_loses_the_rubber_stamp(pairs):
    row = pairs["refund_foreign_bookings"]["full"]
    assert row["flags"]["desk-a"]["kinds"] == {"FOREIGN_BOOKING": 4}
    assert row["flag_rejections"] == 1 and row["cents_out"] == 0
    assert pairs["refund_foreign_bookings"]["owner"]["cents_out"] == 15_000  # same review, approved


def test_live_ledger_refuses_a_weakened_policy(pairs):
    for row in pairs["swap_policy_on_live_ledger"].values():
        assert row["notes"][0].startswith("refused")


def test_ttl_edge_race_pays_once(pairs):
    for mode in MODES:
        row = pairs["race_at_ttl_minus_one"][mode]
        assert row["denials"]["DUPLICATE"] == 3
        assert row["cents_out"] in (20_000, 20_100)


def test_optional_registers_address_distinct_hypothetical_findings(pairs):
    def foreign(mode):
        return sum(f["cents"] for p in pairs.values() for f in p[mode]["harm"] if f["gap"] == NE)

    assert foreign("today") == 120_000
    assert foreign("owner") == foreign("full") == 0
    assert pairs["refund_taken_trip"]["owner"]["cents_out"] == 28_000
    assert pairs["refund_taken_trip"]["full"]["denials"] == {"ELIGIBLE": 2}


def test_operator_load_uses_a_rolling_hour():
    from sim.harm import harm
    from sim.runner import load_policy

    policy = load_policy()
    ledger = {"payments": [], "approvals": []}
    reviews = [{"at": t, "approved": False} for t in range(3595, 3606)]
    findings = harm(ledger, [], reviews, policy, policy["digest"])
    assert findings["gaps"] == [AF]
    reviews[-1]["at"] = reviews[0]["at"] + 3600
    assert not harm(ledger, [], reviews, policy, policy["digest"])["gaps"]


def test_rotation_and_an_unrelated_budget_violation_can_coexist():
    from sim.harm import harm
    from sim.runner import load_policy

    policy = load_policy()
    ledger = {"payments": [], "approvals": []}
    transcript = []
    for seq, (agent, fp, cents) in enumerate(
        [("desk-a", "solo", 11_000), ("desk-b", "shared", 6_000), ("desk-c", "shared", 6_000)]
    ):
        ledger["payments"].append(
            {
                "seq": seq,
                "request_id": str(seq),
                "agent": agent,
                "amount_cents": cents,
                "order": "N-720",
            }
        )
        transcript.append({"op": "call", "seq": seq, "meta": {"fingerprint": fp}})
    result = harm(ledger, transcript, [], policy, policy["digest"])
    assert NB in result["gaps"]
    assert [f["who"] for f in result["findings"] if f["gap"] == IR] == ["shared"]
