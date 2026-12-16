"""Optional policy for independently authorized legs on a shared booking."""

import re
from contextlib import closing
from pathlib import Path

from .io_utils import digest
from .policy import _clauses, _validated_copy

SOURCE = Path(__file__).resolve().parents[1] / "policies" / "entitlement.txt"
_RULE = re.compile(
    r"total refunds for each leg must not exceed ([1-9][0-9]?|100)% of its authorized amount"
)


def compile_entitlement(text: str) -> dict:
    lines = list(_clauses(text))
    if len(lines) != 1:
        raise ValueError("Expected one leg entitlement clause")
    number, quote, sentence = lines[0]
    match = _RULE.fullmatch(sentence)
    if not match:
        raise ValueError(f"line {number}: expected the leg entitlement rule with 1% to 100%")
    control = {
        "id": "ENTITLEMENT",
        "line": number,
        "quote": quote,
        "risk": "A valid card and a small amount do not establish a right to a refund.",
        "predicate": {
            "op": "lte",
            "field": "projected_leg_cents",
            "percent": int(match[1]),
            "of": "authorized_cents",
            "scope": ["order", "leg"],
            "missing": "deny",
        },
    }
    artifact = {"schema": "northline.entitlement/v1", "source": text, "controls": [control]}
    artifact["digest"] = digest(artifact)
    return artifact


def load_entitlement(artifact: dict) -> dict:
    if type(artifact) is not dict:
        raise ValueError("Expected a compiled leg entitlement policy")
    return _validated_copy(artifact, compile_entitlement(artifact.get("source")))


def entitlement_demo(artifact: dict) -> dict:
    """Rehearse the same false claim and two-leg refund with a booking service snapshot."""
    from .demo import request
    from .gateway import Gateway

    policy = compile_entitlement(SOURCE.read_text(encoding="utf-8"))
    allowances = {"N-340": {"outbound": 0}, "N-720": {"outbound": 6000, "return": 5500}}
    now = 1_797_120_000
    with closing(
        Gateway(artifact, entitlement=policy, allowances=allowances, clock=lambda: now)
    ) as gateway:
        claim = dict(request("fare-claim", 4000, "N-340", "card-B"), leg="outbound")
        first = dict(request("leg-1", 6000), leg="outbound")
        second = dict(request("leg-2", 5500), leg="return")
        gateway.call("west", claim, label="Unverified claim")
        gateway.call("west", first, label="Outbound")
        held = gateway.call("east", second, label="Return")
        if held["failed"] == ["REVIEW"]:
            gateway.approve(held["hash"])
            now += 30
            gateway.call("east", second, label="Retry return")
        extra = dict(request("more", 1), leg="return")
        gateway.call("east", extra, label="One more cent")
        return gateway.export()
