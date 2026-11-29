# PRJ-02 C0 diagnosis score (diagnosis only; not a gate result)

Fit window S2021. Training seasons simulated with a test-season window: in-sample,
disclosed (decision row 2026-11-23, Q2). Stop-rule test (Q-C2): corr(variant mean
margin, actual margin) is at least corr(calibrated PRJ-01a spread, actual margin) minus
0.05 on the same games, judged on point estimates.
Verdict scope (decision row 2026-11-29): pooled 2019+2020 regular-season games, the
single-input variants plus tilt_x2 (one mechanism); tilt_only and baseline_seed2 are
reported, not used for the verdict. Playoff games are excluded (regular season only).
Paired game bootstrap: 2000 resamples, seed 20261127 (decision row 2026-11-27),
unstratified, one index matrix per scope shared by every variant and PRJ-01a.
diff = corr actual - corr ref; 95% interval = percentile interval of the paired
resampled differences.

| scope | variant | verdict | n | SD margin | corr PRJ-01a | corr actual | corr ref | diff | SE | 95% interval | meets |
|---|---|---|---|---|---|---|---|---|---|---|---|
| pooled | baseline | no | 496 | 3.112 | 0.322 | 0.141 | 0.417 | -0.275 | 0.048 | [-0.377, -0.186] | no |
| pooled | no_tilt | yes | 496 | 2.985 | 0.153 | 0.072 | 0.417 | -0.345 | 0.053 | [-0.456, -0.244] | no |
| pooled | no_matchup | yes | 496 | 3.088 | 0.284 | 0.123 | 0.417 | -0.294 | 0.048 | [-0.395, -0.203] | no |
| pooled | no_environment | yes | 496 | 3.102 | 0.327 | 0.143 | 0.417 | -0.274 | 0.048 | [-0.375, -0.185] | no |
| pooled | no_player_dev | yes | 496 | 2.949 | 0.232 | 0.103 | 0.417 | -0.314 | 0.050 | [-0.418, -0.218] | no |
| pooled | no_qd_availability | yes | 496 | 3.106 | 0.325 | 0.144 | 0.417 | -0.273 | 0.048 | [-0.374, -0.184] | no |
| pooled | style_neutral | yes | 496 | 3.098 | 0.324 | 0.145 | 0.417 | -0.272 | 0.048 | [-0.372, -0.182] | no |
| pooled | tilt_only | no | 496 | 2.917 | 0.193 | 0.084 | 0.417 | -0.333 | 0.050 | [-0.436, -0.234] | no |
| pooled | tilt_x2 | yes | 496 | 3.347 | 0.473 | 0.209 | 0.417 | -0.208 | 0.043 | [-0.300, -0.128] | no |
| pooled | baseline_seed2 | no | 496 | 3.111 | 0.324 | 0.142 | 0.417 | -0.275 | 0.048 | [-0.376, -0.185] | no |
| 2019 | baseline | no | 240 | 3.214 | 0.342 | 0.167 | 0.424 | -0.257 | 0.062 | [-0.374, -0.127] | no |
| 2019 | no_tilt | yes | 240 | 3.063 | 0.167 | 0.092 | 0.424 | -0.332 | 0.070 | [-0.463, -0.186] | no |
| 2019 | no_matchup | yes | 240 | 3.191 | 0.306 | 0.149 | 0.424 | -0.275 | 0.063 | [-0.391, -0.144] | no |
| 2019 | no_environment | yes | 240 | 3.184 | 0.346 | 0.167 | 0.424 | -0.257 | 0.062 | [-0.373, -0.126] | no |
| 2019 | no_player_dev | yes | 240 | 3.067 | 0.261 | 0.136 | 0.424 | -0.288 | 0.066 | [-0.411, -0.151] | no |
| 2019 | no_qd_availability | yes | 240 | 3.204 | 0.350 | 0.172 | 0.424 | -0.252 | 0.062 | [-0.369, -0.122] | no |
| 2019 | style_neutral | yes | 240 | 3.195 | 0.344 | 0.173 | 0.424 | -0.251 | 0.062 | [-0.368, -0.119] | no |
| 2019 | tilt_only | no | 240 | 3.024 | 0.234 | 0.122 | 0.424 | -0.301 | 0.066 | [-0.425, -0.160] | no |
| 2019 | tilt_x2 | yes | 240 | 3.474 | 0.495 | 0.239 | 0.424 | -0.185 | 0.055 | [-0.288, -0.070] | no |
| 2019 | baseline_seed2 | no | 240 | 3.200 | 0.346 | 0.168 | 0.424 | -0.255 | 0.062 | [-0.373, -0.125] | no |
| 2020 | baseline | no | 256 | 3.007 | 0.300 | 0.114 | 0.409 | -0.296 | 0.072 | [-0.439, -0.163] | no |
| 2020 | no_tilt | yes | 256 | 2.903 | 0.138 | 0.050 | 0.409 | -0.359 | 0.078 | [-0.515, -0.211] | no |
| 2020 | no_matchup | yes | 256 | 2.981 | 0.261 | 0.094 | 0.409 | -0.316 | 0.072 | [-0.458, -0.180] | no |
| 2020 | no_environment | yes | 256 | 3.015 | 0.306 | 0.116 | 0.409 | -0.293 | 0.071 | [-0.434, -0.161] | no |
| 2020 | no_player_dev | yes | 256 | 2.830 | 0.200 | 0.068 | 0.409 | -0.341 | 0.075 | [-0.492, -0.197] | no |
| 2020 | no_qd_availability | yes | 256 | 3.003 | 0.297 | 0.114 | 0.409 | -0.295 | 0.072 | [-0.441, -0.159] | no |
| 2020 | style_neutral | yes | 256 | 2.998 | 0.302 | 0.115 | 0.409 | -0.294 | 0.071 | [-0.434, -0.162] | no |
| 2020 | tilt_only | no | 256 | 2.809 | 0.148 | 0.042 | 0.409 | -0.367 | 0.076 | [-0.517, -0.220] | no |
| 2020 | tilt_x2 | yes | 256 | 3.218 | 0.448 | 0.176 | 0.409 | -0.233 | 0.064 | [-0.360, -0.113] | no |
| 2020 | baseline_seed2 | no | 256 | 3.018 | 0.301 | 0.113 | 0.409 | -0.296 | 0.071 | [-0.438, -0.163] | no |

