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



@pytest.fixture
def configured(tmp_path, monkeypatch):
    paths = Paths(tmp_path / 'app', tmp_path / 'library')
    paths.initialize()
    paths.save_settings({'api_key_configured': True})
    monkeypatch.setattr('economist_vocab.ai.get_key', lambda: 'synthetic-secret-never-log')
    monkeypatch.setattr('economist_vocab.ai.retry_delay', lambda *args: 0)
    client_class = httpx.AsyncClient
    def transport(handler):
        monkeypatch.setattr('economist_vocab.ai.httpx.AsyncClient', lambda **kwargs: client_class(transport=httpx.MockTransport(handler), **kwargs))
    return paths, transport


def success(card=CARD, finish='stop'):
    return httpx.Response(200, json={'choices': [{'finish_reason': finish, 'message': {'content': json.dumps(card)}}]})


@pytest.mark.parametrize('status', [429, 500, 502, 503, 504])
def test_transient_failure_recovers_without_reconfiguring(configured, status):
    paths, install = configured
    calls = []
    def handle(request):
        calls.append(request)
        return httpx.Response(status, json={'error': 'private provider message'}) if len(calls) < 3 else success()
    install(handle)
    assert asyncio.run(Tutor(paths).explain('word', 'A word.')) == CARD
    assert len(calls) == 3


@pytest.mark.parametrize('status,code', [(401, 'authentication'), (403, 'authentication'), (402, 'balance'), (400, 'configuration'), (404, 'configuration'), (422, 'configuration')])
def test_permanent_errors_are_specific_and_not_retried(configured, status, code):
    from economist_vocab.ai import AIError
    paths, install = configured
    calls = []
    def handle(request):
        calls.append(request)
        return httpx.Response(status, text='synthetic-secret-never-log private response')
    install(handle)
    with pytest.raises(AIError) as error:
        asyncio.run(Tutor(paths).explain('word', 'A word.'))
    assert error.value.code == code and not error.value.retryable
    assert len(calls) == 1 and error.value.request_id
    assert 'synthetic-secret' not in str(error.value)
    assert 'private response' not in str(error.value)


def test_persistent_503_has_bounded_retries_and_private_diagnostics(configured, caplog):
    from economist_vocab.ai import AIError
    paths, install = configured
    calls = []
    def handle(request):
        calls.append(request)
        return httpx.Response(503, text='synthetic-secret-never-log private provider message')
    install(handle)
    with pytest.raises(AIError, match='HTTP 503.*3 次.*无需重新保存密钥') as error:
        asyncio.run(Tutor(paths).explain('sensitive-selected-word', 'private authentic sentence'))
    assert len(calls) == 3
    assert error.value.code == 'provider_unavailable'
    assert 'status=503' in caplog.text
    for secret in ['synthetic-secret', 'private provider', 'sensitive-selected-word', 'private authentic sentence']:
        assert secret not in caplog.text + str(error.value)


@pytest.mark.parametrize('kind', ['timeout', 'protocol', 'blank', 'malformed', 'missing_choices', 'null_choices', 'schema', 'sense'])
def test_transient_transport_or_output_failure_can_recover(configured, kind):
    paths, install = configured
    calls = []
    candidates = [{'id': 'real', 'definition_en': 'Synthetic sense.'}]
    def handle(request):
        calls.append(request)
        if len(calls) > 1:
            return success(dict(CARD, selected_sense_ids=['real']))
        if kind == 'timeout':
            raise httpx.ReadTimeout('private transport message')
        if kind == 'protocol':
            raise httpx.RemoteProtocolError('private transport message')
        if kind == 'missing_choices':
            return httpx.Response(200, json={})
        if kind == 'null_choices':
            return httpx.Response(200, json={'choices': None})
        if kind == 'schema':
            return success({'definition_en': 'private model text'})
        if kind == 'sense':
            return success(dict(CARD, selected_sense_ids=['invented']))
        return httpx.Response(200, json={'choices': [{'message': {'content': '  ' if kind == 'blank' else '{invalid'}}]})
    install(handle)
    card = asyncio.run(Tutor(paths).explain('word', 'A word.', candidates))
    assert len(calls) == 2 and card['dictionary_evidence'] == candidates


