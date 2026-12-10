"""Single gateway to the AI provider. Nothing else in the app imports an AI SDK.

Providers (selected by AI_PROVIDER, see get_ai()):
- GeminiService  - Google Gemini through the official Google Gen AI SDK (`google-genai`).
- AIService      - OpenAI (kept under its original name; existing code and tests use it).

Every provider offers the same three methods, so callers (intent detection, chat replies, memory
extraction, check-in classification, schedule import, productivity feedback) never depend on a provider:
    is_available() -> bool
    chat_text(system_prompt, messages, temperature, max_tokens) -> str
    chat_json(system_prompt, messages, schema_hint, temperature, max_tokens) -> dict
`messages` use the neutral shape [{"role": "user"|"assistant", "content": "..."}].

- API keys come from config (env), are never logged and never returned to clients.
- SDK errors become AIServiceError with a safe message, an HTTP status, the public code AI_QUOTA_EXCEEDED
  or AI_SERVICE_ERROR, and details.reason (not_configured, auth_failed, model_invalid, quota_exceeded,
  rate_limited, timeout, unavailable, bad_response), so the chat falls back to database/rule answers.
- Circuit breakers: after "quota exhausted" the provider is skipped for 10 minutes, after a timeout or
  connection failure for 1 minute, after an invalid key/model until the process restarts (config error),
  so fallback answers return immediately instead of waiting on a failing API.
- `get_ai()` returns a process-wide instance; tests replace `_instance` with a fake.
"""
import json
import logging
import time

from flask import current_app

from ..utils.errors import AIServiceError

# Public error codes are unchanged for API clients (the frontend relies on them): AI_QUOTA_EXCEEDED for an
# exhausted quota, AI_SERVICE_ERROR for everything else. The exact cause is in details.reason and the log.
REASONS = ("not_configured", "auth_failed", "model_invalid", "quota_exceeded", "rate_limited", "timeout",
           "unavailable", "bad_response")


def _ai_error(message: str, status: int = 503, reason: str = "unavailable") -> AIServiceError:
    code = "AI_QUOTA_EXCEEDED" if reason == "quota_exceeded" else "AI_SERVICE_ERROR"
    return AIServiceError(message, details={"reason": reason}, status=status, code=code)

log = logging.getLogger(__name__)

_instance = None

PROVIDERS = ("gemini", "openai")


