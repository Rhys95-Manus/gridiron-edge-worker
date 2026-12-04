"""SHD-24 / SHD-25 tick glue: when the weekly CLV report and the daily health check are due, and
running them inside the tick so that a failure is a job_runs row and never touches capture or
pricing.

SHD-24: "The tick runs the report once each Tuesday after the 09:00 ET settle; it can also be
run by hand. A report that fails is recorded in job_runs and never affects capture or pricing."
SHD-25: "Once a day, the first tick at or after 09:15 ET writes logs/health-YYYY-MM-DD.md ...
A health check that cannot run is recorded in job_runs and reported in the next day's file; it
never affects capture or pricing."

Each run, ok or error, is one job_runs row written by the tick (as close and settle are); the
report and the check themselves only read the store. A run is due when no job_runs row for it
exists since its slot, so a second tick in the same slot does nothing, and a failed run is not
retried until the next slot. This module sits outside the frozen set (SHD-20)."""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Callable
from pathlib import Path

import polars as pl

from ge.config import load_params
from ge.shadow import clv_report, health
from ge.shadow.monitoring_config import MonitoringConfig, load_monitoring
from ge.shadow.reader import read_table
from ge.shadow.schedule import GameKick
from ge.shadow.tick import (
    MonitorPaths,
    TickDeps,
    _games,
    _last_run,
    _raw_schedules,
    record_run,
)
from ge.store.known_at import EASTERN

RawLoader = Callable[[int], tuple[pl.DataFrame, dt.datetime]]
__all__ = ["MonitorPaths", "health_due", "report_due", "run_monitors"]

