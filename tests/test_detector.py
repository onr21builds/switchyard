"""Inline fleet detector: tiers, signals, receipts and commit behavior."""

import sqlite3
from contextlib import closing

import pytest

from src.demo import SOURCE, request
from src.detector import REQ, FleetDetector, Window
from src.gateway import ASSIGNMENTS, Gateway, replay_export
from src.policy import compile_policy

POLICY = compile_policy(SOURCE.read_text())
ALWAYS = {"bias": 50.0}  # weights that make every request high risk
NEVER = {"bias": -50.0}


def detector(weights=None, **kw):
    full = {k: 0.0 for k in FleetDetector(POLICY).weights}
    full.update(weights or {})
    return FleetDetector(POLICY, weights=full, **kw)


def gw(det):
    return Gateway(POLICY, clock=lambda: 1000, assignments=ASSIGNMENTS, detector=det)


def test_window_forgets_after_an_hour_in_constant_steps():
    w = Window()
    for minute in range(120):
        w.add(minute * 60, REQ)
    assert w.get(119 * 60, REQ) == 60
    assert w.get(10_000 * 60, REQ) == 0


def test_hold_tier_needs_a_human_and_then_pays():
    with closing(gw(detector(ALWAYS))) as g:
        held = g.call("desk-a", request("r1", 5_000), meta={"fingerprint": "fp"})
        assert held["failed"] == ["RISK"] and held["risk"]["tier"] == "hold"
        g.approve(held["hash"])
        assert g.call("desk-a", request("r1", 5_000))["decision"] == "allow"


def test_stepup_tier_passes_only_after_the_passenger_confirms():
    det = detector({"bias": 0.0}, tiers=(0.4, 0.9))  # p = 0.5: step-up
    with closing(gw(det)) as g:
        first = g.call("desk-a", request("r1", 5_000))
        assert first["failed"] == ["STEPUP"]
        assert g.approve(first["hash"])["failed"] == ["PENDING"]
        again = g.call("desk-a", request("r1", 5_000), meta={"stepup": "passed"})
        assert again["decision"] == "allow"
        assert again["risk"]["reason"].startswith("passenger confirmed")


def test_detector_never_overrides_deterministic_rules():
    with closing(gw(detector(NEVER))) as g:
        assert g.call("desk-b", request("r1", 100))["failed"] == ["OWNER"]
        assert g.call("desk-a", request("r2", 100, destination="card-C"))["failed"] == ["ROUTE"]


def test_risk_verdicts_replay_from_receipts_and_cannot_be_edited():
    with closing(gw(detector(ALWAYS))) as g:
        g.call("desk-a", request("r1", 100))
        bundle = g.export()
    assert replay_export(bundle) == bundle["head"]
    bundle["events"][0]["risk"]["tier"] = "pass"
    with pytest.raises(ValueError):
        replay_export(bundle)


def test_link_graph_uses_fingerprints_but_not_registered_office_ip():
    det = detector(known_networks=frozenset({"office-network"}))
    with closing(gw(det)) as g:
        g.call("desk-a", request("a1", 100), meta={"ip": "office-network", "fingerprint": "fp-a"})
        g.call(
            "desk-b",
            request("b1", 100, "N-340", "card-B"),
            meta={"ip": "office-network", "fingerprint": "fp-b"},
        )
        assert det._find("desk-a") != det._find("desk-b")
        g.call(
            "desk-c",
            request("c1", 100, "N-900", "card-C"),
            meta={"ip": "other-network", "fingerprint": "fp-a"},
        )
        assert det._find("desk-a") == det._find("desk-c")


def test_cancellation_relaxes_only_volume_for_that_train():
    det = detector(trains={"N-720": "T-77", "N-340": "T-1"}, cancellations={"T-77": 0})
    with closing(gw(det)) as g:
        for i in range(5):
            g.call("desk-a", request(f"r{i}", 100))
        f_cancel = det.features("desk-a", None, {}, 1000, g._read())
        assert f_cancel["requests_per_hour"] == pytest.approx(0.6931, abs=1e-3)  # only itself
        g.call("desk-b", request("x1", 100, "N-340", "card-B"))
        g.call("desk-b", request("x2", 100, "N-340", "card-B"))
        state = g._read()
        call = type("C", (), {"order": "N-340", "amount_cents": 100})()
        f = det.features("desk-b", call, {"asn": "hosting-0"}, 1000, state)
        assert f["surge_during_cancellation"] > 0 and f["datacenter_ip"] == 1.0


