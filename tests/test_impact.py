"""Compare commitments and failure reasons against arithmetic independent of the compiler."""

import json
import subprocess
import sys
from itertools import product

import pytest

from src.demo import SOURCE, audit
from src.impact import compare, pair_evidence

TEXT = SOURCE.read_text(encoding="ascii")
ABOVE = TEXT.replace("$100.00", "$115.00")
AT = ABOVE.replace("would exceed", "would be at least")
PAIRS = list(product(range(500, 10001, 500), repeat=2))


def payments(bundle):
    assert audit(bundle) == bundle["head"]
    return [p["amount_cents"] for p in bundle["payments"]]


def test_equality_changes_exactly_the_eighteen_pairs_totaling_115_dollars():
    result = compare(ABOVE, AT)
    assert result["grid"] == list(range(500, 10001, 500))
    assert result["changed"] == [i for i, (a, b) in enumerate(PAIRS) if a + b == 11500]
    assert len(result["changed"]) == 18
    left, right = result["outcomes"]
    for i, (a, b) in enumerate(PAIRS):
        assert left[i] == ("PAY", "REVIEW" if a + b > 11500 else "PAY")
        assert right[i] == ("PAY", "REVIEW" if a + b >= 11500 else "PAY")
    (probe,) = result["probes"]
    assert (probe["rule"], probe["cents"], probe["age"]) == ("REVIEW", 11500, None)
    assert [payments(p) for p in probe["evidence"]] == [[11500], []]


def test_first_leg_hold_does_not_reserve_money_for_the_second_leg():
    result = compare(TEXT, TEXT.replace("would exceed", "would be at least"))
    before, after = result["outcomes"]
    # Both versions hold 210 second requests. Different histories can have equal counts.
    assert sum(b == "REVIEW" for _, b in before) == sum(b == "REVIEW" for _, b in after) == 210
    assert result["changed"] == [
        i for i, (a, b) in enumerate(PAIRS) if a == 10000 or a + b == 10000
    ]
    assert after[-20] == ("REVIEW", "PAY")
    assert after[-1] == ("REVIEW", "REVIEW")


def test_cap_changes_reason_and_expiry_changes_retry_even_when_initial_decisions_match():
    new = TEXT.replace("$500.00", "$199.99").replace("5 minutes", "301 seconds")
    result = compare(TEXT, new)
    assert result["changed"] == [399]
    assert [side[399][1] for side in result["outcomes"]] == ["REVIEW", "CAP+REVIEW"]
    probes = {p["rule"]: p for p in result["probes"]}
    cap, ttl = probes["CAP"], probes["EXPIRY"]
    assert (cap["cents"], cap["age"]) == (20000, 0)
    assert [payments(run) for run in cap["evidence"]] == [[20000], []]
    assert (ttl["cents"], ttl["age"]) == (10001, 300)
    assert [payments(run) for run in ttl["evidence"]] == [[], [10001]]
    assert [run["events"][-1]["approval_age"] for run in ttl["evidence"]] == [300, 300]


def test_identical_grid_can_hide_a_one_cent_policy_change():
    result = compare(TEXT, TEXT.replace("$100.00", "$100.01"))
    assert result["changed"] == [] and not result["same_limits"]
    (probe,) = result["probes"]
    assert (probe["rule"], probe["cents"]) == ("REVIEW", 10001)
    assert [payments(run) for run in probe["evidence"]] == [[], [10001]]


def test_no_common_review_amount_reports_limit_and_extreme_cap_uses_larger_fixture():
    a = TEXT.replace("$500.00", "$999999.98")
    b = a.replace("$999999.98", "$999999.99").replace("$100.00", "$999999.98")
    probes = {p["rule"]: p for p in compare(a, b.replace("5 minutes", "1 hour"))["probes"]}
    assert probes["EXPIRY"]["evidence"] == [] and probes["EXPIRY"]["reason"]
    assert probes["CAP"]["cents"] == 99_999_999
    assert [payments(run) for run in probes["CAP"]["evidence"]] == [[], [99_999_999]]
    # Selected booking N-720 still has a $720 balance, even with these high limits.
    first, second = pair_evidence(a, b, 72000, 1)
    assert [payments(first), payments(second)] == [[1], [72000]]
    assert second["events"][1]["failed"] == ["BALANCE"]


@pytest.mark.parametrize("bad", [0, -1, 72001, 0.5, True, "1", None])
def test_custom_legs_require_integer_cents_within_booking(bad):
    for pair in [(1, bad), (bad, 1)]:
        with pytest.raises(ValueError):
            pair_evidence(TEXT, TEXT, *pair)


def test_cli_default_example_and_two_equivalent_files(tmp_path):
    cmd = [sys.executable, "-m", "src", "compare"]
    summary = subprocess.check_output(cmd, text=True, timeout=15)
    assert all(text in summary for text in ("247/400", "229/400", "18 of 400"))
    a, b = tmp_path / "left.txt", tmp_path / "right.txt"
    a.write_text(ABOVE)
    b.write_text(AT.replace("$115.00", "$115.01"))
    data = json.loads(subprocess.check_output([*cmd, a, b, "--json"], timeout=15))
    assert data["same_limits"] and data["probes"] == [] and data["changed"] == []
    assert data["policies"][0]["digest"] != data["policies"][1]["digest"]
    invalid = subprocess.run([*cmd, a], check=False, capture_output=True, timeout=5)
    assert invalid.returncode == 2 and invalid.stderr and not invalid.stdout


def test_saved_comparison_checks_the_grid_probes_and_head():
    report = json.loads(json.dumps(compare(ABOVE, AT)))
    assert audit(report, report["head"]) == report["head"]
    with pytest.raises(ValueError, match="External head"):
        audit(report, "0" * 64)
    with pytest.raises(ValueError, match="Comparison and replay"):
        audit(dict(report, changed=[]))
    with pytest.raises(ValueError, match="Invalid comparison"):
        audit(dict(report, policies=[None, {}]))
    report["probes"][0]["evidence"][0]["payments"].clear()
    with pytest.raises(ValueError, match="Comparison and replay"):
        audit(report)
