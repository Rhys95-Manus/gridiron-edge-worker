"""Read-only: field-goal attempts on downs 1-3, seasons 2021-2024 (all games, regular season and
postseason), split by period and time left. Periods: end of 1st half = qtr 2; end of game =
qtr 4 or overtime (qtr >= 5). Time: half_seconds_remaining <= 30 at the snap ("final 30 s"),
31-120, > 120. Also the 2024 dev15 game set (270 games) for the per-team-game rate used in the
candidate arithmetic, and possessions alive at the end of a half/game (dev_compare_sub.py
definition)."""

import polars as pl

from ge.ingest.raw import DATA_ROOT, read_latest


def is1(c: str) -> pl.Expr:
    return (pl.col(c) == 1).fill_null(False)


sim = pl.read_parquet(r"C:\gridiron-edge-worker\data\sim_runs\phase5-dev15\season=2024.parquet").filter(
    pl.col("skip_reason").is_null())
ids = sim["game_id"].to_list()
per = (pl.when(pl.col("qtr") == 2).then(pl.lit("end 1st half (Q2)"))
       .when(pl.col("qtr") >= 4).then(pl.lit("end of game (Q4/OT)")).otherwise(pl.lit("Q1/Q3")))  # fmt: skip
tm = (pl.when(pl.col("half_seconds_remaining") <= 30).then(pl.lit("<=30 s"))
      .when(pl.col("half_seconds_remaining") <= 120).then(pl.lit("31-120 s")).otherwise(pl.lit(">120 s")))  # fmt: skip
print("season | games | team-games | period | time left | attempts | made | per team-game")
for season in (2021, 2022, 2023, 2024, "2024 dev15 set"):
    s = 2024 if isinstance(season, str) else season
    p = read_latest(DATA_ROOT, "pbp", s)
    if isinstance(season, str):
        p = p.filter(pl.col("game_id").is_in(ids))
    g = p["game_id"].n_unique()
    early = p.filter(is1("field_goal_attempt") & (pl.col("down") < 4) & pl.col("posteam").is_not_null()).with_columns(
        per.alias("period"), tm.alias("time"), (pl.col("field_goal_result") == "made").alias("made"))
    t = early.group_by("period", "time").agg(pl.len().alias("n"), pl.col("made").sum().alias("made")).sort("period", "time")
    for per_, time_, n, made in t.iter_rows():
        print(f"{season} | {g} | {2 * g} | {per_} | {time_} | {n} | {made} | {n / (2 * g):.4f}")
    tot_made = int(early["made"].sum())
    dres = p.filter(pl.col("posteam").is_not_null() & pl.col("fixed_drive").is_not_null()).group_by(
        "game_id", "posteam", "fixed_drive").agg(pl.col("fixed_drive_result").first().alias("res"))
    eh = dres.filter(pl.col("res").is_in(["End of half", "End of game"])).height
    print(f"{season} | {g} | {2 * g} | ALL | all | {early.height} | {tot_made} ({tot_made / early.height:.3f}) | "
          f"{early.height / (2 * g):.4f}; mean kick distance {early['kick_distance'].mean():.1f}; "
          f"alive at end of half/game {eh / (2 * g):.3f}/tg")
print("Data: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; data license not stated by the source")
