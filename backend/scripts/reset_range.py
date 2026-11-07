"""Reset an OCMER target environment to its starting state.

Tears down and recreates a range from code, reusing its recorded
configuration (profile and replica count). Choose the end state with
``--create`` (default): targets are recreated but not started, or
``--start``: the recreated targets are also started, leaving the range
running (tasks 1.3.1 and 1.3.5). After resetting with ``--start``, a
network health check pings every pair of running containers to verify
they can communicate over the range network (skipped when fewer than
two run) and is reported as a ``network_health`` lifecycle event in
``data/lifecycle.log``.

Usage, from the ``backend/`` directory:

    uv run python scripts/reset_range.py range-001 --create
    uv run python scripts/reset_range.py range-001 --start

Exit codes: 0 when the reset succeeds and (with ``--start``) its
containers can communicate or the check was skipped; 1 when the reset
fails, the containers cannot communicate, or the check itself fails
to run.

After resetting with ``--start``, verify the recreated targets are
running (new container IDs) with:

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
            "Tear down and recreate a range with its original configuration, "
            "optionally starting the recreated targets."
        ),
    )
    parser.add_argument("range_id", help="logical range ID, e.g. range-001")
    state = parser.add_mutually_exclusive_group()
    state.add_argument(
        "--create",
        dest="start",
        action="store_false",
        help="recreate the environment and leave it created, not started (default)",
    )
    state.add_argument(
        "--start",
        dest="start",
        action="store_true",
        help="recreate the environment and start it, leaving it running",
    )
    parser.set_defaults(start=False)
    args = parser.parse_args()

    setup_lifecycle_logging()
    lifecycle = DockerComposeRangeLifecycle()
    try:
        result = lifecycle.reset(args.range_id, start=args.start)
    except RangeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    # The reset itself succeeded; a network health failure does not undo it,
    # but it is reported (and fails the script) so it cannot pass unnoticed.
    # Only meaningful with --start: without it nothing is running to test.
    if args.start:
        try:
            result["network_health"] = lifecycle.check_network_health(args.range_id)
        except RangeError as exc:
            result["network_health"] = {"status": "error", "message": str(exc)}

    exit_code = 0
    print(json.dumps(result, indent=2))
    if args.start:
        print(
            "\nVerify with:",
            f"  docker ps --filter label=com.docker.compose.project=ocmer-{args.range_id}",
            sep="\n",
        )
        # Only a passed or skipped check succeeds: "error" means the check couldn't run,
        # so whether the containers can communicate is unknown.
        if result["network_health"]["status"] not in ("passed", "skipped"):
            exit_code = 1
    else:
        print(
            "\nVerify with:",
            f"  docker ps -a --filter label=com.docker.compose.project=ocmer-{args.range_id}"
            ' --format "{{.ID}} {{.Names}} {{.Status}}"',
            sep="\n",
        )
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
