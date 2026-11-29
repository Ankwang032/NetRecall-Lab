"""LLM 공통 인터페이스.

서비스 계층은 LLMClient만 보고, 어떤 제공자(Claude·Gemini)인지는 알지 못한다.
응답은 항상 Pydantic 스키마로 검증된 객체로 돌려준다 (설계서 §2.2-C).

제공자(LLMProvider)는 검증한 객체와 토큰 사용량을 함께 돌려준다. 사용량 기록과 하루 상한은
제공자를 감싸는 쪽(backend/services/llm_usage.py)이 한 곳에서 맡는다.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Generic, Protocol, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class Generated(Generic[T]):
    value: T
    usage: Usage | None  # 제공자가 알려 주지 않으면 None (Gemini)


class LLMError(RuntimeError):
    """LLM 호출 실패 또는 스키마에 맞지 않는 응답.

    응답을 받은 뒤의 실패(거절, 길이 잘림, 스키마 불일치)는 usage에 쓴 토큰을 담는다.
    """

    def __init__(self, message: str, usage: Usage | None = None) -> None:
        super().__init__(message)
        self.usage = usage


class LLMProvider(Protocol):
    model: str

    def complete(self, *, system: str, prompt: str, schema: type[T]) -> Generated[T]: ...


class LLMClient(Protocol):
    """서비스가 쓰는 쪽. 용도(purpose)와 프롬프트 버전은 사용량 기록에 남는다."""

    model: str

    def generate(
        self, *, system: str, prompt: str, schema: type[T], purpose: str, prompt_version: str | None = None,
    ) -> T: ...
