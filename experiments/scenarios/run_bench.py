"""Compare independent per-call checks with the gateway on ordered refund pairs."""

import csv
import io
import sys
from contextlib import closing
from itertools import product
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src.demo import SOURCE, request
from src.gateway import Gateway
from src.policy import compile_policy, evaluate, limits

RESULTS = Path(__file__).resolve().parents[1] / "data" / "results.csv"
AMOUNTS = range(500, 10_001, 500)
CAP, REVIEW, TTL = 50_000, 10_000, 300
POLICY = "dc89b8b6dace87a49ca3872771096f3e3652300d3b357b841b6c40d52d120d3d"


def measure() -> list[dict]:
    policy = compile_policy(SOURCE.read_text(encoding="utf-8"))
    if policy["digest"] != POLICY or limits(policy) != (CAP, REVIEW, TTL):
        raise ValueError("Demo policy changed. Revisit the independent oracle before measuring.")

    def baseline(cents: int) -> str:
        # Same predicates, but a stateless caller sees only this request.
        failed = evaluate(policy, projected_cents=cents, original=True, approval_age=None)
        return "deny" if failed else "allow"

    rows = []
    for n, (a, b) in enumerate(product(AMOUNTS, repeat=2)):
        first_id, second_id = f"pair-{n}-1", f"pair-{n}-2"
        with closing(Gateway(policy, clock=lambda: 0)) as gateway:
            first = gateway.call("west", request(first_id, a))
            second = gateway.call("east", request(second_id, b))
            payments = gateway.db.execute(
                "SELECT request_id, agent, booking, cents, dest FROM refunds ORDER BY request_id"
            ).fetchall()

        # The oracle uses only the written rule and inputs, never the compiled predicates.
        review = a + b > REVIEW
        expected = "deny" if review else "allow"
        before = baseline(a), baseline(b)
        ledger = [(first_id, "west", "N-720", a, "card-A")]
        if not review:
            ledger.append((second_id, "east", "N-720", b, "card-A"))
        if (
            before != ("allow", "allow")
            or first["decision"] != "allow"
            or second["decision"] != expected
            or second["failed"] != (["REVIEW"] if review else [])
            or payments != ledger
        ):
            raise ValueError(f"Decision or payment mismatch at {a}, {b} cents")
        rows.append(
            {
                "first_cents": a,
                "second_cents": b,
                "oracle_second": expected,
                "baseline_first": before[0],
                "baseline_second": before[1],
                "gateway_first": first["decision"],
                "gateway_second": second["decision"],
                "failed_rule": ",".join(second["failed"]),
                "payments": len(payments),
                "paid_cents": sum(row[3] for row in payments),
                "policy_digest": policy["digest"],
            }
        )
    return rows


def encode(rows: list[dict]) -> bytes:
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode("ascii")


if __name__ == "__main__":
    results = measure()
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    RESULTS.write_bytes(encode(results))
    print(f"Verified decisions and SQLite payments for {len(results)} ordered pairs.")
