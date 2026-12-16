import csv
import json
import runpy
from pathlib import Path

from experiments.scenarios.record_stage import PAGE, build, recordings

ROOT = Path(__file__).resolve().parents[1]


def test_single_file_show_matches_the_verified_recordings():
    assert PAGE.read_text(encoding="utf-8") == build()
    runs = recordings()
    assert runs["5"]["events"][-1]["ref"] == runs["4"]["head"]
    assert runs["4"]["payments"] == runs["5"]["payments"]
    assert runs["6"]["payments"] == runs["7"]["payments"]
    assert [row["amount_cents"] for row in runs["7"]["payments"]] == [6000, 5500]
    assert runs["7"]["events"][-1]["failed"] == ["DUPLICATE"]
    assert len(runs["9"]["changed"]) == 18
    assert runs["10"]["changed"] == [] and runs["10"]["probes"][0]["age"] == 299
    assert runs["11"]["payments"][0]["amount_cents"] == 4000
    assert runs["12"]["events"][0]["failed"] == ["ENTITLEMENT"]


def test_stage_numbers_match_the_reference_experiments():
    folder = ROOT / "experiments" / "data"
    with (folder / "results.csv").open(encoding="utf-8") as source:
        rows = list(csv.DictReader(source))
    assert len(rows) == 400
    assert sum(r["oracle_second"] == "allow" for r in rows) == 190
    assert sum(r["failed_rule"] == "REVIEW" for r in rows) == 210
    assert all(r["oracle_second"] == r["gateway_second"] for r in rows)
    generated = json.loads((folder / "language_results.json").read_bytes())["generated"]
    assert generated == {"unique_documents": 3240, "predicate_checks": 194400}


def test_press_filter_ignores_startup_contact_bounce_and_auto_repeat():
    gate = runpy.run_path(str(PAGE.parent / "button" / "code.py"))["PressGate"]()
    tick = 0

    def samples(pressed, count):
        nonlocal tick
        events = 0
        for _ in range(count):
            tick += 1
            events += gate.sample(pressed, tick / 200)
        return events

    assert samples(True, 100) == 0  # Held on plug-in.
    assert samples(False, 30) == 0
    assert samples(True, 3) == samples(False, 3) == 0
    assert samples(True, 200) == 1
    assert samples(False, 4) == samples(True, 40) == 0
    assert samples(False, 30) == 0
    assert samples(True, 24) == 1
