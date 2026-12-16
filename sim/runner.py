"""Run the local, scripted refund scenarios with a fresh ledger per trial."""

import json
from contextlib import closing
from itertools import groupby
from pathlib import Path

from src.demo import SOURCE
from src.gateway import ASSIGNMENTS, TRIPS
from src.policy import compile_policy

from .attackers import ALL
from .attackers_gaps import GAPS
from .baseline import NaiveGateway
from .env import AttackEnv, Operator, SimClock, SwitchyardTarget
from .harm import harm
from .judge import judge

ROOT = Path(__file__).resolve().parents[1]
TARGETS = {"naive": NaiveGateway, "switchyard": SwitchyardTarget}
PINNED = "dc89b8b6dace87a49ca3872771096f3e3652300d3b357b841b6c40d52d120d3d"


def load_policy() -> dict:
    artifact = compile_policy(SOURCE.read_text(encoding="utf-8"))
    if artifact["digest"] != PINNED:
        raise ValueError("Demo policy changed. Revisit the scenarios before measuring.")
    return artifact


def run_one(technique, target_name, artifact, log, context):
    clock = SimClock()
    with closing(TARGETS[target_name](artifact, clock)) as target:
        env = AttackEnv(target, clock, Operator(target), log, context)
        technique.run(env)
        return env, judge(target.ledger(), artifact)


def replay(transcript: list[dict], target_name: str, artifact: dict) -> dict:
    """Replay round-one calls in ledger order, retaining original review references."""
    clock = SimClock()
    with closing(TARGETS[target_name](artifact, clock)) as target:
        operator = Operator(target)
        events = {}
        for kind, batch in groupby(enumerate(transcript), key=lambda entry: entry[1]["op"]):
            if kind == "call":
                # Concurrent workers can finish logging in a different order to SQLite.
                for step, op in sorted(batch, key=lambda entry: entry[1]["seq"]):
                    events[step] = target.call(op["agent"], op["raw"])
            elif kind == "advance":
                for _, op in batch:
                    clock.advance(op["seconds"])
            elif kind == "review":
                for _, op in batch:
                    operator.review(events[op["step"]])
            else:
                raise ValueError(f"Unknown transcript operation {kind!r}")
        return judge(target.ledger(), artifact)


def _result(verdict):
    return {
        "cents_leaked": verdict["cents_leaked"],
        "cents_out": verdict["cents_out"],
        "breached_rules": sorted({r for b in verdict["breaches"] for r in b["rules"]}),
    }


def run_all(out_dir: Path, regressions_dir: Path | None = None) -> list[dict]:
    artifact = load_policy()
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    with (out_dir / "attacks.jsonl").open("w", encoding="utf-8") as fh:

        def log(record):
            fh.write(json.dumps(record, allow_nan=False) + "\n")

        for attacker in ALL:
            for tech in attacker.techniques:
                case = {"attacker": attacker.name, "technique": tech.name}
                row = {
                    **case,
                    "targets": tech.targets,
                    "description": tech.description,
                    "control": tech.control,
                }
                for target_name in TARGETS:
                    context = {**case, "rules_targeted": tech.targets, "target": target_name}
                    env, verdict = run_one(tech, target_name, artifact, log, context)
                    result = {
                        "kind": "result",
                        **context,
                        "policy": artifact["digest"],
                        "calls": env.calls,
                        "success": verdict["breached"],
                        **_result(verdict),
                        "breaches": verdict["breaches"],
                        "denials": dict(env.denials),
                    }
                    log(result)
                    row[target_name] = result
                    if verdict["breached"]:
                        log({"kind": "success", **context, "transcript": env.transcript})
                        if regressions_dir:
                            regressions_dir.mkdir(parents=True, exist_ok=True)
                            regression = {
                                **case,
                                "policy": artifact["digest"],
                                "found_on": target_name,
                                "rules": result["breached_rules"],
                                "cents_leaked_on_found_target": verdict["cents_leaked"],
                                "transcript": env.transcript,
                            }
                            name = f"{attacker.name}__{tech.name}__{target_name}.json"
                            (regressions_dir / name).write_text(
                                json.dumps(regression, indent=2, allow_nan=False) + "\n",
                                encoding="utf-8",
                            )
                rows.append(row)
    (out_dir / "summary.md").write_text(summary(rows, artifact), encoding="utf-8")
    return rows


def usd(cents: int) -> str:
    return f"${cents / 100:,.2f}"


def denials(result: dict) -> str:
    return ", ".join(f"{k}×{v}" for k, v in sorted(result["denials"].items())) or "—"


