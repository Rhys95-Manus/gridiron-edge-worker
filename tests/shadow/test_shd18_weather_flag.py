"""SHD-18 weather flag in shadow v0, on synthetic NWS frames.

SHD-18: "The 2026-10-23 weather-risk flag is computed on shadow/v0 from NWS forecasts at each
snapshot. Until fit v5 reaches main, every weather effect is treated as no-signal. Flagged
receiving-yards and receptions rows are logged with the reason weather_flag and excluded from
CLV and SHD-17. Rushing yards is not affected. NWS hourly values count when their hour starts in
[kickoff floored to the hour, kickoff + 4 h). A game whose weather status is no_weather_source,
or with no NWS pull before taken_ts, is flagged no_forecast; a game with an unknown roof is
treated as outdoor. An unexpected unit stops the flag for that game, and its rows are
weather_unit_unexpected."

MTC-05 fallback: "`quantitativePrecipitation` > 0, `snowfallAmount` > 0, or
`probabilityOfPrecipitation` ≥ the threshold (params, initial 40%); gusts no-signal: `windGust`
≥ the threshold (params, initial 40 km/h)."

Synthetic game ids and values only; thresholds are read from params, so the edges follow them.
"""

import datetime as dt
import json
from pathlib import Path

import polars as pl
import pytest

from ge.config import load_params
from ge.shadow import weather_flag as wf

P = load_params().environment
WINDOW_H = int(P.mtc_05_game_window_hours.value)
POP = float(P.mtc_05_flag_precip_probability_pct.value)
GUST = float(P.mtc_05_flag_gust_kmh.value)
H = dt.timedelta(hours=1)
M = dt.timedelta(minutes=1)
GAME = "2026_13_TST_OPP"
OTHER = "2026_13_AAA_BBB"
# A kickoff off the hour, so the floor and the open end are both visible.
KICK = dt.datetime(2026, 12, 6, 18, 25, tzinfo=dt.UTC)
FLOOR = KICK.replace(minute=0)
TAKEN = KICK - 24 * H
_TS = "%Y%m%dT%H%M%SZ"
_HOURLY = {
    "field": pl.Utf8,
    "valid_hour": pl.Datetime("us", "UTC"),
    "value": pl.Float64,
    "uom": pl.Utf8,
    "game_id": pl.Utf8,
}


def calm_hours(start: dt.datetime = FLOOR, n: int = WINDOW_H + 2, game: str = GAME) -> list[dict]:
    """Every NWS field for n hours, nothing reaching a threshold."""
    rows = []
    for i in range(n):
        h = start + i * H
        for field, value in (
            ("quantitativePrecipitation", 0.0),
            ("snowfallAmount", 0.0),
            ("probabilityOfPrecipitation", POP - 1),
            ("windGust", GUST - 0.1),
            ("windSpeed", 10.0),
            ("temperature", 5.0),
        ):
            rows.append(
                {
                    "field": field,
                    "valid_hour": h,
                    "value": value,
                    "uom": wf.EXPECTED_UOM.get(
                        field, "wmoUnit:km_h-1" if field == "windSpeed" else "wmoUnit:degC"
                    ),
                    "game_id": game,
                }
            )
    return rows


def frame(rows: list[dict]) -> pl.DataFrame:
    return pl.DataFrame(rows, schema=_HOURLY)


def set_value(rows: list[dict], field: str, hour: dt.datetime, value: float | None) -> list[dict]:
    out = [dict(r) for r in rows]
    hit = [r for r in out if r["field"] == field and r["valid_hour"] == hour]
    assert len(hit) == 1
    hit[0]["value"] = value
    return out


def flag(rows: list[dict], status: str = "pull", kickoff: dt.datetime = KICK) -> wf.FlagResult:
    return wf.flag_from(frame(rows), status, kickoff)


# ---- the window ----


def test_window_is_floor_of_kickoff_to_kickoff_plus_the_window() -> None:
    start, end = wf.game_window(KICK)
    assert start == FLOOR and end == KICK + WINDOW_H * H


def test_calm_forecast_is_not_flagged() -> None:
    r = flag(calm_hours())
    assert r.flag is False and r.reason is None and r.status == "pull"
    assert r.values_json is not None


def test_kickoff_hour_counts_although_it_starts_before_kickoff() -> None:
    r = flag(set_value(calm_hours(), "windGust", FLOOR, GUST))
    assert r.flag is True and r.reason == "windGust"


def test_hour_before_the_floor_does_not_count() -> None:
    rows = calm_hours(start=FLOOR - H)
    r = flag(set_value(rows, "windGust", FLOOR - H, GUST))
    assert r.flag is False


