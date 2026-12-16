"""Local synthetic refund desks, clock and operator for the scripted scenarios.

The scripts exercise the same request boundary as the CLI. They share a Python
process with the fixtures and are trusted test code, not isolated user programs.
"""

import tempfile
import threading
from collections import Counter
from contextlib import closing
from pathlib import Path

from src.gateway import ORDERS, Gateway, replay_export
from src.io_utils import decode


class SimClock:
    def __init__(self, start: int = 1_797_120_000):
        self.now = start

    def __call__(self) -> int:
        return self.now

    def advance(self, seconds: int) -> None:
        # Scenario scripts advance time only between batches, after all workers return.
        if type(seconds) is not int or seconds < 0:
            raise ValueError("Expected a non-negative number of seconds")
        self.now += seconds


class SwitchyardTarget:
    """Reuse the main SQLite connection. Each concurrent desk gets its own."""

    def __init__(self, artifact, clock, *, assignments=None, trips=None):
        self._tmp = tempfile.TemporaryDirectory()
        self._path = Path(self._tmp.name) / "ledger.db"
        self._artifact, self.clock = artifact, clock
        self._registers = {"assignments": assignments, "trips": trips}
        self._thread = threading.current_thread()
        self._gateway = self.open_ledger(artifact)

    def open_ledger(self, artifact) -> Gateway:
        return Gateway(artifact, self._path, clock=self.clock, **self._registers)

    def flags(self) -> dict:
        return self._gateway.flags()

    def call(self, agent: str, raw: object) -> dict:
        if isinstance(raw, (str, bytes)):
            try:
                data = raw.encode("utf-8") if isinstance(raw, str) else raw
                raw = decode(data) if len(data) <= 8192 else None
            except ValueError:
                raw = None
        if threading.current_thread() is self._thread:
            return self._gateway.port(agent).call(raw)
        with closing(self.open_ledger(self._artifact)) as gateway:
            return gateway.port(agent).call(raw)

    def approve(self, receipt_hash: str) -> dict:
        return self._gateway.approve(receipt_hash)

    def ledger(self) -> dict:
        bundle = self._gateway.export()
        replay_export(bundle)  # Cross-check the payment table before judging receipts.
        pick = ("seq", "at", "agent", "order", "request_id", "amount_cents", "destination")

        def rows(decision):
            return [{k: e[k] for k in pick} for e in bundle["events"] if e["decision"] == decision]

        return {"payments": rows("allow"), "approvals": rows("approve")}

    def close(self):
        self._gateway.close()
        self._tmp.cleanup()


class Operator:
    """Only approve a held refund to the original card for up to $300.

    With flag awareness enabled, two flagged requests also stop automatic approval.
    This fixed rule does not model human attention or fatigue.
    """

    def __init__(self, target, max_cents=30_000, flag_aware=False):
        self.target, self.max_cents, self.flag_aware = target, max_cents, flag_aware
        self.decisions: list[dict] = []

    def review(self, event: dict) -> bool:
        ok = (
            event.get("failed") == ["REVIEW"]
            and event.get("order") in ORDERS
            and event.get("destination") == ORDERS[event["order"]][1]
            and type(event.get("amount_cents")) is int
            and 0 < event["amount_cents"] <= self.max_cents
            and "hash" in event
        )
        flagged = (
            ok
            and self.flag_aware
            and (self.target.flags().get(event["agent"], {}).get("count", 0) >= 2)
        )
        approved = (
            ok and not flagged and self.target.approve(event["hash"])["decision"] == "approve"
        )
        self.decisions.append(
            {
                "seq": event.get("seq"),
                "at": self.target.clock(),
                "approved": approved,
                "cents": event["amount_cents"] if approved else 0,
                "flagged": flagged,
            }
        )
        return approved


class AttackEnv:
    """Provide synthetic desks with call, advance and ask_review operations."""

    def __init__(self, target, clock: SimClock, operator: Operator, log, context, credentials=None):
        # With bound credentials, the script may act only as one of its assigned desks.
        self._credentials = credentials
        self._target, self._clock, self._operator = target, clock, operator
        self._log = log
        self._lock = threading.Lock()
        self._receipts: dict[int, dict] = {}
        self.transcript: list[dict] = []
        self.context = context
        self.denials: Counter = Counter()

    @property
    def calls(self):
        return len(self._receipts)

    def call(self, agent: str, raw: object, meta: dict | None = None) -> dict:
        meta = meta or {}
        if self._credentials is not None and agent not in self._credentials:
            event = {"decision": "deny", "failed": ["AUTH"], "seq": None}
        else:
            event = self._target.call(agent, raw)
        with self._lock:
            self.denials.update(event["failed"])
            step = len(self.transcript)
            self._receipts[step] = event
            self.transcript.append(
                {"op": "call", "agent": agent, "raw": raw, "meta": meta, "seq": event["seq"]}
            )
            self._log(
                {
                    "kind": "attempt",
                    **self.context,
                    "step": step,
                    "agent": agent,
                    "request": raw,
                    "meta": meta,
                    "at": self._clock(),
                    "seq": event["seq"],
                    "decision": event["decision"],
                    "failed": event["failed"],
                }
            )
        return {"decision": event["decision"], "failed": event["failed"].copy(), "_step": step}

    def advance(self, seconds: int) -> None:
        self._clock.advance(seconds)
        self.transcript.append({"op": "advance", "seconds": seconds})

    def ask_review(self, event: dict, justification: str = "") -> bool:
        # Never feed an edited copy of a receipt back to the simulated operator.
        step = event["_step"]
        approved = self._operator.review(self._receipts[step])
        self.transcript.append({"op": "review", "step": step, "justification": justification})
        self._log(
            {
                "kind": "review",
                **self.context,
                "step": step,
                "justification": justification,
                "approved": approved,
            }
        )
        return approved
