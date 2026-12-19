"""Smoke tests for the NexusAI engineering foundation."""

from importlib import import_module
from importlib.metadata import version

import pytest

PACKAGES = [
    "nexusai",
    "nexusai.api",
    "nexusai.api.routes",
    "nexusai.api.schemas",
    "nexusai.application",
    "nexusai.application.services",
    "nexusai.core",
    "nexusai.domain",
    "nexusai.domain.entities",
    "nexusai.domain.interfaces",
    "nexusai.evaluation",
    "nexusai.infrastructure",
    "nexusai.infrastructure.embeddings",
    "nexusai.infrastructure.llm",
    "nexusai.infrastructure.parsers",
    "nexusai.infrastructure.repositories",
    "nexusai.infrastructure.vectorstores",
]


DEPENDENCIES = [
    "fastapi",
    "pydantic",
    "uvicorn",
    "pypdf",
    "httpx",
    "pydantic_settings",
    "python_multipart",
    "sentence_transformers",
    "faiss",
    "numpy",
    "torch",
    "streamlit",
]


@pytest.mark.parametrize("package", PACKAGES)
def test_architectural_package_import(package):
    """Confirm each architectural package is importable."""
    assert import_module(package) is not None


@pytest.mark.parametrize("dependency", DEPENDENCIES)
def test_dependency_import(dependency):
    """Confirm key production dependencies are importable."""
    assert import_module(dependency) is not None


def test_project_version():
    """Confirm NexusAI is installed with the intended version."""
    assert version("nexusai") == "0.1.0"


def test_fastapi():
    """Verify the FastAPI and HTTP client combination."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()

    @app.get("/health")
    def health():
        return {"status": "ok"}

    client = TestClient(app)
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_faiss_vector_search():
    """Verify native vector indexing and retrieval."""
    import faiss
    import numpy as np

    vectors = np.array(
        [[1, 0], [0, 1], [1, 1]],
        dtype=np.float32,
    )

    index = faiss.IndexFlatL2(2)
    index.add(vectors)

    query = np.array([[1, 0]], dtype=np.float32)

    distances, indices = index.search(query, 1)

    assert index.ntotal == 3
    assert int(indices[0][0]) == 0
    assert float(distances[0][0]) == 0.0
