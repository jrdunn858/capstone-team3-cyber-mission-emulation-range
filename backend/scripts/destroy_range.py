"""Destroy an OCMER target environment.

Force-removes every target container of a range and its network, from code,
without running Docker commands by hand (task 1.2.5). This is irreversible:
unlike stopping, a destroyed range cannot be started again and must be
recreated with scripts/create_range.py.

Usage, from the ``backend/`` directory:

    uv run python scripts/destroy_range.py range-001

After destruction, verify the range's resources are gone with:

    docker ps -a --filter label=com.docker.compose.project=ocmer-range-001
    docker network ls --filter name=ocmer-range-001-network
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
        description="Destroy a range: remove its containers and network.",
    )
    parser.add_argument("range_id", help="logical range ID, e.g. range-001")
    args = parser.parse_args()

    setup_lifecycle_logging()
    lifecycle = DockerComposeRangeLifecycle()
    try:
        result = lifecycle.destroy(args.range_id)
    except RangeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(result, indent=2))
    print(
        "\nVerify with:",
        f"  docker ps -a --filter label=com.docker.compose.project=ocmer-{args.range_id}",
        f"  docker network ls --filter name=ocmer-{args.range_id}-network",
        "\nRecreate it with:",
        f"  uv run python scripts/create_range.py {args.range_id}",
        sep="\n",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())