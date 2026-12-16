"""Finite operator exercises. A replay never opens a caller-selected database."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

from .demo import SOURCE, request
from .gateway import Gateway, replay_export
from .policy import compile_policy


def _race(policy: dict) -> dict:
    with TemporaryDirectory() as directory:
        path = Path(directory) / "race.sqlite"
        ready = Barrier(2, timeout=8)

        def submit(desk, cents):
            with closing(Gateway(policy, path, clock=lambda: 0)) as gateway:
                ready.wait()
                gateway.port(desk).call(request(desk, cents))

        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(submit, ("west", "east"), (6000, 5500)))
        with closing(Gateway(policy, path)) as gateway:
            evidence = gateway.export()
    if [e["failed"] for e in evidence["events"]] != [[], ["REVIEW"]] or len(
        evidence["payments"]
    ) != 1:
        raise ValueError("Concurrent ledger did not serialize as expected.")
    replay_export(evidence)
    return evidence


def rehearse(case: str, step: int, age: int, receipt: str) -> dict:
    """Repeat the selected prefix on a disposable ledger, verifying the selected hold."""
    if (
        case not in ("storm", "cap", "race")
        or type(step) is not int
        or step not in range(4)
        or type(age) is not int
        or age not in (30, 299, 300)
        or type(receipt) is not str
        or (step == 0 and receipt)
        or (case == "race" and step != 0)
        or (case == "cap" and (step == 3 or age != 30))
    ):
        raise ValueError("Invalid rehearsal stage.")
    policy = compile_policy(SOURCE.read_text(encoding="utf-8"))
    if case == "race":
        return _race(policy)
    now = 0
    with closing(Gateway(policy, clock=lambda: now)) as gateway:
        if case == "storm":
            gateway.port("west").call(request("leg-1", 6000))
            call = request("leg-2", 5500)
            agent = gateway.port("east")
        else:
            call = request("group-fare", 48000, "N-900", "card-C")
            agent = gateway.port("west")
        held = agent.call(call)
        if held["failed"] != ["REVIEW"]:
            raise ValueError("The exercise requires the shipped review policy.")
        if step >= 1:
            if receipt != held["hash"]:
                raise ValueError("Review the exact held receipt first.")
            gateway.approve(receipt)
        if step >= 2:
            if case == "cap":
                now = 15
                gateway.port("east").call(request("seat-fee", 2500, "N-900", "card-C"))
            now = age
            result = agent.call(call)
            if step == 3:
                if result["decision"] != "allow":
                    raise ValueError("There is no payment to repeat.")
                agent.call(call)
        bundle = gateway.export()
    replay_export(bundle)
    return bundle
