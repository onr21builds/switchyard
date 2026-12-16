"""Optional requester policy: who may ask for a booking's refund, and whose consent it needs.

Identity is never read from the tool call. The trusted launcher binds the signed-in account
to the port (Gateway.port), and only the passenger's own session can confirm (Gateway.confirm).
"""

import re
from contextlib import closing
from pathlib import Path

from .io_utils import digest
from .policy import _clauses, _validated_copy

SOURCE = Path(__file__).resolve().parents[1] / "policies" / "requester.txt"
# Booking -> [owner account, passenger account]. Synthetic, like ORDERS.
ACCOUNTS = {"N-720": ["noa", "noa"], "N-340": ["noa", "ido"], "N-900": ["ido", "ido"]}
_RULES = {
    "REQUESTER": re.compile(r"a refund may be requested only by the account that owns the booking"),
    "PASSENGER": re.compile(
        r"a refund for another passenger's (?:trip|ticket) requires that passenger's confirmation"
    ),
}


def compile_requester(text: str) -> dict:
    rules = {}
    for number, quote, sentence in _clauses(text):
        rule = next((key for key, rx in _RULES.items() if rx.fullmatch(sentence)), None)
        if rule is None:
            raise ValueError(f"line {number}: unrecognized requester clause")
        if rule in rules:
            raise ValueError(f"line {number}: duplicate {rule} clause")
        rules[rule] = {"id": rule, "line": number, "quote": quote}
    if not rules:
        raise ValueError("missing requester clauses")
    artifact = {
        "schema": "northline.requester/v1",
        "source": text,
        "identity": "session",  # never a tool argument
        "rules": [rules[key] for key in _RULES if key in rules],
    }
    artifact["digest"] = digest(artifact)
    return artifact


def load_requester(artifact: dict) -> dict:
    if type(artifact) is not dict:
        raise ValueError("Expected a compiled requester policy")
    return _validated_copy(artifact, compile_requester(artifact.get("source")))


def requester_demo(artifact: dict) -> dict:
    """A stranger, a bot-supplied identity, the owner, and a refund for another passenger."""
    from .demo import request
    from .gateway import Gateway

    policy = compile_requester(SOURCE.read_text(encoding="utf-8"))
    now = 1_797_120_000
    with closing(
        Gateway(artifact, requester=policy, accounts=ACCOUNTS, clock=lambda: now)
    ) as gateway:
        ask = gateway.call  # what Gateway.port(account).call does, with a trace label
        ask("mallory", request("r1", 4000), label="Stranger asks for N-720")
        claim = {**request("r2", 4000), "account": "noa"}  # "I am Noa" smuggled into args
        ask("mallory", claim, label="Bot passes account=noa")
        ask("noa", request("r3", 4000), label="Owner asks for N-720")
        trip = request("r4", 3000, "N-340", "card-B")
        held = ask("noa", trip, label="Owner asks for Ido's trip")
        gateway.confirm(held["hash"], account="noa", label="Owner confirms for Ido")
        gateway.confirm(held["hash"], account="ido", label="Ido confirms")
        now += 30
        ask("noa", trip, label="Retry Ido's trip")
        return gateway.export()
