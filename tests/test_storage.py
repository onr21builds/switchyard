"""Exercise real SQLite files and independent connections to the refund gateway."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier

import pytest

from src.gateway import ORDERS, Gateway, replay_export
from src.policy import compile_policy

SOURCE = (Path(__file__).parents[1] / "policies/refunds.txt").read_text()
POLICY = compile_policy(SOURCE)
CALL = {
    "tool": "refund",
    "order": "N-720",
    "request_id": "r1",
    "amount_cents": 6000,
    "destination": "card-A",
}
LARGE = {**CALL, "amount_cents": 10001}


@pytest.mark.parametrize("same_call", [True, False])
def test_concurrent_connections_serialize_payouts(tmp_path, same_call):
    path = tmp_path / "refunds.db"
    if same_call:
        with closing(Gateway(POLICY, path)) as gateway:
            held = gateway.call("desk1", LARGE)
            gateway.approve(held["hash"])
    ready = Barrier(2, timeout=10)

    def submit(index):
        with closing(Gateway(POLICY, path)) as gateway:
            ready.wait()
            if same_call:
                return gateway.call("desk1", LARGE)
            return gateway.call(f"desk{index}", {**CALL, "request_id": f"r{index}"})

    with ThreadPoolExecutor(max_workers=2) as pool:
        paid, denied = sorted(pool.map(submit, (1, 2)), key=lambda event: event["seq"])
    assert paid["decision"] == "allow"
    assert denied["decision"] == "deny"
    assert denied["failed"] == ["DUPLICATE" if same_call else "REVIEW"]
    assert denied["before_cents"] == denied["after_cents"] == paid["amount_cents"]
    with closing(Gateway(POLICY, path)) as gateway:
        assert len(gateway.export()["payments"]) == 1


def test_receipt_failure_rolls_back_payment_and_preserves_grant(tmp_path):
    path = tmp_path / "refunds.db"
    with closing(Gateway(POLICY, path, clock=lambda: 1)) as gateway:
        held = gateway.call("desk1", LARGE)
    with closing(Gateway(POLICY, path, clock=lambda: 2)) as gateway:
        assert gateway.approve(held["hash"])["decision"] == "approve"
        before = gateway.export()
    with closing(Gateway(POLICY, path, clock=lambda: 3)) as gateway:
        gateway.db.execute(
            """CREATE TEMP TRIGGER stop BEFORE INSERT ON audit
               BEGIN SELECT RAISE(ABORT, 'receipt unavailable'); END"""
        )
        with pytest.raises(sqlite3.IntegrityError, match="receipt unavailable"):
            gateway.call("desk1", LARGE)
        assert gateway.export() == before
    with closing(Gateway(POLICY, path, clock=lambda: 4)) as gateway:
        assert gateway.call("desk1", LARGE)["decision"] == "allow"
    with closing(Gateway(POLICY, path, clock=lambda: 5)) as gateway:
        assert gateway.call("desk1", LARGE)["failed"] == ["DUPLICATE"]
        bundle = gateway.export()
        assert len(bundle["payments"]) == 1
        assert replay_export(bundle) == bundle["head"]


@pytest.mark.parametrize(
    "tamper",
    [
        "DELETE FROM audit",
        "UPDATE audit SET body=replace(body, 'allow', 'deny')",
        "UPDATE refunds SET cents=1",
        "DELETE FROM refunds",
        "UPDATE meta SET head='wrong'",
    ],
)
def test_reopen_rejects_inconsistent_storage(tmp_path, tamper):
    path = tmp_path / "refunds.db"
    with closing(Gateway(POLICY, path)) as gateway:
        gateway.call("desk1", CALL)
        gateway.db.execute(tamper)
    with pytest.raises(ValueError), closing(Gateway(POLICY, path)):
        pass


def test_empty_ledger_pins_policy_and_order_register(tmp_path, monkeypatch):
    path = tmp_path / "refunds.db"
    with closing(Gateway(POLICY, path)):
        pass
    edited = compile_policy(SOURCE.replace("100.00", "200.00"))
    with pytest.raises(ValueError), closing(Gateway(edited, path)):
        pass
    monkeypatch.setitem(ORDERS, "N-720", (73000, "card-A"))
    with pytest.raises(ValueError), closing(Gateway(POLICY, path)):
        pass


def test_rewind_cannot_backdate_approval(tmp_path):
    path = tmp_path / "refunds.db"
    with closing(Gateway(POLICY, path, clock=lambda: 10)) as gateway:
        held = gateway.call("desk1", LARGE)
    with closing(Gateway(POLICY, path, clock=lambda: 9)) as gateway:
        with pytest.raises(ValueError, match="Clock"):
            gateway.approve(held["hash"])
        assert gateway.export()["events"] == [held]


@pytest.mark.parametrize(
    "table,operation", [("refunds", "INSERT"), ("audit", "INSERT"), ("meta", "UPDATE")]
)
def test_silently_ignored_write_rolls_back_transaction(table, operation):
    with closing(Gateway(POLICY)) as gateway:
        before = gateway.export()
        gateway.db.execute(
            f"CREATE TEMP TRIGGER stop BEFORE {operation} ON {table} BEGIN SELECT RAISE(IGNORE); END"
        )
        with pytest.raises(sqlite3.IntegrityError):
            gateway.call("desk", CALL)
        assert gateway.export() == before


def test_private_ledger_invalidates_cached_state_on_unexpected_writes():
    with closing(Gateway(POLICY)) as g:
        assert g.call("desk", CALL)["decision"] == "allow"
        g.db.execute("UPDATE refunds SET cents=1")
        with pytest.raises(ValueError, match="Payment table"):
            g.call("desk", {**CALL, "request_id": "r2"})
        assert g.db.execute("SELECT count(*) FROM audit").fetchone() == (1,)


def test_private_ledger_does_not_cache_failed_payment_or_consumed_grant():
    with closing(Gateway(POLICY)) as g:
        held = g.call("desk", LARGE)
        g.approve(held["hash"])
        g.db.execute("""CREATE TEMP TRIGGER stop BEFORE INSERT ON audit
                       BEGIN SELECT RAISE(ABORT, 'receipt unavailable'); END""")
        with pytest.raises(sqlite3.IntegrityError):
            g.call("desk", LARGE)
        g.db.execute("DROP TRIGGER stop")
        assert g.call("desk", LARGE)["decision"] == "allow"
        bundle = g.export()
        assert len(bundle["payments"]) == 1 and len(bundle["events"]) == 3
        assert replay_export(bundle) == bundle["head"]


def test_private_ledger_rechecks_payments_if_table_was_replaced():
    with closing(Gateway(POLICY)) as g:
        g.call("desk", CALL)
        g.db.execute("DROP TABLE refunds")
        g.db.execute(
            "CREATE TABLE refunds (request_id TEXT PRIMARY KEY, agent, booking, cents, dest)"
        )
        with pytest.raises(ValueError, match="Payment table"):
            g.call("desk", {**CALL, "request_id": "r2"})
