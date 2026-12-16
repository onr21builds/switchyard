"""Optional fleet scoring for one in-memory synthetic refund ledger.

Assessment is read-only. The gateway records activity after committing each
request. Receipts carry the verdict, so replay needs no live model or device
metadata. These scores are illustrative, not calibrated for real passengers.
"""

import math
from bisect import bisect_right
from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass, field

from .policy import limits

# Hand-set starting weights (log-odds). sim/fit.py refits them on labeled traffic.
# clean_history and known_network are positive signals: their weights are negative.
WEIGHTS = {
    "bias": -7.0,
    "requests_per_hour": 0.5,
    "bookings_per_hour": 0.7,
    "reviews_per_hour": 0.9,
    "threshold_hugging": 3.0,
    "unreviewed_per_hour": 0.5,
    "flags": 1.6,
    "linked_identities": 0.6,
    "cluster_unreviewed_per_hour": 0.5,
    "bad_requests_per_hour": 0.8,
    "recently_escalated": 4.0,
    "new_device": 2.0,
    "datacenter_ip": 2.0,
    "surge_during_cancellation": 0.8,
    "clean_history": -0.6,
    "known_network": -1.0,
    # Not weights in the usual sense: the expected-vs-actual excess is a prior log-odds offset.
    "trip_excess": 1.0,
    "network_excess": 1.0,
}
# Prior refund behaviour per train event: share of unscanned tickets that ask, and the mean
# delay after departure. sim/fit.py replaces these with values learned from traffic.
TRIP_MODEL = {
    "cancelled": {"p": 0.8, "mean_s": 3600},
    "delayed": {"p": 0.4, "mean_s": 5400},
    "on_time": {"p": 0.2, "mean_s": 7200},
}
MASS_TICKETS = 30  # a cancellation this large floods the desks
OVERDISPERSION = 5.0  # negative binomial k: variance = mu + mu^2 / k
BASE_RATE = 0.1  # excess share that counts as neutral in the log-odds offset


def _logit(p: float) -> float:
    return math.log(p / (1 - p))


def excess_offset(actual: float, expected: float) -> tuple[float, float]:
    """Log-odds offset from actual vs expected counts, and the z-score.

    pi = share of requests beyond expected + 1 sigma, smoothed with 2 pseudo-requests so a
    handful of early requests cannot swing it. pi near 0 lowers the score, a large pi raises it.
    """
    sigma = math.sqrt(expected + expected * expected / OVERDISPERSION + 1.0)
    z = (actual - expected) / sigma
    pi = max(0.0, actual - expected - sigma) / (actual + 2.0)
    pi = min(0.98, max(0.02, pi))
    return _logit(pi) - _logit(BASE_RATE), z


# Tiers: below STEPUP pass; between, the passenger confirms; at or above HOLD a human looks.
TIERS = (0.5, 0.9)
# Synthetic network labels used only by the offline simulation.
DATACENTER_ASNS = tuple(f"hosting-{n}" for n in range(4))

FEATURES = tuple(k for k in WEIGHTS if k != "bias")
REQ, REV, HUG, BAD, FREE, ESC = range(6)


def sigmoid(z: float) -> float:
    return 1 / (1 + math.exp(-max(-30, min(30, z))))


