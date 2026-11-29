"""Step 0, read-only, 2016-2024 (never 2025): outside the last 2:00 of a half, running-clock snap
pairs with no timeout between in play order (league._snap_pairs, as the C1 runoff table uses):
mean runoff and share <= 10 s; and pairs with a timeout between per game."""

import polars as pl

from ge.ingest.raw import DATA_ROOT, read_latest
from ge.models.sim.league import RUNNING_CLOCK, _snap_pairs

print("season | pairs no timeout | mean runoff (s) | share <= 10 s | pairs with a timeout between per game")
for s in range(2016, 2025):
    pbp = read_latest(DATA_ROOT, "pbp", s)
    _, nxt = _snap_pairs(pbp)
    p = nxt.filter((pl.col("half_seconds_remaining") > 120) & pl.col("cat_name").is_in(RUNNING_CLOCK)
                   & pl.col("_gsr_n").is_not_null() & pl.col("_to_n").is_not_null()).with_columns(
        (pl.col("game_seconds_remaining") - pl.col("_gsr_n")).alias("runoff"), (pl.col("_to_n") > pl.col("_to")).alias("to"))
    n = p.filter(~pl.col("to"))
    print(f"{s} | {n.height} | {n['runoff'].mean():.1f} | {(n['runoff'] <= 10).mean():.3f} | "
          f"{p['to'].sum() / pbp['game_id'].n_unique():.2f}")
print("\nData: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; "
      "data license not stated by the source")
