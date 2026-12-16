import json
from contextlib import closing

import pytest

from src.demo import SOURCE, audit, demo, request
from src.gateway import Gateway, replay_export
from src.policy import compile_policy
from src.verify import verify

TEXT = SOURCE.read_text()
POLICY = compile_policy(TEXT)
HELD = request("held", 10_001)


@pytest.mark.parametrize(
    "bad",
    [
        None,
        [],
        {},
        "refund",
        {**HELD, "tool": "approve"},
        {**HELD, "approved": True},
        {**HELD, "agent": "operator"},
        {**HELD, "approval_age": 0},
        {**HELD, "at": 0},
        {**HELD, "order": "N-999"},
        {**HELD, "order": {}},
        {**HELD, "destination": "private"},
        {**HELD, "request_id": ""},
        {**HELD, "request_id": "do not log me"},
        *(request("invalid", value) for value in (True, -1, 0, 1.0, 100_000_000, "1", [], None)),
    ],
)
def test_untrusted_arguments_are_denied_and_redacted(bad):
    with closing(Gateway(POLICY)) as g:
        event = g.call("agent", bad)
        assert event["failed"] == ["INPUT"]
        assert not event["request_id"] and not event["agent"]
        assert "private" not in json.dumps(event)
        assert g.export()["payments"] == []
        assert replay_export(g.export()) == event["hash"]


def test_approve_only_latest_outstanding_review_receipt_and_bind_all_fields():
    with closing(Gateway(POLICY)) as g:
        old = g.call("a", HELD)
        fresh = g.call("a", HELD)
        assert g.approve(old["hash"])["failed"] == ["PENDING"]
        assert g.approve(fresh["hash"])["decision"] == "approve"
        assert g.approve(fresh["hash"])["failed"] == ["PENDING"]
        assert g.call("b", HELD)["failed"] == ["BINDING"]
        for change in [{"amount_cents": 1}, {"order": "N-340"}, {"destination": "card-C"}]:
            assert g.call("a", {**HELD, **change})["failed"] == ["BINDING"]
        assert g.call("a", {**HELD, "request_id": "other"})["failed"] == ["REVIEW"]
        assert g.call("a", HELD)["decision"] == "allow"
        assert g.call("a", HELD)["failed"] == ["DUPLICATE"]
        assert len(g.export()["payments"]) == 1


def test_approval_never_overrides_original_paid_amount():
    with closing(Gateway(POLICY)) as g:
        held = g.call("a", request("full", 34_000, "N-340", "card-B"))
        g.approve(held["hash"])
        g.call("a", request("extra", 1, "N-340", "card-B"))
        event = g.call("a", request("full", 34_000, "N-340", "card-B"))
        assert event["failed"] == ["BALANCE"]
        assert g.approve(event["hash"])["failed"] == ["PENDING"]
        assert g.db.execute("SELECT cents FROM refunds").fetchall() == [(1,)]


def test_meta_and_artifact_are_not_mutable_through_exports():
    artifact = compile_policy(TEXT)
    with closing(Gateway(artifact)) as g:
        artifact.clear()
        event = g.call("a", HELD)
        event["failed"].clear()
        g.export()["artifact"].clear()
        assert g.export()["events"][0]["failed"] == ["REVIEW"]
        assert g.export()["artifact"] == POLICY


def test_generated_tests_exercise_normal_and_degenerate_boundaries():
    for free, cap in [("100.00", "500.00"), ("0.01", "0.02"), ("899", "900")]:
        source = (
            TEXT.replace("100.00", free).replace("500.00", cap).replace("5 minutes", "1 second")
        )
        report = verify(compile_policy(source))
        assert len(report["checks"]) == 8
        assert report["replayed"]["split + 0s"]["payments"] == 2
        assert report["replayed"]["split + 1s"]["payments"] == 1
        assert bool(report["unreachable_in_ledger"]) == (cap == "900")
    large = TEXT.replace("500.00", "9999").replace("100.00", "999")
    assert len(verify(compile_policy(large))["unreachable_in_ledger"]) == 2


@pytest.mark.parametrize(
    "field", ["failed", "after_cents", "payments", "events", "head", "baseline", "first_change"]
)
def test_replay_rejects_tampering(field):
    bundle = demo(POLICY)
    if field in ("failed", "after_cents"):
        bundle["events"][1][field] = None
    elif field in ("payments", "events", "baseline"):
        bundle[field].pop()
    else:
        bundle[field] = 1
    with pytest.raises(ValueError):
        audit(bundle)


def test_pinned_head_detects_consistent_truncation():
    with closing(Gateway(POLICY)) as g:
        g.call("agent", request("r", 1000))
        prefix = g.export()
        g.call("agent", HELD)
        assert audit(prefix) == prefix["head"]
        with pytest.raises(ValueError, match="External head"):
            audit(prefix, head=g.export()["head"])
