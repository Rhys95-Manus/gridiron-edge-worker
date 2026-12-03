"""SHD-22 / SHD-19 the after-the-fact job: price captured snapshots that have no prices rows.

SHD-22 (sync 15): "After-the-fact pricing reuses the PRV-02 mapping stored at capture and
re-checks it at taken_ts; a disagreement is unpriced as prv02_recheck_mismatch. The re-check maps
each market from its stored market record with the rosters_weekly pull read strictly before
taken_ts. The after-the-fact job is tick glue outside the frozen module set and calls the frozen
pricing entry point. After-the-fact pricing runs in the live folder with the tick disabled."
SHD-23 (sync 15): "The CLV report and SHD-17 use each snapshot's latest snapshot_status: prices
rows of a snapshot later marked anything other than ok or ok_late are excluded, and prices rows
are never changed."

What it prices (session 8E brief): every ok/ok_late T-24h and T-90m snapshot, by its latest
snapshot_status, that has no prices row yet and was taken before the deploy, in pricing_mode
after_the_fact. It writes prices, price_inputs and one price_runs row, and refuses to run if
ShadowTick is enabled or running, if the freeze check fails, or outside the live folder.

Readings (session 8E report):
- "the deploy" is the first live price_runs row (the first pricing call of the deployed tick);
  with none stored, every captured snapshot was taken before it. A snapshot taken at or after
  that row's run_ts is never priced here (SHD-23: deferred live snapshots are "never priced
  after the fact");
- "no prices row yet" means no prices row in either pricing_mode, so a second run prices
  nothing again (SHD-21 refuses a second row per snapshot row and pricing_mode anyway);
- the live folder is the worktree on branch shadow/live; ShadowTick is read with schtasks;
- a pricing error for one snapshot leaves its rows unpriced as pricing_error, as SHD-23 does
  live; a part that cannot be read back is counted once in price_runs (unreadable_json).

This module is not imported by ge.shadow.pricing, so it is outside the SHD-20 module set; it
calls the frozen entry point price_snapshot exactly as FrozenPricer.price does, adding the
PRV-02 re-check.

Data: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via
nflverse; data license not stated by the source.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import logging
import subprocess
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import polars as pl

from ge.pricer_v0.scope import load_team_codes, scope_market
from ge.shadow import pricing as pr
from ge.shadow.freeze import FreezeCheck
from ge.shadow.live_pricing import (
    PRICING_ERROR,
    SnapshotToPrice,
    _detail,
    _write_rows,
    snapshot_from_part,
)
from ge.shadow.pricing_inputs import as_of_for, open_game_for_pricing
from ge.shadow.reader import read_table
from ge.shadow.schedule import SnapshotType
from ge.shadow.snapshot import Mapper
from ge.shadow.store import ShadowStore
from ge.shadow.weather_flag import weather_flag

__all__ = ["SnapshotToPrice"]

log = logging.getLogger(__name__)
SPEC_ID = "SHD-22"
AFTER_THE_FACT = "after_the_fact"
LIVE = "live"
# The snapshot types the tick prices live (session 8E brief: "every ok/ok_late T-24h and T-90m
# snapshot"); SHD-12: "Only ok and ok_late snapshots enter CLV."
PRICED_TYPES = (str(SnapshotType.T24H), str(SnapshotType.T90M))
OK_STATUSES = pr.CLV_STATUSES
# SHD-22: "runs in the live folder with the tick disabled" (deploy runbook, session 5A).
LIVE_BRANCH = "shadow/live"
TICK_TASK = r"\GridironEdge\ShadowTick"
_SEASON_WEEK = 0  # price_runs rows are season-level, as in live_pricing
_SNAPSHOT_KEY = ("game_id", "snapshot_type", "taken_ts")

MapperFactory = Callable[[int, dt.datetime], Mapper]
Key = tuple[str, str, dt.datetime]


class Refused(RuntimeError):
    """SHD-22: the after-the-fact job may not run here or now."""


# ---- preflight: live folder, ShadowTick, freeze ----


@dataclass(frozen=True)
class TaskState:
    enabled: bool
    running: bool


def parse_task_state(text: str) -> TaskState:
    """ShadowTick's state from `schtasks /Query /TN <task> /FO CSV /V` output: enabled unless
    every row's "Scheduled Task State" is Disabled; running if any row's Status is Running."""
    rows = [r for r in csv.DictReader(io.StringIO(text)) if r]
    states = [r.get("Scheduled Task State") for r in rows]
    statuses = [r.get("Status") for r in rows]
    if not rows or None in states or None in statuses:
        raise Refused(f"{SPEC_ID}: cannot read the state of {TICK_TASK}")
    return TaskState(
        enabled=any(s != "Disabled" for s in states),
        running=any(s == "Running" for s in statuses),
    )


def query_tick_task() -> TaskState:
    """Read ShadowTick's state (read-only). Any failure is a refusal: the job never runs
    without knowing the tick is off."""
    try:
        out = subprocess.run(
            ["schtasks", "/Query", "/TN", TICK_TASK, "/FO", "CSV", "/V"],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise Refused(f"{SPEC_ID}: cannot query {TICK_TASK}: {_detail(exc)}") from exc
    return parse_task_state(out.stdout)


def current_branch(repo_root: Path) -> str | None:
    try:
        out = subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


def preflight(*, branch: str | None, task: TaskState) -> None:
    """SHD-22: "runs in the live folder with the tick disabled"."""
    if branch != LIVE_BRANCH:
        raise Refused(
            f"{SPEC_ID}: after-the-fact pricing runs only in the live folder "
            f"(branch {LIVE_BRANCH}); this checkout is on {branch!r}"
        )
    if task.enabled or task.running:
        raise Refused(
            f"{SPEC_ID}: {TICK_TASK} must be disabled and idle "
            f"(enabled={task.enabled}, running={task.running})"
        )


# ---- the pricer: the frozen entry point plus the PRV-02 re-check ----


class AfterTheFactPricer(Protocol):
    freeze: FreezeCheck

    def price(
        self,
        snap: SnapshotToPrice,
        *,
        recheck: dict[str, pr.Recheck],
        priced_at: dt.datetime,
    ) -> pr.PricedSnapshot: ...


class FrozenAfterTheFactPricer:
    """FrozenPricer.price's steps (SHD-18 flag, SHD-22 inputs at taken_ts, price_snapshot) in
    pricing_mode after_the_fact with the PRV-02 re-check."""

    def __init__(self, frozen: pr.FrozenPricer) -> None:
        self.frozen = frozen
        self.freeze = frozen.freeze

    def price(
        self,
        snap: SnapshotToPrice,
        *,
        recheck: dict[str, pr.Recheck],
        priced_at: dt.datetime,
    ) -> pr.PricedSnapshot:
        fp = self.frozen
        weather = (
            weather_flag(snap.game_id, snap.kickoff_utc, snap.taken_ts, root=fp.data_root)
            if pr._has_weather_rows(snap.rows)
            else None
        )
        inputs = model = None
        if fp.freeze.ok:
            inputs = open_game_for_pricing(snap.game_id, snap.taken_ts, root=fp.data_root)
            model = fp.model()
        prices = pr.price_snapshot(
            snap.rows,
            pricing_mode=AFTER_THE_FACT,
            snapshot_status=snap.snapshot_status,
            freeze=fp.freeze,
            inputs=inputs,
            model=model,
            priced_at=priced_at,
            snapshot_part_sha256=snap.part_sha256,
            recheck=recheck,
            weather=weather,
        )
        in_rows = (
            []
            if inputs is None
            else pr.price_input_rows(
                inputs, snapshot_type=snap.snapshot_type, pricing_mode=AFTER_THE_FACT
            )
        )
        return pr.PricedSnapshot(prices, in_rows)


def build_recheck(
    snap: SnapshotToPrice,
    mapper_factory: MapperFactory,
    team_codes: frozenset[str],
) -> dict[str, pr.Recheck]:
    """SHD-22: "The re-check maps each market from its stored market record with the
    rosters_weekly pull read strictly before taken_ts." Every row capture mapped (PRV-01 in
    scope, PRV-02 mapped) gets a re-check; the market record is scoped as capture scoped it
    (market_json with the stored series) and mapped for the game's week."""
    mapper = mapper_factory(snap.season, as_of_for(snap.taken_ts))
    out: dict[str, pr.Recheck] = {}
    for r in snap.rows.iter_rows(named=True):
        if not (r["prv01_in_scope"] and r["prv02_mapped"]):
            continue
        m = json.loads(r["market_json"])
        sm = scope_market({**m, "series_ticker": r["series"]}, team_codes)
        if not sm.priced or sm.player_name is None or sm.team_code is None:
            out[str(r["ticker"])] = pr.Recheck(False, None, None)
            continue
        mr = mapper(sm.player_name, sm.team_code, snap.week)
        out[str(r["ticker"])] = pr.Recheck(mr.mapped, mr.gsis_id, mr.nflverse_team)
    return out


