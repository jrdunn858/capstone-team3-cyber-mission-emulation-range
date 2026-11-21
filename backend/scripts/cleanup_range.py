"""Clean a range's targets back to the baseline, in place (story 1.6, tasks 1.6.4–1.6.9).

Runs the in-place cleanup against a range: kills every process the baseline
doesn't declare as running (stray processes, and ``expect: absent`` ones found
running), deletes whatever matches the manifest's artifact patterns,
restores modified or missing managed files and profile config copies from the
host's baseline and config directories, and starts the processes the baseline
declares as running when they're missing — then verifies the result, so the
report says whether the cleanup succeeded, not just that it ran. The targets
are cleaned where they run — same containers, same network, still running —
which makes this the fast, routine counterpart of the 1.3 reset
(``reset_range.py``), which reprovisions from scratch. What it doesn't do:
touch anything outside the manifest's surface — for that, the 1.3 reset
remains the answer (the baseline is the contract scenarios are written to).

The baseline is the range's profile manifest
(``config/<profile>/baseline/manifest.json``); ``--manifest`` points the
cleanup at any other manifest (developing a baseline, demos, tests).

A run's environment (a ``run-…`` ID) is only cleaned once its run has
ended, since the cleanup would kill the run's steps. The cleanup asks the
database (``OCMER_DATABASE_URL``) and refuses while the run is pending or
running, or when it can't ask. From the backend container, where the
database is reachable:

    docker exec ocmer-backend docker-entrypoint.sh python /repo/backend/scripts/cleanup_range.py <run_id>

Usage, from the ``backend/`` directory:

    uv run python scripts/cleanup_range.py range-001
    uv run python scripts/cleanup_range.py range-001 --manifest path/to/manifest.json

Exit codes: 0 when the environment was cleaned and verified clean —
including when there was nothing to clean, since the cleanup is
idempotent; 1 when an action failed (a process that wouldn't die, an
artifact or file that stayed, a step Docker refused while the target ran),
or when checks still fail after the cleanup (what remains is outside the
manifest's surface) — with the matching recovery options printed — and 2
with ``error: <message>`` when the cleanup can't be made: the range is
unknown or not running, a target stopped or went away during the cleanup,
Docker can't be asked, the manifest is invalid, or the range is a run's
environment whose run is still going (or can't be looked up).

The report, the only thing on stdout, carries the verification as its
final phase (task 1.6.7): ``verified`` answers whether the cleanup
succeeded, and ``verification`` holds the same per-container check results
as ``verify_baseline.py``. Recovery hints go to stderr. Every action, pass
or fail, is logged to the janitor's trail (task 1.6.8),
``data/lifecycle.log``, as soon as it's made, so a cleanup that stopped
part-way still says there what it did.

Re-check the environment afterwards with:

    uv run python scripts/verify_baseline.py range-001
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
    cleanup_range,
    setup_janitor_logging,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Clean a range's targets back to the baseline in place: kill stray "
            "processes, delete scenario artifacts, restore modified files and "
            "config, start the processes the baseline declares as running. "
            "The same containers keep running."
        ),
    )
    parser.add_argument(
        "range_id",
        help="logical range ID, e.g. range-001, or a run key once that run has ended",
    )
    parser.add_argument(
        "--manifest",
        help="read the baseline from this manifest.json instead of the range's profile",
    )
    args = parser.parse_args()

    setup_lifecycle_logging()
    trail = setup_janitor_logging()
    lifecycle = DockerComposeRangeLifecycle()
    try:
        result = cleanup_range(args.range_id, lifecycle=lifecycle, manifest_path=args.manifest)
    except (RangeError, BaselineError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        if getattr(exc, "cleanup_phase", None) and trail is not None:
            print(f"It stopped part-way; what it did before that is logged in {trail}", file=sys.stderr)
        return 2

    print(json.dumps(result, indent=2))
    if result["status"] == "failed":
        print(
            "\nSome of the cleanup failed. Run it again — it is idempotent:",
            f"  uv run python scripts/cleanup_range.py {args.range_id}",
            "Or fall back to the 1.3 reset (destroy and recreate):",
            f"  uv run python scripts/reset_range.py {args.range_id}",
            sep="\n",
            file=sys.stderr,
        )
        return 1
    if not result["verified"]:
        print(
            "\nThe cleanup finished its actions, but some checks still fail — what "
            "remains is outside the manifest's surface. See what's left:",
            f"  uv run python scripts/verify_baseline.py {args.range_id}",
            "The 1.3 reset (destroy and recreate) removes what the cleanup can't:",
            f"  uv run python scripts/reset_range.py {args.range_id}",
            sep="\n",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
