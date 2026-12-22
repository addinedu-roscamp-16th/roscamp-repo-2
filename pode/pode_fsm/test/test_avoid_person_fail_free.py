"""12-22: 사람 회피(avoid_impl=DYN) 실패는 "실패한 자리 0.3 m 안 회피 안 받음"을 걸지 않는다(파라미터로 끔)."""
import threading
from types import SimpleNamespace

import pytest

pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces.msg")

from std_msgs.msg import String  # noqa: E402
from pode_fsm.nav_goal import NavGoal  # noqa: E402
from pode_fsm.node import PodeFsmNode  # noqa: E402


def _node(free, impl_seen):
    goal = NavGoal("g", "M_E", (1.645, 0.55, 0.0), 0.0, seq=3)
    log = SimpleNamespace(info=lambda _: None, warn=lambda _: None)
    node = SimpleNamespace(
        _lock=threading.RLock(), _fsm=SimpleNamespace(_active=None), _avoid_failed=None,
        _avoid_nav_selected=False, _avoid_timeout_s=150.0, _avoid_impl="NONE",
        _pose=lambda: (0.5, 0.5, 0.0), _run=lambda _: None, get_logger=lambda: log,
        get_parameter=lambda name: SimpleNamespace(value=free))
    node._avoid = {"phase": "stop", "goal": goal, "session": "s", "since": 0.0,
                   "rejoin": (1.0, 0.55, 0.0), "future": None}
    PodeFsmNode._on_avoid_impl(node, String(data=impl_seen))
    node._avoid.update(phase="select_nav", outcome="FAILED")
    PodeFsmNode._avoid_step(node, 1.0, None)
    return node


def test_person_failure_leaves_no_retry_block():
    assert _node(True, "DYN")._avoid_failed is None


def test_person_failure_blocks_when_switched_off():
    assert _node(False, "DYN")._avoid_failed == ((1.645, 0.55), (0.5, 0.5))


def test_static_failure_still_blocks():
    assert _node(True, "STATIC")._avoid_failed == ((1.645, 0.55), (0.5, 0.5))
