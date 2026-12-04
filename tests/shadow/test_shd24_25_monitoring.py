"""SHD-24 CLV report and SHD-25 daily health check, on synthetic stores (no real-world facts:
game ids, tickers and player ids below are made up).

SHD-24: "`ge shadow report` reads the live store read-only ... it never writes to the store."
SHD-25: "Once a day, the first tick at or after 09:15 ET writes logs/health-YYYY-MM-DD.md ...
The first line is PASS or FAIL ... FAIL means any of: a missed snapshot not explained by the
market (no series or no open markets), any pricing_error, a freeze mismatch, a verify failure,
a tick that exited with an error, or free disk under 5 GB."
"""

import datetime as dt
import hashlib
import json
import os
import stat
from pathlib import Path
from typing import Any

import polars as pl
import pytest
import yaml

from ge.config import load_params
from ge.shadow import clv_report as cr
from ge.shadow import health as hc
from ge.shadow import monitor as mo
from ge.shadow.freeze import FreezeCheck
from ge.shadow.monitoring_config import MONITORING_PATH, load_monitoring
from ge.shadow.pricing import PRICES_SCHEMA
from ge.shadow.reader import read_table
from ge.shadow.schedule import GameKick
from ge.shadow.store import ShadowStore, verify_store
from ge.shadow.tick import MonitorPaths, TickDeps
from tests.phase0.helpers import normalize_md, spec_text, value_in_source

UTC = dt.UTC
H = dt.timedelta(hours=1)
M = dt.timedelta(minutes=1)
KICK = dt.datetime(2026, 11, 29, 18, 0, tzinfo=UTC)
TAKEN = KICK - 24 * H + 30 * dt.timedelta(seconds=1)
BOOK_TAKEN = KICK - 5 * M
PARAMS = load_params()
MON = load_monitoring()
OK_FREEZE = FreezeCheck(True, "f" * 64, ())
GB = 10**9


class Clock:
    def __init__(self, t: dt.datetime) -> None:
        self.t = t

    def __call__(self) -> dt.datetime:
        self.t += dt.timedelta(microseconds=1)
        return self.t


def _store(root: Path, t: dt.datetime) -> ShadowStore:
    return ShadowStore("0", root=root, base=root, clock=Clock(t))


def _tree(root: Path) -> dict[str, str]:
    """Every file under the store root and its sha256 (incl. the manifest)."""
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


# ---- synthetic rows -----------------------------------------------------------------------


def _price(
    ticker: str,
    *,
    game: str = "G01",
    week: int = 12,
    kick: dt.datetime = KICK,
    taken: dt.datetime | None = None,
    mode: str = "live",
    stat_name: str = "receiving_yards",
    gsis: str = "P01",
    x: int = 50,
    action: str | None = "buy_yes",
    edge: float = 0.08,
    yes_ask: int = 4000,
    no_ask: int = 6100,
    fee: int = 200,
    avail: str | None = None,
    reasons: tuple[str, ...] = (),
    priced: bool = True,
    unpriced_reason: str | None = None,
    priced_at: dt.datetime | None = None,
) -> dict[str, Any]:
    taken = taken or kick - 24 * H + dt.timedelta(seconds=30)
    r: dict[str, Any] = dict.fromkeys(PRICES_SCHEMA)
    yes = action == "buy_yes"
    r.update(
        {
            "game_id": game,
            "season": 2026,
            "week": week,
            "kickoff_utc": kick,
            "snapshot_type": "T-24h",
            "taken_ts": taken,
            "ticker": ticker,
            "stat": stat_name,
            "x": x,
            "gsis_id": gsis,
            "pricing_mode": mode,
            "priced": priced,
            "unpriced_reason": unpriced_reason,
            "action": action if priced else None,
            "edge_yes": edge if yes else -0.2,
            "edge_no": edge if not yes else -0.2,
            "yes_ask_cc": yes_ask,
            "no_ask_cc": no_ask,
            "fee_yes_cc": fee,
            "fee_no_cc": fee,
            "fee_yes_100_total_cc": fee * 100 - 300,
            "fee_no_100_total_cc": fee * 100 - 300,
            "no_bid_depth_2c": 11.0,
            "yes_bid_depth_2c": 22.0,
            "availability_flag": avail,
            "clv_exclusion_reasons": json.dumps(list(reasons)),
            "priced_at": priced_at or taken + M,
        }
    )
    return r


def _snap_row(p: dict[str, Any]) -> dict[str, Any]:
    return {
        k: p[k]
        for k in ("game_id", "season", "week", "kickoff_utc", "snapshot_type", "taken_ts", "ticker")
    } | {"pricing_mode": "live"}


