"""
llm_deepseek.py — DeepSeek API client with multi-turn conversation history.

Features
--------
* Maintains a rolling conversation window (``MAX_HISTORY_TURNS``).
* Caps response length with ``MAX_TOKENS`` to keep latency low on Pi Zero.
* Retries transient HTTP/network errors with exponential back-off.
* Validates that an API key is configured before the first call.

API reference:
    https://platform.deepseek.com/api-docs/

Request format (OpenAI-compatible):
    POST https://api.deepseek.com/v1/chat/completions
    Authorization: Bearer <DEEPSEEK_API_KEY>
    Content-Type: application/json
    {
        "model": "deepseek-chat",
        "messages": [
            {"role": "system",  "content": "You are a helpful robot ..."},
            {"role": "user",    "content": "What time is it?"},
            {"role": "assistant","content": "I don't have a clock ..."},
            {"role": "user",    "content": "Tell me a joke."}
        ],
        "max_tokens": 256,
        "temperature": 0.7
    }

Usage:
    from robot_assistant.llm_deepseek import DeepSeekLLM
    llm = DeepSeekLLM()
    reply = llm.chat("What is the capital of France?")
    llm.reset_history()   # start a fresh conversation
"""

import time
from typing import Optional

import requests

from robot_assistant import config
from robot_assistant.logger import get_logger

log = get_logger(__name__)

# HTTP session — reused across calls to benefit from keep-alive.
_session = requests.Session()


