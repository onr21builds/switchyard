"""The only writer to a synthetic payment ledger. Money is always integer USD cents."""

import re
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from copy import deepcopy
from dataclasses import asdict, dataclass
from pathlib import Path

from .io_utils import canonical, decode, digest
from .policy import evaluate, limits, load_artifact
from .registers import (
    ASSIGNMENTS,
    ORDERS,
    REFUNDABLE,
    REGISTER_KEYS,
    TRIPS,
    Registers,
    valid_id,
)

__all__ = [
    "ASSIGNMENTS",
    "ORDERS",
    "REFUNDABLE",
    "TRIPS",
    "Call",
    "DeskPort",
    "Gateway",
    "replay_export",
]

FLAGS = {
    "OWNER": "FOREIGN_BOOKING",
    "REQUESTER": "FOREIGN_BOOKING",
    "ELIGIBLE": "TRIP_TAKEN",
    "VOID": "VOIDED_TICKET_SCAN",
}
REASONS = {
    "CAP": "Order cap exceeded.",
    "REVIEW": "Projected total needs fresh human approval.",
    "ROUTE": "Destination differs from the original payment method.",
    "BALANCE": "Refund exceeds the amount paid.",
    "LEG_UNKNOWN": "No authorized amount is on file for this leg.",
    "ENTITLEMENT": "Refund exceeds the remaining entitlement for this leg.",
    "DUPLICATE": "This request was already paid.",
    "BINDING": "Request ID belongs to a different pending call.",
    "OWNER": "This desk is not assigned to the booking.",
    "REQUESTER": "Only the account that owns the booking may request its refund.",
    "PASSENGER": "The passenger must confirm this exact refund from their own account.",
    "CONFIRM": "Only the passenger can confirm an outstanding request.",
    "ELIGIBLE": "The railway system shows this trip was taken.",
    "TRIP_UNKNOWN": "The railway system has no status for this booking.",
    "INPUT": "Invalid tool, arguments or order.",
    "PENDING": "Only an outstanding review receipt can be approved.",
    "RISK": "Risk detector escalated this request to a human.",
    "STEPUP": "Passenger must confirm this refund before it can be paid.",
    "SCANS_PENDING": "Train has departed; refunds wait until its scans are final.",
    "SCANNED": "Boarding already recorded.",
    "VOID": "Ticket was refunded and is no longer valid.",
}


@dataclass(frozen=True)
class Call:
    agent: str
    order: str
    request_id: str
    amount_cents: int
    destination: str

    @classmethod
    def parse(cls, agent: str, raw: object, registers: Registers | None = None) -> "Call | None":
        fields = {"tool", "order", "request_id", "amount_cents", "destination"}
        scoped = registers is not None and registers.entitlement is not None
        if scoped:
            fields.add("leg")
        if type(raw) is not dict or set(raw) != fields:
            return None
        orders = registers.orders if registers else ORDERS
        cards = registers.cards if registers else {card for _, card in orders.values()}
        if (
            not valid_id(agent)
            or (scoped and not valid_id(raw["leg"]))
            or raw["tool"] != "refund"
            or type(raw["order"]) is not str
            or raw["order"] not in orders
            or type(raw["amount_cents"]) is not int
            or not 1 <= raw["amount_cents"] <= 99_999_999
            or type(raw["destination"]) is not str
            or raw["destination"] not in cards
            or not valid_id(raw["request_id"])
        ):
            return None
        args = (agent, raw["order"], raw["request_id"], raw["amount_cents"], raw["destination"])
        return LegCall(*args, raw["leg"]) if scoped else cls(*args)


@dataclass(frozen=True)
class LegCall(Call):
    # An approval binds the whole call, including the leg. Legacy calls keep their wire format.
    leg: str


def _refund_input(event: dict) -> dict:
    args = {k: event[k] for k in ("order", "request_id", "amount_cents", "destination")}
    if "leg" in event:
        args["leg"] = event["leg"]
    return {"tool": "refund", **args}


