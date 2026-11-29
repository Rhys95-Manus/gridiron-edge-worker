"""Read-only: why the share of late running-clock snaps followed by a timeout drops from ~0.40
(2016-2021) to ~0.21 (2022-2024). For timeout rows inside 2:00 of Q2: the clock on the timeout row
vs the previous and next snap, and the first words of desc, for 2021 vs 2022 (never 2025)."""

import polars as pl

from ge.ingest.raw import DATA_ROOT, read_latest

SNAP = ["run", "pass", "qb_kneel", "qb_spike", "field_goal", "punt"]
for s in (2020, 2021, 2022, 2023):
    p = read_latest(DATA_ROOT, "pbp", s).sort("game_id", "play_id").with_columns(
        pl.when(pl.col("play_type").is_in(SNAP)).then(pl.col("game_seconds_remaining")).alias("snap_gsr"))
    p = p.with_columns(
        pl.col("snap_gsr").fill_null(strategy="forward").over("game_id").alias("prev_snap"),
        pl.col("snap_gsr").fill_null(strategy="backward").over("game_id").alias("next_snap"))
    t = p.filter((pl.col("timeout") == 1).fill_null(False) & (pl.col("qtr") == 2)
                 & (pl.col("half_seconds_remaining") <= 120) & (pl.col("play_type") == "no_play"))
    same_prev = (t["game_seconds_remaining"] == t["prev_snap"]).mean()
    same_next = (t["game_seconds_remaining"] == t["next_snap"]).mean()
    words = t.select(pl.col("desc").str.slice(0, 24).alias("d")).group_by("d").len().sort("len", descending=True)
    print(f"{s}: Q2 late timeout rows {t.height}; clock equals previous snap's {same_prev:.3f}, next snap's "
          f"{same_next:.3f}; timeout rows with a snap flagged timeout too: "
          f"{p.filter((pl.col('timeout') == 1).fill_null(False) & pl.col('play_type').is_in(SNAP)).height}")
    print("   top desc starts:", words.head(4).rows())
print("\nData: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; "
      "data license not stated by the source")
