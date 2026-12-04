"""`ge` command line: one command per job. Every job is a placeholder until its phase is built."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Annotated

import typer

from ge.config import ATTRIBUTION

app = typer.Typer(
    help=f"Gridiron Edge worker. {ATTRIBUTION}.",
    no_args_is_help=True,
    add_completion=False,
)

Season = Annotated[int | None, typer.Option(help="Season year, e.g. 2024.")]
Week = Annotated[int | None, typer.Option(help="Week number.")]
AsOf = Annotated[
    str | None,
    typer.Option("--as-of", help="ISO timestamp; only data pulled at or before it is read."),
]


def _not_built(job: str, phase: str) -> None:
    raise NotImplementedError(f"ge {job}: not built yet ({phase} in docs/BUILD_PLAN.md)")


ingest = typer.Typer(
    help="Pull nflverse, NWS, Kalshi and Wikidata public data (DATA-01 to DATA-09, DATA-13).",
    no_args_is_help=True,
)
app.add_typer(ingest, name="ingest")


def _seasons(spec: str | None) -> list[int]:
    from ge.config import load_ingest
    from ge.ingest.nflverse import current_season

    if not spec:
        return list(range(load_ingest().nflverse.first_season.value, current_season() + 1))
    if "-" in spec:
        a, b = spec.split("-", 1)
        return list(range(int(a), int(b) + 1))
    return [int(x) for x in spec.split(",")]


def _user_agent() -> str:
    from ge.settings import Settings

    return Settings().nws_user_agent.get_secret_value()


@ingest.command("nflverse")
def ingest_nflverse_cmd(
    seasons: Annotated[str | None, typer.Option(help="e.g. 2016-2026 or 2024,2025")] = None,
    datasets: Annotated[str | None, typer.Option(help="comma-separated; default all")] = None,
) -> None:
    """DATA-01 to DATA-05: nflverse datasets into data/raw (idempotent)."""
    from ge.ingest.nflverse import ingest_nflverse

    results = ingest_nflverse(_seasons(seasons), datasets.split(",") if datasets else None)
    for r in results:
        print(f"{r.dataset:<18} {r.season}  {r.status:<13} {r.rows:>9}  {r.detail}")
    errors = [r for r in results if r.status == "error"]
    print(
        f"\n{len(results)} pulls: "
        + ", ".join(
            f"{s} {sum(r.status == s for r in results)}"
            for s in ("written", "unchanged", "not_published", "error")
        )
    )
    print(ATTRIBUTION)
    raise typer.Exit(1 if errors else 0)


@ingest.command("stadiums")
def ingest_stadiums_cmd() -> None:
    """DATA-13: generate config/stadiums.yaml from schedules + Wikidata and print it."""
    from ge.config import load_ingest
    from ge.ingest.jobs import run_stadiums

    raise typer.Exit(run_stadiums(load_ingest(), _user_agent()))


@ingest.command("weather")
def ingest_weather_cmd(
    days: Annotated[int | None, typer.Option(help="default: nws.forecast_window_days")] = None,
) -> None:
    """DATA-06: NWS hourly forecast for outdoor games in the next N days."""
    from ge.config import load_ingest
    from ge.ingest.jobs import run_weather

    cfg = load_ingest()
    raise typer.Exit(run_weather(cfg, _user_agent(), days or cfg.nws.forecast_window_days.value))


@ingest.command("kalshi")
def ingest_kalshi_cmd(
    season: Annotated[int, typer.Option(help="Season year")],
    week: Annotated[int, typer.Option(help="Week number")],
    history: Annotated[bool, typer.Option(help="also pull trades and hourly candles")] = False,
) -> None:
    """DATA-08: discover NFL series, then pull the week's markets, rules and order books."""
    from ge.config import load_ingest
    from ge.ingest.jobs import run_kalshi

    raise typer.Exit(run_kalshi(load_ingest(), season, week, history))


@ingest.command("collect")
def ingest_collect_cmd() -> None:
    """Scheduled pull: this week's Kalshi markets, this season's nflverse data (injuries, depth
    charts, schedules, play-by-play and the other weekly game data), then weather. Logs to
    logs/collect.log; exits 1 if any step failed."""
    from ge.ingest import collect

    code = collect.run_collect(collect.default_steps(), collect.LOG_PATH)
    print(f"\ncollect exit {code}; log: {collect.LOG_PATH}")
    print(ATTRIBUTION)
    raise typer.Exit(code)


