"""Switchyard CLI. The agent controls only the JSON on the call command's stdin."""

import argparse
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from threading import BrokenBarrierError

from .demo import CASES, SOURCE, audit, demo
from .gateway import ASSIGNMENTS, TRIPS, Gateway
from .io_utils import decode
from .policy import compile_policy, load_artifact
from .verify import verify


def arguments():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="command", required=True)
    compiler = commands.add_parser("compile", help="compile English to JSON")
    compiler.add_argument("source", nargs="?", type=Path, default=SOURCE)
    diff = commands.add_parser(
        "compare", help="compare two English policy files on 400 fresh pairs"
    )
    diff.add_argument(
        "files", nargs="*", type=Path, help="omit both to compare the two $115 wordings"
    )
    diff.add_argument(
        "--json", action="store_true", help="include every outcome and boundary receipt"
    )
    race = commands.add_parser("race", help="run two agents concurrently on the same booking")
    race.add_argument("--json", action="store_true")
    for name, help_text in {
        "entitlement": "check the claim against per-leg booking records",
        "requester": "check who asks for a refund against the signed-in account",
        "demo": "replay a refund scenario on a fresh ledger",
        "verify": "generate guard and gateway checks",
        "witnesses": "find isolating examples with optional Z3",
        "call": "send one JSON object from stdin to the agent port",
        "approve": "approve one exact held receipt as the operator",
        "export": "export payments and receipts from a local ledger",
    }.items():
        command = commands.add_parser(name, help=help_text)
        command.add_argument(
            "artifact", type=Path, nargs="?", help="compiled JSON, defaults to refunds.txt"
        )
        if name in {"call", "approve", "export"}:
            command.add_argument("--db", type=Path, required=True)
            command.add_argument(
                "--railway", action="store_true", help="pin the synthetic desk and trip registers"
            )
        if name == "call":
            command.add_argument("--desk", help="trusted launcher identity for --railway")
        if name == "approve":
            command.add_argument("--receipt", required=True)
        if name == "demo":
            command.add_argument("--case", choices=CASES, default="storm")
        if name in ("demo", "entitlement", "requester"):
            command.add_argument("--json", action="store_true")
    check = commands.add_parser(
        "audit", help="replay a demo, comparison or ledger export against fresh SQLite"
    )
    check.add_argument("evidence", type=Path)
    check.add_argument("--head", help="compare with a separately retained head")
    lab = commands.add_parser("serve", help="run the isolated policy workbench")
    lab.add_argument("--port", type=int, default=8091)
    lab.add_argument(
        "--container", action="store_true", help="only with a loopback Compose mapping"
    )
    return cli.parse_args()


def print_demo(bundle):
    print(f"Policy {bundle['artifact']['digest']}")
    print(" #  Request                    Decision  Ledger (USD)    Controls")
    for e in bundle["events"]:
        print(
            f"{e['seq']:2}  {e['label']:26} {e['decision'].upper():8}  "
            f"{e['before_cents'] / 100:6.2f} → {e['after_cents'] / 100:6.2f}  "
            f"{', '.join(e['failed']) or '—'}"
        )
    count = len(bundle["payments"])
    print(f"{count} payment{'s' if count != 1 else ''} | replay verified | head {audit(bundle)}")
    if bundle.get("first_change"):
        print("First changed decision or reason at event", bundle["first_change"])


def execute(args):
    if args.command == "serve":
        from .server import serve

        return serve("0.0.0.0" if args.container else "127.0.0.1", args.port)
    if args.command == "compare":
        from .impact import EXAMPLES, compare

        if len(args.files) not in (0, 2):
            raise ValueError("Provide two English policy files or omit both.")
        source = SOURCE.read_text(encoding="utf-8")
        versions = [f.read_text(encoding="utf-8") for f in args.files] or [
            source.replace("exceed $100.00", text) for text in EXAMPLES
        ]
        result = compare(*versions)
        if args.json:
            return result
        for name, policy, rows in zip("AB", result["policies"], result["outcomes"]):
            paid = sum(row == ("PAY", "PAY") for row in rows)
            print(f"{name} · {paid}/{len(rows)} pairs paid in full · {policy['digest'][:12]}")
        print(f"{len(result['changed'])} of {len(rows)} pairs changed decisions or reasons")
        if result["same_limits"]:
            print("Same normalized finance rules.")
        for probe in result["probes"]:
            if not probe["evidence"]:
                print(probe["reason"])
                continue
            last = [run["events"][-1] for run in probe["evidence"]]
            reasons = ["+".join(e["failed"]) or "PAY" for e in last]
            age = "" if probe["age"] is None else f" · retry at {probe['age']}s if held"
            print(f"{probe['rule']} · {probe['cents']} cents{age} · {' → '.join(reasons)}")
        return
    if args.command == "race":
        from .rehearsal import rehearse

        result = rehearse("race", 0, 30, "")
        return result if args.json else print_demo(result)
    if args.command == "compile":
        return compile_policy(args.source.read_text(encoding="utf-8"))
    if args.command == "audit":
        return {"verified_head": audit(decode(args.evidence.read_bytes()), args.head)}
    artifact = (
        load_artifact(decode(args.artifact.read_bytes()))
        if args.artifact
        else compile_policy(SOURCE.read_text(encoding="utf-8"))
    )
    if args.command == "entitlement":
        from .entitlement import entitlement_demo

        bundle = entitlement_demo(artifact)
        return bundle if args.json else print_demo(bundle)
    if args.command == "requester":
        from .requester import requester_demo

        bundle = requester_demo(artifact)
        return bundle if args.json else print_demo(bundle)
    if args.command == "demo":
        bundle = demo(artifact, args.case)
        return bundle if args.json else print_demo(bundle)
    if args.command == "verify":
        return verify(artifact)
    if args.command == "witnesses":
        from .proof import witnesses

        return witnesses(artifact)
    if args.command == "call" and args.railway != (args.desk is not None):
        raise ValueError("Use --railway and --desk together for a registered call")
    registers = {"assignments": ASSIGNMENTS, "trips": TRIPS} if args.railway else {}
    with closing(Gateway(artifact, args.db, **registers)) as gateway:
        if args.command == "call":
            port = gateway.port(args.desk if args.railway else "desk")
            data = sys.stdin.buffer.read(8193)
            try:
                raw = decode(data) if len(data) <= 8192 else None
            except ValueError:
                raw = None  # Redacted denial, even for malformed JSON.
            return port.call(raw)
        if args.command == "approve":
            return gateway.approve(args.receipt)
        return gateway.export()


def main() -> int:
    args = arguments()
    try:
        result = execute(args)
        if result is not None:
            print(json.dumps(result, indent=2, ensure_ascii=True, allow_nan=False))
            if result.get("decision") == "deny":
                return 3
    except (ValueError, OSError, sqlite3.Error, ImportError, BrokenBarrierError) as error:
        print(f"switchyard: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
