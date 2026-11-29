"""Read-only: every Q2 timeout inside 2:00 (actual 2024, dev16's 270 games), by the clock
category (league.clock_category) of the snap before it and the calling team's role, to see
which timeouts the C9 fit (running-clock plays only) counts and which it never models."""

import polars as pl

from ge.ingest.raw import DATA_ROOT, read_latest
from ge.models.sim.backtest import load_window_league
from ge.models.sim.league import RUNNING_CLOCK, _snap_pairs

lg = load_window_league(2024)
two = int(lg.two_minute_seconds)
sim = pl.read_parquet(r"C:\gridiron-edge-worker\data\sim_runs\phase5-dev16\season=2024.parquet").filter(
    pl.col("skip_reason").is_null())
pbp = read_latest(DATA_ROOT, "pbp", 2024).filter(pl.col("game_id").is_in(sim["game_id"].to_list()))
rows, nxt = _snap_pairs(pbp)
tos = rows.filter((pl.col("timeout") == 1).fill_null(False)).select("game_id", "_to", "timeout_team")
pairs = nxt.filter((pl.col("half_seconds_remaining") <= two) & pl.col("qtr").is_in([2, 4])
                   & pl.col("_to_n").is_not_null() & (pl.col("_to_n") > pl.col("_to")))
# every timeout between this snap and the next (there can be more than one)
between = pairs.select("game_id", "qtr", "cat_name", "posteam", "defteam", "_to", "_to_n").join(
    tos, on="game_id").filter((pl.col("_to_right") > pl.col("_to")) & (pl.col("_to_right") <= pl.col("_to_n")))
between = between.with_columns(
    pl.when(pl.col("timeout_team") == pl.col("posteam")).then(pl.lit("offense"))
    .when(pl.col("timeout_team") == pl.col("defteam")).then(pl.lit("defense")).otherwise(pl.lit("other")).alias("role"),
    pl.col("cat_name").is_in(RUNNING_CLOCK).alias("running"))
for q in (2, 4):
    b = between.filter(pl.col("qtr") == q)
    print(f"Q{q} timeouts inside {two} s between two snaps: {b.height}")
    print("  role x running-clock snap before it:",
          b.group_by("role", "running").len().sort("role", "running").rows())
    print("  offense, by the snap's clock category:",
          sorted(b.filter(pl.col("role") == "offense").group_by("cat_name").len().rows(), key=lambda r: -r[1]))
allq = rows.filter((pl.col("timeout") == 1).fill_null(False) & (pl.col("half_seconds_remaining") <= two))
print("all timeout rows inside 2:00 (any snap pairing):", allq.group_by("qtr").len().sort("qtr").rows())
print("\nData: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; "
      "data license not stated by the source")
