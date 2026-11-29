"""PRJ-02 C0 scorer (decision rows 2026-11-23 Q-C2 and 2026-11-27). Diagnosis only: never a gate
input, never a season 2021-2025.

Stop-rule test (Q-C2): for each variant, corr(variant mean margin, actual margin) against
corr(calibrated PRJ-01a spread, actual margin) on the same games. A variant meets the rule when
its point-estimate correlation is at least the reference minus the margin (config/sim.yaml
c0.stop_rule_corr_margin, 0.05). The difference is reported with a paired bootstrap SE: one
matrix of game resamples (c0.bootstrap_resamples, 2,000) drawn from numpy's default generator
seeded with c0.bootstrap_seed (20261127, Rhys 2026-11-27) is shared by every variant and the
reference, so each difference is paired. Only SINGLE_INPUT variants count as a cause candidate,
on the pooled 2019+2020 games. Both correlations are in-sample: the S2021 window was fitted on
seasons that include 2019 and 2020."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import polars as pl

from ge.config import ATTRIBUTION
from ge.ingest.raw import DATA_ROOT
from ge.models.sim.backtest import season_games
from ge.models.sim.diagnosis import DIAG_ROOT, SINGLE_INPUT, VARIANTS, check_season, parse_window
from ge.models.sim.gate import _season_schedule
from ge.models.sim.settings import load_sim

POOLED = "pooled"


@dataclass(frozen=True)
class ScorerSettings:
    resamples: int
    seed: int
    margin: float


@dataclass(frozen=True)
class PairedDiff:
    diff: float  # corr(variant, actual) - corr(reference, actual), full sample
    se: float  # SD (ddof 1) of the same difference over the paired game resamples


def scorer_settings() -> ScorerSettings:
    """PRJ-02 C0: resamples, seed and stop-rule margin from config/sim.yaml `c0`."""
    c = load_sim().c0
    return ScorerSettings(
        int(c.bootstrap_resamples.value),
        int(c.bootstrap_seed.value),
        float(c.stop_rule_corr_margin.value),
    )


def meets_stop_rule(corr_variant: float, corr_ref: float, margin: float) -> bool:
    """PRJ-02 C0 (Q-C2): the variant's correlation is within `margin` of the reference or above
    it (point estimates)."""
    return bool(corr_variant >= corr_ref - margin)


def _rowcorr(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Pearson correlation of each row of x with the same row of y."""
    xc = x - x.mean(axis=1, keepdims=True)
    yc = y - y.mean(axis=1, keepdims=True)
    return np.asarray(
        (xc * yc).sum(axis=1) / np.sqrt((xc * xc).sum(axis=1) * (yc * yc).sum(axis=1))
    )


def _corr(x: np.ndarray, y: np.ndarray) -> float:
    return float(_rowcorr(x[None, :], y[None, :])[0])


def paired_corr_bootstrap(
    sims: Mapping[str, np.ndarray],
    ref: np.ndarray,
    actual: np.ndarray,
    *,
    resamples: int,
    seed: int,
) -> dict[str, PairedDiff]:
    """PRJ-02 C0 (Q-C2): corr(sim, actual) - corr(ref, actual) per variant, with its paired
    game-bootstrap SE. The index matrix rng.integers(0, n, size=(resamples, n)) is drawn once
    and shared by every variant and the reference."""
    n = len(actual)
    if resamples < 2 or n < 3:
        raise ValueError("PRJ-02 C0: the bootstrap needs at least 2 resamples and 3 games")
    idx = np.random.default_rng(seed).integers(0, n, size=(resamples, n))
    y = actual[idx]
    ref_full = _corr(ref, actual)
    ref_b = _rowcorr(ref[idx], y)
    out: dict[str, PairedDiff] = {}
    for v, x in sims.items():
        d = _rowcorr(x[idx], y) - ref_b
        if not np.all(np.isfinite(d)):
            raise ValueError(f"PRJ-02 C0: a resample of {v!r} has no variance")
        out[v] = PairedDiff(_corr(x, actual) - ref_full, float(d.std(ddof=1)))
    return out


