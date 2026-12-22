"""Your own API keys: checked with the service, stored, and run by the right engine."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from alfredo import accounts as acc
from alfredo.accounts import Accounts


@pytest.fixture
def service():
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            ok = self.headers.get("Authorization") == "Bearer sk-good-key-1234567890"
            self.send_response(200 if ok else 401)
            self.end_headers()
            if ok:
                self.wfile.write(json.dumps({"data": [{"id": "gpt-4o"}, {"id": "gpt-5-mini"}, {"id": "whisper-1"}]}).encode())
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/v1"
    srv.shutdown()


def test_check_lists_models_and_suggests_one(service, monkeypatch):
    monkeypatch.setitem(acc.PROVIDERS, "openai", {**acc.PROVIDERS["openai"], "url": service})
    r = acc.check_key("openai", "sk-good-key-1234567890")
    assert r["models"] == ["gpt-4o", "gpt-5-mini", "whisper-1"] and r["suggested"] == "gpt-5-mini"


def test_check_turns_down_a_bad_key(service):
    with pytest.raises(ValueError, match="turned the key down"):
        acc.check_key("custom", "sk-wrong-key-123456789", service)


def test_anthropic_key_shape_is_checked_before_any_call():
    with pytest.raises(ValueError, match="sk-ant-api"):
        acc.check_key("anthropic", "sk-ant-oat01-this-is-a-subscription-token")


def test_keys_run_on_the_right_engine_and_never_show(tmp_path):
    a = Accounts(tmp_path)
    a.add_key("claude-api", "anthropic", "sk-ant-api03-secret-secret-secret")
    a.add_key("ds", "deepseek", "sk-deepseek-secret-123456", model="deepseek-chat")
    assert a.engine("claude-api") == "claude" and a.env("claude-api") == {"ANTHROPIC_API_KEY": "sk-ant-api03-secret-secret-secret"}
    assert a.engine("ds") == "api"
    conf = a.api_conf("ds")
    assert conf["url"] == "https://api.deepseek.com/v1" and conf["model"] == "deepseek-chat" and conf["key"].startswith("sk-deepseek")
    shown = json.dumps(a.public())
    assert "secret" not in shown and "DeepSeek key, deepseek-chat" in shown and "Anthropic (Claude) key" in shown


def test_api_key_needs_a_model(tmp_path):
    with pytest.raises(ValueError, match="model"):
        Accounts(tmp_path).add_key("x", "openai", "sk-whatever-123456789")