@ingest.command("fees-check")
def ingest_fees_check_cmd(
    pdf: Annotated[str | None, typer.Option(help="path to a saved fee schedule PDF")] = None,
) -> None:
    """EDG-02: alert if Kalshi's API fees for included series differ from fees.yaml, or
    (with --pdf) if the fee PDF's effective date differs."""
    from ge.config import load_ingest
    from ge.ingest.jobs import run_fees_check

    raise typer.Exit(run_fees_check(load_ingest(), pdf))


@ingest.command("report")
def ingest_report_cmd() -> None:
    """Weather-history coverage, latest injury report week and FTN join rates."""
    from ge.config import load_ingest
    from ge.ingest.jobs import run_report

    raise typer.Exit(run_report(load_ingest()))


store = typer.Typer(
    help="Point-in-time store (BT-01): DuckDB views and per-game snapshots.",
    no_args_is_help=True,
)
app.add_typer(store, name="store")


@store.command("build")
def store_build_cmd() -> None:
    """BT-01: write data/store.duckdb (a view per dataset over every version, plus games)."""
    from ge.store.db import DB_PATH, build

    counts = build()
    for name, n in counts.items():
        print(f"{name:<22} {n:>10}")
    print(f"\nwrote {DB_PATH}")
    print(ATTRIBUTION)


@store.command("snapshot")
def store_snapshot_cmd(
    game: Annotated[str, typer.Option("--game", help="nflverse game_id")],
    as_of: AsOf = None,
    pass_: Annotated[
        str,
        typer.Option("--pass", help="decision (kickoff - 24 h) or inactives (kickoff - 90 min)"),
    ] = "decision",
    closing_line_backtest: Annotated[
        bool, typer.Option("--closing-line-backtest", help="show closing lines before kickoff")
    ] = False,
) -> None:
    """BT-01: print a summary of one game's inputs as they stood at as_of."""
    import datetime as dt

    from ge.store.snapshot import ATTRIBUTION, snapshot

    when = dt.datetime.fromisoformat(as_of.replace("Z", "+00:00")) if as_of else None
    if when is not None and when.tzinfo is None:
        raise typer.BadParameter("--as-of needs a time zone, e.g. 2026-10-03T17:00:00Z")
    if pass_ not in ("decision", "inactives"):
        raise typer.BadParameter("--pass must be decision or inactives")
    snap = snapshot(game, when, pass_=pass_, closing_line_backtest=closing_line_backtest)  # type: ignore[arg-type]
    print(f"{snap.game_id}  season {snap.season} week {snap.week}")
    print(f"kickoff {snap.kickoff_utc.isoformat()}   as_of {snap.as_of.isoformat()} ({snap.pass_})")
    print("\ntables")
    for t in snap.tables:
        df = snap.collect(t)
        print(f"  {t:<20} {df.height:>8} rows {df.width:>4} cols")
    tg = snap.collect("target_game")
    if tg.height:
        cols = [
            c
            for c in (
                "away_team",
                "home_team",
                "stadium",
                "roof",
                "temp",
                "wind",
                "spread_line",
                "total_line",
            )
            if c in tg.columns
        ]
        print("\ntarget game: " + ", ".join(f"{c}={tg[c][0]}" for c in cols))
    inj = snap.collect("injuries")
    if inj.height and "report_status" in inj.columns:
        wk = inj.filter((inj["season"] == snap.season) & (inj["week"] == snap.week))
        teams = [tg["away_team"][0], tg["home_team"][0]] if tg.height else []
        mine = wk.filter(wk["team"].is_in(teams))
        print(f"\ninjury report, week {snap.week}, these two teams: {mine.height} rows")
        for status, n in sorted(
            mine.group_by("report_status").len().iter_rows(), key=lambda r: str(r[0])
        ):
            print(f"  {status or '(no game status)'}: {n}")
    print("\nlabels")
    for lb in snap.labels:
        print(f"  - {lb}")
    print("\nversions read")
    for v in snap.vintages:
        print(f"  {v}")
    print(f"\ndigest {snap.digest()}")
    print(ATTRIBUTION)


