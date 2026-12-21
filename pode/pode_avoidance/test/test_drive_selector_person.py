"""drive_selector 사람 정지 문: 참이면 0, 오래되면 무시."""
import time

import pytest
import rclpy
from geometry_msgs.msg import Twist

from pode_avoidance.drive_selector import DriveSelector


@pytest.fixture
def node():
    rclpy.init()
    n = DriveSelector()
    n.source = 'NAV'
    yield n
    n.destroy_node()
    rclpy.shutdown()


def _out(n):
    sent = []
    n.pub.publish = sent.append
    go = Twist()
    go.linear.x = 0.1
    n.last['NAV'] = (go, time.monotonic())
    n._tick()
    return sent[-1].linear.x


def test_fresh_true_stops_any_source(node):
    node.person = (True, time.monotonic())
    assert _out(node) == 0.0
    assert node.person_state == 'STOP'


def test_fresh_false_drives(node):
    node.person = (False, time.monotonic())
    assert _out(node) == 0.1


def test_stale_true_is_ignored(node):
    node.person = (True, time.monotonic() - 1.0)
    assert _out(node) == 0.1
    assert node.person_state == 'STALE'


def test_never_received_drives(node):
    assert _out(node) == 0.1
    assert node.person_state == 'NONE'


def _req(source):
    from fleet_interfaces.srv import SetDriveSource
    import uuid
    return SetDriveSource.Request(request_id=str(uuid.uuid4()), source=source, session_id='')


def test_dock_source_drives_from_cmd_vel_dock(node):
    from fleet_interfaces.srv import SetDriveSource
    node.source = 'STOP'
    node._stopped = lambda: True
    node.pub.publish = lambda _m: None
    assert node._set(_req('DOCK'), SetDriveSource.Response()).accepted
    sent = []
    node.pub.publish = sent.append
    go = Twist()
    go.linear.x = 0.05
    node.last['DOCK'] = (go, time.monotonic())
    node.last['NAV'] = (Twist(), time.monotonic())
    node._tick()
    assert sent[-1].linear.x == 0.05


def test_dock_needs_stop_first(node):
    from fleet_interfaces.srv import SetDriveSource
    node._stopped = lambda: True
    res = node._set(_req('DOCK'), SetDriveSource.Response())   # source NAV에서 바로는 안 됨
    assert not res.accepted and res.reason == 'NOT_STOPPED'


def test_same_source_again_is_accepted_without_change(node):
    from fleet_interfaces.srv import SetDriveSource
    node._stopped = lambda: False                      # 달리는 중에도
    go = Twist()
    node.last['NAV'] = (go, time.monotonic())
    res = node._set(_req('NAV'), SetDriveSource.Response())   # 이미 NAV
    assert res.accepted and node.source == 'NAV'
    assert node.last['NAV'][0] is go                   # 입력을 지우지 않음


def test_avoid_again_needs_same_session(node):
    from fleet_interfaces.srv import SetDriveSource
    import uuid
    node.source, node.session_id = 'AVOID', 's1'
    node._stopped = lambda: False
    same = SetDriveSource.Request(request_id=str(uuid.uuid4()), source='AVOID', session_id='s1')
    other = SetDriveSource.Request(request_id=str(uuid.uuid4()), source='AVOID', session_id='s2')
    assert node._set(same, SetDriveSource.Response()).accepted
    assert node._set(other, SetDriveSource.Response()).reason == 'NOT_STOPPED'


def test_state_changes_across_log_levels_do_not_crash(node):
    # 12-18 실물: CLEAR(info) → STALE(warn)에서 rclpy가 ValueError를 내며 선택기가 죽었다
    node.person = (False, time.monotonic())
    _out(node)
    node.person = (False, time.monotonic() - 1.0)
    _out(node)
    node.person = (True, time.monotonic())
    _out(node)
    node.person = (False, time.monotonic())
    _out(node)
    assert node.person_state == 'CLEAR'


def test_state_topic_follows_source_and_person(node):
    states = []
    node.state_pub.publish = lambda m: states.append(m.data)
    node.pub.publish = lambda _m: None
    node._tick()
    node.person = (True, time.monotonic())
    node._tick()
    node.person = (False, time.monotonic())
    node.source = 'AVOID'
    node._tick()
    node._tick()                                  # 같은 값은 1 s 안에 다시 보내지 않음
    assert states == ['NAV', 'PERSON_STOP', 'AVOID']
