"""Read-only follow-up to timeout_diag.py (actual 2024, dev16's 270 games, Q2 only): for the
offense-halves that reach an eligible early-down snap with no timeout, where did their timeouts go
inside 2:00 (called on offense vs on defense), and the offense timeout rate per running-clock play
on the drives that reach an eligible snap vs all other Q2 two-minute drives (the sim uses one
flat rate for both)."""

import polars as pl

from ge.ingest.raw import DATA_ROOT, read_latest
from ge.models.sim.backtest import load_window_league
from ge.models.sim.league import RUNNING_CLOCK, _snap_pairs
from ge.models.sim.settings import load_sim

lg = load_window_league(2024)
two = int(lg.two_minute_seconds)
e = load_sim().early_fg
sim = pl.read_parquet(r"C:\gridiron-edge-worker\data\sim_runs\phase5-dev16\season=2024.parquet").filter(
    pl.col("skip_reason").is_null())
ids = sim["game_id"].to_list()
pbp = read_latest(DATA_ROOT, "pbp", 2024).filter(pl.col("game_id").is_in(ids) & (pl.col("qtr") == 2))
elig = pbp.filter(pl.col("down").is_between(1, 3) & pl.col("posteam").is_not_null()
                  & pl.col("play_type").is_in(["run", "pass", "field_goal", "qb_spike", "qb_kneel"])
                  & (pl.col("half_seconds_remaining") <= e.max_seconds.value)
                  & (pl.col("yardline_100") <= e.max_yardline.value))
none_teams = elig.filter(pl.col("posteam_timeouts_remaining") == 0).select("game_id", "posteam").unique()
elig_drives = elig.select("game_id", "posteam", "fixed_drive").unique()

# every Q2 timeout inside 2:00, by the calling team, and whether it had the ball
# timeout rows often have no posteam: take possession from the previous row with one
pos = pbp.sort("game_id", "play_id").with_columns(
    pl.col("posteam").fill_null(strategy="forward").over("game_id").alias("pos_ff"),
    pl.col("half_seconds_remaining").shift(1).over("game_id").alias("hs_prev"),
    pl.col("play_type").shift(1).over("game_id").alias("pt_prev"))
to = pos.filter((pl.col("timeout") == 1).fill_null(False) & (pl.col("half_seconds_remaining") <= two))
print("timeout rows with a null posteam:", int(to["posteam"].is_null().sum()), "of", to.height)
to = to.with_columns((pl.col("timeout_team") == pl.col("pos_ff")).alias("on_offense"))
mine = to.join(none_teams.rename({"posteam": "timeout_team"}), on=["game_id", "timeout_team"], how="inner")
n = none_teams.height
print(f"offense-halves reaching an eligible snap with no timeout: {n}")
print(f"  their timeouts inside {two} s: {mine.height} ({mine.height / n:.2f} each); "
      f"on offense {int(mine['on_offense'].sum())}, on defense {int((~mine['on_offense']).sum())}")
print("  by the previous play's type (offense timeouts):",
      sorted(mine.filter("on_offense").group_by("pt_prev").len().rows(), key=lambda r: -r[1]))
all_off = to.filter("on_offense")
print(f"  all Q2 offense timeouts inside {two} s: {all_off.height}; by previous play type:",
      sorted(all_off.group_by("pt_prev").len().rows(), key=lambda r: -r[1]))

rows, nxt = _snap_pairs(pbp)
tos = rows.filter((pl.col("timeout") == 1).fill_null(False)).select("game_id", "_to", "timeout_team")
after = nxt.filter((pl.col("half_seconds_remaining") <= two) & pl.col("cat_name").is_in(RUNNING_CLOCK)
                   & pl.col("_to_n").is_not_null() & (pl.col("posteam_timeouts_remaining") > 0))
after = after.drop("timeout_team").join(tos.rename({"_to": "_to_n"}), on=["game_id", "_to_n"], how="left")
after = after.with_columns(((pl.col("_to_n") > pl.col("_to")).fill_null(False)
                            & (pl.col("timeout_team") == pl.col("posteam")).fill_null(False)).alias("off_to"))
flag = elig_drives.with_columns(pl.lit(True).alias("reaches"))
after = after.join(flag, on=["game_id", "posteam", "fixed_drive"], how="left").with_columns(
    pl.col("reaches").fill_null(False), (pl.col("play_type") == "qb_kneel").alias("kneel"))
print(f"\noffense timeout rate per running-clock play inside {two} s of Q2 (offense has a timeout; sim flat "
      f"{lg.timeout_rate[0, 0].round(3).tolist()} by trailing/tied/leading):")
for r in after.group_by("reaches", "kneel").agg(pl.len(), pl.col("off_to").mean().round(3)).sort("reaches", "kneel").rows():
    print("  drive reaches an eligible snap, kneel, plays, rate:", r)
rc = after.filter(pl.col("reaches")).group_by("game_id", "posteam", "fixed_drive").agg(pl.len(), pl.col("off_to").sum())
print(f"  drives reaching an eligible snap: {rc.height}; running-clock plays with a timeout left per drive "
      f"{rc['len'].mean():.2f}; offense timeouts per drive {rc['off_to'].mean():.2f}")
print("\nData: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; "
      "data license not stated by the source")