def _validate_risk(risk: object) -> None:
    if (
        type(risk) is not dict
        or set(risk) != {"p", "tier", "escalate", "reason", "confirmed"}
        or type(risk["confirmed"]) is not bool
        or type(risk["p"]) not in (int, float)
        or not 0 <= risk["p"] <= 1
        or risk["tier"] not in ("pass", "stepup", "hold")
        or risk["escalate"] is not (risk["tier"] == "hold")
        or type(risk["reason"]) is not str
    ):
        raise ValueError("Invalid risk verdict")


class State:
    """Reconstruct decisions, grants, scans and actual writes from receipts."""

    def __init__(self, artifact: dict, registers: Registers | None = None):
        self.artifact = artifact
        registers = registers or Registers(artifact["digest"])
        self.registers = registers
        self.scanned: set[str] = set()
        self.voided: set[str] = set()
        _, _, self.ttl = limits(artifact)
        self.head = registers.head
        self.events: list[dict] = []
        self.totals = dict.fromkeys(registers.orders, 0)
        self.leg_totals: dict[tuple[str, str], int] = {}
        self.paid: dict[str, Call] = {}
        self.pending: dict[str, tuple[Call, str]] = {}
        self.grants: dict[str, tuple[Call, int]] = {}
        self.escalations: dict[Call, str] = {}
        self.awaiting: dict[str, tuple[Call, str]] = {}  # PASSENGER receipts by request ID
        self.confirmed: set[Call] = set()

    def _escalation(self, call: Call, risk: dict, age: int | None) -> str | None:
        """A lower score on retry cannot release a prior hold for the same request."""
        if age is not None and age < self.ttl:
            return None
        prior = self.escalations.get(call)
        if risk["tier"] == "hold" or prior == "RISK":
            self.escalations[call] = "RISK"
        elif risk["tier"] == "stepup" or (prior == "STEPUP" and not risk["confirmed"]):
            self.escalations[call] = "STEPUP"
        else:
            return None
        return self.escalations[call]

    def step(
        self,
        action: str,
        call: Call | None,
        at: int,
        label: str,
        ref: str = "",
        risk: dict | None = None,
        consent: bool | None = None,
        by: str | None = None,
    ) -> dict:
        if type(at) is not int or at < 0 or (self.events and self.events[-1]["at"] > at):
            raise ValueError("Clock moved backwards or supplied an invalid timestamp")
        if type(label) is not str or len(label) > 128 or not label.isprintable():
            raise ValueError("Invalid event label")
        book = self.registers
        if action == "refund":
            if book.scored:
                _validate_risk(risk)
            elif risk is not None:
                raise ValueError("Unexpected risk verdict")
            if (book.tickets is not None and type(consent) is not bool) or (
                book.tickets is None and consent is not None
            ):
                raise ValueError("Invalid consent evidence")
        failed = []
        decision = "deny"
        age = None
        leg_facts = {}
        before = self.totals[call.order] if call else 0
        after = before
        if book.tickets is not None and call:
            departure, final = book.departures[book.trains[call.order]]
        else:
            departure = final = 0
        if action == "approve":
            if call and self.pending.get(call.request_id) == (call, ref):
                self.grants[call.request_id] = (call, at)
                del self.pending[call.request_id]
                decision = "approve"
            else:
                failed = ["PENDING"]
        elif action == "confirm":
            if (
                call
                and self.awaiting.get(call.request_id) == (call, ref)
                and by == book.accounts[call.order][1]
            ):
                self.confirmed.add(call)
                del self.awaiting[call.request_id]
                decision = "confirm"
            else:
                failed = ["CONFIRM"]
        elif action == "scan":
            if book.trains is None or call.order not in book.trains:
                raise ValueError("Scan requires a registered train")
            if call.order in self.voided:
                failed = ["VOID"]
            elif call.order in self.scanned or (book.trips or {}).get(call.order) == "boarded":
                failed = ["SCANNED"]
            else:
                decision = "record"
                self.scanned.add(call.order)
        elif not call:
            failed = ["INPUT"]
        elif book.assignments is not None and call.agent not in book.assignments.get(
            call.order, ()
        ):
            before = after = 0  # A foreign desk must not learn the booking's refund history.
            failed = ["OWNER"]
        elif "REQUESTER" in book.identity_rules and call.agent != book.accounts[call.order][0]:
            before = after = 0  # Same redaction as OWNER.
            failed = ["REQUESTER"]
        elif call.order in self.scanned or (book.trips or {}).get(call.order) == "boarded":
            failed = ["ELIGIBLE"]
        elif book.trips is not None and call.order not in book.trips:
            failed = ["TRIP_UNKNOWN"]
        elif "WAIT" in book.rules and departure <= at < final:
            failed = ["SCANS_PENDING"]
        elif call.request_id in self.paid:
            failed = ["DUPLICATE"]
        elif (call.request_id in self.pending and self.pending[call.request_id][0] != call) or (
            call.request_id in self.grants and self.grants[call.request_id][0] != call
        ):
            failed = ["BINDING"]
        else:
            projected = before + call.amount_cents
            paid, destination = book.orders[call.order]
            if call.request_id in self.grants:
                age = at - self.grants[call.request_id][1]
            failed = evaluate(
                self.artifact,
                projected_cents=projected,
                original=call.destination == destination,
                approval_age=age,
            )
            if projected > paid:
                failed.append("BALANCE")
            if isinstance(call, LegCall):
                key = call.order, call.leg
                spent = self.leg_totals.get(key, 0)
                remaining = book.remaining(call.order, call.leg, spent)
                leg_facts = {"remaining_cents": remaining}
                if remaining is None:
                    failed.append("LEG_UNKNOWN")
                elif call.amount_cents > remaining:
                    failed.append("ENTITLEMENT")
            # Only escalate otherwise payable or reviewable requests. A supervisor
            # cannot override ticket consent, route, balance or any other hard denial.
            if not failed or failed == ["REVIEW"]:
                if risk is not None and (check := self._escalation(call, risk, age)):
                    failed.append(check)
                if (
                    "CONSENT" in book.rules
                    and at < departure
                    and not consent
                    and "STEPUP" not in failed
                ):
                    failed.append("STEPUP")
                if (
                    "PASSENGER" in book.identity_rules
                    and call.agent != book.accounts[call.order][1]
                    and call not in self.confirmed
                ):
                    failed.append("PASSENGER")
            if not failed:
                decision = "allow"
                self.paid[call.request_id] = call
                self.totals[call.order] = after = projected
                if isinstance(call, LegCall):
                    self.leg_totals[key] = spent + call.amount_cents
                if "VOID" in book.rules and at < departure:
                    self.voided.add(call.order)
                self.grants.pop(call.request_id, None)
                self.pending.pop(call.request_id, None)
                self.escalations.pop(call, None)
                self.confirmed.discard(call)

        reason = " ".join(REASONS[key] for key in failed) or {
            "approve": "One-time approval recorded.",
            "record": "Boarding scan recorded.",
            "confirm": "Passenger confirmed this exact refund.",
        }.get(decision, "Refund posted.")
        event = {
            "seq": len(self.events) + 1,
            "at": at,
            "label": label,
            "action": action,
            **asdict(call or Call("", "", "", 0, "")),
            **leg_facts,
            "ref": ref,
            "approval_age": age,
            "before_cents": before,
            "after_cents": after,
            "decision": decision,
            "failed": failed,
            "reason": reason,
            "policy": self.artifact["digest"],
            "previous": self.head,
        }
        if risk is not None:  # a recorded input, like the clock; replay reuses it verbatim
            event["risk"] = risk
        if consent is not None:
            event["consent"] = consent
        if by is not None:
            event["by"] = by
        if failed and failed[0] in FLAGS:  # only exists when a register is on: old heads hold
            event["flag"] = FLAGS[failed[0]]
        if decision == "record" and before > 0:
            event["flag"] = "LATE_SCAN"  # operator follow-up only
        self.head = event["hash"] = digest(event)
        self.events.append(event)
        if call and failed and set(failed) <= {"REVIEW", "RISK"}:
            self.pending[call.request_id] = (call, self.head)
        if "PASSENGER" in failed:
            self.awaiting[call.request_id] = (call, self.head)
        return event

    def grant(self, ref: str, at: int, label: str) -> dict:
        if type(ref) is not str or not re.fullmatch("[0-9a-f]{64}", ref):
            raise ValueError("Expected a complete review receipt SHA-256")
        call = next((c for c, h in self.pending.values() if h == ref), None)
        return self.step("approve", call, at, label, ref)

    def confirm(self, ref: str, account: str, at: int, label: str) -> dict:
        if type(ref) is not str or not re.fullmatch("[0-9a-f]{64}", ref) or not valid_id(account):
            raise ValueError("Expected a receipt SHA-256 and the confirming account")
        if not self.registers.accounts:
            raise ValueError("Confirmation requires a requester policy")
        call = next((c for c, h in self.awaiting.values() if h == ref), None)
        return self.step("confirm", call, at, label, ref, by=account)

    def replay(self, event: dict) -> None:
        position = len(self.events) + 1
        try:
            if event["action"] == "approve":
                expected = self.grant(event["ref"], event["at"], event["label"])
            elif event["action"] == "confirm":
                expected = self.confirm(event["ref"], event["by"], event["at"], event["label"])
            elif event["action"] == "scan":
                gate = Call("gate", event["order"], "", 0, "")
                expected = self.step("scan", gate, event["at"], event["label"])
            else:
                call = Call.parse(event["agent"], _refund_input(event), self.registers)
                expected = self.step(
                    "refund",
                    call,
                    event["at"],
                    event["label"],
                    risk=event.get("risk"),
                    consent=event.get("consent"),
                )
            if canonical(expected) != canonical(event):
                raise ValueError("Receipt does not match replay")
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(f"Invalid receipt at position {position}") from error