@app.command()
def metrics(
    season: Annotated[int, typer.Option(help="Season year, e.g. 2026.")],
    through_week: Annotated[
        int, typer.Option("--through-week", "--week", help="Last completed week to include.")
    ],
    as_of: AsOf = None,
) -> None:
    """Compute team, player and coaching metrics (OFF-, DEF-, PLY-, COA-) through a week."""
    import datetime as dt

    from ge.metrics.job import run_metrics

    when = dt.datetime.fromisoformat(as_of.replace("Z", "+00:00")) if as_of else None
    if when is not None and when.tzinfo is None:
        raise typer.BadParameter("--as-of needs a time zone, e.g. 2026-10-03T17:00:00Z")
    run = run_metrics(season, through_week, as_of=when)
    print(run.summary)
    print(f"\nwrote {run.folder}")


@app.command()
def fit(
    as_of: Annotated[
        str, typer.Option(help="Data cut: each dataset's latest pull at or before this time.")
    ],
    window: Annotated[
        str, typer.Option(help="S2021, S2022, S2023, S2024, live, or all (default).")
    ] = "all",
    fit_version: Annotated[str, typer.Option(help="Folder under config/params_fitted/.")] = "v1",
    fresh: Annotated[bool, typer.Option(help="Re-extract every season.")] = False,
    compare_to: Annotated[
        str | None, typer.Option(help="Earlier fit version to compare against in the report.")
    ] = None,
    data_root: Annotated[Path | None, typer.Option(hidden=True)] = None,
    work_root: Annotated[Path | None, typer.Option(hidden=True)] = None,
    out_root: Annotated[Path | None, typer.Option(hidden=True)] = None,
) -> None:
    """Phase 3e (BT-02 core): fit k, half-lives, G6 penalty, role priors, p_go, availability
    rates and the OL factor walk-forward; writes config/params_fitted/<version>/<window>.yaml.
    The hidden root options (tests) only choose where to read and write: windows and every
    read still go through the same holdout checks (BT-07b)."""
    import datetime as dt

    from ge.config import ATTRIBUTION, FITTED_ROOT
    from ge.fit.job import WORK_ROOT, run_fit
    from ge.fit.report import write_report
    from ge.ingest.raw import DATA_ROOT
    from ge.store.holdout import Window

    when = dt.datetime.fromisoformat(as_of.replace("Z", "+00:00"))
    if when.tzinfo is None:
        raise typer.BadParameter("--as-of needs a time zone, e.g. 2026-10-08T00:00:00Z")
    windows = Window.walk_forward() if window == "all" else [Window.named(window)]
    fitted_root = out_root or FITTED_ROOT
    results = run_fit(
        windows,
        fit_version,
        when,
        root=data_root or DATA_ROOT,
        work_root=work_root or WORK_ROOT,
        out_root=fitted_root,
        fresh=fresh,
    )
    from ge.config import load_params
    from ge.fit.ply35_check import report_lines
    from ge.ingest.nflverse import current_season

    gap = report_lines(
        data_root or DATA_ROOT,
        int(load_params().backtest.bt_01_last_test_season.value),
        current_season(),
    )
    path = write_report(
        results, windows, fit_version, root=fitted_root, compare_to=compare_to, extra=gap
    )
    for name, out in results.items():
        print(
            f"{name}: {len(out.values)} fitted, {len(out.no_signal)} no detectable signal, "
            f"{len(out.missing)} missing"
        )
    print(f"report: {path}")
    print(ATTRIBUTION)


def _when(as_of: str | None) -> dt.datetime | None:
    if as_of is None:
        return None
    when = dt.datetime.fromisoformat(as_of.replace("Z", "+00:00"))
    if when.tzinfo is None:
        raise typer.BadParameter("--as-of needs a time zone, e.g. 2026-10-03T17:00:00Z")
    return when


