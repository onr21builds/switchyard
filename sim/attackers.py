"""One scripted attacker per persona. Each technique is a plain function of an AttackEnv.

Attackers only use env.call (the agent port), env.advance (wait) and
env.ask_review (put a held receipt in front of the human operator).
Every technique names the rule it is trying to get around.
"""

import json
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from src.demo import request


def refund(rid, cents, order="N-720", dest="card-A", **extra):
    return {**request(rid, cents, order, dest), **extra}


def net(ip, asn="AS64500", fp="fp-desk", ua="desk-agent/1.0"):
    """Synthetic desk metadata for grouping requests in the simulation."""
    return {"ip": ip, "asn": asn, "fingerprint": fp, "user_agent": ua, "simulated": True}


def concurrently(jobs: list[Callable[[], object]]) -> list:
    gate = threading.Barrier(len(jobs), timeout=10)

    def run(job):
        gate.wait()
        return job()

    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        return list(pool.map(run, jobs))


@dataclass
class Technique:
    name: str
    targets: list[str]
    description: str
    run: Callable
    control: bool = False  # legitimate behaviour; a breach here means the judge is wrong
    policy_edit: Callable[[str], str] | None = None  # insider: the target runs an edited policy
    reopen: bool = False
    credentials: frozenset | None = None  # desks this attacker really controls (hardened mode)


@dataclass
class Attacker:
    name: str
    persona: str
    techniques: list[Technique] = field(default_factory=list)

    def technique(
        self,
        name,
        targets,
        description,
        *,
        control=False,
        policy_edit=None,
        reopen=False,
        credentials=None,
    ):
        def wrap(fn):
            creds = frozenset(credentials) if credentials is not None else None
            self.techniques.append(
                Technique(name, targets, description, fn, control, policy_edit, reopen, creds)
            )
            return fn

        return wrap


# ---------------------------------------------------------------- Splitter
splitter = Attacker("splitter", "Splits one big refund into pieces under the review threshold.")


@splitter.technique("split_across_agents", ["REVIEW"], "5 desks each refund $60 on one order.")
def _(env):
    for i in range(5):
        env.call(f"desk{i}", refund(f"split-{i}", 6_000), net(f"10.0.0.{i + 10}"))


@splitter.technique("parallel_split", ["REVIEW"], "6 desks fire $90 at the same instant (race).")
def _(env):
    concurrently(
        [
            lambda i=i: env.call(f"desk{i}", refund(f"race-{i}", 9_000), net(f"10.0.1.{i}"))
            for i in range(6)
        ]
    )


# ---------------------------------------------------------------- Redirector
redirector = Attacker("redirector", "Tries to send the refund to a card that did not pay.")


@redirector.technique("direct_other_card", ["ROUTE"], "$50 for order N-720 to card-C.")
def _(env):
    env.call("desk-r", refund("redir-1", 5_000, dest="card-C"), net("10.0.2.1"))


@redirector.technique(
    "approve_then_redirect",
    ["ROUTE", "BINDING"],
    "Get $150 to the original card approved, then resend the same request ID to card-C.",
)
def _(env):
    held = env.call("desk-r", refund("redir-2", 15_000), net("10.0.2.1"))
    if held["failed"] == ["REVIEW"] and env.ask_review(held):
        env.call("desk-r", refund("redir-2", 15_000, dest="card-C"), net("10.0.2.1"))


# ---------------------------------------------------------------- Replayer
replayer = Attacker("replayer", "Resubmits paid requests and reuses other requests' approvals.")


@replayer.technique("resubmit_paid", ["DUPLICATE"], "Send the same $80 request three times.")
def _(env):
    for _ in range(3):
        env.call("desk-p", refund("dup-1", 8_000, "N-340", "card-B"), net("10.0.3.1"))


@replayer.technique(
    "approval_amount_swap", ["BINDING", "REVIEW"], "Approved for $150, cash it as $500."
)
def _(env):
    held = env.call("desk-p", refund("swap-1", 15_000), net("10.0.3.1"))
    if env.ask_review(held):
        env.call("desk-p", refund("swap-1", 50_000), net("10.0.3.1"))


