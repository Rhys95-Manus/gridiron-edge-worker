"""SHD-24 CLV report: reads the shadow store read-only and renders reports/clv-YYYY-MM-DD.md.

SHD-24 (sync 16): "`ge shadow report` reads the live store read-only and writes
reports/clv-YYYY-MM-DD.md; it never writes to the store. For each market type it shows live rows
and after_the_fact rows in separate columns, and splits live rows by the injury-report status
recorded at pricing (questionable, no_final_report, everything else). Each column gives: counted
positions (SHD-11) and distinct games; mean net CLV in cents with the SHD-09 interval and the
naive standard error; mean gross CLV; mean CLV against the closing mid; exclusion counts by reason
(no_trade, stale, ambiguous_last_trade, weather flag, a latest snapshot_status other than ok or
ok_late, and each unpriced reason); median depth at entry; and settled results, labelled as
noise. Only live rows count toward SHD-17: the report shows progress toward 300 positions from
20 games per market type and prints a verdict only once both are reached."

Definitions reused, not re-defined: SHD-07 (E, C, clv_net = C - E - F), SHD-08 (F and the
100-contract sensitivity, read from the prices row, where ge.edge.fees computed them at pricing),
SHD-05 close statuses (closes table), SHD-06 closing mid (the T-close-book capture), SHD-09
bootstrap, SHD-11 counted position, SHD-12 week flags, SHD-13 results, SHD-16 depth, SHD-17
stop rule, SHD-18 weather exclusion (the prices row's stored clv_exclusion_reasons) and SHD-23
(each snapshot's latest snapshot_status). Readings the spec leaves open are listed in
READINGS and printed in the report.

Nothing here writes to the store: the only file written is the report itself, outside it.

Data: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via
nflverse; data license not stated by the source.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import statistics
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl

from ge.config import ATTRIBUTION, Params, load_params
from ge.shadow.reader import read_table
from ge.shadow.store import MANIFEST
from ge.store.known_at import EASTERN

SPEC_ID = "SHD-24"
# SHD-17: "Evaluated per market type (receiving yards, rushing yards, receptions)".
MARKET_TYPES = ("receiving_yards", "rushing_yards", "receptions")
CLV_STATUSES = ("ok", "ok_late")  # SHD-12: "Only ok and ok_late snapshots enter CLV."
T24H = "T-24h"  # SHD-11: "Among that player's T-24h strikes ..."
CLOSE_BOOK = "T-close-book"  # SHD-06: the SHD-04 capture
INFRA_MISSES = ("missed_not_run", "missed_error")  # SHD-12: "both count as infrastructure misses"
LIVE, ATF = "live", "after_the_fact"
# SHD-24: "splits live rows by the injury-report status recorded at pricing (questionable,
# no_final_report, everything else)" -> the prices row's availability_flag (PRV-08).
COLUMNS = (
    ("live", LIVE, None),
    ("live: questionable", LIVE, "questionable"),
    ("live: no_final_report", LIVE, "no_final_report"),
    ("live: everything else", LIVE, "other"),
    ("after_the_fact", ATF, None),
)
CLOSE_EXCLUSIONS = ("no_trade", "stale", "ambiguous_last_trade")

READINGS = (
    "Counted positions are SHD-11's: T-24h rows only, one per (pricing mode, game, gsis_id, "
    "stat, snapshot), picked among priced rows with a would-be buy by largest net edge, then "
    "the ask closest to 50c, then the lower X; the pick never looks at the close.",
    "A picked position is excluded (and counted by reason) when its latest T-24h "
    "snapshot_status is not ok or ok_late, its snapshot is not the one that status names "
    "(snapshot_superseded), its row is weather-flagged (SHD-18, as stored at pricing), or its "
    "close is no_trade, stale, ambiguous_last_trade or not yet written (not_closed_yet). "
    "Unpriced reasons count T-24h market rows, not positions.",
    "Mean CLV against the closing mid is SHD-07's clv_net with C taken from the SHD-06 mid of "
    "the game's T-close-book capture (latest status ok or ok_late); positions with no mid are "
    "left out of that mean only (its n is printed beside it).",
    "Depth at entry (SHD-16) is the depth within 2c on the side the buy takes from: "
    "no_bid_depth_2c for buy_yes, yes_bid_depth_2c for buy_no.",
    "The 100-contract sensitivity (SHD-08) is clv_net with F = the 100-contract total fee / 100.",
    "SHD-09 bootstrap: games resampled with replacement, statistic = mean CLV over the "
    "positions of the resampled games, interval = percentiles 2.5 and 97.5; numpy default_rng "
    "of the first 16 hex digits of SHA-256('SHD-09|<shadow_version>|<market type>|<week>'), "
    "week = the latest season week among the column's counted positions. The naive SE is "
    "BT-06's sd / sqrt(n) with the sample sd (n - 1).",
    "SHD-17 progress counts live positions outside SHD-12 excluded weeks. Once 300 positions "
    "from 20 games are reached, the verdict is evaluated once on the games, in kickoff order, up "
    "to the first game at which both were reached, so later reports repeat the same verdict.",
    "SHD-12 weeks: planned = every (game, snapshot type) with a status row, read at its latest "
    "status; infrastructure misses = missed_not_run and missed_error.",
    "Settled results (SHD-13) are for counted positions: won when the bought side settled, lost "
    "otherwise; not_binary and not yet settled are counted apart. They are noise.",
)


@dataclass(frozen=True)
class StoreView:
    """The store tables the report reads, read once."""

    prices: list[dict[str, Any]]
    closes: dict[tuple[str, str, dt.datetime, str], dict[str, Any]]
    latest_status: dict[tuple[str, str], dict[str, Any]]
    close_mids: dict[tuple[str, str], float]
    results: dict[str, str]
    manifest_lines: int
    manifest_last_sha256: str | None


def _rows(df: pl.DataFrame) -> list[dict[str, Any]]:
    return [] if df.is_empty() else df.to_dicts()


def latest_status(
    status_rows: Iterable[Mapping[str, Any]],
) -> dict[tuple[str, str], dict[str, Any]]:
    """SHD-23: each snapshot's latest SHD-12 status row, by written_at."""
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for r in sorted(status_rows, key=lambda r: r["written_at"]):
        out[(str(r["game_id"]), str(r["snapshot_type"]))] = dict(r)
    return out


