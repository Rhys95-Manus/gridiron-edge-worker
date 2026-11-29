"""Read-only Step 3 diagnosis (fix round 1): punts vs FG attempts. No fit, no sim.

Sources:
- sim: phase5-dev15 counters (data/sim_runs/phase5-dev15/season=2024.parquet), existing columns only
  (fourth_n/go by the diagnostic cells, punts, fg_att, fg_att_d/fg_made_d). The sim stores no
  counter by 10-yard field bin or drive-end location.
- "replay": the sim's own fitted choosers applied to ACTUAL states, each season with its own
  window (S2024 for 2024, S2023 for 2023), read from config/params_fitted/v5/<window>.yaml and
  the v5 league npz: fg-vs-punt logistic (ruling C8), FG make logistic on kick distance, go model
  (rulings 2026-10-31, 11-01, 11-12). No team terms (T_GO_OVER, T_FG_SHIFT weather/altitude).
- actual: nflverse pbp 2024 (and 2023 for context), the 270 dev15 games for 2024 comparisons.
Diagnostic 10-yard bins of yardline_100: 1-10, 11-20, 21-30, 31-40, 41-50 (opponent 50 to the
goal line), plus 51+ (own side) for completeness. Not config; display only."""

from pathlib import Path

import numpy as np
import polars as pl
import yaml

from ge.fit.sim_fits import go_cell, go_late_index, long_ln_togo
from ge.ingest.raw import DATA_ROOT, read_latest
from ge.models.sim import arrays as A
from ge.models.sim.backtest import load_window_league
from ge.models.sim.settings import load_sim

FIT = Path(r"C:\gridiron-edge-worker\config\params_fitted\v5")
sim = pl.read_parquet(r"C:\gridiron-edge-worker\data\sim_runs\phase5-dev15\season=2024.parquet")
sim = sim.filter(pl.col("skip_reason").is_null())
ids24 = sim["game_id"].to_list()
TG = 2 * sim.height
go_cfg = load_sim().fourth_go


def S(c: str) -> float:
    return float(sim[f"home_{c}"].sum() + sim[f"away_{c}"].sum())


def fitted(window: str) -> dict[str, float]:
    v = yaml.safe_load((FIT / f"{window}.yaml").read_text(encoding="utf-8"))["values"]
    out = {}
    for k, e in v.items():
        if k.startswith("fit:PRJ-02/"):
            out[k] = 0.0 if e.get("status") == "no_signal" else float(e["value"])
    return out


def expit(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-x))


def is1(c: str) -> pl.Expr:
    return (pl.col(c) == 1).fill_null(False)


YB = [("1-10", 1, 10), ("11-20", 11, 20), ("21-30", 21, 30), ("31-40", 31, 40), ("41-50", 41, 50),
      ("51+ (own side)", 51, 99)]  # fmt: skip


def ybin(c: str = "yardline_100") -> pl.Expr:
    e = pl.lit("51+ (own side)")
    for lab, lo, hi in reversed(YB[:-1]):
        e = pl.when(pl.col(c).is_between(lo, hi)).then(pl.lit(lab)).otherwise(e)
    return e


def load(season: int, ids: list[str] | None) -> pl.DataFrame:
    p = read_latest(DATA_ROOT, "pbp", season)
    if ids is not None:
        p = p.filter(pl.col("game_id").is_in(ids))
    return p


def fourth(p: pl.DataFrame, window: str) -> pl.DataFrame:
    f = fitted(window)
    d = p.filter((pl.col("down") == 4) & pl.col("play_type").is_in(["run", "pass", "punt", "field_goal"])
                 & pl.col("posteam").is_not_null()).drop_nulls(
        ["ydstogo", "yardline_100", "score_differential", "game_seconds_remaining"])  # fmt: skip
    togo = d["ydstogo"].to_numpy().astype(float)
    yl = d["yardline_100"].to_numpy().astype(float)
    sd = d["score_differential"].to_numpy().astype(float)
    sec = d["game_seconds_remaining"].to_numpy().astype(float)
    coef = np.array([f[A.go_key(t)] for t in A.GO_TERMS])
    c = go_cell(togo, yl, go_cfg.togo_upper.value, go_cfg.yardline_upper.value)
    x = coef[c] + coef[A.GO_CELLS] * sd + coef[A.GO_CELLS + 1] * long_ln_togo(togo, go_cfg.togo_upper.value)
    k = go_late_index(sd, sec, go_cfg.trail_upper.value, go_cfg.late_seconds_upper.value)
    x = x + np.where(k >= 0, coef[A.GO_CELLS + 2 + np.maximum(k, 0)], 0.0)
    a, b = f["fit:PRJ-02/fg_vs_punt/intercept"], f["fit:PRJ-02/fg_vs_punt/slope"]
    return d.with_columns(
        pl.col("play_type").is_in(["run", "pass"]).alias("go"),
        (pl.col("play_type") == "field_goal").alias("fg"),
        pl.Series("p_go", expit(x)), pl.Series("p_fg_given_kick", expit(a + b * yl)), ybin().alias("bin"))


