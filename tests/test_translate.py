from __future__ import annotations

import json
from collections.abc import Callable

import httpx
import pytest

from tuidutor.translate import (
    LibreTranslateClient,
    TranslateConfig,
    TranslateError,
)

Handler = Callable[[httpx.Request], httpx.Response]


def _handler(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/languages":
        return httpx.Response(
            200,
            json=[
                {"code": "pt", "name": "Portuguese"},
                {"code": "en", "name": "English"},
            ],
        )
    payload = json.loads(request.content)
    value = payload["q"]
    if isinstance(value, list):
        return httpx.Response(
            200, json={"translatedText": [f"PT:{item}" for item in value]}
        )
    return httpx.Response(200, json={"translatedText": f"PT:{value}"})


def _client(handler: Handler = _handler) -> LibreTranslateClient:
    return LibreTranslateClient(
        TranslateConfig(url="http://fake:5000", source="auto", target="pt"),
        transport=httpx.MockTransport(handler),
    )


async def test_languages_and_single_translation() -> None:
    client = _client()
    try:
        languages = await client.languages()
        assert [item["code"] for item in languages] == ["pt", "en"]
        assert await client.translate("Hello") == "PT:Hello"
        assert await client.translate("   ") == ""
    finally:
        await client.close()


async def test_batch_translation_preserves_order() -> None:
    client = _client()
    try:
        values = await client.translate_many(["one", "two", "three"])
        assert values == ["PT:one", "PT:two", "PT:three"]
    finally:
        await client.close()


async def test_api_error_is_reported() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "modelo indisponível"})

    client = _client(handler)
    try:
        with pytest.raises(TranslateError, match="modelo indisponível"):
            await client.translate("Hello")
    finally:
        await client.close()


async def test_connection_error_is_friendly() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("sem servidor", request=request)

    client = _client(handler)
    try:
        with pytest.raises(TranslateError, match="Não foi possível conectar"):
            await client.languages()
    finally:
        await client.close()


async def test_invalid_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"nada": True})

    client = _client(handler)
    try:
        with pytest.raises(TranslateError, match="translatedText"):
            await client.translate("Hello")
    finally:
        await client.close()