def test_last_hour_starting_before_kickoff_plus_window_counts() -> None:
    last = (KICK + WINDOW_H * H).replace(minute=0)  # starts before kickoff + 4 h (18:25 -> 22:00)
    assert last < KICK + WINDOW_H * H
    r = flag(set_value(calm_hours(), "quantitativePrecipitation", last, 0.1))
    assert r.flag is True


def test_hour_starting_at_kickoff_plus_window_is_excluded() -> None:
    on_hour = dt.datetime(2026, 12, 6, 18, 0, tzinfo=dt.UTC)  # kickoff on the hour
    end = on_hour + WINDOW_H * H
    r = flag(set_value(calm_hours(start=on_hour), "windGust", end, GUST + 10), kickoff=on_hour)
    assert r.flag is False
    r2 = flag(set_value(calm_hours(start=on_hour), "windGust", end - H, GUST), kickoff=on_hour)
    assert r2.flag is True


# ---- each threshold edge ----


@pytest.mark.parametrize(
    ("field", "below", "at"),
    [
        ("probabilityOfPrecipitation", POP - 1, POP),
        ("windGust", GUST - 0.1, GUST),
        ("quantitativePrecipitation", 0.0, 0.1),
        ("snowfallAmount", 0.0, 0.1),
    ],
)
def test_threshold_edges(field: str, below: float, at: float) -> None:
    hour = FLOOR + 2 * H
    assert flag(set_value(calm_hours(), field, hour, below)).flag is False
    r = flag(set_value(calm_hours(), field, hour, at))
    assert r.flag is True and r.reason == field
    assert json.loads(r.values_json or "{}")[field]["max"] == at


def test_several_reasons_are_sorted_and_joined() -> None:
    rows = set_value(calm_hours(), "windGust", FLOOR + H, GUST + 5)
    rows = set_value(rows, "snowfallAmount", FLOOR + 2 * H, 1.0)
    r = flag(rows)
    assert r.reason == "snowfallAmount|windGust"


def test_null_values_never_set_the_flag() -> None:
    rows = set_value(calm_hours(), "windGust", FLOOR + H, None)
    assert flag(rows).flag is False


def test_temperature_and_wind_speed_never_set_the_flag() -> None:
    rows = set_value(calm_hours(), "windSpeed", FLOOR + H, 200.0)
    rows = set_value(rows, "temperature", FLOOR + H, -30.0)
    assert flag(rows).flag is False


def test_another_games_rows_are_refused() -> None:
    rows = calm_hours() + set_value(calm_hours(game=OTHER), "windGust", FLOOR, GUST + 20)
    with pytest.raises(ValueError, match="one game"):
        flag(rows)


# ---- status, roof, no forecast ----


def test_dome_or_closed_roof_is_never_flagged() -> None:
    r = flag(set_value(calm_hours(), "windGust", FLOOR, GUST + 20), status="skip_roof")
    assert r.flag is False and r.reason is None and r.status == "skip_roof"
    assert flag([], status="skip_roof").flag is False


def test_unknown_roof_is_treated_as_outdoor() -> None:
    assert flag(calm_hours(), status="pull_roof_unknown").flag is False
    r = flag(set_value(calm_hours(), "windGust", FLOOR, GUST), status="pull_roof_unknown")
    assert r.flag is True and r.status == "pull_roof_unknown"


@pytest.mark.parametrize("status", ["no_weather_source", "no_coordinates"])
def test_no_nws_forecast_status_is_no_forecast(status: str) -> None:
    r = flag(calm_hours(), status=status)
    assert r.flag is True and r.reason == wf.NO_FORECAST and r.status == status


def test_no_pull_is_no_forecast() -> None:
    r = flag([], status=None)  # type: ignore[arg-type]
    assert r.flag is True and r.reason == wf.NO_FORECAST and r.status == wf.NO_PULL


def test_outdoor_game_with_no_hour_in_the_window_is_no_forecast() -> None:
    assert flag([], status="pull").reason == wf.NO_FORECAST
    later = calm_hours(start=KICK + WINDOW_H * H + H)
    r = flag(later, status="pull")
    assert r.flag is True and r.reason == wf.NO_FORECAST


def test_unexpected_unit_stops_the_flag() -> None:
    rows = [dict(r) for r in calm_hours()]
    for r in rows:
        if r["field"] == "windGust":
            r["uom"] = "wmoUnit:m_s-1"
    got = flag(rows)
    assert got.flag is True and got.reason == wf.WEATHER_UNIT_UNEXPECTED
    assert "windGust" in (got.values_json or "")


def test_unexpected_unit_outside_the_window_or_on_an_unused_field_is_ignored() -> None:
    rows = [dict(r) for r in calm_hours()]
    for r in rows:
        if r["field"] == "temperature":
            r["uom"] = "wmoUnit:degF"
    assert flag(rows).flag is False