log = logging.getLogger(__name__)
_STORE_COLS = ("shadow_version", "written_at", "pricing_mode", "pull_ts")
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def report_slot(now: dt.datetime, weekday: str, settle_minute: int) -> dt.datetime | None:
    """SHD-24: this Tuesday's 09:00 ET (UTC) when now is a Tuesday at or after it, else None.
    Eastern time from zoneinfo, so DST changes move the UTC slot."""
    local = now.astimezone(EASTERN)
    if WEEKDAYS[local.weekday()] != weekday:
        return None
    slot = dt.datetime.combine(
        local.date(), dt.time(settle_minute // 60, settle_minute % 60), tzinfo=EASTERN
    )
    return slot.astimezone(dt.UTC) if local >= slot else None


def report_due(
    now: dt.datetime,
    last_report: dt.datetime | None,
    last_settle: dt.datetime | None,
    *,
    weekday: str,
    settle_minute: int,
) -> bool:
    """SHD-24: once each Tuesday, after that day's 09:00 ET settle has run (any outcome)."""
    slot = report_slot(now, weekday, settle_minute)
    if slot is None or last_settle is None or last_settle < slot:
        return False
    return last_report is None or last_report < slot


def health_due(now: dt.datetime, last_health: dt.datetime | None, minute_of_day: int) -> bool:
    """SHD-25: the first tick at or after 09:15 ET each day (a day the laptop was off is
    caught up at the next tick, as SHD-03's settle is)."""
    return last_health is None or last_health < health.health_slot(now, minute_of_day)


def readonly_kicks(
    vdir: Path, season: int, raw_loader: RawLoader = _raw_schedules
) -> list[GameKick]:
    """SHD-01: kickoffs from the newest stored schedules (data/raw or the shadow store's own
    copy, whichever was pulled later), never pulling anything."""
    best: tuple[dt.datetime, pl.DataFrame] | None = None
    try:
        raw, raw_at = raw_loader(season)
        best = (raw_at, raw)
    except FileNotFoundError:
        pass
    stored = read_table(vdir, "schedules")
    if not stored.is_empty():
        stored = stored.filter(pl.col("season") == season)
    if not stored.is_empty():
        at = stored["pull_ts"].max()
        assert isinstance(at, dt.datetime)
        if best is None or at > best[0]:
            best = (at, stored.filter(pl.col("pull_ts") == at).drop(_STORE_COLS, strict=False))
    return [] if best is None else _games(best[1])[0]


def run_report(vdir: Path, out_dir: Path, now: dt.datetime, version: str) -> Path:
    """SHD-24: write reports/clv-YYYY-MM-DD.md from the store (read-only)."""
    return clv_report.write_report(vdir, out_dir, now=now, shadow_version=version)


def run_health(
    *,
    store_root: Path,
    version: str,
    now: dt.datetime,
    out_dir: Path,
    ledger_dir: Path,
    freeze_root: Path,
    season: int,
    mon: MonitoringConfig,
    raw_loader: RawLoader = _raw_schedules,
) -> tuple[health.HealthResult, Path]:
    """SHD-25: build the check (read-only) and write the dated and latest files."""
    kicks = readonly_kicks(store_root / f"v{version}", season, raw_loader)
    res = health.build_health(
        store_root=store_root,
        version=version,
        now=now,
        kicks=kicks,
        freeze_root=freeze_root,
        ledger_dir=ledger_dir,
        mon=mon,
    )
    slot = health.health_slot(now, int(mon.health.shd_25_health_et_minute_of_day.value))
    return res, health.write_health(res, out_dir, slot)


def _record(deps: TickDeps, job: str, run_ts: dt.datetime, outcome: str, detail: str) -> None:
    try:
        record_run(deps, job, run_ts, outcome, detail)
    except Exception:
        log.exception("could not record the %s run in job_runs", job)


def run_monitors(deps: TickDeps, paths: MonitorPaths) -> dict[str, str]:
    """SHD-24 / SHD-25 in the tick, after capture, pricing, close and settle. Never raises:
    a failure is a job_runs error row (and logged). Returns what ran, for the tick log."""
    out: dict[str, str] = {}
    vdir = deps.store.version_dir
    try:
        mon = load_monitoring()
        settle_minute = int(load_params().shadow.shd_03_settle_et_minute_of_day.value)
        now = deps.clock()
        due_report = report_due(
            now,
            _last_run(vdir, "report"),
            _last_run(vdir, "settle"),
            weekday=mon.report.shd_24_report_weekday.value,
            settle_minute=settle_minute,
        )
        due_health = health_due(
            now, _last_run(vdir, "health"), int(mon.health.shd_25_health_et_minute_of_day.value)
        )
    except Exception as exc:  # not due-able: logged only, so a broken check cannot spam job_runs
        log.exception("monitor due check failed")
        return {"monitors": f"due check failed: {type(exc).__name__}: {exc}"}
    if due_report:
        run_ts = deps.clock()
        try:
            path = run_report(vdir, paths.reports_dir, run_ts, deps.store.version)
            _record(deps, "report", run_ts, "ok", path.name)
            out["report"] = f"ok {path.name}"
        except Exception as exc:
            log.exception("SHD-24 report failed")
            _record(deps, "report", run_ts, "error", f"{type(exc).__name__}: {exc}")
            out["report"] = f"error {type(exc).__name__}"
    if due_health:
        run_ts = deps.clock()
        try:
            res, path = run_health(
                store_root=deps.store.root,
                version=deps.store.version,
                now=run_ts,
                out_dir=paths.logs_dir,
                ledger_dir=paths.logs_dir,
                freeze_root=paths.freeze_root,
                season=deps.season,
                mon=mon,
                raw_loader=deps.raw_schedules,
            )
            verdict = "PASS" if res.passed else "FAIL"
            _record(deps, "health", run_ts, "ok", f"{verdict} {path.name}")
            out["health"] = f"{verdict} {path.name}"
        except Exception as exc:
            log.exception("SHD-25 health check failed")
            _record(deps, "health", run_ts, "error", f"{type(exc).__name__}: {exc}")
            out["health"] = f"error {type(exc).__name__}"
    return out
