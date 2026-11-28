"""Real provider/registry/route integration; only upstream HTTP is mocked."""
import json
import httpx
import pytest
from fastapi import HTTPException
from app.providers import provider_b
from app.generation import build_prompt
from test_api import client, upload, create_snapshot

HTTP_CLIENT = httpx.Client


def completion(raw=None, **overrides):
    raw = raw if raw is not None else json.dumps({'summary': 'Gross value: GBP 100.', 'claims': [
        {'text': 'Gross value: GBP 100.', 'supporting_refs': ['KPI01']}]})
    return {'model': 'openai/gpt-oss-20b',
            'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': raw},
                         'finish_reason': 'stop'}], **overrides}


def transport(monkeypatch, handler):
    for key, value in {'GROQ_API_KEY': 'test-not-real-key', 'GENERATION_PROVIDER': 'provider_b',
                       'PROVIDER_B_MODEL': 'openai/gpt-oss-20b', 'GENERATION_TEMPERATURE': '0',
                       'GENERATION_MAX_OUTPUT_TOKENS': '700'}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(provider_b.httpx, 'Client', lambda **kwargs: HTTP_CLIENT(
        transport=httpx.MockTransport(handler), **kwargs))


@pytest.mark.parametrize('method', ['B1', 'B2', 'B3', 'M1'])
@pytest.mark.parametrize('scope', ['entire_analysis', 'single_kpi'])
def test_all_methods_through_api(client, monkeypatch, method, scope):
    snap = create_snapshot(client, upload(client))['analytical_snapshot']
    calls = []
    def handler(request):
        assert str(request.url) == 'https://api.groq.com/openai/v1/chat/completions'
        assert request.headers['authorization'] == 'Bearer test-not-real-key'
        calls.append(json.loads(request.content))
        return httpx.Response(200, json=completion())
    transport(monkeypatch, handler)
    response = client.post('/api/v1/summaries/generate', json={
        'snapshot_id': snap['snapshot_id'], 'method': method,
        'summary_scope': {'type': scope, 'kpi_id': 'KPI01' if scope == 'single_kpi' else None},
        'user_context': 'PRIVATE_USER_CONTEXT_DO_NOT_SEND'})
    assert response.status_code == 200, response.text
    output = response.json()
    assert output['provider'] == 'provider_b'
    assert output['method'] == method
    record = client.get('/api/v1/summaries/runs/' + output['run_id']).json()
    payload = record['generation_input']
    assert set(payload) == ({'scope', 'kpis', 'comparisons'} |
                           ({'derived_patterns', 'evidence'} if method in ('B2', 'M1') else set()) |
                           ({'reporting_conditions', 'derived_context'} if method in ('B3', 'M1') else set()))
    assert len(calls) == 1
    assert calls[0]['messages'] == [{'role': 'user', 'content': build_prompt(method, payload)}]
    assert calls[0]['model'] == 'openai/gpt-oss-20b'
    assert calls[0]['max_completion_tokens'] == 700
    assert calls[0]['temperature'] == 0
    assert calls[0]['response_format'] == {'type': 'json_object'}
    assert 'evaluation_reference' not in record['prompt']
    assert 'PRIVATE_USER_CONTEXT_DO_NOT_SEND' not in record['prompt']
    assert record['raw_output'] == completion()['choices'][0]['message']['content']
    assert record['claims'][0]['supporting_refs'] == ['KPI01']
    if scope == 'single_kpi':
        assert [k['id'] for k in payload['kpis']] == ['KPI01']
    assert client.get('/api/v1/snapshots/' + snap['snapshot_id']).json() == snap


def test_benchmark_four_methods_same_config(client, monkeypatch):
    snap = create_snapshot(client, upload(client))['analytical_snapshot']
    requests = []
    def handler(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json=completion())
    transport(monkeypatch, handler)
    response = client.post('/api/v1/benchmarks/run', json={'snapshot_id': snap['snapshot_id']})
    assert response.status_code == 200, response.text
    runs = response.json()['runs']
    assert [r['method'] for r in runs] == ['B1', 'B2', 'B3', 'M1']
    assert len(requests) == 4
    assert {r['provider'] for r in runs} == {'provider_b'}
    assert {r['model'] for r in runs} == {'openai/gpt-oss-20b'}
    from app.storage import get_json
    assert all(get_json('runs', r['run_id'])['snapshot_id'] == snap['snapshot_id'] for r in runs)
    assert all(r['model'] == 'openai/gpt-oss-20b' and r['max_completion_tokens'] == 700
               and r['temperature'] == 0 and r['response_format'] == {'type': 'json_object'}
               for r in requests)