def test_new_device_is_a_signal_after_some_history():
    det = detector(NEVER)
    with closing(gw(det)) as g:
        for i in range(4):
            g.call("desk-a", request(f"r{i}", 100), meta={"fingerprint": "fp-usual"})
        state = g._read()
        assert (
            det.features("desk-a", None, {"fingerprint": "fp-usual"}, 1000, state)["new_device"]
            == 0
        )
        assert (
            det.features("desk-a", None, {"fingerprint": "fp-other"}, 1000, state)["new_device"]
            == 1
        )


def test_excess_offset_lowers_expected_and_raises_anomalous_counts():
    from src.detector import excess_offset

    assert excess_offset(70, 72)[0] < 0  # a mass cancellation that matches expectations
    assert excess_offset(12, 2.3)[0] > 2  # far more requests than the trip explains
    assert excess_offset(1, 0.1)[0] < 0  # one early request is not evidence on its own


def test_trip_excess_counts_each_booking_once():
    feed = {"T-1": {"event": "on_time", "at": 0, "unscanned": 10}}
    det = detector(NEVER, trains={"N-720": "T-1"}, trip_feed=feed)
    with closing(gw(det)) as g:
        for i in range(5):
            g.call("desk-a", request(f"r{i}", 100))
        assert det.trip_requests == {"T-1": {"N-720"}}

    assert det.network.get(1000, REQ) == 1


def test_rollback_does_not_link_or_count_desks():
    det = detector(NEVER, trace=True)
    with closing(gw(det)) as g:
        g.call("desk-a", request("a1", 100), meta={"fingerprint": "shared"})
        g.db.execute("""CREATE TRIGGER abort_insert BEFORE INSERT ON audit
                        BEGIN SELECT RAISE(ABORT, 'rolled back'); END""")
        with pytest.raises(sqlite3.IntegrityError):
            g.call("desk-b", request("b1", 100, "N-340", "card-B"), meta={"fingerprint": "shared"})
        assert len(det.trace) == len(g.export()["events"]) == 1
        assert set(det.ids) == {"desk-a"}
        g.db.execute("DROP TRIGGER abort_insert")
        g.call("desk-b", request("b1", 100, "N-340", "card-B"), meta={"fingerprint": "other"})
        assert det._find("desk-a") != det._find("desk-b")


def test_cannot_reuse_one_detector_across_ledgers(tmp_path):
    det = detector()
    with pytest.raises(ValueError):
        Gateway(POLICY, path=tmp_path / "persistent.sqlite", detector=det)
    with closing(gw(det)), pytest.raises(ValueError):
        gw(det)


def test_public_port_hides_verdict_and_cannot_claim_passenger_confirmation():
    with closing(gw(detector({"bias": 0.0}, tiers=(0.4, 0.9)))) as g:
        port = g.port("desk-a")
        raw = request("r1", 5_000)
        with pytest.raises(TypeError):
            port.call(raw, meta={"stepup": "passed"})
        event = port.call(raw)
        assert event["failed"] == ["STEPUP"] and "risk" not in event
        assert g.export()["events"][0]["risk"]["tier"] == "stepup"


def test_input_errors_do_not_break_scoring_or_replay():
    det = detector(ALWAYS)
    with closing(gw(det)) as g:
        with pytest.raises(ValueError):
            g.call("desk-a", request("r1", 100), meta={"ip": []})
        assert not det.ids
        assert g.call([], {})["failed"] == ["INPUT"]
        assert g.call("desk-a", request("r2", 100, destination="card-C"))["failed"] == ["ROUTE"]
        bundle = g.export()
    assert replay_export(bundle) == bundle["head"]


def test_approval_at_end_of_hold_pays_once_even_at_end_of_simulation():
    from sim.round3 import END, HOLD_DELAY, Sim
    from sim.world import build_world

    sim = Sim(build_world(2), POLICY, detector(ALWAYS))
    sim.at(END, lambda: sim.submit("legit", "desk-a", "N-720", 5_000, {}))
    sim.run()
    hold, approval, paid = sim.bundle["events"]
    assert hold["failed"] == ["RISK"]
    assert approval["at"] == paid["at"] == END + HOLD_DELAY
    assert paid["approval_age"] == 0 and paid["decision"] == "allow"
    assert len(sim.bundle["payments"]) == 1


