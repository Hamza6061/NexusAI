"""Validation and deterministic rolling request-budget tests."""

import base64

import pytest
from pydantic import SecretStr, ValidationError
from starlette.datastructures import Headers

from nexusai.api.private_deployment import RequestBudget, _owner_authenticated
from nexusai.core.config import Settings


def test_rolling_request_budget():
    budget = RequestBudget(minute=2, day=3, inflight=1)
    assert budget.admit(0) is None
    assert budget.admit(1) == 2
    budget.release()
    assert budget.admit(2) is None
    budget.release()
    assert budget.admit(59) == 1
    assert budget.admit(60) is None
    budget.release()
    assert budget.admit(61) == 86400 - 61
    assert budget.admit(86400) is None
    budget.release()


def test_owner_credentials():
    secret = b"A" * 43
    encoded = base64.b64encode(b"nexus:" + secret).decode()
    assert _owner_authenticated(Headers({"authorization": "Basic " + encoded}), secret)
    for authorization in (
        "",
        "Bearer token",
        "Basic !",
        "Basic bmV4dXM=",
        "Basic " + "x" * 520,
    ):
        assert not _owner_authenticated(
            Headers({"authorization": authorization}), secret
        )
    duplicate = Headers(raw=[(b"authorization", b"Basic " + encoded.encode())] * 2)
    assert not _owner_authenticated(duplicate, secret)


def test_canonical_deployment_origin():
    assert (
        Settings(deployment_origin="https://Nexus.Example:443/").deployment_origin
        == "https://nexus.example"
    )


@pytest.mark.parametrize(
    "origin",
    [
        "http://nexus.example",
        "https://nexus.example/path",
        "https://nexus.example?x=1",
        "https://nexus.example#",
        "https://user@nexus.example",
        "https://nexus.example:0",
        "https://nexus..example",
        "https://nexus.example:99999",
        "https://nexus.example\\",
    ],
)
def test_invalid_deployment_origin(origin):
    with pytest.raises(ValidationError):
        Settings(deployment_origin=origin)


def test_token_validation_does_not_echo_secret():
    with pytest.raises(ValidationError) as error:
        Settings(deployment_token=SecretStr("short-private-token"))
    assert "short-private-token" not in str(error.value)