def _status(
    game: str,
    kind: str,
    status: str,
    taken: dt.datetime | None,
    target: dt.datetime,
    *,
    week: int = 12,
    kick: dt.datetime = KICK,
) -> dict[str, Any]:
    return {
        "game_id": game,
        "season": 2026,
        "week": week,
        "kickoff_utc": kick,
        "snapshot_type": kind,
        "status": status,
        "target_ts": target,
        "taken_ts": taken,
        "pricing_mode": "live",
    }


def _close(p: dict[str, Any], status: str = "ok", yes_cc: int | None = 4500) -> dict[str, Any]:
    return {
        "game_id": p["game_id"],
        "season": 2026,
        "week": p["week"],
        "snapshot_type": "T-24h",
        "taken_ts": p["taken_ts"],
        "ticker": p["ticker"],
        "kickoff_utc": p["kickoff_utc"],
        "close_status": status,
        "close_yes_cc": yes_cc if status == "ok" else None,
        "pricing_mode": "live",
    }


def write_game(
    root: Path,
    prices: list[dict[str, Any]],
    *,
    closes: list[dict[str, Any]] = (),  # type: ignore[assignment]
    statuses: list[dict[str, Any]] | None = None,
    book: dict[str, tuple[int, int]] | None = None,
    results: dict[str, str] | None = None,
) -> None:
    """One game's capture, prices, closes and results, written through the real store."""
    p0 = prices[0]
    kick, taken, game, week = p0["kickoff_utc"], p0["taken_ts"], p0["game_id"], p0["week"]
    s = _store(root, taken)
    s.append("snapshots", [_snap_row(p) for p in prices], season=2026, week=week)
    target = kick - 24 * H
    for st in statuses or [_status(game, "T-24h", "ok", taken, target, week=week, kick=kick)]:
        s.append("snapshot_status", [st], season=2026, week=week)
    if book:
        sb = _store(root, kick - 5 * M)
        rows = [
            {
                "game_id": game,
                "season": 2026,
                "week": week,
                "kickoff_utc": kick,
                "snapshot_type": "T-close-book",
                "taken_ts": kick - 5 * M,
                "ticker": t,
                "yes_bid_cc": b,
                "yes_ask_cc": a,
                "pricing_mode": "live",
            }
            for t, (b, a) in book.items()
        ]
        sb.append("snapshots", rows, season=2026, week=week)
        sb.append(
            "snapshot_status",
            [_status(game, "T-close-book", "ok", kick - 5 * M, kick - 5 * M, week=week, kick=kick)],
            season=2026,
            week=week,
        )
    s2 = _store(root, taken + 2 * M)
    s2.append("prices", pl.DataFrame(prices, schema=PRICES_SCHEMA), season=2026, week=week)
    s3 = _store(root, kick + 2 * H)
    if closes:
        s3.append("closes", list(closes), season=2026, week=week)
    if results:
        s3.append(
            "results",
            [
                {"ticker": t, "game_id": game, "result_status": v, "pricing_mode": "live"}
                for t, v in results.items()
            ],
            season=2026,
            week=week,
        )


def _view(root: Path) -> cr.StoreView:
    return cr.read_store(root / "v0")


# ---- config ---------------------------------------------------------------------------------


def test_monitoring_constants_quote_the_spec_word_for_word() -> None:
    text = normalize_md(spec_text())
    data = yaml.safe_load(MONITORING_PATH.read_text(encoding="utf-8"))
    entries = [(g, n, e) for g, grp in data.items() for n, e in grp.items()]
    assert len(entries) == 5
    for g, n, e in entries:
        assert normalize_md(e["source"]) in text, f"{g}.{n}: source not verbatim"
        assert e["status"] in ("initial", "fitted")
        assert e["spec_id"] in ("SHD-24", "SHD-25")
        v = e["value"]
        ok = (v in e["source"]) if isinstance(v, str) else value_in_source(v, e["source"])
        assert ok, f"{g}.{n}: value {v!r} not in its source"


def test_monitoring_config_is_strict(tmp_path: Path) -> None:
    data = yaml.safe_load(MONITORING_PATH.read_text(encoding="utf-8"))
    data["health"]["extra_key"] = data["health"]["shd_25_lookback_hours"]
    p = tmp_path / "m.yaml"
    p.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(ValueError, match=r"(?i)extra"):
        load_monitoring(p)


def test_monitoring_values() -> None:
    assert MON.health.shd_25_health_et_minute_of_day.value == 9 * 60 + 15
    assert MON.health.shd_25_lookback_hours.value == 24
    assert MON.health.shd_25_lookahead_hours.value == 24
    assert MON.health.shd_25_min_free_disk_gb.value == 5
    assert MON.report.shd_24_report_weekday.value == "Tuesday"


# ---- SHD-11 picks ----------------------------------------------------------------------------


