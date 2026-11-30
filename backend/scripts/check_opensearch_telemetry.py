"""Smoke-check Epic 4.6.1's local OpenSearch index; optionally send synthetic events.

From backend: uv run python -m scripts.check_opensearch_telemetry --send-sample

With --send-sample, two synthetic documents are written, found again by their run ID, and then
deleted, so the check leaves nothing in the index that a later search could return.
"""

from __future__ import annotations

import argparse
import os
from datetime import datetime, timezone

from ocmer.services.opensearch_search import OpenSearchTelemetrySearcher, TelemetrySearchError
from ocmer.services.opensearch_telemetry import OpenSearchTelemetryStore


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--url", default=os.getenv("OCMER_OPENSEARCH_URL", "http://127.0.0.1:9200")
    )
    parser.add_argument(
        "--send-sample", action="store_true",
        help="Write two synthetic test documents, search for them, then delete them",
    )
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
        document_ids = (f"smoke-evaluation-{run_id}", f"smoke-attacker-{run_id}")
        eval_ok = store.publish_evaluation({
            "run_id": run_id,
            "test_case_id": "tc-01",
            "timestamp": now,
            "result": "fail",
            "expected_outcome": "SSH login succeeds",
            "actual_outcome": "Connection refused",
        }, document_id=document_ids[0])
        attacker_ok = store.publish_attacker({
            "source": "attacker_execution",
            "run_id": run_id,
            "test_case_id": "tc-01",
            "timestamp": now,
            "action": "network_connection",
            "detail": "Synthetic smoke-test event; no real attack executed",
        }, document_id=document_ids[1])
        print(f"Synthetic run ID: {run_id}")
        print(f"Evaluation indexed: {eval_ok}; attacker event indexed: {attacker_ok}")

        found = None
        if store.refresh():
            try:
                found = OpenSearchTelemetrySearcher(store).search(run_id=run_id).total
            except TelemetrySearchError as exc:
                print(f"Search for the samples failed: {exc}")
        print(f"Found again by run ID: {found if found is not None else 'not checked'} of 2")

        removed = [store.delete_document(document_id) for document_id in document_ids]
        store.refresh()
        print(f"Sample documents removed: {sum(removed)} of 2")
        return 0 if eval_ok and attacker_ok and found == 2 and all(removed) else 1


if __name__ == "__main__":
    raise SystemExit(main())
