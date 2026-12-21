"""12-21: 회피 끝 합류 확인 TF. 스캔 시각 TF가 늦으면 최근 TF, 그것도 없으면 2 s 기다린 뒤 인계."""
import types

import pode_avoidance.lidar_avoidance as la
from builtin_interfaces.msg import Time as TimeMsg
from geometry_msgs.msg import TransformStamped
from rclpy.time import Time


class Log:
    def info(self, *_a, **_k):
        pass

    warn = info


def node(reference=None, latest=None, latest_age=0.1, now=100.0):
    n = la.SensorFusion.__new__(la.SensorFusion)
    n.static_map = (None, None, 'map', None)
    n.scan_data = types.SimpleNamespace(header=types.SimpleNamespace(frame_id='rplidar_link'))
    n.map_reference = lambda _scan: reference
    n.map_tf_error = ''
    n.rejoin_tf_since = None
    n.handoffs, n.cmds = [], []
    n.require_handoff = n.handoffs.append
    n.publish_cmd = lambda v, w: n.cmds.append((v, w))
    n.get_logger = lambda: Log()
    n.get_clock = lambda: types.SimpleNamespace(now=lambda: Time(seconds=now))

    def lookup(_target, _source, _when):
        if latest is None:
            raise la.TransformException('no TF')
        t = TransformStamped()
        sec = now - latest_age
        t.header.stamp = TimeMsg(sec=int(sec), nanosec=int(round((sec % 1) * 1e9)))
        t.transform.translation.x, t.transform.translation.y = latest
        t.transform.rotation.w = 1.0
        return t
    n.tf_buffer = types.SimpleNamespace(lookup_transform=lookup)
    return n


def test_scan_time_tf_is_used_first():
    n = node(reference=(None, None, None, None, None, (1.0, 2.0, 0.5)))
    assert n.rejoin_lidar_pose() == (1.0, 2.0, 0.5)
    assert n.handoffs == []


def test_latest_tf_when_scan_time_tf_is_late():
    n = node(latest=(1.5, 0.6), latest_age=0.7)
    assert n.rejoin_lidar_pose() == (1.5, 0.6, 0.0)
    assert n.handoffs == [] and n.rejoin_tf_since is None


def test_waits_then_hands_off_after_2_s(monkeypatch):
    n = node()
    clock = [10.0]
    monkeypatch.setattr(la.time, 'monotonic', lambda: clock[0])
    assert n.rejoin_lidar_pose() is None and n.handoffs == []
    clock[0] = 11.9
    assert n.rejoin_lidar_pose() is None and n.handoffs == []
    assert n.cmds and all(c == (0.0, 0.0) for c in n.cmds)          # 기다리는 동안 멈춤
    clock[0] = 12.0
    assert n.rejoin_lidar_pose() is None
    assert n.handoffs == ['REJOIN_TF_UNAVAILABLE']


def test_tf_back_within_wait_resets(monkeypatch):
    n = node()
    clock = [10.0]
    monkeypatch.setattr(la.time, 'monotonic', lambda: clock[0])
    n.rejoin_lidar_pose()
    n.tf_buffer = node(latest=(0.3, 0.4)).tf_buffer
    clock[0] = 11.0
    assert n.rejoin_lidar_pose() == (0.3, 0.4, 0.0)
    assert n.rejoin_tf_since is None and n.handoffs == []


def test_too_old_latest_tf_counts_as_missing(monkeypatch):
    n = node(latest=(1.0, 1.0), latest_age=3.0)
    monkeypatch.setattr(la.time, 'monotonic', lambda: 10.0)
    assert n.rejoin_lidar_pose() is None
    assert 'old' in n.map_tf_error
