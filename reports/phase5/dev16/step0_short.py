"""Step 0, read-only: running-clock snaps inside 2:00 of Q2/Q4 that play order pairs with no timeout
before the next snap, but whose runoff is <= 10 s; count per season 2016-2024 (never 2025), and
the rows between the snap and its next snap for a few 2022 cases."""

import polars as pl

from ge.ingest.raw import DATA_ROOT, read_latest
from ge.models.sim.league import RUNNING_CLOCK, _snap_pairs

print("season | running-clock pairs, no timeout (order) | of those runoff <= 10 s | share")
for s in range(2016, 2025):
    pbp = read_latest(DATA_ROOT, "pbp", s)
    rows, nxt = _snap_pairs(pbp)
    p = nxt.filter((pl.col("half_seconds_remaining") <= 120) & pl.col("qtr").is_in([2, 4])
                   & pl.col("cat_name").is_in(RUNNING_CLOCK) & pl.col("_gsr_n").is_not_null()
                   & pl.col("_to_n").is_not_null() & (pl.col("_to_n") == pl.col("_to"))).with_columns(
        (pl.col("game_seconds_remaining") - pl.col("_gsr_n")).alias("runoff"))
    short = p.filter(pl.col("runoff") <= 10)
    print(f"{s} | {p.height} | {short.height} | {short.height / p.height:.3f}")
    if s == 2022:
        nx = rows.select("game_id", "play_id", "play_type", "quarter_seconds_remaining", "timeout",
                         pl.col("desc").str.slice(0, 55))
        for gid, pid in short.filter(pl.col("qtr") == 2).select("game_id", "play_id").head(4).rows():
            print(f"  {gid} snap {pid}:")
            w = nx.filter((pl.col("game_id") == gid) & (pl.col("play_id") >= pid)).sort("play_id").head(4)
            for r in w.drop("game_id").rows():
                print("     ", r)
print("\nData: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; "
      "data license not stated by the source")
