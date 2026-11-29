"""Read-only: per season 2016-2024 (never 2025), share of running-clock snaps inside 2:00 of Q2/Q4
followed by a timeout before the next snap (league._snap_pairs pairs), and mean runoff without one."""

import polars as pl

from ge.ingest.raw import DATA_ROOT, read_latest
from ge.models.sim.league import RUNNING_CLOCK, _snap_pairs

print("season | running-clock pairs | share with a timeout | Q2 share | Q4 share | runoff without (s)")
for s in range(2016, 2025):
    _, nxt = _snap_pairs(read_latest(DATA_ROOT, "pbp", s))
    p = nxt.filter((pl.col("half_seconds_remaining") <= 120) & pl.col("qtr").is_in([2, 4])
                   & pl.col("cat_name").is_in(RUNNING_CLOCK) & pl.col("_to_n").is_not_null()
                   & pl.col("_gsr_n").is_not_null()).with_columns((pl.col("_to_n") > pl.col("_to")).alias("to"))
    q = {k: p.filter(pl.col("qtr") == k)["to"].mean() for k in (2, 4)}
    ro = p.filter(~pl.col("to")).select((pl.col("game_seconds_remaining") - pl.col("_gsr_n")).mean()).item()
    print(f"{s} | {p.height} | {p['to'].mean():.3f} | {q[2]:.3f} | {q[4]:.3f} | {ro:.1f}")
print("\nData: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; "
      "data license not stated by the source")
