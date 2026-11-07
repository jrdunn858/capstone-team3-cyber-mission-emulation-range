"""Kill a run's environment instantly (the kill switch's CLI, story 1.5).

The environment half of the kill switch: force-removes the environment's
containers and network as fast as possible — no stop step, one try per
Docker call — and reports anything left behind through the teardown
check (tasks 1.4.3/1.4.4) instead of failing. Think of
``destroy_range.py`` as a graceful shutdown and this as the instant
delete button. Residue the instant removal leaves behind is then routed
through the normal teardown (task 1.5.4): destroy runs automatically
and removes it, so there is usually nothing to clean up by hand — only
what destroy can't remove is left for the operator.

The HTTP endpoint (``POST /api/runs/{run_id}/kill``, which also records
who killed the run and why) stops the environment through the same
operations, via ``ocmer.services.kill_switch``.

Works on any environment ID, including a run key (task 1.4.2).

Usage, from the ``backend/`` directory:

    uv run python scripts/kill_run.py run-20261106-103000-123456
    uv run python scripts/kill_run.py run-20261106-103000-123456 --reason "operator halted the test"

Exit codes: 0 when the environment is killed — including when resources
were left behind, since they are reported, not hidden; 1 when the kill
itself could not run (bad ID, Docker unreachable).

Remove anything the teardown couldn't with:

    uv run python scripts/destroy_range.py <run_key>
"""

from __future__ import annotations

import argparse
import json
import logging
import sys

from ocmer.services.kill_switch import clean_up_leftovers
from ocmer.services.range_lifecycle import (
    DockerComposeRangeLifecycle,
    RangeError,
    setup_lifecycle_logging,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Kill an environment instantly: force-remove its containers and "
            "network, best-effort, reporting (not failing on) anything left "
            "behind. Residue is then removed by the normal teardown (destroy)."
        ),
    )
    parser.add_argument(
        "range_id",
        help="run key (or range ID) of the environment to kill, e.g. run-20261106-103000-123456",
    )
    parser.add_argument(
        "--reason",
        help="why the run is being killed; recorded in the lifecycle log",
    )
    args = parser.parse_args()

    setup_lifecycle_logging()
    if args.reason:
        logging.getLogger("ocmer.lifecycle").info(
            "range_id=%s op=kill event=requested reason=%s", args.range_id, args.reason
        )
    lifecycle = DockerComposeRangeLifecycle()
    try:
        result = lifecycle.kill(args.range_id)
    except RangeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(result, indent=2))
    if result["leftovers"]["status"] == "leftovers_found":
        # Task 1.5.4: route the residue through the normal teardown.
        cleanup = clean_up_leftovers(args.range_id, result["leftovers"], lifecycle)
        if cleanup.status == "verified":
            print(
                "\nThe normal teardown (destroy) removed the residue: "
                "cleanup verified, no resources left behind."
            )
        else:
            print(
                f"\nThe normal teardown could not remove everything: {cleanup.error}",
                "Remove what's left with:",
                f"  uv run python scripts/destroy_range.py {args.range_id}",
                "(or remove the named containers/network by hand)",
                sep="\n",
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
