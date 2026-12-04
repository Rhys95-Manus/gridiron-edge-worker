"""SHD-25 daily health check: reads the store read-only, renders logs/health-YYYY-MM-DD.md.

SHD-25 (sync 16): "Once a day, the first tick at or after 09:15 ET writes
logs/health-YYYY-MM-DD.md and overwrites logs/health-latest.md with the same text, reading the
store read-only. The first line is PASS or FAIL. It covers the 24 hours before it runs: ticks run
and ticks that exited with an error; snapshots planned, ok, ok_late and missed, by kind;
snapshots priced, unpriced by reason and pricing_error, by mode; the freeze check; store verify;
Kalshi requests and 429 responses; and free disk space. It also lists the snapshot targets due
in the next 24 hours. FAIL means any of: a missed snapshot not explained by the market (no series
or no open markets), any pricing_error, a freeze mismatch, a verify failure, a tick that exited
with an error, or free disk under 5 GB."

Ticks run, their requests and their 429 responses are not in the store: a successful tick writes
nothing there. They come from the tick ledger logs/tick_runs.jsonl, one line per tick written by
`ge shadow tick` (session 9A). Before the ledger exists, those fields print "not recorded".

Nothing here writes to the store. Output lists game ids and snapshot kinds only (no names).

Data: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via
nflverse; data license not stated by the source.
"""

from __future__ import annotations

import datetime as dt
import json
import shutil
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import polars as pl

from ge.config import ATTRIBUTION, load_params
from ge.shadow.clv_report import latest_status
from ge.shadow.freeze import FreezeCheck, verify_freeze
from ge.shadow.monitoring_config import MonitoringConfig
from ge.shadow.reader import read_table
from ge.shadow.schedule import GameKick, ShadowWindows, windows
from ge.shadow.store import verify_store
from ge.store.known_at import EASTERN

SPEC_ID = "SHD-25"
LEDGER_NAME = "tick_runs.jsonl"
LATEST_NAME = "health-latest.md"
BYTES_PER_GB = 10**9  # reading: decimal GB (open question, session 9A report)
# SHD-25: "a missed snapshot not explained by the market (no series or no open markets)":
# missed_no_markets is the market's; the other SHD-12 misses are ours or Kalshi's API.
UNEXPLAINED_MISSES = ("missed_not_run", "missed_error", "missed_api_error")
MISS_STATUSES = (*UNEXPLAINED_MISSES, "missed_no_markets")
PRICING_ERROR = "pricing_error"
FREEZE_MISMATCH = "freeze_mismatch"
MONITOR_JOBS = ("report", "health")


# ---- tick ledger --------------------------------------------------------------------------


@dataclass(frozen=True)
class TickRun:
    """One `ge shadow tick` run, as the ledger records it."""

    start: dt.datetime
    end: dt.datetime
    outcome: str  # ok | error
    requests: int
    http_429: int
    detail: str = ""


def append_tick_run(logs_dir: Path, run: TickRun) -> Path:
    """Append one ledger line (UTF-8, LF). Never touches the store."""
    logs_dir.mkdir(parents=True, exist_ok=True)
    rec = asdict(run)
    rec["start"], rec["end"] = run.start.isoformat(), run.end.isoformat()
    path = logs_dir / LEDGER_NAME
    with path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(rec, sort_keys=True) + "\n")
    return path


def read_tick_runs(logs_dir: Path) -> list[TickRun] | None:
    """The ledger's runs, or None when there is no ledger. Unparseable lines are skipped."""
    path = logs_dir / LEDGER_NAME
    if not path.exists():
        return None
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            d = json.loads(line)
            out.append(
                TickRun(
                    dt.datetime.fromisoformat(d["start"]),
                    dt.datetime.fromisoformat(d["end"]),
                    str(d["outcome"]),
                    int(d["requests"]),
                    int(d["http_429"]),
                    str(d.get("detail", "")),
                )
            )
        except (ValueError, KeyError, TypeError):
            continue
    return out


# ---- the check ----------------------------------------------------------------------------


@dataclass(frozen=True)
class HealthResult:
    passed: bool
    reasons: tuple[str, ...]
    text: str


