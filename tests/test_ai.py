import asyncio
import json

import httpx
import pytest

from economist_vocab.ai import Tutor
from economist_vocab.config import Paths
from test_api import CARD


def test_unconfigured_tutor_never_reads_keychain(tmp_path, monkeypatch):
    paths = Paths(tmp_path / "app", tmp_path / "library")
    paths.initialize()
    monkeypatch.setattr("economist_vocab.ai.get_key", lambda: pytest.fail("Keychain should not be read"))
    with pytest.raises(ValueError, match="填写 AI API 密钥"):
        asyncio.run(Tutor(paths).explain("robot", "A synthetic robot works."))


def test_outbound_payload_contains_only_expression_and_selected_sentence(tmp_path, monkeypatch):
    paths = Paths(tmp_path / "app", tmp_path / "library")
    paths.initialize()
    paths.save_settings({"base_url": "https://api.deepseek.com", "model": "deepseek-flash", "api_key_configured": True})
    monkeypatch.setattr("economist_vocab.ai.get_key", lambda: "synthetic-key")
    def handler(request):
        assert str(request.url) == "https://api.deepseek.com/chat/completions"
        assert request.headers["Authorization"] == "Bearer synthetic-key"
        body = json.loads(request.content)
        content = json.loads(body["messages"][1]["content"])
        assert content == {"expression": "juggernaut", "authentic_sentence": "The team became a juggernaut."}
        assert body["thinking"]["type"] == "disabled"
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(CARD)}}]})
    client_class = httpx.AsyncClient
    monkeypatch.setattr("economist_vocab.ai.httpx.AsyncClient", lambda **kwargs: client_class(transport=httpx.MockTransport(handler), **kwargs))
    assert asyncio.run(Tutor(paths).explain("juggernaut", "The team became a juggernaut.")) == CARD


def test_provider_error_does_not_expose_credentials(tmp_path, monkeypatch):
    paths = Paths(tmp_path / "app", tmp_path / "library")
    paths.initialize()
    paths.save_settings({"base_url": "https://api.deepseek.com", "model": "deepseek-flash", "api_key_configured": True})
    monkeypatch.setattr("economist_vocab.ai.get_key", lambda: "synthetic-secret-never-echo")
    client_class = httpx.AsyncClient
    transport = httpx.MockTransport(lambda request: httpx.Response(401, text="upstream private error"))
    monkeypatch.setattr("economist_vocab.ai.httpx.AsyncClient", lambda **kwargs: client_class(transport=transport, **kwargs))
    with pytest.raises(ValueError, match="接口拒绝访问") as error:
        asyncio.run(Tutor(paths).explain("robot", "A robot works."))
    assert "synthetic-secret" not in str(error.value)

