"""Read-only: actual 2024 early-down FG eligible snaps on dev16's 270 simulated games, with the
committed rule (sim_fits.early_fg_rows, config/sim.yaml early_fg) and the S2024 fitted M4 model
read from config/params_fitted/v5/S2024.yaml. Baseline for the proposed sim counter split
(reach = eligible snaps per team-game, rate = attempts per eligible snap)."""

import numpy as np
import polars as pl
import yaml

from ge.fit.sim_fits import early_fg_rows
from ge.ingest.raw import DATA_ROOT, read_latest
from ge.models.sim.arrays import EARLY_FG_TERMS, early_fg_key
from ge.models.sim.settings import load_sim

sim = pl.read_parquet(r"C:\gridiron-edge-worker\data\sim_runs\phase5-dev16\season=2024.parquet").filter(
    pl.col("skip_reason").is_null())
ids = sim["game_id"].to_list()
TG = 2 * len(ids)
pbp = read_latest(DATA_ROOT, "pbp", 2024).filter(pl.col("game_id").is_in(ids)).with_columns(
    pl.lit(0).alias("week_index"), pl.col("qtr").cast(pl.Int64))
e = load_sim().early_fg
rows = early_fg_rows(pbp, max_seconds=e.max_seconds.value, max_yardline=e.max_yardline.value,
                     q4_score_min=e.q4_score_min.value, q4_score_max=e.q4_score_max.value,
                     periods=list(e.periods.value))
fit = yaml.safe_load(open(r"C:\gridiron-edge-worker\config\params_fitted\v5\S2024.yaml", encoding="utf-8"))
flat = {}
for v in fit.values():
    if isinstance(v, dict):
        flat.update({k: x for k, x in v.items() if isinstance(x, dict) and "value" in x})
b = np.array([flat[early_fg_key(t)]["value"] for t in EARLY_FG_TERMS])
s, t = rows["seconds"].to_numpy(), rows["timeout"].to_numpy()
p = 1 / (1 + np.exp(-(b[0] + b[1] * s + b[2] * t + b[3] * s * t)))
k = rows["kick"].to_numpy()
print(f"2024 actual on {len(ids)} games ({TG} team-games): eligible snaps {rows.height} ({rows.height / TG:.3f}/tg), "
      f"kicks {int(k.sum())} ({k.sum() / TG:.3f}/tg), kicks per eligible snap {k.mean():.3f}, "
      f"S2024 M4 mean P {p.mean():.3f} (predicted {p.sum() / TG:.3f}/tg)")
print("by seconds bin x timeout: snaps/tg | kick rate | M4 mean P")
for lo, hi in ((0, 5), (6, 10), (11, 20), (21, 30)):
    for to in (0.0, 1.0):
        m = (s >= lo) & (s <= hi) & (t == to)
        if m.any():
            print(f"  {lo:>2}-{hi:<2} s, timeout {int(to)}: {m.sum() / TG:.3f} | {k[m].mean():.3f} | {p[m].mean():.3f}  (n {m.sum()})")
print("Data: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; "
      "data license not stated by the source")