def health_slot(now: dt.datetime, minute_of_day: int) -> dt.datetime:
    """SHD-25: the most recent hh:mm ET at or before now (UTC), DST-safe."""
    local = now.astimezone(EASTERN)
    t = dt.time(minute_of_day // 60, minute_of_day % 60)
    slot = dt.datetime.combine(local.date(), t, tzinfo=EASTERN)
    if slot > local:
        slot = dt.datetime.combine(local.date() - dt.timedelta(days=1), t, tzinfo=EASTERN)
    return slot.astimezone(dt.UTC)


def _in(ts: Any, start: dt.datetime, end: dt.datetime) -> bool:
    return isinstance(ts, dt.datetime) and start <= ts < end


def _rows(df: pl.DataFrame) -> list[dict[str, Any]]:
    return [] if df.is_empty() else df.to_dicts()


def _fmt(ts: dt.datetime) -> str:
    return f"{ts.astimezone(dt.UTC):%Y-%m-%d %H:%M}Z ({ts.astimezone(EASTERN):%a %H:%M} ET)"


def build_health(
    *,
    store_root: Path,
    version: str,
    now: dt.datetime,
    kicks: Sequence[GameKick],
    freeze_root: Path,
    ledger_dir: Path,
    mon: MonitoringConfig,
    windows_cfg: ShadowWindows | None = None,
    disk_free: Callable[[Path], int] | None = None,
    freeze_check: Callable[[], FreezeCheck] | None = None,
) -> HealthResult:
    """SHD-25: the health file's text and verdict. Reads the store, the ledger, the freeze
    files and the disk; writes nothing."""
    h = mon.health
    vdir = store_root / f"v{version}"
    start = now - dt.timedelta(hours=float(h.shd_25_lookback_hours.value))
    ahead = now + dt.timedelta(hours=float(h.shd_25_lookahead_hours.value))
    cfg = windows_cfg or ShadowWindows.from_params(load_params())
    reasons: list[str] = []
    out: list[str] = []
    unreadable: list[str] = []

    def read(table: str) -> list[dict[str, Any]]:
        """A table's rows; a table that cannot be read is reported, never raised."""
        try:
            return _rows(read_table(vdir, table))
        except Exception as exc:
            unreadable.append(f"{table}: {type(exc).__name__}: {exc}"[:300])
            return []

    # ticks
    jr = read("job_runs")
    store_tick_errors = [
        r
        for r in jr
        if r["job"] == "tick" and r["outcome"] == "error" and _in(r["run_ts"], start, now)
    ]
    runs = read_tick_runs(ledger_dir)
    out += ["## Ticks", ""]
    if runs is None:
        out.append("- ticks run: not recorded (no tick ledger logs/tick_runs.jsonl yet)")
        out.append("- ticks that exited with an error (ledger): not recorded")
        req_text = q429_text = "not recorded (no tick ledger yet)"
        ledger_errors = 0
    else:
        mine = [r for r in runs if _in(r.start, start, now)]
        first = min((r.start for r in runs), default=None)
        cover = (
            ""
            if first is not None and first <= start
            else (
                f" (ledger starts {_fmt(first)}; earlier ticks not recorded)"
                if first
                else " (ledger empty)"
            )
        )
        ledger_errors = sum(r.outcome == "error" for r in mine)
        out.append(f"- ticks run: {len(mine)}{cover}")
        out.append(f"- ticks that exited with an error (ledger): {ledger_errors}")
        req_text = f"{sum(r.requests for r in mine)}{cover}"
        q429_text = f"{sum(r.http_429 for r in mine)}{cover}"
    out.append(f"- job_runs tick error rows (store): {len(store_tick_errors)}")
    for r in store_tick_errors:
        out.append(f"  - {_fmt(r['run_ts'])}: {str(r['detail'])[:200]}")
    if ledger_errors or store_tick_errors:
        reasons.append("a tick exited with an error")
    out.append("")

    # snapshots
    latest = latest_status(read("snapshot_status"))
    by_kind: dict[str, Counter[str]] = defaultdict(Counter)
    unexplained: list[str] = []
    for (gid, kind), r in sorted(latest.items()):
        if not _in(r["target_ts"], start, now):
            continue
        by_kind[kind]["planned"] += 1
        by_kind[kind][str(r["status"])] += 1
        if r["status"] in UNEXPLAINED_MISSES:
            unexplained.append(f"{gid} {kind}: {r['status']}")
    for g in kicks:
        for w in windows(g.kickoff_utc, cfg):
            if _in(w.target, start, now) and (g.game_id, str(w.snapshot_type)) not in latest:
                by_kind[str(w.snapshot_type)]["planned"] += 1
                by_kind[str(w.snapshot_type)]["no status row yet"] += 1
    out += [
        "## Snapshots (targets in the window, latest status)",
        "",
        "| kind | planned | ok | ok_late | missed (all) | of which unexplained | other |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for kind in sorted(by_kind):
        c = by_kind[kind]
        missed = sum(c[s] for s in MISS_STATUSES)
        unexp = sum(c[s] for s in UNEXPLAINED_MISSES)
        other = {
            k: v for k, v in c.items() if k not in ("planned", "ok", "ok_late", *MISS_STATUSES)
        }
        miss_detail = ", ".join(f"{s} {c[s]}" for s in MISS_STATUSES if c[s])
        out.append(
            f"| {kind} | {c['planned']} | {c['ok']} | {c['ok_late']} | {missed}"
            f"{f' ({miss_detail})' if miss_detail else ''} | {unexp} | "
            f"{', '.join(f'{k} {v}' for k, v in sorted(other.items())) or 'none'} |"
        )
    if not by_kind:
        out.append("| (none) | 0 | 0 | 0 | 0 | 0 | none |")
    for u in unexplained:
        out.append(f"- unexplained miss: {u}")
    if unexplained:
        reasons.append(f"{len(unexplained)} missed snapshot(s) not explained by the market")
    out.append("")

    # pricing
    prices = [r for r in read("prices") if _in(r["priced_at"], start, now)]
    out += [
        "## Pricing (prices rows written in the window)",
        "",
        "| mode | snapshots | snapshots with a priced row | rows priced | rows unpriced by reason "
        "| snapshots with pricing_error |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    n_error = 0
    n_freeze_rows = 0
    for mode in ("live", "after_the_fact"):
        rows = [r for r in prices if r["pricing_mode"] == mode]
        snaps = {(r["game_id"], r["snapshot_type"], r["taken_ts"]) for r in rows}
        priced_snaps = {
            (r["game_id"], r["snapshot_type"], r["taken_ts"]) for r in rows if r["priced"]
        }
        unp = Counter(str(r["unpriced_reason"]) for r in rows if not r["priced"])
        err = {
            (r["game_id"], r["snapshot_type"], r["taken_ts"])
            for r in rows
            if r["unpriced_reason"] == PRICING_ERROR
        }
        n_error += len(err)
        n_freeze_rows += unp[FREEZE_MISMATCH]
        out.append(
            f"| {mode} | {len(snaps)} | {len(priced_snaps)} "
            f"| {sum(bool(r['priced']) for r in rows)} "
            f"| {'; '.join(f'{k} {v}' for k, v in sorted(unp.items())) or 'none'} | {len(err)} |"
        )
    runs_pr = [r for r in read("price_runs") if _in(r["run_ts"], start, now)]
    bad_runs = [r for r in runs_pr if not r["freeze_ok"]]
    out += [
        "",
        f"- price_runs rows: {len(runs_pr)}; freeze not ok in {len(bad_runs)}; past kickoff "
        f"{sum(int(r['n_past_kickoff'] or 0) for r in runs_pr)}; unreadable "
        f"{sum(int(r['n_unreadable'] or 0) for r in runs_pr)}; pricing_deferred "
        f"{sum(int(r['n_pricing_deferred'] or 0) for r in runs_pr)}",
        "",
    ]
    if n_error:
        reasons.append(f"pricing_error in {n_error} snapshot(s)")

    # freeze check
    if freeze_check is None:
        params_path = freeze_root / "config" / "params.yaml"
        fc = verify_freeze(freeze_root, params=load_params(params_path))
    else:
        fc = freeze_check()
    out += ["## Freeze check", "", f"- freeze_id {fc.freeze_id}: {'OK' if fc.ok else 'MISMATCH'}"]
    out += [f"  - {m}" for m in fc.mismatches]
    if not fc.ok or bad_runs or n_freeze_rows:
        reasons.append("freeze mismatch")
        if bad_runs or n_freeze_rows:
            out.append(
                f"- in the window: {len(bad_runs)} price_runs with freeze not ok, "
                f"{n_freeze_rows} freeze_mismatch rows"
            )
    out.append("")

    # store verify
    problems = verify_store(store_root, version)
    out += [
        "## Store verify",
        "",
        f"- verify v{version}: {'OK' if not problems else f'{len(problems)} problems'}",
    ]
    out += [f"  - {p}" for p in problems[:20]]
    if problems:
        reasons.append("store verify failed")
    if unreadable:
        out.append("- tables that could not be read (their sections above are incomplete):")
        out += [f"  - {u}" for u in unreadable]
        reasons.append("store tables unreadable: " + ", ".join(u.split(":")[0] for u in unreadable))
    out.append("")

    # Kalshi requests
    out += ["## Kalshi", "", f"- requests: {req_text}", f"- HTTP 429 responses: {q429_text}", ""]

    # disk
    free = (disk_free or (lambda p: shutil.disk_usage(p).free))(
        vdir if vdir.exists() else store_root
    )
    min_gb = float(h.shd_25_min_free_disk_gb.value)
    out += [
        "## Disk",
        "",
        f"- free: {free / BYTES_PER_GB:.1f} GB ({free} bytes; GB = 10^9 bytes); "
        f"minimum {min_gb:g} GB",
        "",
    ]
    if free < min_gb * BYTES_PER_GB:
        reasons.append(f"free disk under {min_gb:g} GB")

    # earlier monitor failures (SHD-24 / SHD-25: "recorded in job_runs and reported in the next
    # day's file")
    fails = [
        r
        for r in jr
        if r["job"] in MONITOR_JOBS and r["outcome"] == "error" and _in(r["run_ts"], start, now)
    ]
    out += ["## Report and health-check failures in the window (job_runs)", ""]
    out += [f"- {r['job']} {_fmt(r['run_ts'])}: {str(r['detail'])[:200]}" for r in fails] or [
        "- none"
    ]
    out.append("")

    # next 24 h
    due = sorted(
        (w.target, g.game_id, str(w.snapshot_type))
        for g in kicks
        for w in windows(g.kickoff_utc, cfg)
        if now <= w.target < ahead
    )
    out += [
        f"## Snapshot targets due in the next {float(h.shd_25_lookahead_hours.value):g} hours",
        "",
    ]
    out += [f"- {_fmt(t)} {gid} {kind}" for t, gid, kind in due] or ["- none"]
    out += ["", ATTRIBUTION, ""]

    passed = not reasons
    head = [
        "PASS" if passed else "FAIL",
        "Reasons: " + ("none" if passed else "; ".join(reasons)),
        "",
        f"# Shadow health check (shadow_version {version}, {SPEC_ID})",
        "",
        f"Run {_fmt(now)}; window {_fmt(start)} to {_fmt(now)}. Read-only: nothing was written "
        "to the store.",
        "",
    ]
    return HealthResult(passed, tuple(reasons), "\n".join(head + out))


def health_paths(out_dir: Path, slot: dt.datetime) -> tuple[Path, Path]:
    """SHD-25: logs/health-YYYY-MM-DD.md (the slot's ET date) and logs/health-latest.md."""
    return out_dir / f"health-{slot.astimezone(EASTERN):%Y-%m-%d}.md", out_dir / LATEST_NAME


def write_health(result: HealthResult, out_dir: Path, slot: dt.datetime) -> Path:
    """Write the dated file and overwrite health-latest.md with the same text (UTF-8, LF)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    dated, latest = health_paths(out_dir, slot)
    for p in (dated, latest):
        with p.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(result.text)
    return dated
