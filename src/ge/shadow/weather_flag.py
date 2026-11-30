"""SHD-18 weather flag in shadow v0 (MTC-05 fallback, every weather effect no-signal).

SHD-18: "The 2026-10-23 weather-risk flag is computed on shadow/v0 from NWS forecasts at each
snapshot. Until fit v5 reaches main, every weather effect is treated as no-signal. Flagged
receiving-yards and receptions rows are logged with the reason weather_flag and excluded from
CLV and SHD-17. Rushing yards is not affected. NWS hourly values count when their hour starts in
[kickoff floored to the hour, kickoff + 4 h). A game whose weather status is no_weather_source,
or with no NWS pull before taken_ts, is flagged no_forecast; a game with an unknown roof is
treated as outdoor. An unexpected unit stops the flag for that game, and its rows are
weather_unit_unexpected."

MTC-05 fallback: an outdoor game is flagged when "it has no NWS forecast at decision time" or
the forecast, in any hour of the game window, shows "`quantitativePrecipitation` > 0,
`snowfallAmount` > 0, or `probabilityOfPrecipitation` ≥ the threshold (params, initial 40%)" or
"`windGust` ≥ the threshold (params, initial 40 km/h)". "Roof `dome` or `closed`: weather is
ignored."

Readings (session 8C report): a no_coordinates game (outdoor, no point to ask NWS) has no NWS
forecast, so it is no_forecast like no_weather_source; an outdoor game whose pulls hold no
flag-field hour in the window is no_forecast; null values never set the flag; the units are
checked on the four flag fields' rows inside the window. The status and the hourly rows are each
the game's latest pull strictly before taken_ts (SHD-22, read through BT-01's observations with
as_of = taken_ts - 1 us), from the game's season only.

Data: NWS api.weather.gov (DATA-06).
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import polars as pl

from ge.config import Params, load_params
from ge.ingest.raw import DATA_ROOT
from ge.shadow.pricing_inputs import as_of_for
from ge.store.vintage import observations

SPEC_ID = "SHD-18"
NO_FORECAST = "no_forecast"
WEATHER_UNIT_UNEXPECTED = "weather_unit_unexpected"
NO_PULL = "no_pull"  # weather_status when no nws_game_status pull before taken_ts holds the game
STATUS_DATASET = "nws_game_status"
HOURLY_DATASET = "nws_hourly"
# DATA-06 keeps NWS's own units (uom column); these are the units the MTC-05 thresholds are in.
EXPECTED_UOM = {
    "quantitativePrecipitation": "wmoUnit:mm",
    "snowfallAmount": "wmoUnit:mm",
    "probabilityOfPrecipitation": "wmoUnit:percent",
    "windGust": "wmoUnit:km_h-1",
}
_SKIP = frozenset({"skip_roof"})  # MTC-05: roof dome or closed, weather ignored
_OUTDOOR = frozenset({"pull", "pull_roof_unknown"})  # SHD-18: unknown roof treated as outdoor
_NO_SOURCE = frozenset({"no_weather_source", "no_coordinates"})  # no NWS forecast


@dataclass(frozen=True)
class FlagResult:
    """flag_from's verdict: the weather status seen, whether the game is flagged, why (None,
    no_forecast, weather_unit_unexpected, or the flag fields that set it, sorted and joined by
    '|'), and the window values (JSON)."""

    status: str
    flag: bool
    reason: str | None
    values_json: str | None


@dataclass(frozen=True)
class WeatherFlag:
    """SHD-18 for one game at one snapshot: FlagResult plus the NWS pull used (the hourly pull
    when one was read, else the status pull; None with no pull)."""

    status: str
    flag: bool
    reason: str | None
    values_json: str | None
    nws_pulled_at: dt.datetime | None


def game_window(
    kickoff: dt.datetime, params: Params | None = None
) -> tuple[dt.datetime, dt.datetime]:
    """SHD-18: [kickoff floored to the hour, kickoff + the MTC-05 window)."""
    if kickoff.tzinfo is None or kickoff.utcoffset() is None:
        raise ValueError(f"{SPEC_ID}: kickoff must be timezone-aware")
    p = (params or load_params()).environment
    k = kickoff.astimezone(dt.UTC)
    return k.replace(minute=0, second=0, microsecond=0), k + dt.timedelta(
        hours=float(p.mtc_05_game_window_hours.value)
    )


def _dumps(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, default=str)


def flag_from(
    hours: pl.DataFrame,
    status: str | None,
    kickoff: dt.datetime,
    params: Params | None = None,
) -> FlagResult:
    """SHD-18 / MTC-05 fallback, pure. `hours` are one game's NWS hourly rows (field,
    valid_hour, value, uom; a game_id column, if any, must hold one game) and `status` the
    game's weather_status, None when there is no pull."""
    if "game_id" in hours.columns and hours["game_id"].n_unique() > 1:
        raise ValueError(f"{SPEC_ID}: flag_from takes one game's hourly rows")
    p = params or load_params()
    env = p.environment
    pop = float(env.mtc_05_flag_precip_probability_pct.value)
    gust = float(env.mtc_05_flag_gust_kmh.value)
    if status is None:
        return FlagResult(NO_PULL, True, NO_FORECAST, None)
    if status in _SKIP:
        return FlagResult(status, False, None, None)
    if status in _NO_SOURCE:
        return FlagResult(status, True, NO_FORECAST, None)
    if status not in _OUTDOOR:
        raise ValueError(f"{SPEC_ID}: unknown weather_status {status!r}")

    start, end = game_window(kickoff, p)
    win = (
        hours.filter(
            pl.col("field").is_in(list(EXPECTED_UOM))
            & (pl.col("valid_hour") >= start)
            & (pl.col("valid_hour") < end)
        )
        .select("field", "valid_hour", pl.col("value").cast(pl.Float64), "uom")
        .sort("field", "valid_hour")
    )
    if win.is_empty():
        return FlagResult(status, True, NO_FORECAST, None)
    bad: dict[str, list[str]] = {}
    for field, uom in win.select("field", "uom").unique().sort("field", "uom").iter_rows():
        if uom != EXPECTED_UOM[field]:
            bad.setdefault(field, []).append(str(uom))
    if bad:
        return FlagResult(status, True, WEATHER_UNIT_UNEXPECTED, _dumps({"unexpected_uom": bad}))

    values: dict[str, dict[str, Any]] = {}
    hit: list[str] = []
    tests = {
        "quantitativePrecipitation": lambda v: v > 0,
        "snowfallAmount": lambda v: v > 0,
        "probabilityOfPrecipitation": lambda v: v >= pop,
        "windGust": lambda v: v >= gust,
    }
    for field in sorted(EXPECTED_UOM):
        rows = win.filter((pl.col("field") == field) & pl.col("value").is_not_null())
        if rows.is_empty():
            values[field] = {"max": None, "hours": 0}
            continue
        mx = float(rows["value"].max())  # type: ignore[arg-type]
        at = rows.filter(pl.col("value") == mx)["valid_hour"].min()
        values[field] = {"max": mx, "at": at, "hours": rows.height, "uom": EXPECTED_UOM[field]}
        if tests[field](mx):
            hit.append(field)
    values["window"] = {"start": start, "end": end}
    return FlagResult(status, bool(hit), "|".join(hit) or None, _dumps(values))