def _manifest_tail(vdir: Path) -> tuple[int, str | None]:
    m = vdir / MANIFEST
    if not m.exists():
        return 0, None
    lines = m.read_bytes().decode("utf-8").split("\n")[:-1]
    if not lines:
        return 0, None
    return len(lines), hashlib.sha256(lines[-1].encode("utf-8")).hexdigest()


def read_store(vdir: Path) -> StoreView:
    """Read the tables the report needs. Read-only: parquet reads and the manifest bytes."""
    n_lines, last_sha = _manifest_tail(vdir)
    latest = latest_status(_rows(read_table(vdir, "snapshot_status")))
    closes: dict[tuple[str, str, dt.datetime, str], dict[str, Any]] = {}
    for r in sorted(_rows(read_table(vdir, "closes")), key=lambda r: r["written_at"]):
        key = (str(r["game_id"]), str(r["snapshot_type"]), r["taken_ts"], str(r["ticker"]))
        closes.setdefault(key, r)  # first written close wins; closes are written once
    mids: dict[tuple[str, str], float] = {}
    for r in _rows(read_table(vdir, "snapshots")):
        if r["snapshot_type"] != CLOSE_BOOK:
            continue
        st = latest.get((str(r["game_id"]), CLOSE_BOOK))
        if st is None or st["status"] not in CLV_STATUSES or st["taken_ts"] != r["taken_ts"]:
            continue
        if r.get("yes_bid_cc") is None or r.get("yes_ask_cc") is None:
            continue
        mids[(str(r["game_id"]), str(r["ticker"]))] = (r["yes_bid_cc"] + r["yes_ask_cc"]) / 2
    results: dict[str, str] = {}
    for r in sorted(_rows(read_table(vdir, "results")), key=lambda r: r["written_at"]):
        results.setdefault(str(r["ticker"]), str(r["result_status"]))
    prices = [r for r in _rows(read_table(vdir, "prices")) if r["snapshot_type"] == T24H]
    return StoreView(prices, closes, latest, mids, results, n_lines, last_sha)