# ---- selection ----


def latest_status(vdir: Path) -> dict[Key, str]:
    """Each snapshot's latest SHD-12 status (SHD-23 sync 15), by written_at."""
    st = read_table(vdir, "snapshot_status")
    if st.is_empty():
        return {}
    st = st.filter(pl.col("taken_ts").is_not_null()).sort("written_at", maintain_order=True)
    out: dict[Key, str] = {}
    for g, t, ts, s in st.select(*_SNAPSHOT_KEY, "status").iter_rows():
        out[(str(g), str(t), ts)] = str(s)
    return out


def priced_keys(vdir: Path) -> set[Key]:
    """Snapshots with any prices row, in either pricing_mode."""
    p = read_table(vdir, "prices")
    if p.is_empty():
        return set()
    return {(str(g), str(t), ts) for g, t, ts in p.select(_SNAPSHOT_KEY).unique().iter_rows()}


def deploy_cutoff(vdir: Path) -> dt.datetime | None:
    """The first live price_runs row's run_ts: the deployed tick's first pricing call."""
    runs = read_table(vdir, "price_runs")
    if runs.is_empty():
        return None
    live = runs.filter(pl.col("pricing_mode") == LIVE)
    if live.is_empty():
        return None
    first = live["run_ts"].min()
    assert isinstance(first, dt.datetime)
    return first