def test_pick_largest_net_edge_then_ask_nearest_50c_then_lower_x() -> None:
    rows = [
        _price("A", x=40, edge=0.07),
        _price("B", x=50, edge=0.09),
        _price("C", x=60, edge=0.05),
        _price("D", x=70, action=None),  # no would-be buy
    ]
    assert [r["ticker"] for r in cr.pick_positions(rows, 5000)] == ["B"]
    tie = [
        _price("A", x=40, edge=0.08, yes_ask=3000),
        _price("B", x=50, edge=0.08, yes_ask=5300),
        _price("C", x=60, edge=0.08, yes_ask=4800),
    ]
    assert [r["ticker"] for r in cr.pick_positions(tie, 5000)] == ["C"]
    tie2 = [_price("A", x=60, edge=0.08, yes_ask=4800), _price("B", x=50, edge=0.08, yes_ask=5200)]
    assert [r["ticker"] for r in cr.pick_positions(tie2, 5000)] == ["B"]


def test_one_position_per_player_stat_game_and_mode() -> None:
    rows = [
        _price("A", gsis="P01"),
        _price("B", gsis="P02"),
        _price("C", gsis="P01", stat_name="receptions"),
        _price("D", gsis="P01", mode="after_the_fact"),
        _price("E", gsis="P01", game="G02"),
    ]
    assert len(cr.pick_positions(rows, 5000)) == 5


def test_t90m_rows_never_count() -> None:
    r = _price("A")
    r["snapshot_type"] = "T-90m"
    assert cr.pick_positions([r], 5000) == []


# ---- SHD-07 CLV, exclusions, latest status ---------------------------------------------------


def test_clv_net_gross_and_mid_for_yes_and_no(tmp_path: Path) -> None:
    yes = _price("Y", gsis="P01")
    no = _price("N", gsis="P02", action="buy_no", no_ask=6100)
    write_game(
        tmp_path,
        [yes, no],
        closes=[_close(yes, yes_cc=4500), _close(no, yes_cc=3000)],
        book={"Y": (4400, 4600), "N": (3000, 3200)},
        results={"Y": "yes", "N": "yes"},
    )
    pos = {p.ticker: p for p in cr.build_positions(_view(tmp_path), PARAMS)}
    y, n = pos["Y"], pos["N"]
    assert y.counted and n.counted
    assert (y.entry_cc, y.close_cc, y.net, y.gross) == (4000, 4500, 300, 500)
    assert y.mid_cc == 4500
    # Buy NO: E = no_ask, C = 100c - closing YES price.
    assert (n.entry_cc, n.close_cc, n.net) == (6100, 7000, 700)
    assert n.mid_cc == 10_000 - 3100
    assert y.depth == 11.0 and n.depth == 22.0  # the side the buy takes from
    assert (y.result, n.result) == ("won", "lost")


@pytest.mark.parametrize("status", ["no_trade", "stale", "ambiguous_last_trade"])
def test_close_status_excludes_and_is_counted(tmp_path: Path, status: str) -> None:
    p = _price("A")
    write_game(tmp_path, [p], closes=[_close(p, status)])
    (pos,) = cr.build_positions(_view(tmp_path), PARAMS)
    assert pos.exclusions == (status,)
    cs = cr.column_stats([pos], [], params=PARAMS, shadow_version="0", market_type="x")
    assert (cs.counted, cs.exclusions[status]) == (0, 1)


def test_not_closed_yet_and_weather_flag_are_exclusions(tmp_path: Path) -> None:
    a = _price("A", gsis="P01")
    b = _price("B", gsis="P02", reasons=("weather_flag",))
    write_game(tmp_path, [a, b], closes=[_close(b)])
    pos = {p.ticker: p for p in cr.build_positions(_view(tmp_path), PARAMS)}
    assert pos["A"].exclusions == ("not_closed_yet",)
    assert pos["B"].exclusions == ("weather_flag",)


def test_latest_snapshot_status_excludes_a_snapshot_later_marked_invalid(tmp_path: Path) -> None:
    p = _price("A")
    target = KICK - 24 * H
    write_game(
        tmp_path,
        [p],
        closes=[_close(p)],
        statuses=[
            _status("G01", "T-24h", "ok", p["taken_ts"], target),
            _status("G01", "T-24h", "invalid_kickoff_moved", p["taken_ts"], target),
        ],
    )
    (pos,) = cr.build_positions(_view(tmp_path), PARAMS)
    assert pos.exclusions == ("snapshot_status:invalid_kickoff_moved",)
    # and the stored reasons from pricing time (ok then) are not what decides
    later_ok = tmp_path / "b"
    write_game(
        later_ok,
        [p],
        closes=[_close(p)],
        statuses=[
            _status("G01", "T-24h", "ok_late", p["taken_ts"], target),
        ],
    )
    (pos2,) = cr.build_positions(_view(later_ok), PARAMS)
    assert pos2.counted


