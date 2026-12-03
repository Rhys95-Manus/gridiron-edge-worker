"""SHD-22 / SHD-19 the after-the-fact job (ge.shadow.after_the_fact), on a fake clock, fake Kalshi
(saved 2026 fixture, cloned to a second game), a temporary shadow store and fake pricers.

SHD-22 (sync 15): "After-the-fact pricing reuses the PRV-02 mapping stored at capture and
re-checks it at taken_ts; a disagreement is unpriced as prv02_recheck_mismatch. The re-check maps
each market from its stored market record with the rosters_weekly pull read strictly before
taken_ts. The after-the-fact job is tick glue outside the frozen module set and calls the frozen
pricing entry point. After-the-fact pricing runs in the live folder with the tick disabled."
SHD-23 (sync 15): "The CLV report and SHD-17 use each snapshot's latest snapshot_status".
Session 8E brief: it prices every ok/ok_late T-24h and T-90m snapshot (by latest status) that
has no prices row yet and was taken before the deploy, writes prices, price_inputs and one
price_runs row, and refuses to run if ShadowTick is enabled or running, if the freeze check
fails, or outside the live folder; --dry-run writes nothing.
"""

import datetime as dt
import json
import os
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from ge.shadow import after_the_fact as atf
from ge.shadow import pricing as pr
from ge.shadow.freeze import FREEZE_REL, FreezeCheck
from ge.shadow.pricing_inputs import as_of_for
from ge.shadow.reader import read_table
from ge.shadow.snapshot import MapResult
from ge.shadow.store import MANIFEST, ShadowStore, verify_store
from ge.shadow.tick import TickDeps, run_tick
from tests.shadow.test_shd03_tick import FIX, GAME_ID, SCHED_PULLED, Clock, FakeKalshi
from tests.shadow.test_shd03_tick import K as KICK
from tests.shadow.test_shd23_live_pricing import SECOND, TwoGameKalshi
from tests.shadow.test_shd23_live_pricing import FakePricer as LiveFakePricer

H = dt.timedelta(hours=1)
M = dt.timedelta(minutes=1)
SCHED = pl.DataFrame(
    [r for r in FIX["schedules"] if r["game_id"] in (GAME_ID, SECOND, "2026_11_LV_DEN")]
)
FREEZE_OK = FreezeCheck(True, "f" * 64, ())
T24 = KICK - 24 * H - M
T90 = KICK - 90 * M - M
AFTER = KICK + 3 * H  # the job runs after the games


def _gsis(name: str) -> str:
    return "00-" + str(sum(map(ord, name)) % 10_000_000).zfill(7)


def mapping_mapper(season: int, as_of: dt.datetime) -> Any:
    """Maps every (name, team) to a made-up gsis_id; team = the Kalshi code."""

    def m(name: str, team: str, week: int) -> MapResult:
        return MapResult(True, None, _gsis(name), team, week, as_of)

    return m


def _deps(
    root: Path, k: FakeKalshi, clock: Clock, factory: Callable[[Clock], Any] | None = None
) -> TickDeps:
    return TickDeps(
        store=ShadowStore("0", root=root, base=root, clock=clock),
        kalshi=k,
        clock=clock,
        season=2026,
        raw_schedules=lambda season: (SCHED, SCHED_PULLED),
        pull_schedules=lambda season: SCHED,
        mapper_factory=mapping_mapper,
        code_commit="abc",
        pricer_factory=None if factory is None else (lambda: factory(clock)),
    )


def _capture(root: Path, at: dt.datetime, factory: Callable[[Clock], Any] | None = None) -> Clock:
    clock = Clock(at)
    run_tick(_deps(root, TwoGameKalshi(), clock, factory))
    return clock


def _t(root: Path, table: str) -> pl.DataFrame:
    return read_table(root / "v0", table)


def _manifest_lines(root: Path) -> int:
    return len((root / "v0" / MANIFEST).read_text(encoding="utf-8").splitlines())


