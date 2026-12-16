"""Check the compiler independently of the ledger and proof harness."""

import json
from pathlib import Path

import pytest

from src.policy import compile_policy, evaluate, limits, load_artifact

SOURCE = (Path(__file__).parents[1] / "policies/refunds.txt").read_text()
CAP, REVIEW, ROUTE = SOURCE.splitlines()


def test_source_map_survives_reordering_and_whitespace():
    lines = [ROUTE.upper(), "", "\t" + CAP.replace(" ", "   "), REVIEW.rstrip(".")]
    text = "\r\n".join(lines)
    policy = compile_policy(text)
    assert policy["source"] == text
    assert policy["digest"] != compile_policy(SOURCE)["digest"]
    assert limits(policy) == (50_000, 10_000, 300)
    assert [(c["id"], c["line"], c["quote"]) for c in policy["controls"]] == [
        ("CAP", 3, lines[2]),
        ("REVIEW", 4, lines[3]),
        ("ROUTE", 1, lines[0]),
    ]
    loaded = load_artifact(json.loads(json.dumps(policy)))
    assert loaded == policy
    policy["controls"].clear()
    assert len(loaded["controls"]) == 3


def test_paraphrase_changes_amounts_and_age_without_changing_scope():
    policy = compile_policy(
        "Total refunds per order must not exceed $2.1.\n"
        "When total refunds for an order would exceed $2, require single-use human "
        "approval for that exact refund within the last 1 hour.\n"
        "All refunds must go to the original payment method."
    )
    assert limits(policy) == (210, 200, 3600)
    assert evaluate(policy, projected_cents=210, original=True, approval_age=3599) == []
    assert evaluate(policy, projected_cents=211, original=False, approval_age=3600) == [
        "CAP",
        "REVIEW",
        "ROUTE",
    ]


@pytest.mark.parametrize("trigger", ["exceed", "be at least", "reach at least"])
def test_one_cent_shift_changes_the_exact_boundary(trigger):
    policy = compile_policy(
        SOURCE.replace("may refund at most $500.00", "must not refund more than $0.05")
        .replace("exceed $100.00", f"{trigger} $0.03")
        .replace("5 minutes", "2 seconds")
    )
    assert limits(policy) == (5, 3 if trigger == "exceed" else 2, 2)
    for cents in range(1, 7):
        needs_review = cents > 3 if trigger == "exceed" else cents >= 3
        for age in (None, -1, 0, 1, 2):
            for original in (True, False):
                expected = []
                if cents > 5:
                    expected.append("CAP")
                if needs_review and age not in (0, 1):
                    expected.append("REVIEW")
                if not original:
                    expected.append("ROUTE")
                assert (
                    evaluate(policy, projected_cents=cents, original=original, approval_age=age)
                    == expected
                )


@pytest.mark.parametrize(
    ("phrase", "bad"),
    [
        (CAP, ""),
        (REVIEW, ""),
        (ROUTE, ""),
        (CAP, CAP + "\n" + CAP.replace("500", "900")),
        (ROUTE, ROUTE + " Except on weekends."),
        ("only", "also"),
        ("in total per order", "per refund"),
        ("order would", "agent would"),
        ("one-time", "reusable"),
        ("that exact refund", "any refund"),
        ("5 minutes", "0 minutes"),
        ("5 minutes", "25 hours"),
        ("5 minutes", "5 minute"),
        ("5 minutes", "1 minutes"),
        ("$500.00", "$1,000"),
        ("$500.00", "$1000000"),
        ("$100.00", "$001"),
        ("$100.00", "$-1"),
        ("$100.00", "$1e2"),
        ("$100.00", "$1.009"),
        ("$100.00", "$500.00"),
        ("$100.00", "$0"),
        ("exceed $100.00", "be at least $0.01"),
        ("refund", "refund\u202e"),
        ("refund", "refund\x00"),
        ("refund", " " * 8192 + "refund"),
    ],
)
def test_rejects_ambiguity_omissions_and_unreachable_rules(phrase, bad):
    with pytest.raises(ValueError):
        compile_policy(SOURCE.replace(phrase, bad))


@pytest.mark.parametrize(
    ("path", "replacement"),
    [
        (("source",), SOURCE + "\n"),
        (("digest",), "0" * 64),
        (("tool",), "transfer"),
        (("default",), "allow"),
        (("controls",), []),
        (("controls", 0, "line"), True),
        (("controls", 0, "predicate", "value"), 50000.0),
        (("controls", 1, "predicate", "args", 0, "op"), "lt"),
        (("controls", 1, "predicate", "args", 1, "bind"), []),
        (("controls", 1, "predicate", "args", 1, "single_use"), False),
        (("controls", 2, "predicate", "value"), 1),
        (("controls", 2, "exceptions"), ["agent"]),
    ],
)
def test_loader_rechecks_the_full_control_document(path, replacement):
    policy = compile_policy(SOURCE)
    node = policy
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = replacement
    with pytest.raises(ValueError):
        load_artifact(policy)


@pytest.mark.parametrize(
    "change",
    [
        {"projected_cents": True},
        {"projected_cents": 0},
        {"projected_cents": 100.0},
        {"original": 1},
        {"approval_age": False},
        {"approval_age": "1"},
    ],
)
def test_facts_are_typed_before_evaluation(change):
    facts = {"projected_cents": 11500, "original": True, "approval_age": None}
    with pytest.raises(ValueError):
        evaluate(compile_policy(SOURCE), **(facts | change))
