"""Check real AI extraction using one synthetic request."""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from exchange.ai.adapter import AIError
from exchange.ai.provider import GeminiAdapter
from exchange.ai.schemas import ExtractionResult, validate_extraction


class Command(BaseCommand):
    help = "Check Gemini extraction with a synthetic request."

    def handle(self, *args, **options):
        original_text = (
            "I currently teach CSE101 and want to exchange it for CSE102 "
            "because it better matches my teaching interests."
        )

        prompt_path = (
            settings.BASE_DIR
            / "exchange"
            / "ai"
            / "prompts"
            / "extraction.txt"
        )

        adapter = GeminiAdapter()

        try:
            result = adapter.generate(
                prompt=prompt_path.read_text(encoding="utf-8"),
                payload={"original_text": original_text},
                schema=ExtractionResult,
            )
            validate_extraction(result, original_text)
        except AIError as error:
            raise CommandError(str(error)) from None

        self.stdout.write(f"Provider: {adapter.provider}")
        self.stdout.write(f"Model: {adapter.model_version}")
        self.stdout.write(f"Input: {original_text}")
        self.stdout.write(result.model_dump_json(indent=2))