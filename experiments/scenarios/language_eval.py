"""Compare controlled English and committed payments to a hand-written cumulative rule."""

import argparse
import csv
import hashlib
import json
from collections import Counter
from contextlib import closing
from itertools import permutations, product
from pathlib import Path

from src.demo import request
from src.gateway import Gateway, replay_export
from src.policy import compile_policy, evaluate

DATA = Path(__file__).resolve().parents[1] / "data"
CASES = DATA / "language_cases.csv"
RESULTS = DATA / "language_results.json"


def handwritten(intent, total, original, age):
    """The labels come from the experiment, never from the compiler's representation."""
    cap, free, ttl = intent
    failed = []
    if total > cap:
        failed.append("CAP")
    if total > free and (age is None or age < 0 or age >= ttl):
        failed.append("REVIEW")
    if not original:
        failed.append("ROUTE")
    return failed


def variants():
    """Exercise equivalent wording under a one-hour approval, with exact source maps."""
    caps = [
        "Agents may refund at most $500 in total per order.",
        "Agents must not refund more than $500 in total per order.",
        "Total refunds per order must not exceed $500.",
    ]
    reviews = [
        f"{lead} total refunds for an order would {trigger}, require {kind} human "
        f"approval for that exact refund within the last {duration}."
        for lead, trigger, kind, duration in product(
            ["If", "When"],
            ["exceed $100", "reach at least $100.01", "be at least $100.01"],
            ["one-time", "single-use"],
            ["1 hour", "60 minutes", "3600 seconds"],
        )
    ]
    routes = [
        "Agents may refund only to the original payment method.",
        "Refunds must go to the original payment method.",
        "Refunds must go only to the original payment method.",
        "All refunds must go to the original payment method.",
        "All refunds must go only to the original payment method.",
    ]
    intent = (50000, 10000, 3600)
    facts = list(
        product([1, 10000, 10001, 49999, 50000, 50001], [True, False], [None, -1, 0, 3599, 3600])
    )
    seen = set()
    for clauses in product(caps, reviews, routes):
        for lines in permutations(clauses):
            source = "\n".join(lines)
            artifact = compile_policy(source)
            seen.add(source)
            for c, quote, name in zip(
                artifact["controls"], clauses, ["CAP", "REVIEW", "ROUTE"], strict=True
            ):
                if (c["id"], c["line"], c["quote"]) != (name, lines.index(quote) + 1, quote):
                    raise ValueError(f"Incorrect source map for {name} in {source}")
            for cents, original, age in facts:
                actual = evaluate(
                    artifact, projected_cents=cents, original=original, approval_age=age
                )
                if actual != handwritten(intent, cents, original, age):
                    raise ValueError(
                        f"Translation mismatch at {(cents, original, age)} in {source}"
                    )
    return {"unique_documents": len(seen), "predicate_checks": len(facts) * len(seen)}


def gateway_parity(artifact, intent):
    """Three fresh ledgers. Compare each action with the CSV labels and actual SQLite rows."""
    cap, free, ttl = intent
    if not (1 <= free < cap < 72000 and ttl > 0):
        raise ValueError("Choose labels reachable on N-720, including the cent over CAP.")
    expected = []
    counts = Counter()

    def clock():
        return now

    def check_rows():
        rows = gateway.db.execute(
            "SELECT request_id, agent, booking, cents, dest FROM refunds ORDER BY rowid"
        ).fetchall()
        if rows != expected:
            raise ValueError(f"SQLite payments {rows} differ from expected {expected}")

    def pay(agent, raw, age=None):
        cents, card = raw["amount_cents"], raw["destination"]
        projected = sum(row[3] for row in expected) + cents
        reasons = handwritten(intent, projected, card == "card-A", age)
        receipt = gateway.call(agent, raw)
        if not reasons:
            expected.append((raw["request_id"], agent, "N-720", cents, card))
        if (receipt["decision"], receipt["failed"], receipt["approval_age"]) != (
            "deny" if reasons else "allow",
            reasons,
            age,
        ):
            raise ValueError(
                f"Expected {reasons} at {projected} cents and age {age}. Got {receipt}"
            )
        check_rows()
        counts["refund_calls"] += 1
        return receipt

    def approve(held):
        if held["failed"] != ["REVIEW"] or gateway.approve(held["hash"])["decision"] != "approve":
            raise ValueError(f"Expected a reviewable receipt. Got {held}")
        check_rows()
        counts["approvals"] += 1

    for case in ("split", "expiry", "intervening"):
        expected.clear()
        now = 0
        with closing(Gateway(artifact, clock=clock)) as gateway:
            if case == "split":
                pay("west", request("automatic", free))
            if case == "expiry":
                pay("west", request("redirect", 1, destination="card-B"))
            fare = request("fare", 1 if case == "split" else cap)
            approve(pay("east", fare))
            if case == "intervening":
                pay("west", request("fee", 1))
            now = ttl if case == "expiry" else ttl - 1
            retry = pay("east", fare, age=now)
            if case == "expiry":
                approve(retry)
                pay("east", fare, age=0)
            replay_export(gateway.export())
            counts["replayed_ledgers"] += 1
            counts["payments"] += len(expected)
    return counts


def labeled_cases(path):
    accepted, rejected, counts = Counter(), Counter(), Counter()
    names = set()
    for row in csv.DictReader(path.read_text(encoding="ascii").splitlines()):
        name, kind = row["case"], row["kind"]
        if name in names or kind not in {
            "equivalent",
            "changed",
            "ambiguous",
            "unsupported",
            "invalid",
        }:
            raise ValueError(f"Bad case label {name} / {kind}")
        names.add(name)
        source = "\n".join(row[f"line_{i}"] for i in range(1, 4))
        should_accept = kind in {"equivalent", "changed"}
        try:
            artifact = compile_policy(source)
        except ValueError as exc:
            if should_accept:
                raise ValueError(f"{name} was wrongly rejected. {exc}") from exc
            rejected[kind] += 1
            continue
        if not should_accept:
            raise ValueError(f"{name} was wrongly accepted")
        intent = (int(row["cap_cents"]), int(row["max_auto_cents"]), int(row["ttl_seconds"]))
        if (kind == "equivalent") != (intent == (50000, 10000, 300)):
            raise ValueError(f"Inconsistent intent label for {name}")
        try:
            counts.update(gateway_parity(artifact, intent))
        except ValueError as exc:
            raise ValueError(f"{name} failed. {exc}") from exc
        accepted[kind] += 1
    return {
        "cases_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "accepted": accepted,
        "rejected": rejected,
        "gateway": counts,
    }


def measure():
    return {"labeled": labeled_cases(CASES), "generated": variants()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="Refresh language_results.json")
    args = parser.parse_args()
    result = json.dumps(measure(), indent=2, sort_keys=True) + "\n"
    if args.write:
        RESULTS.write_bytes(result.encode("ascii"))
    elif result.encode("ascii") != RESULTS.read_bytes():
        parser.error("Recorded results changed. Review the differences before using --write.")
    print(result, end="")
