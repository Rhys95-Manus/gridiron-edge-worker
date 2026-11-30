"""SHD-23 live pricing in the tick, on a fake clock, fake Kalshi (saved 2026 fixture, cloned to a
second game at the same kickoff), a temporary shadow store and fake pricers.

SHD-23: "Live pricing runs in the tick after every due snapshot is captured. A pricing error for
one game leaves that snapshot's rows unpriced as pricing_error and never affects capture. If a
tick has used more than half its interval when pricing starts, the remaining games are priced in
the next tick, still live as of their own taken_ts, but no later than kickoff - 10 min; after
that they stay unpriced as pricing_deferred and are never priced after the fact."
SHD-21: "price_runs (one row per pricing call)". SHD-20: "any mismatch or missing file leaves
every market of the snapshot unpriced as freeze_mismatch."
"""

import copy
import datetime as dt
import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from ge.config import load_params
from ge.shadow import live_pricing as lp
from ge.shadow import pricing as pr
from ge.shadow import tick as tick_mod
from ge.shadow.freeze import FreezeCheck
from ge.shadow.reader import read_table
from ge.shadow.store import ShadowStore, verify_store
from ge.shadow.tick import TickDeps, run_scheduled, run_tick
from tests.shadow.test_shd03_tick import FIX, GAME_ID, SCHED_PULLED, Clock, FakeKalshi, _mapper
from tests.shadow.test_shd03_tick import K as KICK

SECOND = "2026_11_BAL_CAR"
LATE_ID = "2026_11_LV_DEN"
H = dt.timedelta(hours=1)
M = dt.timedelta(minutes=1)
TICK = dt.timedelta(minutes=int(load_params().shadow.shd_03_tick_minutes.value))
DEADLINE = dt.timedelta(
    minutes=int(load_params().shadow.shd_23_live_deadline_minutes_before_kickoff.value)
)
SCHED = pl.DataFrame([r for r in FIX["schedules"] if r["game_id"] in (GAME_ID, SECOND, LATE_ID)])
FREEZE_OK = FreezeCheck(True, "f" * 64, ())


def _clone(m: dict[str, Any]) -> dict[str, Any]:
    """The fixture game's market as the second game's (same kickoff, other teams)."""
    c = copy.deepcopy(m)
    for k in ("ticker", "event_ticker"):
        c[k] = (
            c[k]
            .replace("26NOV22ARIKC", "26NOV22BALCAR")
            .replace("-ARIPLAYER", "-BALPLAYER")
            .replace("-KCPLAYER", "-CARPLAYER")
        )
    return c


CLONES = {_clone(m)["ticker"]: m["ticker"] for m in FIX["markets"]}


class TwoGameKalshi(FakeKalshi):
    def markets(self, **f: Any) -> Iterator[dict[str, Any]]:
        own = list(super().markets(**f))
        yield from own
        if "series_ticker" in f:
            yield from (_clone(m) for m in own)

    def orderbook(self, ticker: str) -> dict[str, Any]:
        return super().orderbook(CLONES.get(ticker, ticker))


class FakePricer:
    """Prices every market at p = 0.5 (priced=True), or raises for the games in `fail`."""

    def __init__(
        self,
        clock: Clock,
        *,
        fail: frozenset[str] = frozenset(),
        advance: dt.timedelta = dt.timedelta(0),
        freeze: FreezeCheck = FREEZE_OK,
        store_dir: Path | None = None,
    ) -> None:
        self.clock = clock
        self.fail = fail
        self.advance = advance
        self.freeze = freeze
        self.store_dir = store_dir
        self.seen: list[tuple[str, str, dt.datetime]] = []

    def price(self, snap: lp.SnapshotToPrice, *, priced_at: dt.datetime) -> pr.PricedSnapshot:
        self.seen.append((snap.game_id, snap.snapshot_type, snap.taken_ts))
        if self.store_dir is not None:  # capture rows and statuses are written first
            st = read_table(self.store_dir, "snapshot_status")
            assert {SECOND, GAME_ID} <= set(st["game_id"])
            assert read_table(self.store_dir, "snapshots").height == 2 * len(FIX["markets"])
        self.clock.t += self.advance
        if snap.game_id in self.fail:
            raise RuntimeError(f"boom {snap.game_id}")
        base = pr.unpriced_snapshot(
            snap.rows,
            reason="unused",
            detail=None,
            pricing_mode="live",
            snapshot_status=snap.snapshot_status,
            priced_at=priced_at,
            freeze_id=self.freeze.freeze_id,
            snapshot_part_sha256=snap.part_sha256,
        )
        df = base.with_columns(
            pl.lit(True).alias("priced"),
            pl.lit(None, pl.Utf8).alias("unpriced_reason"),
            pl.lit(0.5).alias("p_yes"),
        )
        return pr.PricedSnapshot(df, [])


