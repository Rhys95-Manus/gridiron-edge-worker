"""SHD-20 / PRV-10 / PRV-11: the committed selection record, config/pricer_v0/selection.yaml.

SHD-20 (sync 14): "The selected family per stat is recorded in the freeze manifest, taken from
config/pricer_v0/selection.yaml, a committed record of the PRV-10 selection and the PRV-11
results (receptions negative binomial, receiving yards compound, rushing yards empirical ratio,
as selected on 2026-11-28); that file's sha256 is hashed."

Reads only the committed record and the committed fit files it names (no raw data).
"""

import hashlib

from ge.config import ATTRIBUTION, REPO_ROOT, load_params
from ge.pricer_v0 import selection as sel
from ge.pricer_v0.projection import PRV_STATS

# SHD-20: "(receptions negative binomial, receiving yards compound, rushing yards empirical
# ratio, as selected on 2026-11-28)".
SPEC_FAMILIES = {
    "receptions": "negative_binomial",
    "receiving_yards": "compound",
    "rushing_yards": "empirical_ratio",
}


def _record() -> dict[str, object]:
    return sel.read_selection(REPO_ROOT / sel.SELECTION_REL)


def test_the_record_is_committed_and_reads() -> None:
    d = _record()
    assert d["attribution"] == ATTRIBUTION
    assert d["fit_version"] == "pv0" and d["model_version"] == "0"


def test_the_selected_families_are_the_spec_selection() -> None:
    d = _record()
    assert d["selected_on"] == "2026-11-28"
    assert sel.load_selected_families(REPO_ROOT / sel.SELECTION_REL) == SPEC_FAMILIES


def test_every_stat_passed_prv11_on_its_selected_family() -> None:
    stats = _record()["stats"]
    assert isinstance(stats, dict) and set(stats) == set(PRV_STATS)
    for stat in PRV_STATS:
        p11 = stats[stat]["prv11"]
        assert p11["family"] == stats[stat]["selected_family"]
        assert p11["passed"] is True


def test_the_scored_seasons_are_prv10s_and_never_the_holdout() -> None:
    pv = load_params().pricer_v0
    first = int(pv.prv_10_first_scored_season.value)
    last = int(pv.prv_10_last_scored_season.value)
    seasons = _record()["seasons_scored"]
    assert seasons == list(range(first, last + 1))
    holdout = int(load_params().backtest.bt_01_holdout_season.value)
    assert holdout not in seasons  # type: ignore[operator]


def test_the_recorded_fit_hashes_are_the_committed_fit_files() -> None:
    fits = _record()["fit_files_sha256"]
    assert isinstance(fits, dict) and set(fits) == set(sel.SCORED_FIT_FILES)
    for rel, digest in fits.items():
        assert hashlib.sha256((REPO_ROOT / rel).read_bytes()).hexdigest() == digest, rel


def test_the_record_is_lf_only() -> None:
    assert b"\r" not in (REPO_ROOT / sel.SELECTION_REL).read_bytes()