def test_unpriced_rows_are_counted_by_reason(tmp_path: Path) -> None:
    rows = [
        _price("A"),
        _price("B", gsis="P02", priced=False, unpriced_reason="too_few_stint_games"),
        _price("C", gsis="P03", priced=False, unpriced_reason="out"),
    ]
    write_game(tmp_path, rows, closes=[_close(rows[0])])
    text = cr.render_report(_view(tmp_path), params=PARAMS, shadow_version="0", now=KICK + 48 * H)
    assert "out 1; too_few_stint_games 1" in text
    assert "## T-24h rows with no market type (unpriced before a series is known)\n\n- none" in text


def test_rows_with_no_market_type_are_listed(tmp_path: Path) -> None:
    rows = [_price("A"), _price("B", gsis="P02", priced=False, unpriced_reason="series_missing")]
    rows[1]["stat"] = None
    write_game(tmp_path, rows, closes=[_close(rows[0])])
    text = cr.render_report(_view(tmp_path), params=PARAMS, shadow_version="0", now=KICK)
    assert "- live: series_missing 1" in text


# ---- SHD-09 interval and SHD-17 ------------------------------------------------------------


def _pos(game: str, net: int, *, mode: str = "live", week: int = 12, i: int = 0) -> cr.Position:
    return cr.Position(
        pricing_mode=mode,
        stat="receptions",
        game_id=game,
        season=2026,
        week=week,
        kickoff_utc=KICK + dt.timedelta(hours=int(game[1:])),
        gsis_id=f"P{i}",
        ticker=f"{game}-{i}",
        action="buy_yes",
        availability="other",
        entry_cc=4000,
        fee_cc=0,
        fee_100_total_cc=None,
        depth=1.0,
        exclusions=(),
        close_cc=4000 + net,
        mid_cc=None,
        result="unsettled",
    )


def test_fewer_than_20_games_shows_interval_not_reliable() -> None:
    ps = [_pos(f"G{g:02d}", 100) for g in range(19)]
    cs = cr.column_stats(ps, [], params=PARAMS, shadow_version="0", market_type="receptions")
    assert cs.interval is None and cs.interval_note == "interval not reliable"


def test_interval_is_deterministic_and_brackets_the_mean() -> None:
    ps = [_pos(f"G{g:02d}", 100 + 37 * (g % 5) - 60, i=j) for g in range(25) for j in range(3)]
    a = cr.column_stats(ps, [], params=PARAMS, shadow_version="0", market_type="receptions")
    b = cr.column_stats(ps, [], params=PARAMS, shadow_version="0", market_type="receptions")
    assert a.interval == b.interval and a.interval is not None
    assert a.mean_net is not None
    assert a.interval[0] <= a.mean_net <= a.interval[1]
    assert a.se is not None and a.se > 0


def test_bootstrap_seed_depends_on_version_market_type_and_week() -> None:
    draws = {
        key: cr.bootstrap_rng(*key).integers(0, 10**9)
        for key in [
            ("0", "receptions", 12),
            ("1", "receptions", 12),
            ("0", "rushing_yards", 12),
            ("0", "receptions", 13),
        ]
    }
    assert len(set(draws.values())) == 4


def test_after_the_fact_never_counts_toward_shd17() -> None:
    ps = [_pos(f"G{g:02d}", 500, mode="after_the_fact", i=j) for g in range(30) for j in range(12)]
    pr = cr.shd17_progress(ps, set(), params=PARAMS, shadow_version="0", market_type="receptions")
    assert (pr.positions, pr.games, pr.verdict) == (0, 0, None)


def test_verdict_only_once_300_positions_from_20_games() -> None:
    few_games = [_pos(f"G{g:02d}", 500, i=j) for g in range(19) for j in range(20)]
    pr = cr.shd17_progress(few_games, set(), params=PARAMS, shadow_version="0", market_type="r")
    assert pr.positions == 380 and pr.games == 19 and pr.verdict is None
    few_pos = [_pos(f"G{g:02d}", 500, i=0) for g in range(40)]
    pr = cr.shd17_progress(few_pos, set(), params=PARAMS, shadow_version="0", market_type="r")
    assert pr.verdict is None


def test_verdict_is_fixed_at_the_first_reaching_games() -> None:
    first = [_pos(f"G{g:02d}", 300, i=j) for g in range(20) for j in range(15)]  # 300 / 20
    pr = cr.shd17_progress(first, set(), params=PARAMS, shadow_version="0", market_type="r")
    assert pr.verdict == "continue" and pr.evaluated_on == (300, 20)
    later = first + [_pos(f"G{g:02d}", -900, i=j) for g in range(20, 40) for j in range(15)]
    pr2 = cr.shd17_progress(later, set(), params=PARAMS, shadow_version="0", market_type="r")
    assert (pr2.verdict, pr2.lower_bound, pr2.evaluated_on) == (
        pr.verdict,
        pr.lower_bound,
        pr.evaluated_on,
    )
    assert pr2.positions == 600


