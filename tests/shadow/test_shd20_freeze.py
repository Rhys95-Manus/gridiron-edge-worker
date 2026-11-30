"""SHD-20 freeze: the manifest, verify_freeze() and the frozen yard pools.

SHD-20: "Pricer v0 is frozen by a committed manifest, config/shadow_freeze/v0.yaml, written once
by ge shadow freeze. It records sha256 hashes of every ge module the pricing entry point imports,
the pv0 live fit files, config/params_fitted/v4/live.yaml, the frozen yard pools, the params.yaml
groups the pricer reads, config/fees.yaml, config/kalshi_team_codes.yaml and uv.lock; freeze_id
is the sha256 of the manifest body. Pricer v0's live yard pools are stored at freeze in
config/params_fitted/pv0/live_yard_pools.parquet and read only from there; each pool's mean must
equal its fitted mean or the freeze stops. Every pricing call first recomputes every hash; any
mismatch or missing file leaves every market of the snapshot unpriced as freeze_mismatch. The
frozen pricer is shadow_version 0 and model_version 0".

Every file here is synthetic, under tmp_path; the real freeze is session 8D."""

import hashlib
import json
import math
from pathlib import Path

import pytest
import yaml

from ge.config import REPO_ROOT, load_params
from ge.pricer_v0 import selection as sel
from ge.pricer_v0.fitting import WindowFit
from ge.pricer_v0.training import YardsPools
from ge.shadow import freeze as fz
from tests.shadow.test_prv10_selection import WINNERS
from tests.shadow.test_prv10_selection import _record as selection_record


def _write_selection(root: Path) -> None:
    """A synthetic, valid selection record (sync 13: selection.yaml is a frozen file)."""
    sel.write_selection(selection_record(), root / sel.SELECTION_REL)


def _files(root: Path) -> list[str]:
    rels = [*fz.FROZEN_FILES, "src/ge/fake_a.py", "src/ge/fake_b.py"]
    for i, rel in enumerate(rels):
        if rel == sel.SELECTION_REL:
            _write_selection(root)
            continue
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(f"synthetic content {i}\n".encode())
    return rels


def _freeze(root: Path) -> dict[str, object]:
    _files(root)
    m = fz.build_manifest(
        root, modules=("src/ge/fake_a.py", "src/ge/fake_b.py"), params=load_params()
    )
    fz.write_manifest(m, root / fz.FREEZE_REL)
    return m


def test_frozen_files_are_the_spec_list() -> None:
    assert fz.FROZEN_FILES == (
        "config/params_fitted/pv0/live.yaml",
        "config/params_fitted/pv0/live_empirical_ratio.parquet",
        "config/params_fitted/v4/live.yaml",
        "config/params_fitted/pv0/live_yard_pools.parquet",
        "config/fees.yaml",
        "config/kalshi_team_codes.yaml",
        "uv.lock",
        "config/params_fitted/pv0/selection.yaml",
    )
    assert fz.FREEZE_REL == "config/shadow_freeze/v0.yaml"
    assert fz.YARD_POOLS_REL == "config/params_fitted/pv0/live_yard_pools.parquet"


def test_manifest_versions_and_freeze_id(tmp_path: Path) -> None:
    m = _freeze(tmp_path)
    assert m["shadow_version"] == "0" and m["model_version"] == "0"
    body = {k: v for k, v in m.items() if k != "freeze_id"}
    canon = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert m["freeze_id"] == hashlib.sha256(canon.encode("utf-8")).hexdigest()
    on_disk = yaml.safe_load((tmp_path / fz.FREEZE_REL).read_text(encoding="utf-8"))
    assert on_disk == m


def test_manifest_hashes_every_item(tmp_path: Path) -> None:
    m = _freeze(tmp_path)
    for rel in [*fz.FROZEN_FILES, "src/ge/fake_a.py"]:
        digest = hashlib.sha256((tmp_path / rel).read_bytes()).hexdigest()
        assert digest in {**m["files"], **m["modules"]}.values()  # type: ignore[arg-type]
    assert set(m["params_groups"]) == set(fz.FROZEN_PARAM_GROUPS)  # type: ignore[arg-type]


def test_manifest_file_is_lf_only(tmp_path: Path) -> None:
    _freeze(tmp_path)
    assert b"\r" not in (tmp_path / fz.FREEZE_REL).read_bytes()