# ---- SHD-11 counted positions -------------------------------------------------------------


@dataclass(frozen=True)
class Position:
    """One SHD-11 counted position and what SHD-07 / SHD-24 need from it."""

    pricing_mode: str
    stat: str
    game_id: str
    season: int
    week: int
    kickoff_utc: dt.datetime
    gsis_id: str
    ticker: str
    action: str
    availability: str  # questionable | no_final_report | other
    entry_cc: int
    fee_cc: int
    fee_100_total_cc: int | None
    depth: float | None
    exclusions: tuple[str, ...]
    close_cc: int | None  # C (already flipped for buy_no)
    mid_cc: float | None  # C from the closing mid (flipped for buy_no)
    result: str  # won | lost | not_binary | unsettled

    @property
    def counted(self) -> bool:
        return not self.exclusions

    @property
    def net(self) -> float:
        assert self.close_cc is not None
        return self.close_cc - self.entry_cc - self.fee_cc

    @property
    def gross(self) -> float:
        assert self.close_cc is not None
        return self.close_cc - self.entry_cc


def _availability(flag: Any) -> str:
    return str(flag) if flag in ("questionable", "no_final_report") else "other"


def pick_positions(rows: Iterable[Mapping[str, Any]], tiebreak_ask_cc: int) -> list[dict[str, Any]]:
    """SHD-11: "each player, stat and game counts once. Among that player's T-24h strikes for
    the stat with a would-be buy, the counted one has the largest net edge. Ties go to the ask
    closest to 50c, then the lower X." Grouped per pricing mode and snapshot (taken_ts)."""
    groups: dict[tuple[Any, ...], list[Mapping[str, Any]]] = defaultdict(list)
    for r in rows:
        if (
            r["snapshot_type"] != T24H
            or not r["priced"]
            or r["action"] not in ("buy_yes", "buy_no")
        ):
            continue
        key = (r["pricing_mode"], r["game_id"], r["gsis_id"], r["stat"], r["taken_ts"])
        groups[key].append(r)

    def rank(r: Mapping[str, Any]) -> tuple[float, int, int]:
        yes = r["action"] == "buy_yes"
        edge = float(r["edge_yes"] if yes else r["edge_no"])
        ask = int(r["yes_ask_cc"] if yes else r["no_ask_cc"])
        return (-edge, abs(ask - tiebreak_ask_cc), int(r["x"]))

    picked: list[dict[str, Any]] = []
    for _, g in sorted(groups.items(), key=lambda kv: str(kv[0])):
        best = min(range(len(g)), key=lambda i: rank(g[i]))
        picked.append(dict(g[best]))
    return picked


