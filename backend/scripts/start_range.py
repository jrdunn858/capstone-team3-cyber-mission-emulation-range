"""Start an OCMER target environment's containers.

Starts every target container of a created (or stopped) range from code,
without running Docker commands by hand (task 1.2.3). After a successful
start, runs a network health check that pings every pair of running
containers to verify they can communicate over the range network (skipped
when the range has fewer than two running containers) and reports it as
a ``network_health`` lifecycle event in ``data/lifecycle.log``.

Usage, from the ``backend/`` directory:

    uv run python scripts/start_range.py range-001

Exit codes: 0 when the range is running and its containers can
communicate (or the check was skipped); 1 when the start fails, the
containers cannot communicate, or the check itself fails to run.

After starting, verify every target container is running with:

    docker ps --filter label=com.docker.compose.project=ocmer-range-001
"""

from __future__ import annotations

import argparse
import json
import sys

from ocmer.services.range_lifecycle import (
    DockerComposeRangeLifecycle,
    RangeError,
    setup_lifecycle_logging,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Start every target container of a created or stopped range, then "
            "check that the containers can communicate with each other."
        ),
    )
    parser.add_argument("range_id", help="logical range ID, e.g. range-001")
    args = parser.parse_args()

    setup_lifecycle_logging()
    lifecycle = DockerComposeRangeLifecycle()
    try:
        result = lifecycle.start(args.range_id)
    except RangeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    # The start itself succeeded; a network health failure does not undo it,
    # but it is reported (and fails the script) so it cannot pass unnoticed.
    try:
        result["network_health"] = lifecycle.check_network_health(args.range_id)
    except RangeError as exc:
        result["network_health"] = {"status": "error", "message": str(exc)}

    print(json.dumps(result, indent=2))
    print(
        "\nVerify with:",
        f"  docker ps --filter label=com.docker.compose.project=ocmer-{args.range_id}",
        sep="\n",
    )
    # Only a passed or skipped check succeeds: "error" means the check couldn't run,
    # so whether the containers can communicate is unknown.
    return 0 if result["network_health"]["status"] in ("passed", "skipped") else 1


if __name__ == "__main__":
    sys.exit(main())