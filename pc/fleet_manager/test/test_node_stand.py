"""RL 세우기를 노드에 이은 것(RL 계획 2 Task 4): StandBox 클라이언트 · stand_state 준비 판정 · rl_basket_ready.

그래프 없이 진짜 FleetManagerNode를 node_bench로 돌린다. StandCmd · StandCancelCmd는 코어가 낸 것처럼
노드 _dispatch에 바로 넣고, 코어로 가는 입력(on_stand_*)은 진짜 함수를 부르며 인자를 모은다.
"""
import dataclasses
import time
from types import SimpleNamespace

import pytest

rclpy = pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces")

from fleet_core.common.commands import StandCancelCmd, StandCmd  # noqa: E402
from fleet_interfaces.action import StandBox  # noqa: E402
from fleet_interfaces.msg import ArmState  # noqa: E402
from fleet_interfaces.srv import RobotCommand  # noqa: E402
from fleet_manager.fleet_manager_node import FleetManagerNode  # noqa: E402
from node_bench import STAND, Bench  # noqa: E402

REJECTED = (False, "REJECTED", "PLATE", False)


@pytest.fixture
def bench():
    rclpy.init(args=["--ros-args", "-p", "robots:=[pode1]", "-p", "use_order_model:=false"])
    fms = FleetManagerNode()
    try:
        yield Bench(fms, ("pode1",))
    finally:
        fms.destroy_node()
        rclpy.shutdown()


def spy(obj, name):
    """부른 인자를 모으고 진짜 함수도 부른다."""
    calls, real = [], getattr(obj, name)

    def call(*args):
        calls.append(args)
        return real(*args)
    setattr(obj, name, call)
    return calls


def estop_clear(bench):
    bench.post_estop(False, 1)
    bench.fms._drain()


def stand(bench, trip="T-5", attempt=2, kind="box_blue"):
    """StandCmd를 내고 그때 새로 보낸 StandBox goal(없으면 None)을 돌려준다."""
    before = len(bench.goals(STAND))
    bench.fms._dispatch(StandCmd(trip, attempt, kind), bench.fms._now())
    sent = bench.goals(STAND, since=0)[before:]
    return sent[0] if sent else None


def cancel(bench, trip="T-5", attempt=2):
    bench.fms._dispatch(StandCancelCmd(trip, attempt), bench.fms._now())


def accept(bench, sent):
    bench.accept(sent)
    bench.fms._drain()


def reject(bench, sent):
    sent.accepted = False
    bench.accept(sent)
    bench.fms._drain()


# ---- Review Focus 4: request_id에 관제 boot_id ----
def test_stand_request_id_has_boot(bench):
    fms = bench.fms
    estop_clear(bench)
    sent = stand(bench, "T-5", 2, "box_blue")
    assert sent is not None and sent.robot == "arm_ship"
    assert sent.goal.request_id == f"T-5#{fms._fleet_boot_id}.2"
    assert (sent.goal.order_id, sent.goal.kind) == ("T-5", "box_blue")


def test_stand_feedback_and_result_reach_core(bench):
    fms = bench.fms
    feedback = spy(fms.core, "on_stand_feedback")
    results = spy(fms.core, "on_stand_result")
    estop_clear(bench)
    sent = stand(bench)
    accept(bench, sent)
    assert sent.feedback is not None
    sent.feedback(SimpleNamespace(feedback=StandBox.Feedback(phase="PICKING")))
    fms._drain()
    assert feedback == [("T-5", 2, "PICKING")]
    assert type(feedback[0][1]) is int  # 코어는 (trip_id, attempt)가 맞아야 받는다
    bench.end(sent, ok=False, reason="STAND_FAILED", box_at="GRIPPER", home_pending=True)
    fms._drain()
    assert results == [("T-5", 2, False, "STAND_FAILED", "GRIPPER", True)]
    assert fms._goals.handle(("T-5", 2)) is None
    sent = stand(bench, attempt=3)
    accept(bench, sent)
    bench.end(sent)
    fms._drain()
    assert results[-1] == ("T-5", 3, True, "", "BASKET", False)


# ---- Review Focus 6: 수락 뒤 결과를 잃음은 거절이 아니라 결과 모름 ----
def test_stand_result_lost_after_accept(bench):
    fms = bench.fms
    results = spy(fms.core, "on_stand_result")
    estop_clear(bench)
    sent = stand(bench)
    accept(bench, sent)
    sent.result.set_exception(RuntimeError("result lost"))
    fms._drain()
    assert sent.cancels == 1
    assert results == [("T-5", 2, False, "NO_RESULT", "", False)]
    assert fms._goals.handle(("T-5", 2)) is sent      # 취소 답이 올 때까지 핸들을 쥔다
    sent.cancel_replies[0].set_result(SimpleNamespace(goals_canceling=[]))
    fms._drain()
    assert fms._goals.handle(("T-5", 2)) is None
    # 취소 답이 없으면 arm_cancel_wait_s 뒤 놓는다
    fms.core.params = dataclasses.replace(fms.core.params, arm_cancel_wait_s=0.2)
    sent = stand(bench, attempt=3)
    accept(bench, sent)
    sent.result.set_exception(RuntimeError("result lost"))
    bench.tick()
    assert sent.cancels == 1 and fms._goals.handle(("T-5", 3)) is sent
    time.sleep(0.25)
    bench.tick()
    assert fms._goals.handle(("T-5", 3)) is None
    assert results[-1] == ("T-5", 3, False, "NO_RESULT", "", False)
    # 서버가 거절하면 REJECTED, 서버가 없어도 REJECTED
    sent = stand(bench, attempt=4)
    reject(bench, sent)
    assert results[-1] == ("T-5", 4, *REJECTED)
    fms._stand.server_is_ready = lambda: False
    assert stand(bench, attempt=5) is None
    assert results[-1] == ("T-5", 5, *REJECTED)


