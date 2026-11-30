"""PRV-10 / PRV-11 / SHD-20: the committed selection record and load_selected_families().

SHD-20 (sync 13): "The selected family per stat is recorded in the freeze manifest, taken from
config/params_fitted/pv0/selection.yaml, a committed record of the PRV-10 selection and the
PRV-11 results (receptions negative binomial, receiving yards compound, rushing yards empirical
ratio, as selected on 2026-11-28); that file's sha256 is hashed."
PRV-10: "For each stat, the selected family is the candidate with the lowest log loss summed
over the 2022-2024 walk-forward pairs".

Synthetic evaluation results only (the shape `ge pricer-v0 evaluate` writes)."""

import copy
from pathlib import Path
from typing import Any

import pytest
import yaml

from ge.config import ATTRIBUTION
from ge.pricer_v0 import selection as sel
from ge.pricer_v0.fitting import FAMILIES
from ge.pricer_v0.projection import PRV_STATS

WINNERS = {"receptions": "poisson", "receiving_yards": "hurdle_gamma", "rushing_yards": "compound"}
FIT_SHA = {rel: f"{i:064x}" for i, rel in enumerate(sel.SCORED_FIT_FILES)}


def _results(winners: dict[str, str] = WINNERS) -> dict[str, Any]:
    main = {}
    for stat in PRV_STATS:
        fams = FAMILIES[stat]
        rows = [
            {
                "family": f,
                "n_pairs": 100,
                "log_loss_sum": 50.0 if f == winners[stat] else 60.0 + i,
                "log_loss_mean": 0.5,
            }
            for i, f in enumerate(fams)
        ]
        main[stat] = {
            "counts": {"pairs_total": 120, "pairs_scored": 100},
            "selection": sorted(rows, key=lambda r: r["log_loss_sum"]),
            "per_season": {},
            "winner": winners[stat],
            "prv11": {
                "family": winners[stat],
                "n_pairs": 100,
                "n_player_games": 40,
                "slope": 1.01,
                "slope_se": 0.02,
                "intercept": 0.0,
                "intercept_se": 0.01,
                "citl": 0.001,
                "brier": 0.16,
                "brier_poisson": 0.17,
                "checks": {},
                "passed": True,
                "bins": [],
            },
            "prv11_all": {},
        }
    return {"main": main, "model_version": "0", "wilson_level": 0.95}


def _record(**kw: Any) -> dict[str, Any]:
    args: dict[str, Any] = {
        "code_commit": "c" * 40,
        "fit_sha256": FIT_SHA,
        "selected_on": "2026-11-28",
        "results_sha256": "d" * 64,
    }
    args.update(kw)
    return sel.selection_record(_results(), **args)


def test_the_spec_path() -> None:
    assert sel.SELECTION_REL == "config/params_fitted/pv0/selection.yaml"


def test_scored_fit_files_are_the_walk_forward_windows_and_sidecars() -> None:
    assert (
        tuple(
            f"config/params_fitted/pv0/S{s}{suffix}"
            for s in (2022, 2023, 2024)
            for suffix in (".yaml", "_empirical_ratio.parquet")
        )
        == sel.SCORED_FIT_FILES
    )


def test_record_holds_the_selection_prv11_and_provenance() -> None:
    r = _record()
    assert r["attribution"] == ATTRIBUTION
    assert r["code_commit"] == "c" * 40 and r["fit_files_sha256"] == FIT_SHA
    assert r["selected_on"] == "2026-11-28" and r["model_version"] == "0"
    assert r["results_sha256"] == "d" * 64
    for stat in PRV_STATS:
        s = r["stats"][stat]
        assert s["selected_family"] == WINNERS[stat]
        assert set(s["log_loss_sum"]) == set(FAMILIES[stat])
        assert s["scored_pairs"] == 100
        assert s["prv11"]["passed"] is True and s["prv11"]["citl"] == 0.001
        assert s["prv11"]["family"] == WINNERS[stat]


def test_record_refuses_a_winner_that_is_not_the_lowest_log_loss() -> None:
    res = _results()
    res["main"]["receptions"]["winner"] = "negative_binomial"
    with pytest.raises(ValueError, match="PRV-10"):
        sel.selection_record(
            res, code_commit="c", fit_sha256=FIT_SHA, selected_on="x", results_sha256="d"
        )


def test_record_refuses_missing_fit_hashes() -> None:
    with pytest.raises(ValueError, match="fit"):
        _record(fit_sha256={})


def test_write_then_load_round_trip(tmp_path: Path) -> None:
    p = sel.write_selection(_record(), tmp_path / "selection.yaml")
    assert b"\r\n" not in p.read_bytes()
    assert sel.load_selected_families(p) == WINNERS
    assert sel.read_selection(p) == _record()


def test_written_once(tmp_path: Path) -> None:
    p = sel.write_selection(_record(), tmp_path / "selection.yaml")
    with pytest.raises(FileExistsError):
        sel.write_selection(_record(), p)


def test_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        sel.load_selected_families(tmp_path / "nope.yaml")


@pytest.mark.parametrize(
    "edit",
    [
        lambda d: d["stats"].pop("receptions"),
        lambda d: d["stats"]["receptions"].update(selected_family="negative_binomial"),
        lambda d: d["stats"]["rushing_yards"].update(selected_family="hurdle_gamma"),
        lambda d: d["stats"]["receiving_yards"]["log_loss_sum"].pop("compound"),
        lambda d: d.update(attribution="something else"),
    ],
    ids=["stat_missing", "not_lowest", "not_a_family", "candidate_missing", "attribution"],
)
def test_an_inconsistent_file_is_refused(tmp_path: Path, edit: Any) -> None:
    d = copy.deepcopy(_record())
    edit(d)
    p = tmp_path / "selection.yaml"
    p.write_text(yaml.safe_dump(d, sort_keys=True), encoding="utf-8", newline="\n")
    with pytest.raises(ValueError):
        sel.load_selected_families(p)


def test_cli_writes_the_record_with_the_fit_hashes_at_a_commit(tmp_path: Path) -> None:
    import hashlib
    import json
    import subprocess

    from typer.testing import CliRunner

    from ge.cli import app
    from ge.config import REPO_ROOT

    commit = subprocess.run(
        ["git", "log", "-1", "--format=%H", "--", "config/params_fitted/pv0"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    res_path = tmp_path / "results.json"
    res_path.write_text(json.dumps(_results()), encoding="utf-8", newline="\n")
    out = tmp_path / "selection.yaml"
    args = ["pricer-v0", "selection", "--results", str(res_path), "--out", str(out)]
    args += ["--code-commit", commit, "--selected-on", "2026-11-28"]
    res = CliRunner().invoke(app, args)
    assert res.exit_code == 0, res.output
    d = sel.read_selection(out)
    for rel in sel.SCORED_FIT_FILES:
        want = hashlib.sha256((REPO_ROOT / rel).read_bytes()).hexdigest()
        assert d["fit_files_sha256"][rel] == want
    assert d["code_commit"] == commit
    assert d["results_sha256"] == hashlib.sha256(res_path.read_bytes()).hexdigest()
    assert sel.load_selected_families(out) == WINNERS
