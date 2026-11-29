"""PRJ-02 C0 score (rulings 2026-11-27, 2026-11-28, 2026-11-29): reads the phase5-c0 diagnosis
chunks for 2019 and 2020 (S2021 window) and the 2019/2020 schedules, scores every variant against
the calibrated PRJ-01a spread on the regular-season games, and writes c0_score.md, c0_score.csv
and c0_levels.csv next to this script. Seasons 2021-2025 are refused by load_inputs."""

from __future__ import annotations

from pathlib import Path

import polars as pl

from ge.config import ATTRIBUTION
from ge.models.sim import c0_score as c

OUT = Path(__file__).resolve().parent
SEASONS = (2019, 2020)

s = c.scorer_settings()
diag, actual, expected = c.load_inputs(SEASONS, model_version="phase5-c0", window="S2021")
wide = c.scored_games(diag, actual, expected, window="S2021")
excluded = c.excluded_games(diag, actual)
want = {g for ids in expected.values() for g in ids}
got = set(wide["game_id"].to_list()) | set(excluded["game_id"].to_list())
assert got == want and not set(wide["game_id"]) & set(excluded["game_id"]), "partition"

table = c.score(wide, resamples=s.resamples, seed=s.seed, margin=s.margin, interval=s.interval)
lv = c.levels(diag, actual, wide["game_id"].to_list())
c.write_report(
    table, OUT / "c0_score.md", resamples=s.resamples, seed=s.seed, margin=s.margin,
    window="S2021", excluded=excluded, interval=s.interval, levels=lv,
)  # fmt: skip
for name, df in (("c0_score.csv", table), ("c0_levels.csv", lv)):
    text = df.write_csv(float_precision=6) + f"# {ATTRIBUTION}\n"
    (OUT / name).write_text(text, encoding="utf-8", newline="\n")

print(f"expected regular-season games: {len(want)}; scored {wide.height}; excluded {excluded.height}")
print(excluded.group_by("season", "reason").len().sort("season", "reason"))
print(f"cause candidates: {c.cause_candidates(table) or 'none'}")
print((OUT / "c0_score.md").read_text(encoding="utf-8"))
_ = pl
