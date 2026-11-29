"""Correction D diff-check, read-only: per window, every league npz array and every fitted params
value, before (scratchpad backup) vs after the refit. Expected: only the clock table (clock.*),
timeout_rate and spike_rate change, and only in S2023, S2024 and live; S2021 and S2022 identical.
Usage: uv run python reports/phase5/dev16/d_diffcheck.py <backup dir with league/ and params/>"""

import sys
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(r"C:\gridiron-edge-worker")
old_root = Path(sys.argv[1])
ALLOWED = ("clock.", "timeout_rate", "spike_rate")


def flat(d: dict, prefix: str = "") -> dict:
    out = {}
    for k, v in d.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            out.update(flat(v, key + "/"))
        else:
            out[key] = v
    return out


bad = False
for w in ("S2021", "S2022", "S2023", "S2024", "live"):
    a, b = np.load(old_root / "league" / f"{w}.npz"), np.load(ROOT / "data" / "sim_league" / "v5" / f"{w}.npz")
    keys = sorted(set(a.files) | set(b.files))
    changed = []
    for k in keys:
        if k not in a.files or k not in b.files:
            changed.append((k, "added" if k in b.files else "removed"))
        elif a[k].shape != b[k].shape:
            changed.append((k, f"shape {a[k].shape} -> {b[k].shape}"))
        elif not np.array_equal(a[k], b[k], equal_nan=True):
            d = np.abs(a[k].astype(float) - b[k].astype(float))
            changed.append((k, f"max |diff| {np.nanmax(d):.6g}, {int((d > 0).sum())} of {d.size} entries"))
    po = flat(yaml.safe_load((old_root / "params" / f"{w}.yaml").read_text(encoding="utf-8")))
    pn = flat(yaml.safe_load((ROOT / "config" / "params_fitted" / "v5" / f"{w}.yaml").read_text(encoding="utf-8")))
    pchg = [k for k in sorted(set(po) | set(pn)) if po.get(k) != pn.get(k)]
    print(f"\n{w}: league arrays {len(keys)}, changed {len(changed)}; params entries {len(pn)}, changed {len(pchg)}")
    for k, msg in changed:
        ok = k.startswith(ALLOWED) and w not in ("S2021", "S2022")
        bad |= not ok
        print(f"  {'ok ' if ok else 'BAD'} array {k}: {msg}")
    for k in pchg:
        print(f"  params {k}: {po.get(k)!r} -> {pn.get(k)!r}")
    if w in ("S2023", "S2024", "live") and "timeout_rate" in b.files:
        print("  timeout_rate before\n", np.array2string(a["timeout_rate"], precision=3),
              "\n  after\n", np.array2string(b["timeout_rate"], precision=3))
        print(f"  spike_rate {float(a['spike_rate']):.4f} -> {float(b['spike_rate']):.4f}")
print("\nRESULT:", "STOP, something outside the timeout arrays (or in S2021/S2022) changed" if bad else "only allowed arrays changed")
