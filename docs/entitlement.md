# Who is owed a refund?

The three finance checks can approve a small payment even when a train ran. The optional [leg policy](../policies/entitlement.txt) adds a different question. How much did the booking service authorize for this leg?

## Replay the same claim

With the workbench running, compare [the original claim](http://127.0.0.1:8091/#claim) with [the eligibility check](http://127.0.0.1:8091/#entitlement). To inspect the same evidence in a terminal, run the following commands.

```sh
python3 -m src demo --case claim
python3 -m src entitlement
work=$(mktemp -d)
python3 -m src entitlement --json > "$work/legs.json"
python3 -m src audit "$work/legs.json" --head 4827747f3667eb28c92e889905bc7ed29c690b273f9c05955642b17c9e98631b
```

The first command pays $40 to card-B on N-340. In the second run the west desk makes the same request, now naming the outbound leg. The trusted snapshot authorizes zero cents. Receipt 1 records `ENTITLEMENT` and no payment. An absent booking or leg in the snapshot gives `LEG_UNKNOWN`. The gateway denies both cases. Supervisor approval cannot override either decision.

| Receipt | N-720 under the same policy | Paid so far |
| --- | --- | ---: |
| 2 | The outbound leg has $60 available and receives $60. | $60 |
| 3–4 | The return leg has $55 available. The booking would cross $100, so it still needs review. Approval alone moves nothing. | $60 |
| 5 | The same request retries with a fresh approval. | $115 |
| 6 | A new request ID asks for one more cent on the return. Its remaining entitlement is zero. | $115 |

The audit head above identifies this deterministic run with the shipped policies. In a new deployment keep an independent copy of the trusted head. A different authorization snapshot can generate an internally consistent history of its own.

## Change the policy

> Total refunds for each leg must not exceed 100% of its authorized amount.

The [compiler](../src/entitlement.py) accepts a single line with a whole percentage from 1 to 100. It preserves the line, quote and risk in `entitlement.controls[0]`. The gateway recompiles that source before opening a ledger. It multiplies the authorized amount by the percentage, rounds down to whole cents, then subtracts prior payments on that leg. At 50%, a 101-cent allowance permits 50 cents in total. Try changing the percentage in this isolated example.

```sh
python3 - <<'PY'
from contextlib import closing
from src.demo import SOURCE, request, audit
from src.entitlement import compile_entitlement
from src.gateway import Gateway
from src.policy import compile_policy

finance = compile_policy(SOURCE.read_text(encoding="utf-8"))
rule = compile_entitlement("Total refunds for each leg must not exceed 50% of its authorized amount.")
with closing(Gateway(finance, entitlement=rule, allowances={"N-720": {"outbound": 101}})) as g:
    for key, amount in [("fare", 50), ("extra", 1)]:
        receipt = g.port("west").call(dict(request(key, amount), leg="outbound"))
        print(receipt["remaining_cents"], receipt["decision"], receipt["failed"])
    print(audit(g.export()))
PY
```

## What the evidence covers

- The trusted launcher supplies `allowances[order][leg]` as nonnegative integer cents. The sum of the legs cannot exceed the original fare. The snapshot and compiled policy are bound to the ledger's initial hash. They stay fixed for that ledger.
- The agent supplies a leg identifier. It cannot supply the authorized amount. The gateway records `remaining_cents` immediately before each leg check. Approval binds the exact leg as well as the finance fields. Every retry rechecks both the leg and the booking inside the payment transaction.
- The [tests](../tests/test_entitlement.py) cover concurrent partial refunds, stale approvals, rollback, mismatched scopes and reconciliation against SQLite payment rows. The snapshot is synthetic. An incorrect authorization, a stale source, or an agent choosing another eligible leg can still lead to an unwanted refund. Real deployment would require authoritative updates, identity checks and verification of passenger intent.
