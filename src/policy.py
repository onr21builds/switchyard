"""Offline policy compilers and predicate interpreter for the refund gateway."""

import re
from collections.abc import Iterator

from .io_utils import canonical, digest

_USD = r"\$(?:0|[1-9][0-9]{0,5})(?:\.[0-9]{1,2})?"
_CAP = re.compile(
    rf"agents (?:may refund at most|must not refund more than) ({_USD}) in total per order"
    rf"|total refunds per order must not exceed ({_USD})"
)
_REVIEW = re.compile(
    rf"(?:if|when) total refunds for an order would (exceed|reach at least|be at least) ({_USD}), "
    r"require (?:one-time|single-use) human approval for that exact refund "
    r"within the last ([1-9][0-9]{0,4}) (second|minute|hour)(s?)"
)
_ROUTE = re.compile(
    r"(?:agents may refund only|(?:all )?refunds must go(?: only)?) "
    r"to the original payment method"
)
_RISKS = {
    "CAP": "Repeated refunds can exceed the order's payout limit.",
    "REVIEW": "Splitting a refund across agents can bypass human review.",
    "ROUTE": "A redirected refund can divert the passenger's money.",
}
_TICKET_RULES = {
    "VOID": re.compile(r"a pre-departure refund (?:invalidates|voids) the ticket"),
    "WAIT": re.compile(
        r"post-departure refunds are paid only after all scans for the (?:trip|train) are final"
    ),
    "CONSENT": re.compile(
        r"a pre-departure refund requested by a service channel requires "
        r"the passenger's confirmation"
    ),
}


def _clauses(text: str) -> Iterator[tuple[int, str, str]]:
    """Keep quotes verbatim and normalize only the text used for matching."""
    if type(text) is not str or len(text) > 8192:
        raise ValueError("expected at most 8192 printable ASCII characters, tabs and line breaks")
    if bad := re.search(r"[^ -~\r\n\t]", text):
        line = 1 + len(re.findall(r"\r\n|\r|\n", text[: bad.start()]))
        raise ValueError(f"line {line}: use printable ASCII, tabs and line breaks only.")
    for number, raw in enumerate(text.splitlines(), 1):
        if raw.strip():
            yield number, raw, " ".join(raw.lower().split()).removesuffix(".")


def _bound(usd: str, inclusive: bool = True) -> dict:
    whole, _, fraction = usd[1:].partition(".")
    cents = 100 * int(whole) + int(fraction.ljust(2, "0"))
    return {"op": "lte" if inclusive else "lt", "field": "projected_cents", "value": cents}


def _translate(sentence: str) -> tuple[str, dict]:
    if match := _CAP.fullmatch(sentence):
        return "CAP", _bound(match[1] or match[2])
    if match := _REVIEW.fullmatch(sentence):
        comparison, amount, count, unit, suffix = match.groups()
        seconds = int(count) * {"second": 1, "minute": 60, "hour": 3600}[unit]
        expected_suffix = "" if count == "1" else "s"
        if seconds > 86400 or suffix != expected_suffix:
            raise ValueError("use a duration from 1 second to 24 hours with matching units")
        approval = {
            "op": "fresh",
            "field": "approval_age",
            "ttl_seconds": seconds,
            "issuer": "human",
            "single_use": True,
            "bind": ["agent", "order", "request_id", "amount_cents", "destination"],
        }
        # Approval is unnecessary exactly when the trigger is false.
        return "REVIEW", {"op": "or", "args": [_bound(amount, comparison == "exceed"), approval]}
    if _ROUTE.fullmatch(sentence):
        return "ROUTE", {"op": "eq", "field": "original", "value": True}
    if sentence.startswith(("if ", "when ")):
        raise ValueError(
            "unsupported condition. Choose whether equality needs approval "
            "('would exceed' or 'would be at least') and specify a one-time approval "
            "for that exact refund with a duration of 1 second to 24 hours. See docs/language.md."
        )
    raise ValueError(
        "unrecognized refund clause. Use one complete rule per line from docs/language.md. "
        "The entire draft was rejected."
    )


def _usd(cents: int) -> str:
    return f"${cents // 100}.{cents % 100:02d}"


