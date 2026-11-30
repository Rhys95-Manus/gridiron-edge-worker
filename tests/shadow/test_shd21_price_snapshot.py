"""SHD-21 / SHD-08 / SHD-10 / EDG-03: price_snapshot() turns one snapshot's rows into prices rows.

Every player, team, game and book here is synthetic (no real-world facts). The checks:
- SHD-01: one prices row per market row of the snapshot, priced or not.
- SHD-20: a failed freeze check leaves every market unpriced as freeze_mismatch.
- Reason order: PRV-01, PRV-02, (after the fact) prv02_recheck_mismatch, inputs_missing:<ds>,
  PRV-08, prior_season_needed, PRV-03, then the distribution (no_fitted_params, PRV-05/06's
  mu_not_positive).
- PRV-04 to PRV-07: the selected family's p, one ladder per player and stat.
- SHD-08 fees, EDG-03 cost/edge/ROI, SHD-10 would-be action, CLV / SHD-17 exclusions.
"""

import datetime as dt
import json
from typing import Any

import polars as pl
import pytest
from scipy import stats as sps

from ge.config import load_params
from ge.edge.fees import clv_fee_cc, clv_fee_sensitivity_cc
from ge.pricer_v0.distributions import (
    CompoundReceivingYards,
    EmpiricalRatio,
    NegativeBinomial,
    generator,
    seed_key,
)
from ge.pricer_v0.fitting import WindowFit
from ge.pricer_v0.training import YardsPools
from ge.shadow import pricing as pr
from ge.shadow.freeze import FreezeCheck
from ge.shadow.pricing_inputs import InputRecord, PricingInputs
from tests.shadow.test_prv03_projection import FIT, SEASON, ff, ffrow, gid

TARGET = f"{SEASON}_05_TMA_TMB"
KICK = dt.datetime(2024, 10, 6, 17, 0, tzinfo=dt.UTC)
TAKEN = KICK - dt.timedelta(hours=24)
PRICED_AT = TAKEN + dt.timedelta(seconds=30)
OK = FreezeCheck(True, "f" * 64, ())
NB_SIZE = 3.0
REC_POOL = (8.0, 12.0, 15.0, 4.0, 22.0, 9.0)
RUSH_RATIOS = ((0.5, 1.0, 1.5), (0.8, 1.2))


def _mean(v: tuple[float, ...]) -> float:
    return sum(v) / len(v)


FIT_W = WindowFit(
    window="live",
    test_season=None,
    seasons=(2021, 2022, 2023, 2024),
    nb_size={"WR": NB_SIZE},
    carries_size={"RB": 2.0},
    compound_receiving={"WR": _mean(REC_POOL)},
    compound_per_carry_mean={},
    hurdle={},
    shifted={},
    empirical={("rushing_yards", "RB"): EmpiricalRatio((0.0, 30.0, 200.0), RUSH_RATIOS)},
    n={},
    missing={},
)
POOLS = YardsPools("live", (2021, 2022, 2023, 2024), {"WR": REC_POOL}, {}, 0, 0)
SELECTED = {
    "receptions": "negative_binomial",
    "receiving_yards": "compound",
    "rushing_yards": "empirical_ratio",
}
MODEL = pr.PricerModel(model_version="0", prv03_fit=FIT, fit=FIT_W, pools=POOLS, selected=SELECTED)


def _ff_rows() -> list[dict[str, Any]]:
    rows = []
    for w in (1, 2, 3, 4):
        rows.append(ffrow(gid(w), player="P1", receptions=4.0, receptions_exp=4.0))
        rows.append(
            ffrow(
                gid(w),
                player="P2",
                position="RB",
                rec_attempt=1.0,
                receptions=1.0,
                receptions_exp=1.0,
                rec_yards_gained=5.0,
                rec_yards_gained_exp=5.0,
                rush_attempt=12.0,
                rush_yards_gained=50.0,
                rush_yards_gained_exp=50.0,
            )
        )
        rows.append(ffrow(gid(w), player="P4", position="TE", receptions=2.0, receptions_exp=2.0))
        if w >= 3:  # two games only
            rows.append(ffrow(gid(w), player="P3"))
    return rows


def _games() -> pl.DataFrame:
    rows = [
        {"team": t, "game_id": gid(w), "week": w, "g": float(4 - w)}
        for t in ("TMA", "TMB")
        for w in (1, 2, 3, 4)
    ]
    return pl.DataFrame(
        rows, schema={"team": pl.Utf8, "game_id": pl.Utf8, "week": pl.Int64, "g": pl.Float64}
    )


