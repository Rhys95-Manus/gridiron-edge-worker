"""Read-only detail for R-2 and R-1. Copies of the two test bodies, unchanged in rows, seeds,
replays and tolerances, printing every group instead of stopping at an assert:
- R-2 (tests/phase5/test_runs_sacks_situation.py, seed 20261030, 40 replays): per down group,
  sim mean, actual mean, diff, SE (actual sd / sqrt(n), for reference only: R-2's tolerances are
  fixed 0.20 / 0.20 / 0.75), tolerance, n. Seasons 2024 and 2023.
- R-1 (tests/phase5/test_run_situation_replay.py, seed 20261112, 40 replays): 2nd-down cells,
  2023 and 2024, with sim and actual means; tolerance max(0.20, 3 x SE)."""

import numpy as np
import polars as pl

from ge.config import ActiveParams, load_params, use_params
from ge.ingest.raw import DATA_ROOT, read_latest
from ge.metrics import plays as pf
from ge.models.sim.backtest import load_window_league
from ge.models.sim.league import LATE_DOWN, RUN_SIT0, SIT_CELLS, SIT_DIST_BINS, situation_cell
from ge.models.sim.settings import load_sim

EDGES = load_sim().situation_yards.distance_upper.value
BINLAB = ("1-2", "3-6", "7-10", "11+")


def runs_of(season: int) -> pl.DataFrame:
    pbp = read_latest(DATA_ROOT, "pbp", season)
    with use_params(ActiveParams(load_params(), None)):
        r = pbp.filter(pf.scrimmage() & ~pf.garbage()).filter(pf.designed_run())
        return r.with_columns(pf.run_cell().alias("cell"))


def replay(runs: pl.DataFrame, cat: np.ndarray, season: int, seed: int, reps: int) -> np.ndarray:
    t = load_window_league(season).run_yards
    src = t.source[cat]
    yl = runs["yardline_100"].to_numpy().astype(np.float64)
    rng = np.random.default_rng(seed)
    sim = np.zeros((reps, runs.height))
    for k in np.unique(src):
        m = src == k
        lo, hi = int(t.lo[k]), int(t.hi[k])
        i = np.minimum(lo + np.searchsorted(t.cum[lo:hi], rng.random((reps, int(m.sum())))), hi - 1)
        sim[:, m] = np.minimum(t.values[i], yl[m])
    return sim.mean(axis=0)


idx_map = {c: i for i, c in enumerate(pf.RUN_CELLS)}
print("R-2 | season | down | n | sim | actual | diff | SE | tolerance | pass")
r1_rows = []
for season in (2024, 2023):
    base = runs_of(season)
    # R-2 body
    late = (pl.col("down") >= 3) & (pl.col("ydstogo") > 2)
    runs = base.filter(~((pl.col("down") >= 3) & (pl.col("ydstogo") <= 2)))
    cell = runs["cell"].replace_strict(idx_map, return_dtype=pl.Int64).to_numpy()
    sit = situation_cell(runs["down"].to_numpy(), runs["ydstogo"].to_numpy(), EDGES)
    is_late = runs.select(late).to_series().to_numpy()
    cat = np.where(is_late, LATE_DOWN, RUN_SIT0 + cell * SIT_CELLS + sit)
    df = runs.with_columns(pl.Series("sim", replay(runs, cat, season, 20261030, 40)))
    for name, f, tol in (("1st", pl.col("down") == 1, 0.20), ("2nd", pl.col("down") == 2, 0.20),
                         ("3rd/4th", late, 0.75)):  # fmt: skip
        part = df.filter(f)
        y = part["yards_gained"].to_numpy().astype(float)
        s, a = float(part["sim"].mean()), float(y.mean())  # type: ignore[arg-type]
        se = float(y.std(ddof=1) / np.sqrt(len(y)))
        print(f"R-2 | {season} | {name} | {part.height} | {s:.3f} | {a:.3f} | {s - a:+.3f} | {se:.3f} | "
              f"{tol:.2f} | {'yes' if abs(s - a) <= tol else 'NO'}")
    # R-1 body (downs 1-2)
    r1 = base.filter(pl.col("down").is_in([1, 2])).drop_nulls(["ydstogo", "yardline_100"])
    sit1 = situation_cell(r1["down"].to_numpy(), r1["ydstogo"].to_numpy(), EDGES)
    cell1 = r1["cell"].replace_strict(idx_map, return_dtype=pl.Int64).to_numpy()
    sm = replay(r1, RUN_SIT0 + cell1 * SIT_CELLS + sit1, season, 20261112, 40)
    act = r1["yards_gained"].to_numpy().astype(float)
    for s in range(SIT_DIST_BINS, 2 * SIT_DIST_BINS):  # 2nd-down cells
        m = sit1 == s
        n = int(m.sum())
        se = float(act[m].std(ddof=1) / np.sqrt(n))
        d = float(sm[m].mean() - act[m].mean())
        r1_rows.append(f"R-1 | {season} | 2nd & {BINLAB[s - SIT_DIST_BINS]} | {n} | {sm[m].mean():.3f} | "
                       f"{act[m].mean():.3f} | {d:+.3f} | {se:.3f} | {max(0.20, 3 * se):.3f} | "
                       f"{n * d:+.1f}")
print("\nR-1 | season | cell | n | sim | actual | diff | SE | tolerance | n x diff (yards)")
for r in r1_rows:
    print(r)
print("Data: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; data license not stated by the source")
