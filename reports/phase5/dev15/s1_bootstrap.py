"""Read-only S-1 by season with a game bootstrap (method chosen by Rhys 2026-11-14: bootstrap by
game). For each season 2016-2024, the existing ge.fit.sim_fits.sticks_rows + fit_sticks on that
season's cached core rows (data/fit_work/v5/sim/season=<S>/core.parquet), unit weights, config
`sticks` values unchanged. week_index is set to the game's ordinal so each row carries its game;
with h = 1e300 every weight is exactly 1, so this changes nothing in the fit (checked: n_eff == n).
Each replicate resamples the season's games with replacement (all plays of a drawn game, as many
times as it is drawn) and refits; O and E are both recomputed. Interval: 2.5 and 97.5 percentiles
of the replicate raw q (1 - O/E, before the [0, 1] clamp). Choices made here, not ruled: B = 2000
replicates, seed numpy default_rng([20261114, season]), percentile interval. A replicate whose E
falls below sticks.min_expected raises in fit_sticks and is counted, not used."""

import time

import numpy as np
import polars as pl

from ge.config import ActiveParams, load_params, use_params
from ge.fit.sim_fits import fit_sticks, sticks_rows
from ge.models.sim.arrays import STICKS_KINDS
from ge.models.sim.settings import load_sim

W = r"C:\gridiron-edge-worker\data\fit_work\v5\sim"
B = 2000
st = load_sim().sticks
kw = dict(h=1e300, togo_min=st.togo_min.value, togo_max=st.togo_max.value,
          distance_upper=st.distance_upper.value, min_gap=st.min_gap.value,
          min_expected=st.min_expected.value)
print(f"B = {B}; interval = 2.5/97.5 percentiles of replicate raw q")
print("season | kind | games | n | O | E | q | 95% interval | replicates raised")
for s in range(2016, 2025):
    t0 = time.time()
    core = pl.read_parquet(rf"{W}\season={s}\core.parquet")
    assert core["season"].unique().to_list() == [s], s
    games = sorted(core["game_id"].unique().to_list())
    gmap = pl.DataFrame({"game_id": games, "week_index": np.arange(len(games))})
    with use_params(ActiveParams(load_params(), None)):
        rows = sticks_rows(core.join(gmap, on="game_id", how="left"))
    G = len(games)
    base = fit_sticks(rows, target_index=G, **kw)
    for k in range(len(STICKS_KINDS)):
        assert abs(base.n_eff[k] - base.n[k]) < 1e-6 * base.n[k]  # unit weights
    gi = rows["week_index"].to_numpy()
    rng = np.random.default_rng([20261114, s])
    reps: list[list[float]] = [[] for _ in STICKS_KINDS]
    raised = 0
    for _ in range(B):
        cnt = np.bincount(rng.integers(0, G, size=G), minlength=G)
        idx = np.repeat(np.arange(rows.height), cnt[gi])
        try:
            f = fit_sticks(rows[idx], target_index=G, **kw)
        except NotImplementedError:
            raised += 1
            continue
        for k in range(len(STICKS_KINDS)):
            reps[k].append(f.raw[k])
    for k, name in enumerate(STICKS_KINDS):
        lo, hi = np.percentile(reps[k], [2.5, 97.5])
        print(f"{s} | {name} | {G} | {base.n[k]} | {base.observed[k]:.0f} | {base.expected[k]:.1f} | "
              f"{base.raw[k]:.3f} | [{lo:.3f}, {hi:.3f}] | {raised}")
    print(f"   ({time.time() - t0:.0f} s)", flush=True)
print("Data: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; data license not stated by the source")
