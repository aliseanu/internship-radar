"""Local model via Ollama (`/api/chat`, JSON schema in `format`). Free; nothing leaves the PC."""

from typing import Any

import httpx

from radar.llm.base import LLMError, LLMProvider, LLMStopError


class OllamaProvider(LLMProvider):
    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        num_ctx: int | None = None,
        num_predict: int | None = None,
        think: bool | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._num_ctx = num_ctx
        self._num_predict = num_predict
        self._think = think
        self._url = base_url.rstrip("/") + "/api/chat"
        self.model_id = f"ollama:{model}"
        self._model = model

    def _complete(self, system: str, user: str, schema: dict[str, Any]) -> str:
        options: dict[str, Any] = {"temperature": 0}
        if self._num_ctx is not None:
            options["num_ctx"] = self._num_ctx
        if self._num_predict is not None:
            # Upper bound for the answer: a model stuck in whitespace ends instead of timing out.
            options["num_predict"] = self._num_predict
        body: dict[str, Any] = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "format": schema,
            "stream": False,
            "options": options,
        }
        if self._think is not None:
            body["think"] = self._think
        try:
            response = self._http.post(self._url, json=body)
        except httpx.ConnectError as exc:
            raise LLMStopError(f"Ollama is not reachable at {self._url}. Is it running?") from exc
        self._raise_for_status(response)
        content = (response.json().get("message") or {}).get("content", "")
        if not content.strip():
            raise LLMError(f"{self.model_id}: empty answer")
        return str(content)
