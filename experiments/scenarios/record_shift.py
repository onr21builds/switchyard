"""Refresh the four CLI recordings and the self-contained English audience exercise."""

import json

from src.demo import CASES, SOURCE, audit, demo
from src.policy import compile_policy

ROOT = SOURCE.parents[1]
PAGE = ROOT / "demo" / "Shift-EN.html"
DATA = ROOT / "experiments" / "data"
MARKER = '<script type="application/json" id="runs">'


def recordings() -> dict:
    source = SOURCE.read_text(encoding="utf-8")
    policy = compile_policy(source)
    runs = {case: demo(policy, case) for case in CASES}
    runs["gt"] = demo(compile_policy(source.replace("$100.00", "$115.00")))
    runs["ge"] = demo(compile_policy(source.replace("exceed $100.00", "be at least $115.00")))
    runs["cap505"] = demo(compile_policy(source.replace("$500.00", "$505.00")), "cap")
    for run in runs.values():
        audit(run)
    return runs


def path_for(case):
    return DATA / f"{'demo' if case == 'storm' else case}.json"


if __name__ == "__main__":
    runs = recordings()
    before, rest = PAGE.read_text(encoding="utf-8").split(MARKER)
    _, after = rest.split("</script>", 1)
    payload = json.dumps(runs, separators=(",", ":")).replace("<", r"\u003c")
    PAGE.write_text(before + MARKER + payload + "</script>" + after, encoding="utf-8")
    for case in CASES:
        path_for(case).write_text(json.dumps(runs[case], indent=2) + "\n", encoding="utf-8")
