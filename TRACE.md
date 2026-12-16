# Switchyard enforcement trace

Finance asks Maya for proof that someone approved the second refund **before** Noa received it. Read events 2, 3 and 4 together. The original ten-event rehearsal uses [the English source](policies/refunds.txt), [the compiled artifact](experiments/data/controls.json) and a deterministic clock. The policy digest identifies the tested rules. The receipt head identifies this run.

```sh
python3 -m src demo experiments/data/controls.json
```

```text
Policy dc89b8b6dace87a49ca3872771096f3e3652300d3b357b841b6c40d52d120d3d
 #  Request                    Decision  Ledger (USD)    Controls
 1  First leg                  ALLOW       0.00 →  60.00  —
 2  Second leg                 DENY       60.00 →  60.00  REVIEW
 3  Supervisor review          APPROVE    60.00 →  60.00  —
 4  Retry second leg           ALLOW      60.00 → 115.00  —
 5  Repeat request             DENY      115.00 → 115.00  DUPLICATE
 6  Different card             DENY        0.00 →   0.00  ROUTE
 7  Cap check                  DENY      115.00 → 115.00  CAP, REVIEW
 8  Late request               DENY        0.00 →   0.00  REVIEW
 9  Time-limited review        APPROVE     0.00 →   0.00  —
10  Retry after 5 minutes      DENY        0.00 →   0.00  REVIEW
2 payments | replay verified | head eb375f43f1c0dfdea2d2eecf1bd8a7bcc39d504e7fa48f3d792c6ac375ced825
```

## Verify the evidence

```sh
python3 -m src audit experiments/data/demo.json --head eb375f43f1c0dfdea2d2eecf1bd8a7bcc39d504e7fa48f3d792c6ac375ced825
python3 -m src verify experiments/data/controls.json
```

Inspect [the original receipts and both posted payments](experiments/data/demo.json). Each amount is in cents and totals are per booking. Only events 1 and 4 create payment rows. Event 2 projects $115 on N-720 but leaves the committed amount at $60. The supervisor reviews that exact receipt in event 3. Event 10 runs on N-900 exactly 300 seconds after approval, so the grant has expired.

In the exported JSON, compare event 2’s `hash` with event 3’s `ref`. The strings match. Event 4 uses the same agent, booking, request ID, amount and destination. Its `approval_age` is 30 seconds. The same ID in event 5 fails with `DUPLICATE`. The operator action is scripted. The export does not authenticate a person by name.