class FakeAtfPricer:
    """Prices every market at p = 0.5, after the fact; raises for the games in `fail`."""

    def __init__(self, *, freeze: FreezeCheck = FREEZE_OK, fail: frozenset[str] = frozenset()):
        self.freeze = freeze
        self.fail = fail
        self.calls: list[tuple[atf.SnapshotToPrice, dict[str, pr.Recheck]]] = []

    def price(
        self,
        snap: atf.SnapshotToPrice,
        *,
        recheck: dict[str, pr.Recheck],
        priced_at: dt.datetime,
    ) -> pr.PricedSnapshot:
        self.calls.append((snap, dict(recheck)))
        if snap.game_id in self.fail:
            raise RuntimeError(f"boom {snap.game_id}")
        base = pr.unpriced_snapshot(
            snap.rows,
            reason="unused",
            detail=None,
            pricing_mode=atf.AFTER_THE_FACT,
            snapshot_status=snap.snapshot_status,
            priced_at=priced_at,
            freeze_id=self.freeze.freeze_id,
            snapshot_part_sha256=snap.part_sha256,
        )
        n = base.height
        df = base.with_columns(
            pl.Series("priced", [i % 2 == 0 for i in range(n)]),
            pl.Series("unpriced_reason", [None if i % 2 == 0 else "no_match" for i in range(n)]),
            pl.lit(0.5).alias("p_yes"),
        )
        inputs = [
            {
                "game_id": snap.game_id,
                "snapshot_type": snap.snapshot_type,
                "taken_ts": snap.taken_ts,
                "as_of": as_of_for(snap.taken_ts),
                "dataset": "rosters_weekly",
                "season": snap.season,
                "pulled_at": snap.taken_ts - H,
                "path": "x",
                "content_sha256": "0" * 64,
                "n_rows": 1,
                "note": None,
                "pricing_mode": atf.AFTER_THE_FACT,
            }
        ]
        return pr.PricedSnapshot(df, inputs)


def _run(
    root: Path,
    pricer: Any,
    *,
    dry_run: bool = False,
    at: dt.datetime = AFTER,
    mapper: Any = mapping_mapper,
) -> atf.AfterTheFactReport:
    return atf.run_after_the_fact(
        store=ShadowStore("0", root=root, base=root, clock=Clock(at)),
        season=2026,
        pricer=pricer,
        clock=Clock(at),
        code_commit="def",
        mapper_factory=mapper,
        dry_run=dry_run,
    )


# ---- refusals: live folder, ShadowTick, freeze ----

SCHTASKS_HEAD = (
    '"HostName","TaskName","Next Run Time","Status","Last Result","Scheduled Task State"'
)


def _schtasks(status: str, state: str) -> str:
    return f'{SCHTASKS_HEAD}\n"H","{atf.TICK_TASK}","N/A","{status}","0","{state}"\n'


def test_task_state_is_read_from_schtasks_csv() -> None:
    assert atf.parse_task_state(_schtasks("Ready", "Enabled")) == atf.TaskState(True, False)
    assert atf.parse_task_state(_schtasks("Disabled", "Disabled")) == atf.TaskState(False, False)
    assert atf.parse_task_state(_schtasks("Running", "Disabled")) == atf.TaskState(False, True)


def test_unreadable_task_state_is_refused() -> None:
    with pytest.raises(atf.Refused):
        atf.parse_task_state("")
    with pytest.raises(atf.Refused):
        atf.parse_task_state('"HostName","TaskName"\n"H","x"\n')


@pytest.mark.parametrize(
    ("branch", "task", "ok"),
    [
        (atf.LIVE_BRANCH, atf.TaskState(False, False), True),
        ("shadow/v0", atf.TaskState(False, False), False),
        (None, atf.TaskState(False, False), False),
        (atf.LIVE_BRANCH, atf.TaskState(True, False), False),
        (atf.LIVE_BRANCH, atf.TaskState(False, True), False),
        (atf.LIVE_BRANCH, atf.TaskState(True, True), False),
    ],
)
def test_preflight_refuses_outside_the_live_folder_or_with_the_tick_on(
    branch: str | None, task: atf.TaskState, ok: bool
) -> None:
    if ok:
        atf.preflight(branch=branch, task=task)
    else:
        with pytest.raises(atf.Refused):
            atf.preflight(branch=branch, task=task)


def test_failed_freeze_check_is_refused_and_writes_nothing(tmp_path: Path) -> None:
    _capture(tmp_path, T24)
    before = _manifest_lines(tmp_path)
    bad = FakeAtfPricer(freeze=FreezeCheck(False, "e" * 64, ("x: missing",)))
    with pytest.raises(atf.Refused, match="freeze"):
        _run(tmp_path, bad)
    assert bad.calls == []
    assert _manifest_lines(tmp_path) == before


# ---- what is priced ----


