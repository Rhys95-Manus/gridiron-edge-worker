"""Pricer v0 entry point: one snapshot's market rows -> prices rows (SHD-21), pure.

SHD-21: "Prices are written to three append-only store tables: prices (one row per market row of
a priced snapshot, priced or not) ... Costs and fees are integer centicents; edge and ROI are
floats in probability units. SHD-10 adds no threshold add-on in v0, because pricer v0 uses no
proxy or low-confidence input." SHD-20: "Every pricing call first recomputes every hash; any
mismatch or missing file leaves every market of the snapshot unpriced as freeze_mismatch."
SHD-22: inputs_missing:<dataset>, prior_season_needed, prv02_recheck_mismatch. SHD-23: "The
pricer computes all three stats' μ for every mapped player in a priced game."

Reason order (first failure wins): freeze_mismatch (every market), then PRV-01, PRV-02,
prv02_recheck_mismatch (after the fact), inputs_missing:<dataset>, PRV-08 (out, doubtful,
injury_status_unclear), prior_season_needed, PRV-03 (duplicate_ff_rows, played_set_incomplete,
too_few_stint_games, no_centring_mean, mu_not_positive, the efficiency half-life's
no_fitted_params), then the selected family (no_fitted_params, PRV-05/06's mu_not_positive).
Where the SHD-22 reasons sit among PRV-01..PRV-03 is this module's reading (session 8B report).

SHD-08 F (one contract, rounded up to the cent) is the fee in EDG-03's cost: c = ask + F.
SHD-10: "Buy YES or NO when the EDG-03 yardage and stat-prop thresholds hold against the
order-book ask: edge after fees at least 5¢, ROI at least 10%, bid/ask spread at most 6¢."

SHD-18: the weather flag (ge.shadow.weather_flag) is required on every pricing call whose
snapshot has receptions or receiving-yards rows (decision 2026-11-30). price_snapshot and
unpriced_snapshot read nothing; FrozenPricer.price reads the raw store (inputs, NWS) but never
the shadow store, and nothing here writes anything.

Data: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via
nflverse; data license not stated by the source.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import polars as pl

from ge.config import FITTED_ROOT, REPO_ROOT, Fees, load_fees, load_params
from ge.edge.fees import clv_fee_cc, clv_fee_sensitivity_cc
from ge.pricer_v0.availability import Availability, availability
from ge.pricer_v0.distributions import (
    CompoundReceivingYards,
    CompoundRushingYards,
    NegativeBinomial,
    Poisson,
    generator,
    seed_key,
)
from ge.pricer_v0.fitting import WindowFit, read_fit_file
from ge.pricer_v0.projection import (
    PRV_STATS,
    SERIES_STAT,
    Projection,
    Prv03Fit,
    centring,
    load_prv03_fit,
    project,
)
from ge.pricer_v0.reasons import PricerUnpriced
from ge.pricer_v0.selection import SELECTION_REL, load_selected_families
from ge.pricer_v0.training import YardsPools
from ge.shadow.freeze import (
    MODEL_VERSION,
    YARD_POOLS_REL,
    FreezeCheck,
    read_yard_pools,
    verify_freeze,
)
from ge.shadow.pricing_inputs import PRIOR_SEASON_NEEDED, PricingInputs, open_game_for_pricing
from ge.shadow.weather_flag import WeatherFlag, weather_flag

__all__ = ["WeatherFlag", "load_selected_families"]

SPEC_ID = "SHD-21"
PRICING_MODES = ("live", "after_the_fact")
FREEZE_MISMATCH = "freeze_mismatch"
PRV02_RECHECK_MISMATCH = "prv02_recheck_mismatch"
CLV_STATUSES = ("ok", "ok_late")  # SHD-12: "Only ok and ok_late snapshots enter CLV."
WEATHER_STATS = ("receptions", "receiving_yards")  # SHD-18: "Rushing yards is not affected."
MC_FAMILIES = ("compound",)
_SNAPSHOT_KEY = ("game_id", "snapshot_type", "taken_ts")
_DETAIL_MAX = 500

_UTC = pl.Datetime("us", "UTC")
PRICES_SCHEMA: dict[str, pl.DataType | type[pl.DataType]] = {
    # keys back to the snapshot
    "game_id": pl.Utf8,
    "season": pl.Int64,
    "week": pl.Int64,
    "kickoff_utc": _UTC,
    "snapshot_type": pl.Utf8,
    "target_ts": _UTC,
    "taken_ts": _UTC,
    "ticker": pl.Utf8,
    "snapshot_written_at": _UTC,
    "snapshot_part_sha256": pl.Utf8,
    # market
    "series": pl.Utf8,
    "stat": pl.Utf8,
    "x": pl.Int64,
    "floor_strike": pl.Float64,
    "gsis_id": pl.Utf8,
    "nflverse_team": pl.Utf8,
    "team_code": pl.Utf8,
    # version
    "pricing_mode": pl.Utf8,
    "model_version": pl.Utf8,
    "freeze_id": pl.Utf8,
    "as_of": _UTC,
    "priced_at": _UTC,
    # verdict
    "priced": pl.Boolean,
    "unpriced_reason": pl.Utf8,
    "reason_detail": pl.Utf8,
    # projection (PRV-03)
    "mu": pl.Float64,
    "e": pl.Float64,
    "m": pl.Float64,
    "g": pl.Float64,
    "g_n_eff": pl.Float64,
    "carries_mean": pl.Float64,
    "mu_receptions": pl.Float64,
    "n_games": pl.Int64,
    "n_played": pl.Int64,
    "n_no_ff_row": pl.Int64,
    "group": pl.Utf8,
    "centring_label": pl.Utf8,
    "fit_window": pl.Utf8,
    # distribution
    "family": pl.Utf8,
    "p_yes": pl.Float64,
    "n_draws": pl.Int64,
    "seed_key": pl.Utf8,
    # availability (PRV-08)
    "status_seen": pl.Utf8,
    "availability_flag": pl.Utf8,
    # weather (SHD-18, session 8C)
    "weather_status": pl.Utf8,
    "weather_flag": pl.Boolean,
    "weather_reason": pl.Utf8,
    "weather_values": pl.Utf8,
    "nws_pulled_at": _UTC,
    # book (copied from the snapshot row)
    "yes_ask_cc": pl.Int64,
    "no_ask_cc": pl.Int64,
    "yes_bid_cc": pl.Int64,
    "no_bid_cc": pl.Int64,
    "spread_cc": pl.Int64,
    "yes_bid_depth_2c": pl.Float64,
    "no_bid_depth_2c": pl.Float64,
    # fees (SHD-08), costs and edges (EDG-03)
    "fee_yes_cc": pl.Int64,
    "fee_no_cc": pl.Int64,
    "fee_yes_100_total_cc": pl.Int64,
    "fee_no_100_total_cc": pl.Int64,
    "cost_yes_cc": pl.Int64,
    "cost_no_cc": pl.Int64,
    "edge_yes": pl.Float64,
    "edge_no": pl.Float64,
    "roi_yes": pl.Float64,
    "roi_no": pl.Float64,
    # action (SHD-10)
    "action": pl.Utf8,
    "action_fail": pl.Utf8,
    # CLV and SHD-17 gates
    "clv_excluded": pl.Boolean,
    "clv_exclusion_reasons": pl.Utf8,
    "shd17_excluded": pl.Boolean,
    "shd17_exclusion_reasons": pl.Utf8,
}
_BOOK = (
    "yes_ask_cc",
    "no_ask_cc",
    "yes_bid_cc",
    "no_bid_cc",
    "spread_cc",
    "yes_bid_depth_2c",
    "no_bid_depth_2c",
)


@dataclass(frozen=True)
class PricerModel:
    """The frozen pricer v0: PRV-03's v4 live fit, the pv0 live fit, the frozen yard pools and
    the selected family per stat (PRV-04 to PRV-06 selection)."""

    model_version: str
    prv03_fit: Prv03Fit
    fit: WindowFit
    pools: YardsPools
    selected: Mapping[str, str]


def load_model(season: int, repo_root: Path | None = None) -> PricerModel:
    """SHD-20: the frozen pricer v0 for a target season: v4 live (PRV-03), pv0 live, the yard
    pools read only from the frozen file, and the selected families."""
    root = repo_root or REPO_ROOT
    fit = read_fit_file("live", FITTED_ROOT / "pv0")
    return PricerModel(
        model_version=MODEL_VERSION,
        prv03_fit=load_prv03_fit(season),
        fit=fit,
        pools=read_yard_pools(root / YARD_POOLS_REL, fit),
        selected=load_selected_families(root / SELECTION_REL),
    )


@dataclass(frozen=True)
class Recheck:
    """SHD-22: PRV-02 re-run at taken_ts for one market (after-the-fact pricing)."""

    mapped: bool
    gsis_id: str | None
    nflverse_team: str | None


def player_projections(
    inputs: PricingInputs, model: PricerModel, players: Sequence[tuple[str, str]]
) -> dict[tuple[str, str, str], Projection]:
    """SHD-23: PRV-03 μ for all three stats of every (gsis_id, nflverse_team) given."""
    cm = centring(inputs.ff, inputs.games, inputs.season)
    out = {}
    for gsis_id, team in sorted(set(players)):
        for stat in PRV_STATS:
            out[(gsis_id, team, stat)] = project(
                inputs.ff,
                inputs.games,
                inputs.played,
                target_game_id=inputs.game_id,
                gsis_id=gsis_id,
                team=team,
                stat=stat,
                centring_means=cm,
                fit=model.prv03_fit,
            )
    return out


def _edge_cc(p: float, cost_cc: int) -> float:
    return p * 10_000 - cost_cc


def would_be_action(
    p_yes: float, cost_yes_cc: int | None, cost_no_cc: int | None, spread_cc: int | None
) -> tuple[str | None, dict[str, list[str]]]:
    """SHD-10 against EDG-03's yardage and stat-prop row, no add-on in v0 (SHD-21): a side
    passes when edge >= 5c, ROI >= 10% and spread <= 6c. Returns (buy_yes / buy_no / None, the
    failed checks per side)."""
    e = load_params().edge
    min_edge = int(e.edg_03_yardage_min_edge_cc.value)
    min_roi = float(e.edg_03_yardage_min_roi.value)
    max_spread = int(e.edg_03_yardage_max_spread_cc.value)
    fail: dict[str, list[str]] = {}
    for side, p, cost in (("yes", p_yes, cost_yes_cc), ("no", 1.0 - p_yes, cost_no_cc)):
        f: list[str] = []
        if cost is None:
            f.append("no_ask")
        else:
            edge = _edge_cc(p, cost)
            if not edge >= min_edge:
                f.append("edge")
            if not edge >= min_roi * cost:
                f.append("roi")
        if spread_cc is None or not spread_cc <= max_spread:
            f.append("spread")
        fail[side] = f
    passing = [s for s in ("yes", "no") if not fail[s]]
    if len(passing) == 2:
        raise NotImplementedError("SHD-10: both sides pass; the spec does not say which to buy")
    return (f"buy_{passing[0]}" if passing else None), fail


def _family_ladder(
    family: str,
    stat: str,
    proj: Projection,
    rec_proj: Projection | None,
    strikes: tuple[int, ...],
    model: PricerModel,
    game_id: str,
) -> tuple[tuple[float, ...] | None, str | None, float | None, int | None, str | None]:
    """The selected family's p ladder: (ps or None, unpriced reason, mu_receptions, n_draws,
    seed_key)."""
    fit, group = model.fit, str(proj.group)
    mu = float(proj.mu)  # type: ignore[arg-type]
    no_params = PricerUnpriced.NO_FITTED_PARAMS.value
    if family == "poisson":
        return Poisson().p_over(mu, strikes), None, None, None, None
    if family == "negative_binomial":
        size = fit.nb_size.get(group)
        if size is None:
            return None, no_params, None, None, None
        return NegativeBinomial(size).p_over(mu, strikes), None, None, None, None
    if family == "empirical_ratio":
        er = fit.empirical.get((stat, group))
        if er is None:
            return None, no_params, None, None, None
        return er.p_over(mu, strikes), None, None, None, None
    if family == "hurdle_gamma" and stat == "receiving_yards":
        h = fit.hurdle.get(group)
        return (
            (None, no_params, None, None, None)
            if h is None
            else (h.p_over(mu, strikes), None, None, None, None)
        )
    if family == "shifted_gamma" and stat == "rushing_yards":
        s = fit.shifted.get(group)
        return (
            (None, no_params, None, None, None)
            if s is None
            else (s.p_over(mu, strikes), None, None, None, None)
        )
    if family != "compound":
        raise ValueError(f"PRV-04..06: {family!r} is not a {stat} family")
    n = int(load_params().pricer_v0.prv_07_monte_carlo_draws.value)
    key = seed_key(game_id, model.model_version, proj.gsis_id, stat)
    rng = generator(game_id, model.model_version, proj.gsis_id, stat)
    got: tuple[float, ...] | PricerUnpriced
    if stat == "receiving_yards":
        n_fam: Poisson | NegativeBinomial | None
        rec_family = model.selected["receptions"]
        if rec_family == "poisson":
            n_fam = Poisson()
        else:
            size = fit.nb_size.get(group)
            n_fam = None if size is None else NegativeBinomial(size)
        pool = model.pools.per_reception.get(group, ())
        if n_fam is None or group not in fit.compound_receiving or not pool:
            return None, no_params, None, None, None
        mu_rec = None if rec_proj is None else rec_proj.mu
        if mu_rec is None:
            # PRV-05: "A receptions μ that PRV-03 leaves unset counts as ≤ 0." (sync 13)
            return None, PricerUnpriced.MU_NOT_POSITIVE.value, None, None, None
        got = CompoundReceivingYards(n_fam, pool).p_over(mu, mu_rec, strikes, rng, n)
    elif stat == "rushing_yards":
        size = fit.carries_size.get(group)
        pool = model.pools.per_carry.get(group, ())
        if size is None or not pool:
            return None, no_params, None, None, None
        got = CompoundRushingYards(size, pool).p_over(
            mu, float(proj.carries_mean or 0.0), strikes, rng, n
        )
        mu_rec = None
    else:
        raise ValueError(f"PRV-04: compound is not a {stat} family")
    if isinstance(got, PricerUnpriced):
        return None, got.value, mu_rec, None, None
    return got, None, mu_rec, n, key


def _one_snapshot(rows: pl.DataFrame) -> dict[str, Any]:
    keys = rows.select(_SNAPSHOT_KEY).unique()
    if keys.height != 1:
        raise ValueError(f"{SPEC_ID}: price_snapshot takes the rows of one snapshot")
    return keys.row(0, named=True)


def _has_weather_rows(rows: pl.DataFrame) -> bool:
    if "series" not in rows.columns:
        return False
    return any(SERIES_STAT.get(str(s)) in WEATHER_STATS for s in rows["series"].to_list())


def _fee(ask: int | None, series: str, fees: Fees, sensitivity: bool = False) -> int | None:
    if ask is None:
        return None
    return (clv_fee_sensitivity_cc if sensitivity else clv_fee_cc)(int(ask), series, fees)


def price_snapshot(
    rows: pl.DataFrame,
    *,
    pricing_mode: str,
    snapshot_status: str,
    freeze: FreezeCheck,
    inputs: PricingInputs | None,
    model: PricerModel | None,
    priced_at: dt.datetime,
    snapshot_part_sha256: str | None = None,
    recheck: Mapping[str, Recheck] | None = None,
    weather: WeatherFlag | None = None,
    fees: Fees | None = None,
) -> pl.DataFrame:
    """SHD-21: one prices row per market row of the snapshot (PRICES_SCHEMA, ticker order).
    `rows` are the snapshots rows of one (game_id, snapshot_type, taken_ts); `recheck` is
    PRV-02 re-run at taken_ts per ticker, required after the fact and refused live."""
    if pricing_mode not in PRICING_MODES:
        raise ValueError(f"{SPEC_ID}: pricing_mode must be one of {PRICING_MODES}")
    if (pricing_mode == "after_the_fact") != (recheck is not None):
        raise ValueError(
            "SHD-22: after-the-fact pricing needs the PRV-02 re-check; live pricing takes none"
        )
    _one_snapshot(rows)
    if weather is None and _has_weather_rows(rows):
        raise ValueError(
            "SHD-18: the weather flag is required when a snapshot has receptions or "
            "receiving-yards rows"
        )
    fees = fees or load_fees()
    rows = rows.sort("ticker")
    recs = list(rows.iter_rows(named=True))
    frozen_ok = freeze.ok
    if frozen_ok and (inputs is None or model is None):
        raise ValueError(f"{SPEC_ID}: a passed freeze check needs inputs and the model")

    # Per-row verdict up to PRV-03 (no μ needed yet).
    pre: dict[str, tuple[str | None, str | None]] = {}
    needs_player: set[tuple[str, str]] = set()
    for r in recs:
        t = str(r["ticker"])
        if not frozen_ok:
            pre[t] = (FREEZE_MISMATCH, "; ".join(freeze.mismatches)[:_DETAIL_MAX])
        elif not r["prv01_in_scope"]:
            pre[t] = (str(r["prv01_reason"]), None)
        elif not r["prv02_mapped"]:
            pre[t] = (str(r["prv02_reason"]), None)
        else:
            rc = None if recheck is None else recheck.get(t)
            stored = (True, r["gsis_id"], r["nflverse_team"])
            if recheck is not None and (
                rc is None or (rc.mapped, rc.gsis_id, rc.nflverse_team) != stored
            ):
                seen = None if rc is None else (rc.mapped, rc.gsis_id, rc.nflverse_team)
                why_rc = f"stored {stored}, re-check {seen}"
                pre[t] = (PRV02_RECHECK_MISMATCH, why_rc[:_DETAIL_MAX])
            elif inputs is not None and inputs.missing is not None:
                pre[t] = (inputs.missing, None)
            else:
                pre[t] = (None, None)
                needs_player.add((str(r["gsis_id"]), str(r["nflverse_team"])))

    avail: dict[tuple[str, str], Availability] = {}
    projs: dict[tuple[str, str, str], Projection] = {}
    if needs_player:
        assert inputs is not None and model is not None and inputs.week is not None
        for gsis_id, team in sorted(needs_player):
            avail[(gsis_id, team)] = availability(
                inputs.injuries, season=inputs.season, week=inputs.week, team=team, gsis_id=gsis_id
            )
        if not inputs.prior_season_needed:
            projs = player_projections(inputs, model, sorted(needs_player))

    # Verdict through PRV-03 per row; strikes per (player, stat) reaching the family.
    stage: dict[str, tuple[str | None, str | None]] = {}
    ladders_needed: dict[tuple[str, str, str], set[int]] = {}
    for r in recs:
        t = str(r["ticker"])
        reason, detail = pre[t]
        if reason is None and (str(r["gsis_id"]), str(r["nflverse_team"])) in avail:
            pk = (str(r["gsis_id"]), str(r["nflverse_team"]))
            a = avail[pk]
            stat = SERIES_STAT[str(r["series"])]
            if a.reason is not None:
                reason = a.reason.value
            elif inputs is not None and inputs.prior_season_needed:
                reason = PRIOR_SEASON_NEEDED
            elif projs[(*pk, stat)].reason is not None:
                reason = projs[(*pk, stat)].reason.value  # type: ignore[union-attr]
            else:
                ladders_needed.setdefault((*pk, stat), set()).add(int(r["x"]))
        stage[t] = (reason, detail)

    ladder: dict[tuple[str, str, str], tuple[Any, ...]] = {}
    for (gsis_id, team, stat), xs in sorted(ladders_needed.items()):
        assert model is not None and inputs is not None
        strikes = tuple(sorted(xs))
        ps, why, mu_rec, n_draws, key = _family_ladder(
            model.selected[stat],
            stat,
            projs[(gsis_id, team, stat)],
            projs.get((gsis_id, team, "receptions")),
            strikes,
            model,
            inputs.game_id,
        )
        ladder[(gsis_id, team, stat)] = (strikes, ps, why, mu_rec, n_draws, key)

    out = []
    for r in recs:
        t = str(r["ticker"])
        series = str(r["series"])
        row_stat = SERIES_STAT.get(series)
        row_reason, detail = stage[t]
        pk = (str(r["gsis_id"]), str(r["nflverse_team"]))
        proj = projs.get((*pk, row_stat)) if row_stat is not None else None
        av = avail.get(pk)
        p_yes = family = key = None
        mu_rec = n_draws = None
        lad = ladder.get((*pk, row_stat)) if row_stat is not None and row_reason is None else None
        if lad is not None:
            strikes, ps, why, mu_rec, n_draws, key = lad
            family = model.selected[str(row_stat)] if model is not None else None
            if ps is None:
                row_reason = why
                n_draws = key = None
            else:
                p_yes = float(ps[strikes.index(int(r["x"]))])
        priced = frozen_ok and row_reason is None and p_yes is not None

        fee_y = _fee(r.get("yes_ask_cc"), series, fees)
        fee_n = _fee(r.get("no_ask_cc"), series, fees)
        cost_y = None if fee_y is None else int(r["yes_ask_cc"]) + fee_y
        cost_n = None if fee_n is None else int(r["no_ask_cc"]) + fee_n
        edge_y = edge_n = roi_y = roi_n = None
        action = action_fail = None
        if priced:
            assert p_yes is not None
            if cost_y is not None:
                edge_y = p_yes - cost_y / 10_000
                roi_y = edge_y / (cost_y / 10_000)
            if cost_n is not None:
                edge_n = (1.0 - p_yes) - cost_n / 10_000
                roi_n = edge_n / (cost_n / 10_000)
            action, fails = would_be_action(p_yes, cost_y, cost_n, r.get("spread_cc"))
            action_fail = json.dumps(fails, sort_keys=True)
        else:
            cost_y = cost_n = None

        flagged = weather is not None and weather.flag and row_stat in WEATHER_STATS
        clv_why: list[str] = []
        if snapshot_status not in CLV_STATUSES:
            clv_why.append(f"snapshot_status:{snapshot_status}")
        if flagged:
            clv_why.append("weather_flag")
        shd17_why = list(clv_why)
        if pricing_mode == "after_the_fact":
            shd17_why.append("after_the_fact")
        w = weather if row_stat in WEATHER_STATS else None

        out.append(
            {
                "game_id": r["game_id"],
                "season": r.get("season"),
                "week": r.get("week"),
                "kickoff_utc": r["kickoff_utc"],
                "snapshot_type": r["snapshot_type"],
                "target_ts": r.get("target_ts"),
                "taken_ts": r["taken_ts"],
                "ticker": t,
                "snapshot_written_at": r.get("written_at"),
                "snapshot_part_sha256": snapshot_part_sha256,
                "series": series,
                "stat": row_stat,
                "x": r.get("x"),
                "floor_strike": r.get("floor_strike"),
                "gsis_id": r.get("gsis_id"),
                "nflverse_team": r.get("nflverse_team"),
                "team_code": r.get("team_code"),
                "pricing_mode": pricing_mode,
                "model_version": None if model is None else model.model_version,
                "freeze_id": freeze.freeze_id,
                "as_of": None if inputs is None else inputs.as_of,
                "priced_at": priced_at,
                "priced": priced,
                "unpriced_reason": None if priced else row_reason,
                "reason_detail": detail,
                "mu": None if proj is None else proj.mu,
                "e": None if proj is None else proj.e,
                "m": None if proj is None else proj.m,
                "g": None if proj is None else proj.g,
                "g_n_eff": None if proj is None else proj.g_n_eff,
                "carries_mean": None if proj is None else proj.carries_mean,
                "mu_receptions": mu_rec,
                "n_games": None if proj is None else proj.n_games,
                "n_played": None if proj is None else proj.n_played,
                "n_no_ff_row": None if proj is None else proj.n_no_ff_row,
                "group": None if proj is None else proj.group,
                "centring_label": None if proj is None else proj.centring_label,
                "fit_window": None if proj is None or model is None else model.prv03_fit.window,
                "family": family,
                "p_yes": p_yes,
                "n_draws": n_draws,
                "seed_key": key,
                "status_seen": None if av is None else av.status_seen,
                "availability_flag": None if av is None or av.flag is None else av.flag.value,
                "weather_status": None if w is None else w.status,
                "weather_flag": None if w is None else w.flag,
                "weather_reason": None if w is None else w.reason,
                "weather_values": None if w is None else w.values_json,
                "nws_pulled_at": None if w is None else w.nws_pulled_at,
                **{c: r.get(c) for c in _BOOK},
                "fee_yes_cc": fee_y,
                "fee_no_cc": fee_n,
                "fee_yes_100_total_cc": _fee(r.get("yes_ask_cc"), series, fees, True),
                "fee_no_100_total_cc": _fee(r.get("no_ask_cc"), series, fees, True),
                "cost_yes_cc": cost_y,
                "cost_no_cc": cost_n,
                "edge_yes": edge_y,
                "edge_no": edge_n,
                "roi_yes": roi_y,
                "roi_no": roi_n,
                "action": action,
                "action_fail": action_fail,
                "clv_excluded": bool(clv_why),
                "clv_exclusion_reasons": json.dumps(clv_why),
                "shd17_excluded": bool(shd17_why),
                "shd17_exclusion_reasons": json.dumps(shd17_why),
            }
        )
    return pl.DataFrame(out, schema=PRICES_SCHEMA)


def price_input_rows(
    inputs: PricingInputs, *, snapshot_type: str, pricing_mode: str
) -> list[dict[str, Any]]:
    """SHD-21 price_inputs: one row per (priced snapshot, dataset), recording the pull used."""
    return [
        {
            "game_id": inputs.game_id,
            "snapshot_type": snapshot_type,
            "taken_ts": inputs.taken_ts,
            "as_of": inputs.as_of,
            "dataset": rec.dataset,
            "season": rec.season,
            "pulled_at": rec.pulled_at,
            "path": rec.path,
            "content_sha256": rec.content_sha256,
            "n_rows": rec.n_rows,
            "note": rec.note,
            "pricing_mode": pricing_mode,
        }
        for rec in inputs.records
    ]


# ---- what the tick calls (SHD-23); the tick glue itself is ge.shadow.live_pricing ----


@dataclass(frozen=True)
class PricedSnapshot:
    """One snapshot's prices rows (PRICES_SCHEMA) and its price_inputs rows."""

    prices: pl.DataFrame
    inputs: list[dict[str, Any]]