class _BaseAI:
    provider = "base"
    QUOTA_COOLDOWN_SECONDS = 600
    OUTAGE_COOLDOWN_SECONDS = 60

    def __init__(self, model: str | None):
        self.model = model
        self._client = None
        # Circuit breaker: after "no credits", skip the provider for a while so database-backed fallback
        # answers return immediately instead of waiting on retried 429s.
        self._quota_blocked_until = 0.0
        # Short breaker for timeouts / connection failures: the next call in the same request (and the
        # next requests for a minute) use the offline fallback instead of waiting for another timeout.
        self._outage_until = 0.0
        # Configuration error (bad key / unknown model): no call can succeed until the config is fixed.
        self._config_error: AIServiceError | None = None

    # ------------------------------------------------------------ state
    def is_available(self) -> bool:
        return (self._client is not None and self._config_error is None and not self.quota_blocked()
                and not self.outage())

    def quota_blocked(self) -> bool:
        return time.monotonic() < self._quota_blocked_until

    def outage(self) -> bool:
        return time.monotonic() < self._outage_until

    def _trip_outage(self) -> None:
        self._outage_until = time.monotonic() + self.OUTAGE_COOLDOWN_SECONDS
        log.warning("%s unreachable or timing out; using offline answers for %d s", self.provider,
                    self.OUTAGE_COOLDOWN_SECONDS)

    def _trip_quota(self) -> None:
        self._quota_blocked_until = time.monotonic() + self.QUOTA_COOLDOWN_SECONDS
        log.error("%s quota exhausted (check billing/limits); skipping AI calls for %d s", self.provider,
                  self.QUOTA_COOLDOWN_SECONDS)

    def describe(self) -> dict:
        """Safe status for /health (never the key)."""
        return {"provider": self.provider, "model": self.model, "configured": self._client is not None,
                "available": self.is_available(),
                "state": ("not_configured" if self._client is None else "config_error" if self._config_error
                          else "quota_exhausted" if self.quota_blocked() else "unreachable" if self.outage()
                          else "ok")}

    def _guard(self) -> None:
        if not self._client:
            raise _ai_error(f"AI service is not configured ({self.provider}).", status=503,
                                 reason="not_configured")
        if self._config_error is not None:
            raise self._config_error
        if self.quota_blocked():
            raise _ai_error("AI service quota exhausted. Please check the AI provider account.",
                                 status=503, reason="quota_exceeded")
        if self.outage():
            raise _ai_error("AI service is temporarily unreachable.", status=503, reason="unavailable")

    # ------------------------------------------------------------ public API
    def _complete(self, system_prompt: str, messages: list[dict], json_mode: bool, temperature: float,
                  max_tokens: int) -> str:
        raise NotImplementedError

    def chat_text(self, system_prompt: str, messages: list[dict], temperature: float = 0.6,
                  max_tokens: int = 700) -> str:
        return self._complete(system_prompt, messages, False, temperature, max_tokens)

    def chat_json(self, system_prompt: str, messages: list[dict], schema_hint: str | None = None,
                  temperature: float = 0.0, max_tokens: int = 1500) -> dict:
        prompt = system_prompt + "\nRespond ONLY with a single valid JSON object."
        if schema_hint:
            prompt += f"\nJSON schema: {schema_hint}"
        raw = self._complete(prompt, messages, True, temperature, max_tokens)
        try:
            data = json.loads(_strip_fences(raw))
        except json.JSONDecodeError:
            raise _ai_error("AI service returned malformed JSON.", status=502, reason="bad_response")
        if not isinstance(data, dict):
            raise _ai_error("AI service returned unexpected JSON.", status=502, reason="bad_response")
        return data


def _strip_fences(raw: str) -> str:
    """Some models wrap JSON in ```json fences even in JSON mode."""
    s = raw.strip()
    if s.startswith("```"):
        s = s.split("\n", 1)[1] if "\n" in s else ""
        if s.rstrip().endswith("```"):
            s = s.rstrip()[:-3]
    return s.strip()


# ================================================================ OpenAI

class AIService(_BaseAI):
    """OpenAI provider (original class name kept for compatibility)."""
    provider = "openai"

    def __init__(self, api_key: str | None, model: str, timeout: float = 30.0):
        super().__init__(model)
        if api_key:
            from openai import OpenAI

            # One retry at most: a chat turn may make two calls, and the whole request must finish
            # well inside the gunicorn worker timeout.
            self._client = OpenAI(api_key=api_key, timeout=timeout, max_retries=1)

    def _complete(self, system_prompt: str, messages: list[dict], json_mode: bool, temperature: float,
                  max_tokens: int) -> str:
        self._guard()
        import openai

        kwargs = {"model": self.model, "messages": [{"role": "system", "content": system_prompt}, *messages],
                  "temperature": temperature, "max_tokens": max_tokens}
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        try:
            resp = self._client.chat.completions.create(**kwargs)
        except openai.AuthenticationError:
            log.error("OpenAI authentication failed (check OPENAI_API_KEY)")
            raise _ai_error("AI service authentication failed.", status=502, reason="auth_failed")
        except openai.RateLimitError as exc:
            if getattr(exc, "code", None) == "insufficient_quota" or "credit" in str(exc).lower():
                self._trip_quota()
                raise _ai_error("AI service quota exhausted. Please check the OpenAI account billing.",
                                     status=503, reason="quota_exceeded")
            log.warning("OpenAI rate limit hit")
            raise _ai_error("AI service is busy (rate limit). Please try again shortly.", status=503,
                                 reason="rate_limited")
        except openai.APITimeoutError:
            self._trip_outage()
            raise _ai_error("AI service timed out. Please try again.", status=504, reason="timeout")
        except openai.APIConnectionError:
            self._trip_outage()
            raise _ai_error("Could not reach the AI service.", status=503, reason="unavailable")
        except openai.APIError as exc:
            log.error("OpenAI API error: %s", exc.__class__.__name__)
            raise _ai_error("AI service returned an error.", status=502, reason="bad_response")
        content = (resp.choices[0].message.content or "").strip() if resp.choices else ""
        if not content:
            raise _ai_error("AI service returned an empty response.", status=502, reason="bad_response")
        return content


