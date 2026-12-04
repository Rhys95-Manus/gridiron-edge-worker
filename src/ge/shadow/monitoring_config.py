"""SHD-24 / SHD-25 monitoring constants from config/shadow_monitoring.yaml.

Kept outside config/params.yaml (Rhys, 2026-12-03, session 9A): params.yaml's model lives in
src/ge/config.py, a frozen module (SHD-20), so new entries there would change freeze_id. The
file uses params.yaml's entry format (spec_id, value, status, verbatim source) and its model
forbids missing and extra keys, as ge.config does."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict

from ge.config import REPO_ROOT

MONITORING_PATH = REPO_ROOT / "config" / "shadow_monitoring.yaml"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class _Entry(_Strict):
    spec_id: str
    status: Literal["initial", "fitted"]
    source: str


class NumEntry(_Entry):
    value: int | float


class WeekdayEntry(_Entry):
    value: Literal["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


class ReportGroup(_Strict):
    shd_24_report_weekday: WeekdayEntry


class HealthGroup(_Strict):
    shd_25_health_et_minute_of_day: NumEntry
    shd_25_lookback_hours: NumEntry
    shd_25_lookahead_hours: NumEntry
    shd_25_min_free_disk_gb: NumEntry


class MonitoringConfig(_Strict):
    report: ReportGroup
    health: HealthGroup


def load_monitoring(path: Path = MONITORING_PATH) -> MonitoringConfig:
    """SHD-24 / SHD-25: the monitoring constants (strict: a missing or extra key stops)."""
    return MonitoringConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