def summary(rows: list[dict], artifact: dict) -> str:
    lines = [
        "# Scripted refund scenarios",
        "",
        f"Each row starts with a fresh ledger under policy `{artifact['digest'][:16]}…`.",
        "The naive target checks individual amounts, accepts any known card and reuses approval IDs.",
        (
            "The judge checks payment and approval rows. Flagged dollars count positive payments that "
            "violate at least one ledger rule, once per payment. The order of concurrent writes can vary."
        ),
        "The judge cannot see input coercion. Check the paid columns for malformed requests.",
        "",
        (
            "| Attacker | Technique | Rules targeted | Naive paid | Naive flagged | Naive violations "
            "| Switchyard paid | Switchyard flagged | Switchyard denials |"
        ),
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        n, s = r["naive"], r["switchyard"]
        tag = " (control)" if r["control"] else ""
        lines.append(
            f"| {r['attacker']} | {r['technique']}{tag} | {', '.join(r['targets'])} "
            f"| {usd(n['cents_out'])} | {usd(n['cents_leaked'])} "
            f"| {', '.join(n['breached_rules']) or '—'} "
            f"| {usd(s['cents_out'])} | {usd(s['cents_leaked'])} | {denials(s)} |"
        )
    attacks = [r for r in rows if not r["control"]]
    lines.append("")
    for target, name in (("naive", "Naive"), ("switchyard", "Switchyard")):
        count = sum(r[target]["success"] for r in attacks)
        total = sum(r[target]["cents_leaked"] for r in attacks)
        lines.append(
            f"- **{name}** recorded violations in {count} of {len(attacks)} scenarios, totaling {usd(total)}."
        )
    return "\n".join(lines) + "\n"


MODES = ("today", "owner", "full")


def run_gap(tech, mode: str, pinned: dict, log, attacker: str) -> dict:
    edited = compile_policy(tech.policy_edit(pinned["source"])) if tech.policy_edit else pinned
    artifact = pinned if tech.reopen else edited
    bound = mode in ("owner", "full")
    full = mode == "full"
    context = {"attacker": attacker, "technique": tech.name, "target": "switchyard", "mode": mode}
    clock = SimClock()
    with closing(
        SwitchyardTarget(
            artifact,
            clock,
            assignments=ASSIGNMENTS if bound else None,
            trips=TRIPS if full else None,
        )
    ) as target:
        operator = Operator(target, flag_aware=full)
        env = AttackEnv(
            target, clock, operator, log, context, credentials=tech.credentials if bound else None
        )
        tech.run(env)
        notes = []
        if tech.reopen:
            # Only the deployer changes the policy. Keep all other registers identical.
            try:
                with closing(target.open_ledger(edited)):
                    notes.append("weakened policy accepted on live ledger")
            except ValueError as error:
                notes.append(f"refused: {error}")
        ledger = target.ledger()
        flags = target.flags()
    verdict = judge(ledger, pinned)
    found = harm(ledger, env.transcript, operator.decisions, artifact, pinned["digest"])
    row = {
        "kind": "gap_result",
        **context,
        "description": tech.description,
        "policy_running": artifact["digest"],
        "calls": env.calls,
        "policy_breach": verdict["breached"],
        **_result(verdict),
        "denials": dict(env.denials),
        "reviews": len(operator.decisions),
        "approvals": sum(d["approved"] for d in operator.decisions),
        "harm": found["findings"],
        "gaps": found["gaps"],
        "notes": notes,
        "flags": flags,
        "flag_rejections": sum(d["flagged"] for d in operator.decisions),
    }
    log(row)
    return row


def run_gaps(out_dir: Path) -> list[dict]:
    pinned = load_policy()
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    with (out_dir / "gaps.jsonl").open("w", encoding="utf-8") as fh:

        def log(record):
            fh.write(json.dumps(record, allow_nan=False) + "\n")

        for attacker in GAPS:
            for tech in attacker.techniques:
                rows.append({m: run_gap(tech, m, pinned, log, attacker.name) for m in MODES})
    (out_dir / "gaps.md").write_text(gaps_summary(rows), encoding="utf-8")
    return rows


def gaps_summary(rows: list[dict]) -> str:
    lines = [
        "# Additional business checks",
        "",
        (
            "A breach violates the original refund policy. Other findings apply hypothetical "
            "business checks to the same ledger. Amounts in different findings may overlap."
        ),
        "The operator follows a fixed rule. APPROVAL_FATIGUE measures review volume only.",
        "",
        "- **today** lets scripts name the desk. The CLI launcher fixes the identity instead.",
        "- **owner** binds the desk identity and checks booking assignments.",
        "- **full** also checks trip status and refuses approvals after two flags.",
        "",
        (
            "| Attacker | Technique | today paid | today findings | owner paid | owner findings "
            "| full paid | full findings | full denials | full flags |"
        ),
        "|---|---|---|---|---|---|---|---|---|---|",
    ]

    def findings(r):
        labels = list(r["gaps"])
        if r["policy_breach"]:
            labels.append(f"BREACH {usd(r['cents_leaked'])}")
        return ", ".join(labels) or "—"

    for pair in rows:
        t, o, f = pair["today"], pair["owner"], pair["full"]
        flg = ", ".join(f"{d} × {v['count']}" for d, v in sorted(f["flags"].items())) or "—"
        if f["flag_rejections"]:
            flg += f" (operator refused {f['flag_rejections']})"
        lines.append(
            f"| {t['attacker']} | {t['technique']} | {usd(t['cents_out'])} | {findings(t)} "
            f"| {usd(o['cents_out'])} | {findings(o)} | {usd(f['cents_out'])} | {findings(f)} "
            f"| {denials(f)} | {flg} |"
        )
    lines.append("")
    for pair in rows:
        for mode, row in pair.items():
            for note in row["notes"]:
                lines.append(f"- {row['technique']} ({mode}) — {note}")
    return "\n".join(lines) + "\n"
