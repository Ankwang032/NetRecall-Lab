import random

import pytest

from backend.services.lab_preset import address_argv, apply_preset, down_argv, route_argv
from backend.services.lab_scenario import load_scenario, parse_scenario, render
from tests.labs.test_lab_scenario import ROOT
from integrations.labs.base import ExecResult, LabRuntimeError
from tests.fakes import FakeLabRuntime

SCENARIO = b"""
id: LAB-900
title: preset
type: build
concepts: [NET-010]
parameters:
  lan: {pool: 10.1.1.0/24, prefix: 24}
nodes:
  pc1: {kind: host}
  r1:  {kind: router}
links:
  - [pc1:eth1, r1:eth1]
preset:
  addresses:
    pc1:eth1: lan.host(10)
    r1:eth1:  lan.host(1)
goal: ping
checks:
  - id: r1-to-pc1
    description: R1 -> PC1
    ping: {from: r1, to: pc1:eth1}
"""


def lab():
    return render(parse_scenario(SCENARIO), 4, random.Random(0))


def test_preset_commands_are_fixed():
    assert address_argv("host", "eth1", "10.1.1.10/24") == ["ip", "addr", "add", "10.1.1.10/24", "dev", "eth1"]
    assert address_argv("router", "eth2", "10.1.1.1/24") == [
        "vtysh", "-c", "configure terminal", "-c", "interface eth2", "-c", "ip address 10.1.1.1/24",
    ]


def test_apply_preset_runs_one_command_per_address():
    runtime = FakeLabRuntime({
        ("pc1", tuple(address_argv("host", "eth1", "10.1.1.10/24"))): ExecResult(0, "", ""),
        ("r1", tuple(address_argv("router", "eth1", "10.1.1.1/24"))): ExecResult(0, "", ""),
    })
    apply_preset(runtime, lab())
    assert [(run, node) for run, node, _ in runtime.calls] == [("nr-4", "pc1"), ("nr-4", "r1")]


def test_apply_preset_failure_raises():
    runtime = FakeLabRuntime({
        ("pc1", tuple(address_argv("host", "eth1", "10.1.1.10/24"))): ExecResult(2, "", "RTNETLINK answers: File exists"),
    })
    with pytest.raises(LabRuntimeError, match="pc1:eth1에 10.1.1.10/24를 넣지 못했습니다: RTNETLINK answers: File exists"):
        apply_preset(runtime, lab())


# ---- 장애 해결 실습: 정상 설정 + 장애 (D78) ----

def test_route_and_down_commands_are_fixed():
    assert route_argv("host", "default", "10.1.1.1") == ["ip", "route", "add", "default", "via", "10.1.1.1"]
    assert route_argv("router", "10.2.0.0/24", "172.16.0.2") == [
        "vtysh", "-c", "configure terminal", "-c", "ip route 10.2.0.0/24 172.16.0.2"]
    assert route_argv("router", "default", "172.16.0.2")[-1] == "ip route 0.0.0.0/0 172.16.0.2"
    assert down_argv("router", "eth2") == ["vtysh", "-c", "configure terminal", "-c", "interface eth2", "-c", "shutdown"]
    assert down_argv("host", "eth1") == ["ip", "link", "set", "dev", "eth1", "down"]


class AcceptAll(FakeLabRuntime):
    def exec(self, run_name, node, argv):
        self.calls.append((run_name, node, tuple(argv)))
        return ExecResult(0, "", "")


def applied(fault_id: str) -> list[tuple[str, str]]:
    """장애를 심어 넣은 명령: (노드, 명령을 이어 붙인 글)."""
    lab = render(load_scenario(ROOT / "LAB-003"), 4, random.Random(0), fault_id=fault_id)
    runtime = AcceptAll()
    apply_preset(runtime, lab)
    return [(node, " ".join(argv)) for _, node, argv in runtime.calls]


def routes_of(commands: list[tuple[str, str]]) -> dict[str, str]:
    return {node: text for node, text in commands if "ip route" in text}


def test_faults_change_the_baseline():
    normal = routes_of(applied("r1-eth2-down"))
    assert list(normal) == ["pc1", "pc2", "r1", "r2"]  # 장애가 없는 곳은 정상 경로 그대로

    assert list(routes_of(applied("r1-missing-route"))) == ["pc1", "pc2", "r2"]
    wrong = routes_of(applied("r2-wrong-next-hop"))
    assert wrong["r2"] != normal["r2"] and wrong["r2"].endswith(".20")  # lan2.host(20)
    assert applied("r1-eth2-down")[-1] == ("r1", "vtysh -c configure terminal -c interface eth2 -c shutdown")
    mask = [text for node, text in applied("r2-eth1-wrong-mask") if node == "r2" and "ip address" in text]
    assert len(mask) == 2 and any(text.endswith(".1/29") for text in mask)
