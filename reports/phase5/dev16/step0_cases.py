"""Step 0, read-only: the rows around three 2022 late running-clock snaps where play order shows
no timeout before the next snap but a timeout's own desc time falls between the two snap clocks;
and the same count of 'timeout row after the snap that followed it' per season 2016-2024."""

import polars as pl

from ge.ingest.raw import DATA_ROOT, read_latest

RX = r"Timeout #\d by \S+ at (\d{1,2}):(\d{2})"
SNAP = ["run", "pass", "qb_kneel", "qb_spike", "field_goal", "punt", "kickoff", "extra_point"]

# per season: a timeout row whose desc time is ABOVE the clock of the snap just before it in play
# order means it was called before that snap, i.e. it is listed one snap late
print("season | timeouts with desc time | listed after a snap that ran later (desc time > previous snap clock)")
for s in range(2016, 2025):
    p = read_latest(DATA_ROOT, "pbp", s).sort("game_id", "play_id").with_columns(
        pl.when(pl.col("play_type").is_in(SNAP)).then(pl.col("quarter_seconds_remaining")).alias("snap_q"),
        (pl.col("desc").str.extract(RX, 1).cast(pl.Int64) * 60
         + pl.col("desc").str.extract(RX, 2).cast(pl.Int64)).alias("t_q"))
    p = p.with_columns(pl.col("snap_q").fill_null(strategy="forward").over("game_id", "qtr").alias("prev_q"))
    t = p.filter((pl.col("timeout") == 1).fill_null(False) & pl.col("t_q").is_not_null() & pl.col("prev_q").is_not_null())
    late = t.filter(pl.col("t_q") > pl.col("prev_q"))
    print(f"{s} | {t.height} | {late.height} ({late.height / t.height:.3f})")
    if s == 2022:
        ex = late.filter(pl.col("qtr") == 2).head(3)
        for gid, pid in ex.select("game_id", "play_id").rows():
            w = p.filter((pl.col("game_id") == gid) & (pl.col("play_id").is_between(pid - 120, pid + 60)))
            print(f"  example {gid} around play {pid}:")
            for r in w.select("play_id", "play_type", "quarter_seconds_remaining", "timeout",
                              pl.col("desc").str.slice(0, 60)).rows():
                print("    ", r)
print("\nData: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; "
      "data license not stated by the source")
