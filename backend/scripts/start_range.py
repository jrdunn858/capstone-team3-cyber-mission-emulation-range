"""Start an OCMER target environment's containers.

Starts every target container of a created (or stopped) range from code,
without running Docker commands by hand (task 1.2.3).

Usage, from the ``backend/`` directory:

    uv run python scripts/start_range.py range-001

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
        description="Start every target container of a created or stopped range.",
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

    print(json.dumps(result, indent=2))
    print(
        "\nVerify with:",
        f"  docker ps --filter label=com.docker.compose.project=ocmer-{args.range_id}",
        sep="\n",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())