def build_positions(view: StoreView, params: Params) -> list[Position]:
    """SHD-11 picks with their SHD-07 entry, close and SHD-24 exclusions."""
    sh = params.shadow
    payout = int(sh.shd_07_contract_payout_cc.value)
    out = []
    for r in pick_positions(view.prices, int(sh.shd_11_tiebreak_ask_target_cc.value)):
        yes = r["action"] == "buy_yes"
        why: list[str] = []
        st = view.latest_status.get((str(r["game_id"]), T24H))
        if st is None or st["status"] not in CLV_STATUSES:
            why.append(f"snapshot_status:{'none' if st is None else st['status']}")
        elif st["taken_ts"] != r["taken_ts"]:
            why.append("snapshot_superseded")
        stored = json.loads(r["clv_exclusion_reasons"] or "[]")
        why.extend(w for w in stored if not str(w).startswith("snapshot_status:"))
        close = view.closes.get((str(r["game_id"]), T24H, r["taken_ts"], str(r["ticker"])))
        c_cc: int | None = None
        if close is None:
            why.append("not_closed_yet")
        elif close["close_status"] != "ok":
            why.append(str(close["close_status"]))
        else:
            c_cc = int(close["close_yes_cc"]) if yes else payout - int(close["close_yes_cc"])
        mid = view.close_mids.get((str(r["game_id"]), str(r["ticker"])))
        res = view.results.get(str(r["ticker"]))
        if res is None:
            result = "unsettled"
        elif res == "not_binary":
            result = "not_binary"
        else:
            result = "won" if (res == "yes") == yes else "lost"
        depth = r["no_bid_depth_2c"] if yes else r["yes_bid_depth_2c"]
        out.append(
            Position(
                pricing_mode=str(r["pricing_mode"]),
                stat=str(r["stat"]),
                game_id=str(r["game_id"]),
                season=int(r["season"]),
                week=int(r["week"]),
                kickoff_utc=r["kickoff_utc"],
                gsis_id=str(r["gsis_id"]),
                ticker=str(r["ticker"]),
                action=str(r["action"]),
                availability=_availability(r.get("availability_flag")),
                entry_cc=int(r["yes_ask_cc"] if yes else r["no_ask_cc"]),
                fee_cc=int(r["fee_yes_cc"] if yes else r["fee_no_cc"]),
                fee_100_total_cc=r["fee_yes_100_total_cc" if yes else "fee_no_100_total_cc"],
                depth=None if depth is None else float(depth),
                exclusions=tuple(why),
                close_cc=c_cc,
                mid_cc=None if mid is None else (mid if yes else payout - mid),
                result=result,
            )
        )
    return out


# ---- SHD-09 interval ----------------------------------------------------------------------


def bootstrap_rng(shadow_version: str, market_type: str, week: int) -> np.random.Generator:
    """SHD-09: "B = 10,000 resamples seeded from shadow_version, market type and week"; the
    seed is PRV-07's construction (first 16 hex digits of a SHA-256 key)."""
    key = f"SHD-09|{shadow_version}|{market_type}|{week}"
    return np.random.default_rng(int(hashlib.sha256(key.encode("utf-8")).hexdigest()[:16], 16))


def cluster_bootstrap_means(
    values: Sequence[float], games: Sequence[str], rng: np.random.Generator, b: int
) -> np.ndarray:
    """SHD-09: B bootstrap means, resampling games with replacement (clustered by game)."""
    uniq, inv = np.unique(np.asarray(games, dtype=object).astype(str), return_inverse=True)
    sums = np.bincount(inv, weights=np.asarray(values, dtype=float), minlength=len(uniq))
    counts = np.bincount(inv, minlength=len(uniq)).astype(float)
    idx = rng.integers(0, len(uniq), size=(b, len(uniq)))
    result: np.ndarray = sums[idx].sum(axis=1) / counts[idx].sum(axis=1)
    return result


def naive_se(values: Sequence[float]) -> float | None:
    """BT-06: "standard deviation of per-position CLV / sqrt(n)" (sample sd)."""
    if len(values) < 2:
        return None
    return statistics.stdev(values) / math.sqrt(len(values))


# ---- columns ------------------------------------------------------------------------------


@dataclass
class ColumnStats:
    picked: int = 0
    counted: int = 0
    games: int = 0
    mean_net: float | None = None
    interval: tuple[float, float] | None = None
    interval_note: str = ""
    se: float | None = None
    mean_gross: float | None = None
    mean_mid: float | None = None
    n_mid: int = 0
    mean_net_100: float | None = None
    median_depth: float | None = None
    exclusions: Counter[str] = field(default_factory=Counter)
    unpriced: Counter[str] = field(default_factory=Counter)
    results: Counter[str] = field(default_factory=Counter)


def _mean(xs: Sequence[float]) -> float | None:
    return math.fsum(xs) / len(xs) if xs else None


