# Step 3 diagnosis: punts vs FG attempts (dev15, 2024; 2023 for context)

2024: 270 games (dev15 set), 540 team-games. 2023: all 285 games.

## 3b-1. 4th downs per team-game, sim counters (diagnostic field bins <=40, 41-60, >60)

| field bin | sim 4th downs | sim not going | actual 4th downs | actual not going |
|---|---|---|---|---|
| opp 40 in (<=40) | 2.579 | 1.894 | 2.665 | 1.891 |
| 41-60 | 1.866 | 1.443 | 1.680 | 1.256 |
| own side (>60) | 2.955 | 2.712 | 2.643 | 2.404 |

sim punts 4.273, FG att 1.776, sum 6.049; sim FG share of kicks 0.294
actual punts 3.698, FG att 1.852, FG share of kicks 0.334

## 3b-2. 4th downs not going for it, by 10-yard bin: actual vs the sim's FG-vs-punt model on the same states

| bin | 2024 n | 2024 punt | 2024 FG | 2024 replay FG (S2024) | 2023 n | 2023 punt | 2023 FG | 2023 replay FG (S2023) |
|---|---|---|---|---|---|---|---|---|
| 1-10 | 193 | 0.000 | 1.000 | 1.000 | 222 | 0.000 | 1.000 | 1.000 |
| 11-20 | 283 | 0.000 | 1.000 | 1.000 | 302 | 0.000 | 1.000 | 1.000 |
| 21-30 | 268 | 0.000 | 1.000 | 1.000 | 276 | 0.004 | 0.996 | 0.999 |
| 31-40 | 277 | 0.116 | 0.884 | 0.816 | 275 | 0.164 | 0.836 | 0.760 |
| 41-50 | 289 | 0.962 | 0.038 | 0.020 | 315 | 0.975 | 0.025 | 0.014 |
| 51+ (own side) | 1687 | 1.000 | 0.000 | 0.000 | 1999 | 1.000 | 0.000 | 0.000 |

2024 all kicks: actual FG 1000, replay FG 975.8 (n 2997)

2023 all kicks: actual FG 1037, replay FG 1013.2 (n 3389)

## 3c. FG make rate by kick distance

| distance | 2024 n | 2024 made | 2024 replay (S2024 model) | 2023 n | 2023 made | 2023 replay (S2023) |
|---|---|---|---|---|---|---|
| <30 | 233 | 0.970 | 0.972 | 263 | 0.981 | 0.971 |
| 30-39 | 301 | 0.937 | 0.931 | 314 | 0.946 | 0.924 |
| 40-49 | 298 | 0.775 | 0.825 | 290 | 0.786 | 0.812 |
| 50-54 | 178 | 0.736 | 0.692 | 162 | 0.747 | 0.664 |
| 55+ | 88 | 0.568 | 0.557 | 78 | 0.590 | 0.544 |

sim dev15 (existing bins, attempts / team-game and make %):
| distance | sim att/tg | sim make | actual 2024 att/tg | actual 2024 make |
|---|---|---|---|---|
| <30 | 0.336 | 0.966 | 0.431 | 0.970 |
| 30-39 | 0.471 | 0.913 | 0.557 | 0.937 |
| 40-49 | 0.538 | 0.791 | 0.552 | 0.775 |
| 50+ | 0.431 | 0.605 | 0.493 | 0.680 |
| all | 1.776 | 0.811 | 2.033 | 0.838 |

S2024 FG make model: intercept 6.222, slope -0.1040 per yard; kick distance = yardline_100 + offset drawn from the league table (mean offset in 2024 actual 18.11)

## 3d. Where drives end, actual 2024 (the sim stores no drive-end location)

| last-snap bin | share of drives | punt | FG (made or missed) | TD | other |
|---|---|---|---|---|---|
| 1-10 | 0.201 | 0.000 | 0.175 | 0.732 | 0.093 |
| 11-20 | 0.107 | 0.000 | 0.500 | 0.337 | 0.163 |
| 21-30 | 0.085 | 0.000 | 0.601 | 0.192 | 0.207 |
| 31-40 | 0.089 | 0.062 | 0.522 | 0.111 | 0.304 |
| 41-50 | 0.090 | 0.531 | 0.038 | 0.087 | 0.344 |
| 51+ (own side) | 0.428 | 0.680 | 0.000 | 0.030 | 0.290 |
(drives 5773; last snap = last run/pass/punt/FG/no-play/kneel/spike of the drive)

## 3e. 4th-down go rate

Sim counters, diagnostic cells (distance x field):

| cell | sim n/tg | sim go | actual n/tg | actual go |
|---|---|---|---|---|
| 4th&1, opp 40 in (<=40) | 0.301 | 0.816 | 0.361 | 0.872 |
| 4th&1, 41-60 | 0.192 | 0.743 | 0.187 | 0.842 |
| 4th&1, own side (>60) | 0.251 | 0.303 | 0.235 | 0.394 |
| 4th&2-3, opp 40 in (<=40) | 0.501 | 0.425 | 0.522 | 0.489 |
| 4th&2-3, 41-60 | 0.307 | 0.354 | 0.228 | 0.423 |
| 4th&2-3, own side (>60) | 0.414 | 0.100 | 0.300 | 0.130 |
| 4th&4+, opp 40 in (<=40) | 1.777 | 0.128 | 1.781 | 0.114 |
| 4th&4+, 41-60 | 1.366 | 0.125 | 1.265 | 0.135 |
| 4th&4+, own side (>60) | 2.290 | 0.055 | 2.107 | 0.051 |

By 10-yard bin, actual vs the sim's go model on the same states (no team T_GO_OVER):

| bin | 2024 n | 2024 go | 2024 replay (S2024) | 2023 n | 2023 go | 2023 replay (S2023) |
|---|---|---|---|---|---|---|
| 1-10 | 305 | 0.367 | 0.393 | 339 | 0.345 | 0.337 |
| 11-20 | 356 | 0.205 | 0.247 | 376 | 0.197 | 0.256 |
| 21-30 | 361 | 0.258 | 0.264 | 368 | 0.250 | 0.247 |
| 31-40 | 417 | 0.336 | 0.276 | 433 | 0.365 | 0.263 |
| 41-50 | 423 | 0.317 | 0.249 | 457 | 0.311 | 0.209 |
| 51+ (own side) | 1911 | 0.117 | 0.117 | 2249 | 0.111 | 0.113 |

2024 all: actual go 0.206, replay 0.198 (n 3773)

2023 all: actual go 0.197, replay 0.181 (n 4222)

Data: nflverse; charting: FTN Data via nflverse; expected points: ffopportunity (ffverse) via nflverse; data license not stated by the source
