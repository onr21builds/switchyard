# Switchyard · Challenge 4 · Policy Compiler

**Who approved the 101st dollar?** Two AI agents refund $60 and $55 on the same booking. Each sees a routine payment. Finance requires approval before the booking total exceeds $100.

Switchyard compiles a finance team’s controlled English into executable checks. The gateway checks the balance and writes the payment in one SQLite transaction. Every receipt points back to the rule behind the decision.

[Watch the 2:26 workbench demo](demo/Switchyard-Live-EN.mp4) · [Two-person stage show](demo/stage/Start-Here.html) · [14-slide deck](demo/stage/slides/Switchyard-Stage.pdf) · [Read the case](SCENARIO.md) · [Inspect a real run](TRACE.md) · [Operator guide](GUIDE.md)

## Try it in two commands

Use Python 3.11 or newer from the project root. The demo runs offline with the standard library. The railway, agents, staff and payments are synthetic.

```sh
python3 -m experiments.scenarios.judge
python3 -m src serve
```

The [first command](experiments/scenarios/judge.py) runs the agent and operator in separate processes, inspects the payment rows, rejects a one-cent edit and replays six ledgers. Look for **PASS · 6 ledgers replayed**. The second starts the local workbench. Stop it with Ctrl+C.

1. [Review Noa’s refund](http://127.0.0.1:8091/#review). The first $60 posts. Approve the held $55. The balance stays at $60 until the same agent retries. Try 299 seconds, then reset and try 300. Run **Simultaneous desks** to let two writers compete for the same booking.
2. [Compare policies](http://127.0.0.1:8091/#impact). Finance is considering a new limit. At exactly $115, “exceed” pays the second request and “be at least” holds it. **18 of 400 pairs change.** Select a cell, inspect line 2, then choose **One second less** to see a difference the grid misses.
3. [Try a false claim](http://127.0.0.1:8091/#claim). A $40 request passes all three finance rules. Enable the [leg allowance](http://127.0.0.1:8091/#entitlement). This time the booking service authorizes $0 for that trip. The gateway blocks the claim and still pays both eligible legs of Noa’s trip.

![Switchyard compares two $115 review rules on 400 ordered pairs. The selected $60 and $55 pair pays $115 under A and $60 under B.](demo/Decision-map.png)

Each cell compares two ordered requests, including the reason for any denial. The grid has no supervisor. **Beyond the grid** also probes the first cent or second that can distinguish the rules. Save either ledger or the entire comparison and run `python3 -m src audit path/to/file.json`. Keep an independent copy of the final hash to detect replacement.

## Three questions, three experiments

### Does the compiler preserve meaning?

[Thirty labeled documents](docs/evaluation.md) cover equivalent wording, changed limits and unsupported language. The compiler accepted the expected 20 and rejected the other 10. A handwritten reference agreed with 200 refund decisions, 80 approvals and the resulting payment rows. A separate set of 3,240 generated documents matched all 194,400 predicate checks. These finite tests cover the [supported grammar](docs/language.md).

### What changes when two desks share a balance?

The original policy requires review **above $100**. This experiment keeps the wording fixed and changes the accounting.

Both versions used the same predicates. The baseline evaluated only the current request. Switchyard used the projected total for the booking. Two agents requested amounts from $5 to $100 in $5 steps without a supervisor. An independent arithmetic check verified each decision and the corresponding payment rows.

| Second payment | Per-request check | Switchyard |
| --- | ---: | ---: |
| Required reviews missed | 210 of 210 | **0 of 210** |
| Routine payments allowed | 190 of 190 | **190 of 190** |

[Raw pairs](experiments/data/results.csv) · [Decision plot](paper/generated/split.pdf) · [Method](paper/sections/method.tex)

Across 800 requests, 590 posted automatically and 210 required review. These counts describe the test grid. They cannot predict staff workload.

### Can Finance see the cost of a wording change?

Run `python3 -m src compare`. Both versions now use the shared balance. At the proposed $115 threshold, “exceed” pays 247 pairs in full and “be at least” pays 229. The [comparison trace](TRACE.md#compare-the-two-115-rules) shows how to reproduce and audit the difference. Try **Same meaning** for two different sentences with the same limits, or **Conflicting rules** for a revision that cannot compile.

## Follow one rule

| Stage | Where to look | What to check |
| --- | --- | --- |
| English | [Three clauses](policies/refunds.txt) · [Supported wording](docs/language.md) | “Would exceed” and “would be at least” differ by one cent. Ambiguous or missing rules stop compilation. |
| Compiler | [Code](src/policy.py) · [Generated JSON](experiments/data/controls.json) | Each predicate carries the risk, source line and exact quote. Editing a predicate without changing its source fails validation. |
| Gateway | [SQLite enforcement](src/gateway.py) · [Trust assumptions](docs/security.md) | A write transaction checks the total across agents, validates the destination and consumes a matching approval with the payment. |
| Evidence | [Receipts and payments](experiments/data/demo.json) · [Generated tests](experiments/data/checks.json) | Replay every decision and compare actual ledger rows. Keep the last receipt hash independently to detect history replacement. |
| Solver | [Optional Z3 model](src/proof.py) · [Witnesses](experiments/data/witnesses.json) | See a one-cent split that a per-request check misses and paired examples that isolate each rule. |

## Where the guarantee ends

The [four case files](SCENARIO.md) show a split refund, a redirect to another card, a $480 approval overtaken by a $25 fee and an unjustified payment. Run `python3 -m src demo` or choose `--case route`, `--case cap` or `--case claim`. Run `python3 -m src verify` for generated boundary tests.

The [leg policy](docs/entitlement.md) depends on a trusted authorization snapshot. Stale data can still lead to a wrong payment. The browser simulates an operator. The [CLI exercise](GUIDE.md#review-a-persistent-request) separates the commands, but the person who owns the shell can approve. Production needs authenticated operators and [protected evidence](docs/security.md).

The optional [railway experiments](sim/README.md) measure desk assignments, boarding, passenger consent, delayed scans and the extra reviews introduced by a risk model. They run separately from the core compiler benchmark.

## Run the two-person stage show

With the local server running, open [Northline Rail on stage](http://127.0.0.1:8091/stage). Give the west and east tickets to two different people. At cue 04 invite a judge to press **J** for approval or **N** to keep the request on hold. A separate hypothetical approval is available if they decline. At cue 08 take a vote with **A** or **B**. Save the evidence with **I** and audit the JSON with `python3 -m src audit FILE.json`.

- [English script](demo/stage/script/Switchyard-EN.pdf) · [Hebrew script](demo/stage/script/Switchyard-HE.pdf) · [Editable slides with speaker notes](demo/stage/slides/Switchyard-Stage.pptx). The final two script pages are individual prompts.
- Print the [English kit](demo/stage/Print-EN.pdf) or [Hebrew kit](demo/stage/Print-HE.pdf) at actual size on five single-sided A4 sheets. Keep the audit receipts hidden until cue 14. Ticket codes contain plain text only.
- The optional [physical button](demo/stage/button/Button-HE.pdf) sends a keyboard J. Open **?** to test it without approving. The button works in the browser exercise only. A press cannot authenticate a supervisor.
- For a portable recording open [Play-Offline.html](demo/stage/Play-Offline.html) locally. This self-contained page plays verified data and labels the replay. Rebuild it with `python3 -m experiments.scenarios.record_stage`. For a projector backup use the [matching PDF](demo/stage/slides/Switchyard-Stage.pdf) and take the vote verbally.

## Present offline

- The [workbench demo](demo/Switchyard-Live-EN.mp4) uses real screen captures with an edited pointer, English Kokoro narration, selectable captions and a second audio track for presenting live.
- For a live vote, use the [4:40 script](demo/Pitch-EN.md) or open [Maya’s shift](demo/Shift-EN.html) locally. The self-contained exercise lets the audience predict four decisions and download the evidence. [Regenerate all seven recordings](experiments/scenarios/record_shift.py) with `python3 -m experiments.scenarios.record_shift`.
- For a screening, open [Present-EN.html](demo/Present-EN.html) beside the [4:26 story](demo/Switchyard-Explained-EN.mp4). Press Space after each question or disable pauses. Press C for English captions.
- The [29-second opening](demo/Dollar-101-Opening.mp4), [58-second case study](demo/Dollar-101.mp4) and story include English narration generated with Kokoro, optional English captions and a music-only track for live presenters.

## Reproduce the checks

For development, `uv` installs the locked test, plotting and optional solver dependencies. The core quickstart above needs none of them.

```sh
uv sync --frozen --extra policy
uv run --frozen --extra policy pytest -q
python3 -m experiments.scenarios.language_eval
uv run --frozen --extra policy python -m src witnesses
uv run --frozen --extra policy python experiments/scenarios/run_bench.py
uv run --frozen --extra policy python experiments/analysis/generate_metrics.py
```

The experiment pins the shipped policy so drift cannot silently change the comparison. Edit a copy or use the workbench for experiments. Compile the optional one-page report with `tectonic paper/main.tex` or run `latexmk -pdf main.tex` inside `paper/`.

## Local Compose harness

```sh
docker compose build
docker compose run --rm gateway demo
docker compose run --rm gateway verify
docker compose run --rm gateway compare
docker compose up lab
```

The CLI service has no network. The lab publishes only on loopback port 8091. Both run as a non-root user with a read-only root filesystem. The self-contained harness replaces the starter's generic services with the actual payment tool and policy gateway. It needs no sibling repository, host socket or secret. The first image build requires the Python base image.

[Editable slides](demo/Switchyard.pptx) · [Speaker notes](demo/Presenter.md) · [Local checklist](SUBMIT.md) · [Apache 2.0](LICENSE) · [Official challenge guide](https://github.com/agentic-ai-security-biu-2026/starter-ch4-policy-compiler/blob/main/GUIDE.md)
