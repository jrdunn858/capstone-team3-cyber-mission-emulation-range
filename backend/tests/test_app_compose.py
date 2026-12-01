"""The app stack's Compose file, compose.app.yaml (5.6.5)."""

import re
from pathlib import Path

from ocmer.services.range_lifecycle import PROJECT_PREFIX

COMPOSE_APP = Path(__file__).resolve().parents[2] / "compose.app.yaml"


def test_the_app_stack_isnt_named_like_a_runs_environment():
    # The range lifecycle takes every Compose project named <PROJECT_PREFIX>-<id> for a run's
    # environment, so a stack named that way would be listed on the System page as a range.
    name = re.search(r"^name:\s*(\S+)", COMPOSE_APP.read_text(encoding="utf-8"), re.M).group(1)
    assert not name.startswith(f"{PROJECT_PREFIX}-")
