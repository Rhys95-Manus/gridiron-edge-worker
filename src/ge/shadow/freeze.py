"""SHD-20 freeze: the committed manifest, verify_freeze() and the frozen yard pools.

SHD-20: "Pricer v0 is frozen by a committed manifest, config/shadow_freeze/v0.yaml, written once
by ge shadow freeze. It records sha256 hashes of every ge module the pricing entry point imports,
the pv0 live fit files, config/params_fitted/v4/live.yaml, the frozen yard pools, the params.yaml
groups the pricer reads, config/fees.yaml, config/kalshi_team_codes.yaml and uv.lock; freeze_id
is the sha256 of the manifest body. Pricer v0's live yard pools are stored at freeze in
config/params_fitted/pv0/live_yard_pools.parquet and read only from there; each pool's mean must
equal its fitted mean or the freeze stops. Every pricing call first recomputes every hash; any
mismatch or missing file leaves every market of the snapshot unpriced as freeze_mismatch. The
frozen pricer is shadow_version 0 and model_version 0; any change to a hashed item starts a new
shadow version. The selected family per stat is recorded in the freeze manifest, taken from
config/pricer_v0/selection.yaml, a committed record of the PRV-10 selection and the
PRV-11 results (receptions negative binomial, receiving yards compound, rushing yards empirical
ratio, as selected on 2026-11-28); that file's sha256 is hashed. Until the first prices row is
written, a re-freeze keeps shadow_version 0." (sync 14)

Files are hashed as bytes, from disk (the git HEAD is not trusted: the live folder is a worktree
that could be dirty). Params groups are hashed as canonical JSON of the effective entries the
pricer reads, so a constant outside them does not break the freeze.

Data: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via
nflverse; data license not stated by the source.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import polars as pl
import yaml

from ge.config import REPO_ROOT, Params, load_params
from ge.pricer_v0.fitting import WindowFit
from ge.pricer_v0.selection import SELECTION_REL, load_selected_families
from ge.pricer_v0.training import YardsPools

SPEC_ID = "SHD-20"
SHADOW_VERSION = "0"
MODEL_VERSION = "0"
ENTRY_POINT = "ge.shadow.pricing"
FREEZE_REL = "config/shadow_freeze/v0.yaml"
YARD_POOLS_REL = "config/params_fitted/pv0/live_yard_pools.parquet"
# SHD-20: "the pv0 live fit files, config/params_fitted/v4/live.yaml, the frozen yard pools, ...
# config/fees.yaml, config/kalshi_team_codes.yaml and uv.lock"; sync 13: "that file's
# [selection.yaml's] sha256 is hashed".
FROZEN_FILES = (
    "config/params_fitted/pv0/live.yaml",
    "config/params_fitted/pv0/live_empirical_ratio.parquet",
    "config/params_fitted/v4/live.yaml",
    YARD_POOLS_REL,
    "config/fees.yaml",
    "config/kalshi_team_codes.yaml",
    "uv.lock",
    SELECTION_REL,
)
# SHD-20: "the params.yaml groups the pricer reads": name -> (params group, spec IDs; None = the
# whole group).
FROZEN_PARAM_GROUPS: Mapping[str, tuple[str, frozenset[str] | None]] = {
    "pricer_v0": ("pricer_v0", None),
    "shadow": ("shadow", None),
    "player/PLY-35": ("player", frozenset({"PLY-35"})),
    "backtest/BT-01": ("backtest", frozenset({"BT-01"})),
    "edge/EDG-03,EDG-04": ("edge", frozenset({"EDG-03", "EDG-04"})),
    "environment/MTC-05": ("environment", frozenset({"MTC-05"})),
}
_SPEC_ID = re.compile(r"[A-Z]+[0-9]*-[0-9]+[a-z]?")
_POOL_KINDS = ("per_reception", "per_carry")


class FreezeStop(RuntimeError):
    """SHD-20: the freeze cannot be written (a pool mean differs from its fitted mean, a file
    already exists, ...)."""


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def freeze_id_of(body: Mapping[str, Any]) -> str:
    """SHD-20: "freeze_id is the sha256 of the manifest body" (canonical JSON, keys sorted)."""
    return hashlib.sha256(_canonical(dict(body))).hexdigest()


def entry_point_modules(entry: str = ENTRY_POINT, repo_root: Path = REPO_ROOT) -> tuple[str, ...]:
    """SHD-20: every ge module the pricing entry point imports, as repo-relative posix paths,
    found by importing the entry point in a clean interpreter and reading sys.modules."""
    code = (
        "import importlib, json, sys\n"
        f"importlib.import_module({entry!r})\n"
        "out = sorted({m.__file__ for n, m in list(sys.modules.items())\n"
        "    if (n == 'ge' or n.startswith('ge.')) and getattr(m, '__file__', None)})\n"
        "print(json.dumps(out))\n"
    )
    res = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, cwd=repo_root
    )
    src = (repo_root / "src").resolve()
    out = []
    for f in json.loads(res.stdout.strip().splitlines()[-1]):
        p = Path(f).resolve()
        if src not in p.parents:
            raise FreezeStop(f"{SPEC_ID}: module {p} is outside {src}")
        out.append(p.relative_to(repo_root.resolve()).as_posix())
    return tuple(sorted(out))


def _ids(spec_id: Any) -> set[str]:
    return set(_SPEC_ID.findall(str(spec_id)))


def params_group_digests(params: Params | None = None) -> dict[str, str]:
    """SHD-20: sha256 of the canonical JSON of each frozen params group's effective entries."""
    params = params or load_params()
    out = {}
    for name, (group, ids) in FROZEN_PARAM_GROUPS.items():
        entries = getattr(params, group).model_dump(mode="json")
        keep = {
            k: v
            for k, v in entries.items()
            if ids is None or (isinstance(v, dict) and _ids(v.get("spec_id")) & ids)
        }
        if not keep:
            raise FreezeStop(f"{SPEC_ID}: params group {name} has no entries")
        out[name] = hashlib.sha256(_canonical(keep)).hexdigest()
    return out


