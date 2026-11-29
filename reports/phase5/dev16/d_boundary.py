"""Read-only, justify the correction-D boundary season. For each season 2016-2024 (never 2025):
every timeout, attributed two ways:
  row order: the timeout row's timeout_team, between the last snap before it and the first snap
             after it in play order (a snap row itself flagged timeout = 1 sits between the
             previous snap and itself, as league._snap_pairs' cum_sum does);
  drop:      per consecutive snap pair in a game half, each unit drop in home_timeouts_remaining
             (home_team) or away_timeouts_remaining (away_team).
A row-order timeout agrees when a drop event with the same team in the same snap pair exists
(one-to-one). Reports row-order timeouts, drop events, disagreements (row timeouts with no
matching drop + drop events with no matching row timeout) and the share of row-order timeouts
that disagree. Snaps = league clock categories (league._snap_pairs)."""

import polars as pl

from ge.ingest.raw import DATA_ROOT, read_latest
from ge.models.sim.league import _snap_pairs

print("season | timeouts (row order) | drop events | row timeouts with no matching drop | "
      "drop events with no matching row | share of row-order timeouts that disagree")
for s in range(2016, 2025):
    pbp = read_latest(DATA_ROOT, "pbp", s)
    rows, _ = _snap_pairs(pbp)
    rows = rows.sort("game_id", "play_id").with_columns(pl.col("cat_name").is_not_null().alias("is_snap"))
    rows = rows.with_columns(
        pl.when(pl.col("is_snap")).then(pl.col("play_id")).alias("snap_id"))
    rows = rows.with_columns(
        # last snap strictly before this row, same game half
        pl.col("snap_id").shift(1).fill_null(strategy="forward").over("game_id", "game_half").alias("prev_snap"))
    to = rows.filter((pl.col("timeout") == 1).fill_null(False) & pl.col("timeout_team").is_not_null())
    # the pair a row-order timeout sits in, keyed by its earlier snap
    row_ev = to.filter(pl.col("prev_snap").is_not_null()).select(
        "game_id", pl.col("prev_snap").alias("pair"), pl.col("timeout_team").alias("team"))
    snaps = rows.filter(pl.col("is_snap")).with_columns(
        pl.col("home_timeouts_remaining").shift(-1).over("game_id", "game_half").alias("h_n"),
        pl.col("away_timeouts_remaining").shift(-1).over("game_id", "game_half").alias("a_n"))
    drops = pl.concat([
        snaps.select("game_id", pl.col("play_id").alias("pair"), pl.col("home_team").alias("team"),
                     (pl.col("home_timeouts_remaining") - pl.col("h_n")).alias("k")),
        snaps.select("game_id", pl.col("play_id").alias("pair"), pl.col("away_team").alias("team"),
                     (pl.col("away_timeouts_remaining") - pl.col("a_n")).alias("k"))]
    ).filter(pl.col("k") > 0)
    key = ["game_id", "pair", "team"]
    rc = row_ev.group_by(key).agg(pl.len().alias("n_row"))
    dc = drops.group_by(key).agg(pl.col("k").sum().cast(pl.Int64).alias("n_drop"))
    j = rc.join(dc, on=key, how="full", coalesce=True).fill_null(0)
    matched = j.select(pl.min_horizontal("n_row", "n_drop").sum()).item()
    n_row, n_drop = row_ev.height, int(dc["n_drop"].sum())
    print(f"{s} | {n_row} | {n_drop} | {n_row - matched} | {n_drop - matched} | {(n_row - matched) / n_row:.3f}")
print("\nData: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; "
      "data license not stated by the source")
