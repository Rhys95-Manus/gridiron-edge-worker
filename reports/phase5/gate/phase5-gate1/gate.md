# PRJ-02 calibration gate — phase5-gate1

## Gated: league averages within the PRJ-02 tolerances (every season)

| season | metric | sim | actual | sim - actual | tolerance | pass |
|---|---|---|---|---|---|---|
| 2021 | points_per_team_game | 21.6484 | 23.0333 | -1.3850 | 0.7 | FAIL |
| 2021 | plays_per_team_game | 58.1983 | 54.9105 | +3.2877 | 2 | FAIL |
| 2021 | pass_rate | 0.6176 | 0.6138 | +0.0038 | 0.015 | PASS |
| 2021 | yards_per_pass_attempt | 6.9639 | 7.1407 | -0.1769 | 0.2 | PASS |
| 2022 | points_per_team_game | 20.8745 | 22.0158 | -1.1413 | 0.7 | FAIL |
| 2022 | plays_per_team_game | 58.2864 | 55.8345 | +2.4519 | 2 | FAIL |
| 2022 | pass_rate | 0.6077 | 0.6025 | +0.0052 | 0.015 | PASS |
| 2022 | yards_per_pass_attempt | 6.9301 | 7.0404 | -0.1103 | 0.2 | PASS |
| 2023 | points_per_team_game | 20.7023 | 21.9000 | -1.1977 | 0.7 | FAIL |
| 2023 | plays_per_team_game | 58.1417 | 55.5333 | +2.6084 | 2 | FAIL |
| 2023 | pass_rate | 0.6108 | 0.6140 | -0.0032 | 0.015 | PASS |
| 2023 | yards_per_pass_attempt | 6.9290 | 7.0587 | -0.1297 | 0.2 | PASS |
| 2024 | points_per_team_game | 21.2927 | 23.0241 | -1.7314 | 0.7 | FAIL |
| 2024 | plays_per_team_game | 58.5386 | 54.4037 | +4.1349 | 2 | FAIL |
| 2024 | pass_rate | 0.6038 | 0.6043 | -0.0005 | 0.015 | PASS |
| 2024 | yards_per_pass_attempt | 7.0103 | 7.2190 | -0.2086 | 0.2 | FAIL |

**Gate: FAIL** (every season, every metric).

Reported alongside, not gated (ruling D1): plays without the G7 filter

| season | sim | actual | sim - actual |
|---|---|---|---|
| 2021 | 61.4050 | 62.4702 | -1.0652 |
| 2022 | 61.4446 | 62.1549 | -0.7103 |
| 2023 | 61.2557 | 62.2351 | -0.9794 |
| 2024 | 61.3304 | 61.3241 | +0.0063 |

## Games

| season | games | simulated | skipped |
|---|---|---|---|
| 2021 | 285 | 285 | 0 |
| 2022 | 284 | 284 | 0 |
| 2023 | 285 | 285 | 0 |
| 2024 | 285 | 270 | 15 |

2024 skipped games (actuals for those games, not gated):
- points_per_team_game: 22.733
- plays_per_team_game: 54.167
- pass_rate: 0.601
- yards_per_pass_attempt: 6.628
- plays_per_team_game_no_g7: 59.567
- reason: PRJ-02 kickoff era: 0 kickoffs (not late) under the game's kickoff rules before the game; 
- reason: PRJ-02 kickoff era: 23 kickoffs (not late) under the game's kickoff rules before the game;

## Reported: SD of margins

Actual home-margin SD 2016-2024 (schedules, played games): 14.161

| season | sim SD (all runs) | actual SD (season) |
|---|---|---|
| 2021 | 13.652 | 15.284 |
| 2022 | 13.580 | 12.398 |
| 2023 | 13.502 | 14.379 |
| 2024 | 12.821 | 14.442 |

## Reported: sim mean margin and total vs results (Phase 4 calibration)

| season | model | target | n | slope | 95% interval | intercept | intercept SE |
|---|---|---|---|---|---|---|---|
| 2021 | spread | closing_line | 285 | 0.997 | [0.754, 1.241] | +1.550 | 0.372 |
| 2021 | spread | actual | 285 | 0.475 | [-0.120, 1.071] | +1.806 | 0.908 |
| 2021 | total | closing_line | 285 | 0.651 | [0.492, 0.810] | +18.350 | 3.520 |
| 2021 | total | actual | 285 | 0.673 | [0.082, 1.265] | +16.911 | 13.095 |
| 2022 | spread | closing_line | 284 | 0.612 | [0.400, 0.823] | +1.735 | 0.331 |
| 2022 | spread | actual | 284 | 0.810 | [0.346, 1.273] | +2.001 | 0.724 |
| 2022 | total | closing_line | 284 | 0.528 | [0.352, 0.704] | +22.164 | 3.759 |
| 2022 | total | actual | 284 | 1.057 | [0.455, 1.659] | -0.096 | 12.855 |
| 2023 | spread | closing_line | 285 | 0.865 | [0.655, 1.076] | +1.551 | 0.309 |
| 2023 | spread | actual | 285 | 0.477 | [-0.104, 1.059] | +2.791 | 0.855 |
| 2023 | total | closing_line | 285 | 0.790 | [0.588, 0.993] | +10.410 | 4.284 |
| 2023 | total | actual | 285 | 1.227 | [0.559, 1.896] | -7.024 | 14.151 |
| 2024 | spread | closing_line | 270 | 1.890 | [1.575, 2.206] | +1.392 | 0.280 |
| 2024 | spread | actual | 270 | 2.367 | [1.411, 3.323] | +2.080 | 0.849 |
| 2024 | total | closing_line | 270 | 0.929 | [0.713, 1.145] | +4.904 | 4.697 |
| 2024 | total | actual | 270 | 0.845 | [0.060, 1.630] | +10.054 | 17.078 |