def test_negative_clv_stops() -> None:
    ps = [_pos(f"G{g:02d}", -100, i=j) for g in range(20) for j in range(15)]
    pr = cr.shd17_progress(ps, set(), params=PARAMS, shadow_version="0", market_type="r")
    assert pr.verdict == "stop"


def test_shd12_excluded_weeks_leave_shd17() -> None:
    ps = [_pos("G01", 100, week=12), _pos("G02", 100, week=13, i=1)]
    pr = cr.shd17_progress(ps, {(2026, 12)}, params=PARAMS, shadow_version="0", market_type="r")
    assert pr.positions == 1


def test_shd12_week_flags() -> None:
    t = KICK
    latest = {
        (f"G{i}", "T-24h"): {"season": 2026, "week": 12, "status": "ok", "target_ts": t}
        for i in range(8)
    }
    latest |= {
        (f"G{i}", "T-90m"): {"season": 2026, "week": 12, "status": "missed_not_run", "target_ts": t}
        for i in range(3)
    }
    (w,) = cr.week_misses(latest, PARAMS)
    assert (w.planned, w.infra, w.flagged, w.excluded) == (11, 3, True, True)


# ---- the whole report ----------------------------------------------------------------------


def test_empty_store_report_runs_and_says_so(tmp_path: Path) -> None:
    out = tmp_path / "reports"
    path = cr.write_report(tmp_path / "v0", out, now=KICK, shadow_version="0")
    text = path.read_text(encoding="utf-8")
    assert path.name == "clv-2026-11-29.md"
    assert "No counted position has a valid close yet" in text
    assert "| receptions | 0 / 300 | 0 / 20 | no verdict" in text
    assert not (tmp_path / "v0").exists()  # nothing created in the store


def test_report_never_writes_to_the_store(tmp_path: Path) -> None:
    root = tmp_path / "store"
    p = _price("A")
    write_game(root, [p], closes=[_close(p)], results={"A": "yes"})
    before = _tree(root)
    assert verify_store(root, "0") == []
    path = cr.write_report(root / "v0", tmp_path / "out", now=KICK + 3 * H, shadow_version="0")
    assert _tree(root) == before
    assert verify_store(root, "0") == []
    text = path.read_text(encoding="utf-8")
    assert "| counted positions | 1 | 0 | 0 | 1 | 0 |" in text
    assert "| mean net CLV (c) | 3.00 |" in text
    assert "Data: nflverse" in text


def test_report_splits_live_rows_by_injury_status(tmp_path: Path) -> None:
    rows = [
        _price("A", gsis="P01", avail="questionable"),
        _price("B", gsis="P02", avail="no_final_report"),
        _price("C", gsis="P03"),
        _price("D", gsis="P04", mode="after_the_fact"),
    ]
    write_game(tmp_path, rows, closes=[_close(r) for r in rows])
    text = cr.render_report(_view(tmp_path), params=PARAMS, shadow_version="0", now=KICK)
    assert "| counted positions | 3 | 1 | 1 | 1 | 1 |" in text


# ---- health check --------------------------------------------------------------------------

NOW = dt.datetime(2026, 11, 30, 14, 20, tzinfo=UTC)  # Mon 09:20 EST


def _health(root: Path, **kw: Any) -> hc.HealthResult:
    args: dict[str, Any] = {
        "store_root": root,
        "version": "0",
        "now": NOW,
        "kicks": [],
        "freeze_root": root,
        "ledger_dir": root / "logs",
        "mon": MON,
        "disk_free": lambda p: 50 * GB,
        "freeze_check": lambda: OK_FREEZE,
    }
    args.update(kw)
    return hc.build_health(**args)


def _clean_day(root: Path) -> None:
    """A game whose T-24h was taken ok inside the window, priced live without errors."""
    kick = NOW + 4 * H
    p = _price("A", kick=kick, taken=kick - 24 * H + M, priced_at=kick - 24 * H + 2 * M)
    write_game(root, [p])


def _job(root: Path, job: str, outcome: str, ts: dt.datetime) -> None:
    _store(root, ts).append(
        "job_runs",
        [{"job": job, "run_ts": ts, "outcome": outcome, "detail": "x", "pricing_mode": "live"}],
        season=2026,
        week=0,
    )


def test_a_clean_day_passes(tmp_path: Path) -> None:
    _clean_day(tmp_path)
    res = _health(tmp_path)
    assert res.passed and res.reasons == ()
    lines = res.text.split("\n")
    assert lines[0] == "PASS" and lines[1] == "Reasons: none"
    assert "ticks run: not recorded" in res.text
    assert "requests: not recorded" in res.text


