"""Read-only S-1 by season, unweighted: for each season 2016-2024, the existing
ge.fit.sim_fits.sticks_rows + fit_sticks on that season's cached core rows only
(data/fit_work/v5/sim/season=<S>/core.parquet), with every weight equal to 1 (one week_index,
h so large that 0.5^(1/h) == 1.0). config/sim.yaml `sticks` values unchanged, incl. min_expected.
O = plays gaining exactly the distance; E = expected from reference distances; E - O = the
inferred number spotted one short (not observable play by play); q = 1 - O/E."""

import polars as pl

from ge.config import ActiveParams, load_params, use_params
from ge.fit.sim_fits import fit_sticks, sticks_rows
from ge.models.sim.arrays import STICKS_KINDS
from ge.models.sim.settings import load_sim

W = r"C:\gridiron-edge-worker\data\fit_work\v5\sim"
st = load_sim().sticks
print("season | kind | n (togo 3-10) | O on the line | E expected | E - O inferred short | q = 1 - O/E")
for s in range(2016, 2025):
    core = pl.read_parquet(rf"{W}\season={s}\core.parquet")
    assert core["season"].unique().to_list() == [s], s
    with use_params(ActiveParams(load_params(), None)):
        rows = sticks_rows(core.with_columns(pl.lit(0).alias("week_index")))
    try:
        f = fit_sticks(rows, target_index=1, h=1e300, togo_min=st.togo_min.value, togo_max=st.togo_max.value,
                       distance_upper=st.distance_upper.value, min_gap=st.min_gap.value,
                       min_expected=st.min_expected.value)
    except NotImplementedError as exc:
        print(f"{s} | raised: {exc}")
        continue
    for k, name in enumerate(STICKS_KINDS):
        assert abs(f.n_eff[k] - f.n[k]) < 1e-6 * f.n[k]  # unit weights
        print(f"{s} | {name} | {f.n[k]} | {f.observed[k]:.0f} | {f.expected[k]:.1f} | "
              f"{f.expected[k] - f.observed[k]:.1f} | {f.raw[k]:.3f}")
print("Data: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; data license not stated by the source")
