"""Read-only dev17 report: phase5-dev16 vs phase5-dev17 vs actual 2024 on the games both runs
simulated. A copy of reports/phase5/dev16/dev16_report.py with the tags changed, plus FG rows:
  FG attempts and make rate (fourth_down_diag.py), early-down FG attempts and possessions alive at
  the end of a half or game (early_down_fg.py). dev16's output has no early_fg counter columns,
  so the sim early-down attempts are derived for both runs:
  fg_att - (4th-down decisions - 4th-down go - punts); on dev17 it must equal the efg_att counter.
  Appended: the Q7 outcome check by the counter seconds bins (Rhys 2026-11-20; dev17 only, dev16
  has no cells) and the late-timeout counters vs actual.
Every other definition is copied from the earlier session's scratchpad scripts:
  dev_compare_sub.py (headline + diagnostic counters, cluster SE of the actual by team-game),
  slice_noise_dev6.py (depth-band share of attempts, giveaways),
  points_gap_sub.py (first downs by a play, plays per team-game).
Grouped bins (2nd&1-2, 3rd&3-6, 3rd&7+) are sums of the existing bin counters, nothing new.
Writes reports/phase5/dev17/dev17_counters.md (untracked)."""

from pathlib import Path

import numpy as np
import polars as pl

from ge.config import ActiveParams, load_params, use_params
from ge.ingest.raw import DATA_ROOT, read_latest
from ge.metrics import plays as pf

R = r"C:\gridiron-edge-worker\data\sim_runs"
OUT = Path(r"C:\gridiron-edge-worker\reports\phase5\dev17\dev17_counters.md")
TAGS = ("dev16", "dev17")
sims = {t: pl.read_parquet(rf"{R}\phase5-{t}\season=2024.parquet") for t in TAGS}
keep = sims["dev17"].filter(pl.col("skip_reason").is_null())["game_id"]
keep14 = sims["dev16"].filter(pl.col("skip_reason").is_null())["game_id"]
assert sorted(keep.to_list()) == sorted(keep14.to_list()), "dev16 and dev17 simulated different games"
sims = {t: s.filter(pl.col("game_id").is_in(keep)).sort("game_id") for t, s in sims.items()}
for t, s in sims.items():
    assert s["skip_reason"].is_null().all() and s.height == keep.len(), t
skipped = pl.read_parquet(rf"{R}\phase5-dev17\season=2024.parquet").filter(pl.col("skip_reason").is_not_null())
ids = keep.to_list()
pbp = read_latest(DATA_ROOT, "pbp", 2024).filter(pl.col("game_id").is_in(ids))
sched = read_latest(DATA_ROOT, "schedules", 2024).filter(pl.col("game_id").is_in(ids))
key = ["game_id", "posteam"]


def is1(c: str) -> pl.Expr:
    return (pl.col(c) == 1).fill_null(False)


def bin_upper(c: str, edges: list[int]) -> pl.Expr:
    e = pl.lit(len(edges))
    for k in reversed(range(len(edges))):
        e = pl.when(pl.col(c) <= edges[k]).then(k).otherwise(e)
    return e


snap = pbp.filter(pl.col("posteam").is_not_null() & pl.col("down").is_not_null())
plays = snap.filter(pl.col("play_type").is_in(["run", "pass"]))
off_td = is1("touchdown") & (pl.col("td_team") == pl.col("posteam")).fill_null(False)
conv = is1("first_down_rush") | is1("first_down_pass") | off_td

tg = pl.concat([sched.select("game_id", pl.col("home_team").alias("posteam")),
                sched.select("game_id", pl.col("away_team").alias("posteam"))])  # fmt: skip


def agg(frame: pl.DataFrame, exprs: list[pl.Expr]) -> None:
    global tg
    tg = tg.join(frame.group_by(key).agg(exprs), on=key, how="left")


