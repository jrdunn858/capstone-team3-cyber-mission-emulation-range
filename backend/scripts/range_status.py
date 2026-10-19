"""Report OCMER's tracked range state (task 1.2.4).

Shows the system's record of environments and their resources. With a
range_id, prints that range's full status report (state, resources,
timestamps). Without one, lists every known range and marks which are
active.

Usage, from the ``backend/`` directory:

    uv run python scripts/range_status.py range-001
    uv run python scripts/range_status.py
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
        description="Report the active environment(s) and their resources.",
    )
    parser.add_argument(
        "range_id",
        nargs="?",
        help="logical range ID for a detailed report; omit to list all ranges",
    )
    args = parser.parse_args()

    setup_lifecycle_logging()
    lifecycle = DockerComposeRangeLifecycle()
    try:
        result = lifecycle.status(args.range_id) if args.range_id else lifecycle.list()
    except RangeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())