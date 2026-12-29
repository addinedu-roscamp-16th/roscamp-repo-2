"""서 있는 동안 AMCL 다시 맞추기(amcl_refresh, 기본 끔): pode_fsm이 request_nomotion_update를 부르는지."""
import time

import pytest

pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces.msg")
pytest.importorskip("nav2_msgs.action")

from conftest import CONTRACT, wait_until  # noqa: E402
from fake_nav import FakeNav  # noqa: E402
from fleet_interfaces.msg import RobotState  # noqa: E402
from nav_msgs.msg import Odometry  # noqa: E402
from probe import Probe  # noqa: E402
from rclpy.callback_groups import ReentrantCallbackGroup  # noqa: E402
from rclpy.node import Node  # noqa: E402
from std_srvs.srv import Empty  # noqa: E402

ODOM = "odom_refresh_test"  # 시험이 직접 내는 odom(FakeNav의 odom은 듣지 않게)


class FakeAmcl(Node):
    """request_nomotion_update만 받는 AMCL 대역. 부른 시각을 모은다."""

    def __init__(self, hold_first_s=0.0, reentrant=False):
        super().__init__("fake_amcl")
        self.calls = []
        self._hold = hold_first_s  # 첫 요청을 이만큼 붙잡는다(느린 AMCL)
        # reentrant면 첫 요청을 붙잡은 동안에도 다음 요청이 들어온 시각을 센다
        group = ReentrantCallbackGroup() if reentrant else None
        self.create_service(Empty, "request_nomotion_update", self._on_call, callback_group=group)

    def _on_call(self, _req, res):
        self.calls.append(time.monotonic())
        if len(self.calls) == 1 and self._hold:
            time.sleep(self._hold)
        return res


class OdomPub(Node):
    """시험이 정한 속도로 20 Hz odom을 낸다."""

    def __init__(self):
        super().__init__("odom_refresh_pub")
        self.v, self.w = 0.0, 0.0
        self._pub = self.create_publisher(Odometry, ODOM, 10)
        self.create_timer(0.05, self._tick)

    def _tick(self):
        o = Odometry()
        o.header.stamp = self.get_clock().now().to_msg()
        o.twist.twist.linear.x, o.twist.twist.angular.z = self.v, self.w
        self._pub.publish(o)


def start(harness, idle=True, hold_first_s=0.0, reentrant=False, **fsm_params):
    from pode_fsm.node import PodeFsmNode
    probe = harness.add(Probe())
    amcl = harness.add(FakeAmcl(hold_first_s, reentrant))
    odom = harness.add(OdomPub())
    harness.add(FakeNav())
    params = dict(robot_id="pode1", contract_file=str(CONTRACT), heartbeat_timeout_s=0.0,
                  local_yield=False, odom_topic=ODOM)
    params.update(fsm_params)
    fsm = harness.add(PodeFsmNode(parameter_overrides=harness.params(**params)))
    assert probe.ready()
    if idle:
        assert wait_until(lambda: (s := probe.last_state()) is not None
                          and s.state == RobotState.STATE_IDLE, 10.0)
    return fsm, amcl, odom


def test_off_by_default_never_calls(harness):
    fsm, amcl, _ = start(harness)
    assert fsm.get_parameter("amcl_refresh").value is False
    assert fsm._refresh is None
    time.sleep(3.0)
    assert amcl.calls == []


def test_on_standing_calls_every_period(harness):
    fsm, amcl, _ = start(harness, amcl_refresh=True, amcl_refresh_period_s=1.0,
                         amcl_refresh_still_s=0.5)
    assert wait_until(lambda: len(amcl.calls) >= 3, 6.0)
    c = list(amcl.calls)
    gaps = [b - a for a, b in zip(c, c[1:], strict=False)]
    assert all(0.9 <= g <= 1.3 for g in gaps), gaps  # odom 20 Hz마다 묻는다


def test_on_moving_does_not_call_and_standing_again_does(harness):
    fsm, amcl, odom = start(harness, amcl_refresh=True, amcl_refresh_period_s=1.0,
                            amcl_refresh_still_s=1.0)
    odom.v = 0.12
    time.sleep(0.5)  # 처음 서 있던 몫이 끝나게
    n = len(amcl.calls)
    time.sleep(3.0)
    assert len(amcl.calls) == n  # 움직이는 동안 0번
    odom.w = 0.0
    odom.v = 0.0
    stop = time.monotonic()
    assert wait_until(lambda: len(amcl.calls) > n, 4.0)
    # 다시 선 뒤 still_s(1 s)가 지나야 첫 번째(odom 0.05 s 늦음)
    assert 0.9 <= amcl.calls[n] - stop <= 1.5