def _deps(
    tmp_path: Path,
    k: FakeKalshi,
    now: dt.datetime,
    factory: Callable[[Clock], Any] | None,
    clock: Clock | None = None,
) -> TickDeps:
    clock = clock or Clock(now)
    return TickDeps(
        store=ShadowStore("0", root=tmp_path, base=tmp_path, clock=clock),
        kalshi=k,
        clock=clock,
        season=2026,
        raw_schedules=lambda season: (SCHED, SCHED_PULLED),
        pull_schedules=lambda season: SCHED,
        mapper_factory=_mapper,
        code_commit="abc",
        pricer_factory=None if factory is None else (lambda: factory(clock)),
    )


def _t(tmp_path: Path, table: str) -> pl.DataFrame:
    return read_table(tmp_path / "v0", table)


T24 = KICK - 24 * H - M  # one minute before the T-24h target: both games due, ok


def test_a_pricer_that_raises_for_one_game_never_touches_capture(tmp_path: Path) -> None:
    pricers: list[FakePricer] = []

    def factory(clock: Clock) -> FakePricer:
        p = FakePricer(clock, fail=frozenset({SECOND}), store_dir=tmp_path / "v0")
        pricers.append(p)
        return p

    rep = run_scheduled(_deps(tmp_path, TwoGameKalshi(), T24, factory))  # does not raise
    n = len(FIX["markets"])
    snaps = _t(tmp_path, "snapshots")
    assert snaps.height == 2 * n and set(snaps["game_id"]) == {GAME_ID, SECOND}
    st = _t(tmp_path, "snapshot_status")
    assert sorted(st.select("game_id", "status").rows()) == sorted(
        [(SECOND, "ok"), (GAME_ID, "ok")]
    )
    at = _t(tmp_path, "attempts")
    assert sorted(at.select("game_id", "outcome").rows()) == sorted(
        [(SECOND, "ok"), (GAME_ID, "ok")]
    )
    assert rep.tick.snapshots_ok == 2 and rep.tick.errors == []
    prices = _t(tmp_path, "prices")
    assert prices.height == 2 * n
    ok = prices.filter(pl.col("game_id") == GAME_ID)
    assert ok["priced"].all() and set(ok["pricing_mode"]) == {"live"}
    bad = prices.filter(pl.col("game_id") == SECOND)
    assert not bad["priced"].any()
    assert set(bad["unpriced_reason"]) == {lp.PRICING_ERROR}
    assert all("RuntimeError: boom" in d for d in bad["reason_detail"])
    assert all(len(d) <= 500 for d in bad["reason_detail"])
    runs = _t(tmp_path, "price_runs")
    assert runs.height == 1
    r = runs.row(0, named=True)
    assert r["n_priced"] == 1 and r["n_pricing_error"] == 1 and r["n_deferred"] == 0
    assert r["freeze_ok"] is True and r["freeze_id"] == FREEZE_OK.freeze_id
    assert _t(tmp_path, "job_runs").filter(pl.col("outcome") == "error").is_empty()
    assert verify_store(tmp_path, "0") == []
    assert len(pricers) == 1  # one pricing call per tick


def test_prices_rows_carry_the_snapshot_part_sha256_and_status(tmp_path: Path) -> None:
    run_tick(_deps(tmp_path, TwoGameKalshi(), T24, lambda c: FakePricer(c)))
    prices = _t(tmp_path, "prices")
    parts = {
        p.parent.joinpath("content.sha256").read_text(encoding="ascii").strip()
        for p in (tmp_path / "v0" / "snapshots").rglob("part.parquet")
    }
    assert set(prices["snapshot_part_sha256"]) == parts and len(parts) == 2
    assert set(prices["clv_excluded"]) == {False}


def test_no_pricer_means_no_price_rows(tmp_path: Path) -> None:
    run_tick(_deps(tmp_path, TwoGameKalshi(), T24, None))
    for t in ("prices", "price_runs", "price_inputs"):
        assert _t(tmp_path, t).is_empty()