def test_verify_passes_on_an_untouched_freeze(tmp_path: Path) -> None:
    m = _freeze(tmp_path)
    check = fz.verify_freeze(tmp_path, params=load_params())
    assert check.ok and check.mismatches == () and check.freeze_id == m["freeze_id"]


@pytest.mark.parametrize("rel", [*fz.FROZEN_FILES, "src/ge/fake_a.py"])
def test_one_changed_byte_fails_for_that_file_only(tmp_path: Path, rel: str) -> None:
    _freeze(tmp_path)
    p = tmp_path / rel
    data = bytearray(p.read_bytes())
    data[0] ^= 1
    p.write_bytes(bytes(data))
    check = fz.verify_freeze(tmp_path, params=load_params())
    assert not check.ok
    assert len(check.mismatches) == 1 and rel in check.mismatches[0]


def test_a_missing_file_fails(tmp_path: Path) -> None:
    _freeze(tmp_path)
    (tmp_path / "uv.lock").unlink()
    check = fz.verify_freeze(tmp_path, params=load_params())
    assert not check.ok and check.mismatches == ("uv.lock: missing",)


def test_a_changed_params_group_fails_for_that_group_only(tmp_path: Path) -> None:
    _freeze(tmp_path)
    p = load_params()
    pv = p.pricer_v0
    entry = pv.prv_07_monte_carlo_draws
    changed = p.model_copy(
        update={
            "pricer_v0": pv.model_copy(
                update={"prv_07_monte_carlo_draws": entry.model_copy(update={"value": 9999})}
            )
        }
    )
    check = fz.verify_freeze(tmp_path, params=changed)
    assert not check.ok and len(check.mismatches) == 1 and "pricer_v0" in check.mismatches[0]


def test_a_params_entry_outside_the_frozen_groups_does_not_break_the_freeze(
    tmp_path: Path,
) -> None:
    _freeze(tmp_path)
    p = load_params()
    pl_ = p.player
    name = next(
        n for n, f in type(pl_).model_fields.items() if "PLY-35" not in str(getattr(pl_, n).spec_id)
    )
    entry = getattr(pl_, name)
    changed = p.model_copy(
        update={
            "player": pl_.model_copy(
                update={name: entry.model_copy(update={"value": entry.value + 1})}
            )
        }
    )
    assert fz.verify_freeze(tmp_path, params=changed).ok


def test_an_edited_manifest_body_fails_on_freeze_id(tmp_path: Path) -> None:
    m = _freeze(tmp_path)
    m["entry_point"] = "ge.other"
    (tmp_path / fz.FREEZE_REL).write_text(
        yaml.safe_dump(m, sort_keys=True), encoding="utf-8", newline="\n"
    )
    check = fz.verify_freeze(tmp_path, params=load_params())
    assert not check.ok and any("freeze_id" in x for x in check.mismatches)


def test_a_missing_manifest_fails(tmp_path: Path) -> None:
    check = fz.verify_freeze(tmp_path, params=load_params())
    assert not check.ok and check.freeze_id is None
    assert check.mismatches == (f"{fz.FREEZE_REL}: missing",)


def test_the_manifest_is_written_once(tmp_path: Path) -> None:
    m = _freeze(tmp_path)
    with pytest.raises(fz.FreezeStop, match="written once"):
        fz.write_manifest(m, tmp_path / fz.FREEZE_REL)


def test_entry_point_modules_cover_the_pricer_and_leave_out_capture_jobs() -> None:
    mods = fz.entry_point_modules()
    assert all(m.startswith("src/ge/") and m.endswith(".py") for m in mods)
    assert list(mods) == sorted(mods)
    for need in (
        "src/ge/shadow/pricing.py",
        "src/ge/shadow/pricing_inputs.py",
        "src/ge/shadow/freeze.py",
        "src/ge/pricer_v0/projection.py",
        "src/ge/pricer_v0/distributions.py",
        "src/ge/pricer_v0/availability.py",
        "src/ge/pricer_v0/fitting.py",
        "src/ge/edge/fees.py",
        "src/ge/store/snapshot.py",
        "src/ge/store/known_at.py",
        "src/ge/store/vintage.py",
        "src/ge/metrics/expected.py",
        "src/ge/metrics/context.py",
    ):
        assert need in mods, need
    for capture_only in (
        "src/ge/shadow/tick.py",
        "src/ge/shadow/close.py",
        "src/ge/shadow/settle.py",
    ):
        assert capture_only not in mods, capture_only
    assert all((REPO_ROOT / m).exists() for m in mods)


# ---- frozen yard pools ----