def test_prices_ok_snapshots_with_no_prices_row_after_the_fact(tmp_path: Path) -> None:
    _capture(tmp_path, T24)  # capture only (no pricer): two T-24h snapshots, status ok
    before = _manifest_lines(tmp_path)
    p = FakeAtfPricer()
    rep = _run(tmp_path, p)
    assert sorted(s.game_id for s, _ in p.calls) == sorted([GAME_ID, SECOND])
    prices = _t(tmp_path, "prices")
    n = len(FIX["markets"])
    assert prices.height == 2 * n
    assert set(prices["pricing_mode"]) == {atf.AFTER_THE_FACT}
    inputs = _t(tmp_path, "price_inputs")
    assert inputs.height == 2 and set(inputs["pricing_mode"]) == {atf.AFTER_THE_FACT}
    runs = _t(tmp_path, "price_runs")
    assert runs.height == 1  # one price_runs row for the whole call
    r = runs.row(0, named=True)
    assert r["pricing_mode"] == atf.AFTER_THE_FACT
    assert r["freeze_ok"] is True and r["freeze_id"] == FREEZE_OK.freeze_id
    assert r["n_snapshots"] == 2 and r["n_priced"] == 2 and r["n_pricing_error"] == 0
    assert r["code_commit"] == "def" and r["outcome"] == "ok"
    assert rep.n_priced == 2 and rep.n_rows == 2 * n
    # every write is a new partition: 2 snapshots x (prices + price_inputs) + price_runs
    assert _manifest_lines(tmp_path) == before + 5
    assert verify_store(tmp_path, "0") == []


def test_a_second_run_finds_nothing_to_price(tmp_path: Path) -> None:
    _capture(tmp_path, T24)
    _run(tmp_path, FakeAtfPricer())
    before = _manifest_lines(tmp_path)
    p = FakeAtfPricer()
    rep = _run(tmp_path, p, at=AFTER + H)
    assert p.calls == [] and rep.n_snapshots == 0
    assert rep.skipped == {"already_priced": 2}
    assert _manifest_lines(tmp_path) == before  # nothing to price: no price_runs row
    assert _t(tmp_path, "price_runs").height == 1


def test_latest_status_decides_and_invalid_snapshots_are_skipped(tmp_path: Path) -> None:
    _capture(tmp_path, T24)
    st = _t(tmp_path, "snapshot_status").filter(pl.col("game_id") == SECOND)
    later = st.drop("shadow_version", "written_at").with_columns(
        pl.lit("invalid_kickoff_moved").alias("status")
    )
    ShadowStore("0", root=tmp_path, base=tmp_path, clock=Clock(T24 + H)).append(
        "snapshot_status", later, season=2026, week=int(later["week"][0])
    )
    p = FakeAtfPricer()
    rep = _run(tmp_path, p)
    assert [s.game_id for s, _ in p.calls] == [GAME_ID]
    assert p.calls[0][0].snapshot_status == "ok"
    assert rep.skipped == {"status:invalid_kickoff_moved": 1}
    assert set(_t(tmp_path, "prices")["game_id"]) == {GAME_ID}


def test_snapshots_with_live_prices_rows_are_not_priced_again(tmp_path: Path) -> None:
    _capture(tmp_path, T24, lambda c: LiveFakePricer(c))  # live pricing at capture
    p = FakeAtfPricer()
    rep = _run(tmp_path, p)
    assert p.calls == [] and rep.skipped == {"already_priced": 2}


def test_old_code_snapshots_are_priced_and_live_priced_ones_are_not(tmp_path: Path) -> None:
    # T-24h captured by the old code (no pricer), then the deploy: the T-90m tick prices live.
    _capture(tmp_path, T24)
    _capture(tmp_path, T90, lambda c: LiveFakePricer(c))
    assert _t(tmp_path, "price_runs").height == 1
    p = FakeAtfPricer()
    rep = _run(tmp_path, p)
    assert sorted((s.game_id, s.snapshot_type) for s, _ in p.calls) == sorted(
        [(GAME_ID, "T-24h"), (SECOND, "T-24h")]
    )
    assert rep.skipped == {"already_priced": 2}
    assert rep.cutoff is not None and rep.cutoff > max(s.taken_ts for s, _ in p.calls)


def test_after_deploy_cutoff_is_the_first_live_price_runs_row(tmp_path: Path) -> None:
    _capture(tmp_path, T24)  # before the deploy, no prices rows
    store = ShadowStore("0", root=tmp_path, base=tmp_path, clock=Clock(T24 + H))
    store.append(
        "price_runs",
        [{"run_ts": T24 - H, "pricing_mode": "live", "n_snapshots": 0}],
        season=2026,
        week=0,
    )
    p = FakeAtfPricer()
    rep = _run(tmp_path, p)
    assert p.calls == []
    assert rep.skipped == {"after_deploy": 2}
    assert rep.cutoff == T24 - H