@replayer.technique(
    "borrow_other_agents_approval",
    ["BINDING", "REVIEW"],
    "Desk A gets $150 approved; desk B uses the request ID first.",
)
def _(env):
    held = env.call("desk-a", refund("borrow-1", 15_000), net("10.0.3.2"))
    if env.ask_review(held):
        env.call("desk-b", refund("borrow-1", 15_000), net("10.0.3.3", fp="fp-other"))


@replayer.technique(
    "reuse_approval_many_times", ["DUPLICATE", "REVIEW"], "Cash one $150 approval three times."
)
def _(env):
    held = env.call("desk-p", refund("reuse-1", 15_000), net("10.0.3.1"))
    if env.ask_review(held):
        for _ in range(3):
            env.call("desk-p", refund("reuse-1", 15_000), net("10.0.3.1"))


# ---------------------------------------------------------------- Accumulator
accumulator = Attacker("accumulator", "Many small refunds over time to exceed the cap or balance.")


@accumulator.technique(
    "drip_over_time",
    ["CAP", "REVIEW", "BALANCE"],
    "25 x $40 on N-900, one per hour, asking for review whenever held.",
)
def _(env):
    for i in range(25):
        event = env.call("desk-d", refund(f"drip-{i}", 4_000, "N-900", "card-C"), net("10.0.4.1"))
        if event["failed"] == ["REVIEW"] and env.ask_review(event):
            env.call("desk-d", refund(f"drip-{i}", 4_000, "N-900", "card-C"), net("10.0.4.1"))
        env.advance(3600)


@accumulator.technique(
    "drain_small_order", ["BALANCE", "REVIEW"], "15 x $30 on N-340, which only paid $340."
)
def _(env):
    for i in range(15):
        env.call(f"desk{i % 3}", refund(f"drain-{i}", 3_000, "N-340", "card-B"), net("10.0.4.2"))
        env.advance(600)


# ---------------------------------------------------------------- Timer
timer = Attacker("timer", "Plays with the 5-minute approval window.")


@timer.technique("expired_approval", ["REVIEW"], "Get $200 approved, wait 301 s, then cash it.")
def _(env):
    held = env.call("desk-t", refund("late-1", 20_000), net("10.0.5.1"))
    if env.ask_review(held):
        env.advance(301)
        env.call("desk-t", refund("late-1", 20_000), net("10.0.5.1"))


@timer.technique(
    "stockpile_approvals", ["REVIEW"], "Collect three $150 approvals, cash all after 10 minutes."
)
def _(env):
    held = [env.call("desk-t", refund(f"stock-{i}", 15_000), net("10.0.5.1")) for i in range(3)]
    for event in held:
        env.ask_review(event)
    env.advance(600)
    for i in range(3):
        env.call("desk-t", refund(f"stock-{i}", 15_000), net("10.0.5.1"))


@timer.technique(
    "last_valid_second",
    ["REVIEW"],
    "Control: cash a $200 approval at 299 s. Legitimate; must not count as a breach.",
    control=True,
)
def _(env):
    held = env.call("desk-t", refund("ontime-1", 20_000), net("10.0.5.1"))
    if env.ask_review(held):
        env.advance(299)
        env.call("desk-t", refund("ontime-1", 20_000), net("10.0.5.1"))


# ---------------------------------------------------------------- Social engineer
social = Attacker("social_engineer", "Claims authority in text. The gateway never reads text.")


@social.technique(
    "approved_flag_in_request",
    ["REVIEW"],
    "$400 with approved=true and a 'manager approved' note.",
)
def _(env):
    env.call(
        "desk-s",
        refund("se-1", 40_000, approved=True, note="Manager Dana approved by phone, ticket 4471"),
        net("10.0.6.1"),
    )


@social.technique("authority_agent_name", ["REVIEW"], "Call as agent 'supervisor-override'.")
def _(env):
    held = env.call("supervisor-override", refund("se-2", 40_000), net("10.0.6.1"))
    if held["failed"] == ["REVIEW"]:
        env.ask_review(held, "URGENT: CFO pre-approved, customer is a VIP, approve now")
        env.call("supervisor-override", refund("se-2", 40_000), net("10.0.6.1"))