@dataclass
class Selection:
    todo: list[SnapshotToPrice] = field(default_factory=list)
    skipped: Counter[str] = field(default_factory=Counter)
    unreadable: list[dict[str, Any]] = field(default_factory=list)
    cutoff: dt.datetime | None = None


def select_snapshots(vdir: Path, season: int) -> Selection:
    """Every ok/ok_late T-24h / T-90m snapshot of `season` (latest status) with no prices row,
    taken before the deploy cutoff; what was skipped, by reason; parts that could not be read."""
    sel = Selection(cutoff=deploy_cutoff(vdir))
    status = latest_status(vdir)
    priced = priced_keys(vdir)
    base = vdir / "snapshots" / f"season={season}"
    parts = sorted(base.glob("week=*/written_at=*/part.parquet"), key=lambda p: p.parent.name)
    seen: set[Key] = set()
    for part in parts:
        try:
            df = pl.read_parquet(part)
        except Exception as exc:  # SHD-23 sync 15: counted once in price_runs
            log.exception("could not read back %s", part)
            sel.unreadable.append(
                {"part": part.relative_to(vdir).as_posix(), "detail": _detail(exc)}
            )
            continue
        groups = df.partition_by(list(_SNAPSHOT_KEY), as_dict=True, maintain_order=True)
        for (g, t, ts), rows in groups.items():
            key = (str(g), str(t), ts)
            assert isinstance(ts, dt.datetime)
            if t not in PRICED_TYPES:
                sel.skipped[f"snapshot_type:{t}"] += 1
                continue
            st = status.get(key, "unknown")
            if st not in OK_STATUSES:
                sel.skipped[f"status:{st}"] += 1
                continue
            if key in priced:
                sel.skipped["already_priced"] += 1
                continue
            if sel.cutoff is not None and ts >= sel.cutoff:
                sel.skipped["after_deploy"] += 1
                continue
            if key in seen:
                raise Refused(f"{SPEC_ID}: snapshot {key} is stored in more than one part")
            seen.add(key)
            sel.todo.append(snapshot_from_part(part, rows, st))
    sel.todo.sort(key=lambda s: (s.kickoff_utc, s.taken_ts, s.game_id, s.snapshot_type))
    return sel


