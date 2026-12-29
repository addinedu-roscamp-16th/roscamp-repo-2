"""여러 물체 추적(tracks.py) 시험. ROS 없이 돈다. 시각은 초, 자리는 odom 틀."""

import math
import random

import pytest
from pode_vision import tracks as T

DT = 0.1


def run(tracker, frames, t0=100.0):
    """frames: 프레임마다 [(종류, x, y)]. None이면 그 프레임은 놓침(검출 메시지 없음)."""
    t = t0
    for items in frames:
        if items is not None:
            tracker.update(t, items)
        t += DT
    return t - DT


def by_id(tracker, now):
    return {e["id"]: e for e in tracker.snapshot(now)}


def test_passing_person_speed_and_prediction():
    rng = random.Random(1)
    tr = T.Tracker()
    frames = [[("person", 0.5 * k * DT + rng.gauss(0, 0.02), 1.0 + rng.gauss(0, 0.02))]
              for k in range(30)]
    last = run(tr, frames)
    (e,) = tr.snapshot(last + 0.05)
    assert e["kind"] == "person" and e["valid"] and e["samples"] == 30
    assert e["vx"] == pytest.approx(0.5, abs=0.06)
    assert abs(e["vy"]) < 0.06
    assert e["speed"] == pytest.approx(0.5, abs=0.06)
    # 2초 뒤 자리: 지금(측정 뒤 0.05 s)부터 2 s 등속
    assert e["age_s"] == pytest.approx(0.05)
    assert e["x2"] == pytest.approx(e["x"] + e["vx"] * 2.05, abs=1e-9)
    assert e["x2"] == pytest.approx(0.5 * (last - 100.0 + 2.05), abs=0.15)
    assert e["y2"] == pytest.approx(1.0, abs=0.15)


def test_standing_person_has_no_speed():
    rng = random.Random(2)
    tr = T.Tracker()
    last = run(tr, [[("person", 1.2 + rng.gauss(0, 0.02), -0.3 + rng.gauss(0, 0.02))]
                    for _ in range(30)])
    (e,) = tr.snapshot(last)
    assert e["valid"] and e["speed"] < 0.05
    assert math.hypot(e["x2"] - 1.2, e["y2"] + 0.3) < 0.12


def test_two_people_crossing_keep_their_ids():
    rng = random.Random(3)
    tr = T.Tracker()
    v = 0.5 / math.sqrt(2)
    frames = []
    for k in range(40):   # 둘이 X자로 엇갈린다(k = 20에서 같은 자리)
        s = (k - 20) * DT * v
        frames.append([("person", 1.0 + s + rng.gauss(0, 0.01), s + rng.gauss(0, 0.01)),
                       ("person", 1.0 + s + rng.gauss(0, 0.01), -s + rng.gauss(0, 0.01))])
    last = run(tr, frames)
    tracks = by_id(tr, last)
    assert sorted(tracks) == [1, 2]
    end = (40 - 1 - 20) * DT * v
    assert tracks[1]["y"] == pytest.approx(end, abs=0.1)   # 1번은 y < 0에서 시작해 +y로 감
    assert tracks[2]["y"] == pytest.approx(-end, abs=0.1)
    assert tracks[1]["vy"] > 0.25 and tracks[2]["vy"] < -0.25


def test_side_by_side_people_and_kind_must_match():
    tr = T.Tracker()
    frames = [[("person", 1.0, 0.0), ("object", 1.0, 0.02), ("person", 1.0, 0.4)] for _ in range(10)]
    last = run(tr, frames)
    tracks = by_id(tr, last)
    assert sorted(tracks) == [1, 2, 3]
    assert [tracks[i]["kind"] for i in (1, 2, 3)] == ["person", "object", "person"]
    assert all(t["samples"] == 10 for t in tracks.values())


def test_label_dropouts_keep_one_person_track():
    # YOLO가 이름표를 절반쯤 놓쳐도(라이다 덩어리는 unknown으로 남는다) 걷는 사람은 번호 하나로 이어진다
    # 0.2 m 뒤에 이름표 없는 벽 덩어리가 있어도 벽으로 옮겨 가지 않는다
    for seed in range(20):
        rng = random.Random(seed)
        tr = T.Tracker()
        frames = [[("person" if k < 3 or rng.random() < 0.5 else "unknown",
                    0.04 * k + rng.gauss(0, 0.02), rng.gauss(0, 0.02)), ("unknown", 0.6, 0.2)]
                  for k in range(30)]
        last = run(tr, frames)
        tracks = by_id(tr, last)
        assert sorted(tracks) == [1, 2]
        assert tracks[1]["kind"] == "person" and tracks[1]["samples"] == 30
        assert tracks[1]["vx"] == pytest.approx(0.4, abs=0.08)
        assert tracks[2]["kind"] == "unknown" and tracks[2]["speed"] < 0.05


def test_label_is_held_for_a_while_then_dropped():
    tr = T.Tracker()
    last = run(tr, [[("person", 1.0, 0.0)] for _ in range(5)])
    last = run(tr, [[("unknown", 1.0, 0.0)] for _ in range(8)], t0=last + DT)   # 0.8 s: 아직 사람
    assert by_id(tr, last)[1]["kind"] == "person"
    last = run(tr, [[("unknown", 1.0, 0.0)] for _ in range(5)], t0=last + DT)   # 1.3 s: 이름표만 내린다
    (e,) = tr.snapshot(last)
    assert (e["id"], e["kind"], e["samples"], e["valid"]) == (1, "unknown", 18, True)
    last = run(tr, [[("person", 1.0, 0.0)] for _ in range(2)], t0=last + DT)
    (e,) = tr.snapshot(last)
    assert (e["id"], e["kind"]) == (1, "person")