class DeepSeekLLM:
    """Conversational LLM client for the DeepSeek API.

    Parameters
    ----------
    api_key:      DeepSeek API key.  Defaults to ``config.DEEPSEEK_API_KEY``.
    api_url:      API endpoint.      Defaults to ``config.DEEPSEEK_API_URL``.
    model:        Model name.        Defaults to ``config.DEEPSEEK_MODEL``.
    max_history_turns:
        Maximum number of user/assistant exchange *pairs* to retain.
        Older turns are dropped to limit both RAM and token usage.
    max_tokens:   Maximum response tokens.  Defaults to ``config.MAX_TOKENS``.
    temperature:  Sampling temperature (0 = deterministic, 1 = creative).
    system_prompt:
        Injected as the first ``system`` message in every request.
    """

    def __init__(
        self,
        api_key: str = "",
        api_url: str = "",
        model: str = "",
        max_history_turns: int = 0,
        max_tokens: int = 0,
        temperature: float = 0.7,
        system_prompt: str = "",
    ) -> None:
        self._api_key = api_key or config.DEEPSEEK_API_KEY
        self._api_url = api_url or config.DEEPSEEK_API_URL
        self._model = model or config.DEEPSEEK_MODEL
        self._max_history_turns = max_history_turns or config.MAX_HISTORY_TURNS
        self._max_tokens = max_tokens or config.MAX_TOKENS
        self._temperature = temperature
        self._system_prompt = system_prompt or config.SYSTEM_PROMPT

        # Conversation history: list of {"role": ..., "content": ...} dicts.
        # System message is NOT stored here — it's prepended on each request.
        self._history: list[dict] = []

        if not self._api_key:
            log.warning(
                "DEEPSEEK_API_KEY is not set.  "
                "LLM calls will fail until the key is provided."
            )

        log.info(
            "DeepSeekLLM ready.  Model: %s, max_tokens: %d, history_turns: %d.",
            self._model,
            self._max_tokens,
            self._max_history_turns,
        )

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def chat(self, user_message: str) -> str:
        """Send *user_message* to DeepSeek and return the assistant's reply.

        The message is appended to the rolling conversation history.
        On error, an apologetic fallback string is returned so the robot
        can respond gracefully rather than go silent.

        Parameters
        ----------
        user_message: The user's transcribed speech text.

        Returns
        -------
        str: The assistant reply text.
        """
        if not user_message.strip():
            return "I didn't catch that. Could you repeat?"

        if not self._api_key:
            return "I'm not configured with an API key. Please check the setup."

        # Append the user turn.
        self._history.append({"role": "user", "content": user_message})
        self._trim_history()

        payload = {
            "model": self._model,
            "messages": self._build_messages(),
            "max_tokens": self._max_tokens,
            "temperature": self._temperature,
        }

        try:
            data = self._request_with_retry(payload)
        except Exception as exc:
            log.error("DeepSeek request failed: %s", exc)
            # Remove the user turn we added so the history stays consistent.
            self._history.pop()
            return "Sorry, I had trouble reaching the language model. Please try again."

        reply = (
            data.get("choices", [{}])[0]
            .get("message", {})
            .get("content", "")
            .strip()
        )

        if not reply:
            log.warning("DeepSeek returned an empty response: %s", data)
            self._history.pop()
            return "I received an empty response. Please try again."

        # Append the assistant turn.
        self._history.append({"role": "assistant", "content": reply})

        usage = data.get("usage", {})
        log.info(
            "DeepSeek reply (%d prompt / %d completion tokens): '%s'",
            usage.get("prompt_tokens", 0),
            usage.get("completion_tokens", 0),
            reply[:80] + ("..." if len(reply) > 80 else ""),
        )
        return reply

    def reset_history(self) -> None:
        """Discard the conversation history to start a fresh session."""
        self._history.clear()
        log.info("Conversation history cleared.")

    @property
    def history(self) -> list[dict]:
        """Read-only view of the current conversation history."""
        return list(self._history)

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _build_messages(self) -> list[dict]:
        """Combine the system prompt with the rolling history."""
        messages = [{"role": "system", "content": self._system_prompt}]
        messages.extend(self._history)
        return messages

    def _trim_history(self) -> None:
        """Drop oldest turns when history exceeds MAX_HISTORY_TURNS pairs.

        Each "turn" = one user message + one assistant message = 2 entries.
        We keep at most ``_max_history_turns * 2`` entries.
        """
        max_entries = self._max_history_turns * 2
        if len(self._history) > max_entries:
            removed = len(self._history) - max_entries
            self._history = self._history[removed:]
            log.debug("Trimmed %d old history entries.", removed)

    def _request_with_retry(
        self,
        payload: dict,
        retries: int = 0,
    ) -> dict:
        """POST *payload* to the API; retry transient errors with back-off.

        Parameters
        ----------
        payload: JSON-serialisable request body.
        retries: Override retry count; defaults to ``config.LLM_RETRIES``.

        Returns
        -------
        dict: Parsed JSON response body.

        Raises
        ------
        RuntimeError: If all retries are exhausted.
        """
        retries = retries or config.LLM_RETRIES
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

        last_exc: Optional[Exception] = None
        for attempt in range(1, retries + 1):
            try:
                log.debug("DeepSeek API request (attempt %d/%d).", attempt, retries)
                resp = _session.post(
                    self._api_url,
                    json=payload,
                    headers=headers,
                    timeout=config.LLM_TIMEOUT,
                )

                # Surface API-level errors clearly.
                if resp.status_code == 401:
                    raise RuntimeError("DeepSeek API key is invalid or missing.")
                if resp.status_code == 429:
                    raise RuntimeError("DeepSeek rate limit exceeded.")
                if resp.status_code >= 500:
                    raise RuntimeError(
                        f"DeepSeek server error: HTTP {resp.status_code}"
                    )

                resp.raise_for_status()
                return resp.json()

            except (requests.ConnectionError, requests.Timeout) as exc:
                last_exc = exc
                wait = 2 ** (attempt - 1)  # 1 s, 2 s, 4 s …
                log.warning(
                    "Network error on attempt %d/%d: %s.  Retrying in %d s.",
                    attempt, retries, exc, wait,
                )
                time.sleep(wait)

            except RuntimeError:
                # Non-retryable API errors.
                raise

            except Exception as exc:
                last_exc = exc
                log.warning("Unexpected error on attempt %d/%d: %s.", attempt, retries, exc)
                time.sleep(1)

        raise RuntimeError(
            f"DeepSeek API unreachable after {retries} attempts. "
            f"Last error: {last_exc}"
        )
