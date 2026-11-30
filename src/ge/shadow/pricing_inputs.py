"""SHD-22 point-in-time pricing inputs: one game's inputs at a snapshot, target season only.

SHD-22: "Every pricing input is a pull with pulled_at strictly before the snapshot's taken_ts,
read from the target season only; 2025 is never opened. A dataset with no pull before taken_ts
leaves its rows unpriced as inputs_missing:<dataset>. When PRV-03 would need the previous season,
the player is unpriced as prior_season_needed. A team's finished game that is in the played set
at as_of but has no ff_opportunity row for any player is treated as not yet visible: it counts
for neither E nor the games-ago index nor the 3-game minimum, and price_inputs records
ff_not_published."

"Strictly before" is done by reading the BT-01 snapshot at as_of = taken_ts - 1 microsecond: raw
partitions are stamped to the second, so pulled_at <= as_of is pulled_at < taken_ts. A dataset
whose only pulls are later (BT-01 would read the earliest one, labelled after_as_of) is
inputs_missing, never read.

Data: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via
nflverse; data license not stated by the source.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from pathlib import Path

import polars as pl

from ge.config import load_params
from ge.ingest.nflverse import SEASONLESS
from ge.ingest.raw import DATA_ROOT
from ge.metrics.context import build_context
from ge.pricer_v0.projection import centring_weeks
from ge.store.snapshot import FF, empty_ff_schema, snapshot
from ge.store.vintage import Version, choose_version

SPEC_ID = "SHD-22"
# The datasets pricer v0 reads (PRV-02 re-check, PRV-03, PRV-08), in record order.
SEASONLESS_DATASETS = ("players",)
PRICING_DATASETS = (
    "schedules",
    "pbp",
    "snap_counts",
    FF,
    "injuries",
    "rosters_weekly",
    *SEASONLESS_DATASETS,
)
INPUTS_MISSING = "inputs_missing"
PRIOR_SEASON_NEEDED = "prior_season_needed"
FF_NOT_PUBLISHED = "ff_not_published"
_GAMES_SCHEMA: dict[str, pl.DataType | type[pl.DataType]] = {
    "team": pl.Utf8,
    "game_id": pl.Utf8,
    "week": pl.Int64,
    "g": pl.Float64,
}
_PLAYED_SCHEMA: dict[str, pl.DataType | type[pl.DataType]] = {
    "gsis_id": pl.Utf8,
    "team": pl.Utf8,
    "game_id": pl.Utf8,
}


def as_of_for(taken_ts: dt.datetime) -> dt.datetime:
    """SHD-22: the BT-01 as_of that reads only pulls strictly before taken_ts."""
    if taken_ts.tzinfo is None or taken_ts.utcoffset() is None:
        raise ValueError(f"{SPEC_ID}: taken_ts must be timezone-aware")
    return taken_ts.astimezone(dt.UTC) - dt.timedelta(microseconds=1)


@dataclass(frozen=True)
class InputRecord:
    """One price_inputs row: the pull a dataset was read from (all None when it has no pull
    before taken_ts), the rows read for the game, and a note (ff_not_published)."""

    dataset: str
    season: int
    pulled_at: dt.datetime | None
    path: str | None
    content_sha256: str | None
    n_rows: int | None
    note: str | None


@dataclass(frozen=True)
class PricingInputs:
    """What PRV-02's re-check, PRV-03 and PRV-08 read for one game at a snapshot. `missing` is
    inputs_missing:<dataset> (frames empty) or None. `games` and `played` already leave out the
    ff_not_published team games, with the games-ago index g recomputed."""

    game_id: str
    season: int
    week: int | None
    taken_ts: dt.datetime
    as_of: dt.datetime
    ff: pl.DataFrame
    games: pl.DataFrame
    played: pl.DataFrame
    injuries: pl.DataFrame
    rosters_weekly: pl.DataFrame
    prior_season_needed: bool
    ff_not_published: tuple[tuple[str, str], ...]
    records: tuple[InputRecord, ...]
    missing: str | None


def _sha_beside(v: Version) -> str | None:
    f = v.path.parent / "content.sha256"
    return f.read_text(encoding="ascii").strip() if f.is_file() else None


def _record(
    ds: str, season: int, v: Version | None, root: Path, n_rows: int | None, note: str | None
) -> InputRecord:
    if v is None:
        return InputRecord(ds, season, None, None, None, None, None)
    return InputRecord(
        dataset=ds,
        season=season,
        pulled_at=v.pulled_at,
        path=v.path.relative_to(root).as_posix(),
        content_sha256=_sha_beside(v),
        n_rows=n_rows,
        note=note,
    )


def _games_ago(games: pl.DataFrame) -> pl.DataFrame:
    """MetricContext.games' G3 index: g = 0 for each team's most recent game."""
    return (
        games.select("team", "game_id", pl.col("week").cast(pl.Int64))
        .sort(["team", "week", "game_id"], descending=[False, True, True])
        .with_columns(pl.int_range(pl.len()).over("team").cast(pl.Float64).alias("g"))
    )


def ff_not_published(
    ff: pl.DataFrame, games: pl.DataFrame, played: pl.DataFrame
) -> tuple[pl.DataFrame, pl.DataFrame, tuple[tuple[str, str], ...]]:
    """SHD-22: drop each team game with no ff_opportunity row for any player of that team from
    `games` (g recomputed) and from `played`. Returns (games, played, dropped (team, game_id))."""
    have = ff.select(pl.col("posteam").alias("team"), "game_id").unique()
    gone = games.select("team", "game_id").join(have, on=["team", "game_id"], how="anti")
    dropped = tuple(sorted((str(t), str(g)) for t, g in gone.iter_rows()))
    if not dropped:
        return games, played, ()
    kept = games.join(gone, on=["team", "game_id"], how="anti")
    return (
        _games_ago(kept),
        played.join(gone, on=["team", "game_id"], how="anti"),
        dropped,
    )


def open_game_for_pricing(
    game_id: str, taken_ts: dt.datetime, *, root: Path = DATA_ROOT
) -> PricingInputs:
    """SHD-22: the BT-01 snapshot of `game_id` at taken_ts (exclusive), target season only."""
    as_of = as_of_for(taken_ts)
    season = int(game_id.split("_", 1)[0])
    versions: dict[str, Version | None] = {}
    for ds in PRICING_DATASETS:
        s = SEASONLESS if ds in SEASONLESS_DATASETS else season
        v = choose_version(root, ds, s, as_of)
        versions[ds] = None if v is None or v.after_as_of else v
    missing = next((ds for ds in PRICING_DATASETS if versions[ds] is None), None)
    if missing is not None:
        return PricingInputs(
            game_id=game_id,
            season=season,
            week=None,
            taken_ts=taken_ts,
            as_of=as_of,
            ff=pl.DataFrame(schema=empty_ff_schema()),
            games=pl.DataFrame(schema=_GAMES_SCHEMA),
            played=pl.DataFrame(schema=_PLAYED_SCHEMA),
            injuries=pl.DataFrame(),
            rosters_weekly=pl.DataFrame(),
            prior_season_needed=False,
            ff_not_published=(),
            records=tuple(
                _record(
                    ds,
                    SEASONLESS if ds in SEASONLESS_DATASETS else season,
                    versions[ds],
                    root,
                    None,
                    None,
                )
                for ds in PRICING_DATASETS
            ),
            missing=f"{INPUTS_MISSING}:{missing}",
        )

    snap = snapshot(game_id, as_of, root=root, target_season_only=True)
    ctx = build_context(snap)
    ff = snap.collect(FF)
    games, played, dropped = ff_not_published(ff, ctx.games, ctx.played)
    min_weeks = load_params().player.ply_35_centring_min_weeks.value
    tables = {
        "schedules": snap.collect("schedules"),
        "pbp": snap.collect("pbp"),
        "snap_counts": snap.collect("snap_counts"),
        FF: ff,
        "injuries": snap.collect("injuries"),
        "rosters_weekly": snap.collect("rosters_weekly"),
        "players": snap.collect("players"),
    }
    note = f"{FF_NOT_PUBLISHED}: " + "; ".join(f"{t} {g}" for t, g in dropped) if dropped else None
    return PricingInputs(
        game_id=game_id,
        season=season,
        week=snap.week,
        taken_ts=taken_ts,
        as_of=as_of,
        ff=ff,
        games=games,
        played=played,
        injuries=tables["injuries"],
        rosters_weekly=tables["rosters_weekly"],
        prior_season_needed=centring_weeks(ff, games, season) < min_weeks,
        ff_not_published=dropped,
        records=tuple(
            _record(
                ds,
                SEASONLESS if ds in SEASONLESS_DATASETS else season,
                versions[ds],
                root,
                tables[ds].height,
                note if ds == FF else None,
            )
            for ds in PRICING_DATASETS
        ),
        missing=None,
    )
