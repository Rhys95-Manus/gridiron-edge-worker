"""Read-only, before building D: on ALL snap pairs (every clock category, whole game), how often row
order (timeout rows) and the home/away timeouts-remaining drop disagree, by season 2016-2024
(never 2025); for 2016-2021 the kinds of disagreement; and null rates of the remaining columns."""

import polars as pl

from ge.ingest.raw import DATA_ROOT, read_latest
from ge.models.sim.league import _snap_pairs

print("season | pairs | disagree | order yes/drop no | order no/drop yes | remaining null on snaps")
for s in range(2016, 2025):
    pbp = read_latest(DATA_ROOT, "pbp", s)
    _, nxt = _snap_pairs(pbp)
    nxt = nxt.with_columns(
        pl.col("home_timeouts_remaining").shift(-1).over("game_id", "game_half").alias("_h_n"),
        pl.col("away_timeouts_remaining").shift(-1).over("game_id", "game_half").alias("_a_n"))
    p = nxt.filter(pl.col("_to_n").is_not_null() & pl.col("_h_n").is_not_null()).with_columns(
        (pl.col("_to_n") > pl.col("_to")).alias("o"),
        ((pl.col("_h_n") < pl.col("home_timeouts_remaining"))
         | (pl.col("_a_n") < pl.col("away_timeouts_remaining"))).alias("d"))
    oy = p.filter(pl.col("o") & ~pl.col("d")).height
    dy = p.filter(~pl.col("o") & pl.col("d")).height
    nul = nxt.select(pl.col("home_timeouts_remaining").is_null().mean()).item()
    print(f"{s} | {p.height} | {(oy + dy) / p.height:.4f} | {oy} | {dy} | {nul:.4f}")
    if s == 2019:
        ex = p.filter(pl.col("o") != pl.col("d")).head(1)
        gid, pid = ex.select("game_id", "play_id").row(0)
        w = pbp.filter((pl.col("game_id") == gid) & pl.col("play_id").is_between(pid - 20, pid + 80)).sort("play_id")
        print(f"  example {gid} from play {pid}:")
        for r in w.select("play_id", "play_type", "timeout", "timeout_team", "home_timeouts_remaining",
                          "away_timeouts_remaining", pl.col("desc").str.slice(0, 50)).rows():
            print("    ", r)
print("\nData: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; "
      "data license not stated by the source")
