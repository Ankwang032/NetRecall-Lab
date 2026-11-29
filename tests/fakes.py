"""테스트용 가짜 LLM·실습 런타임. 실제 API·Docker를 호출하지 않는다."""
from __future__ import annotations

from pydantic import BaseModel

from integrations.labs.base import ExecResult, RenderedTopology, RuntimeInfo
from integrations.llm import Generated, LLMError, Usage


class FakeLLM:
    """제공자(complete)로도, 서비스가 직접 부르는 LLMClient(generate)로도 쓴다. 앱에 넘기면 TrackedLLM이 감싼다."""

    model = "fake-model"

    def __init__(self, *responses: BaseModel | Exception, usage: Usage | None = Usage(100, 20)) -> None:
        self.responses = list(responses)
        self.usage = usage
        self.calls: list[dict] = []

    def complete(self, *, system, prompt, schema):
        self.calls.append({"system": system, "prompt": prompt, "schema": schema})
        if not self.responses:
            raise LLMError("준비된 응답이 없습니다")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        assert isinstance(response, schema), f"{schema.__name__}를 기대했지만 {type(response).__name__}"
        return Generated(response, self.usage)

    def generate(self, *, system, prompt, schema, purpose, prompt_version=None):
        return self.complete(system=system, prompt=prompt, schema=schema).value


class FakeLabRuntime:
    """(노드, argv)마다 준비한 결과를 돌려준다. 준비하지 않은 명령은 실패(종료 코드 1)로 답한다."""

    def __init__(self, responses: dict[tuple[str, tuple[str, ...]], ExecResult | Exception] | None = None) -> None:
        self.responses = dict(responses or {})
        self.calls: list[tuple[str, str, tuple[str, ...]]] = []
        self.deployed: dict[str, RenderedTopology] = {}
        self.terminals: list[tuple[str, str, str]] = []
        self.terminal_command = ["cat"]  # 웹 터미널 테스트: PTY에서 입력을 그대로 돌려준다

    def deploy(self, run_name: str, topology: RenderedTopology) -> None:
        self.deployed[run_name] = topology

    def exec(self, run_name: str, node: str, argv: list[str]) -> ExecResult:
        self.calls.append((run_name, node, tuple(argv)))
        response = self.responses.get((node, tuple(argv)), ExecResult(1, "", "준비된 응답 없음"))
        if isinstance(response, Exception):
            raise response
        return response

    def destroy(self, run_name: str) -> None:
        self.deployed.pop(run_name, None)

    def list_runs(self) -> list[str]:
        return sorted(self.deployed)

    def terminal_argv(self, run_name: str, node: str, shell: str) -> list[str]:
        self.terminals.append((run_name, node, shell))
        return list(self.terminal_command)

    def describe(self) -> RuntimeInfo:
        return RuntimeInfo("fake 1.0", {"host": {"image": "fake/host:1", "id": "sha256:host"},
                                        "router": {"image": "fake/router:1", "id": "sha256:router"}})
