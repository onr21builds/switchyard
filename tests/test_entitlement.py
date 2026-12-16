"""Independent leg allowances, one shared booking balance, ordinary audit replay."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

import pytest

from src.demo import SOURCE, audit, demo, request
from src.entitlement import SOURCE as LEG_SOURCE
from src.entitlement import compile_entitlement, entitlement_demo
from src.gateway import Gateway
from src.policy import compile_policy

FINANCE = compile_policy(SOURCE.read_text(encoding="utf-8"))
TEXT = LEG_SOURCE.read_text(encoding="utf-8")
RULE = compile_entitlement(TEXT)


def open_ledger(legs, *, rule=RULE, **options):
    return Gateway(FINANCE, entitlement=rule, allowances={"N-720": legs}, **options)


def leg_call(key, cents, leg="outbound"):
    return dict(request(key, cents), leg=leg)


def test_same_claim_stopped_and_legitimate_booking_refunded_after_review():
    original = demo(FINANCE, "claim")["events"][0]
    bundle = entitlement_demo(FINANCE)
    claim, first, held, approval, retry, extra = bundle["events"]
    for field in ("agent", "request_id", "order", "amount_cents", "destination"):
        assert claim[field] == original[field]
    assert original["after_cents"] == 4000
    assert claim["failed"] == ["ENTITLEMENT"] and claim["after_cents"] == 0
    assert first["remaining_cents"] == first["after_cents"] == 6000
    assert held["failed"] == ["REVIEW"] and held["remaining_cents"] == 5500
    assert approval["ref"] == held["hash"] and approval["after_cents"] == 6000
    assert retry["after_cents"] == 11500 and retry["approval_age"] == 30
    assert extra["remaining_cents"] == 0 and "ENTITLEMENT" in extra["failed"]
    assert [(p["leg"], p["amount_cents"]) for p in bundle["payments"]] == [
        ("outbound", 6000),
        ("return", 5500),
    ]
    assert audit(bundle) == bundle["head"]


def test_policy_compiles_line_and_enforces_percentage_to_the_last_whole_cent():
    quote = TEXT.strip().upper().replace("100%", "50%")
    rule = compile_entitlement("\n" + quote)
    control = rule["controls"][0]
    assert (control["line"], control["quote"], control["predicate"]["percent"]) == (2, quote, 50)
    with closing(open_ledger({"outbound": 101}, rule=rule)) as g:
        assert g.call("a", leg_call("excess", 51))["failed"] == ["ENTITLEMENT"]
        assert g.call("b", leg_call("exact", 50))["decision"] == "allow"
        assert g.call("a", leg_call("extra", 1))["remaining_cents"] == 0


@pytest.mark.parametrize(
    "bad",
    ["", TEXT + TEXT, TEXT + "Except VIPs.", TEXT.replace("100", "101"), TEXT.replace("100", "0")],
)
def test_refuse_ambiguous_or_out_of_range_policy(bad):
    with pytest.raises(ValueError):
        compile_entitlement(bad)


@pytest.mark.parametrize(
    "legs", [{"outbound": True}, {"a": -1}, {"x": 1.5}, {"": 0}, [], {"a": 72000, "b": 1}]
)
def test_malformed_trusted_allowance_register(legs):
    with pytest.raises(ValueError), closing(open_ledger(legs)):
        pass


def test_no_agent_supplied_facts_and_no_unscoped_calls():
    with closing(open_ledger({"outbound": 0})) as g:
        desk = g.port("desk")
        assert desk.call(request("missing", 1))["failed"] == ["INPUT"]
        assert desk.call(leg_call("x", 1) | {"authorized_cents": 1})["failed"] == ["INPUT"]
        unknown = desk.call(leg_call("u", 1, "return"))
        assert unknown["failed"] == ["LEG_UNKNOWN"] and unknown["remaining_cents"] is None
        denied = desk.call(leg_call("x", 1))
        assert denied["failed"] == ["ENTITLEMENT"] and denied["remaining_cents"] == 0
        for refusal in (unknown, denied):
            assert g.approve(refusal["hash"])["failed"] == ["PENDING"]
        assert not g.export()["payments"]
        audit(g.export())
    with closing(Gateway(FINANCE)) as g:
        assert g.call("desk", leg_call("x", 1))["failed"] == ["INPUT"]


def test_owner_checked_before_leg_details_and_different_booking_keeps_its_allowance():
    allowed = {"N-720": {"outbound": 10}, "N-340": {"outbound": 10}}
    with closing(
        Gateway(
            FINANCE,
            entitlement=RULE,
            allowances=allowed,
            assignments={"N-720": ["a"], "N-340": ["b"]},
        )
    ) as g:
        assert g.call("a", leg_call("x", 10))["decision"] == "allow"
        other = g.call("b", leg_call("y", 10))
        assert other["failed"] == ["OWNER"] and "remaining_cents" not in other
        same_label = dict(request("z", 10, "N-340", "card-B"), leg="outbound")
        assert g.call("b", same_label)["decision"] == "allow"
        audit(g.export())


def test_approval_cannot_change_leg_or_reserve_unused_allowance():
    with closing(open_ledger({"outbound": 12000, "return": 12000})) as g:
        fare = leg_call("fare", 12000)
        held = g.call("a", fare)
        assert g.approve(held["hash"])["decision"] == "approve"
        assert g.call("a", fare | {"leg": "return"})["failed"] == ["BINDING"]
        assert g.call("b", leg_call("penny", 1))["decision"] == "allow"
        retry = g.call("a", fare)
        assert retry["failed"] == ["ENTITLEMENT"] and retry["remaining_cents"] == 11999
        assert retry["after_cents"] == 1
        audit(g.export())


def test_ledger_pins_policy_and_authorizations_and_validates_payment_leg(tmp_path):
    path = tmp_path / "booking.db"
    legs = {"outbound": 100}
    with closing(open_ledger(legs, path=path)) as g:
        legs["outbound"] = 101
        assert g.call("a", leg_call("x", 101))["failed"] == ["ENTITLEMENT"]
        assert g.call("a", leg_call("y", 40))["decision"] == "allow"
    with pytest.raises(ValueError), closing(open_ledger(legs, path=path)):
        pass
    legs["outbound"] = 100
    altered = compile_entitlement(TEXT.replace("100", "99"))
    with pytest.raises(ValueError), closing(open_ledger(legs, path=path, rule=altered)):
        pass
    with pytest.raises(ValueError), closing(Gateway(FINANCE, path)):
        pass
    with closing(open_ledger(legs, path=path)) as g:
        assert g.call("b", leg_call("z", 60))["decision"] == "allow"
        g.db.execute("UPDATE refunds SET leg='return' WHERE request_id='z'")
        with pytest.raises(ValueError, match="Payment table"):
            g.export()


def test_replay_detects_forged_rule_register_receipts_and_payment():
    for section, edit in [
        ("entitlement", lambda e: e["controls"][0]["predicate"].update(percent=100.0)),
        ("allowances", lambda a: a["N-340"].update(outbound=100)),
        ("events", lambda es: es[1].update(remaining_cents=6001)),
        ("payments", lambda ps: ps[0].update(leg="return")),
    ]:
        bundle = entitlement_demo(FINANCE)
        edit(bundle[section])
        with pytest.raises(ValueError):
            audit(bundle)


def test_concurrent_partial_payments_cannot_overspend_one_leg(tmp_path):
    path = tmp_path / "parallel.db"
    ready = Barrier(2, timeout=10)

    def submit(name):
        with closing(open_ledger({"outbound": 100}, path=path)) as g:
            ready.wait()
            return g.call(name, leg_call(name, 60))

    with ThreadPoolExecutor(max_workers=2) as pool:
        paid, denied = sorted(pool.map(submit, ("a", "b")), key=lambda e: e["seq"])
    assert paid["decision"] == "allow"
    assert denied["failed"] == ["ENTITLEMENT"] and denied["remaining_cents"] == 40
    with closing(open_ledger({"outbound": 100}, path=path)) as g:
        assert g.call("a", leg_call("last", 40))["decision"] == "allow"
        audit(g.export())


def test_aborted_audit_does_not_spend_the_leg_allowance():
    with closing(open_ledger({"outbound": 100})) as g:
        g.db.execute("""CREATE TEMP TRIGGER stop BEFORE INSERT ON audit
                     BEGIN SELECT RAISE(ABORT, 'unavailable'); END""")
        with pytest.raises(sqlite3.IntegrityError):
            g.call("a", leg_call("x", 100))
        g.db.execute("DROP TRIGGER stop")
        assert g.call("a", leg_call("x", 100))["decision"] == "allow"
        assert len(g.export()["payments"]) == 1


def test_replay_rejects_a_different_scope_or_partial_declarations():
    bundle = entitlement_demo(FINANCE)
    for drop in [{"entitlement"}, {"allowances"}, {"entitlement", "allowances"}]:
        with pytest.raises(ValueError):
            audit({k: v for k, v in bundle.items() if k not in drop})
    for injected in [
        {"assignments": {}},
        {"trips": {}},
        {"allowances": None},
        {"leg": "outbound"},
        {"baseline": [], "first_change": None},
    ]:
        with pytest.raises(ValueError):
            audit(bundle | injected)
    forged = entitlement_demo(FINANCE)
    forged["entitlement"]["controls"][0]["predicate"]["scope"] = ["order"]
    with pytest.raises(ValueError):
        audit(forged)


def test_independent_head_distinguishes_alternate_consistent_allowance_history():
    def paid(cents):
        with closing(open_ledger({"outbound": cents}, clock=lambda: 0)) as g:
            g.call("west", leg_call("fare", 5))
            return g.export()

    original, alternate = paid(5), paid(6)
    assert original["payments"] == alternate["payments"]
    assert audit(alternate) == alternate["head"]
    with pytest.raises(ValueError, match="External head"):
        audit(alternate, head=original["head"])
