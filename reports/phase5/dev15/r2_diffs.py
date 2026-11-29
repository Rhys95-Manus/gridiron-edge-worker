"""Read-only: the body of tests/phase5/test_runs_sacks_situation.py::
test_replay_run_yards_by_down_with_the_window_table, copied unchanged (same filters, seed
20261030, 40 replays, tolerances), but printing every down's sim mean, actual mean, diff and
tolerance instead of stopping at the first failed assert. Seasons 2024 and 2023."""

import numpy as np
import polars as pl

from ge.config import ActiveParams, load_params, use_params
from ge.ingest.raw import DATA_ROOT, read_latest
from ge.metrics import plays as pf
from ge.models.sim.backtest import load_window_league
from ge.models.sim.league import LATE_DOWN, RUN_SIT0, SIT_CELLS, situation_cell
from ge.models.sim.settings import load_sim

print("season | down group | n | sim mean | actual mean | diff | tolerance | pass")
for season in (2024, 2023):
    pbp = read_latest(DATA_ROOT, "pbp", season)
    with use_params(ActiveParams(load_params(), None)):
        runs = pbp.filter(pf.scrimmage() & ~pf.garbage()).filter(pf.designed_run())
        runs = runs.with_columns(pf.run_cell().alias("cell"))
    late = (pl.col("down") >= 3) & (pl.col("ydstogo") > 2)
    runs = runs.filter(~((pl.col("down") >= 3) & (pl.col("ydstogo") <= 2)))
    idx_map = {c: i for i, c in enumerate(pf.RUN_CELLS)}
    cell = runs["cell"].replace_strict(idx_map, return_dtype=pl.Int64).to_numpy()
    sit = situation_cell(runs["down"].to_numpy(), runs["ydstogo"].to_numpy(),
                         load_sim().situation_yards.distance_upper.value)  # fmt: skip
    is_late = runs.select(late).to_series().to_numpy()
    cat = np.where(is_late, LATE_DOWN, RUN_SIT0 + cell * SIT_CELLS + sit)
    t = load_window_league(season).run_yards
    src = t.source[cat]
    yl = runs["yardline_100"].to_numpy().astype(np.float64)
    rng = np.random.default_rng(20261030)
    sim = np.zeros((40, runs.height))
    for k in np.unique(src):
        m = src == k
        lo, hi = int(t.lo[k]), int(t.hi[k])
        i = np.minimum(lo + np.searchsorted(t.cum[lo:hi], rng.random((40, int(m.sum())))), hi - 1)
        sim[:, m] = np.minimum(t.values[i], yl[m])
    df = runs.with_columns(pl.Series("sim", sim.mean(axis=0)))
    for name, f, tol in (("1st", pl.col("down") == 1, 0.20), ("2nd", pl.col("down") == 2, 0.20),
                         ("3rd/4th", late, 0.75)):  # fmt: skip
        part = df.filter(f)
        s, a = float(part["sim"].mean()), float(part["yards_gained"].mean())  # type: ignore[arg-type]
        print(f"{season} | {name} | {part.height} | {s:.3f} | {a:.3f} | {s - a:+.3f} | {tol:.2f} | "
              f"{'yes' if abs(s - a) <= tol else 'NO'}")
print("Data: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; data license not stated by the source")
