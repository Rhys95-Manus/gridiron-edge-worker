"""Read-only, fix round 2 Q8 report on the 68-game 2024 subset: dev17 (late timeouts on) vs dev16
(the same 68 games) vs actual. Definitions fixed before the run (Rhys 2026-11-20, Q7 outcome
check): eligible early-down snaps and early-down FG attempts per team-game, sim vs actual, by the
counter seconds bins (0-5, 6-10, 11-20, 21-30; both timeout states summed, and also split by
timeout). Actual eligible snaps use the committed rule (sim_fits.early_fg_rows, config early_fg).
dev16's attempts by bin are not in its output (no attempt cells then), so only its totals show.
Also points, drives, punts, FG attempts, end-of-half alive (dev16_report.py definitions), and the
timeout counters vs actual.
Usage: uv run python reports/phase5/dev16/dev17_subset_compare.py <dev17 subset parquet>"""

import sys

import numpy as np
import polars as pl

from ge.fit.sim_fits import early_fg_rows
from ge.ingest.raw import DATA_ROOT, read_latest
from ge.models.sim.arrays import EFG_SEC_BINS
from ge.models.sim.settings import load_sim

d17 = pl.read_parquet(sys.argv[1]).sort("game_id")
assert d17["skip_reason"].is_null().all() and d17.height == 68, d17.height
ids = d17["game_id"].to_list()
# dev16 on these games: the 2026-11-19 same-tag rerun (identical to dev16 on every dev16 column,
# plus the early-FG cell columns dev16's own file lacks)
d16 = pl.read_parquet(sys.argv[2]).filter(pl.col("game_id").is_in(ids)).sort("game_id")
assert d16.height == 68
TG = 2 * len(ids)


def S(df: pl.DataFrame, k: str) -> float:
    return float(df[f"home_{k}"].sum() + df[f"away_{k}"].sum())


pbp = read_latest(DATA_ROOT, "pbp", 2024).filter(pl.col("game_id").is_in(ids)).with_columns(
    pl.col("qtr").cast(pl.Int64))
sched = read_latest(DATA_ROOT, "schedules", 2024).filter(pl.col("game_id").is_in(ids))


def is1(c: str) -> pl.Expr:
    return (pl.col(c) == 1).fill_null(False)


# actual headline (dev16_report.py definitions)
pts = float(sched["home_score"].sum() + sched["away_score"].sum()) / TG
dres = pbp.filter(pl.col("posteam").is_not_null() & pl.col("fixed_drive").is_not_null()).group_by(
    "game_id", "posteam", "fixed_drive").agg(pl.col("fixed_drive_result").first().alias("res"))
act = {
    "points": pts,
    "drives": dres.height / TG,
    "end_half": dres.filter(pl.col("res").is_in(["End of half", "End of game"])).height / TG,
    "punts": pbp.filter((pl.col("play_type") == "punt") & pl.col("posteam").is_not_null()).height / TG,
    "fg_att": pbp.filter(is1("field_goal_attempt") & pl.col("posteam").is_not_null()).height / TG,
}
print(f"68 games, {TG} team-games\n")
print("| per team-game | dev16 | dev17 | actual | dev17 − actual |\n|---|---|---|---|---|")
for lab, k in (("points", "points"), ("drives", "drives"), ("punts", "punts"), ("FG attempts", "fg_att"),
               ("possessions alive at end of half/game", "end_half")):
    a, b = S(d16, k) / TG, S(d17, k) / TG
    print(f"| {lab} | {a:.3f} | {b:.3f} | {act[k]:.3f} | {b - act[k]:+.3f} |")

# Q7 outcome check
e = load_sim().early_fg
rows = early_fg_rows(pbp.with_columns(pl.lit(0).alias("week_index")), max_seconds=e.max_seconds.value,
                     max_yardline=e.max_yardline.value, q4_score_min=e.q4_score_min.value,
                     q4_score_max=e.q4_score_max.value, periods=list(e.periods.value))