out: list[str] = []


def emit(s: str = "") -> None:
    out.append(s)
    print(s)


p24 = load(2024, ids24)
p23 = load(2023, None)
f24, f23 = fourth(p24, "S2024"), fourth(p23, "S2023")
TG23 = 2 * p23["game_id"].n_unique()

emit("# Step 3 diagnosis: punts vs FG attempts (dev15, 2024; 2023 for context)\n")
emit(f"2024: {sim.height} games (dev15 set), {TG} team-games. 2023: all {TG23 // 2} games.\n")

# --- 3b, existing sim counters: 4th downs by the diagnostic field bins
emit("## 3b-1. 4th downs per team-game, sim counters (diagnostic field bins <=40, 41-60, >60)\n")
emit("| field bin | sim 4th downs | sim not going | actual 4th downs | actual not going |\n|---|---|---|---|---|")
FIELD = ("opp 40 in (<=40)", "41-60", "own side (>60)")
fb = pl.when(pl.col("yardline_100") <= 40).then(0).when(pl.col("yardline_100") <= 60).then(1).otherwise(2)
fa = f24.with_columns(fb.alias("fb"))
for j, lab in enumerate(FIELD):
    sn = sum(S(f"fourth_n{d * 3 + j}") for d in range(3)) / TG
    sg = sum(S(f"fourth_go{d * 3 + j}") for d in range(3)) / TG
    a = fa.filter(pl.col("fb") == j)
    emit(f"| {lab} | {sn:.3f} | {sn - sg:.3f} | {a.height / TG:.3f} | {a.filter(~pl.col('go')).height / TG:.3f} |")
emit(f"\nsim punts {S('punts') / TG:.3f}, FG att {S('fg_att') / TG:.3f}, sum {(S('punts') + S('fg_att')) / TG:.3f}; "
     f"sim FG share of kicks {S('fg_att') / (S('punts') + S('fg_att')):.3f}")
ak = f24.filter(~pl.col("go"))
emit(f"actual punts {ak.filter(~pl.col('fg')).height / TG:.3f}, FG att {ak.filter('fg').height / TG:.3f}, "
     f"FG share of kicks {ak['fg'].mean():.3f}\n")

# --- 3b, 10-yard bins, actual + replay of the sim's fg-vs-punt chooser
emit("## 3b-2. 4th downs not going for it, by 10-yard bin: actual vs the sim's FG-vs-punt model on the same states\n")
emit("| bin | 2024 n | 2024 punt | 2024 FG | 2024 replay FG (S2024) | 2023 n | 2023 punt | 2023 FG | 2023 replay FG (S2023) |")
emit("|---|---|---|---|---|---|---|---|---|")
for lab, _, _ in YB:
    r = []
    for f in (f24, f23):
        k = f.filter(~pl.col("go") & (pl.col("bin") == lab))
        n = k.height
        fg = float(k["fg"].mean()) if n else float("nan")
        rp = float(k["p_fg_given_kick"].mean()) if n else float("nan")
        r += [f"{n}", f"{1 - fg:.3f}", f"{fg:.3f}", f"{rp:.3f}"]
    emit(f"| {lab} | " + " | ".join(r) + " |")
for name, f in (("2024", f24), ("2023", f23)):
    k = f.filter(~pl.col("go"))
    emit(f"\n{name} all kicks: actual FG {int(k['fg'].sum())}, replay FG {k['p_fg_given_kick'].sum():.1f} "
         f"(n {k.height})")

# --- 3c, FG make by kick distance
emit("\n## 3c. FG make rate by kick distance\n")
DB = [("<30", 0, 29), ("30-39", 30, 39), ("40-49", 40, 49), ("50-54", 50, 54), ("55+", 55, 99)]
emit("| distance | 2024 n | 2024 made | 2024 replay (S2024 model) | 2023 n | 2023 made | 2023 replay (S2023) |")
emit("|---|---|---|---|---|---|---|")
fgs = {}
for season, p in ((2024, p24), (2023, p23)):
    lg = load_window_league(season)
    k = p.filter(is1("field_goal_attempt") & pl.col("kick_distance").is_not_null())
    fgs[season] = k.with_columns(
        (pl.col("field_goal_result") == "made").alias("made"),
        pl.Series("p", expit(lg.fg_intercept + lg.fg_slope * k["kick_distance"].to_numpy().astype(float))))
for lab, lo, hi in DB:
    r = []
    for season in (2024, 2023):
        k = fgs[season].filter(pl.col("kick_distance").is_between(lo, hi))
        r += [f"{k.height}", f"{k['made'].mean():.3f}", f"{k['p'].mean():.3f}"]
    emit(f"| {lab} | " + " | ".join(r) + " |")
