"""Trusted, ledger-local booking and railway facts for the synthetic gateway."""

import re
from copy import deepcopy

from .entitlement import load_entitlement
from .io_utils import digest
from .policy import load_ticket_artifact
from .requester import load_requester

# The three original bookings remain the default. Desk and trip fixtures are opt-in.
ORDERS = {"N-720": (72_000, "card-A"), "N-340": (34_000, "card-B"), "N-900": (90_000, "card-C")}
ASSIGNMENTS = {"N-720": ["desk-a"], "N-340": ["desk-b"], "N-900": ["desk-c"]}
TRIPS = {"N-720": "cancelled", "N-340": "delayed", "N-900": "boarded"}
REFUNDABLE = frozenset({"not_boarded", "cancelled", "delayed"})
TRIP_STATES = REFUNDABLE | {"boarded"}
REGISTER_KEYS = {
    "orders",
    "assignments",
    "trips",
    "trains",
    "tickets",
    "departures",
    "entitlement",
    "allowances",
    "requester",
    "accounts",
}


def valid_id(value: object) -> bool:
    return type(value) is str and re.fullmatch(r"[A-Za-z0-9_-]{1,48}", value) is not None


def _bookings(orders: dict) -> dict:
    if type(orders) is not dict or not orders:
        raise ValueError("Orders must be a non-empty register")
    result = {}
    for order, value in orders.items():
        if (
            type(order) is not str
            or not re.fullmatch(r"N-[0-9]{1,6}", order)
            or type(value) not in (list, tuple)
            or len(value) != 2
            or type(value[0]) is not int
            or not 1 <= value[0] <= 99_999_999
            or type(value[1]) is not str
            or not re.fullmatch(r"card-[A-Za-z0-9]{1,16}", value[1])
        ):
            raise ValueError("Orders must map N-<digits> to [paid cents, card alias]")
        result[order] = list(value)
    return result


def _schedule(departures: dict, trains: dict) -> dict:
    if type(departures) is not dict or set(departures) != set(trains.values()):
        raise ValueError("Departures must cover exactly the registered trains")
    result = {}
    for train, times in departures.items():
        if (
            type(times) not in (list, tuple)
            or len(times) != 2
            or not all(type(t) is int for t in times)
            or not 0 <= times[0] <= times[1]
        ):
            raise ValueError("Expected nonnegative [departure, scans final] times")
        result[train] = list(times)
    return result


class Registers:
    """Validate once, detach from the caller and pin enabled inputs to the initial head."""

    def __init__(
        self,
        policy_digest,
        *,
        orders=None,
        assignments=None,
        trips=None,
        trains=None,
        tickets=None,
        departures=None,
        entitlement=None,
        allowances=None,
        requester=None,
        accounts=None,
        scored=False,
    ):
        self.orders = _bookings(ORDERS if orders is None else orders)
        self.cards = frozenset(card for _, card in self.orders.values())
        for register in (assignments, trips, trains, allowances):
            if register is not None and (
                type(register) is not dict or not register.keys() <= self.orders.keys()
            ):
                raise ValueError("Registers may only reference known bookings")

        self.assignments = None
        if assignments is not None:
            self.assignments = {}
            for order, desks in assignments.items():
                if type(desks) not in (list, tuple, set) or not all(map(valid_id, desks)):
                    raise ValueError("Assignments must list valid desk names")
                self.assignments[order] = sorted(set(desks))
        if trips is not None and not all(
            type(s) is str and s in TRIP_STATES for s in trips.values()
        ):
            raise ValueError("Unknown trip status")
        self.trips = None if trips is None else dict(trips)
        if trains is not None and not all(
            type(t) is str and re.fullmatch(r"T-[0-9]{1,6}", t) for t in trains.values()
        ):
            raise ValueError("Expected a train identifier T-<digits>")
        self.trains = None if trains is None else dict(trains)
        self.rules = frozenset()
        self.tickets = self.departures = None
        if tickets is not None:
            self.tickets = load_ticket_artifact(tickets)
            if trains is None or trains.keys() != self.orders.keys():
                raise ValueError("Ticket policy requires a train for every booking")
            self.departures = _schedule(departures, trains)
            self.rules = frozenset(r["id"] for r in self.tickets["rules"])
        elif departures is not None:
            raise ValueError("Departures require a ticket policy")

        self.entitlement = self.allowances = None
        if (entitlement is None) != (allowances is None):
            raise ValueError("Leg entitlement requires both a policy and an allowance register")
        if entitlement is not None:
            self.entitlement = load_entitlement(entitlement)
            self.allowances = {}
            for order, legs in allowances.items():
                if type(legs) is not dict or any(
                    not valid_id(leg) or type(cents) is not int or cents < 0
                    for leg, cents in legs.items()
                ):
                    raise ValueError("Each leg requires a valid identifier and nonnegative cents")
                if sum(legs.values()) > self.orders[order][0]:
                    raise ValueError("Leg allowances exceed the paid booking balance")
                self.allowances[order] = dict(legs)

        self.requester = self.accounts = None
        self.identity_rules = frozenset()
        if (requester is None) != (accounts is None):
            raise ValueError("A requester policy requires both the policy and an account register")
        if requester is not None:
            self.requester = load_requester(requester)
            self.identity_rules = frozenset(r["id"] for r in self.requester["rules"])
            if (
                type(accounts) is not dict
                or accounts.keys() != self.orders.keys()
                or any(
                    type(v) not in (list, tuple) or len(v) != 2 or not all(map(valid_id, v))
                    for v in accounts.values()
                )
            ):
                raise ValueError("Accounts must map every booking to [owner, passenger]")
            self.accounts = {order: list(v) for order, v in accounts.items()}

        self.scored = scored
        self._extra = {
            k: getattr(self, k) for k in REGISTER_KEYS - {"orders"} if getattr(self, k) is not None
        }
        if scored:
            self._extra["scored"] = True
        # Keep the original evidence format and initial hash for the three-clause demo.
        pinned = [policy_digest, self.orders]
        if self._extra:
            pinned.append(self._extra)
        self.head = digest(pinned)
        if orders is not None:
            self._extra["orders"] = self.orders

    def remaining(self, order: str, leg: str, spent: int) -> int | None:
        authorized = self.allowances.get(order, {}).get(leg)
        if authorized is None:
            return None
        percent = self.entitlement["controls"][0]["predicate"]["percent"]
        return authorized * percent // 100 - spent

    def export(self) -> dict:
        return deepcopy(self._extra)
