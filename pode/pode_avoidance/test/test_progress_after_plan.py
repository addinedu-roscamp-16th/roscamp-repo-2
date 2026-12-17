"""12-17: 무진행 감시(8 s)는 길 찾던 시간을 세지 않는다. 계획이 정해진 시각부터 다시 센다."""
import types

import numpy as np
import pode_avoidance.lidar_avoidance as la


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make_node(clock, choice):
    node = la.SensorFusion.__new__(la.SensorFusion)
    log = types.SimpleNamespace(info=lambda *a, **k: None, warn=lambda *a, **k: None)
    node.get_logger = lambda: log
    node.sensors_ready = lambda: True
    node.footprint_points = lambda: np.array([[0.17, 0.0]])
    node.publish_cmd = lambda *a: None
    node.set_status = lambda *a, **k: None
    node.blocked = []
    node.block_motion = lambda reason: node.blocked.append(reason)

    def slow_search(*_):
        clock.t += 15.0  # Pi에서 잰 길 찾기 시간
        return choice
    node.choose_direction = slow_search
    node.odom = (0.0, 0.0, 0.0, clock.t)
    node.__dict__.update(
        avoid_state='REPLAN', reference_yaw=0.0, avoid_started=clock.t - 1.0,
        replan_started=clock.t - 1.0, progress_pose=(0.0, 0.0, 0.0), progress_time=clock.t - 1.0,
        total_plans=0, replan_count=0, plan_history=[], force_replan=False,
        failed_paths=[], failed_turns=[], failed_arcs=[], recovery_count=0)
    return node


def test_plan_resets_progress_after_slow_search(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(la.time, 'monotonic', clock)
    node = make_node(clock, (1, 30, 0.05, 0.0))
    node.control_obstacle(0.0, 0.15)
    assert node.avoid_state == 'AVOID_TURN'
    assert node.progress_time == clock.t
    # 다음 주기: 아직 안 움직였어도 길 찾던 15 s는 세지 않는다
    clock.t += 0.05
    assert node.update_progress(0.0, 0.0, 0.0, clock.t)
    # 움직이라고 한 뒤 8 s 넘게 그대로면 여전히 막힘으로 본다
    assert not node.update_progress(0.0, 0.0, 0.0, clock.t + la.NO_PROGRESS_TIMEOUT + 0.1)


def test_no_plan_keeps_progress_reference(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(la.time, 'monotonic', clock)
    node = make_node(clock, None)
    before = node.progress_time
    node.control_obstacle(0.0, 0.15)
    assert node.avoid_state == 'REPLAN'
    assert node.progress_time == before