def _played(frame: pl.DataFrame) -> pl.DataFrame:
    return frame.select(
        pl.col("player_id").alias("gsis_id"), pl.col("posteam").alias("team"), "game_id"
    )


def _injuries(rows: list[tuple[str, str]] = ()) -> pl.DataFrame:  # type: ignore[assignment]
    return pl.DataFrame(
        [
            {"season": SEASON, "week": 5, "team": "TMA", "gsis_id": g, "report_status": s}
            for g, s in rows
        ],
        schema={
            "season": pl.Int64,
            "week": pl.Int64,
            "team": pl.Utf8,
            "gsis_id": pl.Utf8,
            "report_status": pl.Utf8,
        },
    )


def _inputs(**kw: Any) -> PricingInputs:
    frame = ff(_ff_rows())
    base: dict[str, Any] = dict(
        game_id=TARGET,
        season=SEASON,
        week=5,
        taken_ts=TAKEN,
        as_of=TAKEN - dt.timedelta(microseconds=1),
        ff=frame,
        games=_games(),
        played=_played(frame),
        injuries=_injuries([("PX", "Out")]),  # another player: the final report is in
        rosters_weekly=pl.DataFrame(),
        prior_season_needed=False,
        ff_not_published=(),
        records=(InputRecord("pbp", SEASON, TAKEN - dt.timedelta(hours=3), "p", "s", 10, None),),
        missing=None,
    )
    base.update(kw)
    return PricingInputs(**base)


def srow(
    ticker: str,
    series: str = "KXNFLREC",
    x: int = 4,
    gsis: str | None = "P1",
    *,
    yes_ask: int | None = 4000,
    no_ask: int | None = 6300,
    spread: int | None = 300,
    in_scope: bool = True,
    mapped: bool | None = True,
    prv01_reason: str | None = None,
    prv02_reason: str | None = None,
    team: str = "TMA",
) -> dict[str, Any]:
    return {
        "game_id": TARGET,
        "season": SEASON,
        "week": 5,
        "kickoff_utc": KICK,
        "snapshot_type": "T-24h",
        "target_ts": TAKEN,
        "taken_ts": TAKEN,
        "ticker": ticker,
        "series": series,
        "x": x if in_scope else None,
        "floor_strike": x - 0.5 if in_scope else None,
        "prv01_in_scope": in_scope,
        "prv01_reason": prv01_reason,
        "team_code": "TA",
        "prv02_mapped": mapped,
        "prv02_reason": prv02_reason,
        "gsis_id": gsis if mapped else None,
        "nflverse_team": team if mapped else None,
        "yes_ask_cc": yes_ask,
        "no_ask_cc": no_ask,
        "yes_bid_cc": None if no_ask is None else 10000 - no_ask,
        "no_bid_cc": None if yes_ask is None else 10000 - yes_ask,
        "spread_cc": spread,
        "yes_bid_depth_2c": 10.0,
        "no_bid_depth_2c": 5.0,
        "pricing_mode": "live",
        "written_at": TAKEN + dt.timedelta(seconds=40),
    }


# SHD-18 (decision 2026-11-30): the flag is required for receptions and receiving-yards rows;
# a dome game is never flagged, so it leaves every other outcome as it was.
CALM = pr.WeatherFlag(
    status="skip_roof", flag=False, reason=None, values_json=None, nws_pulled_at=None
)


def price(
    rows: list[dict[str, Any]],
    *,
    mode: str = "live",
    status: str = "ok",
    freeze: FreezeCheck = OK,
    inputs: PricingInputs | None = None,
    model: pr.PricerModel = MODEL,
    **kw: Any,
) -> pl.DataFrame:
    kw.setdefault("weather", CALM)
    return pr.price_snapshot(
        pl.DataFrame(rows, infer_schema_length=None),
        pricing_mode=mode,
        snapshot_status=status,
        freeze=freeze,
        inputs=_inputs() if inputs is None else inputs,
        model=model,
        priced_at=PRICED_AT,
        **kw,
    )


def by_ticker(df: pl.DataFrame) -> dict[str, dict[str, Any]]:
    return {r["ticker"]: r for r in df.iter_rows(named=True)}


# ---- shape ----


