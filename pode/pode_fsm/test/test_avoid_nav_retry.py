"""선택기 NAV 응답이 오지 않으면 NAV_REQUEST_TIMEOUT_S 뒤 다시 묻는다(12-18 실물)."""
from types import SimpleNamespace

import pytest

pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces.msg")

from pode_fsm.node import NAV_REQUEST_TIMEOUT_S, PodeFsmNode  # noqa: E402


class Future:
    def __init__(self, accepted=None):
        self.accepted = accepted

    def done(self):
        return self.accepted is not None

    def result(self):
        return SimpleNamespace(accepted=self.accepted)


def _node(futures):
    sent = []

    def request(source):
        sent.append(source)
        return futures.pop(0)
    warns = []
    node = SimpleNamespace(_avoid=None, _avoid_nav_selected=False, _avoid_nav_future=None,
                           _avoid_nav_sent_at=0.0, _drive_request=request,
                           get_logger=lambda: SimpleNamespace(warn=warns.append))
    return node, sent, warns


def test_lost_answer_is_asked_again():
    node, sent, warns = _node([Future(), Future(True)])   # 첫 답은 영영 안 옴
    PodeFsmNode._avoid_step(node, 10.0, None)
    assert sent == ['NAV'] and not node._avoid_nav_selected
    PodeFsmNode._avoid_step(node, 10.0 + NAV_REQUEST_TIMEOUT_S - 0.1, None)
    assert sent == ['NAV']                                 # 아직 기다림
    PodeFsmNode._avoid_step(node, 10.0 + NAV_REQUEST_TIMEOUT_S + 0.1, None)
    assert node._avoid_nav_future is None and len(warns) == 1
    PodeFsmNode._avoid_step(node, 13.0, None)              # 새로 물음 → 바로 받음
    assert sent == ['NAV', 'NAV'] and node._avoid_nav_selected


def test_answered_in_time_is_not_asked_again():
    node, sent, warns = _node([Future(True)])
    PodeFsmNode._avoid_step(node, 1.0, None)
    assert node._avoid_nav_selected and sent == ['NAV'] and not warns
