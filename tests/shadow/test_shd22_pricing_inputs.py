"""SHD-22 point-in-time pricing inputs: the target-season-only read path.

SHD-22: "Every pricing input is a pull with pulled_at strictly before the snapshot's taken_ts,
read from the target season only; 2025 is never opened. A dataset with no pull before taken_ts
leaves its rows unpriced as inputs_missing:<dataset>. When PRV-03 would need the previous season,
the player is unpriced as prior_season_needed. A team's finished game that is in the played set
at as_of but has no ff_opportunity row for any player is treated as not yet visible: it counts
for neither E nor the games-ago index nor the 3-game minimum, and price_inputs records
ff_not_published."

Data: the Phase 3 fixture store slice (tests/phase3/fixtures/store, nflverse, source and pull
date in each part.meta.json), copied under tmp_path and re-stamped as our own pulls before
taken_ts. Season 2024 plays the target season and 2023 the previous season; a planted 2025 copy
stands for a later one. Games are picked by rule (first game of a week by game_id).

Data: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via
nflverse; data license not stated by the source.
"""

import datetime as dt
import hashlib
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from ge.shadow import pricing_inputs as pi
from ge.store.known_at import with_kickoff

FIXTURE_STORE = Path(__file__).parents[1] / "phase3" / "fixtures" / "store"
SEASON = 2024
_TS = "%Y%m%dT%H%M%SZ"


def _first_game(week: int) -> tuple[str, dt.datetime]:
    (part,) = (FIXTURE_STORE / "schedules" / f"season={SEASON}").glob("pulled_at=*/part.parquet")
    s = with_kickoff(pl.read_parquet(part)).filter(pl.col("week") == week).sort("game_id")
    return str(s["game_id"][0]), s["kickoff_utc"][0]


def _copy_store(dst: Path, pulled: dt.datetime, seasons: tuple[int, ...]) -> None:
    """Every fixture partition of `seasons` (and the seasonless season=0 tables) re-stamped as
    one pull at `pulled`."""
    for ds_dir in sorted(FIXTURE_STORE.iterdir()):
        for season_dir in sorted(ds_dir.glob("season=*")):
            s = int(season_dir.name.split("=", 1)[1])
            if s != 0 and s not in seasons:
                continue
            (src,) = season_dir.glob("pulled_at=*")
            out = dst / ds_dir.name / season_dir.name / f"pulled_at={pulled.strftime(_TS)}"
            shutil.copytree(src, out)
            # The slice keeps part.meta.json, not the raw store's content.sha256: write one.
            digest = hashlib.sha256((out / "part.parquet").read_bytes()).hexdigest()
            (out / "content.sha256").write_text(digest + "\n", encoding="ascii", newline="\n")


def _plant(root: Path, dataset: str, season: int, pulled: dt.datetime, df: pl.DataFrame) -> None:
    out = root / dataset / f"season={season}" / f"pulled_at={pulled.strftime(_TS)}"
    out.mkdir(parents=True)
    df.write_parquet(out / "part.parquet")
    (out / "content.sha256").write_text("planted\n", encoding="ascii", newline="\n")


def _latest(root: Path, dataset: str, season: int = SEASON) -> pl.DataFrame:
    parts = sorted((root / dataset / f"season={season}").glob("pulled_at=*/part.parquet"))
    return pl.read_parquet(parts[-1])


@pytest.fixture(scope="module")
def week8() -> tuple[str, dt.datetime]:
    gid, kick = _first_game(8)
    return gid, (kick - dt.timedelta(hours=24)).replace(microsecond=0)


def _store(tmp_path: Path, taken: dt.datetime, seasons: tuple[int, ...] = (SEASON,)) -> Path:
    root = tmp_path / "raw"
    _copy_store(root, taken - dt.timedelta(hours=2), seasons)
    return root


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """Every parquet path polars opens."""
    seen: list[str] = []

    def spy(fn: Callable[..., Any]) -> Callable[..., Any]:
        def wrapped(source: Any, *a: Any, **k: Any) -> Any:
            seen.append(Path(str(source)).as_posix())
            return fn(source, *a, **k)

        return wrapped

    for name in ("read_parquet", "scan_parquet", "read_parquet_schema"):
        monkeypatch.setattr(pl, name, spy(getattr(pl, name)))
    yield seen


def _frames(x: pi.PricingInputs) -> dict[str, pl.DataFrame]:
    return {
        "ff": x.ff,
        "games": x.games,
        "played": x.played,
        "injuries": x.injuries,
        "rosters_weekly": x.rosters_weekly,
    }


def _same(a: pi.PricingInputs, b: pi.PricingInputs) -> None:
    for name, fa in _frames(a).items():
        fb = _frames(b)[name]
        assert fa.columns == fb.columns, name
        assert fa.sort(fa.columns).equals(fb.sort(fb.columns)), name


def test_as_of_is_taken_ts_exclusive(week8: tuple[str, dt.datetime]) -> None:
    _, taken = week8
    assert pi.as_of_for(taken) == taken - dt.timedelta(microseconds=1)
    with pytest.raises(ValueError, match="timezone"):
        pi.as_of_for(taken.replace(tzinfo=None))