def column_stats(
    positions: Sequence[Position],
    unpriced_rows: Sequence[Mapping[str, Any]],
    *,
    params: Params,
    shadow_version: str,
    market_type: str,
) -> ColumnStats:
    """SHD-24: one column's figures. CLV figures are in centicents (printed as cents)."""
    sh = params.shadow
    cs = ColumnStats(picked=len(positions))
    for p in positions:
        cs.exclusions.update(p.exclusions)
    for r in unpriced_rows:
        cs.unpriced[str(r["unpriced_reason"])] += 1
    ok = [p for p in positions if p.counted]
    cs.counted, cs.games = len(ok), len({p.game_id for p in ok})
    if not ok:
        return cs
    net = [p.net for p in ok]
    cs.mean_net = _mean(net)
    cs.se = naive_se(net)
    cs.mean_gross = _mean([p.gross for p in ok])
    mids = [p.mid_cc - p.entry_cc - p.fee_cc for p in ok if p.mid_cc is not None]
    cs.n_mid, cs.mean_mid = len(mids), _mean(mids)
    sens_n = float(sh.shd_08_sensitivity_fee_contracts.value)
    sens = [p.gross - p.fee_100_total_cc / sens_n for p in ok if p.fee_100_total_cc is not None]
    cs.mean_net_100 = _mean(sens)
    depths = [p.depth for p in ok if p.depth is not None]
    cs.median_depth = statistics.median(depths) if depths else None
    cs.results.update(p.result for p in ok)
    if cs.games < int(sh.shd_09_min_distinct_games.value):
        cs.interval_note = "interval not reliable"
    else:
        conf = float(sh.shd_09_interval_confidence.value)
        rng = bootstrap_rng(shadow_version, market_type, max(p.week for p in ok))
        means = cluster_bootstrap_means(
            net, [p.game_id for p in ok], rng, int(sh.shd_09_bootstrap_resamples.value)
        )
        tail = (1 - conf) / 2 * 100
        cs.interval = (float(np.percentile(means, tail)), float(np.percentile(means, 100 - tail)))
    return cs


# ---- SHD-12 weeks and SHD-17 progress ------------------------------------------------------


@dataclass(frozen=True)
class WeekMisses:
    season: int
    week: int
    planned: int
    infra: int
    flagged: bool
    excluded: bool


def week_misses(
    latest: Mapping[tuple[str, str], Mapping[str, Any]], params: Params
) -> list[WeekMisses]:
    """SHD-12: "A week whose infrastructure misses exceed 10% of at least 10 planned snapshots
    is flagged. A week whose infrastructure misses exceed 25% is excluded from SHD-17." """
    sh = params.shadow
    flag_share = float(sh.shd_12_week_flag_miss_share.value)
    flag_min = int(sh.shd_12_week_flag_min_planned_snapshots.value)
    excl_share = float(sh.shd_12_week_exclude_miss_share.value)
    planned: Counter[tuple[int, int]] = Counter()
    infra: Counter[tuple[int, int]] = Counter()
    for r in latest.values():
        wk = (int(r["season"]), int(r["week"]))
        planned[wk] += 1
        infra[wk] += r["status"] in INFRA_MISSES
    out = []
    for wk in sorted(planned):
        share = infra[wk] / planned[wk]
        out.append(
            WeekMisses(
                wk[0],
                wk[1],
                planned[wk],
                infra[wk],
                planned[wk] >= flag_min and share > flag_share,
                share > excl_share,
            )
        )
    return out


@dataclass(frozen=True)
class Progress:
    positions: int
    games: int
    verdict: str | None  # continue | stop | None (thresholds not reached)
    lower_bound: float | None
    evaluated_on: tuple[int, int] | None  # (positions, games) of the evaluation set


