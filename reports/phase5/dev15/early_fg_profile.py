"""Read-only design profile for the end-of-half/game early-down FG (fix round 1), seasons
2016-2023 only, from the cached training rows data/fit_work/v5/sim/season=<S>/core.parquet.
Snaps: downs 1-3, posteam known, play_type run / pass / field_goal / qb_spike / qb_kneel
(no-play penalties out). A kick = field_goal_attempt == 1. Unweighted counts."""

import polars as pl

W = r"C:\gridiron-edge-worker\data\fit_work\v5\sim"
core = pl.concat([pl.read_parquet(rf"{W}\season={s}\core.parquet") for s in range(2016, 2024)],
                 how="diagonal_relaxed")  # fmt: skip
assert sorted(core["season"].unique().to_list()) == list(range(2016, 2024))
games = core["game_id"].n_unique()
snap = core.filter(pl.col("down").is_between(1, 3) & pl.col("posteam").is_not_null()
                   & pl.col("play_type").is_in(["run", "pass", "field_goal", "qb_spike", "qb_kneel"]))
snap = snap.with_columns((pl.col("field_goal_attempt") == 1).fill_null(False).alias("kick"),
                         pl.when(pl.col("qtr") >= 5).then(pl.lit("OT")).otherwise(pl.col("qtr").cast(pl.Int64).cast(pl.Utf8)).alias("per"))
k = snap.filter("kick")
print(f"seasons 2016-2023: {games} games, {2 * games} team-games; early-down snaps {snap.height}; "
      f"early-down FG attempts {k.height} ({k.height / (2 * games):.4f}/tg), made "
      f"{int((k['field_goal_result'] == 'made').sum())}")


def tab(df: pl.DataFrame, col: str, title: str) -> None:
    print(f"\n{title}")
    t = df.group_by(col).len().sort(col)
    for v, n in t.iter_rows():
        print(f"  {v}: {n}")


tab(k, "per", "kicks by period")
sec = (pl.when(pl.col("half_seconds_remaining") <= 3).then(pl.lit("a 0-3"))
       .when(pl.col("half_seconds_remaining") <= 6).then(pl.lit("b 4-6"))
       .when(pl.col("half_seconds_remaining") <= 10).then(pl.lit("c 7-10"))
       .when(pl.col("half_seconds_remaining") <= 20).then(pl.lit("d 11-20"))
       .when(pl.col("half_seconds_remaining") <= 30).then(pl.lit("e 21-30"))
       .when(pl.col("half_seconds_remaining") <= 60).then(pl.lit("f 31-60"))
       .when(pl.col("half_seconds_remaining") <= 120).then(pl.lit("g 61-120"))
       .otherwise(pl.lit("h >120")))  # fmt: skip
k = k.with_columns(sec.alias("sec"))
for per in ("2", "4", "OT"):
    tab(k.filter(pl.col("per") == per), "sec", f"kicks in period {per} by half_seconds_remaining")
yl = (pl.when(pl.col("yardline_100") <= 10).then(pl.lit("a 1-10")).when(pl.col("yardline_100") <= 20).then(pl.lit("b 11-20"))
      .when(pl.col("yardline_100") <= 30).then(pl.lit("c 21-30")).when(pl.col("yardline_100") <= 35).then(pl.lit("d 31-35"))
      .when(pl.col("yardline_100") <= 40).then(pl.lit("e 36-40")).otherwise(pl.lit("f 41+")))  # fmt: skip
k = k.with_columns(yl.alias("yl"))
tab(k, "yl", "kicks by yardline_100")
tab(k, "posteam_timeouts_remaining", "kicks by offense timeouts left")
q4 = k.filter(pl.col("per") != "2")
tab(q4, "score_differential", "Q4/OT kicks by score differential (offense - defense, before the kick)")
q4s = q4.filter((pl.col("per") == "4") & (pl.col("half_seconds_remaining") <= 30))
tab(q4s, "score_differential", "Q4 kicks with <= 30 s left, by score differential")
q4l = q4.filter((pl.col("per") == "4") & (pl.col("half_seconds_remaining") > 30))
print(f"\nQ4 kicks with > 30 s left: {q4l.height}; wp mean {q4l['wp'].mean():.3f}; "
      f"share with wp < 0.05 or > 0.95 (G7 garbage) {((q4l['wp'] < 0.05) | (q4l['wp'] > 0.95)).mean():.3f}")
tab(k, "down", "kicks by down")

# eligible vs kicked under candidate conditions (Q2 / Q4-OT separately)
print("\nEligible-but-not-kicked vs kicked, early-down snaps, by candidate condition:")
snap = snap.with_columns(sec.alias("sec"), yl.alias("yl"))


def cond(label: str, m: pl.Expr) -> None:
    d = snap.filter(m)
    n, kk = d.height, int(d["kick"].sum())
    print(f"  {label}: snaps {n}, kicks {kk}, not kicked {n - kk}, kick rate {kk / n if n else float('nan'):.3f}; "
          f"kicks outside this condition {int(k.height - kk)}")


Q2 = pl.col("qtr") == 2
Q4 = pl.col("qtr") == 4
OT = pl.col("qtr") >= 5
for s in (3, 6, 10, 20, 30):
    cond(f"Q2, <= {s} s, yardline <= 40", Q2 & (pl.col("half_seconds_remaining") <= s) & (pl.col("yardline_100") <= 40))
for s in (3, 6, 10, 20, 30):
    cond(f"Q4, <= {s} s, yardline <= 40, sd in [-3, 0]", Q4 & (pl.col("half_seconds_remaining") <= s)
         & (pl.col("yardline_100") <= 40) & pl.col("score_differential").is_between(-3, 0))
cond("Q4, <= 30 s, yardline <= 40, any score", Q4 & (pl.col("half_seconds_remaining") <= 30) & (pl.col("yardline_100") <= 40))
cond("OT, any time, yardline <= 40, sd in [-3, 0]", OT & (pl.col("yardline_100") <= 40) & pl.col("score_differential").is_between(-3, 0))
print("\nQ2, yardline <= 40: kick rate by seconds bin and timeouts (snaps / kicks)")
d = snap.filter(Q2 & (pl.col("yardline_100") <= 40) & (pl.col("half_seconds_remaining") <= 60))
t = d.group_by("sec", "posteam_timeouts_remaining").agg(pl.len().alias("n"), pl.col("kick").sum().alias("k")).sort("sec", "posteam_timeouts_remaining")
for s_, to, n, kk in t.iter_rows():
    print(f"  {s_} | TO {to}: {n} / {kk} ({kk / n:.3f})")
print("\nQ2, <= 30 s: kick rate by yardline bin (snaps / kicks)")
d = snap.filter(Q2 & (pl.col("half_seconds_remaining") <= 30))
for v, n, kk in d.group_by("yl").agg(pl.len(), pl.col("kick").sum()).sort("yl").iter_rows():
    print(f"  {v}: {n} / {kk} ({kk / n:.3f})")
print("\nQ2 <= 30 s, yardline <= 40: what the non-kick snaps were (play_type)")
d = snap.filter(Q2 & (pl.col("half_seconds_remaining") <= 30) & (pl.col("yardline_100") <= 40) & ~pl.col("kick"))
for v, n in d.group_by("play_type").len().sort("len", descending=True).iter_rows():
    print(f"  {v}: {n}")
print("\nData: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; data license not stated by the source")