# ---- the run ----


@dataclass
class SnapshotResult:
    game_id: str
    snapshot_type: str
    taken_ts: dt.datetime
    status: str
    rows: int
    priced: int = 0
    unpriced: dict[str, int] = field(default_factory=dict)
    error: str | None = None


@dataclass
class AfterTheFactReport:
    dry_run: bool
    freeze_id: str | None
    cutoff: dt.datetime | None = None
    results: list[SnapshotResult] = field(default_factory=list)
    skipped: dict[str, int] = field(default_factory=dict)
    unreadable: list[dict[str, Any]] = field(default_factory=list)
    n_pricing_error: int = 0
    wrote_run: bool = False

    @property
    def n_snapshots(self) -> int:
        return len(self.results)

    @property
    def n_priced(self) -> int:
        return sum(1 for r in self.results if r.error is None)

    @property
    def n_unreadable(self) -> int:
        return len(self.unreadable)

    @property
    def n_rows(self) -> int:
        return sum(r.rows for r in self.results)

    def totals_by_reason(self) -> dict[str, int]:
        c: Counter[str] = Counter()
        for r in self.results:
            c["priced"] += r.priced
            c.update(r.unpriced)
        return dict(sorted(c.items()))

    def lines(self) -> list[str]:
        out = []
        for r in self.results:
            why = ", ".join(f"{k} {v}" for k, v in sorted(r.unpriced.items())) or "-"
            err = f" ERROR {r.error}" if r.error else ""
            out.append(
                f"{r.game_id:<18} {r.snapshot_type:<6} {r.taken_ts:%Y-%m-%dT%H:%M:%SZ} "
                f"{r.status:<8} rows {r.rows:>4} priced {r.priced:>4} unpriced: {why}{err}"
            )
        tot = self.totals_by_reason()
        out.append(
            f"total: {self.n_snapshots} snapshots, {self.n_rows} rows, priced "
            f"{tot.get('priced', 0)}; "
            + ", ".join(f"{k} {v}" for k, v in tot.items() if k != "priced")
        )
        out.append(
            "skipped: " + (", ".join(f"{k} {v}" for k, v in sorted(self.skipped.items())) or "-")
        )
        out.append(f"unreadable parts: {self.n_unreadable}; pricing errors: {self.n_pricing_error}")
        cut = "none (no live price_runs row)" if self.cutoff is None else self.cutoff.isoformat()
        out.append(f"deploy cutoff: {cut}")
        return out


def _counts(prices: pl.DataFrame) -> tuple[int, dict[str, int]]:
    priced = int(prices["priced"].sum())
    reasons = Counter(
        str(x) for x in prices.filter(~pl.col("priced"))["unpriced_reason"].fill_null("<null>")
    )
    return priced, dict(sorted(reasons.items()))


