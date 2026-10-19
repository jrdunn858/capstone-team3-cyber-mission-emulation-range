"""Stop an OCMER target environment's containers.

Stops every target container of a running range from code, without running
Docker commands by hand (task 1.2.5). Containers are preserved and the
range can be started again with scripts/start_range.py.

Usage, from the ``backend/`` directory:

    uv run python scripts/stop_range.py range-001

After stopping, verify the containers are preserved (status Exited) with:

    docker ps -a --filter label=com.docker.compose.project=ocmer-range-001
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
        description="Stop a range's target containers while preserving them for restart.",
    )
    parser.add_argument("range_id", help="logical range ID, e.g. range-001")
    args = parser.parse_args()

    setup_lifecycle_logging()
    lifecycle = DockerComposeRangeLifecycle()
    try:
        result = lifecycle.stop(args.range_id)
    except RangeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(result, indent=2))
    print(
        "\nVerify with:",
        f"  docker ps -a --filter label=com.docker.compose.project=ocmer-{args.range_id}",
        "\nStart it again with:",
        f"  uv run python scripts/start_range.py {args.range_id}",
        sep="\n",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())