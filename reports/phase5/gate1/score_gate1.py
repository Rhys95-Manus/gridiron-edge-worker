"""PRJ-02 calibration gate, phase5-gate1, scored under ruling (b) (Rhys 2026-11-22, decision row
in C:\\Users\\Administrator\\.claude\\plans\\phase5-decision-rows.md). Written before any 2021-2024
gate result was seen.

Values come from that decision row, not from params.yaml (Rhys 2026-11-22, answer 3: no spec
text yet; they are params entries to add at the end-of-phase spec sync):
  RAW_BIAS_MAX = 2.5             |raw sim - actual points per team-game|, any season (initial)
  CLOSING_SLOPE = (0.85, 1.15)   closing spread on sim mean margin, slope
  ANCHORED_LEVEL = 0.5           scoring bias after PRJ-01b anchoring (pending PRJ-01b)

Per season, a season passes when all of these pass:
  G1  |raw points bias| <= RAW_BIAS_MAX                                 (ruling b (3))
  G2  plays, pass rate, yards per pass attempt within params tolerances (answer 2; ge sim-gate)
  G3  actual margin on sim mean margin: slope 95% interval covers 1    (ruling b (1))
  G4  closing spread on sim mean margin: slope in CLOSING_SLOPE         (ruling b (1))
  G5  calibrated PRJ-01a spread on sim mean margin: 95% interval covers 1 (ruling b (1))
  G6  pace check flat: total slope per play, 95% interval covers 0     (ruling b (1))
Reported, not gated: the committed +-0.7 points check (answer 1), anchored level "pending
PRJ-01b".

Interpretations (confirmed by Rhys 2026-11-22, "Confirmed as written", before any result): every part judged per season, as G-Q1 (i)
does for the averages; G5 regresses PRJ-01a (y) on the sim (x), the same direction as G3/G4;
G4 uses the point estimate (the ruling gives a range, not an interval test); slopes and the pace
check use the Phase 4 definitions (ratings_report.calibration, pace_breakdown) on all simulated
games of the season.

Run: uv run python reports/phase5/gate1/score_gate1.py
"""

from __future__ import annotations

import statistics
import sys
from pathlib import Path

import numpy as np
import polars as pl

from ge.config import ATTRIBUTION, load_params
from ge.models.ratings_report import _ols_full, calibration, pace_breakdown
from ge.models.sim import gate

TAG = "phase5-gate1"
SEASONS = (2021, 2022, 2023, 2024)
RAW_BIAS_MAX = 2.5
CLOSING_SLOPE = (0.85, 1.15)
ANCHORED_LEVEL = 0.5
OUT = Path(__file__).resolve().parent
Z95 = statistics.NormalDist().inv_cdf(0.975)


def _covers(est: float, se: float, value: float) -> tuple[float, float, bool]:
    lo, hi = est - Z95 * se, est + Z95 * se
    return lo, hi, lo <= value <= hi


