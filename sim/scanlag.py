"""Offline comparison of refund timing with delayed boarding scans.

Run with `python -m sim.scanlag`. Gates check validity immediately, but scans reach
the ledger up to 25 minutes later. A train's scans are final 30 minutes after departure.
The last comparison assumes a connected gate that waits for a committed scan.
"""

import heapq
import itertools
import random
from contextlib import closing
from pathlib import Path

from src.demo import SOURCE, request
from src.gateway import Gateway, replay_export
from src.policy import compile_policy, compile_ticket_policy

MIN = 60
LAG, FINAL = 25 * MIN, 30 * MIN
N = 20
MODES = (
    "scans only",
    "+ void",
    "+ void + wait",
    "+ void + wait + consent",
    "all three with online gate",
)
HONEST = ("cancel_self", "cancel_desk", "no_show")
COHORTS = (
    *HONEST,
    "rider",
    "refund_then_board",
    "board_then_claim",
    "desk_voids_real",
    "board_then_cancel",
)


def _tickets(count: int) -> dict | None:
    if not count:
        return None
    source = SOURCE.with_name("tickets.txt").read_text(encoding="utf-8")
    policy = compile_ticket_policy(source)
    if [rule["id"] for rule in policy["rules"]] != ["VOID", "WAIT", "CONSENT"]:
        raise ValueError("scan-lag comparison needs all three ticket rules")
    if count == 3:
        return policy
    return compile_ticket_policy("\n".join(rule["quote"] for rule in policy["rules"][:count]))


