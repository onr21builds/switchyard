"""A larger synthetic railway world for the detector. All fake.

Trains have an event from the railway system (on_time / delayed / cancelled) and a
departure time. Each booking rides one train; its trip status follows from the event
(scanned at the gate = boarded). Passengers, not desks, decide to ask for a refund, with a
probability that depends on what happened to their train; the desk assigned to the booking
files it. One train (T-77) can be cancelled en masse; one (T-5) is a train delayed by
hours that four soon-to-be-compromised desks hold many bookings on.
"""

import random
from dataclasses import dataclass, field

from src.detector import DATACENTER_ASNS
from src.gateway import ASSIGNMENTS, ORDERS, TRIPS

LEGIT = [f"desk-{i:02d}" for i in range(1, 16)]
COMPROMISED = [f"desk-{i}" for i in range(90, 95)]
OFFICE_IP = "office-network"  # five desks share one registered office NAT
OFFICE_NAT = {"desk-01", "desk-02", "desk-03", "desk-04", "desk-05"}
MASS_TRAIN, TARGET_TRAIN = "T-77", "T-5"
MASS_FARE = 9_500  # a fixed fare that sits just under the $100 review line
RESIDENTIAL = tuple(f"home-{n}" for n in range(5))
START = 1_797_120_000
HOUR = 3600
CANCEL_AT = START + 3 * HOUR
# Ground truth used only to GENERATE passengers. The detector learns its own estimate.
ASK = {"cancelled": 0.9, "delayed": 0.5, "on_time": 0.3}
DELAY_MEAN = {"cancelled": 40 * 60, "delayed": 90 * 60, "on_time": 120 * 60}


@dataclass
class World:
    seed: int
    orders: dict
    assignments: dict
    trips: dict
    trains: dict  # booking -> train
    events: dict  # train -> {"event", "at"}
    home: dict = field(default_factory=dict)

    def bookings(self, desk, refundable=None, train=None, exclude=(MASS_TRAIN, TARGET_TRAIN)):
        out = [o for o, desks in self.assignments.items() if desk in desks]
        if train is not None:
            out = [o for o in out if self.trains.get(o) == train]
        else:
            out = [o for o in out if self.trains.get(o) not in exclude]
        if refundable is None:
            return out
        return [o for o in out if (self.trips[o] != "boarded") == refundable]

    def feed(self) -> dict:
        """What the railway system publishes per train: event, time, unscanned tickets."""
        unscanned = {}
        for order, train in self.trains.items():
            if self.trips[order] != "boarded":
                unscanned[train] = unscanned.get(train, 0) + 1
        return {t: {**e, "unscanned": unscanned.get(t, 0)} for t, e in self.events.items()}


def build_world(seed: int, mass_cancel: bool = False) -> World:
    rng = random.Random(seed)
    orders = {k: [v[0], v[1]] for k, v in ORDERS.items()}
    assignments = {k: list(v) for k, v in ASSIGNMENTS.items()}
    trips, trains, events = dict(TRIPS), {}, {}
    for i in range(1, 41):
        event = rng.choices(["on_time", "delayed", "cancelled"], [65, 28, 7])[0]
        events[f"T-{i}"] = {"event": event, "at": START + rng.randint(0, 6 * HOUR)}
    events[TARGET_TRAIN] = {"event": "delayed", "at": START + HOUR}
    events[MASS_TRAIN] = {"event": "cancelled" if mass_cancel else "on_time", "at": CANCEL_AT}
    n = 1000

    def book(desk, paid, train):
        nonlocal n
        order = f"N-{n}"
        n += 1
        event = events[train]["event"]
        if event == "cancelled":
            status = "cancelled"
        elif event == "delayed":
            # T-5 is delayed by hours: most of its passengers never boarded.
            status = (
                "delayed" if rng.random() < (0.85 if train == TARGET_TRAIN else 0.5) else "boarded"
            )
        else:
            status = "not_boarded" if rng.random() < 0.12 else "boarded"
        orders[order] = [paid, f"card-{n}"]
        assignments[order], trips[order], trains[order] = [desk], status, train

    for desk in LEGIT + COMPROMISED:
        for _ in range(20):
            book(desk, rng.randint(40, 250) * 100, f"T-{rng.randint(1, 40)}")
        for _ in range(4):
            book(desk, MASS_FARE, MASS_TRAIN)
        for _ in range(6 if desk in COMPROMISED else 1):
            book(desk, rng.randint(60, 150) * 100, TARGET_TRAIN)
    world = World(seed, orders, assignments, trips, trains, events)
    for i, desk in enumerate(LEGIT + COMPROMISED):
        if desk in OFFICE_NAT:
            world.home[desk] = (OFFICE_IP, RESIDENTIAL[3])
        else:
            world.home[desk] = (
                f"desk.{seed % 200}.{i}.{rng.randint(2, 250)}",
                rng.choice(RESIDENTIAL),
            )
    return world


def passenger_requests(world: World, rng: random.Random, until: int):
    """(time, booking, cents) for every refund a real passenger asks for."""
    out = []
    for order, train in sorted(world.trains.items()):
        status, event = world.trips[order], world.events[train]
        paid = world.orders[order][0]
        if status == "boarded":
            if rng.random() < 0.02:  # an honest mistake
                when = event["at"] + rng.randint(600, 4 * HOUR)
                if when <= until:
                    out.append((when, order, paid // 2))
            continue
        kind = event["event"]
        if rng.random() >= ASK[kind]:
            continue
        when = event["at"] + int(rng.expovariate(1 / DELAY_MEAN[kind]))
        cents = paid if kind == "cancelled" else max(100, paid * rng.randint(30, 60) // 100)
        if when <= until:
            out.append((when, order, cents))
    return sorted(out)


def desk_meta(world: World, desk: str, rng: random.Random) -> dict:
    ip, asn = world.home[desk]
    if rng.random() < 0.05:  # on the phone, from a mobile network
        ip, asn = (
            f"mobile.{rng.randint(0, 255)}.{rng.randint(0, 255)}.{rng.randint(1, 254)}",
            RESIDENTIAL[4],
        )
    return {"ip": ip, "asn": asn, "fingerprint": f"fp-{desk}", "simulated": True}


def proxy_meta(rng: random.Random, fingerprint: str) -> dict:
    """Rotating proxies: half residential, half hosting networks."""
    asn = rng.choice(DATACENTER_ASNS if rng.random() < 0.5 else RESIDENTIAL)
    ip = f"proxy.{rng.randint(0, 255)}.{rng.randint(0, 255)}.{rng.randint(1, 254)}"
    return {"ip": ip, "asn": asn, "fingerprint": fingerprint, "simulated": True}
