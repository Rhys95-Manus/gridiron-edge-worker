"""Read-only: the rows around the first three late-Q2 timeouts in the first game of 2021 and 2022,
in play_id order (play_type, clock, timeout flag, start of desc), to see where the timeout row sits."""

import polars as pl

from ge.ingest.raw import DATA_ROOT, read_latest

for s in (2021, 2022):
    p = read_latest(DATA_ROOT, "pbp", s).sort("game_id", "play_id")
    gid = p["game_id"][0]
    g = p.filter((pl.col("game_id") == gid) & (pl.col("qtr") == 2) & (pl.col("half_seconds_remaining") <= 120))
    print(f"\n{s} game {gid}: late Q2 rows")
    for r in g.select("play_id", "play_type", "half_seconds_remaining", "timeout",
                      pl.col("desc").str.slice(0, 70)).rows():
        print("  ", r)
print("\nData: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; "
      "data license not stated by the source")