class SnapshotLike(Protocol):
    """The captured snapshot the tick hands over (ge.shadow.live_pricing.SnapshotToPrice)."""

    @property
    def game_id(self) -> str: ...
    @property
    def taken_ts(self) -> dt.datetime: ...
    @property
    def kickoff_utc(self) -> dt.datetime: ...
    @property
    def snapshot_type(self) -> str: ...
    @property
    def snapshot_status(self) -> str: ...
    @property
    def part_sha256(self) -> str | None: ...
    @property
    def rows(self) -> pl.DataFrame: ...


def unpriced_snapshot(
    rows: pl.DataFrame,
    *,
    reason: str,
    detail: str | None,
    pricing_mode: str,
    snapshot_status: str,
    priced_at: dt.datetime,
    freeze_id: str | None,
    snapshot_part_sha256: str | None,
    fees: Fees | None = None,
) -> pl.DataFrame:
    """SHD-21 / SHD-23: every market row of one snapshot unpriced with one reason
    (pricing_error, pricing_deferred): keys, book, fees and the CLV/SHD-17 flags as in
    price_snapshot; no projection, p, cost, edge or action."""
    if pricing_mode not in PRICING_MODES:
        raise ValueError(f"{SPEC_ID}: pricing_mode must be one of {PRICING_MODES}")
    _one_snapshot(rows)
    fees = fees or load_fees()
    clv_why = [] if snapshot_status in CLV_STATUSES else [f"snapshot_status:{snapshot_status}"]
    shd17_why = clv_why + (["after_the_fact"] if pricing_mode == "after_the_fact" else [])
    out = []
    for r in rows.sort("ticker").iter_rows(named=True):
        series = str(r.get("series"))
        row: dict[str, Any] = dict.fromkeys(PRICES_SCHEMA)
        row.update(
            {
                "game_id": r["game_id"],
                "season": r.get("season"),
                "week": r.get("week"),
                "kickoff_utc": r["kickoff_utc"],
                "snapshot_type": r["snapshot_type"],
                "target_ts": r.get("target_ts"),
                "taken_ts": r["taken_ts"],
                "ticker": r["ticker"],
                "snapshot_written_at": r.get("written_at"),
                "snapshot_part_sha256": snapshot_part_sha256,
                "series": r.get("series"),
                "stat": SERIES_STAT.get(series),
                "x": r.get("x"),
                "floor_strike": r.get("floor_strike"),
                "gsis_id": r.get("gsis_id"),
                "nflverse_team": r.get("nflverse_team"),
                "team_code": r.get("team_code"),
                "pricing_mode": pricing_mode,
                "model_version": MODEL_VERSION,
                "freeze_id": freeze_id,
                "priced_at": priced_at,
                "priced": False,
                "unpriced_reason": reason,
                "reason_detail": None if detail is None else detail[:_DETAIL_MAX],
                **{c: r.get(c) for c in _BOOK},
                "fee_yes_cc": _fee(r.get("yes_ask_cc"), series, fees),
                "fee_no_cc": _fee(r.get("no_ask_cc"), series, fees),
                "fee_yes_100_total_cc": _fee(r.get("yes_ask_cc"), series, fees, True),
                "fee_no_100_total_cc": _fee(r.get("no_ask_cc"), series, fees, True),
                "clv_excluded": bool(clv_why),
                "clv_exclusion_reasons": json.dumps(clv_why),
                "shd17_excluded": bool(shd17_why),
                "shd17_exclusion_reasons": json.dumps(shd17_why),
            }
        )
        out.append(row)
    return pl.DataFrame(out, schema=PRICES_SCHEMA)


