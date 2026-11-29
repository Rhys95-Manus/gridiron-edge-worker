"""Read-only, approved 2026-11-19: (1) identity check, the 68-game same-tag rerun vs dev16 on
every column dev16 has (timings excepted), exact equality; (2) early-down FG reach and rate, sim
vs actual 2024 on the same 68 games (committed rule, early_fg_rows; S2024 M4 from
config/params_fitted/v5/S2024.yaml), by seconds bin x timeout.
Usage: uv run python reports/phase5/dev16/efg_subset_compare.py <rerun parquet>"""

import sys

import numpy as np
import polars as pl
import yaml

from ge.fit.sim_fits import early_fg_rows
from ge.ingest.raw import DATA_ROOT, read_latest
from ge.models.sim.arrays import EARLY_FG_TERMS, EFG_SEC_BINS, early_fg_key
from ge.models.sim.settings import load_sim

new = pl.read_parquet(sys.argv[1]).sort("game_id")
assert new["skip_reason"].is_null().all(), "a subset game was skipped"
ids = new["game_id"].to_list()
old = pl.read_parquet(r"C:\gridiron-edge-worker\data\sim_runs\phase5-dev16\season=2024.parquet").filter(
    pl.col("game_id").is_in(ids)).sort("game_id")
assert old.height == new.height == 68, (old.height, new.height)
cols = [c for c in old.columns if c not in ("build_seconds", "sim_seconds")]
diff = [c for c in cols if not old[c].equals(new[c])]
print(f"identity: {len(cols)} dev16 columns compared on {new.height} games; differing: {diff or 'none'}")
added = [c for c in new.columns if c not in old.columns]
print(f"columns in the rerun not in dev16: {len(added)} ({', '.join(c for c in added if c.startswith('home_'))})")

TG = 2 * new.height


def S(k: str) -> float:
    return float(new[f"home_{k}"].sum() + new[f"away_{k}"].sum())


# derived early-down attempts must equal the new counter
d4 = sum(S(f"fourth_n{c}") - S(f"fourth_go{c}") for c in range(9)) - S("punts")
print(f"sim efg_att {S('efg_att') / TG:.4f}/tg; derived fg_att - 4th-down kicks {(S('fg_att') - d4) / TG:.4f}/tg")

pbp = read_latest(DATA_ROOT, "pbp", 2024).filter(pl.col("game_id").is_in(ids)).with_columns(
    pl.lit(0).alias("week_index"), pl.col("qtr").cast(pl.Int64))
e = load_sim().early_fg
rows = early_fg_rows(pbp, max_seconds=e.max_seconds.value, max_yardline=e.max_yardline.value,
                     q4_score_min=e.q4_score_min.value, q4_score_max=e.q4_score_max.value,
                     periods=list(e.periods.value))
fit = yaml.safe_load(open(r"C:\gridiron-edge-worker\config\params_fitted\v5\S2024.yaml", encoding="utf-8"))
flat = {}
for v in fit.values():
    if isinstance(v, dict):
        flat.update({k: x for k, x in v.items() if isinstance(x, dict) and "value" in x})
b = np.array([flat[early_fg_key(t)]["value"] for t in EARLY_FG_TERMS])
s, t, k = rows["seconds"].to_numpy(), rows["timeout"].to_numpy(), rows["kick"].to_numpy()
p = 1 / (1 + np.exp(-(b[0] + b[1] * s + b[2] * t + b[3] * s * t)))
print(f"\nsame {new.height} games, {TG} team-games")
print("| | sim | actual |\n|---|---|---|")
print(f"| eligible snaps / tg | {S('efg_elig') / TG:.3f} | {rows.height / TG:.3f} |")
print(f"| early-down attempts / tg | {S('efg_att') / TG:.3f} | {k.sum() / TG:.3f} (M4 on actual snaps {p.sum() / TG:.3f}) |")
print(f"| attempts per eligible snap | {S('efg_att') / S('efg_elig'):.3f} | {k.mean():.3f} |")
print(f"| possessions alive at end of half / tg | {S('end_half') / TG:.3f} | see dev16 report |")
edges = list(load_sim().diagnostics.early_fg_seconds_upper.value) + [e.max_seconds.value]
print("\n| seconds | timeout | sim snaps/tg | actual snaps/tg | actual n | sim − actual |\n|---|---|---|---|---|---|")
lo = 0
for bi in range(EFG_SEC_BINS):
    hi = edges[bi]
    for to in (0, 1):
        m = (s >= lo) & (s <= hi) & (t == to) if bi == 0 else (s > lo) & (s <= hi) & (t == to)
        sv = S(f"efg_elig_s{bi}_t{to}") / TG
        print(f"| {'0' if bi == 0 else lo + 1}-{hi} | {'yes' if to else 'no'} | {sv:.3f} | {m.sum() / TG:.3f} | {int(m.sum())} | {sv - m.sum() / TG:+.3f} |")
    lo = hi
print("\nData: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; "
      "data license not stated by the source")
