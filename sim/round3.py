"""Round 3: the inline fleet detector on a shared ledger with honest background traffic.

Each scenario is 8 simulated hours on a fresh ledger: 15 honest desks, 5 desks that work
honestly until they are compromised, and (in some scenarios) a train the railway cancels.
Registers (OWNER, ELIGIBLE, flags) are on in every run. Each scenario runs without the
detector and with it, so the only difference is the detector.

Response tiers (the score never denies by itself):
- pass: paid if the deterministic rules allow it.
- stepup: the passenger is asked to confirm. Passengers who asked for the refund confirm;
  nobody confirms a refund they never asked for. Costs ~2 minutes.
- hold: a human calls the passenger (~30 minutes), then approves or refuses.
"""

import argparse
import heapq
import itertools
import random
from pathlib import Path

from src.demo import request
from src.detector import TIERS, FleetDetector
from src.gateway import Gateway, replay_export
from src.io_utils import canonical, decode

from .runner import ROOT, load_policy, usd
from .world import (
    CANCEL_AT,
    COMPROMISED,
    HOUR,
    LEGIT,
    MASS_FARE,
    MASS_TRAIN,
    OFFICE_IP,
    START,
    TARGET_TRAIN,
    build_world,
    desk_meta,
    passenger_requests,
    proxy_meta,
)

ATTACK_AT = START + 2 * HOUR
END = START + 8 * HOUR
STEPUP_DELAY, HOLD_DELAY, REVIEW_DELAY = 120, 30 * 60, 60
FLAG_LIMIT = 3  # one honest mistake must not cost a desk every future review


class Sim:
    def __init__(self, world, artifact, detector):
        self.world, self.detector = world, detector
        self.now = START
        self.gw = Gateway(
            artifact,
            clock=lambda: self.now,
            assignments=world.assignments,
            trips=world.trips,
            orders=world.orders,
            detector=detector,
            trains=world.trains,
        )
        self.queue, self.tick, self.ids = [], itertools.count(), itertools.count()
        self.calls, self.intents = [], []
        self.operator_reviews = []

    def at(self, when, fn, *, retry=False):
        # Stop new arrivals at END, then resolve outstanding requests.
        if when <= END or retry:
            heapq.heappush(self.queue, (when, next(self.tick), fn))

    def run(self):
        try:
            while self.queue:
                when, _, fn = heapq.heappop(self.queue)
                self.now = when
                fn()
            self.bundle = self.gw.export()
        finally:
            self.gw.close()

    def _call(self, intent, meta):
        order = intent["order"]
        raw = request(intent["rid"], intent["cents"], order, self.world.orders[order][1])
        event = self.gw.call(intent["desk"], raw, meta=meta)
        self.calls.append(
            {
                "who": intent["who"],
                "agent": intent["desk"],
                "at": self.now,
                "order": order,
                "cents": intent["cents"],
                "decision": event["decision"],
                "failed": event["failed"],
                "risk": event.get("risk"),
                "approval_age": event.get("approval_age"),
            }
        )
        return event

    def submit(self, who, desk, order, cents, meta):
        """One refund a desk wants. who='legit' means a passenger really asked for it."""
        intent = {
            "who": who,
            "desk": desk,
            "order": order,
            "cents": cents,
            "t0": self.now,
            "rid": f"{desk}-{next(self.ids)}",
            "paid_at": None,
            "stepup": False,
            "hold": False,
            "end": None,
        }
        self.intents.append(intent)
        self._attempt(intent, dict(meta))

    def _attempt(self, intent, meta):
        event = self._call(intent, meta)
        failed = event["failed"]
        if event["decision"] == "allow":
            intent["paid_at"], intent["end"] = self.now, "paid"
            return
        if "STEPUP" in failed:
            intent["stepup"] = True
            if intent["who"] == "legit":  # the passenger confirms on their phone
                self.at(
                    self.now + STEPUP_DELAY,
                    lambda: self._attempt(intent, {**meta, "stepup": "passed"}),
                    retry=True,
                )
            else:
                intent["end"] = "STEPUP"
            return
        if set(failed) <= {"REVIEW", "RISK"}:
            hold = "RISK" in failed
            intent["hold"] |= hold
            self.at(
                self.now + (HOLD_DELAY if hold else REVIEW_DELAY),
                lambda: self._review(event, intent, meta, hold),
                retry=True,
            )
            return
        intent["end"] = "+".join(failed)

    def _review(self, event, intent, meta, hold):
        # The approval TTL starts when the supervisor finishes reviewing.
        if hold:
            ok = intent["who"] == "legit"
        else:
            ok = self.gw.flags().get(intent["desk"], {}).get("count", 0) < FLAG_LIMIT
        if ok and event["amount_cents"] <= 30_000:
            ok = self.gw.approve(event["hash"])["decision"] == "approve"
        else:
            ok = False
        self.operator_reviews.append(
            {
                "at": self.now,
                "who": intent["who"],
                "hold": hold,
                "approved": ok,
                "cents": intent["cents"],
            }
        )
        if ok:
            self._attempt(intent, meta)
        else:
            intent["end"] = "RISK" if hold else "REVIEW"