def test_inputs_and_their_records(tmp_path: Path, week8: tuple[str, dt.datetime]) -> None:
    gid, taken = week8
    root = _store(tmp_path, taken)
    x = pi.open_game_for_pricing(gid, taken, root=root)
    assert x.missing is None and x.season == SEASON and x.week == 8 and x.game_id == gid
    assert x.as_of == taken - dt.timedelta(microseconds=1)
    assert x.ff.height and x.games.height and x.played.height
    assert not x.prior_season_needed and x.ff_not_published == ()
    assert [r.dataset for r in x.records] == list(pi.PRICING_DATASETS)
    for r in x.records:
        assert r.pulled_at is not None and r.pulled_at < taken
        assert r.path is not None and not Path(r.path).is_absolute()
        assert (
            r.content_sha256
            == (root / r.path).parent.joinpath("content.sha256").read_text(encoding="ascii").strip()
        )
        assert r.n_rows is not None


def test_the_previous_and_a_later_season_are_never_opened(
    tmp_path: Path, week8: tuple[str, dt.datetime], opened: list[str]
) -> None:
    gid, taken = week8
    plain = pi.open_game_for_pricing(gid, taken, root=_store(tmp_path / "a", taken))
    root = _store(tmp_path / "b", taken, seasons=(SEASON - 1, SEASON))
    for ds in ("ff_opportunity", "pbp", "snap_counts", "injuries", "rosters_weekly", "schedules"):
        _plant(root, ds, SEASON + 1, taken - dt.timedelta(hours=3), _latest(root, ds))
    opened.clear()
    planted = pi.open_game_for_pricing(gid, taken, root=root)
    assert opened, "the spy saw no reads"
    bad = [p for p in opened if f"season={SEASON - 1}" in p or f"season={SEASON + 1}" in p]
    assert bad == []
    _same(plain, planted)


@pytest.mark.parametrize("delta", [dt.timedelta(0), dt.timedelta(seconds=1)])
def test_a_pull_at_or_after_taken_ts_is_not_used(
    tmp_path: Path, week8: tuple[str, dt.datetime], delta: dt.timedelta
) -> None:
    gid, taken = week8
    root = _store(tmp_path, taken)
    before = pi.open_game_for_pricing(gid, taken, root=root)
    for ds in ("ff_opportunity", "pbp", "snap_counts", "injuries", "rosters_weekly"):
        df = _latest(root, ds)
        changed = df.head(max(1, df.height // 2))  # a later pull that would change mu
        _plant(root, ds, SEASON, taken + delta, changed)
    after = pi.open_game_for_pricing(gid, taken, root=root)
    _same(before, after)
    assert [r.pulled_at for r in after.records] == [r.pulled_at for r in before.records]


@pytest.mark.parametrize("dataset", pi.PRICING_DATASETS)
def test_a_dataset_with_no_pull_before_taken_ts_is_inputs_missing(
    tmp_path: Path, week8: tuple[str, dt.datetime], dataset: str
) -> None:
    gid, taken = week8
    root = _store(tmp_path, taken)
    season = 0 if dataset in pi.SEASONLESS_DATASETS else SEASON
    d = root / dataset / f"season={season}"
    (old,) = d.glob("pulled_at=*")
    old.rename(d / f"pulled_at={(taken + dt.timedelta(seconds=1)).strftime(_TS)}")
    x = pi.open_game_for_pricing(gid, taken, root=root)
    assert x.missing == f"inputs_missing:{dataset}"
    rec = {r.dataset: r for r in x.records}[dataset]
    assert rec.pulled_at is None and rec.path is None
    assert x.ff.is_empty() and x.games.is_empty() and x.played.is_empty()


def test_early_season_needs_the_previous_season(tmp_path: Path) -> None:
    gid, kick = _first_game(2)
    taken = (kick - dt.timedelta(hours=24)).replace(microsecond=0)
    root = _store(tmp_path, taken, seasons=(SEASON - 1, SEASON))
    x = pi.open_game_for_pricing(gid, taken, root=root)
    assert x.missing is None and x.prior_season_needed


def test_ff_not_published_games_are_not_yet_visible(
    tmp_path: Path, week8: tuple[str, dt.datetime]
) -> None:
    gid, taken = week8
    root = _store(tmp_path, taken)
    full = pi.open_game_for_pricing(gid, taken, root=root)
    team = sorted(full.games["team"].unique().to_list())[0]
    last = str(full.games.filter((pl.col("team") == team) & (pl.col("g") == 0))["game_id"][0])
    assert full.played.filter((pl.col("team") == team) & (pl.col("game_id") == last)).height
    ff = _latest(root, "ff_opportunity")
    ff_dir = next((root / "ff_opportunity" / f"season={SEASON}").glob("pulled_at=*"))
    shutil.rmtree(ff_dir)
    _plant(
        root,
        "ff_opportunity",
        SEASON,
        taken - dt.timedelta(hours=2),
        ff.filter(~((pl.col("posteam") == team) & (pl.col("game_id") == last))),
    )
    x = pi.open_game_for_pricing(gid, taken, root=root)
    assert (team, last) in x.ff_not_published
    mine = x.games.filter(pl.col("team") == team)
    assert last not in mine["game_id"].to_list()
    assert sorted(mine["g"].to_list()) == [float(i) for i in range(mine.height)]
    before = full.games.filter((pl.col("team") == team) & (pl.col("g") == 1))["game_id"][0]
    assert mine.filter(pl.col("g") == 0)["game_id"][0] == before
    assert x.played.filter((pl.col("team") == team) & (pl.col("game_id") == last)).height == 0
    ff_rec = {r.dataset: r for r in x.records}["ff_opportunity"]
    assert ff_rec.note is not None and pi.FF_NOT_PUBLISHED in ff_rec.note and last in ff_rec.note
    # The other team of that game still has its ff rows, so it keeps the game.
    other = full.games.filter((pl.col("game_id") == last) & (pl.col("team") != team))
    if other.height:
        o = str(other["team"][0])
        assert last in x.games.filter(pl.col("team") == o)["game_id"].to_list()