# dev_compare_sub.py A: red zone
rz_snaps = pbp.filter(pl.col("posteam").is_not_null() & pl.col("fixed_drive").is_not_null()
                      & pl.col("play_type").is_in(["run", "pass", "no_play", "field_goal", "punt", "qb_kneel", "qb_spike"]))
dr = rz_snaps.group_by("game_id", "posteam", "fixed_drive").agg(
    (pl.col("yardline_100").min() <= 20).alias("rz"), pl.col("fixed_drive_result").first().alias("res")).filter("rz")
agg(dr, [pl.len().alias("rz_trips"), (pl.col("res") == "Touchdown").sum().alias("rz_td")])
# B: 4th down
f4 = snap.filter((pl.col("down") == 4) & pl.col("play_type").is_in(["run", "pass", "punt", "field_goal"])).with_columns(
    (bin_upper("ydstogo", [1, 3]) * 3 + bin_upper("yardline_100", [40, 60])).alias("cell"),
    pl.col("play_type").is_in(["run", "pass"]).alias("go"))
agg(f4, [(pl.col("cell") == c).sum().alias(f"fourth_n{c}") for c in range(9)]
    + [((pl.col("cell") == c) & pl.col("go")).sum().alias(f"fourth_go{c}") for c in range(9)])
# C: 1st/2nd-down plays by kind
kind = (pl.when(is1("sack")).then(2).when(is1("qb_scramble")).then(1)
        .when(is1("pass_attempt")).then(pl.when(pl.col("air_yards") >= 10).then(4).otherwise(3)).otherwise(0))
early = plays.filter(pl.col("down") <= 2).with_columns(((pl.col("down") - 1) * 5 + kind).cast(pl.Int64).alias("k"))
agg(early, [(pl.col("k") == k).sum().alias(f"early_n{k}") for k in range(10)])
# D: 2nd down by distance bin
d2 = plays.filter(pl.col("down") == 2).with_columns(bin_upper("ydstogo", [1, 2, 3, 6, 10]).alias("b"))
agg(d2, [(pl.col("b") == t).sum().alias(f"second_att{t}") for t in range(6)]
    + [((pl.col("b") == t) & conv).sum().alias(f"second_conv{t}") for t in range(6)])
# headline
pts = pl.concat([sched.select("game_id", pl.col("home_team").alias("posteam"), pl.col("home_score").alias("points")),
                 sched.select("game_id", pl.col("away_team").alias("posteam"), pl.col("away_score").alias("points"))])
tg = tg.join(pts, on=key, how="left")
dres = pbp.filter(pl.col("posteam").is_not_null() & pl.col("fixed_drive").is_not_null()).group_by(
    "game_id", "posteam", "fixed_drive").agg(pl.col("fixed_drive_result").first().alias("res"))
agg(dres, [pl.len().alias("drives"),
            # early_down_fg.py: possessions alive at the end of a half or game
            pl.col("res").is_in(["End of half", "End of game"]).sum().alias("end_half")])
# fourth_down_diag.py / early_down_fg.py: FG attempts, made, and attempts on downs 1-3
fgp = pbp.filter(is1("field_goal_attempt") & pl.col("posteam").is_not_null())
agg(fgp, [pl.len().alias("fg_att"), (pl.col("field_goal_result") == "made").sum().alias("fg_made"),
          (pl.col("down") < 4).fill_null(False).sum().alias("efg_att"),
          ((pl.col("down") < 4).fill_null(False) & (pl.col("field_goal_result") == "made")).sum().alias("efg_made")])
agg(pbp.filter(pl.col("posteam").is_not_null()), [
    (off_td & pl.col("play_type").is_in(["pass", "run"])).sum().alias("off_td"),
    (pl.col("play_type") == "punt").sum().alias("punts"),
    # points_gap_sub.py: first downs by a play, non-scoring (as the sim counts them)
    ((is1("first_down_rush") | is1("first_down_pass")) & ~off_td).sum().alias("first_downs"),
    # points_gap_sub.py: plays = run/pass with a down
    (pl.col("play_type").is_in(["run", "pass"]) & pl.col("down").is_not_null()).sum().alias("plays"),
    # slice_noise_dev6.py: giveaways = interceptions + fumbles lost
    (is1("interception") | is1("fumble_lost")).sum().alias("giveaways")])
