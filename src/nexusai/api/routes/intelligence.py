"""Document intelligence REST endpoints."""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, Response
from starlette.concurrency import run_in_threadpool

from nexusai.api.dependencies import get_rag_service
from nexusai.api.schemas.intelligence import (
    AnswerResponse,
    DocumentCatalogueResponse,
    IndexingResponse,
    QuestionRequest,
    SearchRequest,
    SearchResponse,
    StoredDocumentResponse,
)
from nexusai.application.services.document_validation import (
    DEFAULT_MAX_DOCUMENT_SIZE,
)

router = APIRouter(
    prefix="/api/v1",
    tags=["Document Intelligence"],
)

MAX_UPLOAD_BYTES = DEFAULT_MAX_DOCUMENT_SIZE


def _index_document(
    request: Request,
    filename: str,
    content: bytes,
) -> IndexingResponse:
    service = get_rag_service(request)
    result = service.index_document(filename, content)

    return IndexingResponse.model_validate(result)


@router.post(
    "/documents",
    response_model=IndexingResponse,
    status_code=201,
    responses={
        200: {"description": "Existing document reused"},
        413: {"description": "Document exceeds upload limit"},
        415: {"description": "Unsupported document or media type"},
    },
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/octet-stream": {
                    "schema": {
                        "type": "string",
                        "format": "binary",
                    },
                },
            },
        },
    },
)
async def upload_document(
    request: Request,
    response: Response,
    filename: Annotated[
        str,
        Query(min_length=1, max_length=255),
    ],
) -> IndexingResponse:
    """Index a bounded binary document upload."""

    media_type = (
        request.headers.get("content-type", "").partition(";")[0].strip().lower()
    )

    if media_type != "application/octet-stream":
        raise HTTPException(status_code=415)

    content = bytearray()

    async for chunk in request.stream():
        if len(content) + len(chunk) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413)

        content.extend(chunk)

    if not content:
        raise HTTPException(status_code=400)

    result = await run_in_threadpool(
        _index_document,
        request,
        filename,
        bytes(content),
    )

    if result.reused:
        response.status_code = 200

    return result


@router.get("/documents", response_model=DocumentCatalogueResponse)
def list_documents(request: Request) -> DocumentCatalogueResponse:
    """Return verified document metadata."""

    service = get_rag_service(request)
    documents = service.knowledge.list_documents()

    return DocumentCatalogueResponse(
        documents=tuple(
            StoredDocumentResponse.model_validate(document) for document in documents
        ),
        document_count=len(documents),
    )


@router.post("/search", response_model=SearchResponse)
def search_documents(
    request: Request,
    payload: SearchRequest,
) -> SearchResponse:
    service = get_rag_service(request)

    result = service.knowledge.search(
        payload.query,
        top_k=payload.top_k,
        document_id=payload.document_id,
        page_number=payload.page_number,
    )

    return SearchResponse.model_validate(result)


@router.post("/ask", response_model=AnswerResponse)
def answer_question(
    request: Request,
    payload: QuestionRequest,
) -> AnswerResponse:
    service = get_rag_service(request)

    result = service.ask(
        payload.question,
        top_k=payload.top_k,
        document_id=payload.document_id,
        page_number=payload.page_number,
        previous_question=payload.previous_question,
    )

    return AnswerResponse.model_validate(result)