def test_a_factory_that_raises_leaves_every_snapshot_pricing_error(tmp_path: Path) -> None:
    def factory(clock: Clock) -> FakePricer:
        raise OSError("disk gone")

    run_scheduled(_deps(tmp_path, TwoGameKalshi(), T24, factory))
    prices = _t(tmp_path, "prices")
    assert prices.height == 2 * len(FIX["markets"])
    assert set(prices["unpriced_reason"]) == {lp.PRICING_ERROR}
    assert all("OSError: disk gone" in d for d in prices["reason_detail"])
    r = _t(tmp_path, "price_runs").row(0, named=True)
    assert r["outcome"] == "error" and r["n_pricing_error"] == 2 and r["freeze_ok"] is None


def test_failed_freeze_check_writes_freeze_mismatch_rows(tmp_path: Path) -> None:
    repo = tmp_path / "repo"  # no config/shadow_freeze/v0.yaml
    data = tmp_path / "raw"

    def factory(clock: Clock) -> pr.FrozenPricer:
        return pr.frozen_pricer(2026, repo_root=repo, data_root=data)

    run_scheduled(_deps(tmp_path / "store", TwoGameKalshi(), T24, factory))
    prices = _t(tmp_path / "store", "prices")
    assert prices.height == 2 * len(FIX["markets"])
    assert set(prices["unpriced_reason"]) == {pr.FREEZE_MISMATCH}
    assert not prices["priced"].any()
    r = _t(tmp_path / "store", "price_runs").row(0, named=True)
    assert r["freeze_ok"] is False and "missing" in r["freeze_mismatches"]
    assert r["n_priced"] == 2  # each snapshot went through the pricer, every row unpriced


def test_only_t24h_and_t90m_are_priced(tmp_path: Path) -> None:
    seen: list[FakePricer] = []

    def factory(clock: Clock) -> FakePricer:
        seen.append(FakePricer(clock))
        return seen[-1]

    # T-close-book is due just before kickoff; nothing is priced and no price_runs row
    # is written when nothing is due for pricing.
    run_tick(_deps(tmp_path, FakeKalshi(), KICK - 2 * M, factory))
    snaps = _t(tmp_path, "snapshots")
    assert set(snaps["snapshot_type"]) == {"T-close-book"}
    assert _t(tmp_path, "prices").is_empty()
    assert all(not p.seen for p in seen)


# ---- deferral: "more than half its interval" and the kickoff - 10 min deadline ----


def _jump_factory(jump: dt.timedelta) -> Callable[[Clock], FakePricer]:
    def factory(clock: Clock) -> FakePricer:
        clock.t += jump  # time spent before pricing starts (e.g. the freeze check)
        return FakePricer(clock)

    return factory


def test_just_under_half_the_interval_prices(tmp_path: Path) -> None:
    deps = _deps(tmp_path, TwoGameKalshi(), T24, _jump_factory(TICK / 2 - dt.timedelta(seconds=2)))
    run_tick(deps)
    assert _t(tmp_path, "prices")["priced"].all()
    assert _t(tmp_path, "price_runs")["n_deferred"].to_list() == [0]


def test_more_than_half_the_interval_defers_to_the_next_tick(tmp_path: Path) -> None:
    run_tick(_deps(tmp_path, TwoGameKalshi(), T24, _jump_factory(TICK / 2 + M / 60)))
    assert _t(tmp_path, "prices").is_empty()  # nothing written for deferred games
    r = _t(tmp_path, "price_runs").row(0, named=True)
    assert r["n_deferred"] == 2 and r["n_priced"] == 0
    deferred = json.loads(r["deferred_json"])
    assert sorted(d["game_id"] for d in deferred) == sorted([SECOND, GAME_ID])
    taken = {d["game_id"]: dt.datetime.fromisoformat(d["taken_ts"]) for d in deferred}

    pricer: list[FakePricer] = []

    def factory(clock: Clock) -> FakePricer:
        pricer.append(FakePricer(clock))
        return pricer[-1]

    run_tick(_deps(tmp_path, TwoGameKalshi(), T24 + TICK, factory))
    prices = _t(tmp_path, "prices")
    assert prices.height == 2 * len(FIX["markets"]) and prices["priced"].all()
    assert set(prices["pricing_mode"]) == {"live"}
    for g, t in taken.items():  # still as of their own taken_ts
        assert set(prices.filter(pl.col("game_id") == g)["taken_ts"]) == {t}
    assert sorted((g, t) for g, _, t in pricer[0].seen) == sorted(taken.items())
    runs = _t(tmp_path, "price_runs").sort("run_ts")
    assert runs["n_priced"].to_list() == [0, 2] and runs["n_deferred"].to_list() == [0 + 2, 0]
    # a third tick finds nothing left to price
    run_tick(_deps(tmp_path, TwoGameKalshi(), T24 + 2 * TICK, factory))
    assert _t(tmp_path, "prices").height == 2 * len(FIX["markets"])


