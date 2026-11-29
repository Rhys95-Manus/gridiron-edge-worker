"""Step 0, read-only, 2016-2024 (never 2025): per season, (a) out_of_bounds flag rate vs desc text
'ob at' / 'out of bounds' on run and pass plays; (b) the clock category of the snap that precedes
each timeout (play order, league._snap_pairs), as shares, inside 2:00 of Q2/Q4."""

import polars as pl

from ge.ingest.raw import DATA_ROOT, read_latest
from ge.models.sim.league import _snap_pairs

print("season | run/pass plays | out_of_bounds flag rate | desc says ob | flag null rate | "
      "timeouts inside 2:00 Q2/Q4 by preceding snap category (top 5 shares)")
for s in range(2016, 2025):
    pbp = read_latest(DATA_ROOT, "pbp", s)
    rp = pbp.filter(pl.col("play_type").is_in(["run", "pass"]))
    flag = (rp["out_of_bounds"] == 1).mean()
    txt = rp["desc"].str.contains(r"(?i)\bob at\b|out of bounds").mean()
    nul = rp["out_of_bounds"].is_null().mean()
    rows, nxt = _snap_pairs(pbp)
    p = nxt.filter((pl.col("half_seconds_remaining") <= 120) & pl.col("qtr").is_in([2, 4])
                   & pl.col("_to_n").is_not_null() & (pl.col("_to_n") > pl.col("_to")))
    sh = p.group_by("cat_name").len().with_columns((pl.col("len") / p.height).round(3).alias("share")).sort(
        "len", descending=True)
    print(f"{s} | {rp.height} | {flag:.3f} | {txt:.3f} | {nul:.3f} | n {p.height}: "
          f"{[(c, v) for c, _, v in sh.head(5).rows()]}")
print("\nData: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; "
      "data license not stated by the source")
