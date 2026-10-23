"""Reset an OCMER target environment to its starting state.

Tears down and recreates a range from code, reusing its recorded
configuration (profile and replica count). Choose the end state with
``--create`` (default): targets are recreated but not started, or
``--start``: the recreated targets are also started, leaving the range
running (tasks 1.3.1 and 1.3.5).

Usage, from the ``backend/`` directory:

    uv run python scripts/reset_range.py range-001 --create
    uv run python scripts/reset_range.py range-001 --start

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

    print(json.dumps(result, indent=2))
    if args.start:
        print(
            "\nVerify with:",
            f"  docker ps --filter label=com.docker.compose.project=ocmer-{args.range_id}",
            sep="\n",
        )
    else:
        print(
            "\nVerify with:",
            f"  docker ps -a --filter label=com.docker.compose.project=ocmer-{args.range_id}"
            ' --format "{{.ID}} {{.Names}} {{.Status}}"',
            sep="\n",
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
