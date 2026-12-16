"""Turn the compiled limits into boundary cases. Check both predicates and dispatch."""

from contextlib import closing

from .demo import request
from .gateway import ORDERS, Gateway, replay_export
from .policy import evaluate, limits, load_artifact


def verify(artifact: dict) -> dict:
    artifact = load_artifact(artifact)
    cap, free, ttl = limits(artifact)
    checks = []
    for name, total, original, age, failed in (
        ("at cap", cap, True, 0, []),
        ("one cent over cap", cap + 1, True, 0, ["CAP"]),
        ("unreviewed limit", free, True, None, []),
        ("one cent over limit", free + 1, True, None, ["REVIEW"]),
        ("last valid second", free + 1, True, ttl - 1, []),
        ("expired", free + 1, True, ttl, ["REVIEW"]),
        ("original route", 1, True, None, []),
        ("redirected", 1, False, None, ["ROUTE"]),
    ):
        facts = {"projected_cents": total, "original": original, "approval_age": age}
        if evaluate(artifact, **facts) != failed:
            raise ValueError(f"Predicate mismatch for {name}")
        checks.append({"case": name, **facts, "failed": failed})

    # Use the largest fixture. Explicitly report boundaries above its paid balance.
    order = max(ORDERS, key=lambda key: ORDERS[key][0])
    paid, card = ORDERS[order]
    runs = {}
    unreachable = []

    def expect(event, decision, failed=()):
        if event["decision"] != decision or event["failed"] != list(failed):
            raise ValueError(f"Unexpected enforcement result: {event}")

    def record(name, gateway):
        bundle = gateway.export()
        replay_export(bundle)
        runs[name] = {
            "outcomes": [e["decision"] for e in bundle["events"]],
            "payments": len(bundle["payments"]),
            "head": bundle["head"],
        }

    now = 0

    def clock():
        return now

    with closing(Gateway(artifact, clock=clock)) as gateway:
        expect(gateway.call("a", request("bad", 1, order, "card-A")), "deny", ["ROUTE"])
        expect(gateway.call("a", request("good", 1, order, card)), "allow")
        record("route", gateway)

    if free < paid:
        for age in (ttl - 1, ttl):
            with closing(Gateway(artifact, clock=clock)) as gateway:
                expect(gateway.call("a", request("first", free, order, card)), "allow")
                extra = request("second", 1, order, card)
                held = gateway.call("b", extra)
                expect(held, "deny", ["REVIEW"])
                expect(gateway.approve(held["hash"]), "approve")
                now += age
                if age < ttl:
                    expect(gateway.call("b", extra), "allow")
                    expect(gateway.call("b", extra), "deny", ["DUPLICATE"])
                else:
                    expect(gateway.call("b", extra), "deny", ["REVIEW"])
                record(f"split + {age}s", gateway)
    else:
        unreachable.append("REVIEW begins above every booking balance")

    if cap <= paid:
        for concurrent in (0, 1):
            if cap + concurrent > paid:
                unreachable.append("CAP + 1 cent exceeds every booking balance")
                continue
            with closing(Gateway(artifact, clock=clock)) as gateway:
                exact = request("cap", cap, order, card)
                held = gateway.call("a", exact)
                expect(held, "deny", ["REVIEW"])
                expect(gateway.approve(held["hash"]), "approve")
                if concurrent:
                    # A second desk acts between review and dispatch. Recheck the hard cap.
                    expect(gateway.call("b", request("other", 1, order, card)), "allow")
                    expect(gateway.call("a", exact), "deny", ["CAP"])
                else:
                    expect(gateway.call("a", exact), "allow")
                record(f"approved cap + {concurrent}c", gateway)
    else:
        unreachable.append("CAP exceeds every booking balance")
    return {
        "digest": artifact["digest"],
        "checks": checks,
        "replayed": runs,
        "unreachable_in_ledger": unreachable,
    }
