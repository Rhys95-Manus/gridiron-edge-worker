"""Read-only prototype (approved by Rhys 2026-11-16, Q1 of plans/phase5-early-down-fg.md):
UNWEIGHTED logistic fits of the early-down FG choice on 2016-2022 eligible snaps, scored on 2023.
Not a production fit: nothing is written to config/ or params; no league weights; 2024 not read.
Rows: data/fit_work/v5/sim/season=<S>/core.parquet. Eligible snap (proposal a): downs 1-3, posteam
known, play_type run / pass / field_goal / qb_spike / qb_kneel, half_seconds_remaining <= 30,
yardline_100 <= 40, and Q2, or Q4 with score_differential -3..0. Kick = field_goal_attempt == 1.
Model forms compared (s = half_seconds_remaining, T = 1 if posteam timeouts >= 1, Q4 indicator):
  M3: 1, s, T     M4: + s*T     M5 (proposed): + Q4     M6: M5 + yardline_100"""

import numpy as np
import polars as pl

from ge.fit.logistic import fit_logistic

W = r"C:\gridiron-edge-worker\data\fit_work\v5\sim"


def eligible(seasons: range) -> pl.DataFrame:
    c = pl.concat([pl.read_parquet(rf"{W}\season={s}\core.parquet") for s in seasons], how="diagonal_relaxed")
    assert set(c["season"].unique().to_list()) == set(seasons)
    e = c.filter(
        pl.col("down").is_between(1, 3) & pl.col("posteam").is_not_null()
        & pl.col("play_type").is_in(["run", "pass", "field_goal", "qb_spike", "qb_kneel"])
        & (pl.col("half_seconds_remaining") <= 30) & (pl.col("yardline_100") <= 40)
        & ((pl.col("qtr") == 2) | ((pl.col("qtr") == 4) & pl.col("score_differential").is_between(-3, 0)))
    ).drop_nulls(["half_seconds_remaining", "posteam_timeouts_remaining", "yardline_100"])
    return e.with_columns(
        (pl.col("field_goal_attempt") == 1).fill_null(False).cast(pl.Float64).alias("y"),
        pl.col("half_seconds_remaining").cast(pl.Float64).alias("s"),
        (pl.col("posteam_timeouts_remaining") >= 1).cast(pl.Float64).alias("T"),
        (pl.col("qtr") == 4).cast(pl.Float64).alias("Q4"),
        pl.col("yardline_100").cast(pl.Float64).alias("yl"),
    ), 2 * c["game_id"].n_unique()


def design(d: pl.DataFrame, form: str) -> np.ndarray:
    s, T, q4, yl = (d[c].to_numpy() for c in ("s", "T", "Q4", "yl"))
    cols = [np.ones(d.height), s, T]
    if form in ("M4", "M5", "M6", "M4y"):
        cols.append(s * T)
    if form in ("M5", "M6"):
        cols.append(q4)
    if form in ("M6", "M4y"):
        cols.append(yl)
    return np.column_stack(cols)


def dev(p: np.ndarray, y: np.ndarray) -> float:
    p = np.clip(p, 1e-12, 1 - 1e-12)
    return float(-2 * np.sum(y * np.log(p) + (1 - y) * np.log(1 - p)))


train, tg_tr = eligible(range(2016, 2023))
test, tg_te = eligible(range(2023, 2024))
ytr, yte = train["y"].to_numpy(), test["y"].to_numpy()
print(f"train 2016-2022: eligible snaps {train.height}, kicks {int(ytr.sum())}, non-kicks {int(len(ytr) - ytr.sum())}")
print(f"test 2023: eligible snaps {test.height}, kicks {int(yte.sum())}, team-games {tg_te}\n")
NAMES = {"M3": ["b0", "s", "T"], "M4": ["b0", "s", "T", "sxT"], "M5": ["b0", "s", "T", "sxT", "Q4"],
         "M6": ["b0", "s", "T", "sxT", "Q4", "yl"], "M4y": ["b0", "s", "T", "sxT", "yl"]}
