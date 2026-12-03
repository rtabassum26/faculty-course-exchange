"""Common interface for replaceable AI providers."""

from abc import ABC, abstractmethod

from pydantic import BaseModel


class AIError(Exception):
    """A safe, user-facing AI failure message."""


class AIAdapter(ABC):
    provider = ""
    model_version = ""
    is_stub = False

    @abstractmethod
    def generate(
        self,
        *,
        prompt: str,
        payload: dict,
        schema: type[BaseModel],
    ) -> BaseModel:
        """Generate and validate a structured candidate output."""
        raise NotImplementedError