"""SHD-21 price storage: three append-only tables in the SHD-14 store and their rules.

SHD-21: "Prices are written to three append-only store tables: prices (one row per market row of
a priced snapshot, priced or not), price_runs (one row per pricing call) and price_inputs (one row
per priced snapshot and dataset, recording the pull used). Capture rows are never changed. A
prices row must match an existing snapshots row; a second prices row for the same snapshot row
and pricing_mode is refused; live prices rows are written before kickoff."
SHD-22: "Every pricing input is a pull with pulled_at strictly before the snapshot's taken_ts".
Rows here are synthetic (no real-world facts)."""

import datetime as dt
from pathlib import Path

import pytest

from ge.config import REPO_ROOT
from ge.shadow.store import (
    PRICE_TABLES,
    TABLES,
    KickoffPassed,
    ShadowStore,
    StoreError,
    StorePathError,
    verify_store,
)

TAKEN = dt.datetime(2026, 11, 22, 18, 0, 5, tzinfo=dt.UTC)
KICK = dt.datetime(2026, 11, 23, 18, 0, tzinfo=dt.UTC)


class Clock:
    def __init__(self, t: dt.datetime) -> None:
        self.t = t

    def __call__(self) -> dt.datetime:
        self.t += dt.timedelta(microseconds=1)
        return self.t


def _store(tmp_path: Path, t: dt.datetime = TAKEN) -> ShadowStore:
    return ShadowStore("0", root=tmp_path, base=tmp_path, clock=Clock(t))


def _key(ticker: str = "T0") -> dict[str, object]:
    return {
        "game_id": "G1",
        "snapshot_type": "T-24h",
        "taken_ts": TAKEN,
        "ticker": ticker,
        "kickoff_utc": KICK,
    }


def _snapshots(store: ShadowStore, n: int = 2) -> None:
    rows = [
        {**_key(f"T{i}"), "pricing_mode": "live", "unpriced_reason": "pricer_not_frozen"}
        for i in range(n)
    ]
    store.append("snapshots", rows, season=2026, week=12)


def _price(ticker: str = "T0", mode: str = "live") -> dict[str, object]:
    return {**_key(ticker), "pricing_mode": mode, "priced": False, "unpriced_reason": "x"}


def test_the_three_price_tables_are_store_tables() -> None:
    assert {"prices", "price_runs", "price_inputs"} == PRICE_TABLES
    assert PRICE_TABLES <= TABLES


def test_a_prices_row_matching_a_snapshot_row_is_written(tmp_path: Path) -> None:
    s = _store(tmp_path)
    _snapshots(s)
    s.append("prices", [_price("T0"), _price("T1")], season=2026, week=12)
    assert verify_store(tmp_path, "0") == []


def test_a_prices_row_with_no_snapshot_row_is_refused(tmp_path: Path) -> None:
    s = _store(tmp_path)
    _snapshots(s)
    with pytest.raises(StoreError, match=r"SHD-21.*snapshots row"):
        s.append("prices", [_price("T9")], season=2026, week=12)


@pytest.mark.parametrize("field", ["game_id", "snapshot_type", "taken_ts", "ticker"])
def test_every_key_field_must_match(tmp_path: Path, field: str) -> None:
    s = _store(tmp_path)
    _snapshots(s)
    row = _price("T0")
    row[field] = TAKEN + dt.timedelta(seconds=1) if field == "taken_ts" else "other"
    with pytest.raises(StoreError, match="SHD-21"):
        s.append("prices", [row], season=2026, week=12)


def test_a_snapshot_in_another_week_partition_does_not_match(tmp_path: Path) -> None:
    s = _store(tmp_path)
    _snapshots(s)
    with pytest.raises(StoreError, match="SHD-21"):
        s.append("prices", [_price("T0")], season=2026, week=13)


def test_a_second_prices_row_for_the_same_key_and_mode_is_refused(tmp_path: Path) -> None:
    s = _store(tmp_path)
    _snapshots(s)
    s.append("prices", [_price("T0")], season=2026, week=12)
    with pytest.raises(StoreError, match=r"SHD-21.*second prices row"):
        s.append("prices", [_price("T0")], season=2026, week=12)


def test_a_duplicate_inside_one_write_is_refused(tmp_path: Path) -> None:
    s = _store(tmp_path)
    _snapshots(s)
    with pytest.raises(StoreError, match=r"SHD-21.*second prices row"):
        s.append("prices", [_price("T0"), _price("T0")], season=2026, week=12)


def test_the_same_key_in_the_other_mode_is_allowed(tmp_path: Path) -> None:
    s = _store(tmp_path)
    _snapshots(s)
    s.append("prices", [_price("T0", "live")], season=2026, week=12)
    s.append("prices", [_price("T0", "after_the_fact")], season=2026, week=12)


def test_live_prices_rows_are_written_before_kickoff(tmp_path: Path) -> None:
    s = _store(tmp_path)
    _snapshots(s)
    late = ShadowStore("0", root=tmp_path, base=tmp_path, clock=Clock(KICK))
    with pytest.raises(KickoffPassed, match="SHD-21"):
        late.append("prices", [_price("T0", "live")], season=2026, week=12)


def test_after_the_fact_prices_rows_may_be_written_after_kickoff(tmp_path: Path) -> None:
    s = _store(tmp_path)
    _snapshots(s)
    late = ShadowStore("0", root=tmp_path, base=tmp_path, clock=Clock(KICK))
    late.append("prices", [_price("T0", "after_the_fact")], season=2026, week=12)


def test_prices_rows_need_their_key_columns(tmp_path: Path) -> None:
    s = _store(tmp_path)
    _snapshots(s)
    row = _price("T0")
    del row["taken_ts"]
    with pytest.raises(StoreError, match="SHD-21"):
        s.append("prices", [row], season=2026, week=12)


def _input(pulled: dt.datetime | None) -> dict[str, object]:
    return {
        "game_id": "G1",
        "snapshot_type": "T-24h",
        "taken_ts": TAKEN,
        "dataset": "pbp",
        "pulled_at": pulled,
        "pricing_mode": "live",
    }


def test_price_inputs_pulled_before_taken_ts_are_written(tmp_path: Path) -> None:
    _store(tmp_path).append(
        "price_inputs",
        [_input(TAKEN - dt.timedelta(seconds=1)), _input(None)],
        season=2026,
        week=12,
    )


@pytest.mark.parametrize("delta", [dt.timedelta(0), dt.timedelta(microseconds=1)])
def test_a_price_input_pulled_at_or_after_taken_ts_is_refused(
    tmp_path: Path, delta: dt.timedelta
) -> None:
    with pytest.raises(StoreError, match="SHD-22"):
        _store(tmp_path).append("price_inputs", [_input(TAKEN + delta)], season=2026, week=12)


def test_capture_rows_are_not_changed_by_a_price_write(tmp_path: Path) -> None:
    s = _store(tmp_path)
    _snapshots(s)
    before = sorted(p.read_bytes() for p in (tmp_path / "v0" / "snapshots").rglob("*.parquet"))
    s.append("prices", [_price("T0")], season=2026, week=12)
    after = sorted(p.read_bytes() for p in (tmp_path / "v0" / "snapshots").rglob("*.parquet"))
    assert before == after


def test_the_price_writer_refuses_data_raw() -> None:
    """SHD-14's guard is on the store root, so it covers the price tables too."""
    with pytest.raises(StorePathError, match="data/raw"):
        ShadowStore("0", root=REPO_ROOT / "data" / "raw" / "shadow_test")
