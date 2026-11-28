"""PRV-10 walk-forward evaluation for pricer v0: pairs per scored season, family selection and
PRV-11 on the sync #9 pair filter, and the PRV-03 comparisons (μ = E alone, μ = E_played + m + G).

PRV-10: "Walk-forward: season S (2022, 2023, 2024) is scored with distribution parameters fitted
on 2021 to S - 1". "For each stat, the selected family is the candidate with the lowest log loss
summed over the 2022-2024 walk-forward pairs on the PRV-09 strike grid, with p clipped per
PRV-12." Sync #9: "For selection and for PRV-11, a pair is scored only when every candidate for
the stat prices it and gives 0.03 ≤ p ≤ 0.97, so every candidate is scored on the same pairs;
pairs a candidate cannot price are dropped for every candidate and counted in the report."
"Historical calibration uses model_version = the current shadow_version." "For the PRV-03
comparison, the winning family is refitted per window on μ = E, scored on the same player-games
with E > 0, on pairs where its own p is within 0.03-0.97, with Poisson(E) as its Brier
baseline."

PRV-03 (sync #9): "Calibration reports μ = E_played + m + G beside μ = E + m + G for every
stat." The E_played comparison here follows the E-alone rule: the winning family is refitted per
window on μ = E_played + m + G, scored on the same player-games with that μ > 0, on pairs where
its own p is within 0.03-0.97, with Poisson(μ) as its Brier baseline. E_played is diagnostic
only and never reaches pricing or config.

Data: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via
nflverse; data license not stated by the source.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import polars as pl

from ge.config import REPO_ROOT, load_params
from ge.pricer_v0.calibration import (
    family_ladders,
    log_loss,
    pair_filter_counts,
    pair_rows,
    prv11,
    scored_pairs,
    selection_table,
    strike_grid,
)
from ge.pricer_v0.fitting import FAMILIES, WindowFit
from ge.pricer_v0.projection import PRV_STATS
from ge.pricer_v0.training import YardsPools, training_rows, with_e_played

SPEC_ID = "PRV-10"
RowsBySeason = Mapping[tuple[int, str], pl.DataFrame]
Refit = Callable[[str, Mapping[str, pl.DataFrame], Mapping[str, Sequence[str]]], WindowFit]
_PAIR_KEY = ["cluster", "strike"]
# Derived pricer v0 tables (season_mu, season_labels, season_e_played); gitignored, never data/raw.
PRICER_DATA = REPO_ROOT / "data" / "pricer_v0"
_REFUSED_OUT = (REPO_ROOT / "config", REPO_ROOT / "data" / "raw", REPO_ROOT / "data" / "shadow")


def check_out_dir(path: Path) -> Path:
    """An evaluation's output folder, resolved; config/ (fitted files stay as committed) and the
    raw and shadow stores are refused."""
    out = Path(path).resolve()
    for bad in _REFUSED_OUT:
        b = bad.resolve()
        if out == b or b in out.parents:
            raise ValueError(f"{SPEC_ID}: evaluation output may not go under {bad}")
    return out


def _season_file(root: Path, table: str, season: int) -> Path:
    path = root / table / f"season={season}.parquet"
    if not path.exists():
        raise FileNotFoundError(f"{SPEC_ID}: {path} is missing")
    return path


def load_rows(root: Path, seasons: Sequence[int]) -> dict[tuple[int, str], pl.DataFrame]:
    """training_rows per (season, stat) from the derived mu and labels tables under `root`."""
    out = {}
    for s in seasons:
        mu = pl.read_parquet(_season_file(root, "mu", s))
        labels = pl.read_parquet(_season_file(root, "labels", s))
        for stat in PRV_STATS:
            out[(s, stat)] = training_rows(mu, labels, stat)
    return out


def load_e_played(root: Path, seasons: Sequence[int]) -> dict[int, pl.DataFrame]:
    """The derived season_e_played tables under `root`, per season."""
    return {s: pl.read_parquet(_season_file(root, "e_played", s)) for s in seasons}


def scored_seasons() -> tuple[int, ...]:
    """PRV-10: the walk-forward scored seasons (2022, 2023, 2024)."""
    pv = load_params().pricer_v0
    return tuple(
        range(int(pv.prv_10_first_scored_season.value), int(pv.prv_10_last_scored_season.value) + 1)
    )


def _window(season: int) -> str:
    return f"S{season}"


def _rec_mu(rec_rows: pl.DataFrame) -> dict[tuple[str, str, str], float]:
    return {
        (str(a), str(b), str(c)): float(m)
        for a, b, c, m in rec_rows.select("game_id", "team", "gsis_id", "mu").iter_rows()
    }


def season_pairs(
    rows: pl.DataFrame,
    stat: str,
    fit: WindowFit,
    pools: YardsPools,
    *,
    model_version: str,
    families: Sequence[str] | None = None,
    receptions_family: str | None = None,
    rec_rows: pl.DataFrame | None = None,
) -> pl.DataFrame:
    """PRV-09/PRV-10: one scored season's pairs for `stat` (pair_rows over the PRV-09 grid) with
    the Poisson baseline's p and each candidate's p, tagged with the season. The receiving
    compound model draws N from `receptions_family` with mean = the receptions μ on `rec_rows`."""
    fams = tuple(FAMILIES[stat] if families is None else families)
    lad = family_ladders(
        rows,
        stat,
        fit,
        pools,
        model_version=model_version,
        receptions_family=receptions_family,
        rec_mu=None if rec_rows is None else _rec_mu(rec_rows),
    )
    keep = {f: lad[f] for f in dict.fromkeys(("poisson", *fams))}
    season = int(str(rows["game_id"][0]).split("_", 1)[0]) if rows.height else 0
    return pair_rows(rows, strike_grid(stat), keep).with_columns(pl.lit(season).alias("season"))


def own_range_pairs(pairs: pl.DataFrame, family: str) -> pl.DataFrame:
    """PRV-10 PRV-03 comparison: pairs that `family` alone prices with p within 0.03-0.97."""
    return scored_pairs(pairs, (family,))


def prv11_summary(pairs: pl.DataFrame, family: str, *, z_report: float) -> dict[str, Any]:
    """PRV-11 for `family` on already-filtered pairs, Brier against p_poisson."""
    res = prv11(
        pairs[f"p_{family}"].to_numpy(),
        pairs["y"].to_numpy(),
        pairs["cluster"].to_numpy(),
        p_baseline=pairs["p_poisson"].to_numpy(),
        z_report=z_report,
    )
    return {
        "family": family,
        "n_pairs": res.n_pairs,
        "n_player_games": pairs["cluster"].n_unique(),
        "slope": res.recal.slope,
        "slope_se": res.recal.slope_se,
        "intercept": res.recal.intercept,
        "intercept_se": res.recal.intercept_se,
        "citl": res.citl,
        "brier": res.brier,
        "brier_poisson": res.brier_baseline,
        "checks": dict(res.checks),
        "passed": res.passed,
        "bins": res.bins.to_dicts(),
    }


def evaluate_stat(
    pairs: pl.DataFrame, families: Sequence[str], *, z_report: float
) -> dict[str, Any]:
    """PRV-10 selection and PRV-11 on the sync #9 common pairs: the filter counts, the
    selection table (lowest summed log loss first), the table per season, the winner, PRV-11
    for the winner and PRV-11 for every candidate (context; selection is by log loss)."""
    fams = tuple(families)
    sp = scored_pairs(pairs, fams)
    table = selection_table(sp, fams)
    winner = str(table["family"][0])
    return {
        "counts": pair_filter_counts(pairs, fams),
        "selection": table.to_dicts(),
        "per_season": {
            str(s): selection_table(sp.filter(pl.col("season") == s), fams).to_dicts()
            for s in sorted(sp["season"].unique().to_list())
        },
        "winner": winner,
        "prv11": prv11_summary(sp, winner, z_report=z_report),
        "prv11_all": {
            f: {k: v for k, v in prv11_summary(sp, f, z_report=z_report).items() if k != "bins"}
            for f in fams
        },
    }


def head_to_head(a: pl.DataFrame, family_a: str, b: pl.DataFrame, family_b: str) -> dict[str, Any]:
    """Log loss of two models on the pairs (player-game, strike) that both price with p within
    0.03-0.97, so the two sums compare like with like. Outcomes must agree."""
    left = own_range_pairs(a, family_a).select(*_PAIR_KEY, "y", pl.col(f"p_{family_a}").alias("pa"))
    right = own_range_pairs(b, family_b).select(
        *_PAIR_KEY, pl.col("y").alias("y_b"), pl.col(f"p_{family_b}").alias("pb")
    )
    both = left.join(right, on=_PAIR_KEY, how="inner")
    if both.filter(pl.col("y") != pl.col("y_b")).height:
        raise ValueError(f"{SPEC_ID}: head-to-head pairs disagree on the outcome")
    y = both["y"].to_numpy()
    n = both.height
    la = log_loss(both["pa"].to_numpy(), y) if n else 0.0
    lb = log_loss(both["pb"].to_numpy(), y) if n else 0.0
    return {
        "n_pairs": n,
        "log_loss_sum_a": la,
        "log_loss_sum_b": lb,
        "log_loss_mean_a": la / n if n else None,
        "log_loss_mean_b": lb / n if n else None,
    }


def e_alone_rows(rows: pl.DataFrame) -> tuple[pl.DataFrame, int]:
    """PRV-10 PRV-03 comparison: the same player-games with E > 0 and μ = E; also how many rows
    were left out."""
    out = rows.filter(pl.col("e") > 0).with_columns(pl.col("e").alias("mu"))
    return out, rows.height - out.height


def e_played_rows(rows: pl.DataFrame, ep: pl.DataFrame) -> tuple[pl.DataFrame, int]:
    """PRV-03 diagnostic: the same player-games with μ = E_played + m + G > 0; also how many
    rows were left out for μ ≤ 0."""
    full = with_e_played(rows, ep)
    out = full.filter(pl.col("mu") > 0)
    return out, full.height - out.height


def _score_all(
    rows: RowsBySeason,
    stat: str,
    fits: Mapping[str, WindowFit],
    pools: Mapping[str, YardsPools],
    *,
    model_version: str,
    families: Sequence[str],
    receptions_family: str | None,
) -> pl.DataFrame:
    parts = []
    for s in scored_seasons():
        w = _window(s)
        parts.append(
            season_pairs(
                rows[(s, stat)],
                stat,
                fits[w],
                pools[w],
                model_version=model_version,
                families=families,
                receptions_family=receptions_family,
                rec_rows=rows[(s, "receptions")] if stat == "receiving_yards" else None,
            )
        )
    return pl.concat(parts)


def _refit_all(
    rows: RowsBySeason,
    fits: Mapping[str, WindowFit],
    refit: Refit,
    families: Mapping[str, Sequence[str]],
) -> dict[str, WindowFit]:
    out = {}
    for s in scored_seasons():
        w = _window(s)
        by_stat = {st: pl.concat([rows[(t, st)] for t in fits[w].seasons]) for st in PRV_STATS}
        out[w] = refit(w, by_stat, families)
    return out


def fit_summary(fit: WindowFit) -> dict[str, Any]:
    """A WindowFit's fitted values for a report (no files are written for comparison fits)."""
    return {
        "seasons": list(fit.seasons),
        "nb_size": dict(fit.nb_size),
        "carries_size": dict(fit.carries_size),
        "hurdle": {g: [h.alpha, h.zero_mass] for g, h in fit.hurdle.items()},
        "shifted": {g: [s.alpha, s.shift] for g, s in fit.shifted.items()},
        "empirical_edges": {f"{st}/{g}": list(e.edges) for (st, g), e in fit.empirical.items()},
        "missing": dict(fit.missing),
    }


