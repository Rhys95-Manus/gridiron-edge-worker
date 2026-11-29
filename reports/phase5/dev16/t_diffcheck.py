"""Fix round 2 diff-check, read-only: per window, every league npz array and every fitted params
value, before (scratchpad backup after D) vs after the refit. Expected: the only changes are the
added late-timeout arrays (timeout_clock.*, timeout_cells, timeouts_left); every existing array
and params value identical (params: only the code_commit header may change). Prints the new
tables' headline numbers.
Usage: uv run python reports/phase5/dev16/t_diffcheck.py <backup dir with league/ and params/>"""

import sys
from pathlib import Path

import numpy as np
import yaml

from ge.models.sim.league import RUNNING_CLOCK

ROOT = Path(r"C:\gridiron-edge-worker")
old_root = Path(sys.argv[1])
NEW = ("timeout_clock.", "timeout_cells", "timeouts_left")
nr = len(RUNNING_CLOCK)


def flat(d: dict, prefix: str = "") -> dict:
    out = {}
    for k, v in d.items():
        key = f"{prefix}{k}"
        out.update(flat(v, key + "/")) if isinstance(v, dict) else out.__setitem__(key, v)
    return out


def mean(z, cat: int) -> float:
    lo, hi = int(z["timeout_clock.lo"][cat]), int(z["timeout_clock.hi"][cat])
    v, c = z["timeout_clock.values"][lo:hi], z["timeout_clock.cum"][lo:hi]
    return float((v * np.diff(np.concatenate([[0.0], c]))).sum())


bad = False
for w in ("S2021", "S2022", "S2023", "S2024", "live"):
    a = np.load(old_root / "league" / f"{w}.npz")
    b = np.load(ROOT / "data" / "sim_league" / "v5" / f"{w}.npz")
    added = [k for k in b.files if k not in a.files]
    gone = [k for k in a.files if k not in b.files]
    changed = [k for k in a.files if k in b.files and not np.array_equal(a[k], b[k], equal_nan=True)]
    bad |= bool(gone or changed or any(not k.startswith(NEW) for k in added))
    po = flat(yaml.safe_load((old_root / "params" / f"{w}.yaml").read_text(encoding="utf-8")))
    pn = flat(yaml.safe_load((ROOT / "config" / "params_fitted" / "v5" / f"{w}.yaml").read_text(encoding="utf-8")))
    pchg = [k for k in sorted(set(po) | set(pn)) if po.get(k) != pn.get(k)]
    bad |= any(k != "code_commit" for k in pchg)
    print(f"\n{w}: existing arrays {len(a.files)}, changed {len(changed)}, removed {len(gone)}; added "
          f"{added}; params changed {pchg}")
    tl = b["timeouts_left"]
    print("  T3 mean timeouts left at 2:00 [Q2 off, Q2 def, Q4 off, Q4 def]:",
          [round(float((tl[h, r] * np.arange(tl.shape[-1])).sum()), 3) for h in (0, 1) for r in (0, 1)])
    print("  T1 mean runoff with a timeout inside 2:00:",
          {c: round(mean(b, i + nr), 1) for i, c in enumerate(RUNNING_CLOCK)},
          "sources", b["timeout_clock.source"].tolist(), "n", b["timeout_clock.n"].tolist())
    tc = b["timeout_cells"]
    print("  T2 Q2 offense [seconds bin x trailing/tied/leading]:\n", np.array2string(tc[0, 0], precision=3))
    print("  T2 Q4 offense:\n", np.array2string(tc[1, 0], precision=3))
print("\nRESULT:", "STOP, an existing array or params value changed" if bad else
      "only the late-timeout arrays were added; every existing array and value identical")