def _fit(rec: dict[str, float], rush: dict[str, float]) -> WindowFit:
    return WindowFit(
        window="live",
        test_season=None,
        seasons=(2021, 2022, 2023, 2024),
        nb_size={},
        carries_size={},
        compound_receiving=rec,
        compound_per_carry_mean=rush,
        hurdle={},
        shifted={},
        empirical={},
        n={},
        missing={},
    )


def _pools(rec: dict[str, tuple[float, ...]], rush: dict[str, tuple[float, ...]]) -> YardsPools:
    return YardsPools(
        window="live",
        seasons=(2021, 2022, 2023, 2024),
        per_reception=rec,
        per_carry=rush,
        dropped_receptions=0,
        dropped_carries=0,
    )


def _mean(v: tuple[float, ...]) -> float:
    return math.fsum(v) / len(v)


def test_yard_pools_round_trip_in_order(tmp_path: Path) -> None:
    rec = {"WR": (12.0, 3.0, 40.0, 7.0), "TE": (5.0, 9.0)}
    rush = {"RB": (4.0, -2.0, 11.0)}
    pools = _pools(rec, rush)
    fit = _fit({g: _mean(v) for g, v in rec.items()}, {g: _mean(v) for g, v in rush.items()})
    path = tmp_path / "pools.parquet"
    left_out = fz.write_yard_pools(pools, fit, path)
    assert left_out == {"per_reception": (), "per_carry": ()}
    back = fz.read_yard_pools(path, fit)
    assert dict(back.per_reception) == rec and dict(back.per_carry) == rush
    assert back.window == "live" and back.seasons == fit.seasons


def test_a_pool_mean_that_differs_from_its_fitted_mean_stops_the_freeze(tmp_path: Path) -> None:
    rec = {"WR": (12.0, 3.0)}
    fit = _fit({"WR": _mean(rec["WR"]) + 1e-12}, {})
    with pytest.raises(fz.FreezeStop, match="WR"):
        fz.write_yard_pools(_pools(rec, {}), fit, tmp_path / "p.parquet")
    assert not (tmp_path / "p.parquet").exists()


def test_a_fitted_mean_with_no_pool_stops_the_freeze(tmp_path: Path) -> None:
    with pytest.raises(fz.FreezeStop, match="RB"):
        fz.write_yard_pools(_pools({}, {}), _fit({}, {"RB": 4.0}), tmp_path / "p.parquet")


def test_a_pool_whose_group_has_no_fitted_mean_is_left_out_and_reported(tmp_path: Path) -> None:
    rec = {"WR": (12.0, 3.0), "QB": (1.0,)}
    fit = _fit({"WR": _mean(rec["WR"])}, {})
    path = tmp_path / "p.parquet"
    assert fz.write_yard_pools(_pools(rec, {}), fit, path) == {
        "per_reception": ("QB",),
        "per_carry": (),
    }
    assert dict(fz.read_yard_pools(path, fit).per_reception) == {"WR": rec["WR"]}


def test_the_pool_file_is_written_once(tmp_path: Path) -> None:
    rec = {"WR": (12.0, 3.0)}
    fit = _fit({"WR": _mean(rec["WR"])}, {})
    path = tmp_path / "p.parquet"
    fz.write_yard_pools(_pools(rec, {}), fit, path)
    with pytest.raises(fz.FreezeStop, match="written once"):
        fz.write_yard_pools(_pools(rec, {}), fit, path)


def test_reading_pools_rechecks_the_fitted_means(tmp_path: Path) -> None:
    rec = {"WR": (12.0, 3.0)}
    path = tmp_path / "p.parquet"
    fz.write_yard_pools(_pools(rec, {}), _fit({"WR": _mean(rec["WR"])}, {}), path)
    with pytest.raises(fz.FreezeStop, match="WR"):
        fz.read_yard_pools(path, _fit({"WR": 1.0}, {}))


# ---- ge shadow freeze ----


def _freeze_root(tmp_path: Path) -> Path:
    """A tmp repo root holding copies of the real frozen config files (not the pools file) and
    one synthetic module."""
    for rel in fz.FROZEN_FILES:
        if rel == fz.YARD_POOLS_REL:
            continue
        if rel == sel.SELECTION_REL:  # not committed yet (session 8C report): synthetic
            _write_selection(tmp_path)
            continue
        dst = tmp_path / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes((REPO_ROOT / rel).read_bytes())
    (tmp_path / "src" / "ge").mkdir(parents=True)
    (tmp_path / "src" / "ge" / "fake.py").write_text("X = 1\n", encoding="utf-8", newline="\n")
    return tmp_path


