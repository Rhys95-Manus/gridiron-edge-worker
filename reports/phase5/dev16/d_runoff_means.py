"""Correction D, read-only: weighted mean no-timeout clock runoff inside the last two minutes for the
running-clock categories, per window, before (scratchpad backup) vs after the refit, from the
packed clock table (cum = weighted cumulative share within each category)."""

import sys
from pathlib import Path

import numpy as np

from ge.models.sim.league import CLOCK_CATEGORIES

old_root = Path(sys.argv[1])
nc = len(CLOCK_CATEGORIES)


def mean(z: np.lib.npyio.NpzFile, cat: int) -> float:
    lo, hi = int(z["clock.lo"][cat]), int(z["clock.hi"][cat])
    v, c = z["clock.values"][lo:hi], z["clock.cum"][lo:hi]
    p = np.diff(np.concatenate([[0.0], c]))
    return float((v * p).sum())


print("window | category (inside 2:00) | before s | after s")
for w in ("S2021", "S2022", "S2023", "S2024", "live"):
    a = np.load(old_root / "league" / f"{w}.npz")
    b = np.load(Path(r"C:\gridiron-edge-worker\data\sim_league\v5") / f"{w}.npz")
    for name in ("run_inbounds", "complete_inbounds", "sack"):
        k = CLOCK_CATEGORIES.index(name) + nc
        print(f"{w} | {name} | {mean(a, k):.1f} | {mean(b, k):.1f}")
