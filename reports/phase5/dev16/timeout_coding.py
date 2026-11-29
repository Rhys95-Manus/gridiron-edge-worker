"""Read-only: nflverse `timeout` coding by season 2016-2024 (never 2025): timeout rows per game,
share with a null timeout_team, share with a null posteam, and timeouts per game inside 2:00 of Q2."""

import polars as pl

from ge.ingest.raw import DATA_ROOT, read_latest

print("season | games | timeout rows/game | null timeout_team | null posteam | play_type of timeout rows | Q2 inside 2:00 per game")
for s in range(2016, 2025):
    p = read_latest(DATA_ROOT, "pbp", s)
    g = p["game_id"].n_unique()
    t = p.filter((pl.col("timeout") == 1).fill_null(False))
    q2 = t.filter((pl.col("qtr") == 2) & (pl.col("half_seconds_remaining") <= 120))
    pts = sorted(t.group_by("play_type").len().rows(), key=lambda r: -r[1])[:3]
    print(f"{s} | {g} | {t.height / g:.2f} | {t['timeout_team'].is_null().mean():.3f} | "
          f"{t['posteam'].is_null().mean():.3f} | {pts} | {q2.height / g:.2f}")
print("\nData: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; "
      "data license not stated by the source")
