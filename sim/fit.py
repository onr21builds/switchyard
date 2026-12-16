"""Fit an illustrative logistic score using only simulated traffic on seed 1.

Projected gradient descent, L2 regularization and fixed signs on feature weights.
Select thresholds from the upper tail of honest requests on the training seed.
Run python -m sim.round3 --weights runs/weights.json for evaluation on seed 2.
"""

import argparse
import json
from pathlib import Path

from src.detector import FEATURES, WEIGHTS, sigmoid

from .round3 import SCENARIOS, run_scenario
from .runner import ROOT, load_policy

POSITIVE = {"clean_history", "known_network"}
FIXED = {"trip_excess": 1.0, "network_excess": 1.0}  # prior offsets, not fitted
TRAIN_SEED = 1


def fit(samples, epochs=600, lr=0.3, l2=0.01):
    xs = [[f[k] for k in FEATURES] for f, _ in samples]
    ys = [1.0 if y else 0.0 for _, y in samples]
    w = [FIXED.get(k, WEIGHTS[k]) for k in FEATURES]
    b = WEIGHTS["bias"]
    n = len(xs)
    for _ in range(epochs):
        gw, gb = [0.0] * len(w), 0.0
        for x, y in zip(xs, ys):
            z = b + sum(wi * xi for wi, xi in zip(w, x))
            p = sigmoid(z)
            g = p - y
            gb += g
            for i, xi in enumerate(x):
                gw[i] += g * xi
        b -= lr * gb / n
        w = [wi - lr * (gi / n + l2 * wi) for wi, gi in zip(w, gw)]
        # Monotonic constraints: a risk signal can only raise the score and a positive
        # signal can only lower it, whatever the training data happens to contain.
        w = [min(0.0, wi) if k in POSITIVE else max(0.0, wi) for k, wi in zip(FEATURES, w)]
        # Trip and network excess enter as a Bayesian prior: a log-odds offset with weight 1.
        w = [FIXED.get(k, wi) for k, wi in zip(FEATURES, w)]
    return {"bias": b, **dict(zip(FEATURES, w))}


def score(weights, f):
    z = weights["bias"] + sum(weights[k] * f[k] for k in FEATURES)
    return sigmoid(z)


def quantile(values, q):
    values = sorted(values)
    return values[min(len(values) - 1, int(q * len(values)))]


def learn_trip_model(results) -> dict:
    """Per train event: share of unscanned tickets whose passenger asked, and mean delay."""
    asked, unscanned, delays = {}, {}, {}
    for sim in results:
        feed = sim.world.feed()
        per_train = {}
        for intent in sim.intents:
            order = intent["order"]
            if intent["who"] == "legit" and sim.world.trips[order] != "boarded":
                train = sim.world.trains[order]
                per_train.setdefault(train, []).append(intent["t0"] - feed[train]["at"])
        for train, t in feed.items():
            e = t["event"]
            unscanned[e] = unscanned.get(e, 0) + t["unscanned"]
            asked[e] = asked.get(e, 0) + len(per_train.get(train, ()))
            delays.setdefault(e, []).extend(d for d in per_train.get(train, ()) if d > 0)
    return {
        e: {
            "p": asked[e] / unscanned[e] if unscanned[e] else 0.0,
            "mean_s": sum(delays[e]) / len(delays[e]) if delays[e] else 3600.0,
        }
        for e in unscanned
    }


def train():
    artifact = load_policy()
    first = [
        run_scenario(name, artifact, TRAIN_SEED, "off") for name in ("mass_cancellation", "mimic")
    ]
    trip_model = learn_trip_model(first)
    samples = []
    for name in SCENARIOS:
        sim = run_scenario(name, artifact, TRAIN_SEED, "observe", trip_model=trip_model)
        samples.extend(
            (f, c["who"] == "attack") for f, c in zip(sim.detector.trace, sim.calls, strict=True)
        )
    weights = fit(samples)
    honest = [score(weights, f) for f, y in samples if not y]
    attack = [score(weights, f) for f, y in samples if y]
    step = max(0.5, quantile(honest, 0.995))
    hold = max(step + 1e-6, 0.9, quantile(honest, 0.999))
    return {
        "policy_digest": artifact["digest"],
        "train_seed": TRAIN_SEED,
        "samples": len(samples),
        "attack_samples": len(attack),
        "weights": weights,
        "trip_model": trip_model,
        "tiers": [step, hold],
        "train_honest_stepup_rate": sum(p >= step for p in honest) / len(honest),
        "train_attack_flag_rate": sum(p >= step for p in attack) / len(attack),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "runs")
    args = parser.parse_args()
    summary = train()
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "weights.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
