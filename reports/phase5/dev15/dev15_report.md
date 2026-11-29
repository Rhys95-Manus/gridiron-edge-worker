# phase5-dev15 report (2024, read-only, from existing outputs)

Generated 2026-11-14 from `data/sim_runs/phase5-dev14/season=2024.parquet` (11/12 19:40) and
`data/sim_runs/phase5-dev15/season=2024.parquet` (11/12 22:57) against actual 2024 nflverse pbp and
schedules. No fit, sim or dev run. Untracked; not for commit.

Code path: definitions copied from the earlier session's scratchpad scripts `dev_compare_sub.py`
(headline + diagnostic counters, actual SE clustered by team-game), `slice_noise_dev6.py` (depth-band
shares, giveaways) and `points_gap_sub.py` (first downs by a play, plays, points-gap decomposition,
run unchanged). Script: `reports/phase5/dev15/dev15_report.py`; raw table: `dev15_counters.md`.

Games: 270 simulated by both runs (dev15 skipped 15 week-1 games, kickoff-era minimum); 540 team-games.

## 1. Counters

Grouped bins (2nd&1-2, 3rd&3-6, 3rd&7+) are sums of the existing bin counters (1, 2, 3, 4-6, 7-10, 11+).
"further than dev14?" = |dev15 − actual| > |dev14 − actual|.

| metric | dev14 | dev15 | actual | dev15 − actual | SE actual | z dev15 | further than dev14? |
|---|---|---|---|---|---|---|---|
| points / team-game | 21.362 | 21.179 | 23.024 | -1.845 | 0.425 | -4.3 | yes |
| first downs by a play (non-scoring) / team-game | 15.810 | 15.409 | 15.650 | -0.241 | 0.166 | -1.5 | yes |
| plays (run/pass) / team-game | 61.544 | 61.451 | 61.324 | +0.127 | 0.354 | +0.4 |  |
| drives / team-game | 11.138 | 11.170 | 10.896 | +0.274 | 0.073 | +3.8 | yes |
| offensive TD / team-game | 2.354 | 2.331 | 2.457 | -0.126 | 0.061 | -2.1 | yes |
| punts / team-game | 4.229 | 4.273 | 3.698 | +0.575 | 0.076 | +7.6 | yes |
| giveaways (INT + fumbles lost) / team-game | 1.180 | 1.174 | 1.204 | -0.030 | 0.050 | -0.6 | yes |
| red-zone trips / team-game | 3.181 | 3.158 | 3.470 | -0.313 | 0.063 | -4.9 | yes |
| red-zone TD rate | 0.592 | 0.590 | 0.569 | +0.020 | 0.012 | +1.7 |  |
| 4th-down go rate, all | 0.172 | 0.182 | 0.206 | -0.023 | 0.007 | -3.2 |  |
| 3rd-down conversion, all | 0.393 | 0.391 | 0.403 | -0.011 | 0.006 | -1.8 | yes |
| 3rd&1: share of 3rd downs | 0.081 | 0.104 | 0.121 | -0.017 | 0.004 | -4.2 |  |
| 3rd&1: conversion | 0.701 | 0.701 | 0.693 | +0.008 | 0.016 | +0.5 |  |
| 3rd&2: share of 3rd downs | 0.084 | 0.082 | 0.086 | -0.004 | 0.003 | -1.3 | yes |
| 3rd&2: conversion | 0.571 | 0.571 | 0.556 | +0.015 | 0.021 | +0.7 | yes |
| 3rd&3-6: share of 3rd downs | 0.348 | 0.340 | 0.333 | +0.007 | 0.006 | +1.2 |  |
| 3rd&3-6: conversion | 0.463 | 0.446 | 0.465 | -0.019 | 0.011 | -1.8 | yes |
| 3rd&7+: share of 3rd downs | 0.488 | 0.475 | 0.460 | +0.015 | 0.007 | +2.2 |  |
| 3rd&7+: conversion | 0.262 | 0.254 | 0.253 | +0.001 | 0.008 | +0.1 |  |
| 3rd&3: share (existing bin) | 0.085 | 0.083 | 0.085 | -0.002 | 0.003 | -0.4 | yes |
| 3rd&3: conversion (existing bin) | 0.522 | 0.506 | 0.493 | +0.013 | 0.021 | +0.6 |  |
| 3rd&4-6: share (existing bin) | 0.263 | 0.257 | 0.248 | +0.008 | 0.005 | +1.5 |  |
| 3rd&4-6: conversion (existing bin) | 0.443 | 0.426 | 0.455 | -0.029 | 0.012 | -2.4 | yes |
| 3rd&7-10: share (existing bin) | 0.306 | 0.298 | 0.273 | +0.025 | 0.005 | +4.8 |  |
| 3rd&7-10: conversion (existing bin) | 0.322 | 0.308 | 0.326 | -0.017 | 0.011 | -1.6 | yes |
| 3rd&11+: share (existing bin) | 0.182 | 0.177 | 0.188 | -0.011 | 0.005 | -2.1 | yes |
| 3rd&11+: conversion (existing bin) | 0.162 | 0.162 | 0.146 | +0.015 | 0.010 | +1.6 | yes |
| 2nd&1-2: conversion | 0.696 | 0.701 | 0.651 | +0.050 | 0.014 | +3.5 | yes |
| 2nd&3: conversion | 0.563 | 0.524 | 0.517 | +0.007 | 0.020 | +0.3 |  |
| 2nd&4-6: conversion | 0.412 | 0.384 | 0.396 | -0.012 | 0.009 | -1.3 |  |
| 2nd&1: share of 2nd downs | 0.045 | 0.055 | 0.056 | -0.001 | 0.002 | -0.4 |  |
| 2nd&1: conversion | 0.743 | 0.743 | 0.698 | +0.045 | 0.020 | +2.3 |  |
| 2nd&2: conversion | 0.649 | 0.649 | 0.599 | +0.050 | 0.020 | +2.5 |  |
| behind: share of pass attempts | 0.169 | 0.168 | 0.181 | -0.013 | 0.003 | -3.9 | yes |
| short: share of pass attempts | 0.513 | 0.513 | 0.495 | +0.018 | 0.004 | +4.0 | yes |
| intermediate: share of pass attempts | 0.212 | 0.212 | 0.208 | +0.004 | 0.004 | +1.2 |  |
| deep: share of pass attempts | 0.107 | 0.107 | 0.116 | -0.009 | 0.003 | -3.3 |  |
| down 1: sack share of plays | 0.026 | 0.026 | 0.024 | +0.002 | 0.001 | +1.7 |  |
| down 2: sack share of plays | 0.033 | 0.032 | 0.038 | -0.005 | 0.002 | -2.7 | yes |