def test_one_prices_row_per_snapshot_row_with_the_schema() -> None:
    rows = [srow("A"), srow("B", in_scope=False, prv01_reason="not_greater"), srow("C", x=6)]
    out = price(rows)
    assert out.height == 3 and sorted(out["ticker"].to_list()) == ["A", "B", "C"]
    assert dict(out.schema) == pr.PRICES_SCHEMA
    r = by_ticker(out)["A"]
    assert r["game_id"] == TARGET and r["taken_ts"] == TAKEN and r["kickoff_utc"] == KICK
    assert r["snapshot_written_at"] == TAKEN + dt.timedelta(seconds=40)
    assert r["pricing_mode"] == "live" and r["model_version"] == "0"
    assert r["freeze_id"] == "f" * 64 and r["priced_at"] == PRICED_AT
    assert r["as_of"] == TAKEN - dt.timedelta(microseconds=1)
    assert r["yes_ask_cc"] == 4000 and r["spread_cc"] == 300 and r["no_bid_depth_2c"] == 5.0


def test_pricing_is_deterministic() -> None:
    rows = [srow("A"), srow("R", "KXNFLRECYDS", 40), srow("U", "KXNFLRSHYDS", 50, "P2")]
    assert price(rows).equals(price(rows))


def test_rows_from_two_snapshots_are_refused() -> None:
    rows = [srow("A"), {**srow("B"), "taken_ts": TAKEN + dt.timedelta(seconds=1)}]
    with pytest.raises(ValueError, match="one snapshot"):
        price(rows)


def test_an_unknown_pricing_mode_is_refused() -> None:
    with pytest.raises(ValueError, match="pricing_mode"):
        price([srow("A")], mode="guess")


# ---- reasons ----


def test_a_failed_freeze_leaves_every_market_unpriced() -> None:
    bad = FreezeCheck(False, "e" * 64, ("uv.lock: sha256 differs",))
    rows = [srow("A"), srow("B", in_scope=False, prv01_reason="not_greater")]
    out = price(rows, freeze=bad)
    assert out["unpriced_reason"].to_list() == ["freeze_mismatch", "freeze_mismatch"]
    assert out["priced"].to_list() == [False, False]
    assert out["p_yes"].null_count() == 2 and out["action"].null_count() == 2
    assert all("uv.lock" in d for d in out["reason_detail"].to_list())
    assert out["freeze_id"].to_list() == ["e" * 64] * 2


def test_prv01_and_prv02_reasons_come_first() -> None:
    rows = [
        srow("A", in_scope=False, prv01_reason="not_greater"),
        srow("B", mapped=False, prv02_reason="no_match"),
    ]
    out = by_ticker(price(rows, inputs=_inputs(missing="inputs_missing:pbp")))
    assert out["A"]["unpriced_reason"] == "not_greater"
    assert out["B"]["unpriced_reason"] == "no_match"


def test_inputs_missing_comes_after_prv02() -> None:
    out = price([srow("A")], inputs=_inputs(missing="inputs_missing:injuries"))
    assert out["unpriced_reason"].to_list() == ["inputs_missing:injuries"]


def test_prv08_out_comes_before_prv03() -> None:
    inp = _inputs(injuries=_injuries([("P3", "Out")]))
    out = price([srow("A", gsis="P3")], inputs=inp)
    assert out["unpriced_reason"].to_list() == ["out"]
    assert out["status_seen"].to_list() == ["Out"]


def test_prior_season_needed_after_prv08() -> None:
    out = price([srow("A")], inputs=_inputs(prior_season_needed=True))
    assert out["unpriced_reason"].to_list() == ["prior_season_needed"]
    inp = _inputs(prior_season_needed=True, injuries=_injuries([("P1", "Doubtful")]))
    assert price([srow("A")], inputs=inp)["unpriced_reason"].to_list() == ["doubtful"]


def test_prv03_reason() -> None:
    out = price([srow("A", gsis="P3")])
    assert out["unpriced_reason"].to_list() == ["too_few_stint_games"]
    assert out["n_games"].to_list() == [2]


def test_no_fitted_params_for_the_selected_family() -> None:
    out = price([srow("A", gsis="P4")])  # TE: no NB size
    assert out["unpriced_reason"].to_list() == ["no_fitted_params"]
    assert out["mu"].to_list()[0] is not None


def test_prv02_recheck_mismatch_after_the_fact() -> None:
    rows = [srow("A"), srow("B", x=6)]
    recheck = {
        "A": pr.Recheck(mapped=True, gsis_id="P1", nflverse_team="TMA"),
        "B": pr.Recheck(mapped=True, gsis_id="P9", nflverse_team="TMA"),
    }
    out = by_ticker(price(rows, mode="after_the_fact", recheck=recheck))
    assert out["A"]["priced"] and out["A"]["unpriced_reason"] is None
    assert out["B"]["unpriced_reason"] == "prv02_recheck_mismatch"
    assert "P9" in out["B"]["reason_detail"]