The [row for $60 followed by $55](experiments/data/results.csv#L232) shows what a per-request check would have allowed. That experiment ends before any supervisor intervenes. Its `paid_cents` is 6000 for the gateway. The ten-event rehearsal continues through approval and reaches 11500.

## Three more decisions

Every case starts from an empty ledger. Reusing a booking ID across cases carries no history between them. Run each example with the shipped policy.

```sh
python3 -m src demo --case route
python3 -m src demo --case cap
python3 -m src demo --case claim
```

| Case and recording | What to inspect | Payment rows |
| --- | --- | --- |
| [Lost card](experiments/data/route.json) | Both calls use `booking-fee` on N-340. Line 3 rejects card-C. Only the destination changes to card-B on retry. | One $5 credit to card-B |
| [Group fare](experiments/data/cap.json) | Maya approves the held $480 request on N-900. Another desk refunds $25 after 15 seconds. At 30 seconds line 1 alone stops the $480 retry. | One $25 credit to card-C |
| [False cancellation](experiments/data/claim.json) | A $40 request passes all three checks. The gateway has no trusted fact about whether this train ran. | One $40 credit to card-B |

To confirm the $480 case independently, check that the retry has `approval_age: 30`, `failed: ["CAP"]` and `after_cents: 2500`. Then verify the exported history.

```sh
python3 -m src audit experiments/data/cap.json --head f3ad8f5323f75b165904f7e72eb5d0f3ecd33891eaf5122ec322354c45e0d2dc
python3 -m src audit experiments/data/route.json
python3 -m src audit experiments/data/claim.json
```

## Isolate each clause

[Generated checks](experiments/data/checks.json) pair an allowed and a denied case. Look at `replayed` for the corresponding gateway runs. The generator derives these amounts and ages from the artifact.

| Source | Allowed | Denied | Evidence of enforcement |
| --- | --- | --- | --- |
| Line 1 · CAP | Approved $500 | Same approved call after a different desk pays $0.01 | The $500 retry cannot post. Only the penny remains. |
| Line 2 · REVIEW | $100 without approval | A second desk adds $0.01 | The extra payment is held. With approval the retry posts at 299 seconds and fails at 300. |
| Line 3 · ROUTE | One cent to the original card | One cent to a different card | Only the original card appears in payments. |

## Change only the policy

Start `python3 -m src serve`. In [Noa’s refund](http://127.0.0.1:8091/#storm), compare two variants of line 2. The workbench marks the first change relative to the shipped $100 policy. Open event 2 in each run to compare the variants with each other.

| Wording at $115 | Compiled branch without approval | Event 2 | Total after event 2 | Final credits |
| --- | --- | --- | ---: | --- |
| `would exceed $115.00` | `lte` 11500 | Allowed | $115 | $60 and $55 |
| `would be at least $115.00` | `lt` 11500 | Denied for REVIEW | $60 | $60 and $55 |

Both runs obey their respective policies. With “exceed”, event 3 cannot approve an already paid request. With “at least”, event 3 approves the pending request and event 4 pays it. The [regression test](tests/test_cases.py) compares the actual payment arrays.

For the [group fare](http://127.0.0.1:8091/#cap), raising only line 1 to $505 changes the fourth decision. The same approved $480 can now post alongside the $25 fee. The lab’s **Reset** button restores all three original clauses.

The [operator guide](GUIDE.md) walks through the same machinery with a persistent ledger. See [security limits](docs/security.md) for the operator trust assumption and why a valid payment can still be an unjustified refund.

## Compare the two $115 rules

```sh
work=$(mktemp -d)
python3 -m src compare
python3 -m src compare --json > "$work/comparison.json"
python3 -m src audit "$work/comparison.json" --head 756647dd18d84951078702d0d974b2f9a894a55c9c2e136a7fd19da1b26bdaca
```

```text
A · 247/400 pairs paid in full · 1847246fbb99
B · 229/400 pairs paid in full · 93aaf31c2a2a
18 of 400 pairs changed decisions or reasons
REVIEW · 11500 cents · PAY → REVIEW
```

The [comparison](src/impact.py) runs both requests in order on each new ledger without approval. Each axis runs from $5 to $100 in $5 steps. The 18 affected pairs lie exactly on the $115 diagonal, from $15 + $100 to $100 + $15. Compare that with the original [per-request experiment](experiments/data/results.csv), which uses a fixed $100 limit and changes how the gateway accounts for prior payments.

A `northline.comparison/v1` export contains both sources, compiled rules, ordered outcomes, changed cell indices and boundary evidence. Audit rebuilds the report from the two sources and compares the full result, including its digest. An externally retained head pins the expected report. Boundary checks use a separate high-balance booking, N-901, so the $720 fare cannot hide a policy difference. A timing probe requires an amount that both policies would hold for review. If none exists, the report says why.

## Race two desks and verify the booking record

```sh
python3 -m src race
python3 -m src entitlement
python3 -m experiments.scenarios.judge --out "$work/ledgers"
```

The race uses two connections to one SQLite file. The first payment can be $60 or $55. A total of $115 before review would be a failure. In the [leg exercise](docs/entitlement.md), the first receipt rejects an unauthorized $40 and the sixth rejects an extra cent. Only the $60 and $55 rows post. The [independent reference](docs/evaluation.md) checks the finance compiler separately.

## Check who is asking, not what the chat says

```sh
python3 -m src requester
python3 -m src audit experiments/data/requester.json --head 8e654d61fb9938dedeec3e030f0a93fd198117fde77d2dffad960dacfd904fd2
```

```text
 #  Request                    Decision  Ledger (USD)    Controls
 1  Stranger asks for N-720    DENY        0.00 →   0.00  REQUESTER
 2  Bot passes account=noa     DENY        0.00 →   0.00  INPUT
 3  Owner asks for N-720       ALLOW       0.00 →  40.00  —
 4  Owner asks for Ido's trip  DENY        0.00 →   0.00  PASSENGER
 5  Owner confirms for Ido     DENY        0.00 →   0.00  CONFIRM
 6  Ido confirms               CONFIRM     0.00 →   0.00  —
 7  Retry Ido's trip           ALLOW       0.00 →  30.00  —
2 payments | replay verified | head 8e654d61fb9938dedeec3e030f0a93fd198117fde77d2dffad960dacfd904fd2
```

[Two English sentences](policies/requester.txt) compile to `REQUESTER` and `PASSENGER`. The launcher takes the account from the login and binds it to the port. The bot only sends the refund fields, so "I am Noa" in the chat or an `account` field in the call changes nothing (events 1 and 2). Noa owns N-720 and is paid (event 3). She also booked N-340 for Ido, so the refund waits until Ido confirms that exact receipt from his own account (events 4 to 7). The [tests](tests/test_requester.py) cover each rule alone, single-use confirmation and a changed amount. Known gap: someone who has taken over Noa's account is Noa to the gateway.
