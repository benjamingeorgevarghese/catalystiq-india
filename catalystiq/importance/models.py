"""Where AI answers come from: a small interface, so the model can be switched later without touching the
runner, the output checks or the database.

Only one kind of model exists today: a model served by Ollama on this Mac. The client is local-only:

* it talks to a loopback address (127.0.0.1, localhost or ::1) and refuses any other host, and it ignores
  proxy settings, so a filing's text never leaves the machine;
* it refuses Ollama's cloud models (names containing "cloud"), which run off the Mac and need an account;
* it never downloads a model (it never calls /api/pull) and never sends a key. A missing model is reported
  with the command the person can run themselves.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Protocol
from urllib.parse import urlsplit

import requests

DEFAULT_URL = "http://127.0.0.1:11434"
DEFAULT_MODEL = "qwen3:4b-instruct-2507-q4_K_M"
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
# temperature 0 and a fixed seed: the same model, runtime and prompt give the same answer again
SETTINGS = {"temperature": 0, "seed": 20261219, "num_ctx": 4096, "num_predict": 600}
KEEP_ALIVE = "10m"
TIMEOUT = (5, 300)                       # seconds: to connect, and to wait for one answer


class InferenceError(Exception):
    """The model could not give an answer. `kind` says why, in a word the runner and the tests rely on:

    not_running    nothing answers at the local address (Ollama is not open)
    model_missing  the model is not on this Mac
    refused        the address or the model name is not local-only
    timeout        no answer in time
    truncated      the answer was cut off at the length limit
    http_error     the server returned an error
    bad_reply      the server's reply was not what its API promises
    """

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True)
class ModelInfo:
    provider: str
    name: str
    digest: str
    runtime_version: str
    settings: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Reply:
    text: str
    prompt_tokens: int | None = None
    output_tokens: int | None = None
    seconds: float | None = None


class Model(Protocol):
    def info(self) -> ModelInfo: ...

    def generate(self, system: str, user: str, schema: dict, retry: tuple[str, str] | None = None) -> Reply:
        """`retry`, when given, is (the rejected reply, a correction) to send after the first exchange."""
        ...


def check_local_url(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme != "http" or (parts.hostname or "") not in LOOPBACK_HOSTS:
        raise InferenceError("refused", f"only a model on this Mac may be used; {url!r} is not a local address "
                                        "(use http://127.0.0.1:11434)")
    return url.rstrip("/")


def check_local_model(name: str) -> str:
    if not name or "cloud" in name.lower():
        raise InferenceError("refused", f"{name!r} is not a local model; cloud models run off this Mac and are "
                                        "not used here")
    return name


class OllamaModel:
    """A model served by the Ollama app on this Mac."""

    provider = "ollama"

    def __init__(self, name: str = DEFAULT_MODEL, url: str | None = None, *, session=None, timeout=TIMEOUT):
        self.name = check_local_model(name)
        self.url = check_local_url(url or os.environ.get("CATALYSTIQ_OLLAMA_URL") or DEFAULT_URL)
        self.session = session or requests.Session()
        self.session.trust_env = False   # no proxies: requests go straight to the local address
        self.timeout = timeout
        self._think = None               # whether the model has a thinking mode to switch off

    def _call(self, method: str, path: str, body: dict | None = None) -> dict:
        try:
            r = self.session.request(method, self.url + path, json=body, timeout=self.timeout)
        except requests.exceptions.Timeout as exc:
            raise InferenceError("timeout", f"no answer from the model within {self.timeout[1]} s") from exc
        except requests.exceptions.ConnectionError as exc:
            raise InferenceError("not_running", f"nothing answers at {self.url}: open the Ollama app first") from exc
        if r.status_code == 404 and path in ("/api/chat", "/api/show"):
            raise InferenceError("model_missing", self._missing())
        if r.status_code >= 400:
            raise InferenceError("http_error", f"the model server returned {r.status_code}: {r.text[:200]}")
        try:
            data = r.json()
        except ValueError as exc:
            raise InferenceError("bad_reply", "the model server's reply was not JSON") from exc
        if not isinstance(data, dict):
            raise InferenceError("bad_reply", "the model server's reply was not a JSON object")
        return data

    def _missing(self) -> str:
        return (f"the model {self.name} is not on this Mac. To download it yourself, run: ollama pull {self.name} "
                "(this program never downloads models)")

    def info(self) -> ModelInfo:
        version = str(self._call("GET", "/api/version").get("version") or "unknown")
        models = self._call("GET", "/api/tags").get("models") or []
        found = next((m for m in models if self.name in (m.get("name"), m.get("model"))), None)
        if not found:
            raise InferenceError("model_missing", self._missing())
        shown = self._call("POST", "/api/show", {"model": self.name})
        self._think = "thinking" in (shown.get("capabilities") or [])
        settings = dict(SETTINGS, think=False) if self._think else dict(SETTINGS)
        return ModelInfo(self.provider, self.name, str(found.get("digest") or "unknown"), version, settings)

    def generate(self, system: str, user: str, schema: dict, retry: tuple[str, str] | None = None) -> Reply:
        if self._think is None:
            self.info()
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        if retry:
            messages += [{"role": "assistant", "content": retry[0]}, {"role": "user", "content": retry[1]}]
        body = {"model": self.name, "stream": False, "format": schema, "options": dict(SETTINGS),
                "keep_alive": KEEP_ALIVE, "messages": messages}
        if self._think:
            body["think"] = False        # answer directly; a hidden chain of thought is slow on this Mac
        started = time.monotonic()
        data = self._call("POST", "/api/chat", body)
        if data.get("done_reason") == "length":
            raise InferenceError("truncated", "the answer was cut off at the length limit")
        content = (data.get("message") or {}).get("content")
        if not isinstance(content, str):
            raise InferenceError("bad_reply", "the model server's reply had no answer text")
        total = data.get("total_duration")
        return Reply(content, data.get("prompt_eval_count"), data.get("eval_count"),
                     total / 1e9 if isinstance(total, (int, float)) else time.monotonic() - started)


PROVIDERS = {"ollama": OllamaModel}


def make_model(name: str = DEFAULT_MODEL, provider: str = "ollama") -> Model:
    if provider not in PROVIDERS:
        raise InferenceError("refused", f"unknown model provider {provider!r}; use one of {', '.join(PROVIDERS)}")
    return PROVIDERS[provider](name)