def test_truncation_retries_with_larger_output_budget(configured):
    paths, install = configured
    budgets = []
    def handle(request):
        budgets.append(json.loads(request.content)['max_tokens'])
        return success(finish='length') if len(budgets) == 1 else success()
    install(handle)
    assert asyncio.run(Tutor(paths).explain('word', 'A word.')) == CARD
    assert budgets == [1400, 2800]


def test_total_deadline_releases_capacity_and_retry_can_succeed(configured, monkeypatch):
    from economist_vocab.ai import AIError
    paths, install = configured
    started = asyncio.Event()
    async def slow(request):
        started.set()
        await asyncio.sleep(10)
        return success()
    install(slow)
    monkeypatch.setattr('economist_vocab.ai.TOTAL_TIMEOUT', .03)
    async def scenario():
        tutor = Tutor(paths)
        with pytest.raises(AIError) as error:
            await tutor.explain('word', 'A word.')
        assert error.value.code == 'deadline' and started.is_set()
        install(lambda request: success())
        assert await tutor.explain('word', 'A word.') == CARD
    asyncio.run(scenario())


def test_queue_is_bounded_without_an_upstream_request(configured, monkeypatch):
    from economist_vocab.ai import AIError
    paths, install = configured
    install(lambda request: pytest.fail('Queue timeout must not call the provider'))
    monkeypatch.setattr('economist_vocab.ai.QUEUE_TIMEOUT', .01)
    async def scenario():
        tutor = Tutor(paths)
        await tutor.semaphore.acquire()
        await tutor.semaphore.acquire()
        with pytest.raises(AIError) as error:
            await tutor.explain('word', 'A word.')
        assert error.value.code == 'local_busy'
        tutor.semaphore.release()
        tutor.semaphore.release()
    asyncio.run(scenario())


def test_retry_after_is_bounded():
    from economist_vocab.ai import retry_delay
    assert retry_delay(1, httpx.Response(429, headers={'Retry-After': '2'})) == 2
    assert 1 <= retry_delay(1, httpx.Response(429, headers={'Retry-After': '3600'})) <= 1.3


def test_private_rotating_log_permissions_and_size(tmp_path):
    import logging
    from economist_vocab.diagnostics import PrivateRotatingHandler
    handler = PrivateRotatingHandler(tmp_path / 'diagnostic.log', maxBytes=50, backupCount=1)
    try:
        for _ in range(4):
            handler.handle(logging.makeLogRecord({'msg': 'AI event=failure status=503'}))
        for path in tmp_path.iterdir():
            assert path.stat().st_mode & 0o777 == 0o600
            assert path.stat().st_size <= 60
        assert len(list(tmp_path.iterdir())) == 2
    finally:
        handler.close()


def test_concurrent_duplicate_selections_share_the_retry_and_cache(configured):
    from economist_vocab.db import Database
    from economist_vocab.explanations import Explanations
    paths, install = configured
    calls = []
    async def handle(request):
        calls.append(request)
        await asyncio.sleep(.01)
        return httpx.Response(503) if len(calls) == 1 else success()
    install(handle)
    async def scenario():
        db = Database(paths.database)
        cache = Explanations(db, Tutor(paths), paths)
        first, second = await asyncio.gather(cache.get('word', 'A word.'), cache.get('word', 'A word.'))
        assert first[0]['card'] == second[0]['card'] == CARD
        assert len(calls) == 2
        _, hit = await cache.get('word', 'A word.')
        assert hit and len(calls) == 2
        await cache.close()
    asyncio.run(scenario())
