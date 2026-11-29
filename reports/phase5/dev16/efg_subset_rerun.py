"""Approved 2026-11-19 (option B, 68 games): rerun every 4th of dev16's 270 simulated 2024 games
(kickoff order) under the SAME tag phase5-dev16, so the seeds are the same, writing to a scratch
out_root (data/sim_runs/phase5-dev16 is not touched). The early-FG counters never draw, so every
column dev16 already has must come out identical; the new efg_* columns are the diagnostic.
Usage: uv run python reports/phase5/dev16/efg_subset_rerun.py <out_root>"""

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


path = run_season(2024, n_runs=20_000, model_version="phase5-dev16", out_root=out_root, games=subset, log=log)
print(f"wrote {path}")
print("Data: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; "
      "data license not stated by the source")