Cause candidates (pooled regular season, single-input or tilt_x2, meets): none

Levels on the scored games: mean home margin and mean total (points per game,
both teams), simulated per variant and actual on the same games.

| scope | variant | n | mean home margin | actual mean home margin | mean total | actual mean total |
|---|---|---|---|---|---|---|
| pooled | baseline | 496 | -0.08 | -0.19 | 43.68 | 47.66 |
| pooled | no_tilt | 496 | -0.08 | -0.19 | 43.68 | 47.66 |
| pooled | no_matchup | 496 | -0.10 | -0.19 | 43.68 | 47.66 |
| pooled | no_environment | 496 | -0.08 | -0.19 | 43.87 | 47.66 |
| pooled | no_player_dev | 496 | -0.09 | -0.19 | 43.65 | 47.66 |
| pooled | no_qd_availability | 496 | -0.10 | -0.19 | 43.75 | 47.66 |
| pooled | style_neutral | 496 | -0.09 | -0.19 | 43.68 | 47.66 |
| pooled | tilt_only | 496 | -0.10 | -0.19 | 43.87 | 47.66 |
| pooled | tilt_x2 | 496 | -0.08 | -0.19 | 43.70 | 47.66 |
| pooled | baseline_seed2 | 496 | -0.09 | -0.19 | 43.70 | 47.66 |
| 2019 | baseline | 240 | -0.24 | -0.46 | 43.62 | 45.62 |
| 2019 | no_tilt | 240 | -0.23 | -0.46 | 43.63 | 45.62 |
| 2019 | no_matchup | 240 | -0.25 | -0.46 | 43.63 | 45.62 |
| 2019 | no_environment | 240 | -0.23 | -0.46 | 43.80 | 45.62 |
| 2019 | no_player_dev | 240 | -0.20 | -0.46 | 43.61 | 45.62 |
| 2019 | no_qd_availability | 240 | -0.25 | -0.46 | 43.71 | 45.62 |
| 2019 | style_neutral | 240 | -0.23 | -0.46 | 43.63 | 45.62 |
| 2019 | tilt_only | 240 | -0.23 | -0.46 | 43.86 | 45.62 |
| 2019 | tilt_x2 | 240 | -0.23 | -0.46 | 43.62 | 45.62 |
| 2019 | baseline_seed2 | 240 | -0.24 | -0.46 | 43.64 | 45.62 |
| 2020 | baseline | 256 | +0.06 | +0.05 | 43.75 | 49.58 |
| 2020 | no_tilt | 256 | +0.05 | +0.05 | 43.73 | 49.58 |
| 2020 | no_matchup | 256 | +0.05 | +0.05 | 43.72 | 49.58 |
| 2020 | no_environment | 256 | +0.06 | +0.05 | 43.93 | 49.58 |
| 2020 | no_player_dev | 256 | +0.02 | +0.05 | 43.69 | 49.58 |
| 2020 | no_qd_availability | 256 | +0.05 | +0.05 | 43.79 | 49.58 |
| 2020 | style_neutral | 256 | +0.05 | +0.05 | 43.73 | 49.58 |
| 2020 | tilt_only | 256 | +0.02 | +0.05 | 43.88 | 49.58 |
| 2020 | tilt_x2 | 256 | +0.06 | +0.05 | 43.77 | 49.58 |
| 2020 | baseline_seed2 | 256 | +0.05 | +0.05 | 43.76 | 49.58 |

