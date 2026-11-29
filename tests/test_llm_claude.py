from types import SimpleNamespace

import anthropic
import httpx2
import pytest
from pydantic import BaseModel, Field

from integrations.llm import Generated, LLMError, Usage
from integrations.llm import claude
from integrations.llm.claude import DEFAULT_MODEL, ClaudeClient, claude_from_env


class Answer(BaseModel):
    value: int = Field(ge=0, le=10)


class StubMessages:
    def __init__(self, result):
        self.result = result
        self.kwargs = None

    def create(self, **kwargs):
        self.kwargs = kwargs
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def reply(text, stop_reason="end_turn"):
    return SimpleNamespace(
        content=[SimpleNamespace(type="thinking"), SimpleNamespace(type="text", text=text)],
        stop_reason=stop_reason, usage=SimpleNamespace(input_tokens=120, output_tokens=30),
    )


@pytest.fixture
def stub(monkeypatch):
    holder = {}

    def make(result):
        messages = StubMessages(result)
        monkeypatch.setattr(claude.anthropic, "Anthropic", lambda **_: SimpleNamespace(messages=messages))
        holder["messages"] = messages
        return ClaudeClient("test-model", "key")

    make.holder = holder
    return make


def status_error(cls, code):
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx2.Response(code, request=request)
    return cls("원문 메시지", response=response, body=None)


def test_sends_system_prompt_and_schema(stub):
    client = stub(reply('{"value": 3}'))
    assert client.complete(system="역할", prompt="질문", schema=Answer) == Generated(Answer(value=3), Usage(120, 30))
    kwargs = stub.holder["messages"].kwargs
    assert (kwargs["model"], kwargs["system"]) == ("test-model", "역할")
    assert kwargs["messages"] == [{"role": "user", "content": "질문"}]
    assert kwargs["output_config"] == {"format": {"type": "json_schema", "schema": anthropic.transform_schema(Answer)}}


@pytest.mark.parametrize("text, stop_reason, expected", [
    ("", "refusal", "답하지 않았습니다"),
    ('{"val', "max_tokens", "잘렸습니다"),
    ('{"value": 11}', "end_turn", "형식에 맞지 않습니다"),  # 범위 제약은 SDK가 설명으로 옮기므로 받은 뒤 검사한다
    ("not json", "end_turn", "형식에 맞지 않습니다"),
])
def test_unusable_response_raises_llm_error_with_usage(stub, text, stop_reason, expected):
    with pytest.raises(LLMError, match=expected) as info:
        stub(reply(text, stop_reason)).complete(system="", prompt="", schema=Answer)
    assert info.value.usage == Usage(120, 30)  # 응답을 받은 실패는 쓴 토큰을 남긴다


def test_connection_failure_raises_llm_error(stub):
    with pytest.raises(LLMError, match="연결 끊김") as info:
        stub(ConnectionError("연결 끊김")).complete(system="", prompt="", schema=Answer)
    assert info.value.usage is None


@pytest.mark.parametrize("error, expected", [
    (status_error(anthropic.AuthenticationError, 401), "키가 올바르지 않습니다"),
    (status_error(anthropic.RateLimitError, 429), "1분쯤 뒤에"),
    (status_error(anthropic.InternalServerError, 529), "요청이 몰려"),
    (anthropic.APITimeoutError(httpx2.Request("POST", "https://api.anthropic.com")), "제시간에 오지 않았습니다"),
])
def test_api_errors_are_short_messages(stub, error, expected):
    with pytest.raises(LLMError) as info:
        stub(error).complete(system="", prompt="", schema=Answer)
    assert expected in str(info.value)
    assert "원문 메시지" not in str(info.value)


def test_from_env_without_key_is_none(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert claude_from_env() is None


def test_from_env_uses_model_variable(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "key")
    monkeypatch.delenv("NETRECALL_CLAUDE_MODEL", raising=False)
    assert claude_from_env().model == DEFAULT_MODEL
    monkeypatch.setenv("NETRECALL_CLAUDE_MODEL", "other-model")
    assert claude_from_env().model == "other-model"


def test_app_prefers_claude_over_gemini(tmp_path, monkeypatch):
    from backend.main import create_app

    monkeypatch.setenv("ANTHROPIC_API_KEY", "key")
    monkeypatch.setenv("GEMINI_API_KEY", "key")
    app = create_app(f"sqlite:///{tmp_path / 'app.db'}")
    assert isinstance(app.state.llm.provider, ClaudeClient)
