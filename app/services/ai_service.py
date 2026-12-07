"""Single gateway to the OpenAI API. Nothing else in the app imports `openai`.

- API key comes from config (env), never logged or returned.
- SDK errors are mapped to AIServiceError (HTTP 503) with safe messages.
- `get_ai()` returns a process-wide instance; tests replace `_instance` with a fake.
"""
import json
import logging

from flask import current_app

from ..utils.errors import AIServiceError

log = logging.getLogger(__name__)

_instance = None


class AIService:
    def __init__(self, api_key: str | None, model: str, timeout: float = 30.0):
        self.model = model
        self._client = None
        if api_key:
            from openai import OpenAI

            # One retry at most: a chat turn may make two calls, and the whole request must finish
            # well inside the gunicorn worker timeout.
            self._client = OpenAI(api_key=api_key, timeout=timeout, max_retries=1)
        # Circuit breaker: after "no credits", skip OpenAI for a while so database-backed fallback
        # answers return immediately instead of waiting ~3 s per call on retried 429s.
        self._quota_blocked_until = 0.0
        # Short breaker for timeouts / connection failures: the next call in the same request (and the
        # next requests for a minute) use the offline fallback instead of waiting for another timeout.
        self._outage_until = 0.0

    QUOTA_COOLDOWN_SECONDS = 600
    OUTAGE_COOLDOWN_SECONDS = 60

    def is_available(self) -> bool:
        return self._client is not None and not self.quota_blocked() and not self.outage()

    def quota_blocked(self) -> bool:
        import time
        return time.monotonic() < self._quota_blocked_until

    def outage(self) -> bool:
        import time
        return time.monotonic() < self._outage_until

    def _trip_outage(self) -> None:
        import time
        self._outage_until = time.monotonic() + self.OUTAGE_COOLDOWN_SECONDS
        log.warning("OpenAI unreachable or timing out; using offline answers for %d s", self.OUTAGE_COOLDOWN_SECONDS)

    def _complete(self, messages: list[dict], json_mode: bool, temperature: float, max_tokens: int) -> str:
        if not self._client:
            raise AIServiceError("AI service is not configured. Set OPENAI_API_KEY in .env.")
        if self.quota_blocked():
            raise AIServiceError("AI service quota exhausted. Please check the OpenAI account billing.",
                                 status=503, code="AI_QUOTA_EXCEEDED")
        if self.outage():
            raise AIServiceError("AI service is temporarily unreachable.", status=503)
        import openai

        kwargs = {"model": self.model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        try:
            resp = self._client.chat.completions.create(**kwargs)
        except openai.AuthenticationError:
            log.error("OpenAI authentication failed (check OPENAI_API_KEY)")
            raise AIServiceError("AI service authentication failed.", status=502)
        except openai.RateLimitError as exc:
            if getattr(exc, "code", None) == "insufficient_quota" or "credit" in str(exc).lower():
                import time
                self._quota_blocked_until = time.monotonic() + self.QUOTA_COOLDOWN_SECONDS
                log.error("OpenAI quota exhausted (check billing/credits); skipping AI calls for %d s",
                          self.QUOTA_COOLDOWN_SECONDS)
                raise AIServiceError("AI service quota exhausted. Please check the OpenAI account billing.",
                                     status=503, code="AI_QUOTA_EXCEEDED")
            log.warning("OpenAI rate limit hit")
            raise AIServiceError("AI service is busy (rate limit). Please try again shortly.", status=503)
        except openai.APITimeoutError:
            self._trip_outage()
            raise AIServiceError("AI service timed out. Please try again.", status=504)
        except openai.APIConnectionError:
            self._trip_outage()
            raise AIServiceError("Could not reach the AI service.", status=503)
        except openai.APIError as exc:
            log.error("OpenAI API error: %s", exc.__class__.__name__)
            raise AIServiceError("AI service returned an error.", status=502)
        content = (resp.choices[0].message.content or "").strip() if resp.choices else ""
        if not content:
            raise AIServiceError("AI service returned an empty response.", status=502)
        return content

    def chat_text(self, system_prompt: str, messages: list[dict], temperature: float = 0.6,
                  max_tokens: int = 700) -> str:
        return self._complete([{"role": "system", "content": system_prompt}, *messages], False, temperature,
                              max_tokens)

    def chat_json(self, system_prompt: str, messages: list[dict], schema_hint: str | None = None,
                  temperature: float = 0.0, max_tokens: int = 1500) -> dict:
        prompt = system_prompt + "\nRespond ONLY with a single valid JSON object."
        if schema_hint:
            prompt += f"\nJSON schema: {schema_hint}"
        raw = self._complete([{"role": "system", "content": prompt}, *messages], True, temperature, max_tokens)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            raise AIServiceError("AI service returned malformed JSON.", status=502)
        if not isinstance(data, dict):
            raise AIServiceError("AI service returned unexpected JSON.", status=502)
        return data


def get_ai():
    global _instance
    if _instance is None:
        cfg = current_app.config
        _instance = AIService(cfg.get("OPENAI_API_KEY"), cfg.get("OPENAI_MODEL"), cfg.get("OPENAI_TIMEOUT_SECONDS", 30))
    return _instance
