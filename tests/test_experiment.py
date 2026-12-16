from itertools import product

import pytest

from experiments.analysis.generate_metrics import metrics, read_results
from experiments.scenarios import run_bench


def test_measured_grid_matches_the_published_data_and_the_independent_oracle():
    rows = read_results(run_bench.RESULTS)
    grid = {(int(r["first_cents"]), int(r["second_cents"])): r for r in rows}
    assert set(grid) == set(product(range(500, 10_001, 500), repeat=2))
    assert len(rows) == len(grid)
    for (a, b), row in grid.items():
        held = a + b > 10_000
        assert row["gateway_second"] == ("deny" if held else "allow")
        assert int(row["paid_cents"]) == (a if held else a + b)
        assert int(row["payments"]) == (1 if held else 2)
    summary = metrics(rows)
    assert summary["ReviewCount"] == summary["BaselineMisses"] == summary["GatewayBlocks"] == 210
    assert summary["RoutineCount"] == summary["GatewayAllows"] == 190
    assert summary["GatewayMisses"] == summary["GatewayFalseAlarms"] == 0


def test_analysis_rejects_changed_csv(tmp_path):
    path = tmp_path / "invalid.csv"
    path.write_bytes(run_bench.RESULTS.read_bytes().replace(b"REVIEW", b"CAP", 1))
    with pytest.raises(ValueError, match="inconsistent CSV"):
        read_results(path)


def test_benchmark_rejects_policy_drift(tmp_path, monkeypatch):
    path = tmp_path / "changed.txt"
    path.write_text(run_bench.SOURCE.read_text().replace("5 minutes", "4 minutes"))
    monkeypatch.setattr(run_bench, "SOURCE", path)
    with pytest.raises(ValueError, match="Demo policy changed"):
        run_bench.measure()


def test_benchmark_checks_real_payments_even_if_decisions_are_correct(monkeypatch):
    call = run_bench.Gateway.call

    def drop_payment(self, agent, raw):
        receipt = call(self, agent, raw)
        if agent == "east":
            self.db.execute("DELETE FROM refunds")
        return receipt

    monkeypatch.setattr(run_bench.Gateway, "call", drop_payment)
    with pytest.raises(ValueError, match="payment mismatch"):
        run_bench.measure()
