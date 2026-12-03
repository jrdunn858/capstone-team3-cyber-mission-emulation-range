"""Create a run's target environment, keyed by run ID (task 1.4.2).

Provisions an isolated environment for one test run and names every
Docker resource with the run key, so the run's containers and network
can be enumerated, monitored, and torn down by that ID alone:

    project label  com.docker.compose.project=ocmer-<run_key>
    containers     ocmer-<run_key>-linux-target-<n>
    network        ocmer-<run_key>-network

With no ``--run-key``, a new key is generated in the same format
``ocmer.db.runs.create_run`` assigns (run-YYYYMMDD-HHMMSS-<microseconds>),
so the environment is keyed without a hand-picked ID. This script
provisions only the environment half of the convention: it makes no run
record, so the System page flags the environment as named like a run's
with no run. ``run_scenario.py`` makes a run together with its record.
``--target`` selects the target template the environment is built from
(1.8.1), the same choice a scenario's ``target_template`` makes for a run.

Usage, from the ``backend/`` directory:

    uv run python scripts/create_run_environment.py --replicas 2
    uv run python scripts/create_run_environment.py --run-key run-20261030-141530-123456 --start
    uv run python scripts/create_run_environment.py --target linux-ssh --start

After creation, verify the run's resources (named and labeled with the
run key) with:

    docker ps -a --filter label=com.docker.compose.project=ocmer-<run_key>

Destroy the run's environment afterwards with:

    uv run python scripts/destroy_range.py <run_key>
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
from ocmer.services.run_keys import is_valid_run_key, new_run_key
from ocmer.services.target_types import DEFAULT_TARGET_TYPE, TARGET_TYPES, TargetTypeError


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Create a run's target environment, named and labeled with its run key."
        ),
    )
    parser.add_argument(
        "--run-key",
        help="run key to provision under (default: generate run-<timestamp>)",
    )
    parser.add_argument(
        "--target",
        default=DEFAULT_TARGET_TYPE,
        help=f"target template, one of {', '.join(sorted(TARGET_TYPES))} (default: {DEFAULT_TARGET_TYPE})",
    )
    parser.add_argument("--profile", default="baseline", help="target profile (default: baseline)")
    parser.add_argument("--replicas", type=int, default=1, help="number of target containers (default: 1)")
    parser.add_argument(
        "--start",
        action="store_true",
        help="also start the environment, leaving it running (default: created, not started)",
    )
    args = parser.parse_args()

    if args.run_key is None:
        run_key = new_run_key()
    else:
        run_key = args.run_key
        if not is_valid_run_key(run_key):
            print(
                f"error: run key must start with 'run-' to name a run's environment (got {run_key!r})",
                file=sys.stderr,
            )
            return 1

    setup_lifecycle_logging()
    lifecycle = DockerComposeRangeLifecycle()
    try:
        result = lifecycle.create(
            run_key, profile=args.profile, replicas=args.replicas, target_type=args.target
        )
        if args.start:
            result = lifecycle.start(run_key)
    except (RangeError, TargetTypeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(result, indent=2))
    print(
        f"\nRun key: {run_key}",
        "\nVerify with:",
        f"  docker ps -a --filter label=com.docker.compose.project=ocmer-{run_key}",
        "\nDestroy with:",
        f"  uv run python scripts/destroy_range.py {run_key}",
        sep="\n",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
