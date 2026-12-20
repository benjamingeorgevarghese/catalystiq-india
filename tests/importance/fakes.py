"""A stand-in model for tests: no Ollama, no download, answers made up from the filing text it is given."""
from __future__ import annotations

import json

from catalystiq.importance.models import ModelInfo, Reply


def filing_text(user: str) -> str:
    return user.split("Text: ", 1)[1]


def answer(user: str, **overrides) -> str:
    """A valid answer for the filing in `user`: High, quoting the first 30 characters of its text."""
    body = {"evidence_quote": filing_text(user)[:30], "event_category": "Order or contract",
            "explanation": "The company reports a new order.", "missing_information": ["order value not stated"],
            "importance": "High", "potential_direction": "Positive", "confidence": "Medium"}
    body.update(overrides)
    return json.dumps(body)


class FakeModel:
    """`reply(user, call_number)` returns the reply text, or an exception to raise."""

    provider = "stand-in"

    def __init__(self, reply=None, *, name="stand-in:4b", digest="sha256:standin", runtime="test-1",
                 settings=None, info_error=None):
        self.reply = reply or (lambda user, n: answer(user))
        self.name, self.digest, self.runtime = name, digest, runtime
        self.settings = settings or {"temperature": 0, "seed": 1}
        self.info_error = info_error
        self.calls: list[tuple[str, str, dict]] = []
        self.retries: list[tuple[str, str] | None] = []     # what each call carried as its retry, if anything

    def info(self) -> ModelInfo:
        if self.info_error:
            raise self.info_error
        return ModelInfo(self.provider, self.name, self.digest, self.runtime, dict(self.settings))

    def generate(self, system: str, user: str, schema: dict, retry=None) -> Reply:
        self.calls.append((system, user, schema))
        self.retries.append(retry)
        out = self.reply(user, len(self.calls))
        if isinstance(out, Exception):
            raise out
        return Reply(out, prompt_tokens=120, output_tokens=60, seconds=0.01)
