# Security boundary and residual risk

## What the agent controls

An untrusted support agent can request a tool and supply arbitrary JSON, repeat requests or race another desk. The trusted launcher fixes the `call` command, database, policy and identity. Only stdin crosses this boundary. The supervisor owns the separate `approve` command. Neither a human-approval field nor a clock value is a valid argument to the tool.

The gateway owns the clock, the order register and the only payment write path. A row in `refunds` is the entire synthetic side effect. The browser has no route to the persistent ledger. The case files replay scripted actions. The [review exercise](../src/rehearsal.py) accepts only specific steps, receipt references and retry ages. It rebuilds a disposable ledger for each step. The race uses two connections to one temporary database file. Other exercises run in memory. Never give a model the operator's shell or database file.

The [HTTP server](../src/server.py) accepts up to two simultaneous exercises and limits JSON requests to 64 KiB. No endpoint can approve a request on a caller-selected database. Comparison results for up to eight policy texts can remain in the process cache until eviction or shutdown. The map caches immutable outcome labels keyed by the input text. Selecting a pair runs fresh ledgers. Use synthetic inputs and keep the workbench on loopback.

## Default finance policy

| Case | Enforcement | Test |
| --- | --- | --- |
| Unknown tool, order, extra fields, noninteger cents, duplicate JSON keys | Deny the whole request. Invalid inputs produce a redacted receipt. | [Gateway](../tests/test_gateway.py), [stdin](../tests/test_interfaces.py) |
| Changed English or hand-edited IR | Recompile the source and compare every field and type. A ledger pins the full policy and booking register through the initial chain hash. | [Compiler](../tests/test_policy.py), [storage](../tests/test_storage.py) |
| Two agents split a large request | `BEGIN IMMEDIATE` serializes the check and write. The sum includes every committed payment for that booking. | [Concurrent writers](../tests/test_storage.py), [ordered pairs](../tests/test_experiment.py) |
| Approval copied to a different request | Approval is available only on a sole REVIEW failure. Bind the latest held receipt to agent, request ID, booking, amount and destination. Any change invalidates its use. | [Binding](../tests/test_gateway.py) |
| Replay, delay or clock rewind | The paid request ID is unique across the ledger. An approval expires at its TTL. Backwards time aborts the operation. | [Restart](../tests/test_storage.py), [boundary checks](../experiments/data/checks.json) |
| Intervening payment after review | Recheck all predicates and paid balance at dispatch. Approval can satisfy only REVIEW. | [Cap plus one cent](../src/verify.py) |
| Write omitted or aborted | Require one row each for payment, receipt and head update on allow. An exception rolls back the transaction. Denied calls write a receipt and head only. | [Failure injection](../tests/test_storage.py) |

## Evidence and its limits

A receipt records the policy digest, trusted time, normalized request, prior and resulting totals, failed rule IDs and previous hash. The first hash commits to the policy and the synthetic register. The CLI can replay the whole export in fresh SQLite and compare receipts and payments. Reopening the database also reconciles the two tables. The operator can pass an independently retained `--head` to detect a consistent but shorter history.

Hashes provide consistency checks. Someone who can replace the approved source, database and retained head can manufacture another consistent history. Production would require independently protected checkpoints, authenticated approvers and a protected policy distribution channel.

The compiler supports [controlled English](language.md). Finance must still check that the wording captures its intent. Z3 checks symbolic predicates against normalized limits and runs concrete witnesses against the interpreter. It gives no guarantee about arbitrary prose, SQLite, identity or the whole program.

Persistent ledgers reconstruct history on every operation. A private in-memory ledger can reuse its last committed state if the SQLite change count and both schema versions still match. Failed writes discard the working state. Export always reads and reconciles the full ledger. The tests cover [rollback, table replacement and concurrent connections](../tests/test_storage.py).

## Optional railway checks

- The [leg policy](entitlement.md) checks the remaining amount per booking and leg inside the same transaction as the payment. Its fixed allowance snapshot comes from the launcher. An incorrect allowance or an agent selecting a different eligible leg can still lead to an unjustified payment.
- The launcher owns the [booking and trip registers](../src/registers.py), desk identity, clock, gate feed and any confirmation metadata. `gateway.port(desk).call(raw)` accepts a refund request only. Python code with direct access to the gateway is trusted. A bound method provides no isolation against arbitrary code running in the same process.
- A foreign desk gets `OWNER` with zeroed totals. Recorded boarding returns `ELIGIBLE`. Missing trip data in an enabled register blocks the refund without accusing the desk of a boarded trip. These fixtures cannot establish every possible reason a passenger might qualify.
- The [requester policy](../policies/requester.txt) takes identity only from the signed-in session that the launcher binds to `gateway.port(account)`. A tool call that names an account, passenger or agent fails `INPUT`, so nothing a chat bot writes can change who is asking. A stranger gets `REQUESTER` with zeroed totals. A refund for someone else's trip waits for `PASSENGER` until the passenger's own session confirms that exact receipt with `gateway.confirm`. Known gap: an attacker who takes over the owner's account is the owner here. Step-up checks for sensitive actions (new device, changed card or email) are not built.
- The [ticket policy](language.md#optional-ticket-policy) treats each booking as one ticket. A validity lookup alone cannot reserve boarding. A connected gate must wait for `scan` to commit a `record` decision before opening. A delayed scan can flag an earlier refund for investigation. It cannot reverse a payment.
- Only the [fleet experiment](../sim/README.md#fleet-scoring) uses the risk model. A score can add passenger verification or human review. A lower score alone cannot release the same held request. A fresh bound approval can clear REVIEW or RISK. The independent ticket consent requirement still applies. The experiment uses a fresh detector per private in-memory ledger and updates counters only after commit.

The initial hash binds enabled registers, ticket rules, schedules and whether scoring is enabled. Audit verifies how the recorded score, confirmation and scans affected each decision. It cannot establish that the input feeds were honest or independently recompute the score from device history. Desk assignments are fixed for a ledger's lifetime.

An agent can still request unjustified refunds inside the limits, exhaust review capacity or reuse a pending request ID to delay processing. Repeated review holds replace the pending receipt, so a reviewer must use the latest hash. Production would require trusted external identities and status feeds, rate limits, retention controls and idempotent delivery to a real processor. Use synthetic aliases only. A valid request ID appears in receipts.
