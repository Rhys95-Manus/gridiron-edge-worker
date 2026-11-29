"""Read-only P1 comparison: the body of
tests/phase5/test_league_yac_censoring.py::test_replay_2024_completions_with_the_s2024_yac_table,
unchanged except the season (2021, 2022, 2023 and 2024 for reference), each with its own window's
YAC table via load_window_league(season) (S2021/S2022/S2023/S2024, v5 npz). Same filters, seed
and 50 replays. No fit; reads the nflverse pbp store for the season and the cached league npz."""

import numpy as np
import polars as pl

from ge.config import ActiveParams, load_params, use_params
from ge.ingest.raw import DATA_ROOT, read_latest
from ge.metrics import plays as pf
from ge.models.sim.backtest import load_window_league

tol = {"behind": 0.25, "short": 0.25, "intermediate": 0.25, "deep": 0.75}
print("season | window | " + " | ".join(f"{b} err (n)" for b in pf.DEPTH_BANDS) + " | test would pass?")
for season in (2021, 2022, 2023, 2024):
    pbp = read_latest(DATA_ROOT, "pbp", season)
    with use_params(ActiveParams(load_params(), None)):
        live = pbp.filter(pf.scrimmage() & ~pf.garbage())
        comp = live.filter(
            (pl.col("complete_pass") == 1)
            & (pl.col("sack") != 1)
            & pl.col("air_yards").is_not_null()
            & pl.col("yards_after_catch").is_not_null()
        ).with_columns(pf.depth_band().alias("band"))
    yac = load_window_league(season).yac
    rng = np.random.default_rng(20261029)
    errors, ns = {}, {}
    for b, name in enumerate(pf.DEPTH_BANDS):
        c = comp.filter(pl.col("band") == name)
        air = c["air_yards"].to_numpy().astype(np.float64)
        yl = c["yardline_100"].to_numpy().astype(np.float64)
        lo, hi = int(yac.lo[b]), int(yac.hi[b])
        u = rng.random((50, len(air)))
        idx = np.minimum(lo + np.searchsorted(yac.cum[lo:hi], u), hi - 1)
        sim = np.minimum(air + yac.values[idx], yl).mean()
        errors[name] = float(sim - c["yards_gained"].mean())
        ns[name] = c.height
    ok = all(abs(errors[k]) <= tol[k] for k in tol)
    print(f"{season} | S{season} | " + " | ".join(f"{errors[b]:+.3f} ({ns[b]})" for b in pf.DEPTH_BANDS)
          + f" | {'yes' if ok else 'no'}")
print("Data: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; data license not stated by the source")