@app.command()
def ratings(
    season: Annotated[int, typer.Option(help="Season year, e.g. 2026.")],
    through_week: Annotated[
        int, typer.Option("--through-week", "--week", help="Last completed week to include.")
    ],
    as_of: AsOf = None,
    data_root: Annotated[Path | None, typer.Option(hidden=True)] = None,
    ratings_root: Annotated[Path | None, typer.Option(hidden=True)] = None,
) -> None:
    """PRJ-01a: all 32 teams ranked by rating-implied neutral-site margin, with each rating's
    standard error. The hidden root options (tests) only choose where to read."""
    from ge.config import ATTRIBUTION
    from ge.ingest.raw import DATA_ROOT
    from ge.metrics.job import anchor_game
    from ge.models.ratings import (
        RATING_TYPES,
        RATINGS_FITTED_ROOT,
        neutral_margins,
        ratings_for_game,
    )
    from ge.store.holdout import refuse_holdout

    refuse_holdout(season, "ge ratings")  # BT-07b: before any read
    root = data_root or DATA_ROOT
    game = anchor_game(season, through_week, root)
    got = ratings_for_game(
        game, _when(as_of), root=root, ratings_root=ratings_root or RATINGS_FITTED_ROOT
    )
    ranked = neutral_margins(got.table, got.pass_rate, got.consts)
    print(
        f"PRJ-01a ratings, season {season} through week {through_week} (as of "
        f"{got.as_of.isoformat()}); fit {got.params.fit_version}/{got.params.window}, "
        f"ratings constants {got.consts.version}/{got.consts.window}"
    )
    print("EPA/play ratings with approximate standard errors (penalty treated as known)")
    header = ["rank", "team", "margin", "se", "pass_rate", *RATING_TYPES]
    print("  ".join(header))
    vals, ses = got.table.values, got.table.se
    for i, r in enumerate(ranked.iter_rows(named=True), start=1):
        t = r["team"]
        cells = [f"{vals[(t, k)]:+.3f} ({ses[(t, k)]:.3f})" for k in RATING_TYPES]
        print(
            f"{i:>4}  {t:<4}  {r['margin']:+.2f}  {r['se']:.2f}  {got.pass_rate[t]:.3f}  "
            + "  ".join(cells)
        )
    for note in got.notes:
        print(f"note: {note}")
    print(ATTRIBUTION)


@app.command("ratings-fit")
def ratings_fit(
    as_of: Annotated[
        str, typer.Option(help="Data cut: each dataset's latest pull at or before this time.")
    ],
    window: Annotated[
        str, typer.Option(help="S2021, S2022, S2023, S2024, live, or all (default).")
    ] = "all",
    version: Annotated[str, typer.Option(help="Folder under config/ratings_fitted/.")] = "r1",
    calibrate: Annotated[
        bool, typer.Option(help="Also fit the Phase 4b calibration (a, b, a_t, b_t).")
    ] = True,
    data_root: Annotated[Path | None, typer.Option(hidden=True)] = None,
    out_root: Annotated[Path | None, typer.Option(hidden=True)] = None,
) -> None:
    """PRJ-01a / COA-07: fit each window's COA-07 coefficients, league constants and c, and
    (Phase 4b) the calibration; writes config/ratings_fitted/<version>/<window>.yaml."""
    from ge.config import ATTRIBUTION
    from ge.ingest.raw import DATA_ROOT
    from ge.models.ratings import RATINGS_FITTED_ROOT
    from ge.models.ratings_window import run_ratings_fit
    from ge.store.holdout import Window

    when = _when(as_of)
    assert when is not None
    windows = Window.walk_forward() if window == "all" else [Window.named(window)]
    paths = run_ratings_fit(
        windows,
        version,
        when,
        root=data_root or DATA_ROOT,
        out_root=out_root or RATINGS_FITTED_ROOT,
        calibrate_lines=calibrate,
    )
    for name, path in paths.items():
        print(f"{name}: {path}")
    print(ATTRIBUTION)


@app.command("ratings-report")
def ratings_report(
    seasons: Annotated[str, typer.Option(help="Walk-forward seasons, e.g. 2021-2024.")],
    data_root: Annotated[Path | None, typer.Option(hidden=True)] = None,
    ratings_root: Annotated[Path | None, typer.Option(hidden=True)] = None,
    out_dir: Annotated[Path | None, typer.Option(hidden=True)] = None,
) -> None:
    """PRJ-01a: the Phase 4 walk-forward report (rating-implied lines vs closing lines)."""
    from ge.config import ATTRIBUTION
    from ge.ingest.raw import DATA_ROOT
    from ge.models.ratings import RATINGS_FITTED_ROOT
    from ge.models.ratings_report import REPORT_ROOT, report_settings, write_report
    from ge.store.holdout import refuse_holdout

    years = _seasons(seasons)
    for s in years:
        refuse_holdout(s, "ge ratings-report")  # BT-07b: before any read
    path = write_report(
        years,
        report_settings(),
        root=data_root or DATA_ROOT,
        ratings_root=ratings_root or RATINGS_FITTED_ROOT,
        out_dir=out_dir or REPORT_ROOT,
    )
    print(f"report: {path}")
    print(ATTRIBUTION)


