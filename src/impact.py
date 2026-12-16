"""Compare two complete refund policies on fresh ledgers, without activating either."""

from contextlib import closing
from functools import lru_cache
from itertools import product

from .demo import request
from .gateway import Gateway, replay_export
from .io_utils import canonical, digest
from .policy import compile_policy, limits

GRID = range(500, 10001, 500)
EXAMPLES = ("exceed $115.00", "be at least $115.00")


def compile_pair(before: str, after: str) -> tuple[dict, dict]:
    def compile_side(side, text):
        try:
            return compile_policy(text)
        except ValueError as error:
            raise ValueError(f"Policy {side} · {error}") from error

    return compile_side("A", before), compile_side("B", after)


def ordered_pair(artifact: dict, first: int, second: int) -> dict:
    """Two different agents, no supervisor, one $720 booking. Return actual payment rows."""
    if any(type(x) is not int or not 1 <= x <= 72000 for x in (first, second)):
        raise ValueError("Each leg must be between 1 and 72000 cents.")
    with closing(Gateway(artifact, clock=lambda: 0)) as gateway:
        gateway.port("west").call(request("leg-1", first))
        gateway.port("east").call(request("leg-2", second))
        return gateway.export()


def pair_evidence(before: str, after: str, first: int, second: int) -> list[dict]:
    bundles = [ordered_pair(p, first, second) for p in compile_pair(before, after)]
    for bundle in bundles:
        replay_export(bundle)
    return bundles


@lru_cache(maxsize=8)
def _outcomes(source: str) -> tuple[tuple[str, ...], ...]:
    # Cache only immutable outcomes. A selected pair always gets two new ledgers.
    policy = compile_policy(source)
    return tuple(
        tuple("+".join(e["failed"]) or "PAY" for e in ordered_pair(policy, a, b)["events"])
        for a, b in product(GRID, repeat=2)
    )


def _probe(artifact: dict, amount: int, age: int | None) -> dict:
    # An explicitly separate high-balance fixture keeps even large custom limits observable.
    now = 0
    call = request("probe", amount, "N-901")
    with closing(
        Gateway(artifact, clock=lambda: now, orders={"N-901": (99_999_999, "card-A")})
    ) as gateway:
        held = gateway.port("west").call(call)
        if age is not None and held["failed"] == ["REVIEW"]:
            gateway.approve(held["hash"])
            now += age
            gateway.port("west").call(call)
        bundle = gateway.export()
    replay_export(bundle)
    return bundle


def _boundaries(policies: tuple[dict, dict]) -> list[dict]:
    """First differing cent or second. A timing comparison needs a common reviewable amount."""
    caps, free, ttl = zip(*(limits(p) for p in policies))
    probes = []

    def show(rule, amount, age):
        probes.append(
            {
                "rule": rule,
                "cents": amount,
                "age": age,
                "evidence": [_probe(p, amount, age) for p in policies],
            }
        )

    if min(free) != max(free):
        show("REVIEW", min(free) + 1, None)
    if min(caps) != max(caps):
        show("CAP", min(caps) + 1, 0)
    if min(ttl) != max(ttl):
        if max(free) < min(caps):
            show("EXPIRY", max(free) + 1, min(ttl))
        else:
            probes.append(
                {
                    "rule": "EXPIRY",
                    "evidence": [],
                    "reason": "No amount requires review and fits under the cap in both versions.",
                }
            )
    return probes


def compare(before: str, after: str) -> dict:
    policies = compile_pair(before, after)
    left, right = _outcomes(before), _outcomes(after)
    changed = [i for i, pair in enumerate(zip(left, right)) if pair[0] != pair[1]]
    report = {
        "schema": "northline.comparison/v1",
        "grid": list(GRID),
        "policies": list(policies),
        "outcomes": [left, right],
        "changed": changed,
        "same_limits": limits(policies[0]) == limits(policies[1]),
        "probes": _boundaries(policies),
    }

    return {**report, "head": digest(report)}


def audit_comparison(report: dict, head: str | None = None) -> str:
    """Rebuild the report from its two source texts. Trust no embedded totals or hashes."""
    try:
        first, second = report["policies"]
        rebuilt = compare(first["source"], second["source"])
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("Invalid comparison sources") from error
    if canonical(rebuilt) != canonical(report):
        raise ValueError("Comparison and replay disagree")
    if head is not None and head != rebuilt["head"]:
        raise ValueError("External head mismatch")
    return rebuilt["head"]
