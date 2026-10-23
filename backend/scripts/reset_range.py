"""Reset an OCMER target environment to its starting state.

Tears down and recreates a range from code, reusing its recorded
configuration (profile and replica count). The range ends created but
not started, matching a fresh ``create`` (task 1.3.1).

Usage, from the ``backend/`` directory:

    uv run python scripts/reset_range.py range-001

After resetting, verify the targets are fresh (new container IDs) and
created but not started with:

    docker ps -a --filter label=com.docker.compose.project=ocmer-range-001 \
        --format "{{.ID}} {{.Names}} {{.Status}}"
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
        description="Tear down and recreate a range with its original configuration.",
    )
    parser.add_argument("range_id", help="logical range ID, e.g. range-001")
    args = parser.parse_args()

    setup_lifecycle_logging()
    lifecycle = DockerComposeRangeLifecycle()
    try:
        result = lifecycle.reset(args.range_id)
    except RangeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(result, indent=2))
    print(
        "\nVerify with:",
        f"  docker ps -a --filter label=com.docker.compose.project=ocmer-{args.range_id}"
        ' --format "{{.ID}} {{.Names}} {{.Status}}"',
        sep="\n",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
