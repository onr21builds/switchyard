"""Run the reviewer command and audit every retained ledger."""

import json
import subprocess
import sys

from src.demo import audit


def test_reviewer_keeps_only_auditable_exports_in_a_new_folder(tmp_path):
    out = tmp_path / "proof"
    command = [sys.executable, "-S", "-m", "experiments.scenarios.judge", "--out", out]
    subprocess.run(command, check=True, timeout=60)
    files = {p.name: p.read_bytes() for p in out.iterdir()}
    assert set(files) == {
        "operator.json",
        "race.json",
        "exceed.json",
        "at-least.json",
        "claim.json",
        "entitlement.json",
    }
    for data in files.values():
        bundle = json.loads(data)
        assert audit(bundle) == bundle["head"]
    operator = json.loads(files["operator.json"])
    assert [e["decision"] for e in operator["events"]] == [
        "allow",
        "deny",
        "approve",
        "allow",
        "deny",
    ]
    assert [r["amount_cents"] for r in operator["payments"]] == [6000, 5500]
    assert subprocess.run(command, check=False, timeout=10).returncode == 2
    assert {p.name: p.read_bytes() for p in out.iterdir()} == files
