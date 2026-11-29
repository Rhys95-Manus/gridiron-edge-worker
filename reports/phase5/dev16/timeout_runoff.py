"""Read-only: seconds from a snap to the next snap inside 2:00 of Q2/Q4, by the snap's clock
category, with and without a timeout between them (league._snap_pairs, as the C1 runoff table
builds its pairs). Actual 2024 (dev16's 270 games) and 2016-2023 (the S2024 training seasons)."""

import polars as pl

from ge.ingest.raw import DATA_ROOT, read_latest
from ge.models.sim.league import _snap_pairs

sim = pl.read_parquet(r"C:\gridiron-edge-worker\data\sim_runs\phase5-dev16\season=2024.parquet").filter(
    pl.col("skip_reason").is_null())


def table(pbp: pl.DataFrame, label: str) -> None:
    _, nxt = _snap_pairs(pbp)
    p = nxt.filter((pl.col("half_seconds_remaining") <= 120) & pl.col("qtr").is_in([2, 4])
                   & pl.col("_gsr_n").is_not_null() & pl.col("_to_n").is_not_null()).with_columns(
        (pl.col("game_seconds_remaining") - pl.col("_gsr_n")).clip(0, None).alias("runoff"),
        (pl.col("_to_n") > pl.col("_to")).alias("timeout_between"))
    print(f"{label}: mean runoff (s) inside 2:00 of Q2/Q4 by clock category, timeout between? (n)")
    t = p.group_by("cat_name", "timeout_between").agg(pl.len(), pl.col("runoff").mean().round(1),
                                                       pl.col("runoff").median().alias("median"))
    for c in ("run_inbounds", "complete_inbounds", "sack", "incomplete", "out_of_bounds", "penalty"):
        r = {b: t.filter((pl.col("cat_name") == c) & (pl.col("timeout_between") == b)).rows() for b in (False, True)}
        print(f"  {c:18s} no timeout {r[False]}  timeout {r[True]}")


table(read_latest(DATA_ROOT, "pbp", 2024).filter(pl.col("game_id").is_in(sim["game_id"].to_list())), "2024")
table(pl.concat([read_latest(DATA_ROOT, "pbp", s) for s in range(2016, 2024)], how="diagonal_relaxed"), "2016-2023")
print("\nData: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; "
      "data license not stated by the source")
