"""Unit tests for NexusAI application exceptions."""

import pytest

from nexusai.core.exceptions import (
    ConfigurationError,
    DocumentNotFoundError,
    DocumentProcessingError,
    InvalidInputError,
    ModelUnavailableError,
    NexusAIError,
    RetrievalError,
    StorageError,
    UnsupportedDocumentError,
)

ERROR_CASES = [
    (
        NexusAIError,
        "nexusai_error",
        "An unexpected application error occurred.",
    ),
    (
        InvalidInputError,
        "invalid_input",
        "The supplied input is invalid.",
    ),
    (
        DocumentNotFoundError,
        "document_not_found",
        "The requested document was not found.",
    ),
    (
        UnsupportedDocumentError,
        "unsupported_document",
        "The document format is not supported.",
    ),
    (
        DocumentProcessingError,
        "document_processing_error",
        "The document could not be processed.",
    ),
    (
        StorageError,
        "storage_error",
        "A storage operation failed.",
    ),
    (
        ModelUnavailableError,
        "model_unavailable",
        "The AI model is currently unavailable.",
    ),
    (
        RetrievalError,
        "retrieval_error",
        "Information could not be retrieved.",
    ),
    (
        ConfigurationError,
        "configuration_error",
        "An application configuration error occurred.",
    ),
]


@pytest.mark.parametrize(
    ("error_type", "code", "public_message"),
    ERROR_CASES,
)
def test_exception_contract(error_type, code, public_message):
    """Verify inheritance and the public error contract."""

    with pytest.raises(NexusAIError) as caught:
        raise error_type()

    error = caught.value

    assert type(error) is error_type
    assert error.code == code
    assert str(error) == public_message

    assert error.to_public_dict() == {
        "code": code,
        "message": public_message,
    }


@pytest.mark.parametrize(
    "error_type",
    [case[0] for case in ERROR_CASES],
)
def test_internal_diagnostic_protection(error_type):
    """Verify internal diagnostics are not exposed to clients."""

    diagnostic = "PRIVATE_INTERNAL_DIAGNOSTIC"

    error = error_type(diagnostic)

    assert str(error) == diagnostic

    response = error.to_public_dict()

    assert diagnostic not in response["message"]
    assert diagnostic not in response["code"]
    assert set(response) == {"code", "message"}


def test_unique_error_codes():
    """Ensure every exception category has a distinct code."""

    codes = [error_type.code for error_type, _, _ in ERROR_CASES]

    assert len(codes) == len(set(codes))


def test_exception_chaining():
    """Preserve the original cause for internal debugging."""

    with pytest.raises(DocumentProcessingError) as caught:
        try:
            raise ValueError("Internal parser failure")
        except ValueError as error:
            raise DocumentProcessingError(
                "Document extraction failed"
            ) from error

    assert isinstance(caught.value.__cause__, ValueError)

    assert caught.value.to_public_dict() == {
        "code": "document_processing_error",
        "message": "The document could not be processed.",
    }
