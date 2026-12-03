"""Offline tests for extraction validation and the Gemini adapter."""

import os
from unittest.mock import patch

from django.test import SimpleTestCase
from pydantic import ValidationError

from exchange.ai.adapter import AIError
from exchange.ai.provider import GeminiAdapter
from exchange.ai.schemas import ExtractionResult, validate_extraction


ORIGINAL_TEXT = (
    "I teach CSE101 and want CSE102 because it matches my interests."
)


def make_result():
    return ExtractionResult.model_validate({
        "current_course": {
            "value": "CSE101",
            "source_quote": "CSE101",
        },
        "desired_course": {
            "value": "CSE102",
            "source_quote": "CSE102",
        },
        "reason": {
            "value": "it matches my interests.",
            "source_quote": "it matches my interests.",
        },
    })


class ExtractionValidationTests(SimpleTestCase):
    def test_valid_source_quotes_are_accepted(self):
        result = make_result()

        self.assertIs(
            validate_extraction(result, ORIGINAL_TEXT),
            result,
        )

    def test_missing_information_can_be_explicitly_null(self):
        result = ExtractionResult.model_validate({
            name: {"value": None, "source_quote": None}
            for name in ("current_course", "desired_course", "reason")
        })

        self.assertIs(
            validate_extraction(result, "I want a change."),
            result,
        )

    def test_value_without_evidence_is_rejected(self):
        result = make_result()
        result.current_course.source_quote = None

        with self.assertRaises(AIError):
            validate_extraction(result, ORIGINAL_TEXT)

    def test_fabricated_quote_is_rejected(self):
        result = make_result()
        result.current_course.source_quote = "I teach CSE999."

        with self.assertRaises(AIError):
            validate_extraction(result, ORIGINAL_TEXT)

    def test_value_must_occur_inside_its_quote(self):
        result = make_result()
        result.current_course.value = "CSE999"

        with self.assertRaises(AIError):
            validate_extraction(result, ORIGINAL_TEXT)

    def test_unexpected_output_fields_are_rejected(self):
        data = make_result().model_dump()
        data["approved"] = True

        with self.assertRaises(ValidationError):
            ExtractionResult.model_validate(data)

    def test_incorrect_field_types_are_rejected(self):
        data = make_result().model_dump()
        data["current_course"]["value"] = 101

        with self.assertRaises(ValidationError):
            ExtractionResult.model_validate(data)


@patch.dict(
    os.environ,
    {
        "GEMINI_API_KEY": "test-key",
        "GEMINI_MODEL": "gemini-3.5-flash-lite",
    },
)
class GeminiAdapterTests(SimpleTestCase):
    def generate(self):
        return GeminiAdapter().generate(
            prompt="Extract candidate fields.",
            payload={"original_text": ORIGINAL_TEXT},
            schema=ExtractionResult,
        )

    @patch("exchange.ai.provider.genai.Client")
    def test_uses_json_schema_and_validates_response(self, client_class):
        client = client_class.return_value.__enter__.return_value
        client.models.generate_content.return_value.text = (
            make_result().model_dump_json()
        )

        result = self.generate()

        self.assertEqual(result.current_course.value, "CSE101")

        config = client.models.generate_content.call_args.kwargs["config"]

        self.assertEqual(
            config.response_json_schema,
            ExtractionResult.model_json_schema(),
        )
        self.assertIsNone(config.response_schema)

        options = client_class.call_args.kwargs["http_options"]
        self.assertEqual(options.timeout, 10000)
        self.assertEqual(options.retry_options.attempts, 1)

    @patch("exchange.ai.provider.genai.Client")
    def test_provider_failure_returns_safe_message(self, client_class):
        client_class.side_effect = RuntimeError(
            "Internal error containing test-key"
        )

        with self.assertRaises(AIError) as caught:
            self.generate()

        self.assertNotIn("test-key", str(caught.exception))
        self.assertIn("Manual entry", str(caught.exception))

    @patch("exchange.ai.provider.genai.Client")
    def test_missing_key_does_not_call_provider(self, client_class):
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            with self.assertRaises(AIError):
                self.generate()

        client_class.assert_not_called()

    @patch("exchange.ai.provider.genai.Client")
    def test_empty_response_is_rejected(self, client_class):
        client = client_class.return_value.__enter__.return_value
        client.models.generate_content.return_value.text = None

        with self.assertRaises(AIError):
            self.generate()

    @patch("exchange.ai.provider.time.monotonic", side_effect=[0, 11])
    @patch("exchange.ai.provider.genai.Client")
    def test_late_response_is_rejected(self, client_class, clock):
        client = client_class.return_value.__enter__.return_value
        client.models.generate_content.return_value.text = (
            make_result().model_dump_json()
        )

        with self.assertRaises(AIError):
            self.generate()