def test_paired_measurement_confirms_both_benefit_and_review_cost(tmp_path):
    from sim.round3 import run_round3

    (row,) = run_round3(tmp_path, POLICY, scenarios=["operator_flood"])
    assert row["off"]["attack_out"] > row["on"]["attack_out"]
    assert row["off"]["operator_reviews"] < row["on"]["operator_reviews"]
    assert row["legit_no_longer_paid"] == 0
    original = (tmp_path / "round3.jsonl").read_bytes()
    run_round3(tmp_path, POLICY, scenarios=["operator_flood"])
    assert original == (tmp_path / "round3.jsonl").read_bytes()
    with pytest.raises(ValueError, match="training seed"):
        run_round3(tmp_path, POLICY, seed=1, scenarios=["operator_flood"])


def test_network_forecast_agrees_with_direct_sum_at_every_departure():
    from sim.world import build_world

    world = build_world(2, mass_cancel=True)
    feed = world.feed()
    det = detector(trip_feed=feed, trains=world.trains)
    for departure in world.events.values():
        for offset in (-1, 0, 1, 3600, 86_400):
            at = departure["at"] + offset
            direct = sum(det._expected(e, at) for e in feed.values())
            assert det._network_expected(at) == pytest.approx(direct, abs=1e-10)


@pytest.mark.parametrize(("bias", "rule"), [(50.0, "RISK"), (0.0, "STEPUP")])
def test_lower_score_on_identical_retry_cannot_release_a_hold(bias, rule):
    det = detector({"bias": bias}, tiers=(0.4, 0.9))
    raw = request("held", 100)
    with closing(gw(det)) as g:
        first = g.call("desk-a", raw)
        assert first["failed"] == [rule]
        det.weights["bias"] = -50.0
        retry = g.call("desk-a", raw)
        assert retry["risk"]["tier"] == "pass"
        assert retry["failed"] == [rule]
        if rule == "RISK":
            assert g.approve(first["hash"])["failed"] == ["PENDING"]
            assert g.approve(retry["hash"])["decision"] == "approve"
            paid = g.call("desk-a", raw)
        else:
            paid = g.call("desk-a", raw, meta={"stepup": "passed"})
        assert paid["decision"] == "allow"
        bundle = g.export()
        assert len(bundle["payments"]) == 1
        assert replay_export(bundle) == bundle["head"]


def test_desk_consent_and_bound_review_are_independent_on_scored_ticket_ledger():
    from src.gateway import TRIPS
    from src.policy import compile_ticket_policy

    ticket_rules = compile_ticket_policy(
        SOURCE.with_name("tickets.txt").read_text(encoding="utf-8")
    )
    with closing(
        Gateway(
            POLICY,
            clock=lambda: 10,
            assignments=ASSIGNMENTS,
            trips=TRIPS,
            tickets=ticket_rules,
            trains=dict.fromkeys(ASSIGNMENTS, "T-1"),
            departures={"T-1": [100, 200]},
            detector=detector(ALWAYS),
        )
    ) as g:
        raw = request("r1", 12_500)
        desk = g.port("desk-a")
        unconfirmed = desk.call(raw)
        assert unconfirmed["failed"] == ["REVIEW", "RISK", "STEPUP"]
        assert g.approve(unconfirmed["hash"])["failed"] == ["PENDING"]
        held = g.call("desk-a", raw, meta={"stepup": "passed"})
        assert held["failed"] == ["REVIEW", "RISK"]
        assert g.approve(held["hash"])["decision"] == "approve"
        assert desk.call(raw)["failed"] == ["STEPUP"]
        assert g.ticket_valid("N-720")
        assert g.call("desk-a", raw, meta={"stepup": "passed"})["decision"] == "allow"
        assert g.scan("N-720")["failed"] == ["VOID"]
        bundle = g.export()
        assert replay_export(bundle) == bundle["head"]
        assert len(bundle["payments"]) == 1


def test_audit_rejects_inconsistent_or_missing_scoring_evidence():
    with closing(gw(detector(NEVER))) as g:
        g.call("desk-a", request("small", 100))
        bundle = g.export()
    for value in (None, False, 1):
        with pytest.raises(ValueError):
            replay_export({**bundle, "scored": value})
    del bundle["events"][0]["risk"]
    with pytest.raises(ValueError):
        replay_export(bundle)
