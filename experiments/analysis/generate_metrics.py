"""Validate the recorded measurements before producing the paper's table and figure."""

import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from experiments.scenarios.run_bench import AMOUNTS, CAP, RESULTS, REVIEW, TTL, encode, measure

OUTPUT = Path(__file__).resolve().parents[2] / "paper" / "generated"


def read_results(path: Path) -> list[dict]:
    data = path.read_bytes()
    if data != encode(measure()):
        raise ValueError("Stale or inconsistent CSV. Run experiments/scenarios/run_bench.py again.")
    return list(csv.DictReader(data.decode("ascii").splitlines()))


def metrics(rows: list[dict]) -> dict[str, int]:
    risky = [r for r in rows if r["oracle_second"] == "deny"]
    routine = [r for r in rows if r["oracle_second"] == "allow"]
    return {
        "GridStepUSD": AMOUNTS.step // 100,
        "GridMaxUSD": AMOUNTS[-1] // 100,
        "GridSize": len(AMOUNTS),
        "ReviewUSD": REVIEW // 100,
        "CapUSD": CAP // 100,
        "ApprovalSeconds": TTL,
        "PairCount": len(rows),
        "ReviewCount": len(risky),
        "RoutineCount": len(routine),
        "BaselineMisses": sum(r["baseline_second"] == "allow" for r in risky),
        "GatewayMisses": sum(r["gateway_second"] == "allow" for r in risky),
        "GatewayFalseAlarms": sum(r["gateway_second"] == "deny" for r in routine),
        "GatewayBlocks": sum(r["gateway_second"] == "deny" for r in rows),
        "GatewayAllows": sum(r["gateway_second"] == "allow" for r in rows),
    }


def plot(rows: list[dict], path: Path) -> None:
    import matplotlib as mpl
    from matplotlib.figure import Figure
    from matplotlib.patches import Patch, Rectangle

    categories = {
        "Within limit": {"facecolor": "#DBE4E9"},
        "Missed review": {"facecolor": "#D55E00", "hatch": "///"},
        "Held for review": {"facecolor": "#0072B2"},
    }
    step = AMOUNTS.step / 100
    fig = Figure(figsize=(6.2, 3.75))
    axes = fig.subplots(1, 2, sharey=True)
    fig.subplots_adjust(left=0.125, right=0.97, bottom=0.24, top=0.89, wspace=0.12)
    for ax, title, field in zip(
        axes, ["Per-request check", "Switchyard"], ["baseline_second", "gateway_second"]
    ):
        for row in rows:
            label = "Within limit"
            if row["oracle_second"] == "deny":
                label = "Held for review" if row[field] == "deny" else "Missed review"
            origin = tuple(
                int(row[key]) / 100 - step / 2 for key in ("first_cents", "second_cents")
            )
            ax.add_patch(
                Rectangle(origin, step, step, edgecolor="white", lw=0.35, **categories[label])
            )
        ax.autoscale(tight=True)
        ax.set_aspect("equal")
        ax.set_title(title, fontsize=12, fontweight="bold", pad=10)
        ticks = [5, 25, 50, 75, 100]
        ax.set(xticks=ticks, yticks=ticks)
        ax.tick_params(labelsize=10, length=0)
        ax.spines[:].set_visible(False)
    axes[0].set_ylabel("Second refund (USD)", fontsize=11)
    fig.supxlabel("First refund (USD)", x=0.55, y=0.107, fontsize=11)
    keys = [Patch(label=k, edgecolor="white", **v) for k, v in categories.items()]
    fig.legend(handles=keys, loc="lower center", ncols=3, frameon=False, fontsize=10)
    with mpl.rc_context({"pdf.fonttype": 42, "hatch.linewidth": 0.6}):
        fig.savefig(path, metadata={"CreationDate": None, "Title": "Second refund decisions"})


if __name__ == "__main__":
    data = read_results(RESULTS)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    macros = "".join(f"\\newcommand{{\\{k}}}{{{v}}}\n" for k, v in metrics(data).items())
    (OUTPUT / "metrics.tex").write_bytes(macros.encode("ascii"))
    plot(data, OUTPUT / "split.pdf")
    print(macros, end="")