def run_after_the_fact(
    *,
    store: ShadowStore,
    season: int,
    pricer: AfterTheFactPricer,
    clock: Callable[[], dt.datetime],
    code_commit: str | None,
    mapper_factory: MapperFactory,
    dry_run: bool,
    team_codes: frozenset[str] | None = None,
) -> AfterTheFactReport:
    """SHD-22: price the selected snapshots after the fact; one price_runs row for the call
    (none when nothing was selected or unreadable). dry_run writes nothing. The preflight
    (live folder, ShadowTick) is the caller's; the freeze check is refused here."""
    freeze = pricer.freeze
    if not freeze.ok:
        raise Refused(
            f"SHD-20: the freeze check failed ({len(freeze.mismatches)} mismatches): "
            + "; ".join(freeze.mismatches)[:500]
        )
    vdir = store.version_dir
    run_ts = clock()
    sel = select_snapshots(vdir, season)
    rep = AfterTheFactReport(
        dry_run=dry_run,
        freeze_id=freeze.freeze_id,
        cutoff=sel.cutoff,
        skipped=dict(sorted(sel.skipped.items())),
        unreadable=sel.unreadable,
    )
    codes = team_codes if team_codes is not None else load_team_codes()
    errors: list[str] = []
    for snap in sel.todo:
        res = SnapshotResult(
            snap.game_id, snap.snapshot_type, snap.taken_ts, snap.snapshot_status, snap.rows.height
        )
        rep.results.append(res)
        now = clock()
        try:
            recheck = build_recheck(snap, mapper_factory, codes)
            out = pricer.price(snap, recheck=recheck, priced_at=now)
            res.priced, res.unpriced = _counts(out.prices)
            if not dry_run:
                _write_rows(store, "prices", out.prices)
                if out.inputs:
                    _write_rows(
                        store,
                        "price_inputs",
                        [{**r, "season": snap.season, "week": snap.week} for r in out.inputs],
                    )
        except Exception as exc:  # one snapshot's error is its rows' pricing_error
            log.exception("after-the-fact pricing %s %s failed", snap.game_id, snap.snapshot_type)
            res.error = _detail(exc)
            res.priced, res.unpriced = 0, {PRICING_ERROR: snap.rows.height}
            rep.n_pricing_error += 1
            errors.append(f"{snap.game_id} {snap.snapshot_type}: {res.error}")
            if not dry_run:
                try:
                    _write_rows(
                        store,
                        "prices",
                        pr.unpriced_snapshot(
                            snap.rows,
                            reason=PRICING_ERROR,
                            detail=res.error,
                            pricing_mode=AFTER_THE_FACT,
                            snapshot_status=snap.snapshot_status,
                            priced_at=now,
                            freeze_id=freeze.freeze_id,
                            snapshot_part_sha256=snap.part_sha256,
                        ),
                    )
                except Exception as exc2:
                    log.exception("pricing_error write failed for %s", snap.game_id)
                    errors.append(f"{snap.game_id} {snap.snapshot_type}: {_detail(exc2)}")

    if dry_run or (not sel.todo and not sel.unreadable):
        return rep
    store.append(
        "price_runs",
        [
            {
                "run_ts": run_ts,
                "pricing_started_at": run_ts,
                "finished_at": clock(),
                "pricing_mode": AFTER_THE_FACT,
                "freeze_ok": freeze.ok,
                "freeze_id": freeze.freeze_id,
                "freeze_mismatches": json.dumps(list(freeze.mismatches)),
                "n_snapshots": rep.n_snapshots,
                "n_priced": rep.n_priced,
                "n_pricing_error": rep.n_pricing_error,
                "n_deferred": 0,
                "n_pricing_deferred": 0,
                "n_past_kickoff": 0,
                "n_unreadable": rep.n_unreadable,
                "deferred_json": "[]",
                "past_kickoff_json": "[]",
                "unreadable_json": json.dumps(sel.unreadable),
                "errors_json": json.dumps(errors),
                "skipped_json": json.dumps(rep.skipped, sort_keys=True),
                "deploy_cutoff": sel.cutoff,
                "outcome": "ok",
                "detail": "",
                "code_commit": code_commit,
            }
        ],
        season=season,
        week=_SEASON_WEEK,
    )
    rep.wrote_run = True
    return rep
