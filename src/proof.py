"""Optional checks on the three guards, after the gateway has resolved approvals.

Z3 compares the IR with a specification over normalized policy limits. Concrete
witnesses also exercise Python. Neither check proves the parser or the ledger.
"""

import z3

from .policy import evaluate, limits, load_artifact


def _translate(node: dict, fields: dict) -> z3.BoolRef:
    """A second, symbolic interpreter for the emitted instructions."""
    op = node["op"]
    if op == "or":
        return z3.Or(*(_translate(child, fields) for child in node["args"]))
    x = fields[node["field"]]
    if op == "fresh":
        return z3.And(x >= 0, x < node["ttl_seconds"])
    if op == "eq":
        return x == node["value"]
    if op == "lt":
        return x < node["value"]
    if op == "lte":
        return x <= node["value"]
    raise ValueError(f"Unknown proof instruction {op}")


def witnesses(artifact: dict) -> dict:
    artifact = load_artifact(artifact)
    cap, review, ttl = limits(artifact)
    total, age = z3.Ints("total age")
    original = z3.Bool("original")

    def guards(cents, route, seconds):
        # A missing approval uses -1, which, like a future approval, is never fresh.
        fields = {"projected_cents": cents, "original": route, "approval_age": seconds}
        return {rule["id"]: _translate(rule["predicate"], fields) for rule in artifact["controls"]}

    spec = {
        "CAP": total <= cap,
        "REVIEW": z3.Implies(total > review, z3.And(age >= 0, age < ttl)),
        "ROUTE": original,
    }
    symbolic = guards(total, original, age)
    difference = z3.Solver()
    difference.add(total > 0, z3.Or(*(spec[k] != symbolic[k] for k in spec)))
    if difference.check() != z3.unsat:
        raise ValueError("Could not establish IR agreement with normalized limits")

    def check(cents: int, route: bool, seconds: int | None, failures: list[str]):
        args = {"projected_cents": cents, "original": route, "approval_age": seconds}
        actual = evaluate(artifact, **args)
        if actual != failures:
            raise ValueError(f"Evaluator failed for {args}: {actual} != {failures}")
        return {**args, "failed": actual}

    def concrete(model: z3.ModelRef, values: tuple, failed: list[str]) -> dict:
        cents, route, seconds = (model.eval(v).as_long() if z3.is_int(v) else v for v in values)
        return check(cents, route, None if seconds == -1 else seconds, failed)

    # Seek adjacent inputs across each decision boundary. Every other guard
    # must hold on both sides. A one-second change also isolates expiration.
    pairs = {}
    for name, clause, before, after in [
        ("cap", "CAP", (total, True, 0), (total + 1, True, 0)),
        ("threshold", "REVIEW", (total, True, -1), (total + 1, True, -1)),
        ("expiry", "REVIEW", (review + 1, True, age), (review + 1, True, age + 1)),
        ("route", "ROUTE", (review, True, -1), (review, False, -1)),
    ]:
        search = z3.Solver()
        search.add(before[0] > 0, *guards(*before).values())
        for key, condition in guards(*after).items():
            search.add(condition == (key != clause))
        if search.check() != z3.sat:
            raise ValueError(f"No isolating witness for {name}")
        model = search.model()

        pairs[name] = {
            "allow": concrete(model, before, []),
            "deny": concrete(model, after, [clause]),
        }

    # Smallest cumulative violation that a per-request check would overlook.
    # Break ties by minimizing the larger of the two component refunds.
    first, second = z3.Ints("first second")
    split = z3.Optimize()
    split.add(first > 0, first <= second, second <= review)
    split.add(first + second > review, first + second <= cap)
    split.minimize(first + second)
    split.minimize(second)
    if split.check() != z3.sat:
        raise ValueError("No split-refund witness")
    a, b = (split.model()[part].as_long() for part in (first, second))
    return {
        "digest": artifact["digest"],
        "ir_vs_normalized_limits_counterexample": "unsat",
        "pairs": pairs,
        "split": {
            "individually": [check(n, True, None, []) for n in (a, b)],
            "cumulative": check(a + b, True, None, ["REVIEW"]),
        },
    }
