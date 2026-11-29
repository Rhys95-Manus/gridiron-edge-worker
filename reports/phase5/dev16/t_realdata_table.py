"""Read-only: the Q7 realdata checks as a table (the same definitions as the realdata tests in
tests/phase5/test_late_timeouts.py), 2024/S2024 and 2023/S2023, plus the per-season actual mean
timeouts left at two minutes 2016-2024 for context (never 2025)."""

import numpy as np
import polars as pl

from ge.ingest.raw import DATA_ROOT, read_latest
from ge.models.sim.backtest import load_window_league
from ge.models.sim.league import RUNNING_CLOCK, snap_pairs
from ge.models.sim.settings import load_sim

NR = len(RUNNING_CLOCK)
SCRIM = ["run", "pass", "qb_kneel", "qb_spike", "field_goal", "punt"]


def first_snaps(p: pl.DataFrame, two: int) -> pl.DataFrame:
    p = p.with_columns(pl.col("qtr").cast(pl.Int64)).filter(
        pl.col("qtr").is_in([2, 4]) & (pl.col("half_seconds_remaining") <= two)
        & pl.col("posteam").is_not_null() & pl.col("play_type").is_in(SCRIM))
    return p.sort("game_id", "play_id").group_by("game_id", "qtr", maintain_order=True).first()


print("(a) timeouts left at the first scrimmage snap inside 2:00, mean per team")
print("| season / window | quarter | model | actual | diff | SE | tolerance | result |\n|---|---|---|---|---|---|---|---|")
for season in (2024, 2023):
    lg = load_window_league(season)
    tl = lg.timeouts_left
    k = np.arange(tl.shape[-1])
    first = first_snaps(read_latest(DATA_ROOT, "pbp", season), lg.two_minute_seconds)
    for h, q in enumerate((2, 4)):
        part = first.filter(pl.col("qtr") == q)
        pair = ((part["posteam_timeouts_remaining"] + part["defteam_timeouts_remaining"]) / 2.0).to_numpy()
        a, se = float(pair.mean()), float(pair.std(ddof=1) / np.sqrt(len(pair)))
        m = float(((tl[h, 0] * k).sum() + (tl[h, 1] * k).sum()) / 2.0)
        tol = max(0.05, 3 * se)
        print(f"| {season} / S{season} | Q{q} | {m:.3f} | {a:.3f} | {m - a:+.3f} | {se:.3f} | {tol:.3f} | "
              f"{'pass' if abs(m - a) <= tol else 'FAIL'} |")

print("\n(b) seconds to the next snap with a timeout between, inside 2:00")
print("| season / window | category | model | actual | n | diff | SE | tolerance | result |\n|---|---|---|---|---|---|---|---|---|")
drop_from = int(load_sim().league.timeout_drop_from_season.value)
for season in (2024, 2023):
    lg = load_window_league(season)
    _, nxt = snap_pairs(read_latest(DATA_ROOT, "pbp", season), drop_from=drop_from)
    for cat in RUNNING_CLOCK:
        i = RUNNING_CLOCK.index(cat) + NR
        tc = lg.timeout_clock
        v, c = tc.values[tc.lo[i] : tc.hi[i]], tc.cum[tc.lo[i] : tc.hi[i]]
        m = float((v * np.diff(np.concatenate([[0.0], c]))).sum())
        y = nxt.filter((pl.col("half_seconds_remaining") <= lg.two_minute_seconds) & (pl.col("cat_name") == cat)
                       & pl.col("_tb").fill_null(False) & pl.col("_gsr_n").is_not_null()).select(
            (pl.col("game_seconds_remaining") - pl.col("_gsr_n")).clip(0, None)).to_series().to_numpy()
        a, se = float(y.mean()), float(y.std(ddof=1) / np.sqrt(len(y)))
        tol = max(1.0, 3 * se)
        print(f"| {season} / S{season} | {cat} | {m:.1f} | {a:.1f} | {len(y)} | {m - a:+.1f} | {se:.1f} | {tol:.1f} | "
              f"{'pass' if abs(m - a) <= tol else 'FAIL'} |")

print("\ncontext: actual mean timeouts left at the first scrimmage snap inside 2:00, per team")
print("| season | Q2 | Q4 |\n|---|---|---|")
for s in range(2016, 2025):
    first = first_snaps(read_latest(DATA_ROOT, "pbp", s), 120)
    vals = []
    for q in (2, 4):
        part = first.filter(pl.col("qtr") == q)
        vals.append(float(((part["posteam_timeouts_remaining"] + part["defteam_timeouts_remaining"]) / 2.0).mean()))
    print(f"| {s} | {vals[0]:.3f} | {vals[1]:.3f} |")
print("\nData: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; "
      "data license not stated by the source")