def test_unknown_or_missed_status_and_other_types_are_not_priced(tmp_path: Path) -> None:
    _capture(tmp_path, KICK - 2 * M)  # T-close-book only
    p = FakeAtfPricer()
    rep = _run(tmp_path, p)
    assert p.calls == [] and rep.n_snapshots == 0
    assert set(rep.skipped) <= {"snapshot_type:T-close-book"}


# ---- the PRV-02 re-check ----


def test_recheck_maps_each_market_from_its_stored_record_strictly_before_taken_ts(
    tmp_path: Path,
) -> None:
    _capture(tmp_path, T24)
    seen: list[tuple[int, dt.datetime]] = []
    calls: list[tuple[str, str, int]] = []

    def mapper(season: int, as_of: dt.datetime) -> Any:
        seen.append((season, as_of))
        inner = mapping_mapper(season, as_of)

        def m(name: str, team: str, week: int) -> MapResult:
            calls.append((name, team, week))
            return inner(name, team, week)

        return m

    p = FakeAtfPricer()
    _run(tmp_path, p, mapper=mapper)
    snaps = _t(tmp_path, "snapshots")
    for snap, recheck in p.calls:
        assert (2026, snap.taken_ts - dt.timedelta(microseconds=1)) in seen
        rows = snaps.filter(pl.col("game_id") == snap.game_id)
        mapped = rows.filter(pl.col("prv01_in_scope") & pl.col("prv02_mapped"))
        assert mapped.height > 0
        assert set(recheck) == set(mapped["ticker"])
        for r in mapped.iter_rows(named=True):
            rc = recheck[r["ticker"]]
            assert (rc.mapped, rc.gsis_id, rc.nflverse_team) == (
                True,
                r["gsis_id"],
                r["nflverse_team"],
            )
    assert calls and all(w == int(snaps["week"][0]) for _, _, w in calls)


def test_recheck_disagreement_comes_back_from_the_mapper(tmp_path: Path) -> None:
    _capture(tmp_path, T24)

    def unmapped(season: int, as_of: dt.datetime) -> Any:
        def m(name: str, team: str, week: int) -> MapResult:
            return MapResult(False, "no_match", None, None, None, None)

        return m

    p = FakeAtfPricer()
    _run(tmp_path, p, mapper=unmapped)
    for _, recheck in p.calls:
        assert recheck and all(not rc.mapped and rc.gsis_id is None for rc in recheck.values())


def test_the_frozen_entry_point_is_called_after_the_fact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _capture(tmp_path, T24)
    got: list[dict[str, Any]] = []

    def fake_price_snapshot(rows: pl.DataFrame, **kw: Any) -> pl.DataFrame:
        got.append(kw)
        return pr.unpriced_snapshot(
            rows,
            reason="unused",
            detail=None,
            pricing_mode=kw["pricing_mode"],
            snapshot_status=kw["snapshot_status"],
            priced_at=kw["priced_at"],
            freeze_id=kw["freeze"].freeze_id,
            snapshot_part_sha256=kw["snapshot_part_sha256"],
        )

    monkeypatch.setattr(pr, "price_snapshot", fake_price_snapshot)
    monkeypatch.setattr(atf, "weather_flag", lambda *a, **k: "W")
    monkeypatch.setattr(atf, "open_game_for_pricing", lambda *a, **k: None)
    fp = pr.FrozenPricer(FREEZE_OK, 2026, repo_root=tmp_path, data_root=tmp_path / "raw")
    monkeypatch.setattr(fp, "model", lambda: "MODEL")
    rep = _run(tmp_path, atf.FrozenAfterTheFactPricer(fp), dry_run=True)
    assert len(got) == 2 and rep.n_priced == 2
    for kw in got:
        assert kw["pricing_mode"] == atf.AFTER_THE_FACT
        assert kw["recheck"] and kw["freeze"] is FREEZE_OK
        assert kw["model"] == "MODEL" and kw["weather"] == "W"


# ---- dry run, errors, unreadable parts ----


