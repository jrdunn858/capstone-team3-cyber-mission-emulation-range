"""Create an OCMER target environment from a target template.

This is the code-driven replacement for running docker compose commands by
hand (task: programmatically create the required Docker resources from the
target template). --target chooses the target type (1.8.1); linux-basic,
the Linux target, by default.

Usage, from the ``backend/`` directory:

    uv run python scripts/create_range.py range-001 --replicas 3
    uv run python scripts/create_range.py range-002 --profile lab --replicas 2
    uv run python scripts/create_range.py range-003 --tool-image alpine:3.20
    uv run python scripts/create_range.py range-004 --target linux-ssh --profile lab

After creation, verify the containers and network with:

    docker compose -p ocmer-range-001 ps -a
    docker network inspect ocmer-range-001-network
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
from ocmer.services.target_types import DEFAULT_TARGET_TYPE, TARGET_TYPES


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Create a target environment from a target template.",
    )
    parser.add_argument("range_id", help="logical range ID, e.g. range-001")
    parser.add_argument(
        "--target",
        default=DEFAULT_TARGET_TYPE,
        help=f"target template, one of {', '.join(sorted(TARGET_TYPES))} (default: {DEFAULT_TARGET_TYPE})",
    )
    parser.add_argument("--profile", default="baseline", help="target profile (default: baseline)")
    parser.add_argument("--replicas", type=int, default=1, help="number of target containers (default: 1)")
    parser.add_argument(
        "--tool-image",
        help="Docker image for a tool container next to the targets, e.g. alpine:3.20 (2.6.2; default: none)",
    )
    args = parser.parse_args()

    setup_lifecycle_logging()
    lifecycle = DockerComposeRangeLifecycle()
    try:
        result = lifecycle.create(
            args.range_id,
            profile=args.profile,
            replicas=args.replicas,
            tool_image=args.tool_image,
            target_type=args.target,
        )
    except RangeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(result, indent=2))
    print(
        "\nVerify with:",
        f"  docker compose -p {result['network'].removesuffix('-network')} ps -a",
        f"  docker network inspect {result['network']}",
        sep="\n",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())