def test_slow_turn_counts_as_moving(harness):
    fsm, amcl, odom = start(harness, amcl_refresh=True, amcl_refresh_period_s=1.0,
                            amcl_refresh_still_s=0.5)
    odom.w = 0.3
    time.sleep(0.5)
    n = len(amcl.calls)
    time.sleep(2.5)
    assert len(amcl.calls) == n


def test_lean_timers_does_not_change_it(harness):
    fsm, amcl, _ = start(harness, amcl_refresh=True, amcl_refresh_period_s=1.0,
                         amcl_refresh_still_s=0.5, lean_timers=True)
    assert wait_until(lambda: len(amcl.calls) >= 2, 5.0)


def test_start_check_hold_blocks_calls(harness):
    # 시작 자리 확인을 켜고 스캔 · 지도를 주지 않으면 판정이 안 나 계속 붙잡는다(LOCALIZING)
    fsm, amcl, _ = start(harness, idle=False, amcl_refresh=True, amcl_refresh_period_s=1.0,
                         amcl_refresh_still_s=0.5, loc_trust=True)
    time.sleep(3.0)
    with fsm._lock:
        assert fsm._start is not None and fsm._start.check.hold
    assert amcl.calls == []


def test_no_motion_turns_it_off(harness):
    from pode_fsm.node import PodeFsmNode
    amcl = harness.add(FakeAmcl())
    fsm = harness.add(PodeFsmNode(parameter_overrides=harness.params(
        robot_id="pode1", contract_file=str(CONTRACT), heartbeat_timeout_s=0.0,
        no_motion=True, amcl_refresh=True, amcl_refresh_period_s=1.0, amcl_refresh_still_s=0.0)))
    assert fsm._refresh is None
    time.sleep(2.0)
    assert amcl.calls == []


def test_a_slow_amcl_does_not_pile_up_calls(harness):
    # 첫 요청이 2 s 붙잡혀도 그 사이 0.5 s마다 요청을 쌓지 않는다: 풀린 뒤 다음 요청은 다음 주기에 하나씩
    fsm, amcl, _ = start(harness, hold_first_s=2.0, amcl_refresh=True,
                         amcl_refresh_period_s=0.5, amcl_refresh_still_s=0.0)
    assert wait_until(lambda: len(amcl.calls) >= 3, 8.0)
    c = amcl.calls
    assert c[1] - c[0] >= 1.9, c  # 첫 요청이 끝나기 전에는 둘째가 오지 않았다
    assert c[2] - c[1] >= 0.3, c  # 쌓인 요청이 한꺼번에 오지 않았다


def test_a_lost_answer_does_not_stop_calls_for_good(harness):
    # AMCL이 요청 도중 다시 뜨면 그 요청의 답은 오지 않는다. 오래 걸린 요청은 버리고 다음 주기에 다시 부른다
    fsm, amcl, odom = start(harness, hold_first_s=8.0, reentrant=True, amcl_refresh=True,
                            amcl_refresh_period_s=2.0, amcl_refresh_still_s=0.5)
    assert wait_until(lambda: len(amcl.calls) >= 2, 12.0), amcl.calls
    gap = amcl.calls[1] - amcl.calls[0]
    assert 5.0 <= gap <= 7.5, gap  # 2 · 4 s 주기는 건너뛰고, 5 s 넘게 걸린 요청을 버린 6 s 주기에
    odom.v = 0.2  # 끝내기 전에 새 요청을 멈추고, 붙잡은 첫 요청이 답한 뒤 끝낸다
    time.sleep(max(0.0, amcl.calls[0] + 8.5 - time.monotonic()))


def test_bad_period_is_refused(harness):
    from pode_fsm.node import PodeFsmNode
    with pytest.raises(ValueError):
        PodeFsmNode(parameter_overrides=harness.params(
            robot_id="pode1", contract_file=str(CONTRACT), heartbeat_timeout_s=0.0,
            amcl_refresh=True, amcl_refresh_period_s=0.1))
