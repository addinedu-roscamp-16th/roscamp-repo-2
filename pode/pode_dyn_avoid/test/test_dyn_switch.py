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