def run(mode: int, seed: int = 3, *, passengers: int = N) -> dict:
    """Modes 0–3 add one ticket rule at a time. Mode 4 also records boarding at admission."""
    if type(mode) is not int or not 0 <= mode < len(MODES):
        raise ValueError("expected a scan-lag comparison mode from 0 to 4")
    if type(passengers) is not int or passengers < 1:
        raise ValueError("expected a positive number of passengers per scenario")
    online = mode == 4
    tickets = _tickets(3 if online else mode)
    rng = random.Random(seed)
    orders, trains, departures, who = {}, {}, {}, {}
    for n in range(len(COHORTS) * passengers):
        order = f"N-{2000 + n}"
        orders[order] = [rng.randint(40, 95) * 100, f"card-{n}"]
        trains[order] = f"T-{n % 10 + 1}"
        who[order] = COHORTS[n // passengers]
    for train in sorted(set(trains.values())):
        dep = 2 * 3600 + rng.randint(0, 4 * 3600)
        departures[train] = [dep, dep + FINAL]

    # A stable insertion index resolves ties. Each order has at most one refund.
    queue, first, boarded = [], {}, set()
    index = itertools.count()

    def schedule(at, order, action):
        heapq.heappush(queue, (at, next(index), order, action))

    for order, kind in who.items():
        dep, _ = departures[trains[order]]
        if kind in ("cancel_self", "cancel_desk"):
            schedule(dep - rng.randint(10, 120) * MIN, order, "refund")
        elif kind == "no_show":
            schedule(dep + rng.randint(5, 90) * MIN, order, "refund")
        elif kind == "rider":
            schedule(dep - rng.randint(1, 15) * MIN, order, "board")
        else:
            offset = {
                "refund_then_board": -30,
                "board_then_claim": 2,
                "desk_voids_real": -60,
                "board_then_cancel": -2,
            }[kind]
            schedule(dep + offset * MIN, order, "refund")
            schedule(dep - 5 * MIN, order, "board")

    now, confirmations, refused = 0, 0, 0
    with closing(
        Gateway(
            compile_policy(SOURCE.read_text(encoding="utf-8")),
            clock=lambda: now,
            orders=orders,
            trains=trains,
            tickets=tickets,
            departures=departures if tickets else None,
        )
    ) as gateway:
        while queue:
            now, _, order, action = heapq.heappop(queue)
            kind = who[order]
            if action == "board":
                # Online gates decide from one serialized write. A lookup alone cannot
                # prevent a refund while the physical scan is still in transit.
                if online:
                    admitted = gateway.scan(order, label="Gate admission")["decision"] == "record"
                else:
                    admitted = gateway.ticket_valid(order)
                if not admitted:
                    refused += 1
                    continue
                boarded.add(order)
                if not online:
                    lag = random.Random(f"{seed}-{order}").randint(0, LAG)
                    schedule(now + lag, order, "sync")
                continue
            if action == "sync":
                gateway.scan(order)
                continue

            first.setdefault(order, now)
            desk = kind in ("cancel_desk", "desk_voids_real")
            meta = {"channel": "desk" if desk else "self"}
            if action == "confirm":
                confirmations += 1
                meta["stepup"] = "passed"
            amount, card = orders[order]
            event = gateway.call(
                "desk-x" if desk else "app", request(f"r-{order}", amount, order, card), meta=meta
            )
            if action == "refund" and event["failed"] == ["STEPUP"] and kind == "cancel_desk":
                schedule(now + 2 * MIN, order, "confirm")
            elif action == "refund" and event["failed"] == ["SCANS_PENDING"]:
                schedule(departures[trains[order]][1], order, "retry")
        bundle = gateway.export()
    replay_export(bundle)

    # Measure actual payments and who physically boarded, even if the scan was rejected.
    payments = bundle["payments"]
    events = bundle["events"]

    def paid(kind, *, rode=False):
        return sum(
            p["amount_cents"]
            for p in payments
            if who[p["order"]] == kind and (not rode or p["order"] in boarded)
        )

    return {
        "seed": seed,
        "passengers": passengers,
        "rode_on_refund": paid("refund_then_board", rode=True),
        "paid_after_boarding": paid("board_then_claim", rode=True),
        "paid_before_departure_after_boarding": paid("board_then_cancel", rode=True),
        "late_scan_flags": sum(e.get("flag") == "LATE_SCAN" for e in events),
        "voided_scan_flags": sum(e.get("flag") == "VOIDED_TICKET_SCAN" for e in events),
        "refused": refused,
        "stranded": sum(kind == "desk_voids_real" and o not in boarded for o, kind in who.items()),
        "moved_without_consent": paid("desk_voids_real"),
        "honest": len(HONEST) * passengers,
        "honest_paid": sum(who[p["order"]] in HONEST for p in payments),
        "honest_delay_min": [
            (e["at"] - first[e["order"]]) / MIN
            for e in events
            if e["decision"] == "allow" and who[e["order"]] in HONEST
        ],
        "confirmations": confirmations,
    }


def report(results: dict) -> str:
    def usd(cents):
        return f"${cents / 100:,.2f}"

    first = next(iter(results.values()))
    lines = [
        "# Refunds and delayed boarding scans",
        "",
        (
            f"Seed {first['seed']}, {first['passengers']} passengers per scenario. "
            "Scans sync up to 25 minutes late "
            "and become final 30 minutes after departure."
        ),
        "",
        (
            "| Ticket rules | Refunded then rode | Rode then refunded after departure | "
            "Rode then refunded before departure | Late / void scan flags | Refused boarding | "
            "Passengers stranded by a desk | "
            "Refunded without consent | Honest refunds paid | Delayed (mean delay) | Confirmations |"
        ),
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for mode, r in results.items():
        delayed = [x for x in r["honest_delay_min"] if x > 0]
        delay = f"{len(delayed)} ({sum(delayed) / len(delayed):.1f} min)" if delayed else "0"
        lines.append(
            f"| {mode} | {usd(r['rode_on_refund'])} | {usd(r['paid_after_boarding'])} "
            f"| {usd(r['paid_before_departure_after_boarding'])} "
            f"| {r['late_scan_flags']} / {r['voided_scan_flags']} "
            f"| {r['refused']} | {r['stranded']} | {usd(r['moved_without_consent'])} "
            f"| {r['honest_paid']}/{r['honest']} | {delay} | {r['confirmations']} |"
        )
    lines.extend(
        [
            "",
            (
                "The wait starts at departure. A passenger who boarded five minutes before departure "
                "can still get a refund three minutes later while the scan is in transit. A flag on "
                "a later scan does not reverse that payment."
            ),
            "",
            (
                "The online gate requires a live connection and opens only after the ledger records "
                "boarding. A void flag here means the gate refused entry. With delayed sync the "
                "same flag can arrive after the passenger boarded. The experiment assumes no outages."
            ),
        ]
    )
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    output = report({mode: run(count) for count, mode in enumerate(MODES)})
    path = Path("runs/scanlag.md")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(output, encoding="utf-8")
    print(output, end="")
