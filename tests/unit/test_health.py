"""The app starts, `GET /health` answers, and every response carries a request id."""

from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI

from app import __version__
from app.main import create_app
from tests.conftest import make_test_settings


def build_app() -> FastAPI:
    return create_app(make_test_settings(app_env="test"))


async def make_client(app: FastAPI) -> httpx.AsyncClient:
    """An HTTP client wired straight into the app in memory (no real server/port).

    `ASGITransport` hands requests directly to FastAPI, so tests are fast and
    never touch the network.
    """
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    async with await make_client(build_app()) as http_client:
        yield http_client


async def test_health_returns_ok(client: httpx.AsyncClient) -> None:
    response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__, "env": "test"}


async def test_each_request_gets_its_own_generated_id(client: httpx.AsyncClient) -> None:
    first = await client.get("/health")
    second = await client.get("/health")

    first_id = first.headers["X-Request-ID"]
    assert len(first_id) == 32  # uuid4 hex
    assert first_id != second.headers["X-Request-ID"]


async def test_valid_incoming_request_id_is_echoed(client: httpx.AsyncClient) -> None:
    response = await client.get("/health", headers={"X-Request-ID": "abc-123"})

    assert response.headers["X-Request-ID"] == "abc-123"


@pytest.mark.parametrize("bad_id", ["x" * 65, "has spaces", "semi;colon"])
async def test_invalid_incoming_request_id_is_replaced(
    client: httpx.AsyncClient, bad_id: str
) -> None:
    response = await client.get("/health", headers={"X-Request-ID": bad_id})

    assert response.headers["X-Request-ID"] != bad_id
    assert len(response.headers["X-Request-ID"]) == 32


async def test_unhandled_error_returns_500_with_request_id() -> None:
    app = build_app()

    async def explode() -> None:
        raise RuntimeError("boom")

    app.add_api_route("/explode", explode, methods=["GET"])

    async with await make_client(app) as http_client:
        response = await http_client.get("/explode", headers={"X-Request-ID": "err-1"})

    assert response.status_code == 500
    assert response.headers["X-Request-ID"] == "err-1"
    assert response.json() == {"detail": "Internal Server Error", "request_id": "err-1"}


def test_webhook_mode_without_a_secret_refuses_to_start() -> None:
    from app.errors import ConfigError

    settings = make_test_settings(telegram_mode="webhook")

    with pytest.raises(ConfigError):
        create_app(settings)
