"""Structured review summaries and source-reference validation."""

from pydantic import BaseModel, ConfigDict, Field

from .adapter import AIError


class SummaryStatement(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    text: str = Field(min_length=1, max_length=800)
    source_ids: list[str] = Field(min_length=1, max_length=4)


class ReviewSummary(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    statements: list[SummaryStatement] = Field(
        min_length=1,
        max_length=8,
    )


def validate_summary(result, sources):
    """Check format and citations; human review checks factual support."""

    known_ids = set(sources)

    for statement in result.statements:
        if not statement.text.strip():
            raise AIError("AI returned an empty summary statement.")

        if not set(statement.source_ids).issubset(known_ids):
            raise AIError("AI cited a source outside the review records.")

    return result