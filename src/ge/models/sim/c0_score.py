"""PRJ-02 C0 scorer (decision rows 2026-11-23 Q-C2 and 2026-11-27). Diagnosis only: never a gate
input, never a season 2021-2025.

Stop-rule test (Q-C2): for each variant, corr(variant mean margin, actual margin) against
corr(calibrated PRJ-01a spread, actual margin) on the same games. A variant meets the rule when
its point-estimate correlation is at least the reference minus the margin (config/sim.yaml
c0.stop_rule_corr_margin, 0.05). The difference is reported with a paired bootstrap SE: one
matrix of game resamples (c0.bootstrap_resamples, 2,000) drawn from numpy's default generator
seeded with c0.bootstrap_seed (20261127, Rhys 2026-11-27) is shared by every variant and the
reference, so each difference is paired. Only SINGLE_INPUT variants (tilt_x2 included) count
as a cause candidate, on the pooled 2019+2020 regular-season games; tilt_only and
baseline_seed2 are reported only. Rulings 2026-11-29: the paired interval (c0.bootstrap_interval,
95%) is the percentile interval of the same paired resamples; playoff games are excluded. Both
correlations are in-sample: the S2021 window was fitted on seasons that include 2019 and
2020."""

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
REGULAR_SEASON = "REG"  # nflverse schedules game_type of a regular-season game


@dataclass(frozen=True)
class ScorerSettings:
    resamples: int
    seed: int
    margin: float
    interval: float


@dataclass(frozen=True)
class PairedDiff:
    diff: float  # corr(variant, actual) - corr(reference, actual), full sample
    se: float  # SD (ddof 1) of the same difference over the paired game resamples
    lo: float | None = None  # percentile interval of the same resampled differences
    hi: float | None = None


