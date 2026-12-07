"""LLM client protocol and the LiteLLM (OpenAI-compatible) HTTP client."""

from __future__ import annotations

from typing import Protocol

import httpx


class LLMError(RuntimeError):
    pass


class LLM(Protocol):
    def complete(self, messages: list[dict], tools: list[dict] | None = None) -> dict: ...


class LiteLLMClient:
    def __init__(
        self,
        base_url: str | None,
        api_key: str | None,
        model: str,
        timeout: float = 120,
        http: httpx.Client | None = None,
    ):
        self.base_url = (base_url or "").rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self._http = http

    def _endpoint(self) -> str:
        if self.base_url.endswith("/v1"):
            return f"{self.base_url}/chat/completions"
        return f"{self.base_url}/v1/chat/completions"

    def complete(self, messages: list[dict], tools: list[dict] | None = None) -> dict:
        if not self.api_key:
            raise LLMError("LITELLM_API_KEY is not set")
        if not self.base_url:
            raise LLMError("LITELLM_BASE_URL is not set")
        payload: dict = {"model": self.model, "messages": messages}
        if tools:
            payload["tools"] = tools
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        client = self._http or httpx.Client(timeout=self.timeout)
        last: str = "unknown error"
        try:
            for _attempt in range(3):
                try:
                    resp = client.post(self._endpoint(), json=payload, headers=headers)
                except httpx.TimeoutException as exc:
                    last = f"timeout: {exc}"
                    continue
                except httpx.HTTPError as exc:
                    raise LLMError(f"request failed: {exc}") from exc
                if resp.status_code >= 500:
                    last = f"HTTP {resp.status_code}: {resp.text[:200]}"
                    continue
                if resp.status_code >= 400:
                    raise LLMError(f"HTTP {resp.status_code}: {resp.text[:300]}")
                try:
                    message = resp.json()["choices"][0]["message"]
                except (ValueError, KeyError, IndexError, TypeError) as exc:
                    raise LLMError(f"unexpected response: {resp.text[:300]}") from exc
                if not isinstance(message, dict):
                    raise LLMError("unexpected response: message is not an object")
                message.setdefault("role", "assistant")
                return message
            raise LLMError(f"LLM call failed after retries: {last}")
        finally:
            if self._http is None:
                client.close()
