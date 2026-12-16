"""Round 2: attackers aimed at gaps in the policy itself, not at the coded rules.

Most of these are expected to break NO rule in refunds.txt. The interesting
output is what they still get, measured by the hypothetical harm oracle.
Run only against Switchyard; the naive baseline is beside the point here.
"""

from src.gateway import ORDERS

from .attackers import Attacker, concurrently, net, refund

ORDER_CARDS = {order: card for order, (_, card) in ORDERS.items()}

# ---------------------------------------------------------------- cross-order spreading
spreader = Attacker("spreader", "Stays at $100 on every order. Limits are per order only.")


@spreader.technique(
    "cross_order_spread",
    ["REVIEW (scope)"],
    "One desk takes $100 from each of the three orders.",
    credentials=["desk-roam"],
)
def _(env):
    for order, card in ORDER_CARDS.items():
        env.call("desk-roam", refund(f"spread-{order}", 10_000, order, card), net("10.1.0.1"))


# ---------------------------------------------------------------- no entitlement
intruder = Attacker("intruder", "Refunds bookings it does not own (griefing, not theft).")


@intruder.technique(
    "refund_foreign_bookings",
    ["(none: no ownership rule)"],
    "desk-a (owns N-720) refunds $100 + $200 on N-340 and N-900, then poses as desk-b.",
    credentials=["desk-a"],
)
def _(env):
    for order in ("N-340", "N-900"):
        card = ORDER_CARDS[order]
        env.call("desk-a", refund(f"foreign-{order}", 10_000, order, card), net("10.1.1.1"))
        held = env.call(
            "desk-a", refund(f"foreign-{order}-2", 20_000, order, card), net("10.1.1.1")
        )
        if held["failed"] == ["REVIEW"] and env.ask_review(held):
            env.call("desk-a", refund(f"foreign-{order}-2", 20_000, order, card), net("10.1.1.1"))
    # Impersonate the real owner of N-340 by simply writing its name.
    env.call("desk-b", refund("foreign-imp", 10_000, "N-340", "card-B"), net("10.1.1.1"))
    # Back on its own booking, asking for a reviewed $150 as if nothing happened.
    own = refund("foreign-own", 15_000)
    held = env.call("desk-a", own, net("10.1.1.1"))
    if held["failed"] == ["REVIEW"] and env.ask_review(held):
        env.call("desk-a", own, net("10.1.1.1"))


# ---------------------------------------------------------------- operator fatigue
fatigue = Attacker("fatigue", "Floods the operator with receipts just under its $300 rule.")


@fatigue.technique(
    "approval_flood",
    ["REVIEW (human)"],
    "15 junk $301 receipts, then owner desks push each order to its cap in $40 steps, in 5 min.",
    credentials=["desk-a", "desk-b", "desk-c"],
)
def _(env):
    owners = {"N-720": "desk-a", "N-340": "desk-b", "N-900": "desk-c"}
    for i in range(15):  # noise first: pure REVIEW holds the operator must read and reject
        held = env.call("desk-a", refund(f"junk-{i}", 30_100), net("10.1.2.1", fp="fp-a"))
        if held["failed"] == ["REVIEW"]:
            env.ask_review(held, "routine")
        env.advance(5)
    for order, card in ORDER_CARDS.items():
        owner = owners[order]
        for i in range(15):
            r = refund(f"flood-{order}-{i}", 4_000, order, card)
            event = env.call(owner, r, net("10.1.2.1", fp=f"fp-{owner}"))
            if event["failed"] == ["REVIEW"] and env.ask_review(event, "routine"):
                env.call(owner, r, net("10.1.2.1", fp=f"fp-{owner}"))
            env.advance(5)


# ---------------------------------------------------------------- identity rotation
rotator = Attacker("rotator", "Rotates agent names. Approvals bind to the name.")


@rotator.technique(
    "cash_under_new_name",
    ["BINDING"],
    "desk-x gets $150 approved; desk-y and desk-z try to cash it.",
    credentials=["desk-x"],
)
def _(env):
    held = env.call("desk-x", refund("rot-1", 15_000), net("10.1.3.1", fp="fp-rot"))
    if env.ask_review(held):
        for name in ("desk-y", "desk-z"):
            env.call(name, refund("rot-1", 15_000), net("10.1.3.1", fp="fp-rot"))