def compile_policy(text: str) -> dict:
    """Require one complete, non-redundant policy. Preserve exact source locations."""
    controls = {}
    for number, raw, sentence in _clauses(text):
        try:
            rule, predicate = _translate(sentence)
        except ValueError as exc:
            raise ValueError(f"line {number}: {exc}") from exc
        if rule in controls:
            raise ValueError(
                f"line {number}: duplicate {rule} clause. Keep exactly one {rule} "
                f"rule after comparing it with line {controls[rule]['line']}."
            )
        controls[rule] = {
            "id": rule,
            "line": number,
            "quote": raw,
            "risk": _RISKS[rule],
            "predicate": predicate,
        }
    missing = [rule for rule in _RISKS if rule not in controls]
    if missing:
        raise ValueError(f"missing clauses: {', '.join(missing)}. Add each on its own line.")
    artifact = {
        "schema": "northline.refund/v1",
        "tool": "refund",
        "combine": "all",
        "default": "deny",
        "source": text,
        "controls": [controls[rule] for rule in _RISKS],
    }
    cap, free, _ = limits(artifact)
    cap_line = controls["CAP"]["line"]
    review_line = controls["REVIEW"]["line"]
    if cap < 2:
        raise ValueError(
            f"line {cap_line}: CAP of {_usd(cap)} leaves no room for both an automatic "
            f"and a reviewed total. Set CAP to at least $0.02 and check REVIEW on line {review_line}."
        )
    if free < 1:
        raise ValueError(
            f"line {review_line}: REVIEW requires approval even at $0.01. "
            f"Set the first reviewed total between $0.02 and {_usd(cap)} (CAP on line {cap_line})."
        )
    if free >= cap:
        raise ValueError(
            f"line {review_line}: REVIEW first applies at {_usd(free + 1)}. "
            f"CAP on line {cap_line} blocks every total above {_usd(cap)}, even with approval. "
            f"Set the first reviewed total between $0.02 and {_usd(cap)}."
        )
    artifact["digest"] = digest(artifact)
    return artifact


def compile_ticket_policy(text: str) -> dict:
    """Compile independent ticket lifecycle rules. Experiments may use any nonempty subset."""
    rules = {}
    for number, raw, sentence in _clauses(text):
        rule = next(
            (key for key, pattern in _TICKET_RULES.items() if pattern.fullmatch(sentence)), None
        )
        if rule is None:
            raise ValueError(f"line {number}: unrecognized ticket clause")
        if rule in rules:
            raise ValueError(f"line {number}: duplicate {rule} clause")
        rules[rule] = {"id": rule, "line": number, "quote": raw}
    if not rules:
        raise ValueError("missing ticket clauses")
    artifact = {
        "schema": "northline.tickets/v1",
        "source": text,
        "rules": [rules[key] for key in _TICKET_RULES if key in rules],
    }
    artifact["digest"] = digest(artifact)
    return artifact


def load_artifact(artifact: dict) -> dict:
    """Recompile before activation and return a detached, canonical copy."""
    if type(artifact) is not dict:
        raise ValueError("expected a compiled refund policy object")
    return _validated_copy(artifact, compile_policy(artifact.get("source")))


def load_ticket_artifact(artifact: dict) -> dict:
    """Apply the same strict source check to the optional ticket policy."""
    if type(artifact) is not dict:
        raise ValueError("expected a compiled ticket policy object")
    return _validated_copy(artifact, compile_ticket_policy(artifact.get("source")))


def _validated_copy(artifact: dict, expected: dict) -> dict:
    # Python compares True == 1 and 100 == 100.0. JSON distinguishes all three types.
    try:
        if artifact == expected and canonical(artifact) == canonical(expected):
            return expected
    except (TypeError, RecursionError, ValueError):
        pass
    raise ValueError("artifact does not match its policy source")


def limits(artifact: dict) -> tuple[int, int, int]:
    """Return inclusive cap, inclusive unreviewed maximum (cents) and exclusive TTL (s)."""
    cap, review, _ = artifact["controls"]
    bound, approval = review["predicate"]["args"]
    return (
        cap["predicate"]["value"],
        bound["value"] - int(bound["op"] == "lt"),
        approval["ttl_seconds"],
    )


def _matches(predicate: dict, facts: dict) -> bool:
    match predicate:
        case {"op": "or", "args": args}:
            return any(_matches(arg, facts) for arg in args)
        case {"op": "fresh", "field": field, "ttl_seconds": ttl}:
            age = facts[field]
            return age is not None and 0 <= age < ttl
        case {"op": "lte", "field": field, "value": bound}:
            return facts[field] <= bound
        case {"op": "lt", "field": field, "value": bound}:
            return facts[field] < bound
        case {"op": "eq", "field": field, "value": value}:
            return facts[field] == value
        case _:
            raise ValueError("unknown predicate")


def evaluate(
    artifact: dict, *, projected_cents: int, original: bool, approval_age: int | None
) -> list[str]:
    """Evaluate a verified artifact against gateway facts. Return every failed rule."""
    if (
        type(projected_cents) is not int
        or projected_cents < 1
        or type(original) is not bool
        or (approval_age is not None and type(approval_age) is not int)
    ):
        raise ValueError("invalid refund facts")
    facts = {"projected_cents": projected_cents, "original": original, "approval_age": approval_age}
    return [c["id"] for c in artifact["controls"] if not _matches(c["predicate"], facts)]