def test_one_stray_label_does_not_make_a_person():
    tr = T.Tracker()
    last = run(tr, [[("person" if k == 5 else "unknown", 1.0, 0.0)] for k in range(8)])
    (e,) = tr.snapshot(last)
    assert (e["id"], e["kind"], e["samples"]) == (1, "unknown", 8)


def test_dropouts_within_reset_gap_keep_the_track():
    tr = T.Tracker()
    frames = [[("person", 0.05 * k, 0.0)] if k not in (10, 11, 12) else None for k in range(25)]
    last = run(tr, frames)   # 0.4 s 빈 틈(10 ~ 12 놓침): reset_gap_s 0.5 안
    (e,) = tr.snapshot(last)
    assert e["id"] == 1 and e["samples"] == 22
    assert e["vx"] == pytest.approx(0.5, abs=0.05)


def test_gap_longer_than_reset_gap_starts_a_new_track():
    tr = T.Tracker()
    frames = [[("person", 1.0, 0.0)] if k < 10 or k > 15 else None for k in range(20)]
    last = run(tr, frames)   # 0.6 s 빈 틈
    (e,) = tr.snapshot(last)
    assert e["id"] == 2 and e["samples"] == 4 and not e["valid"]


def test_gate_rejects_a_jump():
    tr = T.Tracker()
    last = run(tr, [[("person", 1.0, 0.0)] for _ in range(10)])
    tr.update(last + DT, [("person", 1.5, 0.0)])
    tracks = by_id(tr, last + DT)
    assert tracks[1]["x"] == pytest.approx(1.0) and tracks[1]["samples"] == 10
    assert tracks[2]["x"] == pytest.approx(1.5) and tracks[2]["samples"] == 1


def test_valid_needs_samples_duration_and_freshness():
    tr = T.Tracker()
    last = run(tr, [[("person", 1.0, 0.0)] for _ in range(4)])
    assert not tr.snapshot(last)[0]["valid"]          # 4개
    last = run(tr, [[("person", 1.0, 0.0)]], t0=last + DT)
    assert tr.snapshot(last)[0]["valid"]              # 5개, 0.4 s
    (e,) = tr.snapshot(last + 0.49)
    assert e["valid"]                                 # max_age_s 0.5 안
    assert tr.snapshot(last + 0.6) == []              # reset_gap_s 넘으면 버림


def test_old_frame_does_not_move_a_track():
    tr = T.Tracker()
    last = run(tr, [[("person", 1.0, 0.0)] for _ in range(6)])
    tr.update(last - 0.05, [("person", 1.02, 0.0)])   # 늦게 온 앞 시각 프레임: 짝이 없어 새 추적
    assert by_id(tr, last)[1]["samples"] == 6


def test_moved_rotates_velocity_and_moves_positions():
    e = {"x": 1.0, "y": 0.0, "x2": 2.0, "y2": 0.0, "vx": 0.5, "vy": 0.0}
    (m,) = T.moved([e], 10.0, 20.0, math.pi / 2)
    assert (m["x"], m["y"]) == pytest.approx((10.0, 21.0))
    assert (m["x2"], m["y2"]) == pytest.approx((10.0, 22.0))
    assert (m["vx"], m["vy"]) == pytest.approx((0.0, 0.5))


def test_cv_kalman_matches_source_constants():
    p = T.TrackParams()
    assert (p.accel_std, p.initial_velocity_std, p.max_age_s, p.reset_gap_s, p.min_samples,
            p.min_duration_s, p.gate, p.horizon_s, p.step_s) == (0.15, 0.20, 0.5, 0.5, 5, 0.3, 9.21,
                                                                 2.0, 0.1)
    assert len(T.predict(0, 0, 1, 0, 0, p)) == 21
    assert p.measurement_std == 0.05   # 출처 0.01에서 바꿈(tracks.py 머리, 아래 시험)


def test_source_measurement_std_splits_a_noisy_walker():
    # 2 cm 잡음으로 0.4 m/s 걷는 사람: 출처 0.01이면 게이트에 걸려 번호가 갈리고, 0.05면 하나로 이어진다
    def made(std, seed):
        rng = random.Random(seed)
        tr = T.Tracker(T.TrackParams(measurement_std=std))
        run(tr, [[("person", 0.04 * k + rng.gauss(0, 0.02), 1.0 + rng.gauss(0, 0.02))] for k in range(30)])
        return tr.next_id - 1

    assert max(made(0.05, s) for s in range(20)) == 1
    assert sum(made(0.01, s) for s in range(20)) > 40


def test_assignment_keeps_both_ids_when_the_cheapest_pair_would_steal_one():
    # 가장 싼 짝(0.06 → 1번)부터 정하면 -0.08은 1번에만 게이트 안이라 새 번호가 된다. 둘 다 이어야 한다
    tr = T.Tracker()
    tr.update(100.0, [("person", 0.0, 0.0), ("person", 0.15, 0.0)])
    tr.update(100.1, [("person", 0.06, 0.0), ("person", -0.08, 0.0)])
    tracks = by_id(tr, 100.1)
    assert sorted(tracks) == [1, 2]
    assert tracks[1]["x"] < 0.0 < tracks[2]["x"] < 0.15


def test_assignment_matches_as_many_as_the_gate_allows():
    assert T.assign([[1.0, 2.0], [0.5, T.FAR]]) == [(0, 1), (1, 0)]
    assert T.assign([[T.FAR, T.FAR]]) == []
    assert sorted(T.assign([[3.0], [1.0], [2.0]])) == [(1, 0)]
    assert T.assign([]) == []