def scored_games(
    diag: pl.DataFrame,
    actual: pl.DataFrame,
    expected: Mapping[int, Sequence[str]],
    *,
    window: str = "S2021",
) -> pl.DataFrame:
    """PRJ-02 C0: one row per scored game (game_id, season, actual_margin, prj01a_spread, one
    mean-margin column per variant). Refuses another fit window, a game or variant row missing
    from a season (Q-C3: full seasons) and duplicate rows. A game whose margin, PRJ-01a spread
    or actual result is missing for any variant is dropped from every variant."""
    windows = set(diag["fit_window"].unique().to_list())
    if windows != {window}:
        raise ValueError(f"PRJ-02 C0: fit windows {sorted(map(str, windows))}, expected {window}")
    want = pl.DataFrame(
        [(g, v) for ids in expected.values() for g in ids for v in VARIANTS],
        schema=["game_id", "variant"],
        orient="row",
    )
    have = diag.select("game_id", "variant")
    if have.is_duplicated().any():
        raise ValueError("PRJ-02 C0: duplicate game and variant rows")
    missing = want.join(have, on=["game_id", "variant"], how="anti")
    extra = have.join(want, on=["game_id", "variant"], how="anti")
    if missing.height or extra.height:
        raise ValueError(
            f"PRJ-02 C0: {missing.height} expected game/variant rows missing and "
            f"{extra.height} unexpected (full seasons only, Q-C3)"
        )
    wide = diag.pivot(on="variant", index=["game_id", "season"], values="margin_mean")
    ref = diag.filter(pl.col("variant") == "baseline").select("game_id", "prj01a_spread")
    out = (
        wide.join(ref, on="game_id", how="left")
        .join(actual.select("game_id", "actual_margin"), on="game_id", how="left")
        .drop_nulls(["actual_margin", "prj01a_spread", *VARIANTS])
    )
    return out.select(
        "game_id",
        pl.col("season").cast(pl.Int64),
        pl.col("actual_margin").cast(pl.Float64),
        pl.col("prj01a_spread").cast(pl.Float64),
        *(pl.col(v).cast(pl.Float64) for v in VARIANTS),
    ).sort("game_id")


def excluded_games(diag: pl.DataFrame, actual: pl.DataFrame) -> pl.DataFrame:
    """PRJ-02 C0 (decision row 2026-11-28): the games scored_games drops, one row each (game_id,
    season, reason): the build's skip reason; else the first variant with no simulated margin;
    else no PRJ-01a spread; else no actual result."""
    has_result = set(actual.drop_nulls("actual_margin")["game_id"].to_list())
    skip = diag["skip_reason"] if "skip_reason" in diag.columns else pl.Series([None] * diag.height)
    d = diag.select("game_id", "season", "variant", "margin_mean", "prj01a_spread").with_columns(
        skip.cast(pl.Utf8).alias("skip_reason")
    )
    order = {v: i for i, v in enumerate(VARIANTS)}
    rows: list[tuple[str, int, str]] = []
    for (gid, season), g in d.group_by("game_id", "season"):
        reasons = g["skip_reason"].drop_nulls()
        no_margin = sorted(
            g.filter(pl.col("margin_mean").is_null())["variant"], key=lambda v: order[v]
        )
        base = g.filter(pl.col("variant") == "baseline")["prj01a_spread"]
        if reasons.len():
            why = str(reasons[0])
        elif no_margin:
            why = f"no simulated margin for {no_margin[0]}"
        elif base.len() == 0 or base[0] is None:
            why = "no PRJ-01a spread"
        elif gid not in has_result:
            why = "no actual result"
        else:
            continue
        rows.append((str(gid), int(season), why))
    return pl.DataFrame(
        sorted(rows, key=lambda r: (r[1], r[0])),
        schema={"game_id": pl.Utf8, "season": pl.Int64, "reason": pl.Utf8},
        orient="row",
    )


def score(wide: pl.DataFrame, *, resamples: int, seed: int, margin: float) -> pl.DataFrame:
    """PRJ-02 C0: one row per scope (pooled, then each season) and variant: n, SD of the
    variant's mean margins, corr with the PRJ-01a spread, corr with the actual margin, the
    reference corr(PRJ-01a, actual), the paired difference and SE, and whether it meets the
    stop rule. Each scope draws its own index matrix from `seed`."""
    seasons = sorted(set(wide["season"].to_list()))
    scopes: list[tuple[str, pl.DataFrame]] = [(POOLED, wide)]
    scopes += [(str(s), wide.filter(pl.col("season") == s)) for s in seasons]
    rows = []
    for name, d in scopes:
        y = d["actual_margin"].to_numpy()
        ref = d["prj01a_spread"].to_numpy()
        sims = {v: d[v].to_numpy() for v in VARIANTS}
        boot = paired_corr_bootstrap(sims, ref, y, resamples=resamples, seed=seed)
        corr_ref = _corr(ref, y)
        for v, x in sims.items():
            corr_actual = _corr(x, y)
            rows.append(
                {
                    "scope": name,
                    "variant": v,
                    "single_input": v in SINGLE_INPUT,
                    "n": d.height,
                    "sd_margin": float(x.std()),
                    "corr_prj01a": _corr(x, ref),
                    "corr_actual": corr_actual,
                    "corr_ref": corr_ref,
                    "diff": boot[v].diff,
                    "se": boot[v].se,
                    "meets": meets_stop_rule(corr_actual, corr_ref, margin),
                }
            )
    return pl.DataFrame(rows)