d3 = plays.filter(pl.col("down") == 3).with_columns(bin_upper("ydstogo", [1, 2, 3, 6, 10]).alias("b"))
agg(d3, [pl.len().alias("third_att"), conv.sum().alias("third_conv")]
    + [(pl.col("b") == t).sum().alias(f"third_all{t}") for t in range(6)]
    + [((pl.col("b") == t) & conv).sum().alias(f"third_conv_all{t}") for t in range(6)])
# slice_noise_dev6.py: depth bands on scrimmage attempts
with use_params(ActiveParams(load_params(), None)):
    scr = pbp.filter(pf.scrimmage())
att = scr.filter(is1("pass_attempt") & ~is1("sack") & pl.col("air_yards").is_not_null()).with_columns(
    pf.depth_band().alias("band"))
agg(att, [pl.len().alias("pass_att")] + [(pl.col("band") == b).sum().alias(f"att_b{i}") for i, b in enumerate(pf.DEPTH_BANDS)])
tg = tg.fill_null(0)
TG = tg.height
for t in range(6):
    sims = {k: s.with_columns(*[(pl.col(f"{sd}_third_att_run{t}") + pl.col(f"{sd}_third_att_pass{t}")).alias(f"{sd}_third_all{t}")
                                for sd in ("home", "away")],
                              *[(pl.col(f"{sd}_third_conv_run{t}") + pl.col(f"{sd}_third_conv_pass{t}")).alias(f"{sd}_third_conv_all{t}")
                                for sd in ("home", "away")]) for k, s in sims.items()}


def combo(name: str, parts: list[str]) -> None:
    global tg, sims
    tg = tg.with_columns(pl.sum_horizontal(parts).alias(name))
    sims = {k: s.with_columns(*[pl.sum_horizontal([f"{sd}_{p}" for p in parts]).alias(f"{sd}_{name}") for sd in ("home", "away")])
            for k, s in sims.items()}


def act(num: str, den: str | None) -> tuple[float, float]:
    y = tg[num].to_numpy().astype(float)
    x = np.ones(TG) if den is None else tg[den].to_numpy().astype(float)
    r = y.sum() / x.sum()
    return float(r), float(np.sqrt(((y - r * x) ** 2).sum()) / x.sum())


def simv(s: pl.DataFrame, num: str, den: str | None) -> float:
    y = float(s[f"home_{num}"].sum() + s[f"away_{num}"].sum())
    x = 2 * s.height if den is None else float(s[f"home_{den}"].sum() + s[f"away_{den}"].sum())
    return y / x


rows: list[tuple] = []


def add(label: str, num: str, den: str | None) -> None:
    a, se = act(num, den)
    v14, v15 = simv(sims["dev16"], num, den), simv(sims["dev17"], num, den)
    rows.append((label, v14, v15, a, v15 - a, se, (v15 - a) / se if se else float("nan"),
                 abs(v15 - a) > abs(v14 - a)))


combo("second_12", ["second_att0", "second_att1"])
combo("second_conv_12", ["second_conv0", "second_conv1"])
combo("third_36", ["third_all2", "third_all3"])
combo("third_conv_36", ["third_conv_all2", "third_conv_all3"])
combo("third_7p", ["third_all4", "third_all5"])
combo("third_conv_7p", ["third_conv_all4", "third_conv_all5"])
combo("fourth_n_all", [f"fourth_n{c}" for c in range(9)])
combo("fourth_go_all", [f"fourth_go{c}" for c in range(9)])
for d in (0, 1):
    combo(f"early_n_d{d}", [f"early_n{d * 5 + k}" for k in range(5)])

