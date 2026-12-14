"""Google Gemini via the REST endpoint `models/{model}:generateContent` (free tier)."""

from typing import Any

from radar.llm.base import LLMError, LLMProvider

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class GeminiProvider(LLMProvider):
    def __init__(self, api_key: str, model: str, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._api_key = api_key
        self._model = model
        self.model_id = f"gemini:{model}"

    def _complete(self, system: str, user: str, schema: dict[str, Any]) -> str:
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {
                "temperature": 0,
                "responseMimeType": "application/json",
                "responseJsonSchema": schema,
            },
        }
        # The key goes into a header, never into the URL (URLs end up in logs).
        response = self._http.post(
            GEMINI_URL.format(model=self._model),
            json=body,
            headers={"x-goog-api-key": self._api_key},
        )
        self._raise_for_status(response)
        data = response.json()
        candidates = data.get("candidates") or []
        if not candidates:
            reason = (data.get("promptFeedback") or {}).get("blockReason", "no candidates")
            raise LLMError(f"{self.model_id}: empty answer ({reason})")
        parts = (candidates[0].get("content") or {}).get("parts") or []
        # Models that "think" may return thought parts before the answer.
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        if not text.strip():
            reason = candidates[0].get("finishReason", "unknown")
            raise LLMError(f"{self.model_id}: empty answer (finishReason={reason})")
        return text
