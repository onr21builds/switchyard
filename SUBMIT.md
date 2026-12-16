# Challenge 4 · Private rehearsal

Switchyard is prepared for a local demonstration. Team registration, invitations, public links and any event release remain outside this build.

## What to show

| Time available | Recommended path |
| --- | --- |
| 30 seconds | Play the [opening](demo/Dollar-101-Opening.mp4) and ask who should approve the 101st dollar. |
| 2 minutes 26 seconds | Play the [workbench recording](demo/Switchyard-Live-EN.mp4) for the live decisions, comparison and evidence. |
| Two speakers · 4 minutes 40 seconds | Open the [14-cue stage show](demo/stage/Start-Here.html) locally. Use the [scripts](demo/stage/script/) and [printed tickets](demo/stage/print/Northline-Tickets.pdf). |
| One speaker · 4 minutes 40 seconds | Use the [11 slides](demo/Switchyard.pdf) with [speaker notes](demo/Presenter.md) or follow the [interactive script](demo/Pitch-EN.md). |
| No server | Open [Maya’s shift](demo/Shift-EN.html) for four recorded audience choices or [the screening player](demo/Present-EN.html) alongside the [4:26 film](demo/Switchyard-Explained-EN.mp4). |

## Evidence checklist

- [x] [Scenario and operational risk](SCENARIO.md), [three English clauses](policies/refunds.txt), [compiler](src/policy.py) and [machine-readable controls](experiments/data/controls.json)
- [x] [Payment enforcement](src/gateway.py), [held and paid receipts](TRACE.md), [generated checks](experiments/data/checks.json) and [automated tests](tests/)
- [x] [Controlled language evaluation](docs/evaluation.md), [where authorization can fail](docs/entitlement.md) and [trust assumptions](docs/security.md)
- [x] [Quickstart](README.md), [operator guide](GUIDE.md), [one-page experiment](paper/main.pdf) and [Apache 2.0 license](LICENSE)
- [ ] Team name and member handles are intentionally absent
- [ ] Event publication and submission are intentionally pending

## Verification

| Check | Reproduced result |
| --- | --- |
| Offline run | `python3 -m experiments.scenarios.judge` replays six ledgers and confirms rejection of an altered payment. |
| Desktop and mobile | [Chrome checks](experiments/scenarios/check_ui.py) cover the map, conflict diagnostics, approval, expiry, race, five case files and downloaded evidence. [Stage checks](experiments/scenarios/check_stage.py) audit ten exports in both the live show and portable recording. |
| Recordings | Four English videos with selectable captions. The offline audience exercise includes seven deterministic replays. |
| Code | 375 tests with Z3, Ruff lint and formatting, JavaScript syntax checks. |
| Compiler | 30 labeled examples and 3,240 generated documents. The 194,400 predicate comparisons are separate from the payment tests. |
| Benchmark | At $100, cumulative accounting caught all 210 required reviews and allowed all 190 routine second payments. At $115, changing the wording affected 18 pairs. |
| Optional railway controls | [Reproduction instructions](sim/README.md) cover desk assignments, boarding, consent, delayed scans and the cost of extra reviews. |
| Build | [CI](.github/workflows/ci.yml) runs Docker Compose, checks the live endpoint, regenerates benchmark data and compiles the paper on Ubuntu. |

The [challenge guide](https://github.com/agentic-ai-security-biu-2026/starter-ch4-policy-compiler/blob/main/GUIDE.md) and [judging rubric](https://github.com/agentic-ai-security-biu-2026/hackathon-hub/blob/main/JUDGING.md) describe the external review. These results describe the synthetic harness. No external score is claimed.
