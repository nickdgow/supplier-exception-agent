"""The writing model: OpenAI or Google, never Claude (PRD §11).

The agent runs on Claude. If Claude also wrote the test emails, the agent would be graded on its
own model family's style, which inflates accuracy. So the writer must be another family.
The API key is read from the environment and never logged.
"""

import http.client
import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from typing import Protocol

from evals.emailgen.prompt import SYSTEM

Post = Callable[[str, dict[str, str], dict], dict]


class Writer(Protocol):
    provider: str
    model: str  # the model we asked for
    served_model: str | None  # the model the provider says answered the last request

    def write(self, prompt: str) -> str: ...


def _post_json(url: str, headers: dict[str, str], body: dict) -> dict:
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    # Generous: larger models can take minutes to write one email.
    with urllib.request.urlopen(request, timeout=600) as response:
        return json.loads(response.read())


# Worth retrying: rate limits and an overloaded or briefly failing service.
_RETRYABLE = {429, 500, 502, 503, 504}
# A provider asking for a longer wait than this has hit a cap (e.g. a free tier's daily limit):
# stop and say so instead of retrying for minutes.
MAX_WAIT_SECONDS = 300


class QuotaExhausted(RuntimeError):
    """The provider's quota is used up for longer than is worth waiting."""


def _requested_wait(exc: urllib.error.HTTPError) -> float | None:
    """Seconds the provider asks us to wait, from Google's RetryInfo or a Retry-After header."""
    try:
        details = json.loads(exc.read() or b"{}").get("error", {}).get("details", [])
    except (ValueError, AttributeError):
        details = []
    for detail in details:
        if str(detail.get("retryDelay", "")).endswith("s"):
            return float(detail["retryDelay"][:-1])
    header = exc.headers.get("Retry-After") if exc.headers else None
    return float(header) if header and header.isdigit() else None


def with_retries(
    post: Post, *, attempts: int = 5, first_wait: float = 15.0, sleep=time.sleep
) -> Post:
    """Retry rate limits, overload, timeouts and dropped connections with growing waits.

    Fail at once on a request error (bad key, unknown model): retrying won't fix it."""

    def retrying(url: str, headers: dict[str, str], body: dict) -> dict:
        for attempt in range(attempts):
            try:
                return post(url, headers, body)
            except urllib.error.HTTPError as exc:
                if exc.code not in _RETRYABLE:
                    raise
                wait = _requested_wait(exc) if exc.code == 429 else None
                if wait is not None and wait > MAX_WAIT_SECONDS:
                    raise QuotaExhausted(
                        f"the provider's quota is used up; it can be retried in about "
                        f"{wait / 3600:.1f} hours. Drafts written so far are kept."
                    ) from exc
                if attempt == attempts - 1:
                    raise
            except (
                TimeoutError,
                ConnectionError,
                http.client.HTTPException,
                urllib.error.URLError,
            ):
                # Slow, dropped or refused connections are transient (HTTPError, a request
                # error, is handled above and never reaches here).
                if attempt == attempts - 1:
                    raise
            wait = first_wait * 2**attempt
            print(f"  provider busy or slow; retrying in {wait:.0f}s", flush=True)
            sleep(wait)
        raise AssertionError("unreachable")

    return retrying


class OpenAIWriter:
    provider = "openai"

    def __init__(self, *, model: str, api_key: str, post: Post = _post_json) -> None:
        self.model, self._key, self._post = model, api_key, post
        self.served_model: str | None = None

    def write(self, prompt: str) -> str:
        data = self._post(
            "https://api.openai.com/v1/chat/completions",
            {"Authorization": f"Bearer {self._key}"},
            {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": SYSTEM},
                    {"role": "user", "content": prompt},
                ],
            },
        )
        self.served_model = data.get("model")
        return data["choices"][0]["message"]["content"]


class GoogleWriter:
    provider = "google"

    def __init__(self, *, model: str, api_key: str, post: Post = _post_json) -> None:
        self.model, self._key, self._post = model, api_key, post
        self.served_model: str | None = None

    def write(self, prompt: str) -> str:
        data = self._post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent",
            {"x-goog-api-key": self._key},
            {
                "systemInstruction": {"parts": [{"text": SYSTEM}]},
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            },
        )
        self.served_model = data.get("modelVersion")
        return "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])


_WRITERS = {"openai": (OpenAIWriter, "OPENAI_API_KEY"), "google": (GoogleWriter, "GOOGLE_API_KEY")}


def writer_from_env(env: Mapping[str, str]) -> Writer:
    provider = env.get("EMAIL_WRITER_PROVIDER", "").strip().lower()
    if provider in ("anthropic", "claude"):
        raise ValueError(
            "the email writer must be a different model family from the agent (Claude): "
            "set EMAIL_WRITER_PROVIDER to openai or google"
        )
    if provider not in _WRITERS:
        raise ValueError("set EMAIL_WRITER_PROVIDER to openai or google")
    cls, key_name = _WRITERS[provider]
    for name in ("EMAIL_WRITER_MODEL", key_name):
        if not env.get(name, "").strip():
            raise ValueError(f"{name} is not set")
    return cls(
        model=env["EMAIL_WRITER_MODEL"].strip(),
        api_key=env[key_name].strip(),
        post=with_retries(_post_json),
    )
