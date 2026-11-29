"""Step 0, read-only, 2016-2024 (never 2025): detect a timeout between two consecutive snaps by a drop
in home_timeouts_remaining or away_timeouts_remaining from one snap to the next (same game half),
instead of by timeout-row order. Share of running-clock snaps inside 2:00 of Q2/Q4 followed by a
timeout, by both methods, and the runoff of pairs with no timeout by each."""

import polars as pl

from ge.ingest.raw import DATA_ROOT, read_latest
from ge.models.sim.league import RUNNING_CLOCK, _snap_pairs

print("season | pairs | share (row order) | share (remaining drop) | agree | runoff no-timeout (order) | (drop)")
for s in range(2016, 2025):
    pbp = read_latest(DATA_ROOT, "pbp", s)
    _, nxt = _snap_pairs(pbp)
    nxt = nxt.with_columns(
        pl.col("home_timeouts_remaining").shift(-1).over("game_id", "game_half").alias("_h_n"),
        pl.col("away_timeouts_remaining").shift(-1).over("game_id", "game_half").alias("_a_n"))
    p = nxt.filter((pl.col("half_seconds_remaining") <= 120) & pl.col("qtr").is_in([2, 4])
                   & pl.col("cat_name").is_in(RUNNING_CLOCK) & pl.col("_gsr_n").is_not_null()
                   & pl.col("_to_n").is_not_null() & pl.col("_h_n").is_not_null()).with_columns(
        (pl.col("_to_n") > pl.col("_to")).alias("o"),
        ((pl.col("_h_n") < pl.col("home_timeouts_remaining")) | (pl.col("_a_n") < pl.col("away_timeouts_remaining"))).alias("d"),
        (pl.col("game_seconds_remaining") - pl.col("_gsr_n")).alias("runoff"))
    print(f"{s} | {p.height} | {p['o'].mean():.3f} | {p['d'].mean():.3f} | {(p['o'] == p['d']).mean():.3f} | "
          f"{p.filter(~pl.col('o'))['runoff'].mean():.1f} | {p.filter(~pl.col('d'))['runoff'].mean():.1f}")
print("\nData: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; "
      "data license not stated by the source")
