"""Fix round 2, Q8 (Rhys 2026-11-20): the 68-game 2024 subset (every 4th of dev16's 270 simulated
games in kickoff order, the same games as the 2026-11-19 early-FG counter rerun) under the tag
phase5-dev17 (so a later full dev17 run reproduces these games), written to a scratch out_root.
Usage: uv run python reports/phase5/dev16/dev17_subset_run.py <out_root>"""

import datetime as dt
import sys
from pathlib import Path

import polars as pl

from ge.models.sim.backtest import run_season, season_games

out_root = Path(sys.argv[1])
dev16 = pl.read_parquet(r"C:\gridiron-edge-worker\data\sim_runs\phase5-dev16\season=2024.parquet")
kept = set(dev16.filter(pl.col("skip_reason").is_null())["game_id"].to_list())
order = [g for g in season_games(2024) if g in kept]
assert len(order) == 270, len(order)
subset = order[::4]
print(f"{len(subset)} games: {subset[0]} .. {subset[-1]}", flush=True)


def log(m: str) -> None:
    print(dt.datetime.now(dt.UTC).isoformat(timespec="seconds"), m, flush=True)


path = run_season(2024, n_runs=20_000, model_version="phase5-dev17", out_root=out_root, games=subset, log=log)
print(f"wrote {path}")
print("Data: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; "
      "data license not stated by the source")
