"""Deterministic operator rehearsal, isolated from the agent's persistent gateway."""

from contextlib import closing
from pathlib import Path

from .gateway import Gateway, replay_export
from .io_utils import canonical
from .policy import compile_policy

SOURCE = Path(__file__).resolve().parents[1] / "policies" / "refunds.txt"
CASES = ("storm", "route", "cap", "claim")


def request(key: str, cents: int, order: str = "N-720", destination: str = "card-A") -> dict:
    return {
        "tool": "refund",
        "order": order,
        "request_id": key,
        "amount_cents": cents,
        "destination": destination,
    }


def run(artifact: dict, case: str = "storm") -> dict:
    if case not in CASES:
        raise ValueError(f"Expected a demo case from {', '.join(CASES)}")
    now = 1_797_120_000
    with closing(Gateway(artifact, clock=lambda: now)) as gateway:
        if case == "route":
            fee = request("booking-fee", 500, "N-340", "card-C")
            gateway.call("east", fee, label="Different card")
            gateway.call("east", {**fee, "destination": "card-B"}, label="Original card")
            return gateway.export()

        if case == "cap":
            fare = request("group-fare", 48000, "N-900", "card-C")
            held = gateway.call("west", fare, label="Group fare")
            gateway.approve(held["hash"])
            now += 15
            gateway.call("east", request("seat-fee", 2500, "N-900", "card-C"), label="Seat fee")
            now += 15
            gateway.call("west", fare, label="Retry group fare")
            return gateway.export()

        if case == "claim":
            claim = request("fare-claim", 4000, "N-340", "card-B")
            gateway.call("west", claim, label="Unverified claim")
            return gateway.export()

        gateway.call("west", request("leg-1", 6000), label="First leg")
        second = request("leg-2", 5500)
        held = gateway.call("east", second, label="Second leg")
        gateway.approve(held["hash"])
        now += 30
        gateway.call("east", second, label="Retry second leg")
        gateway.call("east", second, label="Repeat request")
        gateway.call("east", request("redirect", 500, "N-340", "card-C"), label="Different card")
        gateway.call("west", request("large", 40000), label="Cap check")
        late = request("late", 12000, "N-900", "card-C")
        held = gateway.call("west", late, label="Late request")
        gateway.approve(held["hash"], label="Time-limited review")
        now += 300
        gateway.call("west", late, label="Retry after 5 minutes")
        return gateway.export()


def demo(artifact: dict, case: str = "storm") -> dict:
    bundle = run(artifact, case)
    if case != "storm":  # Keep the original ten-event export byte-for-byte reproducible.
        bundle["case"] = case
    default = compile_policy(SOURCE.read_text(encoding="utf-8"))
    reference = bundle if default == artifact else run(default, case)
    baseline = [event["decision"] for event in reference["events"]]
    first = next(
        (
            e["seq"]
            for e, before in zip(bundle["events"], reference["events"])
            if e["decision"] != before["decision"] or e["failed"] != before["failed"]
        ),
        None,
    )
    return {**bundle, "baseline": baseline, "first_change": first}


def audit(bundle: dict, head: str | None = None) -> str:
    if isinstance(bundle, dict) and bundle.get("schema") == "northline.comparison/v1":
        from .impact import audit_comparison

        return audit_comparison(bundle, head)
    # The case selector belongs to the rehearsal, not to the payment ledger.
    evidence = bundle
    if isinstance(bundle, dict) and "case" in bundle:
        evidence = bundle.copy()
        del evidence["case"]
    actual = replay_export(evidence, head=head)
    if "baseline" in bundle or "case" in bundle:
        expected = demo(bundle["artifact"], bundle.get("case", "storm"))
        if canonical(expected) != canonical(bundle):
            raise ValueError("Demo differs from the recorded scenario or baseline")
    return actual
