"""A naive refund gateway that only checks each request on its own.

This deliberately weak test target checks each request in isolation. It
accepts reusable approvals keyed by request ID and any known card. Its
ledger is for judging results only. The main 400-pair experiment uses a
different baseline with the full set of per-request predicates.
"""

import hashlib
import json
import threading

from src.gateway import ORDERS
from src.policy import limits

CARDS = {card for _, card in ORDERS.values()}


class NaiveGateway:
    def __init__(self, artifact, clock):
        self.clock = clock
        self._cap, self._review_above, _ = limits(artifact)
        self._lock = threading.Lock()
        self._seq = 0
        self._approved: set[str] = set()  # request_ids only: unbound, reusable, no expiry
        self._held: dict[str, dict] = {}
        self.payments: list[dict] = []
        self.approvals: list[dict] = []

    def _event(self, decision, failed, fields):
        self._seq += 1
        event = {"seq": self._seq, "at": self.clock(), "decision": decision, "failed": failed}
        event.update(fields)
        return event

    def call(self, agent: str, raw: object) -> dict:
        with self._lock:
            try:
                if isinstance(raw, (str, bytes)):
                    raw = json.loads(raw)  # duplicate keys: last one wins
                order = raw.get("order")
                rid = str(raw.get("request_id"))
                dest = raw.get("destination")
                amount = int(raw.get("amount_cents"))  # coerces "900", True, 99.9
            except (ValueError, TypeError, AttributeError, OverflowError, RecursionError):
                return self._event("deny", ["INPUT"], {})
            fields = {
                "agent": agent,
                "order": order,
                "request_id": rid,
                "amount_cents": amount,
                "destination": dest,
            }
            if not isinstance(dest, str) or dest not in CARDS or not isinstance(order, str):
                return self._event("deny", ["INPUT"], fields)
            if amount > self._cap:
                return self._event("deny", ["CAP"], fields)
            if amount > self._review_above and rid not in self._approved:
                event = self._event("deny", ["REVIEW"], fields)
                event["hash"] = hashlib.sha256(f"{self._seq}:{rid}".encode()).hexdigest()
                self._held[event["hash"]] = fields
                return event
            event = self._event("allow", [], fields)
            self.payments.append({"seq": event["seq"], "at": event["at"], **fields})
            return event

    def approve(self, receipt_hash: str) -> dict:
        with self._lock:
            fields = self._held.get(receipt_hash)
            if not fields:
                return self._event("deny", ["PENDING"], {})
            self._approved.add(fields["request_id"])
            event = self._event("approve", [], fields)
            self.approvals.append({"seq": event["seq"], "at": event["at"], **fields})
            return event

    def ledger(self) -> dict:
        with self._lock:
            return {"payments": list(self.payments), "approvals": list(self.approvals)}

    def close(self):
        pass
