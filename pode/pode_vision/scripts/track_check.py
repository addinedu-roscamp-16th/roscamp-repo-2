#!/usr/bin/env python3
"""사람 속도 실물 확인: 한 로봇의 검출과 추적을 몇 초 받아, 사람이 person으로 나왔는지와 속도를 적는다.

    python3 track_check.py pode1 12 stand.jsonl   # 12 s 동안 받는다. 받은 그대로를 stand.jsonl에 남긴다

받기만 한다(바퀴 명령 없음). ROS 환경(통신 설정과 pode_vision 작업 공간)은 부르는 쪽이 읽어 둔다.
"""
import json
import math
import statistics
import sys
import time
from collections import Counter

ENOUGH = 5     # 이만큼 측정한 추적의 속도만 센다(tracks.py min_samples와 같다)
FRESH_S = 0.5  # 마지막 측정이 이보다 오래된 속도는 세지 않는다(tracks.py max_age_s와 같다)


def people_now(snapshot):
    """지금 재고 있는 사람 추적. 추적의 valid는 보지 않는다: 위치 추정(AMCL)이 없으면 늘 거짓이지만 속도는 맞다."""
    return [t for t in snapshot["tracks"] if t["kind"] == "person" and t["samples"] >= ENOUGH and 0.0 <= t["age_s"] <= FRESH_S]


def summary(detections, snapshots, seconds):
    """검출 묶음마다의 종류 목록들과 추적 사전들 → 적을 줄 목록."""
    kinds = Counter(k for d in detections for k in set(d))
    n = len(detections)
    out = [f"검출 묶음 {n}번({n / seconds:.1f} Hz). 그 종류가 든 묶음: person {kinds['person']}, robot {kinds['robot']}, object {kinds['object']}, "
           f"unknown {kinds['unknown']}, camera_lost {kinds['camera_lost']}, scan_lost {kinds['scan_lost']}"]
    frames = Counter(s["frame"] for s in snapshots)
    out.append(f"추적 {len(snapshots)}번({len(snapshots) / seconds:.1f} Hz): 틀 {dict(frames)}, 유효 {sum(s['valid'] for s in snapshots)}번")
    people = {}
    for s in snapshots:
        for t in people_now(s):
            people.setdefault((s["frame"], t["id"]), []).append(t)
    if not people:
        out.append(f"사람 추적 없음({ENOUGH}번 넘게 잰 person이 없다)")
    for (frame, k), ts in people.items():
        speed = [t["speed"] for t in ts]
        a, b = ts[0], ts[-1]
        out.append(f"사람 #{k}({frame}): 측정 {b['samples']}번, 속도 가운데값 {statistics.median(speed):.2f} · 최대 {max(speed):.2f} m/s, "
                   f"처음 ({a['x']:.2f}, {a['y']:.2f}) -> 끝 ({b['x']:.2f}, {b['y']:.2f}), 옮긴 거리 {math.dist((a['x'], a['y']), (b['x'], b['y'])):.2f} m, "
                   f"유효 {sum(t['valid'] for t in ts)}/{len(ts)}")
    return out


def live(kinds, snapshot):
    """지금 보이는 것 한 줄. None은 앞 줄 뒤로 온 것이 없음."""
    now = "검출이 안 온다" if kinds is None else " ".join(f"{k} {v}" for k, v in sorted(Counter(kinds).items())) or "없음"
    if snapshot is None:
        return f"보이는 것: {now} | 사람 속도: 추적이 안 온다"
    people = [f"#{t['id']} {t['speed']:.2f} m/s (vx {t['vx']:+.2f}, vy {t['vy']:+.2f}, 측정 {t['samples']})"
              for t in people_now(snapshot)]
    return f"보이는 것: {now} | 사람 속도: {', '.join(people) or '없음'}"


def main():
    ns, seconds, path = sys.argv[1], float(sys.argv[2]), sys.argv[3]
    import rclpy
    from rclpy.qos import QoSProfile, ReliabilityPolicy
    from std_msgs.msg import String
    from vision_msgs.msg import Detection3DArray
    rclpy.init()
    node = rclpy.create_node("track_check", namespace=ns)
    detections, snapshots = [], []
    # 이 PC에서 이 PC로 받는다. BEST_EFFORT 구독은 보내는 쪽 QoS가 무엇이든 맞는다
    qos = QoSProfile(depth=20, reliability=ReliabilityPolicy.BEST_EFFORT)
    node.create_subscription(Detection3DArray, "vision/detections", lambda m: detections.append(
        [d.results[0].hypothesis.class_id for d in m.detections if d.results]), qos)
    node.create_subscription(String, "vision/tracks", lambda m: snapshots.append(json.loads(m.data)), qos)
    wait = time.monotonic() + 10.0   # 서로 찾는 시간은 재는 시간에 넣지 않는다
    while not (detections and snapshots) and time.monotonic() < wait:
        rclpy.spin_once(node, timeout_sec=0.1)
    detections.clear()
    snapshots.clear()
    print(f"시작: {seconds:.0f} s 동안 받는다", flush=True)
    t0 = time.monotonic()
    shown, seen = t0, (0, 0)
    while (now := time.monotonic()) - t0 < seconds:
        rclpy.spin_once(node, timeout_sec=0.1)
        if now - shown >= 1.0:
            shown = now
            new = [rows[-1] if len(rows) > k else None for rows, k in zip((detections, snapshots), seen, strict=True)]
            seen = len(detections), len(snapshots)
            print(f"[{now - t0:4.0f} s] {live(*new)}", flush=True)
    with open(path, "w", encoding="utf-8") as f:
        f.writelines(json.dumps(x) + "\n" for x in [{"detections": detections}, *snapshots])
    print("결과:", *summary(detections, snapshots, seconds), sep="\n  ")
    node.destroy_node()
    rclpy.shutdown()


if __name__ == "__main__":
    main()