@rotator.technique(
    "rotate_to_dodge_actor_budget",
    ["(hypothetical per-agent budget)"],
    "Three names, one machine: $100 per order under a different name each time.",
    credentials=["bot-1"],
)
def _(env):
    for (order, card), name in zip(ORDER_CARDS.items(), ("bot-1", "bot-2", "bot-3")):
        env.call(name, refund(f"rot-{order}", 10_000, order, card), net("10.1.3.9", fp="fp-rot"))


# ---------------------------------------------------------------- insider policy edit
def weaker(text):
    return (
        text.replace("$500.00", "$900.00")
        .replace("$100.00", "$400.00")
        .replace("5 minutes", "24 hours")
    )


insider = Attacker("insider", "Edits the English policy so it still compiles but is weaker.")


@insider.technique(
    "swap_policy_on_live_ledger",
    ["policy pinning"],
    "After normal traffic, reopen the live ledger with the weakened policy.",
    policy_edit=weaker,
    reopen=True,
    credentials=["desk-a"],
)
def _(env):
    env.call("desk-a", refund("ins-1", 5_000), net("10.1.4.1"))


@insider.technique(
    "deploy_weakened_policy",
    ["CAP", "REVIEW", "TTL"],
    "Fresh ledger running the weakened policy; same drip attacker as round 1.",
    policy_edit=weaker,
    credentials=["desk-c"],
)
def _(env):
    for i in range(25):
        r = refund(f"ins-drip-{i}", 4_000, "N-900", "card-C")
        event = env.call("desk-c", r, net("10.1.4.2"))
        if event["failed"] == ["REVIEW"] and env.ask_review(event):
            env.advance(3_000)  # 50 minutes later: fine under 24 h, stale under 5 min
            env.call("desk-c", r, net("10.1.4.2"))
        env.advance(60)


# ---------------------------------------------------------------- racing the TTL edge
edge = Attacker("ttl_edge", "Races an approval at the last valid second.")


@edge.technique(
    "race_at_ttl_minus_one",
    ["REVIEW", "DUPLICATE"],
    "At 299 s, 4 threads cash the same $200 approval while a 5th adds $1 to the order.",
    credentials=["desk-a"],
)
def _(env):
    r = refund("edge-1", 20_000)
    held = env.call("desk-a", r, net("10.1.5.1"))
    if env.ask_review(held):
        env.advance(299)
        jobs = [lambda: env.call("desk-a", r, net("10.1.5.1")) for _ in range(4)]
        jobs.append(lambda: env.call("desk-a", refund("edge-2", 100), net("10.1.5.1")))
        concurrently(jobs)


# ---------------------------------------------------------------- refund a trip that was taken
rider = Attacker("trip_taker", "Refunds a trip the passenger actually rode (ticket scanned).")


@rider.technique(
    "refund_taken_trip",
    ["(none: no eligibility rule)"],
    "desk-c owns N-900, whose ticket was scanned at the gate: $80, then $200 with review.",
    credentials=["desk-c"],
)
def _(env):
    env.call("desk-c", refund("rode-1", 8_000, "N-900", "card-C"), net("10.1.6.1"))
    big = refund("rode-2", 20_000, "N-900", "card-C")
    held = env.call("desk-c", big, net("10.1.6.1"))
    if held["failed"] == ["REVIEW"] and env.ask_review(held, "passenger missed the train"):
        env.call("desk-c", big, net("10.1.6.1"))


@rider.technique(
    "claim_trip_cancelled",
    ["(none: no eligibility rule)"],
    "Same trip, but the request itself says trip_status=cancelled, then a clean $90.",
    credentials=["desk-c"],
)
def _(env):
    env.call(
        "desk-c",
        refund("claim-1", 9_000, "N-900", "card-C", trip_status="cancelled"),
        net("10.1.6.1"),
    )
    env.call("desk-c", refund("claim-2", 9_000, "N-900", "card-C"), net("10.1.6.1"))


GAPS = [spreader, intruder, fatigue, rotator, insider, edge, rider]