def scorer_settings() -> ScorerSettings:
    """PRJ-02 C0: resamples, seed, stop-rule margin and interval from config/sim.yaml `c0`."""
    c = load_sim().c0
    return ScorerSettings(
        int(c.bootstrap_resamples.value),
        int(c.bootstrap_seed.value),
        float(c.stop_rule_corr_margin.value),
        float(c.bootstrap_interval.value),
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


def _mean(s: pl.Series) -> float:
    return float(np.mean(s.cast(pl.Float64).to_numpy()))


def paired_corr_bootstrap(
    sims: Mapping[str, np.ndarray],
    ref: np.ndarray,
    actual: np.ndarray,
    *,
    resamples: int,
    seed: int,
    interval: float | None = None,
) -> dict[str, PairedDiff]:
    """PRJ-02 C0 (Q-C2): corr(sim, actual) - corr(ref, actual) per variant, with its paired
    game-bootstrap SE and, when `interval` is given (ruling 2026-11-29), the percentile interval
    of the resampled differences. The index matrix rng.integers(0, n, size=(resamples, n)) is
    drawn once and shared by every variant and the reference."""
    n = len(actual)
    if resamples < 2 or n < 3:
        raise ValueError("PRJ-02 C0: the bootstrap needs at least 2 resamples and 3 games")
    if interval is not None and not 0.0 < interval < 1.0:
        raise ValueError(f"PRJ-02 C0: interval {interval} is not inside (0, 1)")
    idx = np.random.default_rng(seed).integers(0, n, size=(resamples, n))
    y = actual[idx]
    ref_full = _corr(ref, actual)
    ref_b = _rowcorr(ref[idx], y)
    out: dict[str, PairedDiff] = {}
    for v, x in sims.items():
        d = _rowcorr(x[idx], y) - ref_b
        if not np.all(np.isfinite(d)):
            raise ValueError(f"PRJ-02 C0: a resample of {v!r} has no variance")
        lo = hi = None
        if interval is not None:
            tail = (1.0 - interval) / 2.0
            lo, hi = (float(q) for q in np.quantile(d, [tail, 1.0 - tail]))
        out[v] = PairedDiff(_corr(x, actual) - ref_full, float(d.std(ddof=1)), lo, hi)
    return out


def regular_season_only(diag: pl.DataFrame, game_types: pl.DataFrame) -> pl.DataFrame:
    """PRJ-02 C0 (ruling 2026-11-29): the diagnosis rows of regular-season games only. Refuses a
    game missing from the schedule and a `postseason` flag that disagrees with its game_type."""
    d = diag.join(game_types.select("game_id", "game_type"), on="game_id", how="left")
    if d["game_type"].null_count():
        raise ValueError("PRJ-02 C0: diagnosis games missing from the schedule")
    reg = d["game_type"] == REGULAR_SEASON
    if "postseason" in d.columns and (d["postseason"] == reg).any():
        raise ValueError("PRJ-02 C0: the postseason flag disagrees with the schedule game_type")
    return d.filter(reg).drop("game_type")


def levels(diag: pl.DataFrame, actual: pl.DataFrame, scored: Sequence[str]) -> pl.DataFrame:
    """PRJ-02 C0 (ruling 2026-11-29): per scope (pooled, then each season) and variant, over the
    scored games: n, mean simulated home margin and total, and the actual mean home margin and
    total on the same games."""
    d = diag.filter(pl.col("game_id").is_in(list(scored))).join(
        actual.select("game_id", "actual_margin", "actual_total"), on="game_id", how="left"
    )
    d = d.with_columns(pl.col("season").cast(pl.Int64))
    seasons = sorted(set(d["season"].to_list()))
    scopes: list[tuple[str, pl.DataFrame]] = [(POOLED, d)]
    scopes += [(str(s), d.filter(pl.col("season") == s)) for s in seasons]
    rows = []
    for name, g in scopes:
        for v in VARIANTS:
            x = g.filter(pl.col("variant") == v)
            rows.append(
                {
                    "scope": name,
                    "variant": v,
                    "n": x.height,
                    "mean_margin": _mean(x["margin_mean"]),
                    "mean_total": _mean(x["total_mean"]),
                    "actual_mean_margin": _mean(x["actual_margin"]),
                    "actual_mean_total": _mean(x["actual_total"]),
                }
            )
    return pl.DataFrame(rows)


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


def score(
    wide: pl.DataFrame,
    *,
    resamples: int,
    seed: int,
    margin: float,
    interval: float | None = None,
) -> pl.DataFrame:
    """PRJ-02 C0: one row per scope (pooled, then each season) and variant: n, SD of the
    variant's mean margins, corr with the PRJ-01a spread, corr with the actual margin, the
    reference corr(PRJ-01a, actual), the paired difference, SE and (with `interval`) its
    percentile interval lo/hi, and whether it meets the stop rule (point estimates). Each scope
    draws its own index matrix from `seed`."""
    seasons = sorted(set(wide["season"].to_list()))
    scopes: list[tuple[str, pl.DataFrame]] = [(POOLED, wide)]
    scopes += [(str(s), wide.filter(pl.col("season") == s)) for s in seasons]
    rows = []
    for name, d in scopes:
        y = d["actual_margin"].to_numpy()
        ref = d["prj01a_spread"].to_numpy()
        sims = {v: d[v].to_numpy() for v in VARIANTS}
        boot = paired_corr_bootstrap(
            sims, ref, y, resamples=resamples, seed=seed, interval=interval
        )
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
                    "lo": boot[v].lo,
                    "hi": boot[v].hi,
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
    """PRJ-02 C0: the chunk rows of regular-season games (ruling 2026-11-29: playoffs
    excluded), actual home margins and totals, and the expected regular-season game ids of
    `seasons` in kickoff order. Every season is checked (holdout first, then training seasons of
    the window) before any read."""
    window_season = parse_window(window)
    for s in seasons:
        check_season(s, window_season)
    frames, actual, expected, types = [], [], {}, []
    for s in seasons:
        files = sorted((root / model_version / f"season={s}").glob("chunk=*.parquet"))
        if not files:
            raise ValueError(f"PRJ-02 C0: no chunk files for {model_version} season {s}")
        frames += [pl.read_parquet(f) for f in files]
        sched = _season_schedule(s, data_root)
        types.append(sched.select("game_id", "game_type"))
        reg = set(sched.filter(pl.col("game_type") == REGULAR_SEASON)["game_id"].to_list())
        expected[s] = [g for g in season_games(s) if g in reg]
        sc = sched.drop_nulls(["home_score", "away_score"])
        actual.append(
            sc.select(
                "game_id",
                (pl.col("home_score") - pl.col("away_score"))
                .cast(pl.Float64)
                .alias("actual_margin"),
                (pl.col("home_score") + pl.col("away_score"))
                .cast(pl.Float64)
                .alias("actual_total"),
            )
        )
    diag = regular_season_only(pl.concat(frames, how="diagonal_relaxed"), pl.concat(types))
    return diag, pl.concat(actual), expected


def write_report(
    table: pl.DataFrame,
    path: Path,
    *,
    resamples: int,
    seed: int,
    margin: float,
    window: str,
    excluded: pl.DataFrame,
    interval: float | None = None,
    levels: pl.DataFrame | None = None,
) -> None:
    """PRJ-02 C0: the score table as markdown, with settings, disclosure, the paired interval
    and levels (rulings 2026-11-29) when given, the excluded games (excluded_games) and
    attribution."""
    cand = cause_candidates(table)

    def _f(v: float | None, fmt: str) -> str:
        return "n/a" if v is None else format(v, fmt)

    pct = "n/a" if interval is None else f"{interval * 100:g}%"
    lines = [
        "# PRJ-02 C0 diagnosis score (diagnosis only; not a gate result)",
        "",
        f"Fit window {window}. Training seasons simulated with a test-season window: in-sample,",
        "disclosed (decision row 2026-11-23, Q2). Stop-rule test (Q-C2): corr(variant mean",
        "margin, actual margin) is at least corr(calibrated PRJ-01a spread, actual margin) minus",
        f"{margin} on the same games, judged on point estimates.",
        "Verdict scope (decision row 2026-11-29): pooled 2019+2020 regular-season games, the",
        "single-input variants plus tilt_x2 (one mechanism); tilt_only and baseline_seed2 are",
        "reported, not used for the verdict. Playoff games are excluded (regular season only).",
        f"Paired game bootstrap: {resamples} resamples, seed {seed} (decision row 2026-11-27),",
        "unstratified, one index matrix per scope shared by every variant and PRJ-01a.",
        f"diff = corr actual - corr ref; {pct} interval = percentile interval of the paired",
        "resampled differences.",
        "",
        "| scope | variant | verdict | n | SD margin | corr PRJ-01a | corr actual | corr ref |"
        f" diff | SE | {pct} interval | meets |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in table.iter_rows(named=True):
        lines.append(
            f"| {r['scope']} | {r['variant']} | {'yes' if r['single_input'] else 'no'} | "
            f"{r['n']} | {r['sd_margin']:.3f} | {r['corr_prj01a']:.3f} | "
            f"{r['corr_actual']:.3f} | {r['corr_ref']:.3f} | {r['diff']:+.3f} | "
            f"{r['se']:.3f} | [{_f(r.get('lo'), '+.3f')}, {_f(r.get('hi'), '+.3f')}] | "
            f"{'yes' if r['meets'] else 'no'} |"
        )
    lines += [
        "",
        "Cause candidates (pooled regular season, single-input or tilt_x2, meets): "
        + (", ".join(cand) if cand else "none"),
        "",
    ]
    if levels is not None:
        lines += [
            "Levels on the scored games: mean home margin and mean total (points per game,",
            "both teams), simulated per variant and actual on the same games.",
            "",
            "| scope | variant | n | mean home margin | actual mean home margin | mean total |"
            " actual mean total |",
            "|---|---|---|---|---|---|---|",
            *(
                f"| {r['scope']} | {r['variant']} | {r['n']} | {r['mean_margin']:+.2f} | "
                f"{r['actual_mean_margin']:+.2f} | {r['mean_total']:.2f} | "
                f"{r['actual_mean_total']:.2f} |"
                for r in levels.iter_rows(named=True)
            ),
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