def test_remaining_games_defer_once_the_half_is_used(tmp_path: Path) -> None:
    def factory(clock: Clock) -> FakePricer:
        return FakePricer(clock, advance=TICK / 2 + M / 60)  # the first game takes too long

    run_tick(_deps(tmp_path, TwoGameKalshi(), T24, factory))
    prices = _t(tmp_path, "prices")
    assert prices["game_id"].unique().to_list() == [GAME_ID]  # the earlier game_id first
    r = _t(tmp_path, "price_runs").row(0, named=True)
    assert r["n_priced"] == 1 and r["n_deferred"] == 1
    assert [d["game_id"] for d in json.loads(r["deferred_json"])] == [SECOND]


def test_deferred_past_the_deadline_stays_pricing_deferred(tmp_path: Path) -> None:
    run_tick(_deps(tmp_path, TwoGameKalshi(), T24, _jump_factory(TICK)))
    pricer: list[FakePricer] = []

    def factory(clock: Clock) -> FakePricer:
        pricer.append(FakePricer(clock))
        return pricer[-1]

    late = KICK - DEADLINE + M  # after kickoff - 10 min, before kickoff
    run_tick(_deps(tmp_path, TwoGameKalshi(), late, factory))
    prices = _t(tmp_path, "prices").filter(pl.col("snapshot_type") == "T-24h")
    assert prices.height == 2 * len(FIX["markets"])
    assert set(prices["unpriced_reason"]) == {lp.PRICING_DEFERRED}
    assert set(prices["pricing_mode"]) == {"live"} and not prices["priced"].any()
    assert all(not p.seen for p in pricer)
    r = _t(tmp_path, "price_runs").sort("run_ts").row(-1, named=True)
    assert r["n_pricing_deferred"] == 2
    # never picked up again
    run_tick(_deps(tmp_path, TwoGameKalshi(), late + TICK, factory))
    assert _t(tmp_path, "prices").filter(pl.col("snapshot_type") == "T-24h").height == prices.height


def test_exactly_at_the_deadline_is_too_late(tmp_path: Path) -> None:
    run_tick(_deps(tmp_path, TwoGameKalshi(), T24, _jump_factory(TICK)))
    clock = Clock(KICK - DEADLINE - dt.timedelta(milliseconds=1))  # first clock() = deadline
    run_tick(_deps(tmp_path, TwoGameKalshi(), KICK, _jump_factory(dt.timedelta(0)), clock=clock))
    prices = _t(tmp_path, "prices").filter(pl.col("snapshot_type") == "T-24h")
    assert set(prices["unpriced_reason"]) == {lp.PRICING_DEFERRED}


def test_deferred_found_after_kickoff_writes_nothing(tmp_path: Path) -> None:
    run_tick(_deps(tmp_path, TwoGameKalshi(), T24, _jump_factory(TICK)))
    run_tick(_deps(tmp_path, TwoGameKalshi(), KICK + M, _jump_factory(dt.timedelta(0))))
    assert _t(tmp_path, "prices").is_empty()
    r = _t(tmp_path, "price_runs").sort("run_ts").row(-1, named=True)
    gone = json.loads(r["past_kickoff_json"])
    assert sorted(d["game_id"] for d in gone) == sorted([SECOND, GAME_ID])
    assert r["n_pricing_deferred"] == 0


def test_a_price_runs_write_failure_never_fails_the_tick(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*a: Any, **k: Any) -> None:
        raise RuntimeError("price_runs write failed")

    monkeypatch.setattr(lp, "_write_run", broken)
    rep = run_scheduled(_deps(tmp_path, TwoGameKalshi(), T24, lambda c: FakePricer(c)))
    assert rep.tick.snapshots_ok == 2
    assert _t(tmp_path, "snapshots").height == 2 * len(FIX["markets"])


# ---- sync 14: "A deferred snapshot first reached at or after kickoff gets no prices rows and
# is counted in price_runs; so is a snapshot whose captured rows cannot be read back." ----