def cause_candidates(table: pl.DataFrame) -> list[str]:
    """PRJ-02 C0 (Q-C2): single-input variants that meet the stop rule on the pooled games."""
    d = table.filter((pl.col("scope") == POOLED) & pl.col("single_input") & pl.col("meets"))
    return d["variant"].to_list()


def load_inputs(
    seasons: Sequence[int],
    *,
    model_version: str,
    window: str,
    root: Path = DIAG_ROOT,
    data_root: Path = DATA_ROOT,
) -> tuple[pl.DataFrame, pl.DataFrame, dict[int, list[str]]]:
    """PRJ-02 C0: the chunk files, actual home margins and expected game ids of `seasons`.
    Every season is checked (holdout first, then training seasons of the window) before any
    read."""
    window_season = parse_window(window)
    for s in seasons:
        check_season(s, window_season)
    frames, actual, expected = [], [], {}
    for s in seasons:
        files = sorted((root / model_version / f"season={s}").glob("chunk=*.parquet"))
        if not files:
            raise ValueError(f"PRJ-02 C0: no chunk files for {model_version} season {s}")
        frames += [pl.read_parquet(f) for f in files]
        expected[s] = season_games(s)
        sc = _season_schedule(s, data_root).drop_nulls(["home_score", "away_score"])
        actual.append(
            sc.select(
                "game_id",
                (pl.col("home_score") - pl.col("away_score"))
                .cast(pl.Float64)
                .alias("actual_margin"),
            )
        )
    return pl.concat(frames, how="diagonal_relaxed"), pl.concat(actual), expected


def write_report(
    table: pl.DataFrame,
    path: Path,
    *,
    resamples: int,
    seed: int,
    margin: float,
    window: str,
    excluded: pl.DataFrame,
) -> None:
    """PRJ-02 C0: the score table as markdown, with settings, disclosure, the excluded games
    (excluded_games) and attribution."""
    cand = cause_candidates(table)
    lines = [
        "# PRJ-02 C0 diagnosis score (diagnosis only; not a gate result)",
        "",
        f"Fit window {window}. Training seasons simulated with a test-season window: in-sample,",
        "disclosed (decision row 2026-11-23, Q2). Stop-rule test (Q-C2): corr(variant mean",
        "margin, actual margin) is at least corr(calibrated PRJ-01a spread, actual margin) minus",
        f"{margin} on the same games; only single-input variants count, on the pooled games.",
        f"Paired game bootstrap: {resamples} resamples, seed {seed} (decision row 2026-11-27).",
        "",
        "| scope | variant | single | n | SD margin | corr PRJ-01a | corr actual | corr ref |"
        " diff | SE | meets |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in table.iter_rows(named=True):
        lines.append(
            f"| {r['scope']} | {r['variant']} | {'yes' if r['single_input'] else 'no'} | "
            f"{r['n']} | {r['sd_margin']:.3f} | {r['corr_prj01a']:.3f} | "
            f"{r['corr_actual']:.3f} | {r['corr_ref']:.3f} | {r['diff']:+.3f} | "
            f"{r['se']:.3f} | {'yes' if r['meets'] else 'no'} |"
        )
    lines += [
        "",
        "Cause candidates (pooled, single-input, meets): " + (", ".join(cand) if cand else "none"),
        "",
    ]
    if excluded.height == 0:
        lines.append("Excluded games: none")
    else:
        lines += [
            f"Excluded games: {excluded.height}, dropped from every variant",
            "(decision row 2026-11-28: the 2019 schedule names the Raiders OAK, play-by-play and",
            "the ratings name them LV, so their games are skipped rather than built with",
            "mismatched inputs).",
            "",
            "| game | season | reason |",
            "|---|---|---|",
            *(f"| {g} | {s} | {why} |" for g, s, why in excluded.iter_rows()),
        ]
    lines += [
        "",
        f"{ATTRIBUTION}",
        "",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")