def test_stand_blocked_by_estop_reports_rejected(bench):
    fms = bench.fms
    results = spy(fms.core, "on_stand_result")
    assert stand(bench) is None                       # 비상정지 값을 아직 모름
    assert results == [("T-5", 2, *REJECTED)]
    bench.post_estop(True, 1)
    fms._drain()
    assert stand(bench, attempt=3) is None            # 정지 중
    assert results[-1] == ("T-5", 3, *REJECTED)
    assert bench.goals(STAND) == []


def test_stand_cancel_sent(bench):
    fms = bench.fms
    estop_clear(bench)
    sent = stand(bench)
    accept(bench, sent)
    bench.post_estop(True, 2)                         # 취소는 정지 중에도 나간다
    fms._drain()
    cancel(bench)
    assert sent.cancels == 1
    cancel(bench, attempt=9)                          # 모르는 시도 번호는 아무 일 없음
    assert sent.cancels == 1


# ---- 설계 D-7: 수락 전에 온 취소는 수락되는 즉시 나간다(비상정지의 유일한 멈춤 길) ----
def test_stand_cancel_before_accept(bench):
    fms = bench.fms
    results = spy(fms.core, "on_stand_result")
    estop_clear(bench)
    sent = stand(bench)
    cancel(bench)
    assert sent.cancels == 0
    accept(bench, sent)
    assert sent.cancels == 1
    sent = stand(bench, attempt=3)
    cancel(bench, attempt=3)
    reject(bench, sent)
    assert sent.cancels == 0 and results == [("T-5", 3, *REJECTED)]


# ---- Review Focus 5: 준비 판정은 바뀔 때만 코어에 ----
@pytest.mark.parametrize("why, state", [
    ("stale", {"ago": 1.6}),
    ("state=ERROR:ARM_FAULT", {"state": "ERROR", "detail": "ARM_FAULT"}),
    ("lock", {"lock": False}),
    ("mode", {"mode": "REAL"}),
])
def test_stand_ready_flags(bench, why, state):
    fms = bench.fms
    ready = spy(fms.core, "on_stand_ready")
    logged = []
    fms.get_logger().info = lambda text, *a, **k: logged.append(text)
    bench.post_mode("TEST")
    bench.tick(2)
    assert ready == []                                # 한 번도 받지 않음: 처음 값(거짓) 그대로
    for _ in range(5):
        bench.post_stand_state()
        bench.tick()
    assert ready == [(True,)]
    for _ in range(3):
        bench.post_stand_state(**state)
        bench.tick()
    assert ready == [(True,), (False,)]
    notes = [t for t in logged if t.startswith("stand node not ready")]
    assert len(notes) == 1 and notes[0].startswith(f"stand node not ready: {why}")


def test_stand_state_not_in_arm_states(bench):
    fms = bench.fms
    arm_inputs = spy(fms.core, "on_arm_state")
    arm_blocked = spy(fms.core, "set_arm_mode_blocked")
    bench.post_mode("TEST")
    bench.tick(3)
    arm_before = fms._arm_states["arm_ship"][0]
    topic = fms.contract.name("stand_state", arm="arm_ship")
    [sub] = [s for s in fms.subscriptions if s.topic_name == topic]
    sub.callback(ArmState(arm_id="arm_ship", state="ERROR", lock=False, mode="REAL",
                          boot_id="stand-boot"))
    bench.tick(3)
    assert fms._stand_state[0].state == "ERROR"
    assert fms._arm_states["arm_ship"][0].state == "IDLE"
    assert fms._arm_states["arm_ship"][0].boot_id == arm_before.boot_id
    assert not [a for a in arm_inputs if a[0] == "arm_ship" and a[1] == "ERROR"]
    assert not [a for a in arm_blocked if a[0] == "arm_ship" and a[1]]


def test_rl_basket_ready_service(bench):
    fms = bench.fms
    asked = spy(fms.core, "on_rl_basket_ready")
    assert fms.contract.name("rl_basket_ready") in [s.srv_name for s in fms.services]

    def call(rid, robot):
        return fms._on_rl_basket_ready(RobotCommand.Request(request_id=rid, robot_id=robot),
                                       RobotCommand.Response())
    first, again = call("R-1", "arm_ship"), call("R-1", "arm_ship")
    assert (first.accepted, first.reason, first.request_id) == (True, "", "R-1")
    assert again.accepted and len(asked) == 1
    other = call("R-2", "pode1")
    assert (other.accepted, other.reason) == (False, "UNKNOWN_TARGET")
    assert len(asked) == 1
    assert [r[:5] for r in fms.command_reports if r[0] in ("R-1", "R-2")] == [
        ("R-1", "rl_basket_ready", "arm_ship", "ACCEPTED", ""),
        ("R-2", "rl_basket_ready", "pode1", "REJECTED", "UNKNOWN_TARGET")]
