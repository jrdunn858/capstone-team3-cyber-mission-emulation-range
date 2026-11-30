"""Epic 4.6.3: search indexed evaluations and attacker events.

From backend/:
  uv run python -m scripts.search_telemetry --run-id run-demo-0002
  uv run python -m scripts.search_telemetry --test-case-id tc-02
  uv run python -m scripts.search_telemetry --run-id run-demo-0002 --test-case-id tc-02 --json
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from ocmer.services.opensearch_search import (
    OpenSearchTelemetrySearcher,
    TelemetrySearchError,
)
from ocmer.services.opensearch_telemetry import OpenSearchTelemetryStore


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", help="Exact run ID")
    parser.add_argument("--test-case-id", help="Exact test-case ID")
    parser.add_argument("--kind", choices=["evaluation", "attacker"])
    parser.add_argument("--limit", type=int, default=50, help="Maximum records to display (1-100)")
    parser.add_argument("--json", action="store_true", help="Print full matching documents")
    parser.add_argument(
        "--opensearch-url",
        default=os.getenv("OCMER_OPENSEARCH_URL", "http://127.0.0.1:9200"),
    )
    args = parser.parse_args(argv)
    if args.run_id is None and args.test_case_id is None:
        parser.error("at least one of --run-id or --test-case-id is required")

    with OpenSearchTelemetryStore(args.opensearch_url) as store:
        try:
            result = OpenSearchTelemetrySearcher(store).search(
                run_id=args.run_id,
                test_case_id=args.test_case_id,
                kind=args.kind,
                limit=args.limit,
            )
        except (ValueError, TelemetrySearchError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1

    if not result.index_exists:
        print("Telemetry index does not exist yet. Forward saved runs before searching.")
        return 2

    if args.json:
        print(json.dumps({
            "total": result.total,
            "returned": len(result.records),
            "records": list(result.records),
        }, indent=2))
    elif result.total == 0:
        print("No matching telemetry found for these IDs (0 records).")
    else:
        print(f"Found {result.total} matching record(s); showing {len(result.records)}.")
        print(f"{'kind':<12} {'run_id':<22} {'test_case_id':<16} {'result/action':<22} timestamp")
        for record in result.records:
            outcome = record.get("result") or record.get("action") or "-"
            print(
                f"{record['kind']:<12} {record['run_id']:<22} "
                f"{record.get('test_case_id', '-'):<16} {outcome:<22} {record['timestamp']}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