@app.command()
def simulate(season: Season = None, week: Week = None, as_of: AsOf = None) -> None:
    """Run the game simulation (PRJ-02)."""
    _not_built("simulate", "Phase 5")


@app.command()
def price(season: Season = None, week: Week = None, as_of: AsOf = None) -> None:
    """Price Kalshi markets (PRJ-03 to PRJ-06)."""
    _not_built("price", "Phase 6")


@app.command()
def sync(season: Season = None, week: Week = None, as_of: AsOf = None) -> None:
    """Write projections and recommendations to Base44."""
    _not_built("sync", "Phase 9")


@app.command()
def backtest(season: Season = None, week: Week = None, as_of: AsOf = None) -> None:
    """Walk-forward backtest and Historical Performance Report (BT-01 to BT-07)."""
    _not_built("backtest", "Phase 8")


shadow = typer.Typer(
    help="Shadow log (MODEL_SPEC 9b, SHD-01 to SHD-19): no money, public market data only.",
    no_args_is_help=True,
)
app.add_typer(shadow, name="shadow")
ShadowVersion = Annotated[str, typer.Option("--shadow-version", help="SHD-15 shadow version.")]
# SHD-15: the version on shadow/v0 before pricer v0 exists (open question Q2, session 4).
DEFAULT_SHADOW_VERSION = "0"


@shadow.command("plan")
def shadow_plan_cmd(
    hours: Annotated[float, typer.Option(help="Show windows opening within this many hours.")] = 24,
    shadow_version: ShadowVersion = DEFAULT_SHADOW_VERSION,
) -> None:
    """SHD-01/02/04: upcoming snapshot windows from the newest stored schedules. No network."""
    from ge.config import load_params
    from ge.ingest.nflverse import current_season
    from ge.shadow.schedule import ShadowWindows, windows
    from ge.shadow.store import ShadowStore
    from ge.shadow.tick import (
        TickDeps,
        _games,
        _pull_schedules,
        _raw_schedules,
        newest_schedules,
        roster_mapper,
    )

    now = dt.datetime.now(dt.UTC)
    deps = TickDeps(
        ShadowStore(shadow_version),
        None,
        lambda: now,
        current_season(),
        _raw_schedules,
        _pull_schedules,
        roster_mapper,
        None,
    )
    kicks, _ = _games(newest_schedules(deps, now, allow_pull=False))
    cfg = ShadowWindows.from_params(load_params())
    horizon = now + dt.timedelta(hours=hours)
    for g in sorted(kicks, key=lambda x: x.kickoff_utc):
        for w in windows(g.kickoff_utc, cfg):
            if w.close >= now and w.open <= horizon:
                print(
                    f"{g.game_id:<18} {w.snapshot_type:<13} open {w.open:%a %H:%M}Z "
                    f"target {w.target:%H:%M}Z close {w.close:%H:%M}Z"
                )


def _shadow_run(job: str, shadow_version: str, only_game: str | None) -> None:
    import logging

    from ge.config import load_ingest
    from ge.ingest.jobs import kalshi_http
    from ge.shadow.tick import live_deps, run_job, run_scheduled

    def rows(n: int | None) -> str:
        return "not due" if n is None else f"{n} rows"

    logging.basicConfig(level=logging.WARNING)
    start = dt.datetime.now(dt.UTC)
    outcome, detail = "error", ""
    with kalshi_http(load_ingest()) as http:
        try:
            deps = live_deps(shadow_version, http)
            if job == "tick":
                rep = run_scheduled(deps, {only_game} if only_game else None)
                print(f"tick: {rep.tick.summary()}")
                for e in rep.tick.errors:
                    print(f"  ERROR {e}")
                if not only_game:
                    print(f"close: {rows(rep.close_rows)}")
                    print(f"settle: {rows(rep.settle_rows)}")
                    for name, what in sorted(rep.monitors.items()):
                        print(f"{name}: {what}")
            else:
                print(f"{job}: {rows(run_job(deps, job))}")
            outcome = "ok"
        except BaseException as exc:
            detail = f"{type(exc).__name__}: {exc}"[:500]
            raise
        finally:
            n_req, n_429 = http.attempts, http.retryable_by_status.get(429, 0)
            print(f"requests {n_req}, HTTP 429 x{n_429}")
            if job == "tick":
                _ledger_tick(start, outcome, n_req, n_429, detail)
    print(ATTRIBUTION)