def test_missed_snapshot_not_explained_by_the_market_fails(tmp_path: Path) -> None:
    _clean_day(tmp_path)
    t = NOW - 2 * H
    _store(tmp_path, NOW - H).append(
        "snapshot_status",
        [_status("G09", "T-90m", "missed_not_run", None, t, kick=t + 90 * M)],
        season=2026,
        week=12,
    )
    res = _health(tmp_path)
    assert res.text.split("\n")[0] == "FAIL"
    assert "missed snapshot(s) not explained by the market" in res.text.split("\n")[1]
    assert "G09 T-90m: missed_not_run" in res.text


def test_missed_no_markets_is_explained(tmp_path: Path) -> None:
    _clean_day(tmp_path)
    t = NOW - 2 * H
    _store(tmp_path, NOW - H).append(
        "snapshot_status",
        [_status("G09", "T-90m", "missed_no_markets", None, t, kick=t + 90 * M)],
        season=2026,
        week=12,
    )
    assert _health(tmp_path).passed


def test_a_miss_outside_the_window_does_not_count(tmp_path: Path) -> None:
    _clean_day(tmp_path)
    t = NOW - 30 * H
    _store(tmp_path, NOW - 29 * H).append(
        "snapshot_status",
        [_status("G09", "T-90m", "missed_not_run", None, t, kick=t + 90 * M)],
        season=2026,
        week=12,
    )
    assert _health(tmp_path).passed


def test_pricing_error_fails(tmp_path: Path) -> None:
    kick = NOW + 4 * H
    p = _price(
        "A",
        kick=kick,
        taken=kick - 24 * H + M,
        priced=False,
        unpriced_reason="pricing_error",
        priced_at=kick - 24 * H + 2 * M,
    )
    write_game(tmp_path, [p])
    res = _health(tmp_path)
    assert not res.passed and "pricing_error in 1 snapshot(s)" in res.reasons


def test_freeze_mismatch_fails(tmp_path: Path) -> None:
    _clean_day(tmp_path)
    bad = FreezeCheck(False, "f" * 64, ("uv.lock: sha256 differs",))
    res = _health(tmp_path, freeze_check=lambda: bad)
    assert not res.passed and "freeze mismatch" in res.reasons
    assert "uv.lock: sha256 differs" in res.text


def test_a_price_run_with_freeze_not_ok_fails(tmp_path: Path) -> None:
    _clean_day(tmp_path)
    _store(tmp_path, NOW - H).append(
        "price_runs",
        [
            {
                "run_ts": NOW - H,
                "freeze_ok": False,
                "n_past_kickoff": 0,
                "n_unreadable": 0,
                "n_pricing_deferred": 0,
                "pricing_mode": "live",
            }
        ],
        season=2026,
        week=0,
    )
    assert "freeze mismatch" in _health(tmp_path).reasons


def test_verify_failure_fails(tmp_path: Path) -> None:
    _clean_day(tmp_path)
    side = next((tmp_path / "v0" / "prices").rglob("content.sha256"))
    os.chmod(side, stat.S_IREAD | stat.S_IWRITE)
    side.write_text("0" * 64 + "\n", encoding="ascii", newline="\n")
    res = _health(tmp_path)
    assert res.reasons == ("store verify failed",)
    assert "content.sha256 differs from the file" in res.text


def test_a_corrupt_part_still_writes_a_fail_file(tmp_path: Path) -> None:
    _clean_day(tmp_path)
    part = next((tmp_path / "v0" / "prices").rglob("part.parquet"))
    os.chmod(part, stat.S_IREAD | stat.S_IWRITE)
    part.write_bytes(part.read_bytes() + b"x")
    res = _health(tmp_path)
    assert res.text.split("\n")[0] == "FAIL"
    assert "store verify failed" in res.reasons
    assert "store tables unreadable: prices" in res.reasons


def test_tick_error_in_job_runs_fails(tmp_path: Path) -> None:
    _clean_day(tmp_path)
    _job(tmp_path, "tick", "error", NOW - 3 * H)
    assert "a tick exited with an error" in _health(tmp_path).reasons


def test_tick_error_in_the_ledger_fails_and_counts_are_read(tmp_path: Path) -> None:
    _clean_day(tmp_path)
    logs = tmp_path / "logs"
    hc.append_tick_run(logs, hc.TickRun(NOW - 30 * H, NOW - 30 * H, "ok", 99, 9))
    hc.append_tick_run(logs, hc.TickRun(NOW - 2 * H, NOW - 2 * H + M, "ok", 40, 2))
    res = _health(tmp_path)
    assert res.passed
    assert "- ticks run: 1\n" in res.text and "requests: 40\n" in res.text
    assert "HTTP 429 responses: 2\n" in res.text
    hc.append_tick_run(logs, hc.TickRun(NOW - H, NOW - H, "error", 3, 0, "Boom: x"))
    res = _health(tmp_path)
    assert "a tick exited with an error" in res.reasons
    assert "requests: 43" in res.text


