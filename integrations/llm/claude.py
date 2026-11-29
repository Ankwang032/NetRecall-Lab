"""Anthropic Claude 구현 (anthropic SDK). 기본 모델은 Claude Haiku 5.5."""
from __future__ import annotations

import os

import anthropic

from . import Generated, LLMError, T, Usage

DEFAULT_MODEL = "claude-haiku-5-5"
TIMEOUT_S = 120.0  # Gemini 구현과 같은 상한. SDK가 연결 오류·429·5xx를 2번 더 시도한다
MAX_TOKENS = 16_000  # 생각(adaptive thinking) 토큰도 여기에 든다. 스트리밍 없이 SDK 시간 제한 안에 끝나는 크기


class ClaudeClient:
    def __init__(self, model: str, api_key: str) -> None:
        self.model = model
        self._client = anthropic.Anthropic(api_key=api_key, timeout=TIMEOUT_S)

    def complete(self, *, system: str, prompt: str, schema: type[T]) -> Generated[T]:
        # 외부 호출의 경계: 네트워크·API·응답 형식 오류를 모두 LLMError 하나로 바꾼다.
        # messages.parse는 스키마가 맞지 않으면 응답(토큰 수)째 버리므로, 받은 뒤 직접 검증한다
        try:
            response = self._client.messages.create(
                model=self.model,
                max_tokens=MAX_TOKENS,
                system=system,
                messages=[{"role": "user", "content": prompt}],
                output_config={"format": {"type": "json_schema", "schema": anthropic.transform_schema(schema)}},
            )
        except anthropic.AuthenticationError as exc:
            raise LLMError("Claude API 키가 올바르지 않습니다 (ANTHROPIC_API_KEY).") from exc
        except anthropic.RateLimitError as exc:
            raise LLMError("Claude 사용량 한도를 넘었습니다. 1분쯤 뒤에 다시 시도하세요.") from exc
        except anthropic.APITimeoutError as exc:
            raise LLMError("Claude 응답이 제시간에 오지 않았습니다. 잠시 뒤에 다시 시도하세요.") from exc
        except anthropic.APIStatusError as exc:
            if exc.status_code >= 500:  # 529(과부하) 포함. 보통 일시적이다
                raise LLMError("Claude 모델에 요청이 몰려 지금은 응답하지 못합니다. 잠시 뒤에 다시 시도하세요.") from exc
            raise LLMError(f"Claude 호출 실패 ({exc.status_code}): {exc.message}") from exc
        except Exception as exc:  # 연결 오류
            raise LLMError(f"Claude 호출 실패: {exc}") from exc

        usage = Usage(response.usage.input_tokens, response.usage.output_tokens)
        if response.stop_reason == "refusal":
            raise LLMError("Claude가 이 요청에 답하지 않았습니다.", usage)
        if response.stop_reason == "max_tokens":
            raise LLMError("Claude 응답이 길이 제한에서 잘렸습니다.", usage)
        text = next((block.text for block in response.content if block.type == "text"), "")
        try:
            return Generated(schema.model_validate_json(text), usage)
        except Exception as exc:  # 스키마의 최솟값·길이 같은 제약은 SDK가 설명으로 옮기므로 여기서 걸린다
            raise LLMError(f"Claude 응답이 형식에 맞지 않습니다: {exc}", usage) from exc


def claude_from_env() -> ClaudeClient | None:
    """ANTHROPIC_API_KEY가 없으면 None. LLM 없이도 앱의 나머지 기능은 동작한다."""
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        return None
    return ClaudeClient(os.environ.get("NETRECALL_CLAUDE_MODEL") or DEFAULT_MODEL, api_key)
