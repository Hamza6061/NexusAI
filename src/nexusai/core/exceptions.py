"""Application-specific exceptions for NexusAI."""

from typing import ClassVar


class NexusAIError(Exception):
    """Base exception for all NexusAI application errors."""

    code: ClassVar[str] = "nexusai_error"

    public_message: ClassVar[str] = "An unexpected application error occurred."

    def __init__(self, diagnostic: str | None = None) -> None:
        super().__init__(diagnostic if diagnostic is not None else self.public_message)

    def to_public_dict(self) -> dict[str, str]:
        """Return a client-facing error without internal diagnostics."""

        return {
            "code": self.code,
            "message": self.public_message,
        }


class InvalidInputError(NexusAIError):
    """Raised when application input is invalid."""

    code = "invalid_input"
    public_message = "The supplied input is invalid."


class DocumentNotFoundError(NexusAIError):
    """Raised when a requested document cannot be found."""

    code = "document_not_found"
    public_message = "The requested document was not found."


class UnsupportedDocumentError(NexusAIError):
    """Raised when a document format is unsupported."""

    code = "unsupported_document"
    public_message = "The document format is not supported."


class DocumentProcessingError(NexusAIError):
    """Raised when document processing fails."""

    code = "document_processing_error"
    public_message = "The document could not be processed."


class StorageError(NexusAIError):
    """Raised when a storage operation fails."""

    code = "storage_error"
    public_message = "A storage operation failed."


class ModelUnavailableError(NexusAIError):
    """Raised when an AI model or provider is unavailable."""

    code = "model_unavailable"
    public_message = "The AI model is currently unavailable."


class RetrievalError(NexusAIError):
    """Raised when information retrieval fails."""

    code = "retrieval_error"
    public_message = "Information could not be retrieved."


class ConfigurationError(NexusAIError):
    """Raised when application configuration is invalid."""

    code = "configuration_error"
    public_message = "An application configuration error occurred."


class ExternalSearchUnavailableError(NexusAIError):
    """Raised when the external search provider is unavailable."""

    code = "external_search_unavailable"
    public_message = "External web search is unavailable."


class MemoryAccessError(NexusAIError):
    """Raised when local conversation memory is inaccessible."""

    code = "memory_access_denied"
    public_message = "Conversation memory is unavailable for this request."


class ConversationNotFoundError(NexusAIError):
    """Raised for missing or inaccessible conversations."""

    code = "conversation_not_found"
    public_message = "The requested conversation was not found."


class ConversationConflictError(NexusAIError):
    """Raised for concurrent updates or configured conversation limits."""

    code = "conversation_conflict"
    public_message = (
        "Conversation changed or reached a limit. Refresh or start a new conversation."
    )


class ResearchAccessError(NexusAIError):
    """Research library access is unavailable."""

    code = "research_access_denied"
    public_message = "The local research library is unavailable for this request."


class ResearchLimitError(NexusAIError):
    """The owner has reached the bounded report limit."""

    code = "research_limit"
    public_message = "Research library is full. Clear it before saving more reports."


class UsageLimitError(NexusAIError):
    """An account or deployment usage budget would be exceeded."""

    code = "usage_limit"
    public_message = "Usage limit reached. Check your usage or try after the reset."


class UsageUnavailableError(NexusAIError):
    """Metering could not safely authorize a paid call."""

    code = "usage_unavailable"
    public_message = "Usage accounting is unavailable. Inference is paused."
