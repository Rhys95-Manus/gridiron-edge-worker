"""SHD-23 live pricing inside the tick: after capture, one pricing call per tick.

SHD-23: "Live pricing runs in the tick after every due snapshot is captured. A pricing error for
one game leaves that snapshot's rows unpriced as pricing_error and never affects capture. If a
tick has used more than half its interval when pricing starts, the remaining games are priced in
the next tick, still live as of their own taken_ts, but no later than kickoff - 10 min; after
that they stay unpriced as pricing_deferred and are never priced after the fact."
SHD-21: "price_runs (one row per pricing call)".

This module is tick glue, not part of the frozen pricer (ge.shadow.pricing and what it imports):
it decides when each captured snapshot is priced and writes what the pricer returns. It imports
the pricer lazily inside the guarded step, so a broken pricer can never stop capture.

Readings (session 8C report):
- "more than half its interval" is checked before each snapshot (the word "half", no params
  entry, decision 2026-11-30), measured from the tick's start;
- "no later than kickoff - 10 min": a snapshot whose pricing would start at or after
  kickoff - 10 min gets pricing_deferred rows, written live before kickoff (SHD-21); one found
  only after kickoff cannot be written live, so it gets no rows and is listed in price_runs;
- deferred snapshots are carried in price_runs.deferred_json and picked up by the next tick
  until they have prices rows; nothing else from earlier ticks is priced live.

SHD-23 (sync 15): "The freeze check runs once per tick's pricing call. A deferred snapshot first
reached at or after kickoff gets no prices rows and is counted once in price_runs; so is a
snapshot whose captured rows cannot be read back." Each is counted once: price_runs.n_past_kickoff /
past_kickoff_json and n_unreadable / unreadable_json, and a snapshot listed there is not picked
up again by later ticks (it never gets a prices row, so it would otherwise stay pending).

Data: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via
nflverse; data license not stated by the source.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

import polars as pl

from ge.config import load_params
from ge.shadow.reader import read_table

if TYPE_CHECKING:
    from ge.shadow.freeze import FreezeCheck
    from ge.shadow.pricing import PricedSnapshot
    from ge.shadow.store import ShadowStore

log = logging.getLogger(__name__)
SPEC_ID = "SHD-23"
PRICING_ERROR = "pricing_error"
PRICING_DEFERRED = "pricing_deferred"
LIVE = "live"
_DETAIL_MAX = 500
_SEASON_WEEK = 0  # price_runs rows are season-level, like job_runs
_KEY = ("game_id", "snapshot_type", "taken_ts")


@dataclass(frozen=True)
class SnapshotToPrice:
    """One captured T-24h / T-90m snapshot: its store rows, SHD-12 status and part hash."""

    game_id: str
    season: int
    week: int
    snapshot_type: str
    taken_ts: dt.datetime
    kickoff_utc: dt.datetime
    snapshot_status: str
    part_sha256: str | None
    rows: pl.DataFrame

    def key(self) -> dict[str, Any]:
        return {
            "game_id": self.game_id,
            "season": self.season,
            "week": self.week,
            "snapshot_type": self.snapshot_type,
            "taken_ts": self.taken_ts.isoformat(),
        }


class SnapshotPricer(Protocol):
    """What the tick needs from the pricer: the tick's freeze check and one snapshot's rows."""

    freeze: FreezeCheck

    def price(self, snap: SnapshotToPrice, *, priced_at: dt.datetime) -> PricedSnapshot: ...


PricerFactory = Callable[[], SnapshotPricer]


@dataclass
class PricingReport:
    n_snapshots: int = 0
    n_priced: int = 0
    n_pricing_error: int = 0
    n_deferred: int = 0
    n_pricing_deferred: int = 0
    n_past_kickoff: int = 0
    n_unreadable: int = 0
    outcome: str = "ok"

    def summary(self) -> str:
        return (
            f"pricing {self.outcome}: {self.n_snapshots} snapshots, priced {self.n_priced}, "
            f"pricing_error {self.n_pricing_error}, deferred {self.n_deferred}, "
            f"pricing_deferred {self.n_pricing_deferred}, past_kickoff {self.n_past_kickoff}, "
            f"unreadable {self.n_unreadable}"
        )


def _detail(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"[:_DETAIL_MAX]


def part_sha256(path: Path) -> str:
    """The content hash of a written store part (its content.sha256, else recomputed)."""
    f = path.parent / "content.sha256"
    if f.is_file():
        return f.read_text(encoding="ascii").strip()
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _priced_keys(vdir: Path) -> set[tuple[str, str, dt.datetime]]:
    p = read_table(vdir, "prices")
    if p.is_empty():
        return set()
    live = p.filter(pl.col("pricing_mode") == LIVE).select(_KEY).unique()
    return {(str(g), str(t), ts) for g, t, ts in live.iter_rows()}


def _listed(runs: pl.DataFrame, column: str) -> list[dict[str, Any]]:
    """Every entry of a price_runs JSON-list column, in run order."""
    if runs.is_empty() or column not in runs.columns:
        return []
    return [d for raw in runs.sort("run_ts")[column].to_list() for d in json.loads(raw or "[]")]


def _pending_deferred(vdir: Path) -> list[dict[str, Any]]:
    """Snapshots an earlier tick deferred that still have no live prices rows and were not
    already counted as past kickoff or unreadable (sync 14: counted once)."""
    runs = read_table(vdir, "price_runs")
    done = {(d["game_id"], d["snapshot_type"], d["taken_ts"]) for d in _done_listed(runs)}
    priced = _priced_keys(vdir)
    out: dict[tuple[str, str, str], dict[str, Any]] = {}
    for d in _listed(runs, "deferred_json"):
        k = (d["game_id"], d["snapshot_type"], d["taken_ts"])
        ts = dt.datetime.fromisoformat(d["taken_ts"])
        if k not in done and (d["game_id"], d["snapshot_type"], ts) not in priced:
            out[k] = d
    return [out[k] for k in sorted(out)]


def _done_listed(runs: pl.DataFrame) -> list[dict[str, Any]]:
    """Snapshots an earlier run already counted as past kickoff or unreadable."""
    return [
        d
        for col in ("past_kickoff_json", "unreadable_json")
        for d in _listed(runs, col)
        if "game_id" in d
    ]


def _load_deferred(vdir: Path, d: dict[str, Any]) -> SnapshotToPrice | None:
    """Re-read a deferred snapshot's rows, part hash and SHD-12 status from the store."""
    ts = dt.datetime.fromisoformat(d["taken_ts"])
    base = vdir / "snapshots" / f"season={int(d['season'])}" / f"week={int(d['week']):02d}"
    for part in sorted(base.glob("written_at=*/part.parquet")):
        rows = pl.read_parquet(part).filter(
            (pl.col("game_id") == d["game_id"])
            & (pl.col("snapshot_type") == d["snapshot_type"])
            & (pl.col("taken_ts") == ts)
        )
        if rows.is_empty():
            continue
        st = read_table(vdir, "snapshot_status").filter(
            (pl.col("game_id") == d["game_id"])
            & (pl.col("snapshot_type") == d["snapshot_type"])
            & (pl.col("taken_ts") == ts)
        )
        status = str(st.sort("written_at")["status"][-1]) if st.height else "unknown"
        return snapshot_from_part(part, rows, status)
    return None