Excluded games: 16, dropped from every variant
(decision row 2026-11-28: the 2019 schedule names the Raiders OAK, play-by-play and
the ratings name them LV, so their games are skipped rather than built with
mismatched inputs).

| game | season | reason |
|---|---|---|
| 2019_01_DEN_OAK | 2019 | PRJ-01: no off_pass rating for OAK |
| 2019_02_KC_OAK | 2019 | PRJ-01: no off_pass rating for OAK |
| 2019_03_OAK_MIN | 2019 | PRJ-01: no def_pass rating for OAK |
| 2019_04_OAK_IND | 2019 | PRJ-01: no def_pass rating for OAK |
| 2019_05_CHI_OAK | 2019 | PRJ-01: no off_pass rating for OAK |
| 2019_07_OAK_GB | 2019 | PRJ-01: no def_pass rating for OAK |
| 2019_08_OAK_HOU | 2019 | PRJ-01: no def_pass rating for OAK |
| 2019_09_DET_OAK | 2019 | PRJ-01: no off_pass rating for OAK |
| 2019_10_LAC_OAK | 2019 | PRJ-01: no off_pass rating for OAK |
| 2019_11_CIN_OAK | 2019 | PRJ-01: no off_pass rating for OAK |
| 2019_12_OAK_NYJ | 2019 | PRJ-01: no def_pass rating for OAK |
| 2019_13_OAK_KC | 2019 | PRJ-01: no def_pass rating for OAK |
| 2019_14_TEN_OAK | 2019 | PRJ-01: no off_pass rating for OAK |
| 2019_15_JAX_OAK | 2019 | PRJ-01: no off_pass rating for OAK |
| 2019_16_OAK_LAC | 2019 | PRJ-01: no def_pass rating for OAK |
| 2019_17_OAK_DEN | 2019 | PRJ-01: no def_pass rating for OAK |

Data: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; data license not stated by the source
