# Railway refund simulations

Run from the repository root with Python 3.11 or newer. These experiments use scripted desks, synthetic bookings and SQLite. They need no network, model service or external account. Each command prints a report and writes local results under `runs/`.

| Command | Question | Reports |
| --- | --- | --- |
| `python3 -m sim` | Which payments violate the finance rules, and which fall outside their scope? | `summary.md`, `gaps.md`, `attacks.jsonl`, `gaps.jsonl` |
| `python3 -m sim.scanlag` | What happens while a boarding scan is in transit? | `scanlag.md` |
| `python3 -m sim.round3` | Can a risk score reduce unsolicited payouts, and how many extra checks does it create? | `detector.md`, `round3.jsonl` |

## Finance rules and booking permissions

The [ledger judge](judge.py) checks payment and approval rows in commit order. It found violations in **15 of 21** scripted scenarios on the deliberately weak comparison target and **0 of 21** on the existing gateway. These tests exercise the original rules. The [comparison target](baseline.py) accepts reusable approvals and any known card. The [400-pair experiment](../experiments/scenarios/run_bench.py) isolates a different question by changing only which total the rules see.

A ledger cannot reveal that a permissive parser coerced an input before writing it. The [tests](../tests/test_attack_sim.py) also check actual payouts. Concurrent write order can change the comparison target's dollar total. Use `python3 -m sim --save-regressions` to save violating transcripts in `runs/regressions/` and `--out PATH` to choose a different output directory.

The second report compares three configurations. In `today` the scripts can choose their identity. In `owner` the launcher binds each desk and the gateway checks its assignments. In `full` the gateway also checks recorded boarding and the simulated operator refuses reviews after two flags. The [CLI](../GUIDE.md#check-desk-assignments-and-trip-status) uses a launcher-controlled identity in both modes.

- Across three fresh ledgers, payments on another desk's bookings fell from $1,200 to $0 with bound identities and assignments.
- In the separate boarded-trip case, the assigned desk could refund $280 before trip checks and $0 after.
- A desk can still request unwarranted refunds on its own unscanned bookings. The [business checks](harm.py) report hypothetical budget and review-volume concerns separately. The simulated operator uses a fixed decision rule. Review volume provides no measurement of human fatigue.

The test fixtures map each booking to one train. A cap computed by summing all unscanned fares and counting their bookings adds no independent restriction here. Each boarded booking is already excluded, and each remaining booking is bounded by its own fare.

## Boarding and delayed scans

[The simulation](scanlag.py) compares the same 160 bookings across five configurations. Scans can lag up to 25 minutes. The fixture declares them final 30 minutes after departure. The [three ticket rules](../docs/language.md#optional-ticket-policy) are enabled one at a time.

| Outcome in a separate 20-person group | Scans only | Three ticket rules | Three rules and connected gate |
| --- | ---: | ---: | ---: |
| Refunded before boarding and still travelled | $1,429 | $0 | $0 |
| Boarded and refunded after departure | $1,106 | $0 | $0 |
| Boarded and refunded before departure | $1,194 | $1,194 | $0 |
| Desk refunded without passenger consent | $1,326 | $0 | $0 |

Voiding tickets alone stranded 20 passengers when their desk requested an unwanted refund. Requiring confirmation reduced this to zero. With all three rules, all 60 legitimate refunds were paid. Of those, 25 waited an average of 4.4 minutes. The connected gate records admission in the same ledger before it opens. This assumes a working connection. The experiment does not model outages.

## Fleet scoring

The [detector](../src/detector.py) combines recent desk activity, shared devices and networks, previous flags and expected demand per train. It can request passenger confirmation or hold a payment for human review. The finance, ownership and eligibility rules remain in force. [Replay](../docs/security.md#optional-railway-checks) verifies the effect of the stored verdict.

The [fitted weights](weights.json) come from 2,311 synthetic requests on seed 1. In each of 14 scenarios per evaluation seed, the [runner](round3.py) checks that both runs start with the same requests and compares the committed payments. Unsolicited payouts are payments initiated without a simulated passenger asking. They may satisfy every written finance rule.

| Evaluation seed | Unsolicited payout without scoring | With scoring | Human reviews off → on | Passenger requests with extra checks |
| --- | ---: | ---: | ---: | ---: |
| 2 | $8,543.56 | $6,129.39 | 509 → 526 | 13 / 1,734 |
| 3 | $5,959.99 | $4,789.30 | 233 → 234 | 10 / 1,308 |
| 4 | $6,985.37 | $5,541.36 | 150 → 168 | 13 / 962 |
| 5 | $6,656.70 | $4,361.54 | 249 → 273 | 17 / 1,398 |
| 6 | $9,112.01 | $5,528.68 | 399 → 434 | 51 / 1,458 |
| 7 | $6,366.06 | $3,674.29 | 244 → 269 | 23 / 1,168 |
| **Total** | **$43,623.69** | **$30,024.56** | **1,784 → 1,904** | **127 / 8,028** |

Across 84 comparisons, unsolicited payouts fell 31.2% and reviews rose 6.7%. Payouts fell in 35 comparisons and stayed the same in 49. Every passenger request paid without scoring was also paid with it. Some scenarios showed no reduction, including slow requests and rotating devices on seed 2. Passenger traffic repeats within a seed. Training and evaluation use the same simulator, which assumes perfect confirmation and callbacks. These figures cannot predict real savings or staffing.

To refit and reproduce the table, use Python 3.12 from the project root. The fitting command writes a separate file under `runs/` and keeps the bundled model intact.

```sh
python3 -m sim.fit
for seed in 2 3 4 5 6 7; do
  python3 -m sim.round3 --weights runs/weights.json --seed "$seed" --out "runs/seed-$seed"
done
```
