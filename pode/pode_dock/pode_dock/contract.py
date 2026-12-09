# ---- contract.yaml에서 이름 읽기 (IR-01: 코드에 이름 문자열을 따로 적지 않는다) ----
# pode_fsm/contract.py와 같은 방식. 도킹은 이름만 쓰므로 이름 조회만 둔다.
from __future__ import annotations

from pathlib import Path

import yaml


class Contract:
    def __init__(self, data: dict):
        self._entries = {}
        for section in ("topics", "actions", "services"):
            for raw in data.get(section) or []:
                self._entries[raw["key"]] = raw
        self.placeholders = {k: list(v) for k, v in (data.get("placeholders") or {}).items()}

    def name(self, key: str, **subs: str) -> str:
        return self._entries[key]["name"].format(**subs)

    def type(self, key: str) -> str:
        return self._entries[key]["type"]


def load_contract(path: str | Path) -> Contract:
    with open(path, encoding="utf-8") as f:
        return Contract(yaml.safe_load(f))


def default_contract_path() -> Path:
    from ament_index_python.packages import get_package_share_directory
    return Path(get_package_share_directory("fleet_interfaces")) / "contract.yaml"


def robot_from_namespace(namespace: str, pode_names) -> str:
    """노드 이름 공간 '/pode1' → 'pode1'. 계약의 pode 목록에 없으면 ValueError."""
    robot = namespace.strip("/")
    if robot not in pode_names:
        raise ValueError(f"namespace {namespace!r} is not a pode in the contract"
                         f" {list(pode_names)}: launch with robot:=podeN")
    return robot