s, t, k = rows["seconds"].to_numpy(), rows["timeout"].to_numpy(), rows["kick"].to_numpy()
edges = list(load_sim().diagnostics.early_fg_seconds_upper.value) + [e.max_seconds.value]
labels = []
lo = -1
for hi in edges:
    labels.append((lo, hi))
    lo = hi
print("\nQ7 outcome check (reported, not gated): per team-game, by seconds left in the half")
print("| seconds | eligible snaps dev16 | dev17 | actual | attempts dev17 | actual |\n|---|---|---|---|---|---|")
tot = np.zeros(5)
for b, (lo, hi) in enumerate(labels):
    m = (s > lo) & (s <= hi)
    e16 = sum(S(d16, f"efg_elig_s{b}_t{x}") for x in (0, 1)) / TG
    e17 = sum(S(d17, f"efg_elig_s{b}_t{x}") for x in (0, 1)) / TG
    a17 = sum(S(d17, f"efg_att_s{b}_t{x}") for x in (0, 1)) / TG
    row = np.array([e16, e17, m.sum() / TG, a17, k[m].sum() / TG])
    tot += row
    print(f"| {lo + 1}-{hi} | {row[0]:.3f} | {row[1]:.3f} | {row[2]:.3f} | {row[3]:.3f} | {row[4]:.3f} |")
print(f"| all | {tot[0]:.3f} | {tot[1]:.3f} | {tot[2]:.3f} | {tot[3]:.3f} | {tot[4]:.3f} |")
print(f"dev16 early-down attempts (total only): {S(d16, 'efg_att') / TG:.3f}; dev17 {S(d17, 'efg_att') / TG:.3f}")
print("\nsplit by offense timeout left: eligible snaps per team-game")
print("| seconds | timeout | dev16 | dev17 | actual | attempts dev17 | actual |\n|---|---|---|---|---|---|---|")
for b, (lo, hi) in enumerate(labels):
    for x in (0, 1):
        m = (s > lo) & (s <= hi) & (t == x)
        print(f"| {lo + 1}-{hi} | {'yes' if x else 'no'} | {S(d16, f'efg_elig_s{b}_t{x}') / TG:.3f} | "
              f"{S(d17, f'efg_elig_s{b}_t{x}') / TG:.3f} | {m.sum() / TG:.3f} | "
              f"{S(d17, f'efg_att_s{b}_t{x}') / TG:.3f} | {k[m].sum() / TG:.3f} |")

# timeouts (dev17 counters; actual timeouts-left at the first scrimmage snap inside 2:00)
scr = pbp.filter(pl.col("qtr").is_in([2, 4]) & (pl.col("half_seconds_remaining") <= 120)
                 & pl.col("posteam").is_not_null()
                 & pl.col("play_type").is_in(["run", "pass", "qb_kneel", "qb_spike", "field_goal", "punt"]))
first = scr.sort("game_id", "play_id").group_by("game_id", "qtr", maintain_order=True).first()
print("\ntimeouts left at the first scrimmage snap inside 2:00, per team-game (sum over the half's teams / team-games)")
for q in (2, 4):
    part = first.filter(pl.col("qtr") == q)
    a = float((part["posteam_timeouts_remaining"] + part["defteam_timeouts_remaining"]).sum()) / TG
    print(f"  Q{q}: dev16 {S(d16, f'lt_left_h{q}') / TG if f'home_lt_left_h{q}' in d16.columns else float('nan'):.3f}, "
          f"dev17 {S(d17, f'lt_left_h{q}') / TG:.3f}, actual {a:.3f}")
print("dev17 timeouts called inside 2:00 per team-game:",
      {f"Q{q} {r}": round(S(d17, f'lt_called_h{q}_{r}') / TG, 3) for q in (2, 4) for r in ("off", "def")})
print("\nData: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; "
      "data license not stated by the source")
