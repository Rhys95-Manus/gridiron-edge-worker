"""Step 0 (plans/phase5-late-timeouts.md), read-only, 2016-2024 (never 2025).
Is the 2022 drop in late running-clock snaps followed by a timeout real or a data change?
1. Parse each timeout row's own time from desc ("Timeout #n by TEAM at MM:SS") and compare it
   with the row's clock and with the clocks of the snaps before and after it in play_id order.
2. Place timeouts by that desc time instead of play order: a running-clock snap (league
   RUNNING_CLOCK, inside 2:00 of Q2/Q4) is followed by a timeout when some timeout in the same game
   and quarter has desc time t with snap clock > t >= next snap clock. Compare the share with the
   play-order share (league._snap_pairs, as the C1/C9 fits use)."""

import polars as pl

from ge.ingest.raw import DATA_ROOT, read_latest
from ge.models.sim.league import RUNNING_CLOCK, _snap_pairs

RX = r"Timeout #\d by \S+ at (\d{1,2}):(\d{2})"

print("season | timeout rows | desc time parsed | row clock = desc | desc within prev/next snap clocks "
      "| share by play order | share by desc time | runoff without (order) | runoff without (desc)")
for s in range(2016, 2025):
    pbp = read_latest(DATA_ROOT, "pbp", s)
    rows, nxt = _snap_pairs(pbp)
    qs = pl.col("qtr")
    # timeout rows with their desc time, as seconds left in the quarter
    to = rows.filter((pl.col("timeout") == 1).fill_null(False) & qs.is_between(1, 4)).with_columns(
        pl.col("desc").str.extract(RX, 1).cast(pl.Int64).alias("mm"),
        pl.col("desc").str.extract(RX, 2).cast(pl.Int64).alias("ss"))
    to = to.with_columns((pl.col("mm") * 60 + pl.col("ss")).alias("t_q"))
    parsed = to.filter(pl.col("t_q").is_not_null())
    # row clock in quarter seconds
    parsed = parsed.with_columns(
        (pl.col("quarter_seconds_remaining") == pl.col("t_q")).alias("row_eq"))
    # previous and next snap clocks in play order (snaps = rows with a clock category)
    snaps = rows.filter(pl.col("cat_name").is_not_null()).select("game_id", "play_id", "qtr", "quarter_seconds_remaining")
    seq = pl.concat([
        snaps.with_columns(pl.lit(None, dtype=pl.Int64).alias("t_q")),
        parsed.select("game_id", "play_id", "qtr", "quarter_seconds_remaining", "t_q")], how="diagonal_relaxed"
    ).sort("game_id", "play_id").with_columns(
        pl.when(pl.col("t_q").is_null()).then(pl.col("quarter_seconds_remaining")).alias("snap_q"))
    seq = seq.with_columns(
        pl.col("snap_q").fill_null(strategy="forward").over("game_id", "qtr").alias("prev_q"),
        pl.col("snap_q").fill_null(strategy="backward").over("game_id", "qtr").alias("next_q"))
    chk = seq.filter(pl.col("t_q").is_not_null())
    within = ((chk["prev_q"].is_null() | (chk["prev_q"] >= chk["t_q"]))
              & (chk["next_q"].is_null() | (chk["t_q"] >= chk["next_q"]))).mean()

    # shares: running-clock snaps inside 2:00 of Q2/Q4 with a next snap in the same half
    p = nxt.filter((pl.col("half_seconds_remaining") <= 120) & qs.is_in([2, 4])
                   & pl.col("cat_name").is_in(RUNNING_CLOCK) & pl.col("_gsr_n").is_not_null()
                   & pl.col("_to_n").is_not_null()).with_columns(
        (pl.col("_to_n") > pl.col("_to")).alias("to_order"),
        (pl.col("quarter_seconds_remaining") - (pl.col("game_seconds_remaining") - pl.col("_gsr_n"))).alias("next_q"))
    tq = parsed.filter(qs.is_in([2, 4])).select("game_id", "qtr", "t_q")
    hit = p.select("game_id", "play_id", "qtr", "quarter_seconds_remaining", "next_q").join(
        tq, on=["game_id", "qtr"]).filter(
        (pl.col("quarter_seconds_remaining") > pl.col("t_q")) & (pl.col("t_q") >= pl.col("next_q"))
    ).select("game_id", "play_id").unique().with_columns(pl.lit(True).alias("to_desc"))
    p = p.join(hit, on=["game_id", "play_id"], how="left").with_columns(pl.col("to_desc").fill_null(False))
    ro = (pl.col("game_seconds_remaining") - pl.col("_gsr_n"))
    r_o = p.filter(~pl.col("to_order")).select(ro.mean()).item()
    r_d = p.filter(~pl.col("to_desc")).select(ro.mean()).item()
    print(f"{s} | {to.height} | {parsed.height / to.height:.3f} | {parsed['row_eq'].mean():.3f} | {within:.3f} | "
          f"{p['to_order'].mean():.3f} | {p['to_desc'].mean():.3f} | {r_o:.1f} | {r_d:.1f}")
    if s in (2021, 2022):
        both = p.group_by("to_order", "to_desc").len().sort("to_order", "to_desc").rows()
        print(f"     {s} cross-tab (order, desc, n): {both}")
print("\nData: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; "
      "data license not stated by the source")