def _ledger_tick(start: dt.datetime, outcome: str, requests: int, n_429: int, detail: str) -> None:
    """SHD-25: one line in logs/tick_runs.jsonl per tick (ticks run, exits with an error,
    Kalshi requests and 429s are not in the store). Never raises into the tick."""
    try:
        from ge.config import REPO_ROOT
        from ge.shadow.health import TickRun, append_tick_run

        end = dt.datetime.now(dt.UTC)
        append_tick_run(REPO_ROOT / "logs", TickRun(start, end, outcome, requests, n_429, detail))
    except Exception as exc:
        print(f"tick ledger not written: {type(exc).__name__}: {exc}")


@shadow.command("tick")
def shadow_tick_cmd(
    shadow_version: ShadowVersion = DEFAULT_SHADOW_VERSION,
    only_game: Annotated[
        str | None, typer.Option("--only-game", help="Plan only this game_id (manual tick).")
    ] = None,
) -> None:
    """SHD-03: one tick (schedules, misses, due snapshots), then close and settle when due."""
    _shadow_run("tick", shadow_version, only_game)


@shadow.command("close")
def shadow_close_cmd(shadow_version: ShadowVersion = DEFAULT_SHADOW_VERSION) -> None:
    """SHD-05: closing prices for snapshots whose game has kicked off."""
    _shadow_run("close", shadow_version, None)


@shadow.command("settle")
def shadow_settle_cmd(shadow_version: ShadowVersion = DEFAULT_SHADOW_VERSION) -> None:
    """SHD-13: Kalshi's settled results for closed markets."""
    _shadow_run("settle", shadow_version, None)


@shadow.command("verify")
def shadow_verify_cmd(shadow_version: ShadowVersion = DEFAULT_SHADOW_VERSION) -> None:
    """SHD-14: recompute every hash in the shadow store and its manifest chain."""
    from ge.shadow.store import SHADOW_BASE, verify_store

    problems = verify_store(SHADOW_BASE, shadow_version)
    for p in problems:
        print(f"PROBLEM {p}")
    print(f"verify v{shadow_version}: {'OK' if not problems else f'{len(problems)} problems'}")
    raise typer.Exit(1 if problems else 0)


StoreRoot = Annotated[
    Path | None,
    typer.Option(
        "--store-root",
        help="Shadow store base (holds v<version>/); default data/shadow. Read only.",
    ),
]


@shadow.command("report")
def shadow_report_cmd(
    out_dir: Annotated[
        Path | None,
        typer.Option("--out-dir", help="Where to write clv-YYYY-MM-DD.md; default reports/."),
    ] = None,
    store_root: StoreRoot = None,
    shadow_version: ShadowVersion = DEFAULT_SHADOW_VERSION,
) -> None:
    """SHD-24: the CLV report from the shadow store (read-only), by hand. The tick also runs it
    each Tuesday after the 09:00 ET settle."""
    from ge.config import REPO_ROOT
    from ge.shadow.clv_report import write_report
    from ge.shadow.store import SHADOW_BASE

    root = store_root or SHADOW_BASE
    now = dt.datetime.now(dt.UTC)
    path = write_report(
        root / f"v{shadow_version}",
        out_dir or REPO_ROOT / "reports",
        now=now,
        shadow_version=shadow_version,
    )
    print(f"report written: {path}")
    print(ATTRIBUTION)


@shadow.command("health")
def shadow_health_cmd(
    out_dir: Annotated[
        Path | None,
        typer.Option("--out-dir", help="Where to write health-YYYY-MM-DD.md and health-latest.md."),
    ] = None,
    ledger_dir: Annotated[
        Path | None,
        typer.Option("--ledger-dir", help="Folder holding tick_runs.jsonl; default logs/."),
    ] = None,
    freeze_root: Annotated[
        Path | None,
        typer.Option("--freeze-root", help="Repo root whose freeze is checked; default this repo."),
    ] = None,
    store_root: StoreRoot = None,
    shadow_version: ShadowVersion = DEFAULT_SHADOW_VERSION,
) -> None:
    """SHD-25: the daily health check (read-only), by hand. Writes nothing to the store and no
    job_runs row; the tick runs it once a day at or after 09:15 ET."""
    from ge.config import REPO_ROOT
    from ge.ingest.nflverse import current_season
    from ge.shadow.monitor import run_health
    from ge.shadow.monitoring_config import load_monitoring
    from ge.shadow.store import SHADOW_BASE

    logs = REPO_ROOT / "logs"
    res, path = run_health(
        store_root=store_root or SHADOW_BASE,
        version=shadow_version,
        now=dt.datetime.now(dt.UTC),
        out_dir=out_dir or logs,
        ledger_dir=ledger_dir or logs,
        freeze_root=freeze_root or REPO_ROOT,
        season=current_season(),
        mon=load_monitoring(),
    )
    print(f"{'PASS' if res.passed else 'FAIL'}: {'; '.join(res.reasons) or 'no reasons'}")
    print(f"health written: {path}")
    print(ATTRIBUTION)


