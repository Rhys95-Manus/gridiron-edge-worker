"""Step 0, read-only: for the 2022 cross-tab cases (play order says no timeout, desc time says one),
what sits between the snap and its 'next snap' in league._snap_pairs, and how league.clock_category
classifies timeout rows, 2021 vs 2022."""

import polars as pl

from ge.ingest.raw import DATA_ROOT, read_latest
from ge.models.sim.league import RUNNING_CLOCK, _snap_pairs

RX = r"Timeout #\d by \S+ at (\d{1,2}):(\d{2})"
for s in (2021, 2022):
    pbp = read_latest(DATA_ROOT, "pbp", s)
    rows, nxt = _snap_pairs(pbp)
    t = rows.filter((pl.col("timeout") == 1).fill_null(False))
    print(f"{s}: clock_category of timeout rows:", sorted(t.group_by("cat_name").len().rows(), key=lambda r: -r[1])[:5])
    print(f"   timeout rows: game_half values {t.group_by('game_half').len().sort('game_half').rows()}")
    print(f"   timeout rows with penalty == 1: {int((t['penalty'] == 1).sum())}")
    tq = rows.filter((pl.col("timeout") == 1).fill_null(False)).with_columns(
        (pl.col("desc").str.extract(RX, 1).cast(pl.Int64) * 60 + pl.col("desc").str.extract(RX, 2).cast(pl.Int64)).alias("t_q")
    ).select("game_id", "qtr", "t_q", pl.col("play_id").alias("to_pid"))
    p = nxt.filter((pl.col("half_seconds_remaining") <= 120) & pl.col("qtr").is_in([2, 4])
                   & pl.col("cat_name").is_in(RUNNING_CLOCK) & pl.col("_gsr_n").is_not_null()
                   & pl.col("_to_n").is_not_null() & (pl.col("_to_n") == pl.col("_to"))).with_columns(
        (pl.col("quarter_seconds_remaining") - (pl.col("game_seconds_remaining") - pl.col("_gsr_n"))).alias("next_q"))
    miss = p.select("game_id", "play_id", "qtr", "quarter_seconds_remaining", "next_q").join(
        tq, on=["game_id", "qtr"]).filter((pl.col("quarter_seconds_remaining") > pl.col("t_q")) & (pl.col("t_q") >= pl.col("next_q")))
    print(f"   play-order 'no timeout' pairs with a desc-time timeout between: {miss.height}; "
          f"timeout play_id before the snap: {int((miss['to_pid'] < miss['play_id']).sum())}, after: {int((miss['to_pid'] > miss['play_id']).sum())}")
    if miss.height:
        gid, pid, tpid = miss.select("game_id", "play_id", "to_pid").row(0)
        w = rows.filter((pl.col("game_id") == gid) & pl.col("play_id").is_between(min(pid, tpid) - 30, max(pid, tpid) + 60))
        print(f"   example {gid} snap {pid}, timeout row {tpid}:")
        for r in w.select("play_id", "play_type", "quarter_seconds_remaining", "game_seconds_remaining", "game_half",
                          "timeout", "_to", "cat_name", pl.col("desc").str.slice(0, 45)).rows():
            print("     ", r)
print("\nData: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; "
      "data license not stated by the source")