def test_a_partial_ledger_says_so(tmp_path: Path) -> None:
    _clean_day(tmp_path)
    hc.append_tick_run(tmp_path / "logs", hc.TickRun(NOW - 2 * H, NOW - 2 * H, "ok", 5, 0))
    assert "earlier ticks not recorded" in _health(tmp_path).text


@pytest.mark.parametrize(("free", "passed"), [(5 * GB - 1, False), (5 * GB, True)])
def test_free_disk_under_5_gb_fails(tmp_path: Path, free: int, passed: bool) -> None:
    _clean_day(tmp_path)
    res = _health(tmp_path, disk_free=lambda p: free)
    assert res.passed is passed
    assert res.text.split("\n")[0] == ("PASS" if passed else "FAIL")


def test_next_24h_targets_by_game_id_and_kind(tmp_path: Path) -> None:
    kicks = [
        GameKick("G50", 2026, 13, NOW + 20 * H),
        GameKick("G51", 2026, 13, NOW + 60 * H),
    ]
    text = _health(tmp_path, kicks=kicks).text
    assert "G50 T-90m" in text and "G50 T-close-book" in text
    assert "G50 T-24h" not in text  # its target (now - 4 h) is past
    assert "G51" not in text.split("next 24 hours")[1]


def test_monitor_failures_are_reported_next_day(tmp_path: Path) -> None:
    _clean_day(tmp_path)
    _job(tmp_path, "health", "error", NOW - 23 * H)
    text = _health(tmp_path).text
    assert "- health " in text


def test_health_never_writes_to_the_store_and_files_mirror(tmp_path: Path) -> None:
    root = tmp_path / "store"
    _clean_day(root)
    before = _tree(root)
    res = _health(root)
    path = hc.write_health(res, tmp_path / "logs", hc.health_slot(NOW, 555))
    assert _tree(root) == before and verify_store(root, "0") == []
    assert path.name == "health-2026-11-30.md"
    latest = tmp_path / "logs" / "health-latest.md"
    assert latest.read_bytes() == path.read_bytes()
    assert b"\r\n" not in path.read_bytes()


# ---- once a day, once a Tuesday (America/New_York, DST) -----------------------------------


def _et(y: int, mo_: int, d: int, h: int, mi: int) -> dt.datetime:
    from ge.store.known_at import EASTERN

    return dt.datetime(y, mo_, d, h, mi, tzinfo=EASTERN).astimezone(UTC)


def test_health_slot_across_dst() -> None:
    # 2026-11-01: EDT -> EST. 09:15 EST = 14:15Z; the day before, 09:15 EDT = 13:15Z.
    assert hc.health_slot(_et(2026, 11, 1, 9, 20), 555) == dt.datetime(
        2026, 11, 1, 14, 15, tzinfo=UTC
    )
    assert hc.health_slot(_et(2026, 10, 31, 9, 20), 555) == dt.datetime(
        2026, 10, 31, 13, 15, tzinfo=UTC
    )
    # 2027-03-14: EST -> EDT. 09:15 EDT = 13:15Z.
    assert hc.health_slot(_et(2027, 3, 14, 9, 15), 555) == dt.datetime(
        2027, 3, 14, 13, 15, tzinfo=UTC
    )
    # 13:30Z on 2026-11-01 is 08:30 EST: the slot is still the day before.
    assert hc.health_slot(dt.datetime(2026, 11, 1, 13, 30, tzinfo=UTC), 555) == dt.datetime(
        2026, 10, 31, 13, 15, tzinfo=UTC
    )


def test_health_due_once_per_et_day() -> None:
    ran = _et(2026, 10, 31, 9, 16)
    assert mo.health_due(_et(2026, 10, 31, 9, 15), None, 555)
    assert not mo.health_due(_et(2026, 10, 31, 9, 14), _et(2026, 10, 30, 9, 15), 555)
    assert not mo.health_due(_et(2026, 10, 31, 23, 0), ran, 555)
    # next day across the DST change: 08:30 EST not yet, 09:15 EST yes
    assert not mo.health_due(_et(2026, 11, 1, 8, 30), ran, 555)
    assert mo.health_due(_et(2026, 11, 1, 9, 15), ran, 555)


