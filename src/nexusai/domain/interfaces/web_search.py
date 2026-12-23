"""Domain contract for external information retrieval."""

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True, slots=True)
class WebSearchHit:
    """An externally retrieved source excerpt."""

    title: str
    url: str
    text: str = field(repr=False)
    provider: str
    retrieved_at: str


class WebSearchProvider(Protocol):
    """Interface for interchangeable internet search providers."""

    def search(
        self,
        query: str,
        *,
        limit: int = 5,
    ) -> tuple[WebSearchHit, ...]: ...