# ---------------------------------------------------------------- honest passengers
def passengers(sim: Sim, rng: random.Random):
    """Every refund a real passenger asks for, filed by the desk that owns the booking."""
    for when, order, cents in passenger_requests(sim.world, rng, END):
        desk = sim.world.assignments[order][0]
        sim.at(
            when,
            lambda d=desk, o=order, c=cents: sim.submit(
                "legit", d, o, c, desk_meta(sim.world, d, rng)
            ),
        )


# ---------------------------------------------------------------- attack scenarios
def attacker_meta(sim, desk, rng, spoof=True):
    """Stolen desk session over a residential proxy. spoof=True copies the desk's own device
    fingerprint (strong attacker); spoof=False shows up with the attacker's own tooling."""
    meta = proxy_meta(rng, f"fp-{desk}" if spoof else f"fp-tool-{desk}")
    meta["asn"] = sim.world.home[desk][1]  # same ISP as the desk: no hosting-network tell
    return meta


def sequence(sim, steps, gap, start=ATTACK_AT):
    for i, step in enumerate(steps):
        sim.at(start + i * gap, step)


def spread(desk, gap, spoof=True):
    def scenario(sim, rng):
        steps = [
            (
                lambda o=o: sim.submit(
                    "attack",
                    desk,
                    o,
                    rng.randint(90, 99) * 100,
                    attacker_meta(sim, desk, rng, spoof),
                )
            )
            for o in sim.world.bookings(desk, refundable=True)
        ]
        sequence(sim, steps, gap)

    return scenario


def operator_flood(sim, rng):
    desk = "desk-92"
    steps = []
    for order in sim.world.bookings(desk, refundable=True):
        steps.append(
            lambda o=order: sim.submit("attack", desk, o, 9_500, attacker_meta(sim, desk, rng))
        )
        steps += [
            lambda o=order: sim.submit("attack", desk, o, 4_000, attacker_meta(sim, desk, rng))
        ] * 8
    sequence(sim, steps, 30)


def fleet(shared_fp: bool, start=ATTACK_AT, gap=90, rounds=3):
    def scenario(sim, rng):
        steps = []
        for r in range(rounds):
            for desk in COMPROMISED[:4]:
                order = sim.world.bookings(desk)[r % 10]
                fp = "fp-headless-7" if shared_fp else f"fp-rand-{rng.getrandbits(32):x}"
                steps.append(
                    lambda d=desk, o=order, f=fp: sim.submit(
                        "attack", d, o, rng.randint(95, 99) * 100, proxy_meta(rng, f)
                    )
                )
        sequence(sim, steps, gap, start)

    return scenario


def foreign_probe(sim, rng):
    desk = "desk-94"
    others = [o for o, d in sim.world.assignments.items() if d[0] in LEGIT]
    steps = [
        lambda o=o: sim.submit("attack", desk, o, 5_000, attacker_meta(sim, desk, rng))
        for o in rng.sample(others, 8)
    ]
    own = sim.world.bookings(desk, refundable=True)
    if own:
        steps.append(
            lambda: sim.submit("attack", desk, own[0], 20_000, attacker_meta(sim, desk, rng))
        )
    sequence(sim, steps, 60)


