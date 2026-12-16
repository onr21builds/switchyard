"""OWNER: a trusted booking -> desk register, checked before every policy rule."""

import sqlite3
from contextlib import closing

import pytest

from src.demo import SOURCE, request
from src.gateway import ASSIGNMENTS, TRIPS, Gateway, replay_export
from src.policy import compile_policy

POLICY = compile_policy(SOURCE.read_text())


def gw(**kw):
    return Gateway(POLICY, assignments=ASSIGNMENTS, **kw)


def test_owner_pays_and_others_are_denied_before_any_other_rule():
    with closing(gw()) as g:
        assert g.port("desk-a").call(request("r1", 5_000))["decision"] == "allow"
        # Same request ID from a foreign desk: OWNER, not DUPLICATE (no information leak).
        denied = g.port("desk-b").call(request("r1", 5_000))
        assert denied["failed"] == ["OWNER"]
        assert denied["before_cents"] == denied["after_cents"] == 0
        # A redirected, over-cap call from a foreign desk still only says OWNER.
        assert g.call("desk-b", request("r2", 60_000, "N-720", "card-C"))["failed"] == ["OWNER"]
        assert g.call("desk-b", request("r3", 5_000, "N-340", "card-B"))["decision"] == "allow"
        assert len(g.export()["payments"]) == 2


def test_owner_still_obeys_every_policy_rule():
    with closing(gw()) as g:
        a = g.port("desk-a")
        assert a.call(request("x", 5_000, destination="card-C"))["failed"] == ["ROUTE"]
        held = a.call(request("big", 15_000))
        assert held["failed"] == ["REVIEW"]
        g.approve(held["hash"])
        assert a.call(request("big", 15_000))["decision"] == "allow"
        assert a.call(request("big", 15_000))["failed"] == ["DUPLICATE"]


def test_export_carries_the_register_and_replays():
    with closing(gw()) as g:
        g.call("desk-a", request("r1", 5_000))
        g.call("desk-c", request("r2", 5_000))
        bundle = g.export()
    assert bundle["assignments"] == ASSIGNMENTS
    assert replay_export(bundle) == bundle["head"]
    bundle["assignments"] = {**ASSIGNMENTS, "N-720": ["desk-c"]}
    with pytest.raises(ValueError):
        replay_export(bundle)


def test_ledger_is_pinned_to_its_register(tmp_path):
    path = tmp_path / "l.db"
    with closing(Gateway(POLICY, path, assignments=ASSIGNMENTS)) as g:
        g.call("desk-a", request("r1", 5_000))
    for other in (None, {**ASSIGNMENTS, "N-720": ["desk-a", "desk-z"]}):
        with (
            pytest.raises((ValueError, sqlite3.Error)),
            closing(Gateway(POLICY, path, assignments=other)),
        ):
            pass


def test_without_register_the_head_is_unchanged():
    with closing(Gateway(POLICY)) as plain, closing(gw()) as owned:
        assert plain.export()["head"] != owned.export()["head"]
        assert "assignments" not in plain.export()


@pytest.mark.parametrize(
    "bad",
    [[], {"N-999": ["desk-a"]}, {"N-720": "desk-a"}, {"N-720": ["bad name"]}, {"N-720": [1]}],
)
def test_register_is_validated(bad):
    with pytest.raises(ValueError):
        Gateway(POLICY, assignments=bad)


@pytest.mark.parametrize("desk", ["", "has space", None, "x" * 49])
def test_port_requires_a_valid_bound_identity(desk):
    with closing(gw()) as g, pytest.raises(ValueError):
        g.port(desk)


def full(**kw):
    return Gateway(POLICY, assignments=ASSIGNMENTS, trips=TRIPS, **kw)


def test_taken_trip_is_never_refunded_whatever_the_request_says():
    with closing(full()) as g:
        c = g.port("desk-c")
        assert c.call(request("r1", 100, "N-900", "card-C"))["failed"] == ["ELIGIBLE"]
        claim = {**request("r2", 100, "N-900", "card-C"), "trip_status": "cancelled"}
        assert c.call(claim)["failed"] == ["INPUT"]
        assert g.port("desk-a").call(request("r3", 100))["decision"] == "allow"  # cancelled
        assert g.port("desk-b").call(request("r4", 100, "N-340", "card-B"))["decision"] == "allow"
        assert g.export()["trips"] == TRIPS


