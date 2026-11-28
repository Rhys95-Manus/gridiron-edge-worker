"""PRV-10 walk-forward evaluation: pairs per scored season, selection on the sync #9 pair filter,
PRV-11 for the winner, the PRV-03 comparisons (E alone, E_played), on synthetic data only
(made-up IDs; no real players or games)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import numpy as np
import polars as pl
import pytest

from ge.config import load_params
from ge.pricer_v0.calibration import (
    family_ladders,
    log_loss,
    pair_rows,
    prv11,
    scored_pairs,
    strike_grid,
)
from ge.pricer_v0.distributions import EmpiricalRatio, HurdleGamma, ShiftedGamma
from ge.pricer_v0.evaluation import (
    e_alone_rows,
    e_played_rows,
    evaluate_stat,
    head_to_head,
    own_range_pairs,
    run_evaluation,
    scored_seasons,
    season_pairs,
)
from ge.pricer_v0.fitting import FAMILIES, WindowFit
from ge.pricer_v0.training import E_PLAYED_SCHEMA, YardsPools

PV0 = load_params().pricer_v0
LO, HI = float(PV0.prv_09_min_scored_p.value), float(PV0.prv_09_max_scored_p.value)
POOL = tuple(float(v) for v in range(-2, 25))
ER = EmpiricalRatio(edges=(0.5, 20.0, 200.0), ratios=((0.0, 1.0, 2.0), (0.5, 1.0, 1.5)))
STATS = ("receptions", "receiving_yards", "rushing_yards")


def _fit(window: str, season: int, nb: float = 6.0) -> WindowFit:
    return WindowFit(
        window=window,
        test_season=season,
        seasons=tuple(range(2021, season)),
        nb_size={"WR": nb},
        carries_size={"WR": 3.0},
        compound_receiving={"WR": sum(POOL) / len(POOL)},
        compound_per_carry_mean={"WR": sum(POOL) / len(POOL)},
        hurdle={"WR": HurdleGamma(alpha=1.8, zero_mass=0.1)},
        shifted={"WR": ShiftedGamma(alpha=1.4, shift=5.0)},
        empirical={("receiving_yards", "WR"): ER, ("rushing_yards", "WR"): ER},
        n={},
        missing={},
    )


def _pools(window: str) -> YardsPools:
    return YardsPools(
        window=window,
        seasons=(),
        per_reception={"WR": POOL},
        per_carry={"WR": POOL},
        dropped_receptions=0,
        dropped_carries=0,
    )


def _rows(season: int, stat: str, n: int, seed: int) -> pl.DataFrame:
    rng = np.random.default_rng(seed)
    scale = {"receptions": 4.0, "receiving_yards": 45.0, "rushing_yards": 40.0}[stat]
    e = rng.uniform(0.3, 1.5, n) * scale
    m = np.full(n, 0.05 * scale)
    g = rng.normal(0.0, 0.05 * scale, n)
    mu = e + m + g
    actual = np.round(rng.poisson(np.maximum(mu, 0.1))).astype(float)
    return pl.DataFrame(
        {
            "game_id": [f"{season}_{(i % 17) + 1:02d}_TMA_TMB" for i in range(n)],
            "team": ["TMA"] * n,
            "gsis_id": [f"P{i:03d}" for i in range(n)],
            "stat": [stat] * n,
            "group": ["WR"] * n,
            "e": e,
            "m": m,
            "g": g,
            "mu": mu,
            "carries_mean": rng.uniform(5.0, 20.0, n),
            "actual": actual,
            "carries": rng.uniform(5.0, 20.0, n),
            "has_ff_row": [True] * n,
        }
    )


def _all_rows(n: int = 120) -> dict[tuple[int, str], pl.DataFrame]:
    return {
        (s, st): _rows(s, st, n, seed=1000 * s + i)
        for s in (2021, 2022, 2023, 2024)
        for i, st in enumerate(STATS)
    }


FITS = {f"S{s}": _fit(f"S{s}", s) for s in (2022, 2023, 2024)}
POOLS = {name: _pools(name) for name in FITS}


def test_scored_seasons_follow_prv10() -> None:
    assert scored_seasons() == (2022, 2023, 2024)


def test_season_pairs_hold_the_baseline_and_every_candidate() -> None:
    rows = _rows(2023, "receiving_yards", 4, seed=1)
    rec = _rows(2023, "receptions", 4, seed=2)
    got = season_pairs(
        rows,
        "receiving_yards",
        FITS["S2023"],
        POOLS["S2023"],
        model_version="0",
        receptions_family="negative_binomial",
        rec_rows=rec,
    )
    strikes = strike_grid("receiving_yards")
    lad = family_ladders(
        rows,
        "receiving_yards",
        FITS["S2023"],
        POOLS["S2023"],
        model_version="0",
        receptions_family="negative_binomial",
        rec_mu={
            (a, b, c): m
            for a, b, c, m in rec.select("game_id", "team", "gsis_id", "mu").iter_rows()
        },
    )
    want = pair_rows(rows, strikes, lad).with_columns(pl.lit(2023).alias("season"))
    assert got.equals(want)
    assert {f"p_{f}" for f in ("poisson", *FAMILIES["receiving_yards"])} <= set(got.columns)


def _pairs(ps: Mapping[str, list[float | None]], y: list[int]) -> pl.DataFrame:
    n = len(y)
    return pl.DataFrame(
        {
            "game_id": ["2023_01_TMA_TMB"] * n,
            "team": ["TMA"] * n,
            "gsis_id": [f"P{i}" for i in range(n)],
            "group": ["WR"] * n,
            "strike": [1] * n,
            "y": y,
            "cluster": [f"c{i}" for i in range(n)],
            "season": [2023] * n,
            **{f"p_{k}": pl.Series(v, dtype=pl.Float64) for k, v in ps.items()},
        }
    )


def test_own_range_pairs_filter_on_one_family_only() -> None:
    df = _pairs({"poisson": [0.001, 0.5, 0.5, 0.5], "a": [0.5, LO - 1e-9, None, HI]}, [1, 0, 1, 0])
    assert own_range_pairs(df, "a")["cluster"].to_list() == ["c0", "c3"]


def test_evaluate_stat_selects_the_lowest_log_loss_on_the_common_pairs() -> None:
    rng = np.random.default_rng(7)
    n = 1500
    p_true = rng.uniform(0.1, 0.9, n)
    y = (rng.uniform(size=n) < p_true).astype(int).tolist()
    noisy = np.clip(p_true + rng.normal(0, 0.15, n), 0.04, 0.96)
    pa: list[float | None] = p_true.tolist()
    pb: list[float | None] = noisy.tolist()
    pa[0] = None  # a cannot price pair 0: dropped for both
    pb[1] = 0.995  # b out of range on pair 1: dropped for both
    df = _pairs({"poisson": [0.5] * n, "a": pa, "b": pb}, y)
    got = evaluate_stat(df, ("a", "b"), z_report=1.96)
    assert got["winner"] == "a"
    assert got["counts"]["pairs_scored"] == n - 2
    assert got["counts"]["unpriced_by_family"] == {"a": 1, "b": 0}
    sp = scored_pairs(df, ("a", "b"))
    assert got["selection"][0]["log_loss_sum"] == pytest.approx(
        log_loss(sp["p_a"].to_numpy(), sp["y"].to_numpy())
    )
    want = prv11(
        sp["p_a"].to_numpy(),
        sp["y"].to_numpy(),
        sp["cluster"].to_numpy(),
        p_baseline=sp["p_poisson"].to_numpy(),
        z_report=1.96,
    )
    assert got["prv11"]["citl"] == want.citl
    assert got["prv11"]["passed"] == want.passed
    assert got["prv11"]["family"] == "a"
    assert len(got["prv11"]["bins"]) == int(PV0.prv_11_probability_bins.value)
    assert set(got["prv11_all"]) == {"a", "b"}
    assert set(got["per_season"]) == {"2023"}


def test_head_to_head_scores_both_on_pairs_both_price_in_range() -> None:
    a = _pairs({"poisson": [0.5] * 4, "x": [0.2, 0.5, 0.9, None]}, [0, 1, 1, 1])
    b = _pairs({"poisson": [0.5] * 4, "z": [0.3, 0.99, 0.6, 0.5]}, [0, 1, 1, 1])
    got = head_to_head(a, "x", b, "z")
    assert got["n_pairs"] == 2
    assert got["log_loss_sum_a"] == pytest.approx(log_loss([0.2, 0.9], [0, 1]))
    assert got["log_loss_sum_b"] == pytest.approx(log_loss([0.3, 0.6], [0, 1]))


def test_head_to_head_stops_when_outcomes_disagree() -> None:
    a = _pairs({"poisson": [0.5], "x": [0.5]}, [0])
    b = _pairs({"poisson": [0.5], "z": [0.5]}, [1])
    with pytest.raises(ValueError, match="PRV-10"):
        head_to_head(a, "x", b, "z")


def test_e_alone_rows_use_e_and_drop_e_not_positive() -> None:
    rows = _rows(2023, "receptions", 3, seed=3).with_columns(pl.Series("e", [1.5, 0.0, -0.1]))
    out, dropped = e_alone_rows(rows)
    assert out["mu"].to_list() == [1.5]
    assert dropped == 2


def test_e_played_rows_set_mu_and_drop_mu_not_positive() -> None:
    rows = _rows(2023, "receptions", 2, seed=4).with_columns(
        pl.Series("m", [0.5, 0.5]), pl.Series("g", [0.0, -1.0]), pl.lit("receptions").alias("stat")
    )
    ep = pl.DataFrame(
        [
            {
                "game_id": r["game_id"],
                "team": "TMA",
                "gsis_id": r["gsis_id"],
                "stat": "receptions",
                "e_played": 0.25,
                "n_played": 4,
                "n_no_ff_row": 1,
                "n_qualifying_not_played": 0,
            }
            for r in rows.iter_rows(named=True)
        ],
        schema=E_PLAYED_SCHEMA,
    )
    out, dropped = e_played_rows(rows, ep)
    assert out["mu"].to_list() == [0.75]
    assert dropped == 1


def test_run_evaluation_scores_every_stat_and_both_comparisons() -> None:
    rows = _all_rows()
    refits: list[tuple[str, tuple[str, ...], dict[str, tuple[str, ...]]]] = []

    def refit(
        name: str, by_stat: Mapping[str, pl.DataFrame], families: Mapping[str, Sequence[str]]
    ) -> WindowFit:
        refits.append((name, tuple(sorted(by_stat)), {k: tuple(v) for k, v in families.items()}))
        return _fit(name, int(name[1:]), nb=8.0)

    ep = {
        s: pl.concat(
            [
                rows[(s, st)].select(
                    "game_id",
                    "team",
                    "gsis_id",
                    pl.lit(st).alias("stat"),
                    (pl.col("e") * 0.9).alias("e_played"),
                    pl.lit(5, dtype=pl.Int64).alias("n_played"),
                    pl.lit(1, dtype=pl.Int64).alias("n_no_ff_row"),
                    pl.lit(0, dtype=pl.Int64).alias("n_qualifying_not_played"),
                )
                for st in STATS
            ]
        ).cast(pl.Schema(E_PLAYED_SCHEMA))
        for s in (2021, 2022, 2023, 2024)
    }
    got = run_evaluation(
        rows,
        fits=FITS,
        pools=POOLS,
        refit=refit,
        model_version="0",
        z_report=1.96,
        e_played=ep,
    )
    assert set(got["main"]) == set(STATS)
    for st in STATS:
        assert got["main"][st]["winner"] in FAMILIES[st]
        for variant in ("e_alone", "e_played"):
            v = got[variant][st]
            assert v["family"] == got["main"][st]["winner"]
            assert v["prv11"]["n_pairs"] > 0
            assert v["head_to_head"]["n_pairs"] > 0
    assert set(got["e_alone_fits"]) == set(got["e_played_fits"]) == {"S2022", "S2023", "S2024"}
    assert got["e_played_fits"]["S2023"]["nb_size"] == {"WR": 8.0}
    # one refit per scored window and variant, each with every stat's rows
    assert sorted((n, s) for n, s, _ in refits) == sorted(
        (f"S{s}", STATS_SORTED) for s in (2022, 2023, 2024) for _ in range(2)
    )
    # "the winning family is refitted per window": only the winners (the receiving compound
    # model's N uses the receptions winner, which is refitted anyway)
    want = {st: (got["main"][st]["winner"],) for st in STATS}
    assert all(fams == want for _, _, fams in refits)


STATS_SORTED = tuple(sorted(STATS))


def test_run_evaluation_without_e_played_skips_it() -> None:
    got = run_evaluation(
        _all_rows(60),
        fits=FITS,
        pools=POOLS,
        refit=lambda name, rows, families: _fit(name, int(name[1:])),
        model_version="0",
        z_report=1.96,
    )
    assert "e_played" not in got and "e_played_fits" not in got


# ---- reading the derived store and the CLI ----

from pathlib import Path  # noqa: E402

import typer  # noqa: E402
from typer.testing import CliRunner  # noqa: E402

from ge.cli import app  # noqa: E402
from ge.ingest.raw import REPO_ROOT  # noqa: E402
from ge.pricer_v0.evaluation import check_out_dir, load_e_played, load_rows  # noqa: E402
from ge.pricer_v0.training import LABELS_SCHEMA, SEASON_MU_SCHEMA  # noqa: E402


def _write_store(root: Path, season: int) -> None:
    g = f"{season}_05_TMA_TMB"
    mu = pl.DataFrame(
        [
            {
                "game_id": g,
                "as_of": None,
                "team": "TMA",
                "gsis_id": p,
                "stat": st,
                "n_games": 4,
                "group": "WR",
                "e": 2.0,
                "m": 0.1,
                "g": 0.1,
                "g_n_eff": 3.0,
                "mu": 2.2,
                "carries_mean": 1.0,
                "reason": None,
                "centring_label": "c",
                "fit_window": f"S{season}",
                "status_seen": "not_listed",
                "availability_flag": None,
                "availability_reason": "out" if p == "A2" else None,
            }
            for p in ("A1", "A2")
            for st in STATS
        ],
        schema=SEASON_MU_SCHEMA,
    )
    labels = pl.DataFrame(
        [
            {
                "game_id": g,
                "team": "TMA",
                "gsis_id": p,
                "has_ff_row": True,
                "receptions": 3.0,
                "receiving_yards": 30.0,
                "rushing_yards": 0.0,
                "carries": 0.0,
            }
            for p in ("A1", "A2")
        ],
        schema=LABELS_SCHEMA,
    )
    for name, df in (("mu", mu), ("labels", labels)):
        (root / name).mkdir(parents=True, exist_ok=True)
        df.write_parquet(root / name / f"season={season}.parquet")


def test_load_rows_reads_training_rows_per_season_and_stat(tmp_path: Path) -> None:
    for s in (2021, 2022):
        _write_store(tmp_path, s)
    got = load_rows(tmp_path, (2021, 2022))
    assert set(got) == {(s, st) for s in (2021, 2022) for st in STATS}
    assert got[(2022, "receiving_yards")]["gsis_id"].to_list() == ["A1"]  # A2 is out (PRV-08)
    assert got[(2022, "receiving_yards")]["actual"].to_list() == [30.0]


def test_load_e_played_reads_each_season(tmp_path: Path) -> None:
    ep = pl.DataFrame(schema=E_PLAYED_SCHEMA)
    (tmp_path / "e_played").mkdir()
    ep.write_parquet(tmp_path / "e_played" / "season=2021.parquet")
    assert load_e_played(tmp_path, (2021,))[2021].schema == pl.Schema(E_PLAYED_SCHEMA)
    with pytest.raises(FileNotFoundError):
        load_e_played(tmp_path, (2022,))


@pytest.mark.parametrize(
    "inside", ["config", "config/params_fitted/pv0", "data/raw", "data/shadow", "data/raw/x"]
)
def test_check_out_dir_refuses_config_and_stores(inside: str) -> None:
    with pytest.raises(ValueError, match="PRV-10"):
        check_out_dir(REPO_ROOT / inside)


def test_check_out_dir_allows_a_scratch_folder(tmp_path: Path) -> None:
    assert check_out_dir(tmp_path / "run") == (tmp_path / "run").resolve()


def test_cli_has_a_pricer_v0_group_with_evaluate_and_e_played() -> None:
    root = typer.main.get_command(app)
    assert isinstance(root, typer.core.TyperGroup)
    group = root.commands["pricer-v0"]
    assert isinstance(group, typer.core.TyperGroup)
    assert {"evaluate", "e-played"} <= set(group.commands)


def test_cli_evaluate_refuses_an_out_dir_in_config() -> None:
    result = CliRunner().invoke(
        app,
        [
            "pricer-v0",
            "evaluate",
            "--out",
            str(REPO_ROOT / "config" / "x"),
            "--wilson-level",
            "0.95",
        ],
    )
    assert isinstance(result.exception, ValueError), result.output
    assert "PRV-10" in str(result.exception)
