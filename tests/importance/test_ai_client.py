"""The Ollama client, against a fake Ollama server on 127.0.0.1: local only, never downloads, clear failures."""
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from catalystiq.importance import annotate as A
from catalystiq.importance import models as M

NAME = "qwen3:4b-instruct-2507-q4_K_M"


class FakeOllama(BaseHTTPRequestHandler):
    """Behaviour is set on the server: .models, .capabilities, .chat (dict or (status, body)), .delay."""

    def log_message(self, *args):
        pass

    def _send(self, status, body):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.server.paths.append(("GET", self.path, None))
        if self.path == "/api/version":
            return self._send(200, {"version": "0.40.24"})
        if self.path == "/api/tags":
            return self._send(200, {"models": [{"name": n, "model": n, "digest": f"digest-of-{n}"}
                                               for n in self.server.models]})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.paths.append(("POST", self.path, body))
        if self.path == "/api/show":
            if body["model"] not in self.server.models:
                return self._send(404, {"error": "model not found"})
            return self._send(200, {"capabilities": self.server.capabilities})
        if self.path == "/api/chat":
            if self.server.delay:
                threading.Event().wait(self.server.delay)
            if body["model"] not in self.server.models:
                return self._send(404, {"error": f"model '{body['model']}' not found"})
            status, reply = self.server.chat if isinstance(self.server.chat, tuple) else (200, self.server.chat)
            return self._send(status, reply)
        self._send(404, {"error": "not found"})


@pytest.fixture
def ollama():
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)
    server.paths, server.models, server.capabilities, server.delay = [], [NAME], ["completion"], 0
    server.chat = {"message": {"role": "assistant", "content": '{"ok": true}'}, "done": True, "done_reason": "stop",
                   "prompt_eval_count": 410, "eval_count": 95, "total_duration": 3_500_000_000}
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    server.url = f"http://127.0.0.1:{server.server_address[1]}"
    yield server
    server.shutdown()
    server.server_close()


def test_info_reports_the_model_digest_and_runtime_version(ollama):
    info = M.OllamaModel(NAME, ollama.url).info()
    assert (info.provider, info.name, info.digest, info.runtime_version) == ("ollama", NAME, f"digest-of-{NAME}", "0.40.24")
    assert info.settings == M.SETTINGS                                        # no thinking mode: think not sent


def test_generate_sends_the_schema_fixed_settings_and_no_streaming(ollama):
    model = M.OllamaModel(NAME, ollama.url)
    reply = model.generate("system text", "user text", A.OUTPUT_SCHEMA)
    assert (reply.text, reply.prompt_tokens, reply.output_tokens, reply.seconds) == ('{"ok": true}', 410, 95, 3.5)
    body = [b for m, p, b in ollama.paths if p == "/api/chat"][0]
    assert body["format"] == A.OUTPUT_SCHEMA and body["stream"] is False
    assert body["options"]["temperature"] == 0 and body["options"]["seed"] == M.SETTINGS["seed"]
    assert body["messages"] == [{"role": "system", "content": "system text"}, {"role": "user", "content": "user text"}]
    assert "think" not in body


def test_a_retry_sends_the_rejected_reply_and_the_correction(ollama):
    model = M.OllamaModel(NAME, ollama.url)
    model.generate("system text", "user text", A.OUTPUT_SCHEMA, retry=("bad reply", "fix it"))
    body = [b for m, p, b in ollama.paths if p == "/api/chat"][0]
    assert body["messages"] == [{"role": "system", "content": "system text"}, {"role": "user", "content": "user text"},
                                {"role": "assistant", "content": "bad reply"}, {"role": "user", "content": "fix it"}]


def test_a_thinking_model_is_asked_to_answer_directly(ollama):
    ollama.capabilities = ["completion", "thinking"]
    model = M.OllamaModel(NAME, ollama.url)
    assert model.info().settings["think"] is False
    model.generate("s", "u", A.OUTPUT_SCHEMA)
    assert [b for m, p, b in ollama.paths if p == "/api/chat"][0]["think"] is False


def test_a_missing_model_is_reported_with_the_command_and_never_downloaded(ollama):
    ollama.models = []
    with pytest.raises(M.InferenceError) as err:
        M.OllamaModel(NAME, ollama.url).info()
    assert err.value.kind == "model_missing" and f"ollama pull {NAME}" in str(err.value)
    with pytest.raises(M.InferenceError) as err:
        model = M.OllamaModel(NAME, ollama.url)
        model._think = False
        model.generate("s", "u", A.OUTPUT_SCHEMA)
    assert err.value.kind == "model_missing"
    assert not any("pull" in p or "create" in p or "push" in p for _, p, _ in ollama.paths)


@pytest.mark.parametrize("chat, kind", [
    ((500, {"error": "llama runner process has terminated"}), "http_error"),
    ({"message": {"content": '{"evidence_quote": "'}, "done": True, "done_reason": "length"}, "truncated"),
    ({"done": True}, "bad_reply"),                                                # no answer text
    ((200, b"<html>not json</html>"), "bad_reply"),
])
def test_server_failures_become_clear_inference_errors(ollama, chat, kind):
    ollama.chat = chat
    model = M.OllamaModel(NAME, ollama.url)
    with pytest.raises(M.InferenceError) as err:
        model.generate("s", "u", A.OUTPUT_SCHEMA)
    assert err.value.kind == kind


def test_a_slow_model_times_out(ollama):
    ollama.delay = 1.0
    model = M.OllamaModel(NAME, ollama.url, timeout=(2, 0.2))
    model._think = False
    with pytest.raises(M.InferenceError) as err:
        model.generate("s", "u", A.OUTPUT_SCHEMA)
    assert err.value.kind == "timeout"


def test_nothing_running_says_to_open_ollama():
    with socket.socket() as s:                     # a free port that nothing listens on
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with pytest.raises(M.InferenceError) as err:
        M.OllamaModel(NAME, f"http://127.0.0.1:{port}").info()
    assert err.value.kind == "not_running" and "open the Ollama app" in str(err.value)


@pytest.mark.parametrize("url", ["http://example.com:11434", "http://192.168.0.5:11434", "https://127.0.0.1:11434",
                                 "http://127.0.0.1.example.com:11434", "http://ollama.com/api", "file:///etc/passwd"])
def test_only_a_local_address_is_allowed(url):
    with pytest.raises(M.InferenceError) as err:
        M.OllamaModel(NAME, url)
    assert err.value.kind == "refused"


def test_the_url_setting_cannot_point_elsewhere(monkeypatch):
    monkeypatch.setenv("CATALYSTIQ_OLLAMA_URL", "http://203.0.113.7:11434")
    with pytest.raises(M.InferenceError):
        M.OllamaModel(NAME)


@pytest.mark.parametrize("name", ["gpt-oss:120b-cloud", "qwen3:cloud", "deepseek-v3.1:671b-CLOUD", ""])
def test_cloud_models_are_refused(name):
    with pytest.raises(M.InferenceError) as err:
        M.OllamaModel(name, "http://127.0.0.1:11434")
    assert err.value.kind == "refused"


def test_proxy_settings_are_ignored(ollama, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://203.0.113.9:3128")
    monkeypatch.setenv("http_proxy", "http://203.0.113.9:3128")
    assert M.OllamaModel(NAME, ollama.url).info().digest == f"digest-of-{NAME}"


def test_unknown_provider_is_refused():
    with pytest.raises(M.InferenceError):
        M.make_model(NAME, provider="openrouter")