def test_after_the_fact_needs_the_recheck_and_live_refuses_it() -> None:
    with pytest.raises(ValueError, match="re-check"):
        price([srow("A")], mode="after_the_fact")
    rc = {"A": pr.Recheck(True, "P1", "TMA")}
    with pytest.raises(ValueError, match="re-check"):
        price([srow("A")], recheck=rc)


# ---- p ----


def test_receptions_negative_binomial_p() -> None:
    out = by_ticker(price([srow("A", x=3), srow("B", x=5), srow("C", x=7)]))
    mu = 4.0  # E with actual == expected everywhere: centring 0, G = 0
    for t, x in (("A", 3), ("B", 5), ("C", 7)):
        r = out[t]
        assert r["priced"] and r["family"] == "negative_binomial" and r["mu"] == pytest.approx(mu)
        want = float(sps.nbinom.sf(x - 1, NB_SIZE, NB_SIZE / (NB_SIZE + mu)))
        assert r["p_yes"] == pytest.approx(want, abs=1e-15)
        assert r["n_draws"] is None and r["seed_key"] is None
    assert out["A"]["p_yes"] >= out["B"]["p_yes"] >= out["C"]["p_yes"]


def test_rushing_empirical_ratio_p() -> None:
    out = by_ticker(price([srow("U", "KXNFLRSHYDS", 50, "P2"), srow("V", "KXNFLRSHYDS", 70, "P2")]))
    er = FIT_W.empirical[("rushing_yards", "RB")]
    mu = out["U"]["mu"]
    want = er.p_over(mu, (50, 70))
    assert (out["U"]["p_yes"], out["V"]["p_yes"]) == want
    assert out["U"]["family"] == "empirical_ratio"


def test_receiving_compound_uses_the_receptions_mu_and_the_prv07_seed() -> None:
    rows = [srow("R", "KXNFLRECYDS", 25), srow("S", "KXNFLRECYDS", 40)]  # no receptions market
    out = by_ticker(price(rows))
    n = int(load_params().pricer_v0.prv_07_monte_carlo_draws.value)
    mu, mu_rec = out["R"]["mu"], out["R"]["mu_receptions"]
    assert mu_rec == pytest.approx(4.0)
    rng = generator(TARGET, "0", "P1", "receiving_yards")
    want = CompoundReceivingYards(NegativeBinomial(NB_SIZE), REC_POOL).p_over(
        mu, mu_rec, (25, 40), rng, n
    )
    assert (out["R"]["p_yes"], out["S"]["p_yes"]) == want
    assert out["R"]["n_draws"] == n
    assert out["R"]["seed_key"] == seed_key(TARGET, "0", "P1", "receiving_yards")


def test_all_three_stats_mu_are_computed_for_every_mapped_player() -> None:
    mus = pr.player_projections(_inputs(), MODEL, [("P1", "TMA")])
    assert sorted(s for (_, _, s) in mus) == ["receiving_yards", "receptions", "rushing_yards"]


# ---- fees, edges, action ----


def test_fees_costs_edges_and_roi() -> None:
    r = by_ticker(price([srow("A", x=3, yes_ask=4000, no_ask=6300)]))["A"]
    fy, fn = clv_fee_cc(4000, "KXNFLREC"), clv_fee_cc(6300, "KXNFLREC")
    assert (r["fee_yes_cc"], r["fee_no_cc"]) == (fy, fn)
    assert r["fee_yes_100_total_cc"] == clv_fee_sensitivity_cc(4000, "KXNFLREC")
    assert (r["cost_yes_cc"], r["cost_no_cc"]) == (4000 + fy, 6300 + fn)
    p = r["p_yes"]
    assert r["edge_yes"] == pytest.approx(p - (4000 + fy) / 10000, abs=1e-15)
    assert r["edge_no"] == pytest.approx((1 - p) - (6300 + fn) / 10000, abs=1e-15)
    assert r["roi_yes"] == pytest.approx(r["edge_yes"] / ((4000 + fy) / 10000), abs=1e-15)


def test_a_missing_ask_leaves_that_side_without_edge() -> None:
    r = by_ticker(price([srow("A", yes_ask=None)]))["A"]
    assert r["fee_yes_cc"] is None and r["edge_yes"] is None and r["edge_no"] is not None
    assert "no_ask" in json.loads(r["action_fail"])["yes"]


