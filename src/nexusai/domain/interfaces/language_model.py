"""Domain interface for generative language models."""

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True, slots=True)
class GenerationResult:
    """Generated response and inference metrics."""

    text: str = field(repr=False)
    model_key: str
    input_tokens: int
    output_tokens: int
    elapsed_ms: float
    load_ms: float
    tokens_per_second: float


class LanguageModel(Protocol):
    """Provider-independent generation interface."""

    @property
    def model_key(self) -> str: ...

    def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
    ) -> GenerationResult: ...