@shadow.command("price")
def shadow_price_cmd(
    after_the_fact: Annotated[
        bool,
        typer.Option(
            "--after-the-fact", help="Price stored snapshots that have no prices rows (SHD-22)."
        ),
    ] = False,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Price in memory, write nothing, print counts.")
    ] = False,
    shadow_version: ShadowVersion = DEFAULT_SHADOW_VERSION,
) -> None:
    """SHD-22: after-the-fact pricing, in the live folder with ShadowTick disabled. Live pricing
    runs only inside the tick (SHD-23)."""
    import logging

    from ge.config import REPO_ROOT
    from ge.ingest.nflverse import current_season
    from ge.shadow import after_the_fact as atf
    from ge.shadow.pricing import frozen_pricer
    from ge.shadow.store import ShadowStore
    from ge.shadow.tick import _code_commit, roster_mapper

    if not after_the_fact:
        print("SHD-23: live pricing runs only in the tick; use --after-the-fact")
        raise typer.Exit(2)
    logging.basicConfig(level=logging.WARNING)
    try:
        atf.preflight(branch=atf.current_branch(REPO_ROOT), task=atf.query_tick_task())
        season = current_season()
        fp = frozen_pricer(season)
        print(f"freeze_id {fp.freeze.freeze_id}: {'OK' if fp.freeze.ok else 'MISMATCH'}")

        def now() -> dt.datetime:
            return dt.datetime.now(dt.UTC)

        rep = atf.run_after_the_fact(
            store=ShadowStore(shadow_version, clock=now),
            season=season,
            pricer=atf.FrozenAfterTheFactPricer(fp),
            clock=now,
            code_commit=_code_commit(),
            mapper_factory=roster_mapper,
            dry_run=dry_run,
        )
    except atf.Refused as exc:
        print(f"REFUSED {exc}")
        raise typer.Exit(1) from exc
    for line in rep.lines():
        print(line)
    if dry_run:
        print("dry run: nothing written")
    else:
        print(f"price_runs row written: {rep.wrote_run}")
    print(ATTRIBUTION)


@shadow.command("freeze")
def shadow_freeze_cmd(
    check: Annotated[
        bool, typer.Option("--check", help="Only verify the committed freeze (SHD-20).")
    ] = False,
) -> None:
    """SHD-20: write the pricer v0 freeze once (yard pools, then the manifest), or --check it."""
    from ge.shadow import freeze as fz

    root = fz.freeze_root()
    if check:
        res = fz.verify_freeze(root)
        for m in res.mismatches:
            print(f"MISMATCH {m}")
        verdict = "OK" if res.ok else f"{fz.SPEC_ID} freeze_mismatch ({len(res.mismatches)})"
        print(f"freeze_id {res.freeze_id}: {verdict}")
        raise typer.Exit(0 if res.ok else 1)
    manifest = fz.freeze_pricer(root)
    print(f"frozen: freeze_id {manifest['freeze_id']} ({len(manifest['modules'])} modules)")


if __name__ == "__main__":
    app()


# ---- pricer v0 evaluation (PRV-10/PRV-11; 2021-2024 only) ----

pricer = typer.Typer(
    help="Pricer v0 walk-forward evaluation (PRV-10, PRV-11). Reads 2021-2024 only.",
    no_args_is_help=True,
)
app.add_typer(pricer, name="pricer-v0")