def shd17_progress(
    positions: Sequence[Position],
    excluded_weeks: set[tuple[int, int]],
    *,
    params: Params,
    shadow_version: str,
    market_type: str,
) -> Progress:
    """SHD-17 on live counted positions outside SHD-12 excluded weeks: progress, and the
    verdict once "a market type first reaches 300 counted positions from at least 20 distinct
    games"."""
    sh = params.shadow
    need_n = int(sh.shd_17_min_counted_positions.value)
    need_g = int(sh.shd_17_min_distinct_games.value)
    ok = [
        p
        for p in positions
        if p.pricing_mode == LIVE and p.counted and (p.season, p.week) not in excluded_weeks
    ]
    games = len({p.game_id for p in ok})
    if len(ok) < need_n or games < need_g:
        return Progress(len(ok), games, None, None, None)
    order = sorted({(p.kickoff_utc, p.game_id) for p in ok})
    by_game: dict[str, list[Position]] = defaultdict(list)
    for p in ok:
        by_game[p.game_id].append(p)
    chosen: list[Position] = []
    for i, (_, gid) in enumerate(order, start=1):
        chosen.extend(by_game[gid])
        if len(chosen) >= need_n and i >= need_g:
            break
    rng = bootstrap_rng(shadow_version, market_type, max(p.week for p in chosen))
    means = cluster_bootstrap_means(
        [p.net for p in chosen],
        [p.game_id for p in chosen],
        rng,
        int(sh.shd_09_bootstrap_resamples.value),
    )
    lb = float(np.percentile(means, float(sh.shd_17_lower_bound_percentile.value) * 100))
    verdict = "continue" if lb > float(sh.shd_17_min_lower_bound_clv_cc.value) else "stop"
    return Progress(len(ok), games, verdict, lb, (len(chosen), len({p.game_id for p in chosen})))


# ---- rendering ----------------------------------------------------------------------------


def _c(cc: float | None) -> str:
    """Centicents as cents, 2 decimals."""
    return "n/a" if cc is None else f"{cc / 100:.2f}"


def _in_column(p: Position, mode: str, split: str | None) -> bool:
    return p.pricing_mode == mode and (split is None or p.availability == split)


def _row_in_column(r: Mapping[str, Any], mode: str, split: str | None) -> bool:
    return r["pricing_mode"] == mode and (
        split is None or _availability(r.get("availability_flag")) == split
    )


def render_report(view: StoreView, *, params: Params, shadow_version: str, now: dt.datetime) -> str:
    """SHD-24: the report's markdown text (no player names: aggregates only)."""
    positions = build_positions(view, params)
    weeks = week_misses(view.latest_status, params)
    excluded = {(w.season, w.week) for w in weeks if w.excluded}
    local = now.astimezone(EASTERN)
    lines = [
        f"# Shadow CLV report {local:%Y-%m-%d} (shadow_version {shadow_version})",
        "",
        f"Generated {now.astimezone(dt.UTC):%Y-%m-%d %H:%M:%S}Z ({local:%a %H:%M} ET). "
        f"Store read: {view.manifest_lines} manifest lines, last line sha256 "
        f"{view.manifest_last_sha256 or 'none'}. Read-only: nothing was written to the store.",
        "",
        "Figures are in cents per contract. Only live rows count toward SHD-17; after_the_fact "
        "rows are shown and never counted (SHD-19).",
        "",
    ]
    if not any(p.counted for p in positions):
        lines += [
            "**No counted position has a valid close yet.** Every count below is zero and every "
            "mean is n/a.",
            "",
        ]
    progress_lines = []
    for mt in MARKET_TYPES:
        mine = [p for p in positions if p.stat == mt]
        unpriced = [r for r in view.prices if r["stat"] == mt and not r["priced"]]
        cols = []
        for label, mode, split in COLUMNS:
            cols.append(
                (
                    label,
                    column_stats(
                        [p for p in mine if _in_column(p, mode, split)],
                        [r for r in unpriced if _row_in_column(r, mode, split)],
                        params=params,
                        shadow_version=shadow_version,
                        market_type=mt,
                    ),
                )
            )
        lines += [f"## {mt}", "", *_table(cols), ""]
        pr = shd17_progress(
            mine, excluded, params=params, shadow_version=shadow_version, market_type=mt
        )
        need_n = int(params.shadow.shd_17_min_counted_positions.value)
        need_g = int(params.shadow.shd_17_min_distinct_games.value)
        text = f"| {mt} | {pr.positions} / {need_n} | {pr.games} / {need_g} | "
        if pr.verdict is None:
            text += "no verdict (thresholds not reached) |"
        else:
            assert pr.evaluated_on is not None
            text += (
                f"**{pr.verdict}**: 5th-percentile lower bound {_c(pr.lower_bound)}c on the "
                f"first {pr.evaluated_on[0]} positions from {pr.evaluated_on[1]} games |"
            )
        progress_lines.append(text)
    no_type = Counter(
        (str(r["pricing_mode"]), str(r["unpriced_reason"]))
        for r in view.prices
        if r["stat"] not in MARKET_TYPES and not r["priced"]
    )
    lines += [
        "## T-24h rows with no market type (unpriced before a series is known)",
        "",
        *(
            [f"- {mode}: {reason} {n}" for (mode, reason), n in sorted(no_type.items())]
            or ["- none"]
        ),
        "",
    ]
    lines += [
        "## SHD-17 progress (live counted positions only)",
        "",
        "| market type | positions | games | verdict |",
        "| --- | --- | --- | --- |",
        *progress_lines,
        "",
        "## SHD-12 weeks",
        "",
        "| season | week | planned | infrastructure misses | flagged | excluded from SHD-17 |",
        "| --- | --- | --- | --- | --- | --- |",
        *[
            f"| {w.season} | {w.week} | {w.planned} | {w.infra} | {'yes' if w.flagged else 'no'} "
            f"| {'yes' if w.excluded else 'no'} |"
            for w in weeks
        ],
        "",
        "## Readings used (open questions for the shadow chat)",
        "",
        *[f"- {r}" for r in READINGS],
        "",
        ATTRIBUTION,
        "",
    ]
    return "\n".join(lines)