@pytest.mark.parametrize(
    ("p", "cost_yes", "spread", "action", "fails"),
    [
        (0.5, 4500, 600, "buy_yes", []),  # edge exactly 5c, ROI 11.1%, spread exactly 6c
        (0.5, 4501, 600, None, ["edge"]),
        (0.5, 4500, 601, None, ["spread"]),
        (0.5, 4500, None, None, ["spread"]),
        (0.5625, 5114, 100, None, ["roi"]),  # edge 5.11c, ROI 9.99%
        (0.5625, 5113, 100, "buy_yes", []),  # ROI 10.01%
    ],
)
def test_shd10_action_thresholds(
    p: float, cost_yes: int, spread: int | None, action: str | None, fails: list[str]
) -> None:
    got, fail = pr.would_be_action(p, cost_yes, 9000, spread)
    assert got == action
    assert fail["yes"] == fails


def test_buy_no() -> None:
    got, fail = pr.would_be_action(0.25, 9000, 6500, 200)
    assert got == "buy_no" and fail["no"] == [] and "edge" in fail["yes"]


def test_both_sides_passing_is_not_specified() -> None:
    with pytest.raises(NotImplementedError, match="SHD-10"):
        pr.would_be_action(0.5, 4000, 4000, 100)


def test_unpriced_rows_have_no_action_or_edges() -> None:
    r = price([srow("A", gsis="P3")]).row(0, named=True)
    assert r["action"] is None and r["edge_yes"] is None and r["cost_yes_cc"] is None


# ---- flags ----


def test_questionable_is_priced_and_flagged() -> None:
    inp = _inputs(injuries=_injuries([("P1", "Questionable")]))
    r = price([srow("A")], inputs=inp).row(0, named=True)
    assert r["priced"] and r["availability_flag"] == "questionable"
    assert r["status_seen"] == "Questionable"


def test_after_the_fact_rows_are_out_of_shd17_but_in_clv() -> None:
    rc = {"A": pr.Recheck(True, "P1", "TMA")}
    r = price([srow("A")], mode="after_the_fact", recheck=rc).row(0, named=True)
    assert r["clv_excluded"] is False and r["shd17_excluded"] is True
    assert json.loads(r["shd17_exclusion_reasons"]) == ["after_the_fact"]


def test_a_snapshot_that_is_not_ok_is_out_of_clv() -> None:
    r = price([srow("A")], status="missed_error").row(0, named=True)
    assert r["clv_excluded"] is True
    assert json.loads(r["clv_exclusion_reasons"]) == ["snapshot_status:missed_error"]


def test_the_weather_hook_flags_receiving_rows_only() -> None:
    w = pr.WeatherFlag(
        status="pull", flag=True, reason="gusts", values_json='{"windGust": 45}', nws_pulled_at=None
    )
    rows = [srow("A"), srow("R", "KXNFLRECYDS", 40), srow("U", "KXNFLRSHYDS", 50, "P2")]
    out = by_ticker(price(rows, weather=w))
    for t in ("A", "R"):
        assert out[t]["weather_flag"] is True and out[t]["weather_reason"] == "gusts"
        assert out[t]["clv_excluded"] and out[t]["shd17_excluded"]
        assert "weather_flag" in json.loads(out[t]["clv_exclusion_reasons"])
    assert out["U"]["weather_flag"] is None and not out["U"]["clv_excluded"]


@pytest.mark.parametrize("series", ["KXNFLREC", "KXNFLRECYDS"])
def test_the_weather_flag_is_required_for_receptions_and_receiving_rows(series: str) -> None:
    rows = [srow("A", series, 40), srow("U", "KXNFLRSHYDS", 50, "P2")]
    with pytest.raises(ValueError, match="SHD-18"):
        price(rows, weather=None)


def test_a_rushing_only_snapshot_needs_no_weather_flag() -> None:
    r = price([srow("U", "KXNFLRSHYDS", 50, "P2")], weather=None).row(0, named=True)
    assert r["weather_status"] is None and r["weather_flag"] is None


def test_a_calm_flag_is_logged_on_receiving_rows_and_keeps_them_in_clv() -> None:
    r = price([srow("A")]).row(0, named=True)
    assert r["weather_status"] == "skip_roof" and r["weather_flag"] is False
    assert not r["clv_excluded"]


# ---- price_inputs rows and the model loader ----


def test_price_input_rows() -> None:
    inp = _inputs(ff_not_published=(("TMA", gid(4)),))
    rows = pr.price_input_rows(inp, snapshot_type="T-24h", pricing_mode="live")
    assert len(rows) == len(inp.records)
    r = rows[0]
    assert r["game_id"] == TARGET and r["taken_ts"] == TAKEN and r["dataset"] == "pbp"
    assert r["pulled_at"] < TAKEN and r["pricing_mode"] == "live"


def test_the_selected_families_come_from_the_selection_record() -> None:
    from ge.pricer_v0 import selection

    assert pr.load_selected_families is selection.load_selected_families