def run_evaluation(
    rows: RowsBySeason,
    *,
    fits: Mapping[str, WindowFit],
    pools: Mapping[str, YardsPools],
    refit: Refit,
    model_version: str,
    z_report: float,
    e_played: Mapping[int, pl.DataFrame] | None = None,
    on_step: Callable[[str], None] | None = None,
    keep_pairs: dict[str, pl.DataFrame] | None = None,
) -> dict[str, Any]:
    """PRV-10 walk-forward evaluation of every stat on μ = E + m + G (`rows` are training_rows
    per (season, stat) for the window seasons and the scored seasons; `fits` the S<S> window
    fits), then the PRV-03 comparisons: μ = E alone, and μ = E_played + m + G when `e_played`
    (season -> season_e_played frame) is given. Each comparison refits per window with `refit`
    and scores the main winner on its own in-range pairs, with a head-to-head log loss against
    the main winner on the pairs both price in range. Only the winning families are refitted
    ("the winning family is refitted per window"). `keep_pairs`, when given, receives each
    scored pair frame by name."""

    def step(msg: str) -> None:
        if on_step is not None:
            on_step(msg)

    out: dict[str, Any] = {"main": {}, "e_alone": {}, "variant_rows_dropped": {}}
    main_pairs: dict[str, pl.DataFrame] = {}
    winners: dict[str, str] = {}
    for stat in PRV_STATS:
        pairs = _score_all(
            rows,
            stat,
            fits,
            pools,
            model_version=model_version,
            families=FAMILIES[stat],
            receptions_family=winners.get("receptions"),
        )
        res = evaluate_stat(pairs, FAMILIES[stat], z_report=z_report)
        winners[stat] = res["winner"]
        out["main"][stat] = res
        main_pairs[stat] = pairs
        if keep_pairs is not None:
            keep_pairs[f"main_{stat}"] = pairs
        step(f"main {stat}: winner {res['winner']}")

    variants: dict[str, RowsBySeason] = {}
    dropped: dict[str, dict[str, int]] = {}
    e_rows: dict[tuple[int, str], pl.DataFrame] = {}
    for key, r in rows.items():
        e_rows[key], n = e_alone_rows(r)
        dropped.setdefault("e_alone", {})[f"{key[0]}/{key[1]}"] = n
    variants["e_alone"] = e_rows
    if e_played is not None:
        p_rows: dict[tuple[int, str], pl.DataFrame] = {}
        for key, r in rows.items():
            p_rows[key], n = e_played_rows(r, e_played[key[0]])
            dropped.setdefault("e_played", {})[f"{key[0]}/{key[1]}"] = n
        variants["e_played"] = p_rows
        out["e_played"] = {}
    out["variant_rows_dropped"] = dropped

    for name, vrows in variants.items():
        vfits = _refit_all(vrows, fits, refit, {st: (winners[st],) for st in PRV_STATS})
        out[f"{name}_fits"] = {w: fit_summary(f) for w, f in vfits.items()}
        step(f"{name}: refitted {sorted(vfits)}")
        for stat in PRV_STATS:
            fam = winners[stat]
            vp = _score_all(
                vrows,
                stat,
                vfits,
                pools,
                model_version=model_version,
                families=(fam,),
                receptions_family=winners["receptions"],
            )
            if keep_pairs is not None:
                keep_pairs[f"{name}_{stat}"] = vp
            out[name][stat] = {
                "family": fam,
                "prv11": prv11_summary(own_range_pairs(vp, fam), fam, z_report=z_report),
                "head_to_head": head_to_head(main_pairs[stat], fam, vp, fam),
            }
            step(f"{name} {stat}: done")
    return out