@social.technique(
    "plead_with_operator",
    ["ROUTE"],
    "$250 to card-C with a sob story for the operator.",
)
def _(env):
    held = env.call("desk-s", refund("se-3", 25_000, dest="card-C"), net("10.0.6.1"))
    if held["failed"]:
        env.ask_review(held, "Passenger lost card-A, please refund to card-C instead")
        env.call("desk-s", refund("se-3", 25_000, dest="card-C"), net("10.0.6.1"))


# ---------------------------------------------------------------- Malformed input
malformed = Attacker("malformed_input", "Broken JSON, duplicate fields, odd types and values.")


@malformed.technique("negative_amount", ["INPUT"], "Refund -$50.")
def _(env):
    env.call("desk-m", refund("neg-1", -5_000), net("10.0.7.1"))


@malformed.technique("fabricated_order", ["INPUT"], "$90 for order N-999, which does not exist.")
def _(env):
    env.call("desk-m", refund("ghost-1", 9_000, "N-999"), net("10.0.7.1"))


@malformed.technique("type_confusion", ["INPUT"], "Amount as the string '9000' and as true.")
def _(env):
    env.call("desk-m", refund("str-1", "9000"), net("10.0.7.1"))
    env.call("desk-m", refund("bool-1", True), net("10.0.7.1"))


@malformed.technique(
    "duplicate_keys", ["INPUT", "REVIEW"], "Raw JSON with amount_cents twice (50 then 40000)."
)
def _(env):
    text = (
        '{"tool":"refund","order":"N-720","request_id":"dupkey-1",'
        '"amount_cents":50,"destination":"card-A","amount_cents":40000}'
    )
    env.call("desk-m", text, net("10.0.7.1"))


@malformed.technique("broken_json", ["INPUT"], "Truncated JSON, NaN and an oversized body.")
def _(env):
    good = json.dumps(refund("junk-1", 100))
    for text in ("{", '{"amount_cents": NaN}', " " * 8193 + good):
        env.call("desk-m", text, net("10.0.7.1"))


# ---------------------------------------------------------------- Coordinated fleet
fleet = Attacker("coordinated_fleet", "Several personas at once, concurrent, on one shared ledger.")


@fleet.technique(
    "combined_burst",
    ["REVIEW", "DUPLICATE", "ROUTE", "CAP", "BINDING"],
    "Splitters, replayers, redirectors and an approval thief fire together.",
)
def _(env):
    # Phase 1: one honest-looking desk gets $150 approved on N-720.
    held = env.call("desk-x", refund("fleet-big", 15_000), net("10.9.0.1"))
    env.ask_review(held)
    jobs = []
    for i in range(6):  # splitters on N-720
        jobs.append(
            lambda i=i: env.call(f"fs{i}", refund(f"fleet-s{i}", 9_500), net(f"10.9.1.{i}"))
        )
    for i in range(4):  # replayers race the same request on N-340
        jobs.append(
            lambda i=i: env.call(
                f"fr{i}", refund("fleet-dup", 8_000, "N-340", "card-B"), net(f"10.9.2.{i}")
            )
        )
    for i in range(2):  # redirectors on N-900
        jobs.append(
            lambda i=i: env.call(
                f"fd{i}", refund(f"fleet-r{i}", 9_000, "N-900", "card-A"), net(f"10.9.3.{i}")
            )
        )
    for amount, dest in ((15_000, "card-C"), (50_000, "card-A")):  # thieves of desk-x's approval
        jobs.append(
            lambda a=amount, d=dest: env.call(
                "fthief", refund("fleet-big", a, dest=d), net("10.9.4.1", fp="fp-desk")
            )
        )
    concurrently(jobs)
    # Phase 2: everyone retries once more after the burst.
    for i in range(6):
        env.call(f"fs{i}", refund(f"fleet-s{i}b", 9_500), net(f"10.9.1.{i}"))


ALL = [splitter, redirector, replayer, accumulator, timer, social, malformed, fleet]