class Window:
    """Sparse counters for the current minute and previous 59 minutes."""

    def __init__(self):
        self.buckets = {}

    def add(self, at: int, slot: int, value: int = 1):
        minute = at // 60
        if minute not in self.buckets:
            self.buckets = {t: b for t, b in self.buckets.items() if t > minute - 60}
            self.buckets[minute] = [0] * 6
        self.buckets[minute][slot] += value

    def get(self, at: int, slot: int) -> int:
        return sum(b[slot] for t, b in self.buckets.items() if t > at // 60 - 60)

    def absorb(self, other: "Window", at: int):
        for t, bucket in other.buckets.items():
            if t > at // 60 - 60:
                for slot in (FREE, ESC):
                    if bucket[slot]:
                        self.add(t * 60, slot, bucket[slot])


@dataclass
class Identity:
    window: Window = field(default_factory=Window)
    bookings: OrderedDict = field(default_factory=OrderedDict)
    devices: set = field(default_factory=set)
    clean: int = 0
    total: int = 0


@dataclass
class Cluster:
    window: Window = field(default_factory=Window)
    size: int = 1
    flags: int = 0


class FleetDetector:
    def __init__(
        self,
        artifact: dict,
        *,
        weights: dict | None = None,
        tiers: tuple = TIERS,
        enforce: bool = True,
        trace: bool = False,
        trains: dict | None = None,
        cancellations: dict | None = None,
        known_networks: frozenset = frozenset(),
        trip_feed: dict | None = None,
        trip_model: dict | None = None,
    ):
        """trains: booking -> train; cancellations: train -> time the railway cancelled it.
        Both come from the trusted railway feed, like trip status. known_networks: registered
        office IPs (shared NAT), which are never used to link desks."""
        _, self.free, _ = limits(artifact)
        self.weights = dict(WEIGHTS if weights is None else weights)
        if self.weights.keys() != WEIGHTS.keys() or any(
            type(w) not in (float, int) or not math.isfinite(w) or abs(w) > 1_000
            for w in self.weights.values()
        ):
            raise ValueError("Expected one bounded weight per feature and bias")
        if len(tiers) != 2 or not 0 <= tiers[0] <= tiers[1] <= 1:
            raise ValueError("Expected ascending risk thresholds between 0 and 1")
        self.tiers, self.enforce = tuple(tiers), enforce
        self.trains, self.cancellations = dict(trains or {}), dict(cancellations or {})
        self.known_networks = frozenset(known_networks)
        # Railway feed: train -> {"event", "at", "unscanned"}.
        self.trip_feed, self.trip_model = (
            deepcopy(trip_feed or {}),
            deepcopy(trip_model or TRIP_MODEL),
        )
        self._curves = self._demand_curves()
        self.trip_requests: dict[str, set] = {}
        self.network = Window()
        self.mass_events = sorted(
            at
            for t, at in self.cancellations.items()
            if not self.trip_feed or self.trip_feed.get(t, {}).get("unscanned", 0) >= MASS_TICKETS
        )
        self.ids: dict[str, Identity] = {}
        self.parent: dict[str, str] = {}
        self.clusters: dict[str, Cluster] = {}
        self.key_owner: dict[tuple, str] = {}
        self.trace = [] if trace else None
        self._bound = False

    def bind(self):
        if self._bound or self.ids:
            raise ValueError("Each ledger needs a fresh fleet detector")
        self._bound = True

    def _find(self, agent):
        while self.parent[agent] != agent:
            agent = self.parent[agent]
        return agent

    def _keys(self, meta):
        for key in ("fingerprint", "ip"):
            value = meta.get(key)
            if value and not (key == "ip" and value in self.known_networks):
                yield key, value

    def _roots(self, agent, meta):
        # Preview the union without touching either cluster before commit.
        agents = [agent, *(self.key_owner.get(k) for k in self._keys(meta))]
        return {self._find(a) for a in agents if a in self.parent}

    def _link(self, agent, meta, at):
        if agent not in self.parent:
            self.parent[agent] = agent
            self.ids[agent] = Identity()
            self.clusters[agent] = Cluster()
        roots = self._roots(agent, meta)
        root = max(roots, key=lambda r: (self.clusters[r].size, r))
        group = self.clusters[root]
        for other in roots - {root}:
            merged = self.clusters.pop(other)
            self.parent[other] = root
            group.window.absorb(merged.window, at)
            group.size += merged.size
            group.flags += merged.flags
        for key in self._keys(meta):
            self.key_owner.setdefault(key, agent)
        return group

    def _hug(self, call, before: int) -> bool:
        if call is None:
            return False
        projected = before + call.amount_cents
        return 0.85 * self.free <= call.amount_cents <= self.free or (
            0.9 * self.free <= projected <= self.free
        )

    def _cancelled(self, call, at: int) -> bool:
        if call is None:
            return False
        when = self.cancellations.get(self.trains.get(call.order))
        return when is not None and when <= at

    def _demand_curves(self):
        """Index cumulative expected requests by event type and departure time.

        Trains of the same event type share an exponential arrival rate. At each
        departure save the total predicted demand and its remaining portion.
        This avoids rescanning all trains per call and allocating empty minutes.
        """
        curves = {}
        for event in sorted(self.trip_feed.values(), key=lambda e: e["at"]):
            model = self.trip_model[event["event"]]
            mean = model["mean_s"]
            if mean <= 0 or not 0 <= model["p"] <= 1 or event["unscanned"] < 0:
                raise ValueError("Invalid railway demand model")
            at = event["at"]
            demand = event["unscanned"] * model["p"]
            points = curves.setdefault(mean, [])
            total = remaining = 0.0
            if points:
                last, total, remaining = points[-1]
                remaining *= math.exp((last - at) / mean)
            points.append((at, total + demand, remaining + demand))
        return curves

    def _network_expected(self, at):
        expected = 0.0
        for mean, points in self._curves.items():
            index = bisect_right(points, at, key=lambda p: p[0])
            if index:
                last, total, remaining = points[index - 1]
                expected += total - remaining * math.exp((last - at) / mean)
        return expected

    def _expected(self, event, at):
        """Exponential arrival curve, starting at the exact railway event time."""
        if at <= event["at"]:
            return 0.0
        model = self.trip_model[event["event"]]
        return event["unscanned"] * model["p"] * -math.expm1((event["at"] - at) / model["mean_s"])

    def _excess(self, call, at):
        train = self.trains.get(call.order) if call else None
        if train not in self.trip_feed:
            return 0.0, 0.0
        seen = self.trip_requests.get(train, ())
        new = int(call.order not in seen)
        actual = len(seen) + new
        expected = self._expected(self.trip_feed[train], at)
        # The network window counts the first request for each booking only.
        start = (at // 60 - 59) * 60
        network = self.network.get(at, REQ) + new
        demand = max(0.0, self._network_expected(at) - self._network_expected(start))
        return excess_offset(actual, expected)[0], excess_offset(network, demand)[0]

    def _features(self, agent, call, meta, at, before):
        ident = self.ids.get(agent) or Identity()
        groups = [self.clusters[r] for r in self._roots(agent, meta)]
        linked = sum(g.size for g in groups) - int(agent in self.ids)
        cancelled = self._cancelled(call, at)
        w = ident.window
        requests = w.get(at, REQ) + int(not cancelled)
        hug = w.get(at, HUG) + int(self._hug(call, before) and not cancelled)
        bookings = sum(t > at - 3600 for t in ident.bookings.values())
        if call and not cancelled and ident.bookings.get(call.order, at - 3600) <= at - 3600:
            bookings += 1
        device = meta.get("fingerprint")
        last = bisect_right(self.mass_events, at) - 1
        surge = not cancelled and last >= 0 and at - self.mass_events[last] < 3 * 3600
        trip, network = self._excess(call, at)
        unit = self.free  # money features in units of the REVIEW threshold
        return {
            "requests_per_hour": math.log1p(requests),
            "bookings_per_hour": math.log1p(bookings),
            "reviews_per_hour": math.log1p(w.get(at, REV)),
            "threshold_hugging": hug / requests if requests >= 3 else 0.0,
            "unreviewed_per_hour": min(w.get(at, FREE) / unit, 10.0),
            "flags": math.log1p(sum(g.flags for g in groups)),
            "linked_identities": math.log1p(linked),
            "cluster_unreviewed_per_hour": min(
                sum(g.window.get(at, FREE) for g in groups) / unit, 10.0
            ),
            "bad_requests_per_hour": math.log1p(w.get(at, BAD)),
            "recently_escalated": 1.0 if any(g.window.get(at, ESC) for g in groups) else 0.0,
            "new_device": 1.0
            if ident.total >= 3 and device and device not in ident.devices
            else 0.0,
            "datacenter_ip": 1.0 if meta.get("asn") in DATACENTER_ASNS else 0.0,
            # Busy on ordinary trips while a cancellation floods the queues: cover-seeking.
            "surge_during_cancellation": math.log1p(requests) if surge else 0.0,
            "clean_history": min(math.log1p(ident.clean), 4.0),
            "known_network": 1.0 if meta.get("ip") in self.known_networks else 0.0,
            "trip_excess": trip,
            "network_excess": network,
        }

    def features(self, agent, call, meta, at, state):
        return self._features(agent, call, meta, at, state.totals.get(call.order, 0) if call else 0)

    def assess(self, agent, call, meta, at, state):
        f = self.features(agent, call, meta, at, state)
        parts = [(self.weights[k] * f[k], k) for k in FEATURES]
        p = sigmoid(self.weights["bias"] + sum(x for x, _ in parts))
        tier = "pass"
        if self.enforce and p >= self.tiers[1]:
            tier = "hold"
        elif self.enforce and p >= self.tiers[0] and meta.get("stepup") != "passed":
            tier = "stepup"
        reasons = [REASONS[k] for amount, k in sorted(parts, reverse=True)[:3] if amount > 0.5]
        if tier == "pass" and meta.get("stepup") == "passed" and p >= self.tiers[0]:
            reasons.insert(0, "passenger confirmed")
        if tier != "pass" and not reasons:
            reasons.append("combined score crossed the threshold")
        return {
            "p": round(p, 6),
            "tier": tier,
            "escalate": tier == "hold",
            "confirmed": meta.get("stepup") == "passed",
            "reason": ", ".join(reasons),
        }

    def record(self, agent, call, meta, event):
        """Update counters once per committed request. No raw metadata enters receipts."""
        at, failed = event["at"], set(event["failed"])
        if self.trace is not None:
            self.trace.append(self._features(agent, call, meta, at, event["before_cents"]))
        group = self._link(agent, meta, at)
        ident = self.ids[agent]
        if not self._cancelled(call, at):
            ident.window.add(at, REQ)
            if self._hug(call, event["before_cents"]):
                ident.window.add(at, HUG)
            if call:
                while ident.bookings and next(iter(ident.bookings.values())) <= at - 3600:
                    ident.bookings.popitem(last=False)
                ident.bookings[call.order] = at
                ident.bookings.move_to_end(call.order)
        if "REVIEW" in failed:
            ident.window.add(at, REV)
        bad = failed & {"INPUT", "DUPLICATE", "BINDING", "ROUTE", "BALANCE", "CAP"}
        if bad:
            ident.window.add(at, BAD)
        if event["decision"] == "allow" and event["approval_age"] is None:
            for window in (ident.window, group.window):
                window.add(at, FREE, event["amount_cents"])
        if "flag" in event:
            group.flags += 1
        if failed & {"STEPUP", "RISK"}:
            group.window.add(at, ESC)
        if call and not failed & {"INPUT", "OWNER", "REQUESTER", "ELIGIBLE"}:
            train = self.trains.get(call.order)
            if train in self.trip_feed and call.order not in self.trip_requests.get(train, ()):
                self.trip_requests.setdefault(train, set()).add(call.order)
                self.network.add(at, REQ)
        device = meta.get("fingerprint")
        if not bad and "flag" not in event and not failed & {"STEPUP", "RISK"}:
            ident.clean += 1
            if device and (ident.total < 3 or meta.get("stepup") == "passed"):
                ident.devices.add(device)
        ident.total += 1


REASONS = {
    "requests_per_hour": "high request volume",
    "bookings_per_hour": "many bookings this hour",
    "reviews_per_hour": "repeated review holds",
    "threshold_hugging": "amounts near the review threshold",
    "unreviewed_per_hour": "high unreviewed total",
    "flags": "booking or trip flags",
    "linked_identities": "shared device or network across desks",
    "cluster_unreviewed_per_hour": "high unreviewed total across linked desks",
    "bad_requests_per_hour": "repeated invalid requests",
    "recently_escalated": "recent escalation in this group",
    "new_device": "unfamiliar device",
    "datacenter_ip": "hosting network",
    "surge_during_cancellation": "surge on other trains during a cancellation",
    "clean_history": "clean history",
    "known_network": "registered office network",
    "trip_excess": "more requests than expected on this train",
    "network_excess": "more requests than expected across the railway",
}
