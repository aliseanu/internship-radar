"""Local model via Ollama (`/api/chat`, JSON schema in `format`). Free; nothing leaves the PC."""

from typing import Any

import httpx

from radar.llm.base import LLMError, LLMProvider, LLMStopError


class OllamaProvider(LLMProvider):
    def __init__(self, base_url: str, model: str, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._url = base_url.rstrip("/") + "/api/chat"
        self.model_id = f"ollama:{model}"
        self._model = model

    def _complete(self, system: str, user: str, schema: dict[str, Any]) -> str:
        body = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "format": schema,
            "stream": False,
            "options": {"temperature": 0},
        }
        try:
            response = self._http.post(self._url, json=body)
        except httpx.ConnectError as exc:
            raise LLMStopError(f"Ollama is not reachable at {self._url}. Is it running?") from exc
        self._raise_for_status(response)
        content = (response.json().get("message") or {}).get("content", "")
        if not content.strip():
            raise LLMError(f"{self.model_id}: empty answer")
        return str(content)