def snapshot_from_part(part: Path, rows: pl.DataFrame, status: str) -> SnapshotToPrice:
    """A SnapshotToPrice from the rows of one snapshot as stored in `part`."""
    r0 = rows.row(0, named=True)
    return SnapshotToPrice(
        game_id=str(r0["game_id"]),
        season=int(r0["season"]),
        week=int(r0["week"]),
        snapshot_type=str(r0["snapshot_type"]),
        taken_ts=r0["taken_ts"],
        kickoff_utc=r0["kickoff_utc"],
        snapshot_status=status,
        part_sha256=part_sha256(part),
        rows=rows.drop("shadow_version", strict=False),
    )


def _write_rows(store: ShadowStore, table: str, df: pl.DataFrame | list[dict[str, Any]]) -> None:
    frame = df if isinstance(df, pl.DataFrame) else pl.DataFrame(df)
    if frame.is_empty():
        return
    for (season, week), grp in sorted(
        frame.partition_by(["season", "week"], as_dict=True).items(),
        key=lambda kv: (int(kv[0][0]), int(kv[0][1])),
    ):
        store.append(table, grp, season=int(season), week=int(week))


def _unpriced(
    snap: SnapshotToPrice,
    reason: str,
    detail: str | None,
    priced_at: dt.datetime,
    freeze_id: str | None,
) -> pl.DataFrame:
    from ge.shadow.pricing import unpriced_snapshot

    return unpriced_snapshot(
        snap.rows,
        reason=reason,
        detail=detail,
        pricing_mode=LIVE,
        snapshot_status=snap.snapshot_status,
        priced_at=priced_at,
        freeze_id=freeze_id,
        snapshot_part_sha256=snap.part_sha256,
    )


