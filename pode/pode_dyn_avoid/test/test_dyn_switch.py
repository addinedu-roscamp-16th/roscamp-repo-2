"""dyn_switch의 판단 함수(ROS 없이)."""
import math

import pytest

dyn = pytest.importorskip('pode_dyn_avoid.dyn_switch')


def test_bearing_right_is_positive():
    # 로봇 (0,0) 동쪽을 봄: 오른쪽(남쪽) 점은 +, 왼쪽(북쪽) 점은 -
    b, d = dyn.bearing_to((0.0, 0.0, 0.0), (1.0, -1.0))
    assert b == pytest.approx(45.0) and d == pytest.approx(math.sqrt(2))
    b, _ = dyn.bearing_to((0.0, 0.0, math.pi / 2), (-1.0, 1.0))
    assert b == pytest.approx(-45.0)


def box(lo, hi, dist=None, name='person'):
    return {'class_name': name, 'left_angle': lo, 'right_angle': hi, 'confidence': 0.9, 'distance_m': dist}


def test_person_match_needs_direction_and_distance():
    assert dyn.person_matches(5.0, 0.40, [box(-2.0, 4.0, 0.45)])          # 상자 +3° 안, 거리 0.05 차
    assert not dyn.person_matches(8.0, 0.40, [box(-2.0, 4.0, 0.45)])      # 방향 밖
    assert not dyn.person_matches(0.0, 0.40, [box(-2.0, 4.0, 0.70)])      # 거리 0.30 차
    assert dyn.person_matches(0.0, 0.40, [box(-2.0, 4.0, None)])          # 라이다 거리 없으면 방향만
    assert not dyn.person_matches(0.0, 0.40, [box(-2.0, 4.0, 0.40, 'cart')])
    assert not dyn.person_matches(0.0, 0.40, [])


def test_parse_risk():
    assert dyn.parse_risk('{"valid": true, "risk": "COLLISION", "ttc": 1.2}') == (True, 1.2)
    assert dyn.parse_risk('{"valid": true, "risk": "NO_COLLISION_IN_HORIZON"}') == (False, None)
    assert dyn.parse_risk('{"valid": false, "risk": "UNKNOWN"}') == (False, None)
    assert dyn.parse_risk('not json') == (False, None)


def test_classify_supervisor_lines():
    assert dyn.classify('[V424 LAUNCH] LIVE waiting for valid inputs and Enter') == 'launch'
    assert dyn.classify('[V424 READY] 센서 준비 완료') == 'ready'
    assert dyn.classify('[V424 NOT READY] 입력 상태 변경') == 'not_ready'
    assert dyn.classify('[V424 ARMED] LIVE. Ctrl+C to stop') == 'armed'
    assert dyn.classify('[WAIT] Enter ignored. Wait for READY.') == 'enter_ignored'
    assert dyn.classify('[V424 STOP] COMPLETED 0.100 m odom target') == 'done'
    assert dyn.classify('[V424 STOP] trial limit time_limit') == 'failed'
    assert dyn.classify('[V424 CMD] t=1.0') is None


def test_topics_live_under_the_robot():
    t = dyn.v424_topics('pode1')
    assert t['/cmd_vel'] == '/pode1/avoid_dyn/cmd_vel'
    assert t['/amr/vision_detections'] == '/pode1/person_detections'
    assert t['/human_tracking/collision_risk'] == '/pode1/dyn/human_tracking/collision_risk'
    assert all(v.startswith('/pode1/') for v in t.values())


