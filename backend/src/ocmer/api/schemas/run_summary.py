from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints


SummaryText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1),
]


class PostRunSummary(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    overview: SummaryText
    test_findings: list[SummaryText]
    cleanup_summary: SummaryText
    limitations: list[SummaryText]
