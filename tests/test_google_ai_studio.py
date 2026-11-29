from types import SimpleNamespace

import pytest
from google import genai
from google.genai.errors import ClientError, ServerError

from jsn.llm import google_ai_studio


def _client(monkeypatch, responses):
    responses = iter(responses)
    calls = []
    sleeps = []
    closed = []

    def generate_content(**kwargs):
        calls.append(kwargs)
        response = next(responses)
        if isinstance(response, Exception):
            raise response
        return SimpleNamespace(text=response)

    fake = SimpleNamespace(
        models=SimpleNamespace(generate_content=generate_content),
        close=lambda: closed.append(True),
    )
    monkeypatch.setattr(genai, "Client", lambda **kwargs: fake)
    monkeypatch.setattr(google_ai_studio, "_wait_for_request_slot", lambda interval: None)
    monkeypatch.setattr(google_ai_studio.time, "sleep", sleeps.append)
    client = google_ai_studio.GoogleAIStudioClient("key", "model", 60)
    return client, calls, sleeps, closed


def _error(code):
    error_type = ServerError if code >= 500 else ClientError
    return error_type(code, {"error": {"code": code, "message": "unavailable"}})


def test_503_retries_with_progressive_delays_then_succeeds(monkeypatch):
    client, calls, sleeps, closed = _client(monkeypatch, [_error(503) for _ in range(4)] + ['{"ok": true}'])

    assert client.generate(system_prompt="system", user_prompt="job") == '{"ok": true}'
    assert sleeps == [10, 30, 60, 120]
    assert len(calls) == 5
    assert closed == [True]


def test_503_raises_after_four_retries(monkeypatch):
    client, calls, sleeps, closed = _client(monkeypatch, [_error(503) for _ in range(5)])

    with pytest.raises(ServerError) as error:
        client.generate(system_prompt="system", user_prompt="job")

    assert error.value.code == 503
    assert sleeps == [10, 30, 60, 120]
    assert len(calls) == 5
    assert closed == [True]


def test_429_and_503_have_separate_retry_budgets(monkeypatch):
    client, calls, sleeps, closed = _client(monkeypatch, [_error(503), _error(429), _error(503), "ok"])

    assert client.generate(system_prompt="system", user_prompt="job") == "ok"
    assert sleeps == [10, 60, 30]
    assert len(calls) == 4
    assert closed == [True]


def test_other_errors_are_not_retried(monkeypatch):
    client, calls, sleeps, closed = _client(monkeypatch, [_error(400)])

    with pytest.raises(ClientError):
        client.generate(system_prompt="system", user_prompt="job")

    assert len(calls) == 1
    assert sleeps == []
    assert closed == [True]