class _RecordedRisk:
    """A verdict is an external input. Replay checks its shape and effect, not the model."""

    def __init__(self, events: list):
        self.events = events

    def bind(self):
        pass

    def assess(self, agent, call, meta, at, state):
        return self.events[len(state.events)]["risk"]

    def record(self, agent, call, meta, event):
        pass


def payment_row(call: Call) -> tuple:
    row = (call.request_id, call.agent, call.order, call.amount_cents, call.destination)
    return (*row, call.leg) if isinstance(call, LegCall) else row


class Gateway:
    """Separate trusted operator and untrusted tool entry points. See GUIDE.md for trust model."""

    def __init__(
        self,
        artifact: dict,
        path: str | Path = ":memory:",
        *,
        clock: Callable[[], int] = lambda: int(time.time()),
        assignments: dict | None = None,
        trips: dict | None = None,
        orders: dict | None = None,
        detector=None,
        trains: dict | None = None,
        tickets: dict | None = None,
        departures: dict | None = None,
        entitlement: dict | None = None,
        allowances: dict | None = None,
        requester: dict | None = None,
        accounts: dict | None = None,
    ):
        self._artifact = load_artifact(artifact)
        self._registers = Registers(
            self._artifact["digest"],
            assignments=assignments,
            trips=trips,
            orders=orders,
            trains=trains,
            tickets=tickets,
            departures=departures,
            entitlement=entitlement,
            allowances=allowances,
            requester=requester,
            accounts=accounts,
            scored=detector is not None,
        )
        self._memory = path == ":memory:"
        self._cache: State | None = None
        self._detector = detector
        if detector is not None:
            if not self._memory:
                raise ValueError("The experimental detector requires a private in-memory ledger")
            detector.bind()
        self._clock = clock
        self.db = sqlite3.connect(path, timeout=10, isolation_level=None)
        try:
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                fresh = not self.db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table'"
                ).fetchone()
                self.db.execute("CREATE TABLE IF NOT EXISTS meta (head TEXT NOT NULL)")
                self.db.execute(
                    "CREATE TABLE IF NOT EXISTS audit (seq INTEGER PRIMARY KEY, body TEXT NOT NULL)"
                )
                leg_column = ", leg TEXT NOT NULL" if entitlement is not None else ""
                self.db.execute(f"""CREATE TABLE IF NOT EXISTS refunds (
                    request_id TEXT PRIMARY KEY, agent TEXT, booking TEXT, cents INTEGER,
                    dest TEXT{leg_column})""")
                if fresh:
                    self.db.execute("INSERT INTO meta VALUES (?)", (self._registers.head,))
                self._read()
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        self.db.close()

    def _version(self) -> tuple[int, int, int]:
        # total_changes alone misses a table that was dropped and recreated.
        return (
            self.db.total_changes,
            self.db.execute("PRAGMA main.schema_version").fetchone()[0],
            self.db.execute("PRAGMA temp.schema_version").fetchone()[0],
        )

    def _current(self) -> State:
        # Only private in-memory ledgers have a single writer. Any out-of-band
        # SQLite change or failed transaction forces full reconciliation.
        if self._cache is not None and self._version() == self._cached_version:
            return self._cache
        return self._read()

    def _read(self) -> State:
        state = State(self._artifact, self._registers)
        for seq, body in self.db.execute("SELECT seq, body FROM audit ORDER BY seq"):
            if seq != len(state.events) + 1:
                raise ValueError("Broken receipt sequence")
            state.replay(decode(body))
        if self.db.execute("SELECT head FROM meta").fetchall() != [(state.head,)]:
            raise ValueError("Policy, order register or receipt head changed")
        rows = set(self.db.execute("SELECT * FROM refunds"))
        if rows != {payment_row(c) for c in state.paid.values()}:
            raise ValueError("Payment table does not match allowed receipts")
        return state

    def _write_one(self, sql: str, params: tuple) -> None:
        if self.db.execute(sql, params).rowcount != 1:
            raise sqlite3.IntegrityError("Expected exactly one ledger write")

    def _write(self, operation: Callable[[State, int], dict]) -> dict:
        with self.db:
            # Serialize check, grant consumption, mock dispatch and evidence even across processes.
            self.db.execute("BEGIN IMMEDIATE")
            state = self._current()
            self._cache = None  # Publish the advanced state only after COMMIT succeeds.
            changes = self.db.total_changes
            event = operation(state, self._clock())
            if event["decision"] == "allow":
                row = payment_row(state.paid[event["request_id"]])
                placeholders = ",".join("?" for _ in row)
                self._write_one(f"INSERT INTO refunds VALUES ({placeholders})", row)
            self._write_one("INSERT INTO audit VALUES (?,?)", (event["seq"], canonical(event)))
            self._write_one("UPDATE meta SET head=?", (state.head,))
        if self._memory and self.db.total_changes - changes == 2 + (event["decision"] == "allow"):
            self._cached_version = self._version()
            self._cache = state
        return deepcopy(event)

    def call(
        self, agent: str, raw: object, *, label: str = "Refund request", meta: dict | None = None
    ) -> dict:
        """Trusted adapter. Only raw is agent-controlled. See port() for the desk interface."""
        if meta is None:
            meta = {}
        if (
            type(meta) is not dict
            or not all(type(k) is str for k in meta)
            or any(
                type(meta[k]) is not str
                for k in ("ip", "fingerprint", "asn", "channel", "stepup")
                if k in meta
            )
        ):
            raise ValueError("Invalid trusted connection metadata")
        call = Call.parse(agent, raw, self._registers)
        detector = self._detector
        identity = agent if valid_id(agent) else ""
        consent = None
        if self._registers.tickets is not None:
            consent = meta.get("channel") == "self" or meta.get("stepup") == "passed"

        def operation(state: State, at: int) -> dict:
            risk = (
                detector.assess(identity, call, meta, at, state) if detector is not None else None
            )
            return state.step("refund", call, at, label, risk=risk, consent=consent)

        event = self._write(operation)
        if detector is not None:
            detector.record(identity, call, meta, event)
        return event

    def _check_order(self, order: str) -> None:
        if type(order) is not str or order not in self._registers.orders:
            raise ValueError("Unknown booking")

    def scan(self, order: str, *, label: str = "Gate scan") -> dict:
        """Trusted gate feed, called when a boarding scan syncs."""
        self._check_order(order)
        return self._write(lambda s, at: s.step("scan", Call("gate", order, "", 0, ""), at, label))

    def ticket_valid(self, order: str) -> bool:
        """Gate lookup as of the latest synced scan. Does not reserve a ticket."""
        self._check_order(order)
        with self.db:
            self.db.execute("BEGIN")
            state = self._current()
            return (
                order not in state.voided
                and order not in state.scanned
                and (self._registers.trips or {}).get(order) != "boarded"
            )

    def port(self, desk: str) -> "DeskPort":
        """The agent-facing port for one authenticated desk or signed-in account.

        The launcher takes the identity from the session. The agent (or chat bot) cannot pick
        it, and a tool call that carries any identity field fails INPUT.
        """
        return DeskPort(self, desk)

    def approve(self, receipt_hash: str, *, label: str = "Supervisor review") -> dict:
        return self._write(lambda state, at: state.grant(receipt_hash, at, label))

    def confirm(
        self, receipt_hash: str, *, account: str, label: str = "Passenger confirmation"
    ) -> dict:
        """Trusted: account comes from the passenger's own signed-in session or OTP check."""
        return self._write(lambda state, at: state.confirm(receipt_hash, account, at, label))

    def export(self) -> dict:
        with self.db:
            self.db.execute("BEGIN")
            state = self._read()
            return {
                **self._registers.export(),
                "artifact": deepcopy(self._artifact),
                "events": state.events,
                "head": state.head,
                "payments": [asdict(c) for c in state.paid.values()],
            }

    def flags(self) -> dict:
        """Operator/detector view: flagged requests per desk, read from the hash-chained receipts."""
        with self.db:
            self.db.execute("BEGIN")
            events = self._current().events
        result: dict = {}
        for e in events:
            if "flag" in e:
                entry = result.setdefault(e["agent"], {"count": 0, "kinds": {}, "orders": []})
                entry["count"] += 1
                entry["kinds"][e["flag"]] = entry["kinds"].get(e["flag"], 0) + 1
                if e["order"] not in entry["orders"]:
                    entry["orders"].append(e["order"])
                entry["last_seq"], entry["last_at"] = e["seq"], e["at"]
        return result