Not reported (no existing counter): sacks per dropback over all downs. The sim stores only 1st/2nd-down
sack counts (`early_n2`, `early_n7`) and total sack yards; the rows above are the existing "sack share of
plays" definitions. A sacks-per-dropback metric would be a new definition.

## 2. Points gap decomposition (points_gap_sub.py, unchanged)

| | dev14 | dev15 | actual |
|---|---|---|---|
| points / team-game | 21.362 | 21.179 | 23.024 |
| offensive TD × 6 | 14.122 | 13.987 | 14.744 |
| FG made × 3 | 4.348 | 4.322 | 5.111 |
| rest (tries, return/def TDs, safeties) | 2.892 | 2.869 | 3.169 |
| drives / team-game | 11.138 | 11.170 | 10.896 |
| points / drive | 1.918 | 1.896 | 2.113 |
| plays (run/pass) / drive | 5.53 | 5.50 | 5.63 |
| drive ends: offensive TD (per drive) | 0.211 | 0.209 | 0.226 |
| drive ends: FG attempt | 0.160 | 0.159 | 0.187 |
| drive ends: punt | 0.380 | 0.383 | 0.339 |
| drive ends: giveaway (drive result) | 0.106 | 0.105 | 0.117 |
| drive ends: turnover on downs | 0.055 | 0.057 | 0.054 |
| drive ends: alive at end of half | 0.089 | 0.088 | 0.074 |
| series / team-game | 28.288 | 27.920 | 28.104 |
| series success (FD or off TD) | 0.689 | 0.683 | 0.700 (0.697 without live-play penalty FDs) |
| series reaching down 3 | 0.448 | 0.461 | 0.446 |
| series reaching down 4 | 0.257 | 0.265 | 0.249 |
| first downs + TDs per drive | 1.751 | 1.708 | 1.805 |

Arithmetic attribution (points = drives × points/drive):

| component | dev14 | dev15 |
|---|---|---|
| gap | -1.662 | -1.845 |
| drives (more drives) | +0.510 | +0.579 |
| points per drive | -2.172 | -2.425 |
|   of which TD rate × (6 + actual rest per TD) | -1.152 | -1.371 |
|   of which FG made rate × 3 | -0.876 | -0.917 |
|   of which rest per TD | -0.143 | -0.136 |

## 3. S-1 spot-short q by season (unweighted, game bootstrap)

`s1_bootstrap.py` / `s1_bootstrap.txt`: existing `sticks_rows` + `fit_sticks` per season, unit weights;
2000 game resamples per season (seed default_rng([20261114, season])), 2.5/97.5 percentiles of raw q.
O and E are both recomputed in each replicate. Replicates where E fell below min_expected (200) raise
in fit_sticks and are dropped for both kinds (0-20 of 2000 per season).

| season | games | run q [95%] | completion q [95%] | replicates raised |
|---|---|---|---|---|
| 2016 | 267 | .498 [.298, .629] | .479 [.362, .570] | 4 |
| 2017 | 267 | .423 [.176, .585] | .433 [.307, .537] | 20 |
| 2018 | 267 | .575 [.394, .688] | .535 [.433, .619] | 5 |
| 2019 | 267 | .492 [.286, .630] | .460 [.344, .549] | 4 |
| 2020 | 269 | .399 [.196, .551] | .171 [.013, .306] | 17 |
| 2021 | 285 | .517 [.325, .645] | .443 [.327, .538] | 0 |
| 2022 | 284 | .586 [.449, .685] | .489 [.391, .568] | 0 |
| 2023 | 285 | .574 [.411, .687] | .505 [.404, .584] | 7 |
| 2024 | 285 | .698 [.588, .772] | .546 [.450, .624] | 0 |

Note: points_gap_sub.py's "giveaway" is a drive result (Turnover + Opp touchdown; actual 1.270 per
team-game); section 1's giveaways are plays with an interception or fumble lost (actual 1.204). Both are
existing definitions; the sim counter is INT + fumbles lost.

Data: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse;
data license not stated by the source
