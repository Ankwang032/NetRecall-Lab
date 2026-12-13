"""배포 때 넣는 설정(preset, 장애 해결 실습은 baseline·faults). 시스템이 노드에 설정을 넣는 길은 이것뿐이다.

항목 종류마다 실행할 명령을 여기에 고정한다. 시나리오 파일의 값은 렌더링할 때 만든 주소·인터페이스 이름으로만
인자에 들어간다. 항목 종류는 addresses(인터페이스 주소), routes(정적 경로)이고, 장애는 정상 설정을 바꿔 넣는다:
경로를 빼거나(missing_route), 다음 홉을 바꾸거나(wrong_next_hop), 주소의 프리픽스를 바꾸거나(wrong_prefix),
마지막에 인터페이스를 내린다(interface_down).
"""
from __future__ import annotations

from integrations.labs.base import LabRuntime, LabRuntimeError

from .lab_scenario import RenderedLab


def address_argv(kind: str, interface: str, address: str) -> list[str]:
    if kind == "router":  # vtysh로 넣어야 학습자가 보는 running-config에 나온다
        return ["vtysh", "-c", "configure terminal", "-c", f"interface {interface}", "-c", f"ip address {address}"]
    return ["ip", "addr", "add", address, "dev", interface]


def route_argv(kind: str, to: str, via: str) -> list[str]:
    if kind == "router":
        return ["vtysh", "-c", "configure terminal", "-c", f"ip route {'0.0.0.0/0' if to == 'default' else to} {via}"]
    return ["ip", "route", "add", to, "via", via]


def down_argv(kind: str, interface: str) -> list[str]:
    if kind == "router":
        return ["vtysh", "-c", "configure terminal", "-c", f"interface {interface}", "-c", "shutdown"]
    return ["ip", "link", "set", "dev", interface, "down"]


def apply_preset(runtime: LabRuntime, lab: RenderedLab) -> None:
    kinds = {n.name: n.kind for n in lab.topology.nodes}
    fault = lab.fault

    def run(node: str, argv: list[str], what: str) -> None:
        r = runtime.exec(lab.run_name, node, argv)
        if r.exit_code != 0:
            raise LabRuntimeError(f"{what}: {(r.stderr or r.stdout).strip()}")

    for endpoint, address in lab.preset_addresses:
        if fault and fault.kind == "wrong_prefix" and fault.interface == str(endpoint):
            address = fault.address
        run(endpoint.node, address_argv(kinds[endpoint.node], endpoint.interface, address),
            f"{endpoint}에 {address}를 넣지 못했습니다")
    for route in lab.routes:
        via = route.via
        if fault and (fault.node, fault.to) == (route.node, route.to):
            if fault.kind == "missing_route":
                continue
            if fault.kind == "wrong_next_hop":
                via = fault.via
        run(route.node, route_argv(kinds[route.node], route.to, via),
            f"{route.node}에 {route.to} 경로를 넣지 못했습니다")
    if fault and fault.kind == "interface_down":
        node, interface = fault.interface.split(":")
        run(node, down_argv(kinds[node], interface), f"{fault.interface}를 내리지 못했습니다")
