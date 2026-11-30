"""Forward already-saved run evaluation and attacker telemetry to OpenSearch (4.6.2).

From backend/, with FastAPI + OpenSearch running on localhost:
    uv run python -m scripts.forward_run_telemetry run-demo-0002
    uv run python -m scripts.forward_run_telemetry run-demo-0001 run-demo-0002

Does not modify PostgreSQL records or JSONL files. Rerunning is idempotent.
"""

from __future__ import annotations

import argparse
import os

from ocmer.services.opensearch_telemetry import OpenSearchTelemetryStore
from ocmer.services.telemetry_forwarder import RunTelemetryForwarder, TelemetrySourceError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_ids", nargs="+", help="One or more saved run IDs")
    parser.add_argument("--api-url", default=os.getenv("OCMER_API_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--opensearch-url", default=os.getenv("OCMER_OPENSEARCH_URL", "http://127.0.0.1:9200"))
    args = parser.parse_args(argv)

    failed = False
    with OpenSearchTelemetryStore(args.opensearch_url) as store:
        with RunTelemetryForwarder(store, api_base_url=args.api_url) as forwarder:
            for run_id in args.run_ids:
                try:
                    report = forwarder.forward_run(run_id)
                except (TelemetrySourceError, ValueError) as exc:
                    failed = True
                    print(f"{run_id}: source error: {exc}")
                    continue
                print(
                    f"{run_id}: evaluations={report.evaluations_indexed}, "
                    f"attacker_events={report.attacker_events_indexed}, "
                    f"skipped_incomplete={report.not_completed_skipped}, "
                    f"skipped_invalid={report.invalid_skipped}, "
                    f"ingestion_failed={report.ingestion_failed}"
                )
                if not report.success or report.evaluations_indexed + report.attacker_events_indexed == 0:
                    failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