def test_unknown_status_raises() -> None:
    with pytest.raises(ValueError, match="SHD-18"):
        flag(calm_hours(), status="something_new")


def test_flag_from_is_deterministic() -> None:
    rows = set_value(calm_hours(), "windGust", FLOOR + H, GUST + 3)
    assert flag(rows) == flag(list(reversed(rows)))


# ---- reading the raw store, strictly before taken_ts ----


def _plant(root: Path, dataset: str, pulled: dt.datetime, df: pl.DataFrame) -> None:
    out = root / dataset / "season=2026" / f"pulled_at={pulled.strftime(_TS)}"
    out.mkdir(parents=True)
    df.with_columns(pl.lit(pulled).cast(pl.Datetime("us", "UTC")).alias("pulled_at")).write_parquet(
        out / "part.parquet"
    )


def _status(game: str, status: str) -> pl.DataFrame:
    return pl.DataFrame({"game_id": [game], "roof": ["outdoors"], "weather_status": [status]})


def test_reads_the_latest_pulls_before_taken_ts(tmp_path: Path) -> None:
    early = TAKEN - 6 * H
    _plant(tmp_path, "nws_game_status", early, _status(GAME, "pull"))
    _plant(tmp_path, "nws_hourly", early, frame(calm_hours()))
    windy = frame(set_value(calm_hours(), "windGust", FLOOR, GUST + 1))
    _plant(tmp_path, "nws_hourly", TAKEN - 2 * H, windy)
    got = wf.weather_flag(GAME, KICK, TAKEN, root=tmp_path)
    assert got.flag is True and got.reason == "windGust" and got.status == "pull"
    assert got.nws_pulled_at == TAKEN - 2 * H


def test_a_pull_at_or_after_taken_ts_is_not_used(tmp_path: Path) -> None:
    _plant(tmp_path, "nws_game_status", TAKEN - 6 * H, _status(GAME, "pull"))
    _plant(tmp_path, "nws_hourly", TAKEN - 6 * H, frame(calm_hours()))
    windy = frame(set_value(calm_hours(), "windGust", FLOOR, GUST + 1))
    _plant(tmp_path, "nws_hourly", TAKEN, windy)
    _plant(tmp_path, "nws_hourly", TAKEN + dt.timedelta(seconds=1), windy)
    _plant(tmp_path, "nws_game_status", TAKEN, _status(GAME, "skip_roof"))
    got = wf.weather_flag(GAME, KICK, TAKEN, root=tmp_path)
    assert got.flag is False and got.status == "pull"
    assert got.nws_pulled_at == TAKEN - 6 * H


def test_latest_pull_without_the_game_falls_back_to_one_with_it(tmp_path: Path) -> None:
    _plant(tmp_path, "nws_game_status", TAKEN - 6 * H, _status(GAME, "no_weather_source"))
    _plant(tmp_path, "nws_game_status", TAKEN - 1 * H, _status(OTHER, "pull"))
    got = wf.weather_flag(GAME, KICK, TAKEN, root=tmp_path)
    assert got.status == "no_weather_source" and got.reason == wf.NO_FORECAST


def test_no_status_pull_before_taken_ts_is_no_forecast(tmp_path: Path) -> None:
    _plant(tmp_path, "nws_game_status", TAKEN + H, _status(GAME, "pull"))
    got = wf.weather_flag(GAME, KICK, TAKEN, root=tmp_path)
    assert got.flag is True and got.reason == wf.NO_FORECAST and got.status == wf.NO_PULL
    assert got.nws_pulled_at is None
    empty = wf.weather_flag(GAME, KICK, TAKEN, root=tmp_path / "nothing")
    assert empty.reason == wf.NO_FORECAST


def test_dome_reads_no_hourly_rows(tmp_path: Path) -> None:
    _plant(tmp_path, "nws_game_status", TAKEN - H, _status(GAME, "skip_roof"))
    got = wf.weather_flag(GAME, KICK, TAKEN, root=tmp_path)
    assert got.flag is False and got.nws_pulled_at == TAKEN - H


def test_only_the_games_season_is_opened(tmp_path: Path) -> None:
    _plant(tmp_path, "nws_game_status", TAKEN - H, _status(GAME, "pull"))
    _plant(tmp_path, "nws_hourly", TAKEN - H, frame(calm_hours()))
    for ds in ("nws_game_status", "nws_hourly"):
        bad = tmp_path / ds / "season=2025" / "pulled_at=20261101T000000Z"
        bad.mkdir(parents=True)
        (bad / "part.parquet").write_bytes(b"not a parquet file")
    assert wf.weather_flag(GAME, KICK, TAKEN, root=tmp_path).flag is False


def test_naive_taken_ts_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        wf.weather_flag(GAME, KICK, TAKEN.replace(tzinfo=None), root=tmp_path)