emit("\nsim dev15 (existing bins, attempts / team-game and make %):")
emit("| distance | sim att/tg | sim make | actual 2024 att/tg | actual 2024 make |\n|---|---|---|---|---|")
SB = [("<30", 0, 29), ("30-39", 30, 39), ("40-49", 40, 49), ("50+", 50, 99)]
for b, (lab, lo, hi) in enumerate(SB):
    k = fgs[2024].filter(pl.col("kick_distance").is_between(lo, hi))
    emit(f"| {lab} | {S(f'fg_att_d{b}') / TG:.3f} | {S(f'fg_made_d{b}') / S(f'fg_att_d{b}'):.3f} | "
         f"{k.height / TG:.3f} | {k['made'].mean():.3f} |")
emit(f"| all | {S('fg_att') / TG:.3f} | {S('fg_made') / S('fg_att'):.3f} | {fgs[2024].height / TG:.3f} | "
     f"{fgs[2024]['made'].mean():.3f} |")
lg24 = load_window_league(2024)
emit(f"\nS2024 FG make model: intercept {lg24.fg_intercept:.3f}, slope {lg24.fg_slope:.4f} per yard; "
     f"kick distance = yardline_100 + offset drawn from the league table (mean offset in 2024 actual "
     f"{(fgs[2024]['kick_distance'] - fgs[2024]['yardline_100']).mean():.2f})")

# --- 3d, drive ends (actual only; the sim has no counter)
emit("\n## 3d. Where drives end, actual 2024 (the sim stores no drive-end location)\n")
snaps = p24.filter(pl.col("posteam").is_not_null() & pl.col("fixed_drive").is_not_null()
                   & pl.col("play_type").is_in(["run", "pass", "punt", "field_goal", "no_play", "qb_kneel", "qb_spike"]))
last = (snaps.sort("game_id", "play_id").group_by("game_id", "posteam", "fixed_drive")
        .agg(pl.col("yardline_100").last().alias("yardline_100"),
             pl.col("fixed_drive_result").first().alias("res"))).with_columns(ybin().alias("bin"))  # fmt: skip
emit("| last-snap bin | share of drives | punt | FG (made or missed) | TD | other |\n|---|---|---|---|---|---|")
for lab, _, _ in YB:
    k = last.filter(pl.col("bin") == lab)
    n = k.height

    def sh(m: pl.Expr) -> float:
        return k.filter(m).height / n if n else float("nan")

    emit(f"| {lab} | {n / last.height:.3f} | {sh(pl.col('res') == 'Punt'):.3f} | "
         f"{sh(pl.col('res').is_in(['Field goal', 'Missed field goal'])):.3f} | {sh(pl.col('res') == 'Touchdown'):.3f} | "
         f"{sh(~pl.col('res').is_in(['Punt', 'Field goal', 'Missed field goal', 'Touchdown'])):.3f} |")
emit(f"(drives {last.height}; last snap = last run/pass/punt/FG/no-play/kneel/spike of the drive)")

# --- 3e, go rate
emit("\n## 3e. 4th-down go rate\n")
emit("Sim counters, diagnostic cells (distance x field):\n")
emit("| cell | sim n/tg | sim go | actual n/tg | actual go |\n|---|---|---|---|---|")
TOGO = ("1", "2-3", "4+")
tb = pl.when(pl.col("ydstogo") <= 1).then(0).when(pl.col("ydstogo") <= 3).then(1).otherwise(2)
fa = fa.with_columns((tb * 3 + pl.col("fb")).alias("cell"))
for c in range(9):
    a = fa.filter(pl.col("cell") == c)
    emit(f"| 4th&{TOGO[c // 3]}, {FIELD[c % 3]} | {S(f'fourth_n{c}') / TG:.3f} | "
         f"{S(f'fourth_go{c}') / S(f'fourth_n{c}'):.3f} | {a.height / TG:.3f} | {a['go'].mean():.3f} |")
emit("\nBy 10-yard bin, actual vs the sim's go model on the same states (no team T_GO_OVER):\n")
emit("| bin | 2024 n | 2024 go | 2024 replay (S2024) | 2023 n | 2023 go | 2023 replay (S2023) |\n|---|---|---|---|---|---|---|")
for lab, _, _ in YB:
    r = []
    for f in (f24, f23):
        k = f.filter(pl.col("bin") == lab)
        r += [f"{k.height}", f"{k['go'].mean():.3f}", f"{k['p_go'].mean():.3f}"]
    emit(f"| {lab} | " + " | ".join(r) + " |")
for name, f in (("2024", f24), ("2023", f23)):
    emit(f"\n{name} all: actual go {f['go'].mean():.3f}, replay {f['p_go'].mean():.3f} (n {f.height})")
emit("\nData: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; "
     "data license not stated by the source")
Path(r"C:\gridiron-edge-worker\reports\phase5\dev15\fourth_down_diag.md").write_text("\n".join(out) + "\n", encoding="utf-8")
