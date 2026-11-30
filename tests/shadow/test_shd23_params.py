"""SHD-23 constants in config/params.yaml (spec sync #12).

SHD-23: "If a tick has used more than half its interval when pricing starts, the remaining games
are priced in the next tick, still live as of their own taken_ts, but no later than kickoff - 10
min". "More than half" is a word, not a tunable number (as "deciles" in PRV-05/06),
so only the 10-minute deadline is a params entry."""

from ge.config import load_params


def test_shd23_live_deadline_is_in_params() -> None:
    sh = load_params().shadow
    assert sh.shd_23_live_deadline_minutes_before_kickoff.spec_id == "SHD-23"
    assert sh.shd_23_live_deadline_minutes_before_kickoff.value == 10