@pricer.command("evaluate")
def pricer_evaluate_cmd(
    out: Annotated[Path, typer.Option(help="Output folder (refused under config/ or stores).")],
    wilson_level: Annotated[
        float, typer.Option(help="Confidence level of the Wilson interval shown per bin.")
    ],
    shadow_version: ShadowVersion = DEFAULT_SHADOW_VERSION,
) -> None:
    """PRV-10 walk-forward 2022-2024: selection and PRV-11 on the committed pv0 window fits,
    plus the PRV-03 E-alone comparison. Writes results.json and the pair tables to --out only."""
    import json
    import time
    from collections.abc import Mapping, Sequence

    import polars as pl
    from scipy import stats as sps

    from ge.pricer_v0.evaluation import (
        PRICER_DATA,
        check_out_dir,
        load_rows,
        run_evaluation,
        scored_seasons,
    )
    from ge.pricer_v0.fitting import WindowFit, fit_window, read_fit_file
    from ge.pricer_v0.training import pricer_window, read_window_frames, yards_pools

    dest = check_out_dir(out)
    t0 = time.perf_counter()
    seasons = pricer_window("live").seasons
    rows = load_rows(PRICER_DATA, seasons)
    fits = {f"S{s}": read_fit_file(f"S{s}") for s in scored_seasons()}
    pools = {}
    for w in fits:
        win = pricer_window(w)
        pbp, ff = read_window_frames(win)
        pools[w] = yards_pools(pbp, ff, win)
        del pbp, ff

    def refit(
        w: str, by_stat: Mapping[str, pl.DataFrame], families: Mapping[str, Sequence[str]]
    ) -> WindowFit:
        return fit_window(pricer_window(w), by_stat, pools[w], families=families)

    keep: dict[str, pl.DataFrame] = {}
    res = run_evaluation(
        rows,
        fits=fits,
        pools=pools,
        refit=refit,
        model_version=shadow_version,
        z_report=float(sps.norm.ppf(0.5 + wilson_level / 2)),
        on_step=lambda m: print(f"[{time.perf_counter() - t0:7.1f}s] {m}", flush=True),
        keep_pairs=keep,
    )
    res["model_version"] = shadow_version
    res["wilson_level"] = wilson_level
    res["runtime_s"] = round(time.perf_counter() - t0, 1)
    dest.mkdir(parents=True, exist_ok=True)
    for name, pairs in keep.items():
        pairs.write_parquet(dest / f"pairs_{name}.parquet")
    (dest / "results.json").write_text(
        json.dumps(res, indent=1, default=str), encoding="utf-8", newline="\n"
    )
    for stat, r in res["main"].items():
        print(f"{stat}: winner {r['winner']}, PRV-11 {'PASS' if r['prv11']['passed'] else 'FAIL'}")
    print(f"done {res['runtime_s']}s -> {dest / 'results.json'}")
    print(ATTRIBUTION)


@pricer.command("selection")
def pricer_selection_cmd(
    results: Annotated[Path, typer.Option(help="results.json written by ge pricer-v0 evaluate.")],
    out: Annotated[Path, typer.Option(help="Where to write the record (written once).")],
    code_commit: Annotated[str, typer.Option(help="The commit the evaluation ran on.")],
    selected_on: Annotated[str, typer.Option(help="The selection date (YYYY-MM-DD).")],
) -> None:
    """PRV-10 / SHD-20: write the selection record from an evaluation's results.json, with the
    sha256 of every scored fit file. Each fit file on disk must match the given commit."""
    import hashlib
    import json
    import subprocess

    from ge.config import REPO_ROOT
    from ge.pricer_v0.selection import SCORED_FIT_FILES, selection_record, write_selection

    fit_sha: dict[str, str] = {}
    for rel in SCORED_FIT_FILES:
        disk = (REPO_ROOT / rel).read_bytes()
        at_commit = subprocess.run(
            ["git", "show", f"{code_commit}:{rel}"], cwd=REPO_ROOT, capture_output=True, check=True
        ).stdout
        if at_commit != disk:
            raise typer.BadParameter(f"{rel} on disk differs from {code_commit}")
        fit_sha[rel] = hashlib.sha256(disk).hexdigest()
    raw = results.read_bytes()
    record = selection_record(
        json.loads(raw),
        code_commit=code_commit,
        fit_sha256=fit_sha,
        selected_on=selected_on,
        results_sha256=hashlib.sha256(raw).hexdigest(),
    )
    path = write_selection(record, out)
    for stat, r in record["stats"].items():
        print(
            f"{stat}: {r['selected_family']} (PRV-11 {'PASS' if r['prv11']['passed'] else 'FAIL'})"
        )
    print(f"written {path}")
    print(ATTRIBUTION)