def build_manifest(
    repo_root: Path,
    *,
    modules: tuple[str, ...],
    params: Params | None = None,
    files: tuple[str, ...] = FROZEN_FILES,
) -> dict[str, Any]:
    """SHD-20: the manifest body (versions, entry point, per-file sha256 of modules and frozen
    files, params group digests, the selected family per stat read from selection.yaml) plus
    its freeze_id. Every file must exist."""
    missing = [r for r in (*modules, *files) if not (repo_root / r).is_file()]
    if missing:
        raise FreezeStop(f"{SPEC_ID}: missing files: {missing}")
    body: dict[str, Any] = {
        "spec_id": SPEC_ID,
        "shadow_version": SHADOW_VERSION,
        "model_version": MODEL_VERSION,
        "entry_point": ENTRY_POINT,
        "modules": {r: _sha256_file(repo_root / r) for r in sorted(modules)},
        "files": {r: _sha256_file(repo_root / r) for r in files},
        "params_groups": params_group_digests(params),
        "selected_families": load_selected_families(repo_root / SELECTION_REL),
    }
    return {**body, "freeze_id": freeze_id_of(body)}


def write_manifest(manifest: Mapping[str, Any], path: Path) -> Path:
    """SHD-20: write the manifest once (LF only); an existing file is never overwritten."""
    if path.exists():
        raise FreezeStop(f"{SPEC_ID}: {path} exists; the manifest is written once")
    path.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump(dict(manifest), sort_keys=True, allow_unicode=True)
    with path.open("x", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return path


@dataclass(frozen=True)
class FreezeCheck:
    """SHD-20 verdict for one pricing call: ok, the manifest's freeze_id (None when there is no
    readable manifest), and what did not match."""

    ok: bool
    freeze_id: str | None
    mismatches: tuple[str, ...]


def verify_freeze(repo_root: Path = REPO_ROOT, *, params: Params | None = None) -> FreezeCheck:
    """SHD-20: "Every pricing call first recomputes every hash". Recomputes every module and
    file hash from disk, every params group digest, and the freeze_id of the manifest body."""
    path = repo_root / FREEZE_REL
    if not path.is_file():
        return FreezeCheck(False, None, (f"{FREEZE_REL}: missing",))
    try:
        m = yaml.safe_load(path.read_text(encoding="utf-8"))
        body = {k: v for k, v in m.items() if k != "freeze_id"}
        fid = str(m["freeze_id"])
        hashed = {**m["modules"], **m["files"]}
        groups = dict(m["params_groups"])
    except Exception as exc:  # an unreadable manifest is a mismatch, never a crash
        return FreezeCheck(False, None, (f"{FREEZE_REL}: unreadable ({type(exc).__name__})",))
    bad: list[str] = []
    if freeze_id_of(body) != fid:
        bad.append(f"{FREEZE_REL}: freeze_id does not match the manifest body")
    for rel, digest in sorted(hashed.items()):
        f = repo_root / rel
        if not f.is_file():
            bad.append(f"{rel}: missing")
        elif _sha256_file(f) != digest:
            bad.append(f"{rel}: sha256 differs")
    try:
        now = params_group_digests(params)
    except Exception as exc:
        bad.append(f"params: unreadable ({type(exc).__name__})")
        now = {}
    for name in sorted(set(groups) | set(now)):
        if groups.get(name) != now.get(name):
            bad.append(f"params group {name}: sha256 differs")
    return FreezeCheck(not bad, fid, tuple(bad))


# ---- frozen yard pools ----

_POOL_SCHEMA: dict[str, pl.DataType | type[pl.DataType]] = {
    "kind": pl.Utf8,
    "group": pl.Utf8,
    "idx": pl.Int64,
    "value": pl.Float64,
}


def _fitted_means(fit: WindowFit) -> dict[str, Mapping[str, float]]:
    return {"per_reception": fit.compound_receiving, "per_carry": fit.compound_per_carry_mean}


def _check_means(pools: Mapping[str, Mapping[str, tuple[float, ...]]], fit: WindowFit) -> None:
    for kind, means in _fitted_means(fit).items():
        for group, mean in sorted(means.items()):
            pool = pools[kind].get(group)
            if not pool:
                raise FreezeStop(f"{SPEC_ID}: {kind} group {group} is fitted but has no pool")
            got = math.fsum(pool) / len(pool)
            if got != mean:
                raise FreezeStop(
                    f"{SPEC_ID}: {kind} pool mean for {group} is {got!r}, fitted mean {mean!r}"
                )


def write_yard_pools(pools: YardsPools, fit: WindowFit, path: Path) -> dict[str, tuple[str, ...]]:
    """SHD-20: store the live yard pools of every group with a fitted pool mean, in pool order;
    each pool's mean must equal its fitted mean or the freeze stops. Written once. Returns the
    pool groups left out because they have no fitted mean (the compound model never prices
    them)."""
    if path.exists():
        raise FreezeStop(f"{SPEC_ID}: {path} exists; the yard pools are written once")
    by_kind = {"per_reception": pools.per_reception, "per_carry": pools.per_carry}
    means = _fitted_means(fit)
    kept = {k: {g: v for g, v in by_kind[k].items() if g in means[k]} for k in _POOL_KINDS}
    _check_means(kept, fit)
    rows = [
        {"kind": k, "group": g, "idx": i, "value": float(y)}
        for k in _POOL_KINDS
        for g in sorted(kept[k])
        for i, y in enumerate(kept[k][g])
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    pl.DataFrame(rows, schema=_POOL_SCHEMA).write_parquet(path)
    return {k: tuple(sorted(set(by_kind[k]) - set(kept[k]))) for k in _POOL_KINDS}


def read_yard_pools(path: Path, fit: WindowFit) -> YardsPools:
    """SHD-20: the frozen live yard pools, "read only from there", with every fitted mean
    re-checked."""
    df = pl.read_parquet(path).sort("kind", "group", "idx")
    out: dict[str, dict[str, tuple[float, ...]]] = {k: {} for k in _POOL_KINDS}
    for (kind, group), part in df.group_by("kind", "group", maintain_order=True):
        out[str(kind)][str(group)] = tuple(float(v) for v in part["value"].to_list())
    _check_means(out, fit)
    return YardsPools(
        window=fit.window,
        seasons=fit.seasons,
        per_reception=out["per_reception"],
        per_carry=out["per_carry"],
        dropped_receptions=0,
        dropped_carries=0,
    )


# ---- ge shadow freeze ----


def freeze_root() -> Path:
    """The repo root the freeze job and its check read (the live folder's own checkout)."""
    return REPO_ROOT


def live_yard_pools() -> YardsPools:
    """PRV-05/06 live yard pools rebuilt from the latest 2021-2024 pulls (read once, at freeze)."""
    from ge.pricer_v0.training import pricer_window, read_window_frames, yards_pools

    window = pricer_window("live")
    pbp, ff = read_window_frames(window)
    return yards_pools(pbp, ff, window)


def freeze_pricer(
    repo_root: Path,
    *,
    fit: WindowFit | None = None,
    pools: YardsPools | None = None,
    modules: tuple[str, ...] | None = None,
    params: Params | None = None,
) -> dict[str, Any]:
    """SHD-20: `ge shadow freeze`. Writes the frozen yard pools (mean check first), then the
    manifest, once each. Defaults: the committed pv0 live fit, pools rebuilt from data/raw and
    the entry point's modules."""
    from ge.pricer_v0.fitting import read_fit_file

    manifest_path = repo_root / FREEZE_REL
    pools_path = repo_root / YARD_POOLS_REL
    for p in (manifest_path, pools_path):
        if p.exists():
            raise FreezeStop(f"{SPEC_ID}: {p} exists; the freeze is written once")
    try:  # sync 13: the selection record must load before anything is written
        load_selected_families(repo_root / SELECTION_REL)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise FreezeStop(f"{SPEC_ID}: {SELECTION_REL}: {type(exc).__name__}: {exc}") from exc
    fit = fit or read_fit_file("live", repo_root / "config" / "params_fitted" / "pv0")
    pools = pools or live_yard_pools()
    by_kind = {"per_reception": pools.per_reception, "per_carry": pools.per_carry}
    means = _fitted_means(fit)
    _check_means(
        {k: {g: v for g, v in by_kind[k].items() if g in means[k]} for k in _POOL_KINDS}, fit
    )
    modules = modules or entry_point_modules(repo_root=repo_root)
    write_yard_pools(pools, fit, pools_path)
    manifest = build_manifest(repo_root, modules=modules, params=params)
    write_manifest(manifest, manifest_path)
    return manifest