# ================================================================ Gemini

class GeminiService(_BaseAI):
    """Google Gemini through the official Google Gen AI SDK (google-genai)."""
    provider = "gemini"

    def __init__(self, api_key: str | None, model: str | None, timeout: float = 30.0):
        super().__init__(model)
        self.timeout = timeout
        if api_key and not model:
            # Never guess a model name: `flask --app app ai check` lists the models this key can use.
            log.error("GEMINI_MODEL is not set; Gemini is disabled. Run `flask --app app ai check` to list "
                      "the models available to GEMINI_API_KEY.")
            return
        if api_key:
            from google import genai
            from google.genai import types

            # The SDK timeout is in milliseconds. One attempt only (no SDK retries): a chat turn may make
            # several AI calls and must finish well inside the gunicorn worker timeout; failures fall back.
            self._client = genai.Client(api_key=api_key, http_options=types.HttpOptions(
                timeout=int(timeout * 1000), retry_options=types.HttpRetryOptions(attempts=1)))

    @staticmethod
    def _contents(messages: list[dict]):
        """Neutral chat history -> Gemini contents (roles: user / model). Consecutive turns with the same
        role are merged, and the conversation must start with a user turn."""
        from google.genai import types

        turns: list[tuple[str, list[str]]] = []
        for m in messages:
            text = str(m.get("content") or "").strip()
            if not text:
                continue
            role = "model" if m.get("role") == "assistant" else "user"
            if turns and turns[-1][0] == role:
                turns[-1][1].append(text)
            else:
                turns.append((role, [text]))
        while turns and turns[0][0] != "user":
            turns.pop(0)
        return [types.Content(role=r, parts=[types.Part(text="\n\n".join(t))]) for r, t in turns]

    def _config(self, system_prompt: str, json_mode: bool, temperature: float, max_tokens: int):
        from google.genai import types

        cfg = {"system_instruction": system_prompt, "temperature": temperature, "max_output_tokens": max_tokens}
        if json_mode:
            cfg["response_mime_type"] = "application/json"
        return types.GenerateContentConfig(**cfg)

    def _complete(self, system_prompt: str, messages: list[dict], json_mode: bool, temperature: float,
                  max_tokens: int) -> str:
        self._guard()
        import httpx2
        from google.genai import errors

        contents = self._contents(messages)
        if not contents:
            raise _ai_error("Nothing to send to the AI service.", status=400, reason="bad_response")
        try:
            resp = self._client.models.generate_content(
                model=self.model, contents=contents, config=self._config(system_prompt, json_mode, temperature, max_tokens))
        except errors.APIError as exc:
            raise self._map_api_error(exc)
        except httpx2.TimeoutException:
            self._trip_outage()
            raise _ai_error("AI service timed out. Please try again.", status=504, reason="timeout")
        except httpx2.TransportError:
            self._trip_outage()
            raise _ai_error("Could not reach the AI service.", status=503, reason="unavailable")
        text = self._text(resp)
        if not text:
            reason = self._finish_reason(resp)
            log.warning("Gemini returned no text (finish_reason=%s)", reason)
            raise _ai_error("AI service returned an empty response.", status=502, reason="bad_response")
        return text

    @staticmethod
    def _text(resp) -> str:
        try:
            return (resp.text or "").strip()
        except (ValueError, AttributeError):  # blocked / no candidates
            return ""

    @staticmethod
    def _finish_reason(resp) -> str | None:
        try:
            return str(resp.candidates[0].finish_reason) if resp.candidates else "NO_CANDIDATES"
        except (AttributeError, IndexError, TypeError):
            return None

    def _map_api_error(self, exc) -> AIServiceError:
        code, status = getattr(exc, "code", None), str(getattr(exc, "status", "") or "")
        message = str(getattr(exc, "message", "") or "").lower()
        if code == 429 or status == "RESOURCE_EXHAUSTED":
            if "quota" in message or "billing" in message or "exhaust" in message:
                self._trip_quota()
                return _ai_error("AI service quota exhausted. Please check the Gemini API plan/limits.",
                                      status=503, reason="quota_exceeded")
            log.warning("Gemini rate limit hit")
            return _ai_error("AI service is busy (rate limit). Please try again shortly.", status=503,
                                  reason="rate_limited")
        if code == 404 or status == "NOT_FOUND":
            log.error("Gemini model '%s' was not found for this API key (check GEMINI_MODEL)", self.model)
            self._config_error = _ai_error("AI service is misconfigured (model not available).", status=502,
                                                reason="model_invalid")
            return self._config_error
        if code in (401, 403) or status in ("UNAUTHENTICATED", "PERMISSION_DENIED") or (
                code == 400 and ("api key" in message or "api_key" in message)):
            log.error("Gemini authentication failed (check GEMINI_API_KEY)")
            self._config_error = _ai_error("AI service authentication failed.", status=502, reason="auth_failed")
            return self._config_error
        if code == 504 or status == "DEADLINE_EXCEEDED":
            self._trip_outage()
            return _ai_error("AI service timed out. Please try again.", status=504, reason="timeout")
        if code and code >= 500:
            self._trip_outage()
            log.error("Gemini server error %s (%s)", code, status)
            return _ai_error("AI service is temporarily unavailable.", status=503, reason="unavailable")
        log.error("Gemini API error %s (%s)", code, status)
        return _ai_error("AI service returned an error.", status=502, reason="bad_response")

    # ------------------------------------------------------------ model verification (CLI / health checks)
    def available_models(self) -> list[dict]:
        """Models this API key can use for text generation (calls the API)."""
        if not self._client:
            raise _ai_error("Gemini is not configured.", status=503, reason="not_configured")
        out = []
        for m in self._client.models.list():
            actions = getattr(m, "supported_actions", None) or []
            if "generateContent" in actions:
                out.append({"name": (m.name or "").removeprefix("models/"), "display_name": m.display_name,
                            "input_token_limit": m.input_token_limit, "output_token_limit": m.output_token_limit,
                            "thinking": getattr(m, "thinking", None)})
        return out


# ================================================================ selection

def provider_name(cfg) -> str:
    """AI_PROVIDER if set; otherwise Gemini when a Gemini key is configured, else OpenAI."""
    name = (cfg.get("AI_PROVIDER") or "").strip().lower()
    if name in PROVIDERS:
        return name
    if name:
        log.error("Unknown AI_PROVIDER '%s' (use one of %s); falling back to automatic selection", name, PROVIDERS)
    return "gemini" if cfg.get("GEMINI_API_KEY") else "openai"


def build_ai(cfg):
    if provider_name(cfg) == "gemini":
        return GeminiService(cfg.get("GEMINI_API_KEY"), cfg.get("GEMINI_MODEL"), cfg.get("GEMINI_TIMEOUT_SECONDS", 25))
    return AIService(cfg.get("OPENAI_API_KEY"), cfg.get("OPENAI_MODEL"), cfg.get("OPENAI_TIMEOUT_SECONDS", 30))


def get_ai():
    global _instance
    if _instance is None:
        _instance = build_ai(current_app.config)
        log.info("AI provider: %s (model %s, configured=%s)", _instance.provider, _instance.model,
                 _instance._client is not None)
    return _instance