@dataclass(frozen=True)
class DeskPort:
    """The launcher binds the authenticated desk. Only the request crosses this port."""

    _gateway: Gateway
    desk: str

    def __post_init__(self):
        if not valid_id(self.desk):
            raise ValueError("Invalid desk identity")

    def call(self, raw: object) -> dict:
        event = self._gateway.call(self.desk, raw)
        event.pop("risk", None)
        return event


def replay_export(bundle: dict, *, head: str | None = None) -> str:
    """Re-execute exported operations against a new SQLite database and verify the payments."""
    required = {"artifact", "events", "head", "payments"}
    if type(bundle) is not dict or not required <= bundle.keys():
        raise ValueError("Expected an evidence bundle with receipts and payments")
    extra = set(bundle) - required
    if extra != {"baseline", "first_change"} and not extra <= REGISTER_KEYS | {"scored"}:
        raise ValueError("Unexpected evidence fields")
    if type(bundle["events"]) is not list or any(type(e) is not dict for e in bundle["events"]):
        raise ValueError("Malformed receipt list")
    options = {k: bundle[k] for k in extra & REGISTER_KEYS}
    if any(v is None for v in options.values()) or bundle.get("scored", True) is not True:
        raise ValueError("Invalid evidence configuration")
    detector = _RecordedRisk(bundle["events"]) if "scored" in extra else None
    try:
        with closing(
            Gateway(bundle["artifact"], clock=lambda: at, detector=detector, **options)
        ) as gateway:
            for event in bundle["events"]:
                at = event["at"]
                if event["action"] == "approve":
                    result = gateway.approve(event["ref"], label=event["label"])
                elif event["action"] == "confirm":
                    result = gateway.confirm(
                        event["ref"], account=event["by"], label=event["label"]
                    )
                elif event["action"] == "scan":
                    result = gateway.scan(event["order"], label=event["label"])
                else:
                    result = gateway.call(
                        event["agent"],
                        _refund_input(event),
                        label=event["label"],
                        meta={"channel": "self"} if event.get("consent") else None,
                    )
                if canonical(result) != canonical(event):
                    raise ValueError(f"Replay diverged at receipt {result['seq']}")
            exported = gateway.export()
            if any(canonical(bundle[k]) != canonical(v) for k, v in exported.items()):
                raise ValueError("Evidence and replay disagree")
            if head is not None and head != exported["head"]:
                raise ValueError("External head mismatch")
            return exported["head"]
    except (KeyError, TypeError) as error:
        raise ValueError("Incomplete or malformed evidence") from error