def _write_run(store: ShadowStore, season: int, row: dict[str, Any]) -> None:
    store.append("price_runs", [row], season=season, week=_SEASON_WEEK)


def run_live_pricing(
    *,
    store: ShadowStore,
    clock: Callable[[], dt.datetime],
    season: int,
    tick_start: dt.datetime,
    captured: Sequence[SnapshotToPrice],
    factory: PricerFactory,
    code_commit: str | None,
    unreadable: Sequence[dict[str, Any]] = (),
) -> PricingReport:
    """SHD-23: price this tick's captured snapshots and any still-deferred ones, one pricing
    call (one price_runs row). `unreadable` lists this tick's captured parts that could not be
    read back ({"part", "detail"}); they are counted in price_runs. Never raises."""
    rep = PricingReport()
    try:
        _run(rep, store, clock, season, tick_start, captured, factory, code_commit, unreadable)
    except Exception:  # SHD-23: pricing never affects capture or the tick's outcome
        log.exception("live pricing failed")
        rep.outcome = "error"
    return rep


def _run(
    rep: PricingReport,
    store: ShadowStore,
    clock: Callable[[], dt.datetime],
    season: int,
    tick_start: dt.datetime,
    captured: Sequence[SnapshotToPrice],
    factory: PricerFactory,
    code_commit: str | None,
    unreadable_captured: Sequence[dict[str, Any]],
) -> None:
    vdir = store.version_dir
    sh = load_params().shadow
    interval = dt.timedelta(minutes=float(sh.shd_03_tick_minutes.value))
    # SHD-23: "more than half its interval" (the word, decision 2026-11-30).
    half = interval / 2
    deadline = dt.timedelta(minutes=float(sh.shd_23_live_deadline_minutes_before_kickoff.value))

    unreadable: list[dict[str, Any]] = [dict(u) for u in unreadable_captured]
    todo: list[SnapshotToPrice] = []
    for d in _pending_deferred(vdir):
        try:
            s = _load_deferred(vdir, d)
        except Exception as exc:  # sync 14: counted in price_runs
            log.exception("could not read back deferred %s %s", d["game_id"], d["snapshot_type"])
            unreadable.append({**d, "detail": _detail(exc)})
            continue
        if s is None:
            unreadable.append({**d, "detail": "no stored rows"})
            continue
        todo.append(s)
    seen = {(s.game_id, s.snapshot_type, s.taken_ts) for s in todo}
    todo += [s for s in captured if (s.game_id, s.snapshot_type, s.taken_ts) not in seen]
    if not todo and not unreadable:
        return
    todo.sort(key=lambda s: (s.kickoff_utc, s.taken_ts, s.game_id, s.snapshot_type))
    rep.n_snapshots = len(todo)
    rep.n_unreadable = len(unreadable)

    started = clock()
    pricer: SnapshotPricer | None = None
    factory_error: str | None = None
    if todo:  # one freeze check per tick's pricing call, only when there is something to price
        try:
            pricer = factory()
        except Exception as exc:
            log.exception("pricer setup failed")
            factory_error = _detail(exc)
            rep.outcome = "error"
    freeze = None if pricer is None else pricer.freeze

    deferred: list[dict[str, Any]] = []
    past_kickoff: list[dict[str, Any]] = []
    errors: list[str] = []
    for snap in todo:
        now = clock()
        kick = snap.kickoff_utc.astimezone(dt.UTC)
        try:
            if now >= kick - deadline:
                if now >= kick:
                    past_kickoff.append(snap.key())
                    rep.n_past_kickoff += 1
                    continue
                df = _unpriced(
                    snap,
                    PRICING_DEFERRED,
                    f"deferred past kickoff - {deadline}",
                    now,
                    None if freeze is None else freeze.freeze_id,
                )
                _write_rows(store, "prices", df)
                rep.n_pricing_deferred += 1
                continue
            if now - tick_start > half:
                deferred.append(snap.key())
                rep.n_deferred += 1
                continue
        except Exception as exc:
            log.exception("pricing_deferred write failed for %s", snap.game_id)
            errors.append(f"{snap.game_id} {snap.snapshot_type}: {_detail(exc)}")
            continue
        try:
            if pricer is None:
                raise RuntimeError(f"pricer setup failed: {factory_error}")
            out = pricer.price(snap, priced_at=now)
            _write_rows(store, "prices", out.prices)
            if out.inputs:
                _write_rows(
                    store,
                    "price_inputs",
                    [{**r, "season": snap.season, "week": snap.week} for r in out.inputs],
                )
            rep.n_priced += 1
        except Exception as exc:  # SHD-23: one game's error is that snapshot's pricing_error
            log.exception("pricing %s %s failed", snap.game_id, snap.snapshot_type)
            rep.n_pricing_error += 1
            detail = (
                f"pricer setup failed: {factory_error}"[:_DETAIL_MAX]
                if pricer is None
                else _detail(exc)
            )
            errors.append(f"{snap.game_id} {snap.snapshot_type}: {detail}")
            try:
                _write_rows(
                    store,
                    "prices",
                    _unpriced(
                        snap,
                        PRICING_ERROR,
                        detail,
                        now,
                        None if freeze is None else freeze.freeze_id,
                    ),
                )
            except Exception as exc2:
                log.exception("pricing_error write failed for %s", snap.game_id)
                errors.append(f"{snap.game_id} {snap.snapshot_type}: {_detail(exc2)}")

    finished = clock()
    _write_run(
        store,
        season,
        {
            "run_ts": tick_start,
            "pricing_started_at": started,
            "finished_at": finished,
            "pricing_mode": LIVE,
            "freeze_ok": None if freeze is None else freeze.ok,
            "freeze_id": None if freeze is None else freeze.freeze_id,
            "freeze_mismatches": json.dumps([] if freeze is None else list(freeze.mismatches)),
            "n_snapshots": rep.n_snapshots,
            "n_priced": rep.n_priced,
            "n_pricing_error": rep.n_pricing_error,
            "n_deferred": rep.n_deferred,
            "n_pricing_deferred": rep.n_pricing_deferred,
            "n_past_kickoff": rep.n_past_kickoff,
            "n_unreadable": rep.n_unreadable,
            "deferred_json": json.dumps(deferred),
            "past_kickoff_json": json.dumps(past_kickoff),
            "unreadable_json": json.dumps(unreadable),
            "errors_json": json.dumps(errors),
            "outcome": rep.outcome,
            "detail": (factory_error or "")[:_DETAIL_MAX],
            "code_commit": code_commit,
        },
    )