print("form | k | train deviance | train AIC | 2023 deviance | 2023 pred kicks | coef (se)")
preds = {}
for form in ("M3", "M4", "M5", "M6", "M4y"):
    f = fit_logistic(design(train, form), ytr)
    p = 1 / (1 + np.exp(-(design(test, form) @ f.coef)))
    preds[form] = p
    k = len(f.coef)
    cs = ", ".join(f"{n} {c:+.3f} ({s:.3f})" for n, c, s in zip(NAMES[form], f.coef, f.se, strict=True))
    print(f"{form} | {k} | {f.deviance:.1f} | {f.deviance + 2 * k:.1f} | {dev(p, yte):.1f} | {p.sum():.1f} | {cs}")

for form in ("M4", "M5", "M4y"):
    p = preds[form]
    se = np.sqrt(np.sum(p * (1 - p)))
    print(f"\n{form} on 2023: predicted {p.sum():.1f} kicks ({p.sum() / tg_te:.4f}/tg), actual {int(yte.sum())} "
          f"({yte.sum() / tg_te:.4f}/tg), diff {(p.sum() - yte.sum()) / tg_te:+.4f}/tg, SE {se / tg_te:.4f}/tg, "
          f"proposed tolerance max(0.010, 3 SE) = {max(0.010, 3 * se / tg_te):.4f}/tg")
yb = test.with_columns(pl.when(pl.col("yl") <= 10).then(pl.lit("1-10")).when(pl.col("yl") <= 20).then(pl.lit("11-20"))
                       .when(pl.col("yl") <= 30).then(pl.lit("21-30")).otherwise(pl.lit("31-40")).alias("yb"),
                       pl.Series("p4", preds["M4"]), pl.Series("p4y", preds["M4y"]))  # fmt: skip
print("\n2023 by yardline bin: snaps | actual kicks | M4 pred | M4y pred")
for v, n, k, a, b in yb.group_by("yb").agg(pl.len(), pl.col("y").sum(), pl.col("p4").sum(), pl.col("p4y").sum()).sort("yb").iter_rows():
    print(f"  {v:>5} | {n:4d} | {int(k):3d} | {a:6.1f} | {b:6.1f}")
p = preds["M5"]
se = np.sqrt(np.sum(p * (1 - p)))
print(f"\nM5 on 2023 (as before): predicted {p.sum():.1f} kicks ({p.sum() / tg_te:.4f}/tg), actual {int(yte.sum())} "
      f"({yte.sum() / tg_te:.4f}/tg), diff {(p.sum() - yte.sum()) / tg_te:+.4f}/tg, SE {se / tg_te:.4f}/tg, "
      f"proposed tolerance max(0.010, 3 SE) = {max(0.010, 3 * se / tg_te):.4f}/tg")
sb = (pl.when(pl.col("s") <= 3).then(pl.lit("0-3")).when(pl.col("s") <= 6).then(pl.lit("4-6"))
      .when(pl.col("s") <= 10).then(pl.lit("7-10")).when(pl.col("s") <= 20).then(pl.lit("11-20"))
      .otherwise(pl.lit("21-30")))  # fmt: skip
t = test.with_columns(sb.alias("sb"), pl.Series("p5", preds["M5"]), pl.Series("p3", preds["M3"]),
                      pl.Series("p4", preds["M4"]))  # fmt: skip
print("\n2023 by period x seconds x timeouts: snaps | actual kicks | M5 pred | M4 pred | M3 pred")
g = (t.with_columns(pl.when(pl.col("Q4") == 1).then(pl.lit("Q4")).otherwise(pl.lit("Q2")).alias("per"))
     .group_by("per", "sb", "T").agg(pl.len().alias("n"), pl.col("y").sum().alias("k"), pl.col("p5").sum(),
                                    pl.col("p4").sum(), pl.col("p3").sum())
     .sort("per", "sb", "T"))  # fmt: skip
order = {"0-3": 0, "4-6": 1, "7-10": 2, "11-20": 3, "21-30": 4}
for per, s_, T, n, k, a, b, c in sorted(g.iter_rows(), key=lambda r: (r[0], order[r[1]], r[2])):
    print(f"  {per} | {s_:>5} s | TO {'1+' if T else '0 '} | {n:4d} | {int(k):3d} | {a:6.1f} | {b:6.1f} | {c:6.1f}")
print("\nData: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; data license not stated by the source")