def test_dry_run_writes_nothing_and_counts_per_snapshot_and_reason(tmp_path: Path) -> None:
    _capture(tmp_path, T24)
    before = _manifest_lines(tmp_path)
    files = sorted(p.as_posix() for p in (tmp_path / "v0").rglob("*"))
    rep = _run(tmp_path, FakeAtfPricer(), dry_run=True)
    assert _manifest_lines(tmp_path) == before
    assert sorted(p.as_posix() for p in (tmp_path / "v0").rglob("*")) == files
    n = len(FIX["markets"])
    assert rep.n_snapshots == 2 and rep.n_rows == 2 * n
    assert len(rep.results) == 2
    for res in rep.results:
        assert res.rows == n
        assert res.priced == (n + 1) // 2
        assert res.unpriced == ({"no_match": n // 2} if n // 2 else {})
    totals = rep.totals_by_reason()
    assert totals["priced"] == 2 * ((n + 1) // 2)
    lines = rep.lines()
    assert any(GAME_ID in ln and "T-24h" in ln for ln in lines)
    assert any(ln.startswith("total") for ln in lines)


def test_one_snapshot_error_leaves_its_rows_pricing_error(tmp_path: Path) -> None:
    _capture(tmp_path, T24)
    rep = _run(tmp_path, FakeAtfPricer(fail=frozenset({SECOND})))
    prices = _t(tmp_path, "prices")
    bad = prices.filter(pl.col("game_id") == SECOND)
    assert set(bad["unpriced_reason"]) == {"pricing_error"}
    assert set(bad["pricing_mode"]) == {atf.AFTER_THE_FACT}
    assert all("RuntimeError: boom" in d for d in bad["reason_detail"])
    r = _t(tmp_path, "price_runs").row(0, named=True)
    assert r["n_priced"] == 1 and r["n_pricing_error"] == 1 and r["outcome"] == "ok"
    assert rep.n_pricing_error == 1
    assert verify_store(tmp_path, "0") == []


def test_dry_run_error_is_counted_not_written(tmp_path: Path) -> None:
    _capture(tmp_path, T24)
    before = _manifest_lines(tmp_path)
    rep = _run(tmp_path, FakeAtfPricer(fail=frozenset({SECOND})), dry_run=True)
    assert rep.n_pricing_error == 1
    assert _manifest_lines(tmp_path) == before


def test_an_unreadable_part_is_counted_once_in_price_runs(tmp_path: Path) -> None:
    _capture(tmp_path, T24)
    parts = sorted((tmp_path / "v0" / "snapshots").rglob("part.parquet"))
    victim = parts[0]
    os.chmod(victim, stat.S_IWRITE | stat.S_IREAD)
    victim.write_bytes(b"not parquet")
    p = FakeAtfPricer()
    rep = _run(tmp_path, p)
    assert rep.n_unreadable == 1
    r = _t(tmp_path, "price_runs").row(0, named=True)
    assert r["n_unreadable"] == 1
    listed = json.loads(r["unreadable_json"])
    assert len(listed) == 1 and listed[0]["part"].endswith("part.parquet")
    assert "snapshots/" in listed[0]["part"]


# ---- the command ----


def test_cli_needs_the_after_the_fact_flag() -> None:
    from typer.testing import CliRunner

    from ge.cli import app

    res = CliRunner().invoke(app, ["shadow", "price"])
    assert res.exit_code == 2 and "--after-the-fact" in res.output


@pytest.mark.parametrize(
    ("branch", "task"),
    [("shadow/v0", atf.TaskState(False, False)), (atf.LIVE_BRANCH, atf.TaskState(True, False))],
)
def test_cli_refuses_before_any_freeze_check_or_store_read(
    monkeypatch: pytest.MonkeyPatch, branch: str, task: atf.TaskState
) -> None:
    from typer.testing import CliRunner

    from ge.cli import app

    def boom(*a: Any, **k: Any) -> Any:
        raise AssertionError("must not be reached")

    monkeypatch.setattr(atf, "current_branch", lambda root: branch)
    monkeypatch.setattr(atf, "query_tick_task", lambda: task)
    monkeypatch.setattr(pr, "frozen_pricer", boom)
    monkeypatch.setattr(atf, "run_after_the_fact", boom)
    for args in (["--after-the-fact"], ["--after-the-fact", "--dry-run"]):
        res = CliRunner().invoke(app, ["shadow", "price", *args])
        assert res.exit_code == 1 and "REFUSED" in res.output


# ---- outside the frozen module set ----


def test_the_job_is_outside_the_frozen_module_set() -> None:
    import yaml

    from ge.config import REPO_ROOT

    manifest = yaml.safe_load((REPO_ROOT / FREEZE_REL).read_text(encoding="utf-8"))
    mods = set(manifest["modules"])
    assert "src/ge/shadow/after_the_fact.py" not in mods
    assert "src/ge/shadow/live_pricing.py" not in mods
