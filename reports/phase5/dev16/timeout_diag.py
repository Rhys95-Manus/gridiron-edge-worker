"""Read-only: end-of-half timeouts, actual 2024 (dev16's 270 games) vs what the sim does.
The sim (engine.py, C9) starts each half with every timeout and calls one only after a
running-clock play inside the last two minutes of the 2nd or 4th quarter, with a flat rate per
[half, role, score state] (league timeout_rate). This script measures:
 A. the fitted S2024 table;
 B. each team's timeouts left at the first snap inside 2:00 of the 2nd quarter (the sim: always all);
 C. inside 2:00 of the 2nd quarter, offense timeout rate after a running-clock play (team with a
    timeout left), by seconds left and by field position (yardline_100 <= 40 or not), as the
    fit defines it (league.timeout_rates);
 D. actual eligible early-down snaps with no offense timeout: did that offense have one at 2:00?
 E. defense timeouts in the same window (they give the ball back with more time)."""

import numpy as np
import polars as pl

from ge.ingest.raw import DATA_ROOT, read_latest
from ge.models.sim.backtest import load_window_league
from ge.models.sim.league import RUNNING_CLOCK, _snap_pairs
from ge.models.sim.settings import load_sim

lg = load_window_league(2024)
print("A. S2024 timeout_rate [half Q2/Q4][offense/defense][trailing, tied, leading]:")
print(np.array2string(lg.timeout_rate, precision=3))
print(f"   two_minute_seconds {lg.two_minute_seconds}, spike_rate {lg.spike_rate:.3f}")

sim = pl.read_parquet(r"C:\gridiron-edge-worker\data\sim_runs\phase5-dev16\season=2024.parquet").filter(
    pl.col("skip_reason").is_null())
ids = sim["game_id"].to_list()
TG = 2 * len(ids)
pbp = read_latest(DATA_ROOT, "pbp", 2024).filter(pl.col("game_id").is_in(ids))
two = int(lg.two_minute_seconds)

# B. timeouts left per team at the first snap inside 2:00 of Q2
q2 = pbp.filter((pl.col("qtr") == 2) & (pl.col("half_seconds_remaining") <= two) & pl.col("posteam").is_not_null()
                ).sort("game_id", "play_id")
first = q2.group_by("game_id").agg(pl.all().first())
per_team = pl.concat([
    first.select("game_id", pl.col("home_team").alias("team"), pl.col("home_timeouts_remaining").alias("left")),
    first.select("game_id", pl.col("away_team").alias("team"), pl.col("away_timeouts_remaining").alias("left"))])
print(f"\nB. timeouts left at the first Q2 snap inside {two} s, per team ({per_team.height} team-halves; sim: always 3):")
print("   ", per_team.group_by("left").len().sort("left").with_columns(
    (pl.col("len") / per_team.height).round(3).alias("share")).rows(), "mean", round(float(per_team["left"].mean()), 3))
q4f = pbp.filter((pl.col("qtr") == 4) & (pl.col("half_seconds_remaining") <= two) & pl.col("posteam").is_not_null()
                 ).sort("game_id", "play_id").group_by("game_id").agg(pl.all().first())
q4t = pl.concat([q4f["home_timeouts_remaining"], q4f["away_timeouts_remaining"]])
print(f"   4th quarter: mean {float(q4t.mean()):.3f}, shares", sorted(q4t.value_counts().rows()))

# C. offense timeout rate after running-clock plays inside 2:00 of Q2, as league.timeout_rates
rows, nxt = _snap_pairs(pbp)
tos = rows.filter((pl.col("timeout") == 1).fill_null(False)).select("game_id", "_to", "timeout_team")
after = nxt.filter((pl.col("half_seconds_remaining") <= two) & pl.col("cat_name").is_in(RUNNING_CLOCK)
                   & (pl.col("qtr") == 2) & pl.col("_to_n").is_not_null())
after = after.drop("timeout_team").join(tos.rename({"_to": "_to_n"}), on=["game_id", "_to_n"], how="left")
called = (pl.col("_to_n") > pl.col("_to")).fill_null(False)
after = after.with_columns(
    (called & (pl.col("timeout_team") == pl.col("posteam")).fill_null(False)).alias("off_to"),
    (called & (pl.col("timeout_team") == pl.col("defteam")).fill_null(False)).alias("def_to"),
    pl.when(pl.col("half_seconds_remaining") > 60).then(pl.lit("61-120"))
    .when(pl.col("half_seconds_remaining") > 30).then(pl.lit("31-60")).otherwise(pl.lit("0-30")).alias("sec"),
    (pl.col("yardline_100") <= load_sim().early_fg.max_yardline.value).alias("in40"),
    pl.when(pl.col("score_differential") < 0).then(pl.lit("trailing"))
    .when(pl.col("score_differential") == 0).then(pl.lit("tied")).otherwise(pl.lit("leading")).alias("state"))
off = after.filter(pl.col("posteam_timeouts_remaining") > 0)
print(f"\nC. Q2 inside {two} s, offense with a timeout, after a running-clock play: "
      f"{off.height} plays, timeout rate {off['off_to'].mean():.3f} (sim flat by state: "
      f"{np.array2string(lg.timeout_rate[0, 0], precision=3)})")
print("   by state:", off.group_by("state").agg(pl.len(), pl.col("off_to").mean().round(3)).sort("state").rows())
print("   seconds x inside the 40: (sec, in40, plays, rate)")
for r in off.group_by("sec", "in40").agg(pl.len(), pl.col("off_to").mean().round(3)).sort("sec", "in40").rows():
    print("    ", r)
dfn = after.filter(pl.col("defteam_timeouts_remaining") > 0)
print(f"E. defense with a timeout: {dfn.height} plays, rate {dfn['def_to'].mean():.3f} "
      f"(sim flat by state {np.array2string(lg.timeout_rate[0, 1], precision=3)}); by seconds:",
      dfn.group_by("sec").agg(pl.len(), pl.col("def_to").mean().round(3)).sort("sec").rows())

# D. actual eligible snaps (Q2 only here) with no offense timeout: timeouts that team had at 2:00
e = load_sim().early_fg
elig = pbp.filter(pl.col("down").is_between(1, 3) & pl.col("posteam").is_not_null()
                  & pl.col("play_type").is_in(["run", "pass", "field_goal", "qb_spike", "qb_kneel"])
                  & (pl.col("qtr") == 2) & (pl.col("half_seconds_remaining") <= e.max_seconds.value)
                  & (pl.col("yardline_100") <= e.max_yardline.value))
none = elig.filter(pl.col("posteam_timeouts_remaining") == 0).join(
    per_team.rename({"team": "posteam", "left": "left_at_2min"}), on=["game_id", "posteam"], how="left")
print(f"\nD. Q2 eligible snaps {elig.height} ({elig.height / TG:.3f}/tg); with no offense timeout {none.height} "
      f"({none.height / TG:.3f}/tg); that offense's timeouts at 2:00:",
      sorted(none.group_by("left_at_2min").len().rows(), key=lambda r: (r[0] is None, r[0])))
drives = none.select("game_id", "posteam").unique().height
print(f"   distinct offense-halves among them {drives} ({drives / TG:.3f}/tg)")
print("\nData: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; "
      "data license not stated by the source")
