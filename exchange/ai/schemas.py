"""Structured AI outputs and source-quote validation."""

from pydantic import BaseModel, ConfigDict, Field

from .adapter import AIError


class ExtractedField(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: str | None = Field(
        min_length=1,
        max_length=4000,
        strict=True,
    )
    source_quote: str | None = Field(
        min_length=1,
        max_length=4000,
        strict=True,
    )


class ExtractionResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_course: ExtractedField
    desired_course: ExtractedField
    reason: ExtractedField


def validate_extraction(result, original_text):
    """Reject values without matching evidence in the original text."""

    for name in ("current_course", "desired_course", "reason"):
        field = getattr(result, name)

        if field.value is None:
            if field.source_quote is not None:
                raise AIError(
                    "AI returned inconsistent extraction evidence."
                )
            continue

        if not field.value.strip() or not field.source_quote:
            raise AIError("AI returned a field without source evidence.")

        if field.source_quote not in original_text:
            raise AIError(
                "AI evidence did not match the original request."
            )

        if field.value not in field.source_quote:
            raise AIError(
                "AI returned a value not contained in its source quote."
            )

    return result