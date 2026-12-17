"""The writing model: OpenAI or Google, never Claude (PRD §11).

The agent runs on Claude. If Claude also wrote the test emails, the agent would be graded on its
own model family's style, which inflates accuracy. So the writer must be another family.
The API key is read from the environment and never logged.
"""

import json
import urllib.request
from collections.abc import Callable, Mapping
from typing import Protocol

from evals.emailgen.prompt import SYSTEM

Post = Callable[[str, dict[str, str], dict], dict]


class Writer(Protocol):
    provider: str
    model: str

    def write(self, prompt: str) -> str: ...


def _post_json(url: str, headers: dict[str, str], body: dict) -> dict:
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.loads(response.read())


class OpenAIWriter:
    provider = "openai"

    def __init__(self, *, model: str, api_key: str, post: Post = _post_json) -> None:
        self.model, self._key, self._post = model, api_key, post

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
        return data["choices"][0]["message"]["content"]


class GoogleWriter:
    provider = "google"

    def __init__(self, *, model: str, api_key: str, post: Post = _post_json) -> None:
        self.model, self._key, self._post = model, api_key, post

    def write(self, prompt: str) -> str:
        data = self._post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent",
            {"x-goog-api-key": self._key},
            {
                "systemInstruction": {"parts": [{"text": SYSTEM}]},
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            },
        )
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
    return cls(model=env["EMAIL_WRITER_MODEL"].strip(), api_key=env[key_name].strip())