@pytest.mark.parametrize('status,code', [(401, 'LLM_AUTH_FAILED'), (403, 'LLM_AUTH_FAILED'),
                                     (429, 'LLM_RATE_LIMITED'), (500, 'LLM_REQUEST_FAILED')])
def test_sanitized_errors_no_retries(monkeypatch, status, code):
    calls = []
    def handler(request):
        calls.append(request)
        return httpx.Response(status, json={'error': {'message': 'private-secret'}})
    transport(monkeypatch, handler)
    with pytest.raises(HTTPException) as caught:
        provider_b.ProviderB().generate('prompt', {})
    assert caught.value.detail['code'] == code
    assert 'private-secret' not in str(caught.value.detail)
    assert len(calls) == 1


@pytest.mark.parametrize('raw', ['not json', '[]', '{}', '{"summary":1,"claims":[]}',
                              '{"summary":"", "claims":[]}', '{"summary":"ok","claims":{}}',
                              '{"summary":"ok","claims":[{"text":1}]}'])
def test_invalid_summary_contract(monkeypatch, raw):
    transport(monkeypatch, lambda request: httpx.Response(200, json=completion(raw)))
    with pytest.raises(HTTPException) as caught:
        provider_b.ProviderB().generate('prompt', {})
    assert caught.value.detail['code'] == 'LLM_INVALID_RESPONSE'


@pytest.mark.parametrize('reason', ['length', 'tool_calls'])
def test_incomplete_response(monkeypatch, reason):
    body = completion()
    body['choices'][0]['finish_reason'] = reason
    transport(monkeypatch, lambda request: httpx.Response(200, json=body))
    with pytest.raises(HTTPException) as caught:
        provider_b.ProviderB().generate('prompt', {})
    assert caught.value.detail['code'] == 'LLM_INCOMPLETE_RESPONSE'


def test_missing_api_key(monkeypatch):
    monkeypatch.delenv('GROQ_API_KEY', raising=False)
    with pytest.raises(HTTPException) as caught:
        provider_b.ProviderB().generate('prompt', {})
    assert caught.value.status_code == 503


def test_refusal(monkeypatch):
    body = completion()
    body['choices'][0]['finish_reason'] = 'content_filter'
    transport(monkeypatch, lambda request: httpx.Response(200, json=body))
    with pytest.raises(HTTPException) as caught:
        provider_b.ProviderB().generate('prompt', {})
    assert caught.value.detail['code'] == 'LLM_REFUSED'


def test_malformed_upstream_response(monkeypatch):
    transport(monkeypatch, lambda request: httpx.Response(200, json={'unexpected': 'value'}))
    with pytest.raises(HTTPException) as caught:
        provider_b.ProviderB().generate('prompt', {})
    assert caught.value.detail['code'] == 'LLM_INVALID_RESPONSE'


@pytest.mark.parametrize('failure,code', [(httpx.ReadTimeout, 'LLM_TIMEOUT'), (httpx.ConnectError, 'LLM_CONNECTION_FAILED')])
def test_network_errors(monkeypatch, failure, code):
    def handler(request):
        raise failure('private-error', request=request)
    transport(monkeypatch, handler)
    with pytest.raises(HTTPException) as caught:
        provider_b.ProviderB().generate('prompt', {})
    assert caught.value.detail['code'] == code


def test_existing_reference_validation(client, monkeypatch):
    snap = create_snapshot(client, upload(client))
    raw = json.dumps({'summary': 'Unsupported', 'claims': [{'text': 'Unsupported', 'supporting_refs': ['PRIVATE_EF01']}]})
    transport(monkeypatch, lambda request: httpx.Response(200, json=completion(raw)))
    response = client.post('/api/v1/summaries/generate', json={'snapshot_id': snap['snapshot_id'], 'method': 'B1'})
    assert response.status_code == 502
    assert response.json()['detail']['code'] == 'INVALID_MODEL_REFERENCES'