def test_deferred_found_after_kickoff_is_counted_once(tmp_path: Path) -> None:
    run_tick(_deps(tmp_path, TwoGameKalshi(), T24, _jump_factory(TICK)))
    run_tick(_deps(tmp_path, TwoGameKalshi(), KICK + M, _jump_factory(dt.timedelta(0))))
    r = _t(tmp_path, "price_runs").sort("run_ts").row(-1, named=True)
    assert r["n_past_kickoff"] == 2 and r["n_unreadable"] == 0
    # a later tick finds nothing left: the snapshot is not listed (or counted) again
    run_tick(_deps(tmp_path, TwoGameKalshi(), KICK + M + TICK, _jump_factory(dt.timedelta(0))))
    runs = _t(tmp_path, "price_runs").sort("run_ts")
    assert runs["n_past_kickoff"].to_list() == [0, 2]
    assert _t(tmp_path, "prices").is_empty()


def test_a_captured_snapshot_that_cannot_be_read_back_is_counted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = tick_mod.snapshot_from_part

    def flaky(part: Path, rows: pl.DataFrame, status: str) -> lp.SnapshotToPrice:
        if SECOND in set(rows["game_id"]):
            raise OSError("unreadable part")
        return real(part, rows, status)

    monkeypatch.setattr(tick_mod, "snapshot_from_part", flaky)
    rep = run_scheduled(_deps(tmp_path, TwoGameKalshi(), T24, lambda c: FakePricer(c)))
    assert rep.tick.snapshots_ok == 2 and rep.tick.errors == []
    assert _t(tmp_path, "snapshots").height == 2 * len(FIX["markets"])  # capture untouched
    prices = _t(tmp_path, "prices")
    assert set(prices["game_id"]) == {GAME_ID} and prices["priced"].all()
    r = _t(tmp_path, "price_runs").row(0, named=True)
    assert r["n_snapshots"] == 1 and r["n_priced"] == 1 and r["n_unreadable"] == 1
    (u,) = json.loads(r["unreadable_json"])
    assert u["part"].startswith("snapshots/season=2026/") and u["part"].endswith("part.parquet")
    assert u["detail"] == "OSError: unreadable part"


def test_a_tick_whose_only_snapshots_cannot_be_read_back_still_writes_price_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(part: Path, rows: pl.DataFrame, status: str) -> lp.SnapshotToPrice:
        raise OSError("unreadable part")

    monkeypatch.setattr(tick_mod, "snapshot_from_part", broken)
    run_scheduled(_deps(tmp_path, TwoGameKalshi(), T24, lambda c: FakePricer(c)))
    assert _t(tmp_path, "prices").is_empty()
    runs = _t(tmp_path, "price_runs")
    assert runs.height == 1
    r = runs.row(0, named=True)
    assert r["n_snapshots"] == 0 and r["n_unreadable"] == 2


def test_a_deferred_snapshot_that_cannot_be_read_back_is_counted_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_tick(_deps(tmp_path, TwoGameKalshi(), T24, _jump_factory(TICK)))  # both deferred
    real = lp._load_deferred

    def flaky(vdir: Path, d: dict[str, Any]) -> lp.SnapshotToPrice | None:
        if d["game_id"] == SECOND:
            raise OSError("gone")
        return real(vdir, d)

    monkeypatch.setattr(lp, "_load_deferred", flaky)
    run_tick(_deps(tmp_path, TwoGameKalshi(), T24 + TICK, lambda c: FakePricer(c)))
    prices = _t(tmp_path, "prices")
    assert set(prices["game_id"]) == {GAME_ID}
    r = _t(tmp_path, "price_runs").sort("run_ts").row(-1, named=True)
    assert r["n_priced"] == 1 and r["n_unreadable"] == 1
    (u,) = json.loads(r["unreadable_json"])
    assert u["game_id"] == SECOND and u["snapshot_type"] == "T-24h"
    assert u["detail"] == "OSError: gone"
    run_tick(_deps(tmp_path, TwoGameKalshi(), T24 + 2 * TICK, lambda c: FakePricer(c)))
    assert _t(tmp_path, "price_runs").height == 2  # not re-read, not counted again


def test_a_deferred_snapshot_whose_rows_are_missing_is_counted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_tick(_deps(tmp_path, TwoGameKalshi(), T24, _jump_factory(TICK)))
    real = lp._load_deferred
    monkeypatch.setattr(
        lp, "_load_deferred", lambda v, d: None if d["game_id"] == SECOND else real(v, d)
    )
    run_tick(_deps(tmp_path, TwoGameKalshi(), T24 + TICK, lambda c: FakePricer(c)))
    r = _t(tmp_path, "price_runs").sort("run_ts").row(-1, named=True)
    assert r["n_unreadable"] == 1
    (u,) = json.loads(r["unreadable_json"])
    assert u["game_id"] == SECOND and u["detail"] == "no stored rows"