class FrozenPricer:
    """SHD-20 / SHD-23: one pricing call's frozen pricer. The freeze check is done once, when
    the call starts; the model is loaded on first use, only when the check passed."""

    def __init__(
        self, freeze: FreezeCheck, season: int, *, repo_root: Path, data_root: Path
    ) -> None:
        self.freeze = freeze
        self.season = season
        self.repo_root = repo_root
        self.data_root = data_root
        self._model: PricerModel | None = None

    def model(self) -> PricerModel:
        if self._model is None:
            self._model = load_model(self.season, self.repo_root)
        return self._model

    def price(
        self, snap: SnapshotLike, *, priced_at: dt.datetime, pricing_mode: str = "live"
    ) -> PricedSnapshot:
        """Live pricing of one captured snapshot: the SHD-18 flag, the SHD-22 inputs at its own
        taken_ts and price_snapshot (freeze_mismatch rows when the check failed)."""
        weather = (
            weather_flag(snap.game_id, snap.kickoff_utc, snap.taken_ts, root=self.data_root)
            if _has_weather_rows(snap.rows)
            else None
        )
        inputs = model = None
        if self.freeze.ok:
            inputs = open_game_for_pricing(snap.game_id, snap.taken_ts, root=self.data_root)
            model = self.model()
        prices = price_snapshot(
            snap.rows,
            pricing_mode=pricing_mode,
            snapshot_status=snap.snapshot_status,
            freeze=self.freeze,
            inputs=inputs,
            model=model,
            priced_at=priced_at,
            snapshot_part_sha256=snap.part_sha256,
            weather=weather,
        )
        in_rows = (
            []
            if inputs is None
            else price_input_rows(
                inputs, snapshot_type=snap.snapshot_type, pricing_mode=pricing_mode
            )
        )
        return PricedSnapshot(prices, in_rows)


def frozen_pricer(
    season: int, *, repo_root: Path | None = None, data_root: Path | None = None
) -> FrozenPricer:
    """SHD-20: "Every pricing call first recomputes every hash"."""
    from ge.ingest.raw import DATA_ROOT

    root = repo_root or REPO_ROOT
    return FrozenPricer(
        verify_freeze(root), season, repo_root=root, data_root=data_root or DATA_ROOT
    )
