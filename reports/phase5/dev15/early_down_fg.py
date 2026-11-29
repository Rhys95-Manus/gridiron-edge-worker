"""Read-only: field-goal attempts on downs 1-3 (the engine only attempts a FG on 4th down,
engine.py:870-875), 2024 (dev15's 270 games) and 2023 (all games), and possessions alive at the
end of a half or game (existing dev_compare_sub.py definition) vs the sim counter end_half."""

import polars as pl

from ge.ingest.raw import DATA_ROOT, read_latest

sim = pl.read_parquet(r"C:\gridiron-edge-worker\data\sim_runs\phase5-dev15\season=2024.parquet").filter(
    pl.col("skip_reason").is_null())
ids = sim["game_id"].to_list()
TG24 = 2 * sim.height


def is1(c: str) -> pl.Expr:
    return (pl.col(c) == 1).fill_null(False)


for season, p in ((2024, read_latest(DATA_ROOT, "pbp", 2024).filter(pl.col("game_id").is_in(ids))),
                  (2023, read_latest(DATA_ROOT, "pbp", 2023))):  # fmt: skip
    tg = 2 * p["game_id"].n_unique()
    fg = p.filter(is1("field_goal_attempt") & pl.col("posteam").is_not_null())
    early = fg.filter(pl.col("down") < 4)
    print(f"{season}: team-games {tg}; FG attempts {fg.height} ({fg.height / tg:.3f}/tg); "
          f"on downs 1-3 {early.height} ({early.height / tg:.3f}/tg), made {int((early['field_goal_result'] == 'made').sum())} "
          f"({(early['field_goal_result'] == 'made').mean():.3f}); down null {fg.filter(pl.col('down').is_null()).height}")
    print("  by down:", early.group_by("down").len().sort("down").rows())
    print("  quarter x half_seconds_remaining <= 30:",
          early.with_columns((pl.col("half_seconds_remaining") <= 30).alias("last30")).group_by("qtr", "last30").len()
          .sort("qtr", "last30").rows())
    print("  mean kick distance early-down", round(float(early["kick_distance"].mean()), 1),
          "| 4th-down", round(float(fg.filter(pl.col("down") == 4)["kick_distance"].mean()), 1))
    dres = p.filter(pl.col("posteam").is_not_null() & pl.col("fixed_drive").is_not_null()).group_by(
        "game_id", "posteam", "fixed_drive").agg(pl.col("fixed_drive_result").first().alias("res"))
    eh = dres.filter(pl.col("res").is_in(["End of half", "End of game"])).height
    print(f"  possessions alive at end of half/game {eh / tg:.3f}/tg")
print(f"sim dev15: end_half {float(sim['home_end_half'].sum() + sim['away_end_half'].sum()) / TG24:.3f}/tg")
print("Data: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; data license not stated by the source")