def test_freeze_pricer_writes_the_pools_then_the_manifest_once(tmp_path: Path) -> None:
    root = _freeze_root(tmp_path)
    rec = {"WR": (12.0, 3.0)}
    fit = _fit({"WR": _mean(rec["WR"])}, {})
    m = fz.freeze_pricer(
        root, fit=fit, pools=_pools(rec, {}), modules=("src/ge/fake.py",), params=load_params()
    )
    assert (root / fz.YARD_POOLS_REL).is_file() and (root / fz.FREEZE_REL).is_file()
    assert fz.verify_freeze(root, params=load_params()) == fz.FreezeCheck(True, m["freeze_id"], ())
    with pytest.raises(fz.FreezeStop, match="written once"):
        fz.freeze_pricer(
            root, fit=fit, pools=_pools(rec, {}), modules=("src/ge/fake.py",), params=load_params()
        )


def test_freeze_pricer_stops_before_writing_when_a_mean_differs(tmp_path: Path) -> None:
    root = _freeze_root(tmp_path)
    with pytest.raises(fz.FreezeStop, match="WR"):
        fz.freeze_pricer(
            root,
            fit=_fit({"WR": 1.0}, {}),
            pools=_pools({"WR": (12.0, 3.0)}, {}),
            modules=("src/ge/fake.py",),
            params=load_params(),
        )
    assert not (root / fz.FREEZE_REL).exists() and not (root / fz.YARD_POOLS_REL).exists()


def test_cli_freeze_check_fails_without_a_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from typer.testing import CliRunner

    from ge.cli import app

    monkeypatch.setattr(fz, "freeze_root", lambda: tmp_path)
    res = CliRunner().invoke(app, ["shadow", "freeze", "--check"])
    assert res.exit_code == 1, res.output
    assert f"{fz.FREEZE_REL}: missing" in res.output and "freeze_mismatch" in res.output


def test_cli_freeze_check_passes_on_a_good_freeze(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from typer.testing import CliRunner

    from ge.cli import app

    m = _freeze(tmp_path)
    monkeypatch.setattr(fz, "freeze_root", lambda: tmp_path)
    res = CliRunner().invoke(app, ["shadow", "freeze", "--check"])
    assert res.exit_code == 0, res.output
    assert f"freeze_id {m['freeze_id']}" in res.output and "OK" in res.output


# ---- sync 13: the selected family per stat ----


def test_manifest_records_the_selected_families(tmp_path: Path) -> None:
    m = _freeze(tmp_path)
    assert m["selected_families"] == WINNERS
    digest = hashlib.sha256((tmp_path / sel.SELECTION_REL).read_bytes()).hexdigest()
    assert m["files"][sel.SELECTION_REL] == digest  # type: ignore[index]


def test_a_changed_selection_file_fails_the_check(tmp_path: Path) -> None:
    _freeze(tmp_path)
    p = tmp_path / sel.SELECTION_REL
    p.write_bytes(p.read_bytes() + b"# edited\n")
    res = fz.verify_freeze(tmp_path, params=load_params())
    assert not res.ok and res.mismatches == (f"{sel.SELECTION_REL}: sha256 differs",)


def test_build_manifest_refuses_an_inconsistent_selection(tmp_path: Path) -> None:
    _files(tmp_path)
    p = tmp_path / sel.SELECTION_REL
    d = yaml.safe_load(p.read_text(encoding="utf-8"))
    d["stats"]["receptions"]["selected_family"] = "negative_binomial"  # not the lowest
    p.write_text(yaml.safe_dump(d), encoding="utf-8", newline="\n")
    with pytest.raises(ValueError, match="PRV-10"):
        fz.build_manifest(tmp_path, modules=("src/ge/fake_a.py",), params=load_params())


def test_freeze_pricer_stops_before_writing_without_a_selection(tmp_path: Path) -> None:
    root = _freeze_root(tmp_path)
    (root / sel.SELECTION_REL).unlink()
    rec = {"WR": (12.0, 3.0)}
    with pytest.raises(fz.FreezeStop, match="selection"):
        fz.freeze_pricer(
            root,
            fit=_fit({"WR": _mean(rec["WR"])}, {}),
            pools=_pools(rec, {}),
            modules=("src/ge/fake.py",),
            params=load_params(),
        )
    assert not (root / fz.FREEZE_REL).exists() and not (root / fz.YARD_POOLS_REL).exists()
