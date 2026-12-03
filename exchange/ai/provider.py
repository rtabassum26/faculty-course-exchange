"""Gemini provider with bounded requests and local output validation."""

import json
import logging
import os
import time

from google import genai
from google.genai import types
from pydantic import ValidationError

from .adapter import AIAdapter, AIError


logger = logging.getLogger(__name__)


class GeminiAdapter(AIAdapter):
    provider = "gemini"
    is_stub = False

    def __init__(self):
        self.model_version = os.getenv(
            "GEMINI_MODEL",
            "gemini-3.5-flash-lite",
        )

    def generate(self, *, prompt, payload, schema):
        api_key = os.getenv("GEMINI_API_KEY")

        if not api_key:
            raise AIError("The Gemini API key is not configured.")

        started = time.monotonic()

        try:
            with genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(
                    timeout=10000,
                    retry_options=types.HttpRetryOptions(attempts=1),
                ),
            ) as client:
                response = client.models.generate_content(
                    model=self.model_version,
                    contents=json.dumps(payload, ensure_ascii=False),
                    config=types.GenerateContentConfig(
                        system_instruction=prompt,
                        response_mime_type="application/json",
                        response_json_schema=schema.model_json_schema(),
                        temperature=0,
                        max_output_tokens=2048,
                    ),
                )
        except Exception as error:
            logger.warning(
                "Gemini request failed: %s; code=%s",
                type(error).__name__,
                getattr(error, "code", "unavailable"),
            )
            raise AIError(
                "The AI service could not complete the request. "
                "Manual entry remains available."
            ) from None

        if time.monotonic() - started > 10:
            raise AIError(
                "The AI response exceeded the 10-second limit."
            )

        if not response.text:
            raise AIError("The AI service returned no usable output.")

        try:
            return schema.model_validate_json(response.text)
        except ValidationError:
            raise AIError(
                "The AI output did not match the required format."
            ) from None