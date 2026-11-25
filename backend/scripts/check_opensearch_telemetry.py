"""Smoke-check Epic 4.6.1's local OpenSearch index; optionally send synthetic events.

From backend: uv run python -m scripts.check_opensearch_telemetry --send-sample
"""

from __future__ import annotations

import argparse
import os
from datetime import datetime, timezone

from ocmer.services.opensearch_telemetry import OpenSearchTelemetryStore


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--url", default=os.getenv("OCMER_OPENSEARCH_URL", "http://127.0.0.1:9200")
    )
    parser.add_argument("--send-sample", action="store_true", help="Write two synthetic test documents")
    args = parser.parse_args(argv)

    with OpenSearchTelemetryStore(args.url) as store:
        if not store.ensure_index():
            print(f"OpenSearch not ready at {args.url}; existing evaluation workflow is unaffected")
            return 1
        print(f"OpenSearch index ready: {store.index_name}")
        if not args.send_sample:
            return 0

        now = datetime.now(timezone.utc)
        run_id = f"run-telemetry-smoke-{now:%Y%m%d%H%M%S%f}"
        eval_ok = store.publish_evaluation({
            "run_id": run_id,
            "test_case_id": "tc-01",
            "timestamp": now,
            "result": "fail",
            "expected_outcome": "SSH login succeeds",
            "actual_outcome": "Connection refused",
        })
        attacker_ok = store.publish_attacker({
            "source": "attacker_execution",
            "run_id": run_id,
            "test_case_id": "tc-01",
            "timestamp": now,
            "action": "network_connection",
            "detail": "Synthetic smoke-test event; no real attack executed",
        })
        print(f"Synthetic run ID: {run_id}")
        print(f"Evaluation indexed: {eval_ok}; attacker event indexed: {attacker_ok}")
        return 0 if eval_ok and attacker_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