sims = {k: s.with_columns(*[(pl.col(f"{sd}_fg_att") - (pl.sum_horizontal([f"{sd}_fourth_n{c}" for c in range(9)])
                                                      - pl.sum_horizontal([f"{sd}_fourth_go{c}" for c in range(9)])
                                                      - pl.col(f"{sd}_punts"))).alias(f"{sd}_efg_att")
                            for sd in ("home", "away")]) for k, s in sims.items()}
for k, s in sims.items():
    print(k, "derived early-down FG attempts, min per game side:",
          min(s["home_efg_att"].min(), s["away_efg_att"].min()), "total:", s["home_efg_att"].sum() + s["away_efg_att"].sum())
add("points / team-game", "points", None)
add("FG attempts / team-game", "fg_att", None)
add("FG make rate", "fg_made", "fg_att")
add("FG attempts on downs 1-3 / team-game (sim derived)", "efg_att", None)
add("possessions alive at end of half or game / team-game", "end_half", None)
add("first downs by a play (non-scoring) / team-game", "first_downs", None)
add("plays (run/pass) / team-game", "plays", None)
add("drives / team-game", "drives", None)
add("offensive TD / team-game", "off_td", None)
add("punts / team-game", "punts", None)
add("giveaways (INT + fumbles lost) / team-game", "giveaways", None)
add("red-zone trips / team-game", "rz_trips", None)
add("red-zone TD rate", "rz_td", "rz_trips")
add("4th-down go rate, all", "fourth_go_all", "fourth_n_all")
add("3rd-down conversion, all", "third_conv", "third_att")
for lab, n, c in (("1", "third_all0", "third_conv_all0"), ("2", "third_all1", "third_conv_all1"),
                  ("3-6", "third_36", "third_conv_36"), ("7+", "third_7p", "third_conv_7p")):
    add(f"3rd&{lab}: share of 3rd downs", n, "third_att")
    add(f"3rd&{lab}: conversion", c, n)
for lab, t in (("3", 2), ("4-6", 3), ("7-10", 4), ("11+", 5)):
    add(f"3rd&{lab}: share of 3rd downs (existing bin)", f"third_all{t}", "third_att")
    add(f"3rd&{lab}: conversion (existing bin)", f"third_conv_all{t}", f"third_all{t}")
add("2nd&1-2: conversion", "second_conv_12", "second_12")
add("2nd&3: conversion", "second_conv2", "second_att2")
add("2nd&4-6: conversion", "second_conv3", "second_att3")
combo("second_all", [f"second_att{t}" for t in range(6)])
add("2nd&1: share of 2nd downs", "second_att0", "second_all")
add("2nd&1: conversion", "second_conv0", "second_att0")
add("2nd&2: conversion", "second_conv1", "second_att1")
for i, b in enumerate(pf.DEPTH_BANDS):
    add(f"{b}: share of pass attempts", f"att_b{i}", "pass_att")
add("down 1: sack share of plays", "early_n2", "early_n_d0")
add("down 2: sack share of plays", "early_n7", "early_n_d1")

hdr = "| metric | dev16 | dev17 | actual | dev17 − actual | SE actual | z dev17 | further than dev16? |\n|---|---|---|---|---|---|---|---|\n"
body = "".join(f"| {r[0]} | {r[1]:.3f} | {r[2]:.3f} | {r[3]:.3f} | {r[4]:+.3f} | {r[5]:.3f} | {r[6]:+.1f} | {'yes' if r[7] else ''} |\n"
               for r in rows)
head = (f"Games: {keep.len()} simulated by both runs (dev17 skipped {skipped.height}: "
        f"{sorted(set(r[:60] for r in skipped['skip_reason']))}); team-games {TG}.\n\n")
foot = ("\nData: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; "
        "data license not stated by the source\n")