def _latest_with_game(
    root: Path, dataset: str, season: int, as_of: dt.datetime, game_id: str
) -> tuple[pl.DataFrame, dt.datetime] | None:
    for v in reversed(observations(root, dataset, season, as_of)):
        rows = pl.read_parquet(v.path).filter(pl.col("game_id") == game_id)
        if rows.height:
            return rows, v.pulled_at
    return None


def weather_flag(
    game_id: str,
    kickoff: dt.datetime,
    taken_ts: dt.datetime,
    *,
    root: Path = DATA_ROOT,
    params: Params | None = None,
) -> WeatherFlag:
    """SHD-18 for one game at a snapshot: the latest nws_game_status and nws_hourly pulls
    strictly before taken_ts that hold the game, from the game's season only."""
    as_of = as_of_for(taken_ts)
    season = int(game_id.split("_", 1)[0])
    st = _latest_with_game(root, STATUS_DATASET, season, as_of, game_id)
    if st is None:
        r = flag_from(pl.DataFrame(), None, kickoff, params)
        return WeatherFlag(r.status, r.flag, r.reason, r.values_json, None)
    status_rows, status_at = st
    statuses = sorted(set(status_rows["weather_status"].to_list()))
    if len(statuses) != 1:
        raise ValueError(f"{SPEC_ID}: {game_id} has {statuses} in one {STATUS_DATASET} pull")
    status = str(statuses[0])
    hourly: tuple[pl.DataFrame, dt.datetime] | None = None
    if status in _OUTDOOR:
        hourly = _latest_with_game(root, HOURLY_DATASET, season, as_of, game_id)
    hours = (
        hourly[0]
        if hourly is not None
        else pl.DataFrame(
            schema={
                "field": pl.Utf8,
                "valid_hour": pl.Datetime("us", "UTC"),
                "value": pl.Float64,
                "uom": pl.Utf8,
            }
        )
    )
    r = flag_from(hours, status, kickoff, params)
    return WeatherFlag(
        r.status, r.flag, r.reason, r.values_json, hourly[1] if hourly is not None else status_at
    )