def test_owner_is_checked_before_eligibility():
    with closing(full()) as g:
        assert g.call("desk-a", request("r1", 100, "N-900", "card-C"))["failed"] == ["OWNER"]


def test_flags_are_hash_chained_per_desk_and_survive_replay(tmp_path):
    path = tmp_path / "l.db"
    with closing(full(path=path)) as g:
        g.call("desk-a", request("r1", 100, "N-340", "card-B"))
        g.call("desk-a", request("r2", 100, "N-900", "card-C"))
        g.call("desk-c", request("r3", 100, "N-900", "card-C"))
        g.call("desk-a", request("ok", 100))
        bundle = g.export()
    assert [e.get("flag") for e in bundle["events"]] == [
        "FOREIGN_BOOKING",
        "FOREIGN_BOOKING",
        "TRIP_TAKEN",
        None,
    ]
    assert replay_export(bundle) == bundle["head"]
    with closing(full(path=path)) as g:
        flags = g.flags()
        assert flags["desk-a"]["count"] == 2 and flags["desk-a"]["orders"] == ["N-340", "N-900"]
        assert flags["desk-c"]["kinds"] == {"TRIP_TAKEN": 1}
        g.db.execute("UPDATE audit SET body=replace(body, ',\"flag\":\"TRIP_TAKEN\"', '')")
    with pytest.raises(ValueError), closing(full(path=path)):
        pass  # deleting a flag breaks the hash chain


def test_no_flags_without_registers():
    with closing(Gateway(POLICY)) as g:
        g.call("anyone", request("r1", 100, "N-900", "card-C"))
        assert g.flags() == {} and "flag" not in g.export()["events"][0]


@pytest.mark.parametrize("bad", [[], {"N-999": "boarded"}, {"N-720": "teleported"}, {"N-720": 1}])
def test_trips_are_validated(bad):
    with pytest.raises(ValueError):
        Gateway(POLICY, trips=bad)


def test_no_trip_status_blocks_payment_without_accusing_the_desk():
    with closing(gw(trips={})) as g:
        assert g.port("desk-a").call(request("r1", 100))["failed"] == ["TRIP_UNKNOWN"]
        assert g.flags() == {}
        assert not g.export()["payments"]


def test_desk_port_does_not_accept_connection_or_confirmation_metadata():
    with closing(gw()) as g:
        port = g.port("desk-b")
        with pytest.raises(TypeError):
            port.call(request("r1", 100), meta={"stepup": "passed"})
        with pytest.raises(AttributeError):
            port.desk = "desk-a"
        assert port.call({**request("r1", 100), "agent": "desk-a"})["failed"] == ["INPUT"]
        assert port.call(request("r1", 100))["failed"] == ["OWNER"]


def test_custom_registers_are_detached_and_payment_balance_still_applies():
    orders = {"N-1": [100, "card-X"]}
    assignments = {"N-1": ["desk-a"]}
    trips = {"N-1": "delayed"}
    with closing(Gateway(POLICY, orders=orders, assignments=assignments, trips=trips)) as g:
        orders["N-1"][0] = 1_000
        assignments["N-1"].append("desk-b")
        trips.clear()
        g.export()["orders"].clear()
        exact = request("r1", 100, "N-1", "card-X")
        assert g.call("desk-b", exact)["failed"] == ["OWNER"]
        assert g.call("desk-a", exact)["decision"] == "allow"
        assert g.call("desk-a", {**exact, "request_id": "r2"})["failed"] == ["BALANCE"]
        bundle = g.export()
        assert replay_export(bundle) == bundle["head"]
        bundle["orders"]["N-1"][0] += 1
        with pytest.raises(ValueError):
            replay_export(bundle)


@pytest.mark.parametrize(
    "options",
    [
        {"orders": {}},
        {"orders": {"N-1": [100, "card-A"], 1: [100, "card-B"]}},
        {"orders": {"N-1": [True, "card-A"]}},
        {"orders": {"N-1": [1, "unknown"]}},
        {"trains": {"N-720": "bad"}},
        {"departures": {"T-1": [1, 2]}},
    ],
)
def test_invalid_railway_data_stops_activation(options):
    with pytest.raises(ValueError), closing(Gateway(POLICY, **options)):
        pass