def test_report_due_only_on_tuesday_after_the_settle() -> None:
    kw = {"weekday": "Tuesday", "settle_minute": 540}
    tue = _et(2026, 12, 8, 9, 5)
    settled = _et(2026, 12, 8, 9, 1)
    assert mo.report_due(tue, None, settled, **kw)
    assert not mo.report_due(tue, None, _et(2026, 12, 7, 9, 1), **kw)  # today's settle not run
    assert not mo.report_due(_et(2026, 12, 8, 8, 59), None, _et(2026, 12, 7, 9, 1), **kw)
    assert not mo.report_due(_et(2026, 12, 7, 10, 0), None, _et(2026, 12, 7, 9, 1), **kw)  # Mon
    assert not mo.report_due(_et(2026, 12, 9, 10, 0), None, settled, **kw)  # Wed
    assert not mo.report_due(_et(2026, 12, 8, 15, 0), _et(2026, 12, 8, 9, 6), settled, **kw)
    assert mo.report_due(
        _et(2026, 12, 15, 9, 30), _et(2026, 12, 8, 9, 6), _et(2026, 12, 15, 9, 1), **kw
    )


def test_report_slot_across_dst() -> None:
    # Tue 2026-10-27 (EDT): 09:00 = 13:00Z. Tue 2026-11-03 (EST): 09:00 = 14:00Z.
    assert mo.report_slot(dt.datetime(2026, 10, 27, 13, 30, tzinfo=UTC), "Tuesday", 540) == (
        dt.datetime(2026, 10, 27, 13, 0, tzinfo=UTC)
    )
    assert mo.report_slot(dt.datetime(2026, 11, 3, 13, 30, tzinfo=UTC), "Tuesday", 540) is None
    assert mo.report_slot(dt.datetime(2026, 11, 3, 14, 0, tzinfo=UTC), "Tuesday", 540) == (
        dt.datetime(2026, 11, 3, 14, 0, tzinfo=UTC)
    )
    # 2027-03-16 (EDT again): 13:00Z
    assert mo.report_slot(dt.datetime(2027, 3, 16, 13, 0, tzinfo=UTC), "Tuesday", 540) == (
        dt.datetime(2027, 3, 16, 13, 0, tzinfo=UTC)
    )


# ---- in the tick ---------------------------------------------------------------------------


def _tick_deps(root: Path, now: dt.datetime) -> TickDeps:
    def no_raw(season: int) -> tuple[pl.DataFrame, dt.datetime]:
        raise FileNotFoundError

    clock = Clock(now)
    return TickDeps(
        store=ShadowStore("0", root=root, base=root, clock=clock),
        kalshi=None,
        clock=clock,
        season=2026,
        raw_schedules=no_raw,
        pull_schedules=lambda s: pl.DataFrame(),
        mapper_factory=lambda s, t: None,  # type: ignore[arg-type,return-value]
        code_commit="abc",
    )


def _paths(tmp_path: Path) -> MonitorPaths:
    from ge.config import REPO_ROOT

    return MonitorPaths(tmp_path / "reports", tmp_path / "logs", REPO_ROOT)


def test_run_monitors_once_per_slot_and_records_job_runs(tmp_path: Path) -> None:
    root = tmp_path / "store"
    tue = _et(2026, 12, 8, 9, 20)
    _job(root, "settle", "ok", _et(2026, 12, 8, 9, 0))
    deps = _tick_deps(root, tue)
    out = mo.run_monitors(deps, _paths(tmp_path))
    assert out["report"] == "ok clv-2026-12-08.md"
    assert out["health"].endswith("health-2026-12-08.md")
    assert (tmp_path / "reports" / "clv-2026-12-08.md").exists()
    assert (tmp_path / "logs" / "health-latest.md").exists()
    assert mo.run_monitors(_tick_deps(root, tue + 5 * M), _paths(tmp_path)) == {}
    jr = read_table(root / "v0", "job_runs")
    assert sorted(jr["job"].to_list()) == ["health", "report", "settle"]
    assert verify_store(root, "0") == []


def test_a_failing_report_is_a_job_runs_row_and_never_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "store"
    tue = _et(2026, 12, 8, 9, 20)
    _job(root, "settle", "ok", _et(2026, 12, 8, 9, 0))

    def boom(*a: Any, **k: Any) -> Path:
        raise RuntimeError("report broke")

    monkeypatch.setattr(cr, "write_report", boom)
    monkeypatch.setattr(hc, "build_health", boom)
    out = mo.run_monitors(_tick_deps(root, tue), _paths(tmp_path))
    assert out == {"report": "error RuntimeError", "health": "error RuntimeError"}
    jr = read_table(root / "v0", "job_runs").filter(pl.col("outcome") == "error")
    assert sorted(jr["job"].to_list()) == ["health", "report"]
    assert set(jr["detail"].to_list()) == {"RuntimeError: report broke"}
    # not retried in the same slot
    assert mo.run_monitors(_tick_deps(root, tue + 5 * M), _paths(tmp_path)) == {}


def test_live_deps_carries_monitor_paths() -> None:
    import inspect

    from ge.shadow import tick

    assert "monitor=MonitorPaths(" in inspect.getsource(tick.live_deps)