def test_ahead_box_distance_and_inner_lateral():
    # 12-22 (다): 상자 라이다 거리 0.6 m 안, 상자 안쪽 끝 옆 거리 0.3 m 안
    hit = dyn.ahead_box([box(-5.0, 5.0, 0.5)])
    assert hit is not None and hit[1] == pytest.approx(0.5) and hit[2] == 0.0      # 정면을 걸침
    assert dyn.ahead_box([box(-5.0, 5.0, 0.65)]) is None                             # 0.6 m 밖
    # 10:42:22 실물: 오른쪽 +25 ~ +29°, 0.39 m → 안쪽 끝 옆 0.16 m: 이제 잡는다
    assert dyn.ahead_box([box(25.0, 29.0, 0.39)]) is not None
    assert dyn.ahead_box([box(40.0, 50.0, 0.5)]) is None                             # 옆 0.32 m
    assert dyn.ahead_box([box(-5.0, 5.0, None)]) is None                             # 라이다 거리 없음
    assert dyn.ahead_box([box(-5.0, 5.0, 0.4, 'cart')]) is None
    near = dyn.ahead_box([box(-5.0, 5.0, 0.55), box(10.0, 20.0, 0.3)])
    assert near[1] == pytest.approx(0.3)                                              # 가까운 것


def test_spot_at_uses_right_positive_bearing():
    x, y = dyn.spot_at((0.0, 0.0, 0.0), 90.0, 1.0)      # 동쪽을 볼 때 오른쪽 90° = 남쪽
    assert x == pytest.approx(0.0, abs=1e-9) and y == pytest.approx(-1.0)
    b, d = dyn.bearing_to((1.0, 2.0, 0.7), dyn.spot_at((1.0, 2.0, 0.7), -20.0, 0.4))
    assert b == pytest.approx(-20.0) and d == pytest.approx(0.4)


class _Log:
    def __init__(self):
        self.lines = []

    def info(self, text, **_):
        self.lines.append(text)

    warn = info


class _Stub:
    """DynSwitch의 (다) 판단 · 정적 후보 막기만 ROS 없이 돌린다."""
    def __init__(self, spot=(0.3, 0.0), boxes=None):
        self.person_odom = (0.0, *spot)
        self.boxes = [box(-5.0, 5.0, 0.3)] if boxes is None else boxes
        self.early_frames, self.last_candidate_at, self.choice = [], -10.0, None
        self.sent, self.log = [], _Log()
        self.active = None
        self.lock = __import__('threading').RLock()

    def get_logger(self):
        return self.log

    def dyn_alive(self):
        return True

    def odom_to_map(self, x, y):
        return (x, y)

    def pose(self):
        return (0.0, 0.0, 0.0)

    def recent_detections(self):
        return self.boxes

    def publish_person_candidate(self, now, spot, pose, why):
        self.last_candidate_at = now
        self.sent.append(why)
        self.choice = ('dyn', now, why)


def test_early_needs_two_of_last_three_frames():
    s = _Stub()
    run = lambda now: dyn.DynSwitch.early_candidate(s, now)
    hit = (0.0, 0.4, 0.0)
    s.early_frames = [(0.0, hit)]
    assert not run(0.1)                                   # 1장
    s.early_frames = [(0.0, hit), (0.1, None), (0.2, hit)]
    assert run(0.25) and s.sent == ['EARLY']              # 3장 중 2장(깜빡임 사이)
    s.sent = []
    s.early_frames = [(0.0, hit), (0.1, None), (0.2, None)]
    assert not run(0.25)
    s.early_frames = [(0.0, hit), (0.1, hit)]
    assert not run(0.7)                                   # 0.5 s 지남


def test_static_candidate_held_while_person_choice_alive():
    s = _Stub()
    held = lambda now: dyn.DynSwitch.person_choice_held(s, now)
    s.choice = ('dyn', 0.0, 'EARLY')
    assert held(1.0) and not held(dyn.CHOICE_KEEP_S + 0.1)
    s.choice = ('dyn', 0.0, 'COLLISION ttc=1.0')
    assert held(1.0)
    s.choice = ('dyn', 0.0, 'PERSON')              # (나)는 정적 후보 자체라 막지 않음
    assert not held(1.0)
    s.choice = ('static', 0.0, 'OBJECT')
    assert not held(1.0)