Mean sim margin - actual margin (home bias), regular season, non-neutral:

| season | n | mean | SE | 95% interval |
|---|---|---|---|---|
| 2021 | 269 | -1.273 | 0.933 | [-3.101, +0.555] |
| 2022 | 265 | -2.045 | 0.744 | [-3.504, -0.586] |
| 2023 | 267 | -2.433 | 0.888 | [-4.172, -0.693] |
| 2024 | 253 | -1.612 | 0.890 | [-3.356, +0.132] |

## Reported: pace check (Phase 4 definition; total_diff = sim total - line)

| bin | n | pace min | pace max | sim - line | sim - actual |
|---|---|---|---|---|---|
| 0 | 216 | 98.4 | 107.4 | -1.318 | -1.767 |
| 1 | 215 | 107.5 | 109.5 | -1.782 | -2.256 |
| 2 | 215 | 109.5 | 111.4 | -1.962 | -2.385 |
| 3 | 215 | 111.4 | 114.2 | -2.365 | -2.530 |
| 4 | 215 | 114.2 | 125.8 | -2.801 | -3.833 |

| season | n | total slope per play | 95% interval | spread slope (control) |
|---|---|---|---|---|
| 2021 | 270 | -0.2579 | [-0.3400, -0.1758] | -0.0173 |
| 2022 | 268 | -0.1321 | [-0.2398, -0.0244] | +0.0852 |
| 2023 | 269 | +0.0096 | [-0.1127, +0.1318] | +0.1034 |
| 2024 | 269 | -0.1587 | [-0.2944, -0.0231] | +0.0185 |

## Reported: xpass / cp agreement with nflverse (training plays, window)

| season | model | corr | MAE | n |
|---|---|---|---|---|
| 2021 | xpass | 0.864 | 0.0849 | 180299 |
| 2021 | cp | 0.875 | 0.0577 | 90807 |
| 2021 | wp | 0.977 | 0.0490 | 199462 |
| 2022 | xpass | 0.863 | 0.0849 | 218445 |
| 2022 | cp | 0.877 | 0.0573 | 109772 |
| 2022 | wp | 0.977 | 0.0490 | 241362 |
| 2023 | xpass | 0.864 | 0.0846 | 256136 |
| 2023 | cp | 0.878 | 0.0569 | 127966 |
| 2023 | wp | 0.976 | 0.0492 | 282966 |
| 2024 | xpass | 0.865 | 0.0843 | 294071 |
| 2024 | cp | 0.880 | 0.0565 | 146339 |
| 2024 | wp | 0.976 | 0.0492 | 324891 |

## Reported: ERA5 vs schedules temp and wind

season,games,wind_games,wind_corr,wind_mean_diff_kmh,wind_sd_diff_kmh,temp_games,temp_corr,temp_fit_intercept,temp_fit_slope
2021,202,191,0.6073310599306284,-2.250262408376964,7.526700080730871,191,0.9735148714959492,33.33998783699435,1.7050003906211972
2022,198,107,0.6260587912782188,-1.9079768224299078,6.89866905313016,107,0.9517469052175779,32.438721924237115,1.7974391071762756
2023,199,158,0.5205252850018481,-1.6908185316455706,7.024780468804618,158,0.9783626902648563,33.282046444403406,1.759362364747945
2024,187,182,0.6763056685982946,-1.0839111648351656,5.037638863999937,182,0.9752283610159704,33.88015307662962,1.688133293086583


## Reported: timing

| season | runs per game | sim s/game mean | max | build s/game mean |
|---|---|---|---|---|
| 2021 | 20000 | 0.97 | 1.19 | 12.8 |
| 2022 | 20000 | 0.99 | 1.24 | 13.6 |
| 2023 | 20000 | 1.08 | 1.57 | 13.4 |
| 2024 | 20000 | 1.05 | 1.30 | 13.3 |

Data: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; data license not stated by the source
Weather: Open-Meteo.com (ERA5 reanalysis), CC BY 4.0
