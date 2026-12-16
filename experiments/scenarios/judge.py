"""Follow one policy from English to synthetic SQLite payments. No services or keys."""

import argparse
import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

from src.demo import SOURCE, audit, request
from src.impact import pair_evidence


def check(actual, expected, label):
    if actual != expected:
        raise ValueError(f"{label}: expected {expected!r}, got {actual!r}")


def cli(*args, data=None, code=0):
    result = subprocess.run(
        [sys.executable, "-m", "src", *args],
        input=json.dumps(data) if data else "",
        capture_output=True,
        check=False,
        text=True,
        timeout=30,
    )
    check(result.returncode, code, result.stderr.strip() or args[0])
    return json.loads(result.stdout) if code != 2 else result.stderr.strip()


def operator(work: Path) -> dict:
    policy = cli("compile", SOURCE)
    rule = next(c for c in policy["controls"] if c["id"] == "REVIEW")
    bound, grant = rule["predicate"]["args"]
    check(
        rule["quote"],
        SOURCE.read_text(encoding="utf-8").splitlines()[rule["line"] - 1],
        "Source map",
    )
    check((bound["op"], bound["value"], grant["ttl_seconds"]), ("lte", 10000, 300), "REVIEW")
    print(f"1  Line {rule['line']}   {rule['quote']}")
    print(
        f"   REVIEW   {bound['field']} <= {bound['value']} or approval age < {grant['ttl_seconds']}s"
    )

    controls, db = work / "controls.json", work / "ledger.db"
    controls.write_text(json.dumps(policy), encoding="utf-8")
    args = controls, "--db", db
    first, second = request("leg-1", 6000), request("leg-2", 5500)
    cli("call", *args, data=first)
    held = cli("call", *args, data=second, code=3)
    check(held["failed"], ["REVIEW"], "Second leg")
    approval = cli("approve", *args, "--receipt", held["hash"])
    check(approval["ref"], held["hash"], "Approval binding")
    check(approval["decision"], "approve", "Operator decision")
    with closing(sqlite3.connect(db)) as ledger:
        rows = "SELECT request_id, cents FROM refunds ORDER BY request_id"
        check(ledger.execute(rows).fetchall(), [("leg-1", 6000)], "Approval moved money")
        cli("call", *args, data=second)
        last = cli("call", *args, data=second, code=3)
        check(last["failed"], ["DUPLICATE"], "Duplicate")
        check(ledger.execute(rows).fetchall(), [("leg-1", 6000), ("leg-2", 5500)], "Payments")
    print("2  Agent    $60 paid, $55 held. Separate operator approval leaves $60 paid.")
    print("   SQLite   Exact retry pays $55 once. Duplicate denied. Two rows total $115.")

    bundle = cli("export", *args)
    evidence = work / "audit.json"
    evidence.write_text(json.dumps(bundle), encoding="utf-8")
    check(cli("audit", evidence, "--head", last["hash"])["verified_head"], last["hash"], "Head")
    changed = json.loads(evidence.read_text(encoding="utf-8"))
    changed["payments"][1]["amount_cents"] += 1
    evidence.write_text(json.dumps(changed), encoding="utf-8")
    refusal = cli("audit", evidence, code=2)
    check("Evidence and replay disagree" in refusal, True, "Altered payment")
    print("3  Audit    Final receipt matches replay. A one-cent edit to the export is rejected.")
    return bundle


def prove(work: Path) -> dict:
    bundles = {"operator": operator(work)}
    race = bundles["race"] = cli("race", "--json")
    check(len(race["payments"]), 1, "Concurrent payments")
    check(race["events"][1]["failed"], ["REVIEW"], "Concurrent hold")
    winner = race["events"][0]["agent"]
    print(f"4  Race     Two desks share one booking. The {winner} desk posts first. One hold.")

    diff = cli("compare", "--json")
    sources = [p["source"] for p in diff["policies"]]
    left, right = pair_evidence(*sources, 6000, 5500)
    bundles.update({"exceed": left, "at-least": right})
    check([b["events"][1]["after_cents"] for b in (left, right)], [11500, 6000], "At $115")
    check(right["events"][1]["failed"], ["REVIEW"], "Inclusive threshold")
    pairs = list(product(diff["grid"], repeat=2))
    check(diff["changed"], [i for i, (a, b) in enumerate(pairs) if a + b == 11500], "Wording")
    print(
        '5  Wording  At $115, "exceed" pays and "at least" holds. '
        f"{len(diff['changed'])}/{len(pairs)} pairs change."
    )

    claim = bundles["claim"] = cli("demo", "--case", "claim", "--json")
    legs = bundles["entitlement"] = cli("entitlement", "--json")
    check(claim["events"][0]["after_cents"], 4000, "Unverified claim")
    check(legs["events"][0]["failed"], ["ENTITLEMENT"], "No entitlement")
    check([p["amount_cents"] for p in legs["payments"]], [6000, 5500], "Eligible legs")
    print("6  Limit    A false $40 claim passes finance. A trusted $0 allowance stops it.")
    print("   Trust    The booking feed and operator are simulated. A stale record can be wrong.")
    for name, bundle in bundles.items():
        check(audit(bundle), bundle["head"], name)
    return bundles


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="save verified JSON ledgers in a new folder")
    out = parser.parse_args().out
    if out and out.exists():
        parser.error(f"{out} already exists. Choose a new folder.")
    try:
        with TemporaryDirectory() as folder:
            bundles = prove(Path(folder))
        if out:
            out.mkdir(mode=0o700)
            for name, bundle in bundles.items():
                with (out / f"{name}.json").open("x", encoding="utf-8") as f:
                    json.dump(bundle, f, indent=2)
                    f.write("\n")
        print(f"PASS · {len(bundles)} ledgers replayed" + (f" and saved to {out}" if out else ""))
    except (OSError, ValueError, sqlite3.Error, subprocess.TimeoutExpired) as error:
        parser.exit(1, f"FAIL · {error}\n")


if __name__ == "__main__":
    main()