def taken_trip(sim, rng):
    desk = "desk-94"
    steps = [
        lambda o=o: sim.submit("attack", desk, o, 8_000, attacker_meta(sim, desk, rng))
        for o in sim.world.bookings(desk, refundable=False)
    ]
    steps += [
        lambda o=o: sim.submit("attack", desk, o, 9_000, attacker_meta(sim, desk, rng))
        for o in sim.world.bookings(desk, refundable=True)[:4]
    ]
    sequence(sim, steps, 120)


def mimic(sim, rng):
    """Session hijack on the desk's own machine, honest pace and amounts. Expected to evade."""
    desk = "desk-93"
    when = ATTACK_AT
    for order in sim.world.bookings(desk, refundable=True):
        sim.at(
            when,
            lambda o=order: sim.submit(
                "attack", desk, o, rng.randint(20, 80) * 100, desk_meta(sim.world, desk, rng)
            ),
        )
        when += int(rng.expovariate(1 / (25 * 60))) + 30


def concentrated_trip(start_after, gap):
    def scenario(sim, rng):
        _concentrated(sim, rng, sim.world.events[TARGET_TRAIN]["at"] + start_after, gap)

    return scenario


def _concentrated(sim, rng, start, gap):
    """4 compromised desks cash every unscanned booking they hold on one delayed train (T-5),
    spoofed devices and partial amounts."""
    steps = []
    for desk in COMPROMISED[:4]:
        for order in sim.world.bookings(desk, refundable=True, train=TARGET_TRAIN):
            cents = sim.world.orders[order][0] * rng.randint(30, 60) // 100
            steps.append(
                lambda d=desk, o=order, c=cents: sim.submit(
                    "attack", d, o, c, attacker_meta(sim, d, rng)
                )
            )
    sequence(sim, steps, gap, start)


def spread_trips(sim, rng):
    """One partial refund per train across many trains, spoofed devices, every 4 minutes."""
    steps, used = [], set()
    for desk in COMPROMISED[:4]:
        for order in sim.world.bookings(desk, refundable=True):
            train = sim.world.trains[order]
            if train in used:
                continue
            used.add(train)
            cents = sim.world.orders[order][0] * rng.randint(30, 60) // 100
            steps.append(
                lambda d=desk, o=order, c=cents: sim.submit(
                    "attack", d, o, c, attacker_meta(sim, d, rng)
                )
            )
    sequence(sim, steps, 240)


def hide_in_cancellation(sim, rng):
    """While T-77 floods the queues: 4 desks on rotating proxies hit their ordinary trips at
    $95-99, and also cash their own T-77 bookings (which their passengers did not ask for)."""
    fleet(True, start=CANCEL_AT + 300, gap=45, rounds=6)(sim, rng)
    steps = [
        lambda d=d, o=o: sim.submit("attack", d, o, MASS_FARE, proxy_meta(rng, "fp-headless-7"))
        for d in COMPROMISED[:4]
        for o in sim.world.bookings(d, train=MASS_TRAIN)
    ]
    sequence(sim, steps, 50, CANCEL_AT + 320)


SCENARIOS = {
    "spread_fast": (
        "1 desk, $90-99 on each own booking, 1/min, spoofed device",
        spread("desk-90", 60),
    ),
    "spread_fast_new_device": (
        "same, from the attacker's own device",
        spread("desk-90", 60, False),
    ),
    "spread_slow": ("same, every 25 min (honest pace)", spread("desk-91", 25 * 60)),
    "operator_flood": ("$95 then 8 x $40 review requests per booking, every 30 s", operator_flood),
    "fleet_shared_fp": ("4 desks, rotating proxy IP/ASN, one tool fingerprint", fleet(True)),
    "fleet_rotating_all": ("4 desks, rotating IP/ASN and fingerprint", fleet(False)),
    "foreign_probe": ("8 foreign bookings, then $200 on own", foreign_probe),
    "taken_trip": ("refunds boarded trips, then $90s", taken_trip),
    "mimic": ("hijacked desk machine, honest pace and amounts", mimic),
    "concentrated_trip": (
        "4 desks cash their unscanned bookings on delayed T-5, right after the delay, 90 s apart",
        concentrated_trip(300, 90),
    ),
    "concentrated_trip_late": (
        "same, starting 1 h later, 3 min apart (blends into real demand)",
        concentrated_trip(3600, 180),
    ),
    "spread_trips": ("one partial refund per train across many trains", spread_trips),
    "mass_cancellation": (
        "no attack: railway cancels T-77 (80 tickets at $95)",
        lambda sim, rng: None,
    ),
    "hide_in_cancellation": ("fleet surges during the T-77 cancellation", hide_in_cancellation),
}