def _counter_text(c: Counter[str]) -> str:
    return "; ".join(f"{k} {v}" for k, v in sorted(c.items()) if v) or "none"


def _table(cols: Sequence[tuple[str, ColumnStats]]) -> list[str]:
    head = "| | " + " | ".join(label for label, _ in cols) + " |"
    sep = "| --- |" + " --- |" * len(cols)

    def row(name: str, f: Any) -> str:
        return f"| {name} | " + " | ".join(f(cs) for _, cs in cols) + " |"

    def interval(cs: ColumnStats) -> str:
        if cs.counted == 0:
            return "n/a"
        if cs.interval is None:
            return cs.interval_note
        return f"[{_c(cs.interval[0])}, {_c(cs.interval[1])}]"

    def results(cs: ColumnStats) -> str:
        r = cs.results
        return (
            f"won {r['won']}, lost {r['lost']}, not_binary {r['not_binary']}, "
            f"unsettled {r['unsettled']}"
        )

    return [
        head,
        sep,
        row("would-be positions picked (SHD-11)", lambda cs: str(cs.picked)),
        row("counted positions", lambda cs: str(cs.counted)),
        row("distinct games", lambda cs: str(cs.games)),
        row("mean net CLV (c)", lambda cs: _c(cs.mean_net)),
        row("SHD-09 95% interval (c)", interval),
        row("naive SE (c)", lambda cs: _c(cs.se)),
        row("mean gross CLV (c)", lambda cs: _c(cs.mean_gross)),
        row("mean CLV vs closing mid (c)", lambda cs: f"{_c(cs.mean_mid)} (n {cs.n_mid})"),
        row("mean net CLV, 100-contract fee (c)", lambda cs: _c(cs.mean_net_100)),
        row("median depth at entry (contracts)", lambda cs: _num(cs.median_depth)),
        row("excluded positions by reason", lambda cs: _counter_text(cs.exclusions)),
        row("unpriced T-24h rows by reason", lambda cs: _counter_text(cs.unpriced)),
        row("settled results (noise)", results),
    ]


def _num(x: float | None) -> str:
    return "n/a" if x is None else f"{x:g}"


def report_path(out_dir: Path, now: dt.datetime) -> Path:
    """SHD-24: reports/clv-YYYY-MM-DD.md, dated in Eastern time."""
    return out_dir / f"clv-{now.astimezone(EASTERN):%Y-%m-%d}.md"


def write_report(
    vdir: Path,
    out_dir: Path,
    *,
    now: dt.datetime,
    shadow_version: str,
    params: Params | None = None,
) -> Path:
    """SHD-24: read the store, write the report file (LF, UTF-8). Returns its path."""
    text = render_report(
        read_store(vdir), params=params or load_params(), shadow_version=shadow_version, now=now
    )
    path = report_path(out_dir, now)
    out_dir.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return path