# ---- appended for dev17: Q7 outcome check (definitions fixed 2026-11-20) and late timeouts
from ge.fit.sim_fits import early_fg_rows  # noqa: E402
from ge.models.sim.settings import load_sim  # noqa: E402

d17 = sims["dev17"]  # its efg_att columns were replaced by the derived identity above
raw17 = pl.read_parquet(rf"{R}\phase5-dev17\season=2024.parquet").filter(pl.col("game_id").is_in(keep))
d17_cnt = float(raw17["home_efg_att"].sum() + raw17["away_efg_att"].sum())
ef = load_sim().early_fg
er = early_fg_rows(pbp.with_columns(pl.lit(0).alias("week_index"), pl.col("qtr").cast(pl.Int64)),
                   max_seconds=ef.max_seconds.value, max_yardline=ef.max_yardline.value,
                   q4_score_min=ef.q4_score_min.value, q4_score_max=ef.q4_score_max.value,
                   periods=list(ef.periods.value))
es, et, ek = er["seconds"].to_numpy(), er["timeout"].to_numpy(), er["kick"].to_numpy()
edges = list(load_sim().diagnostics.early_fg_seconds_upper.value) + [ef.max_seconds.value]


def S17(k: str) -> float:
    return float(d17[f"home_{k}"].sum() + d17[f"away_{k}"].sum())


extra = ["\nQ7 outcome check (reported, not gated), per team-game; dev16 has no cell counters\n",
         "| seconds | timeout | eligible snaps dev17 | actual | attempts dev17 | actual |\n|---|---|---|---|---|---|\n"]
lo_e = -1
tot = np.zeros(4)
for b, hi_e in enumerate(edges):
    for x in (0, 1):
        m = (es > lo_e) & (es <= hi_e) & (et == x)
        r4 = np.array([S17(f"efg_elig_s{b}_t{x}") / TG, m.sum() / TG, S17(f"efg_att_s{b}_t{x}") / TG, ek[m].sum() / TG])
        tot += r4
        extra.append(f"| {lo_e + 1}-{hi_e} | {'yes' if x else 'no'} | {r4[0]:.3f} | {r4[1]:.3f} | {r4[2]:.3f} | {r4[3]:.3f} |\n")
    lo_e = hi_e
extra.append(f"| all | both | {tot[0]:.3f} | {tot[1]:.3f} | {tot[2]:.3f} | {tot[3]:.3f} |\n")
der17 = simv(sims["dev17"], "efg_att", None)
extra.append(f"\ndev17 efg_att counter {d17_cnt / TG:.4f}/tg; derived identity {der17:.4f}/tg (must match)\n")

scr = pbp.filter(pl.col("qtr").cast(pl.Int64).is_in([2, 4]) & (pl.col("half_seconds_remaining") <= 120)
                 & pl.col("posteam").is_not_null()
                 & pl.col("play_type").is_in(["run", "pass", "qb_kneel", "qb_spike", "field_goal", "punt"]))
first = scr.sort("game_id", "play_id").group_by("game_id", "qtr", maintain_order=True).first()
extra.append("\ntimeouts left at the first scrimmage snap inside 2:00, mean per team\n| quarter | dev17 | actual |\n|---|---|---|\n")
for q in (2, 4):
    part = first.filter(pl.col("qtr").cast(pl.Int64) == q)
    a = float((part["posteam_timeouts_remaining"] + part["defteam_timeouts_remaining"]).sum()) / TG
    extra.append(f"| Q{q} | {S17(f'lt_left_h{q}') / TG:.3f} | {a:.3f} |\n")
extra.append("dev17 timeouts called inside 2:00 per team-game: "
             + ", ".join(f"Q{q} {r} {S17(f'lt_called_h{q}_{r}') / TG:.3f}" for q in (2, 4) for r in ("off", "def"))
             + "\n")
out_text = head + hdr + body + "".join(extra) + foot
OUT.write_text(out_text, encoding="utf-8")
print(out_text)