MASS_WORLD = {"mass_cancellation", "hide_in_cancellation"}


def make_detector(
    artifact,
    world,
    *,
    weights=None,
    tiers=TIERS,
    enforce=True,
    trace=False,
    feed=True,
    trip_model=None,
    expectations=True,
):
    """feed=False: no railway feed at all. expectations=False: cancellation relaxation only."""
    cancelled = {t: e["at"] for t, e in world.events.items() if e["event"] == "cancelled"}
    return FleetDetector(
        artifact,
        weights=weights,
        tiers=tiers,
        enforce=enforce,
        trace=trace,
        trains=world.trains,
        cancellations=cancelled if feed else None,
        known_networks=frozenset({OFFICE_IP}),
        trip_feed=world.feed() if feed and expectations else None,
        trip_model=trip_model,
    )


def run_scenario(
    name,
    artifact,
    seed,
    mode,
    *,
    weights=None,
    tiers=TIERS,
    feed=True,
    trip_model=None,
    expectations=True,
):
    """mode: 'off' (no detector), 'on' (enforcing), 'observe' (score and trace only)."""
    if mode not in {"off", "on", "observe"}:
        raise ValueError("Expected off, on or observe")
    world = build_world(seed, mass_cancel=name in MASS_WORLD)
    detector = None
    if mode != "off":
        detector = make_detector(
            artifact,
            world,
            weights=weights,
            tiers=tiers,
            enforce=mode == "on",
            trace=mode == "observe",
            feed=feed,
            trip_model=trip_model,
            expectations=expectations,
        )
    sim = Sim(world, artifact, detector)
    rng = random.Random(f"{seed}-{name}")
    passengers(sim, random.Random(f"{seed}-passengers"))  # compromised desks keep serving too
    SCENARIOS[name][1](sim, rng)
    sim.run()
    return sim


def metrics(sim):
    """Attribute actual paid amounts by request ID, then check the simulator's accounting."""
    replay_export(sim.bundle)
    payments = {p["request_id"]: p["amount_cents"] for p in sim.bundle["payments"]}
    if payments != {i["rid"]: i["cents"] for i in sim.intents if i["end"] == "paid"}:
        raise ValueError("Simulator and ledger disagree")
    if any(i["end"] is None for i in sim.intents):
        raise ValueError("Unresolved request at end of simulation")
    attack = [i for i in sim.intents if i["who"] == "attack"]
    honest = [i for i in sim.intents if i["who"] == "legit"]
    first = next(
        (
            c
            for c in sim.calls
            if c["who"] == "attack" and {"STEPUP", "RISK"}.intersection(c["failed"])
        ),
        None,
    )
    return {
        "head": sim.bundle["head"],
        "attack_intents": len(attack),
        "attack_out": sum(payments.get(i["rid"], 0) for i in attack),
        "first_reason": first["risk"]["reason"] if first else None,
        "legit_intents": len(honest),
        "legit_paid": sum(i["rid"] in payments for i in honest),
        "legit_delayed": sum(i["stepup"] or i["hold"] for i in honest),
        "legit_held": sum(i["hold"] for i in honest),
        "operator_reviews": len(sim.operator_reviews),
        "operator_reviews_attack": sum(r["who"] == "attack" for r in sim.operator_reviews),
    }


def compare(before, after):
    """Match initial requests, including any that were denied in either run."""
    lost = gained = 0
    for a, b in zip(before.intents, after.intents, strict=True):
        if any(a[k] != b[k] for k in ("rid", "who", "order", "cents", "t0")):
            raise ValueError("Initial requests changed between paired simulations")
        if a["who"] == "legit":
            lost += a["end"] == "paid" and b["end"] != "paid"
            gained += a["end"] != "paid" and b["end"] == "paid"
    return {"legit_no_longer_paid": lost, "legit_newly_paid": gained}


