"""Read-only checks behind Rhys's 2026-11-16 rulings on plans/phase5-early-down-fg.md.
Rows: data/fit_work/v5/sim/season=<S>/core.parquet, 2016-2024 (2025 never read). Early-down snap
and kick as in early_fg_profile.py. Counts unweighted."""

import polars as pl

W = r"C:\gridiron-edge-worker\data\fit_work\v5\sim"


def load(s: int) -> pl.DataFrame:
    c = pl.read_parquet(rf"{W}\season={s}\core.parquet")
    assert c["season"].unique().to_list() == [s]
    return c


snaps = {}
tgs = {}
for s in range(2016, 2025):
    c = load(s)
    tgs[s] = 2 * c["game_id"].n_unique()
    snaps[s] = c.filter(pl.col("down").is_between(1, 3) & pl.col("posteam").is_not_null()
                        & pl.col("play_type").is_in(["run", "pass", "field_goal", "qb_spike", "qb_kneel"])
                        ).with_columns((pl.col("field_goal_attempt") == 1).fill_null(False).alias("kick"))
tr = pl.concat([snaps[s] for s in range(2016, 2024)], how="diagonal_relaxed")
k = tr.filter("kick")
q4 = k.filter(pl.col("qtr") == 4)
far = q4.filter(pl.col("score_differential").is_between(-11, -9))
print(f"2016-2023 early-down kicks {k.height}; Q4 {q4.height}; Q4 at -9..-11 {far.height} "
      f"({far.height / q4.height:.1%} of Q4 early-down kicks); of those <= 30 s {far.filter(pl.col('half_seconds_remaining') <= 30).height}")
print("  Q4 by score state:", q4.with_columns(
    pl.when(pl.col("score_differential").is_between(-3, 0)).then(pl.lit("-3..0"))
    .when(pl.col("score_differential").is_between(-11, -9)).then(pl.lit("-11..-9"))
    .otherwise(pl.lit("other")).alias("g")).group_by("g").len().sort("g").rows())
b40 = k.filter(pl.col("yardline_100") > 40)
print(f"beyond the 40: {b40.height} of {k.height} ({b40.height / k.height:.1%}); by period "
      f"{b40.group_by('qtr').len().sort('qtr').rows()}; made {int((b40['field_goal_result'] == 'made').sum())}; "
      f"mean kick distance {b40['kick_distance'].mean():.1f}")
print("\nOT early-down kicks per season (known gap):")
for s in range(2016, 2025):
    o = snaps[s].filter(pl.col("kick") & (pl.col("qtr") >= 5))
    print(f"  {s}: {o.height} ({o.height / tgs[s]:.4f}/tg), made {int((o['field_goal_result'] == 'made').sum())}")


def elig(d: pl.DataFrame) -> pl.Expr:
    return ((pl.col("half_seconds_remaining") <= 30) & (pl.col("yardline_100") <= 40)
            & ((pl.col("qtr") == 2) | ((pl.col("qtr") == 4) & pl.col("score_differential").is_between(-3, 0))))


print("\nFinal rule coverage (Q2 or Q4 sd -3..0; <= 30 s; inside the 40):")
for lab, d in (("2016-2023", tr), ("2023", snaps[2023]), ("2024", snaps[2024])):
    kk = d.filter("kick")
    e = kk.filter(elig(d))
    tg = sum(tgs[s] for s in range(2016, 2024)) if lab == "2016-2023" else tgs[int(lab)]
    made = int((e["field_goal_result"] == "made").sum())
    print(f"  {lab}: early-down kicks {kk.height}, eligible-path kicks {e.height} ({e.height / kk.height:.1%}), "
          f"{e.height / tg:.4f}/tg, made {made} ({made / e.height:.3f}), points {3 * made / tg:.3f}/tg")
print("\nData: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; data license not stated by the source")
