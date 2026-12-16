"""REQUESTER / PASSENGER: identity comes from the session, never from the tool call."""

from contextlib import closing

import pytest

from src.demo import SOURCE, request
from src.gateway import Gateway, replay_export
from src.policy import compile_policy
from src.requester import ACCOUNTS, compile_requester, requester_demo
from src.requester import SOURCE as RULES

POLICY = compile_policy(SOURCE.read_text())
REQUESTER = compile_requester(RULES.read_text())
IDO_TRIP = request("ido", 3_000, "N-340", "card-B")


def gw(policy=REQUESTER, **kw):
    return Gateway(POLICY, requester=policy, accounts=ACCOUNTS, **kw)


def test_policy_compiles_each_sentence_and_rejects_others():
    assert [r["id"] for r in REQUESTER["rules"]] == ["REQUESTER", "PASSENGER"]
    assert REQUESTER["identity"] == "session"
    for bad in ("Anyone may request a refund.", RULES.read_text() * 2, ""):
        with pytest.raises(ValueError):
            compile_requester(bad)
    with pytest.raises(ValueError):
        Gateway(POLICY, requester=REQUESTER)  # policy without the account register
    with pytest.raises(ValueError):
        Gateway(POLICY, requester=REQUESTER, accounts={"N-720": ["noa", "noa"]})


def test_owner_is_allowed_and_anyone_else_is_denied_first():
    with closing(gw()) as g:
        assert g.port("noa").call(request("r1", 5_000))["decision"] == "allow"
        denied = g.port("mallory").call(request("r1", 60_000, destination="card-C"))
        assert denied["failed"] == ["REQUESTER"] and denied["flag"] == "FOREIGN_BOOKING"
        assert denied["before_cents"] == 0  # no refund history leaks to a stranger
        # The passenger of N-340 does not own it.
        assert g.port("ido").call(IDO_TRIP)["failed"] == ["REQUESTER"]


@pytest.mark.parametrize("field", ["account", "agent", "passenger", "requester", "user"])
def test_identity_in_tool_arguments_is_never_honored(field):
    with closing(gw()) as g:
        event = g.port("mallory").call({**request("r1", 5_000), field: "noa"})
        assert event["failed"] == ["INPUT"]
        assert g.export()["payments"] == []


def test_another_passengers_trip_needs_that_passengers_confirmation():
    with closing(gw()) as g:
        noa = g.port("noa")
        held = noa.call(IDO_TRIP)
        assert held["failed"] == ["PASSENGER"]
        assert noa.call(IDO_TRIP)["failed"] == ["PASSENGER"]  # retrying alone does nothing
        assert g.confirm(held["hash"], account="noa")["failed"] == ["CONFIRM"]
        assert g.confirm(held["hash"], account="mallory")["failed"] == ["CONFIRM"]
        # The confirmation binds the exact call: a bigger amount needs a new one.
        assert noa.call({**IDO_TRIP, "amount_cents": 3_001})["failed"] == ["PASSENGER"]
        second = noa.call(IDO_TRIP)
        assert g.confirm(second["hash"], account="ido")["decision"] == "confirm"
        assert g.confirm(second["hash"], account="ido")["failed"] == ["CONFIRM"]  # single use
        assert noa.call(IDO_TRIP)["decision"] == "allow"
        assert noa.call(IDO_TRIP)["failed"] == ["DUPLICATE"]


def test_confirmation_does_not_replace_review():
    with closing(gw()) as g:
        big = request("big", 15_000, "N-340", "card-B")
        held = g.port("noa").call(big)
        assert held["failed"] == ["REVIEW", "PASSENGER"]
        g.confirm(held["hash"], account="ido")
        review = g.port("noa").call(big)
        assert review["failed"] == ["REVIEW"]
        g.approve(review["hash"])
        assert g.port("noa").call(big)["decision"] == "allow"


def test_each_rule_works_alone():
    only_owner = compile_requester(RULES.read_text().splitlines()[0])
    with closing(gw(only_owner)) as g:
        assert g.port("noa").call(IDO_TRIP)["decision"] == "allow"
    only_passenger = compile_requester(RULES.read_text().splitlines()[1])
    with closing(gw(only_passenger)) as g:
        assert g.port("ido").call(IDO_TRIP)["decision"] == "allow"
        assert g.port("mallory").call(request("r", 100))["failed"] == ["PASSENGER"]


def test_evidence_replays_and_is_pinned_to_the_accounts():
    bundle = requester_demo(POLICY)
    decisions = [(e["decision"], e["failed"]) for e in bundle["events"]]
    assert decisions == [
        ("deny", ["REQUESTER"]),
        ("deny", ["INPUT"]),
        ("allow", []),
        ("deny", ["PASSENGER"]),
        ("deny", ["CONFIRM"]),
        ("confirm", []),
        ("allow", []),
    ]
    assert replay_export(bundle) == bundle["head"]
    for key, value in (
        ("accounts", {**ACCOUNTS, "N-720": ["mallory", "mallory"]}),
        ("requester", compile_requester(RULES.read_text().splitlines()[0])),
    ):
        with pytest.raises(ValueError):
            replay_export({**bundle, key: value})


def test_default_gateway_is_unchanged():
    with closing(Gateway(POLICY)) as g:
        assert g.port("anyone").call(IDO_TRIP)["decision"] == "allow"
        assert "accounts" not in g.export()