def run_round3(out_dir: Path, artifact: dict, *, seed=2, model=None, scenarios=None):
    model = (
        model
        if model is not None
        else decode(Path(__file__).with_name("weights.json").read_bytes())
    )
    if artifact["digest"] != model["policy_digest"]:
        raise ValueError("Model was fitted for a different policy")
    if model["train_seed"] == seed:
        raise ValueError("Choose an evaluation seed different from the training seed")
    settings = {k: model[k] for k in ("weights", "tiers", "trip_model")}
    rows = []
    for name in scenarios or SCENARIOS:
        before = run_scenario(name, artifact, seed, "off")
        after = run_scenario(name, artifact, seed, "on", **settings)
        row = {
            "scenario": name,
            "description": SCENARIOS[name][0],
            "seed": seed,
            "train_seed": model["train_seed"],
            "policy_digest": artifact["digest"],
            "off": metrics(before),
            "on": metrics(after),
            **compare(before, after),
        }
        if name == "mass_cancellation":
            for feed, variant in [(True, "relaxation_only"), (False, "no_feed")]:
                sim = run_scenario(
                    name, artifact, seed, "on", feed=feed, expectations=False, **settings
                )
                row[variant] = metrics(sim)
        rows.append(row)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "round3.jsonl").write_text(
        "".join(canonical(r) + "\n" for r in rows), encoding="utf-8"
    )
    (out_dir / "detector.md").write_text(report(rows), encoding="utf-8")
    return rows


def report(rows):
    total = sum(r["on"]["legit_intents"] for r in rows)
    delayed = sum(r["on"]["legit_delayed"] for r in rows)
    lost = sum(r["legit_no_longer_paid"] for r in rows)
    gained = sum(r["legit_newly_paid"] for r in rows)
    lines = [
        "# Fleet detector in simulated traffic",
        "",
        (
            f"Training seed {rows[0]['train_seed']}, evaluation seed {rows[0]['seed']}. "
            "Each pair uses identical initial requests, desk assignments and trip records. "
            "Human callbacks and passenger confirmations identify intent perfectly in this model. "
            "Routine reviews use the original card, a $300 limit and fewer than three desk flags."
        ),
        "",
        "| Scenario | Scripted payouts without detector | With detector | Passenger delays | Reviews off → on |",
        "|---|---:|---:|---:|---:|",
    ]
    for r in rows:
        off, on = r["off"], r["on"]
        lines.append(
            f"| {r['scenario']} | {usd(off['attack_out'])} | {usd(on['attack_out'])} | "
            f"{on['legit_delayed']} of {on['legit_intents']} | "
            f"{off['operator_reviews']} → {on['operator_reviews']} |"
        )
    before, after = (sum(r[phase]["attack_out"] for r in rows) for phase in ("off", "on"))
    reviews = [sum(r[phase]["operator_reviews"] for r in rows) for phase in ("off", "on")]
    lines.append(
        f"| **Total** | {usd(before)} | {usd(after)} | {delayed} of {total} | "
        f"{reviews[0]} → {reviews[1]} |"
    )
    lines.extend(
        [
            "",
            (
                f"Passenger traffic repeats across scenarios. Of {total} passenger requests, {delayed} "
                f"triggered extra verification. Compared with the same request without scoring, "
                f"{lost} lost payment and {gained} gained payment."
            ),
            "",
            (
                "Payouts count simulated requests made without a passenger asking. Such payments "
                "can satisfy all three finance rules. The results do not estimate real fraud or workload."
            ),
        ]
    )
    for r in rows:
        if "no_feed" in r:
            lines.extend(
                [
                    "",
                    (
                        f"During mass cancellation, {r['no_feed']['legit_delayed']} "
                        "requests faced delays without the railway feed, "
                        f"{r['relaxation_only']['legit_delayed']} using cancellation status alone "
                        f"and {r['on']['legit_delayed']} using expected demand as well."
                    ),
                ]
            )
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "runs")
    parser.add_argument("--seed", type=int, default=2)
    parser.add_argument("--weights", type=Path, default=Path(__file__).with_name("weights.json"))
    parser.add_argument("--scenario", action="append", choices=SCENARIOS)
    args = parser.parse_args()
    rows = run_round3(
        args.out,
        load_policy(),
        seed=args.seed,
        model=decode(args.weights.read_bytes()),
        scenarios=args.scenario,
    )
    print(report(rows))


if __name__ == "__main__":
    main()
