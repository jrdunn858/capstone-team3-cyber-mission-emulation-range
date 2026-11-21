"""Check whether an environment's targets currently match the baseline.

Runs the story 1.6 baseline verification (task 1.6.3) against a range:
read-only checks inside each running target — managed files against their
baseline copies, the copied profile config against ``config/<profile>/``,
declared processes, undeclared (stray) processes, scenario artifact
patterns, and anything else changed since the image — and reports the
differences without changing anything. The baseline is the range's profile
manifest (``config/<profile>/baseline/manifest.json``); ``--manifest``
points the check at any other manifest (developing a baseline, demos,
tests).

Usage, from the ``backend/`` directory:

    uv run python scripts/verify_baseline.py range-001
    uv run python scripts/verify_baseline.py range-001 --manifest path/to/manifest.json

Exit codes: 0 when the environment matches the baseline, 1 when it does
not (so scripts can gate on it), and 2 with ``error: <message>`` when the
check can't be made: the range is unknown or not running, a target stopped
during the check, Docker can't be asked, or the manifest is invalid. The
report is the only thing on stdout; the hint goes to stderr.

Differences it finds are cleaned in place (story 1.6, task 1.6.4):

    uv run python scripts/cleanup_range.py <range_id>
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
from ocmer.services.scenario_janitor import (
    BaselineError,
    setup_janitor_logging,
    verify_baseline,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Check whether a range's targets match the defined baseline; "
            "reports the differences without changing anything."
        ),
    )
    parser.add_argument("range_id", help="logical range ID (or run key), e.g. range-001")
    parser.add_argument(
        "--manifest",
        help="read the baseline from this manifest.json instead of the range's profile",
    )
    args = parser.parse_args()

    setup_lifecycle_logging()
    setup_janitor_logging()
    lifecycle = DockerComposeRangeLifecycle()
    try:
        result = verify_baseline(args.range_id, lifecycle=lifecycle, manifest_path=args.manifest)
    except (RangeError, BaselineError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    print(json.dumps(result, indent=2))
    if result["status"] == "dirty":
        print(
            "\nDifferences from the baseline found. Clean them up in place:",
            f"  uv run python scripts/cleanup_range.py {args.range_id}",
            sep="\n",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
