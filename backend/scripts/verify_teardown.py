"""Check for resources left behind after an environment teardown.

Searches Docker for containers still carrying the environment's Compose
project label (com.docker.compose.project=ocmer-<range_id>) and for the
environment's network by its exact name (ocmer-<range_id>-network),
then reports them (tasks 1.4.3 and 1.4.4). The check only reports — it
never removes anything. Works on any environment ID, including a run
key (task 1.4.2).

Usage, from the ``backend/`` directory:

    uv run python scripts/verify_teardown.py range-001

Exit codes: 0 when the check finds no leftovers, 1 when leftovers are
found (so scripts can gate on it), and 1 with ``error: <message>``
when the check itself fails.

Remove any leftovers it names with:

    uv run python scripts/destroy_range.py <range_id>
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
            "Check for containers and networks left behind after a teardown; "
            "reports them without removing anything."
        ),
    )
    parser.add_argument("range_id", help="logical range ID (or run key), e.g. range-001")
    args = parser.parse_args()

    setup_lifecycle_logging()
    lifecycle = DockerComposeRangeLifecycle()
    try:
        result = lifecycle.verify_teardown(args.range_id)
    except RangeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(result, indent=2))
    if result["status"] == "leftovers_found":
        print(
            "\nLeftovers found. Remove them with:",
            f"  uv run python scripts/destroy_range.py {args.range_id}",
            "(or remove the named containers/network by hand)",
            sep="\n",
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
