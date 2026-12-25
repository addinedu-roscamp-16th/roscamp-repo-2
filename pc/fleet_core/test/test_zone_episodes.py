"""로봇의 감시 일화(Robot.watch의 각 Episode 묶음)는 정해 둔 모듈만 쓴다. 늘리려면 이 표를 고치며 이유를 남긴다."""
import ast
from collections import defaultdict
from dataclasses import fields
from pathlib import Path

from fleet_core.traffic.zone.robots import Watches

ZONE = Path(__file__).resolve().parents[1] / "fleet_core" / "traffic" / "zone"

USERS = {
    "start": {"nostart.py"},
    "silent": {"silent.py"},
    "idle": {"silent.py"},
    "stall": {"goal_life.py", "watch.py"},
    "outside": {"watch.py"},
    # spot_wait.py: 곧 비워질 대기 자리를 기다리는 동안 _stay처럼 대기 일화를 세운다
    "wait": {"base.py", "goals.py", "silent.py", "spot_wait.py", "turns.py", "views.py"},
    "local_episode": {"blocked.py"},
    "redock": {"calls.py", "deadlock_watch.py", "drive.py", "redock.py"},
    # stand_wait.py: 막힘이 시작된 시각을 읽기만 한다(물체에 막혔을 때 판정까지 남은 시간)
    "blocked": {"blocked.py", "stand_wait.py", "yard_retreat.py"},
}


def _scan():
    users, loose = defaultdict(set), []
    for path in sorted(ZONE.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        parents = {id(child): node for node in ast.walk(tree)
                   for child in ast.iter_child_nodes(node)}
        for node in ast.walk(tree):
            if not isinstance(node, ast.Attribute) or node.attr != "watch":
                continue
            parent = parents.get(id(node))
            if isinstance(parent, ast.Attribute) and parent.value is node:
                users[parent.attr].add(path.name)
            elif not (isinstance(parent, ast.Call) and parent.func is node):
                loose.append(f"{path.name}:{node.lineno}")
    return users, loose


def test_every_episode_group_is_listed():
    assert set(USERS) == {f.name for f in fields(Watches)}


def test_each_episode_group_is_used_only_by_its_modules():
    users, _ = _scan()
    assert set(users) <= set(USERS), "a name that is no episode group"
    assert {name: users[name] for name in USERS} == USERS


def test_no_module_passes_the_whole_watch_record_around():
    _, loose = _scan()
    assert loose == []
