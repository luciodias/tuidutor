"""Cliente assíncrono minimalista para a API do LibreTranslate."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import httpx

DEFAULT_URL = "http://localhost:5000"
MAX_BATCH = 20


class TranslateError(RuntimeError):
    """Falha de comunicação ou resposta inválida do LibreTranslate."""


@dataclass(slots=True)
class TranslateConfig:
    url: str = DEFAULT_URL
    api_key: str = ""
    source: str = "auto"
    target: str = "pt"
    timeout: float = 20.0
    delay: float = 0.0

    def with_target(self, target: str) -> TranslateConfig:
        return TranslateConfig(
            url=self.url,
            api_key=self.api_key,
            source=self.source,
            target=target,
            timeout=self.timeout,
            delay=self.delay,
        )


@dataclass(slots=True)
class LibreTranslateClient:
    config: TranslateConfig = field(default_factory=TranslateConfig)
    transport: httpx.AsyncBaseTransport | None = None
    _client: httpx.AsyncClient | None = field(default=None, init=False, repr=False)

    @property
    def base_url(self) -> str:
        return self.config.url.rstrip("/")

    async def __aenter__(self) -> LibreTranslateClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=self.config.timeout,
                transport=self.transport,
                headers={"Accept": "application/json"},
            )
        return self._client

    def _payload(
        self,
        text: str | list[str],
        *,
        source: str | None,
        target: str | None,
        html: bool,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "q": text,
            "source": source or self.config.source or "auto",
            "target": target or self.config.target,
            "format": "html" if html else "text",
        }
        if self.config.api_key:
            payload["api_key"] = self.config.api_key
        return payload

    @staticmethod
    def _error_detail(response: httpx.Response) -> str:
        try:
            data = response.json()
        except (json.JSONDecodeError, ValueError):
            detail = response.text.strip()
        else:
            if isinstance(data, dict):
                detail = str(data.get("error") or data.get("message") or data)
            else:
                detail = str(data)
        detail = " ".join(detail.split())
        return detail[:300] or "sem detalhes"

    async def languages(self) -> list[dict[str, Any]]:
        params: dict[str, str] = {}
        if self.config.api_key:
            params["api_key"] = self.config.api_key
        try:
            response = await self._http().get(
                f"{self.base_url}/languages", params=params
            )
        except httpx.HTTPError as exc:
            raise TranslateError(self._connection_message()) from exc
        if response.status_code != 200:
            raise TranslateError(
                f"LibreTranslate respondeu {response.status_code}:"
                f" {self._error_detail(response)}"
            )
        try:
            data = response.json()
        except ValueError as exc:
            raise TranslateError("Resposta inválida de /languages") from exc
        if not isinstance(data, list):
            raise TranslateError("Resposta inesperada de /languages")
        return [item for item in data if isinstance(item, dict)]

    async def translate(
        self,
        text: str,
        *,
        source: str | None = None,
        target: str | None = None,
        html: bool = False,
    ) -> str:
        if not text.strip():
            return ""
        results = await self._request(text, source=source, target=target, html=html)
        return results[0] if results else ""

    async def translate_many(
        self,
        texts: list[str],
        *,
        source: str | None = None,
        target: str | None = None,
        html: bool = False,
    ) -> list[str]:
        """Traduz uma lista preservando a ordem, em lotes pequenos."""
        if not texts:
            return []
        output: list[str] = []
        for start in range(0, len(texts), MAX_BATCH):
            chunk = texts[start : start + MAX_BATCH]
            if len(chunk) == 1:
                output.append(
                    await self.translate(
                        chunk[0], source=source, target=target, html=html
                    )
                )
                continue
            output.extend(
                await self._request(chunk, source=source, target=target, html=html)
            )
        return output

    async def _request(
        self,
        text: str | list[str],
        *,
        source: str | None,
        target: str | None,
        html: bool,
    ) -> list[str]:
        payload = self._payload(text, source=source, target=target, html=html)
        try:
            response = await self._http().post(
                f"{self.base_url}/translate", json=payload
            )
        except httpx.HTTPError as exc:
            raise TranslateError(self._connection_message()) from exc
        if response.status_code != 200:
            raise TranslateError(
                f"LibreTranslate respondeu {response.status_code}:"
                f" {self._error_detail(response)}"
            )
        try:
            data = response.json()
        except ValueError as exc:
            raise TranslateError("Resposta inválida de /translate") from exc
        translated = data.get("translatedText") if isinstance(data, dict) else None
        if isinstance(text, list):
            if not isinstance(translated, list) or not all(
                isinstance(item, str) for item in translated
            ):
                raise TranslateError("Resposta inválida para tradução em lote")
            if len(translated) != len(text):
                raise TranslateError(
                    "LibreTranslate retornou uma quantidade inesperada de textos"
                )
            return list(translated)
        if isinstance(translated, str):
            return [translated]
        if isinstance(translated, list) and all(
            isinstance(item, str) for item in translated
        ):
            return list(translated)
        raise TranslateError("Resposta sem o campo translatedText")

    def _connection_message(self) -> str:
        return (
            f"Não foi possível conectar ao LibreTranslate em {self.base_url}. "
            "Inicie o serviço (docker run -p 5000:5000 libretranslate/libretranslate) "
            "ou ajuste a URL em Configurações (Ctrl+,)."
        )
