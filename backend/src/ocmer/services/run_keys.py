"""Run keys: the IDs that tie a test run to its environment (task 1.4.2).

A run's environment is a range provisioned with ``range_id = run_key``
(the convention documented in
``Documentation/1.4-Post-Teardown-Check.md``), so every Docker resource
the run owns is named and labeled with the run key: project label
``ocmer-<run_key>``, containers ``ocmer-<run_key>-linux-target-<n>``,
network ``ocmer-<run_key>-network``. Enumerating or tearing down a
run's resources is a single project-label query scoped to the key.

``new_run_key()`` produces the same format ``ocmer.db.runs.create_run``
assigns (``run-YYYYMMDD-HHMMSS-<microseconds>``); keys in that format
satisfy the lifecycle's range_id rules unchanged. This module is the
shared seam for generating run keys outside the database, e.g. the
``scripts/create_run_environment.py`` operator CLI.
"""

from __future__ import annotations

from datetime import datetime, timezone

RUN_KEY_PREFIX = "run-"


def new_run_key(now: datetime | None = None) -> str:
    """Return a new unique run key: run-YYYYMMDD-HHMMSS-<microseconds>.

    The timestamp (UTC, to microsecond precision) makes each key unique
    without a counter to reset — the same scheme ``create_run`` uses.
    ``now`` can be injected for deterministic tests.
    """
    moment = now or datetime.now(timezone.utc)
    return f"{RUN_KEY_PREFIX}{moment:%Y%m%d-%H%M%S-%f}"


def is_valid_run_key(key: object) -> bool:
    """True when ``key`` can name a run's environment.

    A run key must carry the ``run-`` prefix (so run environments stay
    distinguishable from manually created ranges); the character rules
    it must also satisfy as a range_id are enforced by the lifecycle
    (``InvalidRangeError``), not duplicated here.
    """
    return isinstance(key, str) and key.startswith(RUN_KEY_PREFIX)
