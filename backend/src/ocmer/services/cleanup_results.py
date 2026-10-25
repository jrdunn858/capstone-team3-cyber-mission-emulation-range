
"""Validate and record cleanup results for test runs."""

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ocmer.api.schemas.runs import CleanupStatus


class CleanupReport(BaseModel):
    """A cleanup verification result received after teardown."""

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    run_id: str = Field(min_length=1)
    cleanup_status: CleanupStatus
    cleanup_error: str | None = None

    @model_validator(mode="after")
    def validate_cleanup(self):
        # Failed cleanup must explain what went wrong.
        if self.cleanup_status == CleanupStatus.FAILED:
            if not self.cleanup_error:
                raise ValueError(
                    "Failed cleanup must include an error description."
                )

        # Successful cleanup must not contain a failure.
        if self.cleanup_status == CleanupStatus.VERIFIED:
            if self.cleanup_error is not None:
                raise ValueError(
                    "Verified cleanup cannot contain an error."
                )

        return self


def record_cleanup_result(run_id, report, runs):
    """
    Validate and associate a cleanup report with a known run.

    Invalid reports must not change existing run records.
    """

    if (
        not isinstance(run_id, str)
        or not run_id.strip()
        or run_id not in runs
    ):
        raise ValueError("Run does not exist.")

    # Validate everything before changing the run record.
    validated = CleanupReport.model_validate(report)

    if validated.run_id != run_id:
        raise ValueError("Cleanup report belongs to a different run.")

    run = runs[run_id]

    # Only update the record after all validation succeeds.
    run["cleanup_status"] = validated.cleanup_status.value
    run["cleanup_error"] = validated.cleanup_error

    return {
        "run_id": run_id,
        "cleanup_status": run["cleanup_status"],
        "cleanup_error": run["cleanup_error"],
    }