def score_season(season: int, pace: pl.DataFrame) -> list[dict[str, object]]:
    g = gate.season_gate(TAG, season)
    rows: list[dict[str, object]] = []

    def add(check: str, value: float, rule: str, passed: bool | None, detail: str = "") -> None:
        rows.append({"season": season, "check": check, "value": value, "rule": rule,
                     "result": "REPORT" if passed is None else ("PASS" if passed else "FAIL"),
                     "detail": detail})  # fmt: skip

    c = {r["metric"]: r for r in g.checks.iter_rows(named=True)}
    p = c["points_per_team_game"]
    add("G1 raw points bias (sim - actual, per team-game)", p["diff"],
        f"|bias| <= {RAW_BIAS_MAX}", abs(p["diff"]) <= RAW_BIAS_MAX,
        f"sim {p['sim']:.4f}, actual {p['actual']:.4f}")  # fmt: skip
    add(
        "committed points check (superseded, answer 1)",
        p["diff"],
        f"|diff| <= {p['tolerance']:g}",
        None,
        "PASS" if p["passed"] else "would FAIL",
    )
    for m in ("plays_per_team_game", "pass_rate", "yards_per_pass_attempt"):
        r = c[m]
        add(f"G2 {m}", r["diff"], f"|diff| <= {r['tolerance']:g}", bool(r["passed"]),
            f"sim {r['sim']:.4f}, actual {r['actual']:.4f}")  # fmt: skip

    comp = gate.compared(g.ok, g.schedule, pace)
    cal = calibration(comp)

    def cal_row(target: str) -> dict[str, float]:
        return cal.filter((pl.col("model") == "spread") & (pl.col("target") == target)).row(
            0, named=True
        )

    a = cal_row("actual")
    lo, hi, ok = _covers(a["slope"], a["slope_se"], 1.0)
    add("G3 actual margin on sim mean margin, slope", a["slope"], "95% interval covers 1", ok,
        f"[{lo:.3f}, {hi:.3f}], n {a['n']}")  # fmt: skip
    cl = cal_row("closing_line")
    add("G4 closing spread on sim mean margin, slope", cl["slope"],
        f"{CLOSING_SLOPE[0]} <= slope <= {CLOSING_SLOPE[1]}",
        CLOSING_SLOPE[0] <= cl["slope"] <= CLOSING_SLOPE[1],
        f"SE {cl['slope_se']:.3f}, n {cl['n']}")  # fmt: skip
    d = g.ok.drop_nulls(["margin_mean", "prj01a_spread"])
    s, sse, _, _ = _ols_full(
        d["margin_mean"].to_numpy().astype(np.float64),
        d["prj01a_spread"].to_numpy().astype(np.float64),
    )
    lo, hi, ok = _covers(s, sse, 1.0)
    add("G5 calibrated PRJ-01a spread on sim mean margin, slope", s, "95% interval covers 1",
        ok, f"[{lo:.3f}, {hi:.3f}], n {d.height}")  # fmt: skip
    bins = int(load_params().projection.prj_01_pace_bins.value)
    _, slopes = pace_breakdown(comp, bins)
    ps = slopes.filter(pl.col("season") == season).row(0, named=True)
    lo, hi, ok = _covers(ps["total_slope"], ps["total_slope_se"], 0.0)
    add("G6 pace check, total slope per play", ps["total_slope"], "95% interval covers 0", ok,
        f"[{lo:+.4f}, {hi:+.4f}], n {ps['n']}")  # fmt: skip
    add(
        "anchored scoring level (PRJ-01b)",
        float("nan"),
        f"|bias| <= {ANCHORED_LEVEL}",
        None,
        "pending PRJ-01b (no anchored season run exists)",
    )
    add(
        "games simulated / skipped",
        float(g.ok.height),
        "reported",
        None,
        f"{g.ok.height} of {g.games}, {g.skipped.height} skipped",
    )
    return rows


def main() -> int:
    global TAG, OUT
    seasons: tuple[int, ...] = SEASONS
    if len(sys.argv) == 4:  # smoke test only: <tag> <season,season> <out dir>
        TAG, seasons, OUT = (
            sys.argv[1],
            tuple(int(x) for x in sys.argv[2].split(",")),
            Path(sys.argv[3]),
        )
        OUT.mkdir(parents=True, exist_ok=True)
    pace = gate.phase4_pace()
    rows = [r for s in seasons for r in score_season(s, pace)]
    df = pl.DataFrame(rows)
    df.write_csv(OUT / "gate1_scored.csv")
    gated = df.filter(pl.col("result") != "REPORT")
    verdict = "PASS" if (gated["result"] == "PASS").all() else "FAIL"
    lines = [f"# PRJ-02 gate {TAG}, scored under ruling (b)", "",
             "| season | check | value | rule | result | detail |",
             "|---|---|---|---|---|---|"]  # fmt: skip
    for r in rows:
        v = r["value"]
        vs = "n/a" if isinstance(v, float) and np.isnan(v) else f"{v:+.4f}"
        rule = str(r["rule"]).replace("|", "\\|")
        lines.append(f"| {r['season']} | {r['check']} | {vs} | {rule} | {r['result']} | "
                     f"{r['detail']} |")  # fmt: skip
    lines += ["", f"**Gate (ruling b, raw parts): {verdict}**; anchored level pending PRJ-01b.",
              "", ATTRIBUTION, ""]  # fmt: skip
    (OUT / "gate1_scored.md").write_text("\n".join(lines), encoding="utf-8", newline="\n")
    print("\n".join(lines))
    return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
