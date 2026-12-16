"""Ticket policy, gate checks and delayed boarding scans on a synthetic ledger."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

import pytest

from sim.scanlag import run
from src.demo import SOURCE, request
from src.gateway import Gateway, replay_export
from src.policy import compile_policy, compile_ticket_policy, load_ticket_artifact

POLICY = compile_policy(SOURCE.read_text(encoding="utf-8"))
TEXT = SOURCE.with_name("tickets.txt").read_text(encoding="utf-8")
VOID, WAIT, CONSENT = TEXT.splitlines()
TICKETS = compile_ticket_policy(TEXT)
TRAINS = {"N-720": "T-1", "N-340": "T-1", "N-900": "T-2"}
DEPARTS, FINAL = 100, 200
TIMES = {"T-1": [DEPARTS, FINAL], "T-2": [DEPARTS, FINAL]}
SELF, DESK = {"channel": "self"}, {"channel": "desk"}


def gateway(now=0, tickets=TICKETS):
    return Gateway(POLICY, clock=lambda: now, trains=TRAINS, tickets=tickets, departures=TIMES)


def test_ticket_policy_keeps_quotes_and_line_numbers_in_canonical_rule_order():
    lines = [WAIT.upper(), "", CONSENT, "\t" + VOID.replace("invalidates", "voids")]
    policy = compile_ticket_policy("\r\n".join(lines))
    assert [(r["id"], r["line"], r["quote"]) for r in policy["rules"]] == [
        ("VOID", 4, lines[3]),
        ("WAIT", 1, lines[0]),
        ("CONSENT", 3, lines[2]),
    ]
    loaded = load_ticket_artifact(policy)
    policy["rules"].clear()
    assert len(loaded["rules"]) == 3


@pytest.mark.parametrize(
    "bad",
    [
        None,
        "",
        " ",
        ".",
        "Refunds are always fine.",
        TEXT + VOID,
        TEXT + "\x00",
        " " * 8192 + TEXT,
        VOID.replace("pre-departure ", ""),
        CONSENT.replace("requires", "may require"),
    ],
)
def test_reject_empty_duplicate_and_ambiguous_clauses(bad):
    with pytest.raises(ValueError):
        compile_ticket_policy(bad)


@pytest.mark.parametrize("line", [True, 1.0, 2])
def test_reject_forged_ticket_policy_even_when_line_equals_one_in_python(line):
    forged = compile_ticket_policy(TEXT)
    forged["rules"][0]["line"] = line
    with pytest.raises(ValueError):
        gateway(tickets=forged).close()


@pytest.mark.parametrize(
    ("trains", "departures"),
    [
        (None, TIMES),
        ({"N-720": "T-1"}, TIMES),
        (TRAINS, {"T-1": [DEPARTS, FINAL]}),
        (TRAINS, {**TIMES, "T-2": [FINAL, DEPARTS]}),
        (TRAINS, {**TIMES, "T-2": [False, FINAL]}),
        (TRAINS, {**TIMES, "T-2": [-10, FINAL]}),
    ],
)
def test_tickets_need_a_complete_valid_timetable(trains, departures):
    with pytest.raises(ValueError):
        Gateway(POLICY, trains=trains, tickets=TICKETS, departures=departures).close()


def test_refund_before_departure_voids_only_the_paid_ticket():
    with closing(gateway(DEPARTS - 1)) as g:
        assert g.call("app", request("r1", 5_000), meta=SELF)["decision"] == "allow"
        assert not g.ticket_valid("N-720") and g.ticket_valid("N-340")
        scan = g.scan("N-720")
        assert scan["failed"] == ["VOID"] and scan["flag"] == "VOIDED_TICKET_SCAN"
        with pytest.raises(ValueError):
            g.ticket_valid("N-000")


def test_service_channel_needs_confirmation_from_the_trusted_entry_point():
    with closing(gateway()) as g:
        call = request("r1", 5_000)
        port = g.port("desk-a")
        assert port.call({**call, "channel": "self", "stepup": "passed"})["failed"] == ["INPUT"]
        held = port.call(call)
        assert held["failed"] == ["STEPUP"] and g.ticket_valid("N-720")
        assert g.approve(held["hash"])["failed"] == ["PENDING"]
        assert not g.export()["payments"]
        ok = g.call("desk-a", call, meta={**DESK, "stepup": "passed"})
        assert ok["decision"] == "allow" and not g.ticket_valid("N-720")


def test_confirmation_does_not_replace_finance_approval_or_survive_a_scan():
    with closing(gateway()) as g:
        call = request("r1", 15_000)
        confirmed = {**DESK, "stepup": "passed"}
        held = g.call("desk-a", call, meta=confirmed)
        assert held["failed"] == ["REVIEW"]
        assert g.approve(held["hash"])["decision"] == "approve"
        assert g.call("desk-a", call, meta=DESK)["failed"] == ["STEPUP"]
        assert g.scan("N-720")["decision"] == "record"
        assert not g.ticket_valid("N-720")
        assert g.call("desk-a", call, meta=confirmed)["failed"] == ["ELIGIBLE"]
        assert not g.export()["payments"]


def test_online_gate_and_refund_cannot_both_succeed_across_connections(tmp_path):
    path = tmp_path / "gate.db"
    ready = Barrier(2, timeout=10)

    def connect():
        return Gateway(
            POLICY, path, clock=lambda: 0, trains=TRAINS, tickets=TICKETS, departures=TIMES
        )

    def submit(action):
        with closing(connect()) as g:
            ready.wait()
            if action == "scan":
                return g.scan("N-720")
            return g.call("app", request("r1", 5_000), meta=SELF)

    with ThreadPoolExecutor(max_workers=2) as pool:
        scan, refund = pool.map(submit, ("scan", "refund"))
    with closing(connect()) as g:
        bundle = g.export()
    assert replay_export(bundle) == bundle["head"]
    if scan["decision"] == "record":
        assert refund["failed"] == ["ELIGIBLE"] and not bundle["payments"]
    else:
        assert scan["failed"] == ["VOID"] and scan["flag"] == "VOIDED_TICKET_SCAN"
        assert refund["decision"] == "allow" and len(bundle["payments"]) == 1


def test_wait_from_departure_to_final_scans_then_pay_only_unscanned_booking():
    now = DEPARTS
    with closing(
        Gateway(POLICY, clock=lambda: now, trains=TRAINS, tickets=TICKETS, departures=TIMES)
    ) as g:
        g.scan("N-720")
        unscanned = request("r1", 5_000, "N-340", "card-B")
        assert g.call("desk", unscanned)["failed"] == ["SCANS_PENDING"]
        now = FINAL - 1
        assert g.call("desk", unscanned)["failed"] == ["SCANS_PENDING"]
        now = FINAL
        assert g.call("desk", request("r2", 5_000), meta=DESK)["failed"] == ["ELIGIBLE"]
        assert g.call("desk", unscanned, meta=DESK)["decision"] == "allow"


def test_without_wait_a_late_scan_flags_the_payment_but_does_not_reverse_it():
    with closing(gateway(DEPARTS + 10, compile_ticket_policy(VOID))) as g:
        assert g.call("desk", request("r1", 5_000))["decision"] == "allow"
        assert g.scan("N-720")["flag"] == "LATE_SCAN"
        assert len(g.export()["payments"]) == 1


def test_timetable_consent_and_scans_are_bound_to_the_exported_receipts():
    with closing(gateway()) as g:
        g.call("desk", request("r1", 5_000), meta=DESK)
        g.call("app", request("r2", 5_000, "N-340", "card-B"), meta=SELF)
        g.scan("N-900")
        bundle = g.export()
    assert replay_export(bundle) == bundle["head"]
    bundle["events"][0]["consent"] = True
    with pytest.raises(ValueError):
        replay_export(bundle)
    bundle["events"][0]["consent"] = False
    bundle["departures"]["T-1"][1] += 1
    with pytest.raises(ValueError):
        replay_export(bundle)


def test_each_ticket_rule_addresses_a_distinct_problem_but_early_boarding_remains():
    base, void, wait, full = [run(count, passengers=4) for count in range(4)]
    assert base["rode_on_refund"] > 0 and void["rode_on_refund"] == 0
    assert void["paid_after_boarding"] > 0 and wait["paid_after_boarding"] == 0
    assert wait["moved_without_consent"] > 0 and full["moved_without_consent"] == 0
    assert wait["stranded"] == 4 and full["stranded"] == 0
    assert full["honest_paid"] == full["honest"] == base["honest_paid"] == 12
    assert full["confirmations"] == 4 and full["honest_delay_min"].count(2) >= 4
    assert full["voided_scan_flags"] > 0
    assert (
        full["paid_before_departure_after_boarding"]
        == base["paid_before_departure_after_boarding"]
        > 0
    )


def test_online_gate_refuses_void_tickets_before_boarding_and_records_other_riders():
    online = run(4, passengers=4)
    assert online["voided_scan_flags"] == online["refused"] == 4
    assert online["late_scan_flags"] == online["stranded"] == 0
    assert online["paid_before_departure_after_boarding"] == 0
    assert online["paid_after_boarding"] == online["rode_on_refund"] == 0
    assert online["honest_paid"] == online["honest"] == 12
