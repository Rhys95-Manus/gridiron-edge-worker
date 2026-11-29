"""PRJ-02 C0 scorer (decision rows 2026-11-23 Q-C2 and 2026-11-27): corr(variant mean margin,
actual margin) against corr(calibrated PRJ-01a spread, actual margin) on the same games, with a
paired game-bootstrap SE (2,000 resamples, seed 20261127). Synthetic frames only; no real data
and no C0 output is read here."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import polars as pl
import pytest

from ge.config import ATTRIBUTION
from ge.models.sim import c0_score
from ge.models.sim.diagnosis import SINGLE_INPUT, VARIANTS
from ge.store.holdout import HoldoutReadError


def _boom(*a: object, **k: object) -> None:
    raise AssertionError("read before the season check")


def _wide(n: int = 120, seed: int = 7, season: int = 2019) -> pl.DataFrame:
    """One row per game: actual margin, PRJ-01a spread and one mean-margin column per variant."""
    rng = np.random.default_rng(seed)
    actual = rng.normal(0.0, 13.0, n)
    cols: dict[str, object] = {
        "game_id": [f"{season}_{i:03d}_AAA_BBB" for i in range(n)],
        "season": [season] * n,
        "actual_margin": actual,
        "prj01a_spread": 0.35 * actual + rng.normal(0.0, 4.0, n),
    }
    for v in VARIANTS:
        cols[v] = 0.1 * actual + rng.normal(0.0, 2.0, n)
    return pl.DataFrame(cols)


# --- settings recorded before scoring ---------------------------------------------------------


def test_scorer_settings_are_the_approved_values() -> None:
    s = c0_score.scorer_settings()
    assert (s.resamples, s.seed, s.margin) == (2000, 20261127, 0.05)


# --- stop-rule comparison ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("corr_v", "corr_ref", "meets"),
    [(0.30, 0.34, True), (0.295, 0.34, True), (0.285, 0.34, False), (0.40, 0.34, True)],
)
def test_meets_stop_rule_is_point_estimate_within_margin(
    corr_v: float, corr_ref: float, meets: bool
) -> None:
    assert c0_score.meets_stop_rule(corr_v, corr_ref, 0.05) is meets


# --- paired bootstrap -------------------------------------------------------------------------


def _reference_bootstrap(
    x: np.ndarray, ref: np.ndarray, y: np.ndarray, resamples: int, seed: int
) -> np.ndarray:
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(y), size=(resamples, len(y)))
    out = np.empty(resamples)
    for b in range(resamples):
        i = idx[b]
        out[b] = np.corrcoef(x[i], y[i])[0, 1] - np.corrcoef(ref[i], y[i])[0, 1]
    return out


def test_paired_bootstrap_matches_a_plain_loop() -> None:
    w = _wide(n=80)
    y, ref = w["actual_margin"].to_numpy(), w["prj01a_spread"].to_numpy()
    sims = {v: w[v].to_numpy() for v in ("baseline", "no_tilt")}
    got = c0_score.paired_corr_bootstrap(sims, ref, y, resamples=300, seed=11)
    for v, x in sims.items():
        d = _reference_bootstrap(x, ref, y, 300, 11)
        point = np.corrcoef(x, y)[0, 1] - np.corrcoef(ref, y)[0, 1]
        assert got[v].diff == pytest.approx(point, abs=1e-12)
        assert got[v].se == pytest.approx(d.std(ddof=1), abs=1e-12)


def test_paired_bootstrap_is_deterministic_and_seeded() -> None:
    w = _wide()
    y, ref = w["actual_margin"].to_numpy(), w["prj01a_spread"].to_numpy()
    sims = {"baseline": w["baseline"].to_numpy()}
    a = c0_score.paired_corr_bootstrap(sims, ref, y, resamples=200, seed=20261127)
    b = c0_score.paired_corr_bootstrap(sims, ref, y, resamples=200, seed=20261127)
    c = c0_score.paired_corr_bootstrap(sims, ref, y, resamples=200, seed=1)
    assert a == b
    assert a["baseline"].se != c["baseline"].se


def test_paired_bootstrap_of_the_reference_itself_has_zero_se() -> None:
    w = _wide()
    y, ref = w["actual_margin"].to_numpy(), w["prj01a_spread"].to_numpy()
    got = c0_score.paired_corr_bootstrap({"same": ref.copy()}, ref, y, resamples=100, seed=3)
    assert got["same"].diff == 0.0 and got["same"].se == 0.0


# --- game set ---------------------------------------------------------------------------------


def _long(wide: pl.DataFrame, window: str = "S2021") -> pl.DataFrame:
    """The diagnosis chunk shape: one row per game and variant."""
    return pl.concat(
        [
            wide.select(
                "game_id",
                "season",
                pl.lit(v).alias("variant"),
                pl.lit(window).alias("fit_window"),
                pl.col(v).alias("margin_mean"),
                "prj01a_spread",
            )
            for v in VARIANTS
        ]
    )


def _actual(wide: pl.DataFrame) -> pl.DataFrame:
    return wide.select("game_id", "actual_margin")


def test_scored_games_pivots_every_variant_on_the_same_games() -> None:
    w = _wide(n=30)
    got = c0_score.scored_games(_long(w), _actual(w), {2019: w["game_id"].to_list()})
    assert got.height == 30
    assert set(VARIANTS) <= set(got.columns)
    assert got.sort("game_id")["no_tilt"].to_list() == w.sort("game_id")["no_tilt"].to_list()


def test_a_game_with_any_variant_missing_its_margin_is_dropped_from_every_variant() -> None:
    w = _wide(n=30)
    long = _long(w).with_columns(
        pl.when((pl.col("game_id") == w["game_id"][4]) & (pl.col("variant") == "tilt_x2"))
        .then(None)
        .otherwise(pl.col("margin_mean"))
        .alias("margin_mean")
    )
    got = c0_score.scored_games(long, _actual(w), {2019: w["game_id"].to_list()})
    assert got.height == 29 and w["game_id"][4] not in got["game_id"].to_list()


def test_an_incomplete_season_is_refused() -> None:
    w = _wide(n=30)
    long = _long(w).filter(pl.col("game_id") != w["game_id"][0])
    with pytest.raises(ValueError, match="PRJ-02 C0"):
        c0_score.scored_games(long, _actual(w), {2019: w["game_id"].to_list()})


def test_a_missing_variant_row_is_refused() -> None:
    w = _wide(n=30)
    long = _long(w).filter(
        ~((pl.col("game_id") == w["game_id"][0]) & (pl.col("variant") == "no_tilt"))
    )
    with pytest.raises(ValueError, match="PRJ-02 C0"):
        c0_score.scored_games(long, _actual(w), {2019: w["game_id"].to_list()})


def test_another_fit_window_is_refused() -> None:
    w = _wide(n=30)
    with pytest.raises(ValueError, match="PRJ-02 C0"):
        c0_score.scored_games(
            _long(w, window="S2022"), _actual(w), {2019: w["game_id"].to_list()}, window="S2021"
        )


# --- score table and verdict ------------------------------------------------------------------


def _two_seasons() -> pl.DataFrame:
    return pl.concat([_wide(n=60, seed=1, season=2019), _wide(n=60, seed=2, season=2020)])


def test_score_has_pooled_and_per_season_rows_for_every_variant() -> None:
    t = c0_score.score(_two_seasons(), resamples=50, seed=5, margin=0.05)
    assert set(t["scope"].to_list()) == {"pooled", "2019", "2020"}
    for scope in ("pooled", "2019", "2020"):
        assert sorted(t.filter(pl.col("scope") == scope)["variant"].to_list()) == sorted(VARIANTS)
    pooled = t.filter((pl.col("scope") == "pooled") & (pl.col("variant") == "baseline")).row(
        0, named=True
    )
    w = _two_seasons()
    y = w["actual_margin"].to_numpy()
    assert pooled["n"] == 120
    assert pooled["corr_actual"] == pytest.approx(np.corrcoef(w["baseline"].to_numpy(), y)[0, 1])
    assert pooled["corr_ref"] == pytest.approx(np.corrcoef(w["prj01a_spread"].to_numpy(), y)[0, 1])
    assert pooled["diff"] == pytest.approx(pooled["corr_actual"] - pooled["corr_ref"])
    for v, single in zip(t["variant"], t["single_input"], strict=True):
        assert single is (v in SINGLE_INPUT)


def test_verdict_counts_only_single_input_variants_on_the_pooled_seasons() -> None:
    w = _two_seasons().with_columns(
        pl.col("actual_margin").alias("baseline"), pl.col("actual_margin").alias("tilt_only")
    )
    t = c0_score.score(w, resamples=50, seed=5, margin=0.05)
    meets = t.filter(pl.col("scope") == "pooled").select("variant", "meets")
    assert dict(meets.iter_rows())["baseline"] is True
    assert c0_score.cause_candidates(t) == []
    w2 = w.with_columns(pl.col("actual_margin").alias("no_matchup"))
    assert c0_score.cause_candidates(c0_score.score(w2, resamples=50, seed=5, margin=0.05)) == [
        "no_matchup"
    ]


# --- season refusals before any read ----------------------------------------------------------


@pytest.mark.parametrize("season", [2021, 2022, 2024])
def test_loading_a_test_season_is_refused_before_any_read(
    season: int, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(c0_score, "season_games", _boom)
    monkeypatch.setattr(c0_score, "_season_schedule", _boom)
    monkeypatch.setattr(c0_score.pl, "read_parquet", _boom)
    with pytest.raises(ValueError, match="PRJ-02 C0"):
        c0_score.load_inputs(
            (2019, season), model_version="phase5-c0", window="S2021", root=tmp_path
        )


def test_loading_the_holdout_is_refused_before_any_read(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(c0_score, "season_games", _boom)
    monkeypatch.setattr(c0_score, "_season_schedule", _boom)
    monkeypatch.setattr(c0_score.pl, "read_parquet", _boom)
    with pytest.raises(HoldoutReadError):
        c0_score.load_inputs((2025,), model_version="phase5-c0", window="S2021", root=tmp_path)


# --- report -----------------------------------------------------------------------------------


_NO_EXCLUDED = pl.DataFrame(schema={"game_id": pl.Utf8, "season": pl.Int64, "reason": pl.Utf8})


def test_report_carries_attribution_settings_and_disclosure(tmp_path: Path) -> None:
    t = c0_score.score(_two_seasons(), resamples=50, seed=5, margin=0.05)
    out = tmp_path / "c0.md"
    c0_score.write_report(
        t, out, resamples=50, seed=5, margin=0.05, window="S2021", excluded=_NO_EXCLUDED
    )
    text = out.read_text(encoding="utf-8")
    assert ATTRIBUTION in text
    assert "50 resamples" in text and "seed 5" in text
    assert "in-sample" in text
    assert "diagnosis only" in text
    assert "Excluded games: none" in text


# --- excluded games (decision row 2026-11-28: 2019 Raiders excluded and disclosed) ------------

_SKIP = "PRJ-01: no off_pass rating for OAK"


def _with_skip(w: pl.DataFrame, i: int, reason: str = _SKIP) -> pl.DataFrame:
    """Chunk rows where game i was skipped: every variant has the reason and no margin."""
    gid = w["game_id"][i]
    return _long(w).with_columns(
        pl.when(pl.col("game_id") == gid).then(None).otherwise(pl.col("margin_mean"))
        .alias("margin_mean"),
        pl.when(pl.col("game_id") == gid).then(pl.lit(reason)).otherwise(None)
        .alias("skip_reason"),
    )  # fmt: skip


def test_excluded_games_lists_each_skipped_game_once_with_its_reason() -> None:
    w = _wide(n=30)
    ex = c0_score.excluded_games(_with_skip(w, 3), _actual(w))
    assert ex.rows() == [(w["game_id"][3], 2019, _SKIP)]


def test_excluded_games_names_a_missing_margin_result_or_spread() -> None:
    w = _wide(n=30)
    long = _long(w).with_columns(
        pl.when((pl.col("game_id") == w["game_id"][1]) & (pl.col("variant") == "no_tilt"))
        .then(None).otherwise(pl.col("margin_mean")).alias("margin_mean"),
        pl.when(pl.col("game_id") == w["game_id"][2]).then(None)
        .otherwise(pl.col("prj01a_spread")).alias("prj01a_spread"),
    )  # fmt: skip
    actual = _actual(w).filter(pl.col("game_id") != w["game_id"][5])
    ex = dict(c0_score.excluded_games(long, actual).select("game_id", "reason").iter_rows())
    assert ex == {
        w["game_id"][1]: "no simulated margin for no_tilt",
        w["game_id"][2]: "no PRJ-01a spread",
        w["game_id"][5]: "no actual result",
    }


def test_excluded_and_scored_games_partition_the_season() -> None:
    w = _wide(n=30)
    long = _with_skip(w, 7)
    scored = c0_score.scored_games(long, _actual(w), {2019: w["game_id"].to_list()})
    ex = c0_score.excluded_games(long, _actual(w))
    assert set(scored["game_id"]) | set(ex["game_id"]) == set(w["game_id"])
    assert not set(scored["game_id"]) & set(ex["game_id"])


def test_report_lists_excluded_games_with_reasons(tmp_path: Path) -> None:
    w = _wide(n=30)
    ex = c0_score.excluded_games(_with_skip(w, 3), _actual(w))
    t = c0_score.score(_two_seasons(), resamples=50, seed=5, margin=0.05)
    out = tmp_path / "c0.md"
    c0_score.write_report(t, out, resamples=50, seed=5, margin=0.05, window="S2021", excluded=ex)
    text = out.read_text(encoding="utf-8")
    assert "Excluded games: 1" in text
    assert f"| {w['game_id'][3]} | 2019 | {_SKIP} |" in text
    assert "decision row 2026-11-28" in text


# --- rulings 2026-11-29: paired 95% interval, regular season only, levels ----------------------


def test_interval_setting_is_the_approved_value() -> None:
    assert c0_score.scorer_settings().interval == 0.95


def test_paired_bootstrap_interval_is_the_percentiles_of_the_paired_differences() -> None:
    w = _wide(n=80)
    y, ref = w["actual_margin"].to_numpy(), w["prj01a_spread"].to_numpy()
    sims = {v: w[v].to_numpy() for v in ("baseline", "tilt_x2")}
    got = c0_score.paired_corr_bootstrap(sims, ref, y, resamples=300, seed=11, interval=0.95)
    for v, x in sims.items():
        d = _reference_bootstrap(x, ref, y, 300, 11)
        assert got[v].lo == pytest.approx(np.quantile(d, 0.025), abs=1e-12)
        assert got[v].hi == pytest.approx(np.quantile(d, 0.975), abs=1e-12)
        assert got[v].se == pytest.approx(d.std(ddof=1), abs=1e-12)


def test_paired_bootstrap_refuses_an_interval_outside_zero_one() -> None:
    w = _wide(n=30)
    y, ref = w["actual_margin"].to_numpy(), w["prj01a_spread"].to_numpy()
    for bad in (0.0, 1.0, 1.5):
        with pytest.raises(ValueError, match="PRJ-02 C0"):
            c0_score.paired_corr_bootstrap(
                {"baseline": w["baseline"].to_numpy()}, ref, y, resamples=50, seed=1, interval=bad
            )


def test_score_reports_the_interval_from_the_same_resamples() -> None:
    w = _two_seasons()
    t = c0_score.score(w, resamples=60, seed=5, margin=0.05, interval=0.95)
    row = t.filter((pl.col("scope") == "2020") & (pl.col("variant") == "no_tilt")).row(
        0, named=True
    )
    d = w.filter(pl.col("season") == 2020)
    y, ref = d["actual_margin"].to_numpy(), d["prj01a_spread"].to_numpy()
    b = c0_score.paired_corr_bootstrap(
        {"no_tilt": d["no_tilt"].to_numpy()}, ref, y, resamples=60, seed=5, interval=0.95
    )["no_tilt"]
    assert (row["lo"], row["hi"], row["se"]) == (b.lo, b.hi, b.se)


def _game_types(ids_reg: list[str], ids_post: list[str]) -> pl.DataFrame:
    return pl.DataFrame(
        {
            "game_id": ids_reg + ids_post,
            "game_type": ["REG"] * len(ids_reg) + ["WC"] * len(ids_post),
        }
    )


def _flagged(w: pl.DataFrame, post: set[str]) -> pl.DataFrame:
    return _long(w).with_columns(pl.col("game_id").is_in(list(post)).alias("postseason"))


def test_regular_season_only_drops_playoff_rows() -> None:
    w = _wide(n=12)
    ids = w["game_id"].to_list()
    post = set(ids[10:])
    got = c0_score.regular_season_only(_flagged(w, post), _game_types(ids[:10], ids[10:]))
    assert set(got["game_id"]) == set(ids[:10])
    assert got.height == 10 * len(VARIANTS)


def test_regular_season_only_refuses_a_postseason_flag_that_disagrees_with_the_schedule() -> None:
    w = _wide(n=12)
    ids = w["game_id"].to_list()
    with pytest.raises(ValueError, match="PRJ-02 C0"):
        c0_score.regular_season_only(_flagged(w, {ids[11]}), _game_types(ids[:10], ids[10:]))


def test_regular_season_only_refuses_a_game_missing_from_the_schedule() -> None:
    w = _wide(n=12)
    ids = w["game_id"].to_list()
    with pytest.raises(ValueError, match="PRJ-02 C0"):
        c0_score.regular_season_only(_flagged(w, set()), _game_types(ids[:11], []))


def test_levels_are_mean_home_margin_and_total_over_the_scored_games() -> None:
    w = _two_seasons()
    long = pl.concat(
        [
            _long(w.filter(pl.col("season") == s)).with_columns(
                (pl.col("margin_mean") + 40.0).alias("total_mean")
            )
            for s in (2019, 2020)
        ]
    )
    actual = w.select(
        "game_id", "actual_margin", (pl.col("actual_margin") + 41.0).alias("actual_total")
    )
    scored = w["game_id"].to_list()[1:]  # one game dropped from every variant
    t = c0_score.levels(long, actual, scored)
    assert set(t["scope"].to_list()) == {"pooled", "2019", "2020"}
    keep = w.filter(pl.col("game_id").is_in(scored))
    row = t.filter((pl.col("scope") == "pooled") & (pl.col("variant") == "no_matchup")).row(
        0, named=True
    )
    assert row["n"] == len(scored)
    assert row["mean_margin"] == pytest.approx(keep["no_matchup"].mean())
    assert row["mean_total"] == pytest.approx(keep["no_matchup"].mean() + 40.0)
    assert row["actual_mean_margin"] == pytest.approx(keep["actual_margin"].mean())
    assert row["actual_mean_total"] == pytest.approx(keep["actual_margin"].mean() + 41.0)


def test_report_shows_interval_levels_regular_season_and_verdict_scope(tmp_path: Path) -> None:
    w = _two_seasons()
    t = c0_score.score(w, resamples=50, seed=5, margin=0.05, interval=0.95)
    long = _long(w).with_columns((pl.col("margin_mean") + 40.0).alias("total_mean"))
    actual = w.select(
        "game_id", "actual_margin", (pl.col("actual_margin") + 41.0).alias("actual_total")
    )
    lv = c0_score.levels(long, actual, w["game_id"].to_list())
    out = tmp_path / "c0.md"
    c0_score.write_report(
        t, out, resamples=50, seed=5, margin=0.05, window="S2021", excluded=_NO_EXCLUDED,
        interval=0.95, levels=lv,
    )  # fmt: skip
    text = out.read_text(encoding="utf-8")
    assert "95% interval" in text and "percentile" in text
    assert "regular season" in text and "decision row 2026-11-29" in text
    assert "tilt_x2" in text and "mean total" in text and "mean home margin" in text
    assert ATTRIBUTION in text
