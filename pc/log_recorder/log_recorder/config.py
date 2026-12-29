# ---- 기록할 토픽 설정 읽기 · 펼치기 ----
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml
from fleet_core.common.contract import Contract, QosSpec

HARD_LIMIT = 50
ROSOUT_TYPE = "rcl_interfaces/msg/Log"

_TOP_FIELDS = {"max_topics", "topics"}
_KEY_FIELDS = {"key", "state"}
_NAME_FIELDS = {"name", "type", "qos", "state", "min_level"}
_QOS_FIELDS = {"reliability", "durability", "depth"}


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class TopicSpec:
    name: str
    type: str
    qos: QosSpec
    key: str | None
    state: bool
    min_level: int | None


def _state_flag(item: dict, where: str) -> bool:
    state = item.get("state", False)
    if not isinstance(state, bool):
        raise ConfigError(f"{where}: state는 true/false여야 합니다 (받은 값 {state!r})")
    return state


def _qos_from(raw, contract: Contract, where: str) -> QosSpec:
    if isinstance(raw, str):
        if raw not in contract.profiles:
            raise ConfigError(f"{where}: contract에 없는 QoS 프로필 이름 {raw!r}")
        return contract.profiles[raw]
    if isinstance(raw, dict):
        extra = set(raw) - _QOS_FIELDS
        missing = _QOS_FIELDS - set(raw)
        if extra or missing:
            raise ConfigError(
                f"{where}: qos는 reliability · durability · depth만 적습니다 "
                f"(모르는 칸 {sorted(extra)}, 빠진 칸 {sorted(missing)})")
        try:
            depth = int(raw["depth"])
        except (TypeError, ValueError):
            raise ConfigError(f"{where}: qos depth는 정수여야 합니다 ({raw['depth']!r})") from None
        return QosSpec(str(raw["reliability"]), str(raw["durability"]), depth)
    raise ConfigError(f"{where}: qos는 프로필 이름 또는 {{reliability, durability, depth}}여야 합니다")


def _expand_key(item: dict, where: str, contract: Contract) -> list[TopicSpec]:
    extra = set(item) - _KEY_FIELDS
    if extra:
        raise ConfigError(f"{where}: key 항목에 쓸 수 없는 칸 {sorted(extra)} (key · state만 가능)")
    key = item["key"]
    state = _state_flag(item, where)
    entry = contract.entries.get(key)
    if entry is None:
        raise ConfigError(f"{where}: contract에 없는 key {key!r}")
    if entry.kind != "topic":
        raise ConfigError(f"{where}: key {key!r}는 토픽이 아니라 {entry.kind}입니다 (토픽만 기록)")
    found = [e for e in contract.expanded() if e.kind == "topic" and e.key == key]
    return [TopicSpec(e.name, e.type, e.qos, key, state, None) for e in found]


def _name_item(item: dict, where: str, contract: Contract) -> TopicSpec:
    extra = set(item) - _NAME_FIELDS
    if extra:
        raise ConfigError(f"{where}: 모르는 칸 {sorted(extra)}")
    for need in ("type", "qos"):
        if need not in item:
            raise ConfigError(f"{where}: name 항목에는 {need}도 적어야 합니다")
    name = item["name"]
    if not isinstance(name, str) or not name.startswith("/"):
        raise ConfigError(f"{where}: name은 /로 시작하는 문자열이어야 합니다 ({name!r})")
    if "{" in name or "}" in name:
        raise ConfigError(f"{where}: name에 이름 틀({{...}})을 쓸 수 없습니다 ({name!r}). 틀은 contract key로 펼칩니다")
    type_ = item["type"]
    qos = _qos_from(item["qos"], contract, where)
    min_level = item.get("min_level")
    if min_level is not None:
        if type_ != ROSOUT_TYPE:
            raise ConfigError(f"{where}: min_level은 {ROSOUT_TYPE}에만 쓸 수 있습니다 (type {type_})")
        if isinstance(min_level, bool) or not isinstance(min_level, int):
            raise ConfigError(f"{where}: min_level은 정수여야 합니다 ({min_level!r})")
    return TopicSpec(name, type_, qos, None, _state_flag(item, where), min_level)


def parse_config(data: dict, contract: Contract) -> list[TopicSpec]:
    if not isinstance(data, dict):
        raise ConfigError("설정 최상위는 칸 이름이 있는 표여야 합니다")
    extra = set(data) - _TOP_FIELDS
    if extra:
        raise ConfigError(f"모르는 최상위 칸 {sorted(extra)} (max_topics · topics만 가능)")
    limit = data.get("max_topics", HARD_LIMIT)
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ConfigError(f"max_topics는 1 이상의 정수여야 합니다 ({limit!r})")
    if limit > HARD_LIMIT:
        raise ConfigError(f"max_topics {limit}는 상한 {HARD_LIMIT}보다 큽니다")
    items = data.get("topics")
    if not isinstance(items, list) or not items:
        raise ConfigError("topics는 항목이 하나 이상인 목록이어야 합니다")

    specs: list[TopicSpec] = []
    for i, item in enumerate(items):
        where = f"topics[{i}]"
        if not isinstance(item, dict):
            raise ConfigError(f"{where}: 항목은 칸 이름이 있는 표여야 합니다 ({item!r})")
        if "key" in item and "name" in item:
            raise ConfigError(f"{where}: key와 name을 함께 쓸 수 없습니다")
        if "key" in item:
            where = f"{where}(key={item['key']})"
            specs.extend(_expand_key(item, where, contract))
        elif "name" in item:
            where = f"{where}(name={item['name']})"
            specs.append(_name_item(item, where, contract))
        else:
            raise ConfigError(f"{where}: key 또는 name이 있어야 합니다")

    seen: set[str] = set()
    for s in specs:
        if s.name in seen:
            raise ConfigError(f"같은 토픽이 두 번 적혔습니다: {s.name}")
        seen.add(s.name)
    if len(specs) > limit:
        raise ConfigError(f"펼친 토픽 {len(specs)}개가 한도 {limit}개를 넘습니다")
    return specs


def load_config(path: str | Path, contract: Contract) -> list[TopicSpec]:
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"설정 파일 {path}을 읽지 못했습니다: {exc}") from exc
    return parse_config(data, contract)
