"""카메라 영상 시각 측정 (시험 도구, 설치하지 않음, 아무것도 내지 않음).

camera/image_raw를 dock_server와 같은 QoS(sensor_data)로 받아 다음을 잰다.
- 간격: 이웃한 영상 header.stamp의 차. 0.3 s(image_timeout_s)를 넘은 횟수.
- 받는 지연: 받은 시각 - header.stamp. stamp는 camera_rx가 영상을 풀어 낸 시각(같은 PC 시계)이라
  camera_rx → 구독자 사이의 지연만 보인다. 카메라 촬영 → camera_rx 사이(핑키 인코딩 · 망 · 디코딩)는
  여기서 안 보인다(--save로 따로 잼).
- 제어 주기 나이: 20 Hz(dock.yaml control_hz)마다 now - 마지막 stamp. dock_server가 영상을
  "오래됨"으로 보는 조건(now - stamp > image_timeout_s)과 같은 식이다. 이 값이 0.3 s를 넘은
  주기 수가 실물에서 CAMERA_LOST가 날 수 있는 횟수다.

--csv FILE: 영상마다 받은 시각과 stamp(ns)를 남긴다(구간별 원인 분석용).

--save DIR: 1초마다 받은 영상 한 장을 "받은 시각(ms)"을 파일 이름에 넣어 저장한다. 카메라 앞에
노트북 화면의 ms 시계를 두면, 사진 속 시계와 파일 이름의 차가 촬영 → camera_rx 지연이다.

    ROS_DOMAIN_ID=43 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST \
      python3 test/cam_timing_probe.py --robot pode3 --duration 60
"""
from __future__ import annotations

import argparse
import sys
import threading
import time
from pathlib import Path

import rclpy
from rclpy.callback_groups import MutuallyExclusiveCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import Image

LIMIT_S = 0.3          # dock.yaml image_timeout_s (바꾸지 않음, 비교에만 씀)
CONTROL_HZ = 20.0      # dock.yaml control_hz


def pct(values, q):
    if not values:
        return float("nan")
    s = sorted(values)
    return s[min(len(s) - 1, int(round(q / 100.0 * (len(s) - 1))))]


class Probe(Node):
    def __init__(self, robot, save_dir, csv_path=None):
        super().__init__("cam_timing_probe", namespace=f"/{robot}")
        self.lock = threading.Lock()
        self.csv = open(csv_path, "w") if csv_path else None
        if self.csv:
            self.csv.write("recv_ns,stamp_ns\n")
        self.save_dir = save_dir
        self.last_save = 0.0
        self.last_stamp = None
        self.gaps, self.delays, self.ages = [], [], []
        self.frames = 0
        self.ticks = 0
        self.late_ticks = 0
        self.late_runs = []          # 0.3 s 넘은 주기가 이어진 구간 (시작 시각, 최대 나이)
        self._run = None
        self.create_subscription(
            Image, "camera/image_raw", self._on_image, qos_profile_sensor_data,
            callback_group=MutuallyExclusiveCallbackGroup())
        self.create_timer(1.0 / CONTROL_HZ, self._tick,
                          callback_group=MutuallyExclusiveCallbackGroup())
        self.t0 = self.now()

    def now(self):
        return self.get_clock().now().nanoseconds * 1e-9

    def _on_image(self, msg):
        now_ns = self.get_clock().now().nanoseconds
        now = now_ns * 1e-9
        stamp_ns = msg.header.stamp.sec * 1_000_000_000 + msg.header.stamp.nanosec
        stamp = stamp_ns * 1e-9
        with self.lock:
            if self.csv:
                self.csv.write(f"{now_ns},{stamp_ns}\n")
            if self.last_stamp is not None:
                self.gaps.append(stamp - self.last_stamp)
            self.last_stamp = stamp
            self.delays.append(now - stamp)
            self.frames += 1
        if self.save_dir and now - self.last_save >= 1.0:
            self.last_save = now
            self._save(msg, now)

    def _save(self, msg, now):
        import cv2
        import numpy as np
        if msg.encoding != "bgr8":
            return
        img = np.frombuffer(msg.data, np.uint8).reshape(msg.height, msg.width, 3)
        cv2.imwrite(str(self.save_dir / f"recv_{int(round(now * 1000))}.jpg"), img)

    def _tick(self):
        now = self.now()
        with self.lock:
            if self.last_stamp is None:
                return
            age = now - self.last_stamp
            self.ages.append(age)
            self.ticks += 1
            if age > LIMIT_S:
                self.late_ticks += 1
                if self._run is None:
                    self._run = [now - self.t0, age]
                    self.late_runs.append(self._run)
                else:
                    self._run[1] = max(self._run[1], age)
            else:
                self._run = None

    def report(self, final=False):
        with self.lock:
            gaps, delays, ages = list(self.gaps), list(self.delays), list(self.ages)
            frames, ticks, late = self.frames, self.ticks, self.late_ticks
            runs = list(self.late_runs)
        span = self.now() - self.t0
        head = "CAM_TIMING_FINAL" if final else "CAM_TIMING"
        if not frames:
            print(f"{head} t={span:.0f}s frames=0 (영상 없음)", flush=True)
            return
        fps = (len(gaps) / sum(gaps)) if gaps and sum(gaps) > 0 else float("nan")
        print(
            f"{head} t={span:.0f}s frames={frames} fps={fps:.1f} "
            f"gap_ms(med/p99/max)={pct(gaps, 50)*1e3:.0f}/{pct(gaps, 99)*1e3:.0f}/"
            f"{max(gaps, default=float('nan'))*1e3:.0f} gap>0.3s={sum(g > LIMIT_S for g in gaps)} "
            f"recv_delay_ms(med/p99/max)={pct(delays, 50)*1e3:.1f}/{pct(delays, 99)*1e3:.1f}/"
            f"{max(delays)*1e3:.1f} "
            f"tick_age_ms(med/p99/max)={pct(ages, 50)*1e3:.0f}/{pct(ages, 99)*1e3:.0f}/"
            f"{max(ages, default=float('nan'))*1e3:.0f} tick_age>0.3s={late}/{ticks}",
            flush=True)
        if final:
            mean = sum(gaps) / len(gaps) if gaps else float("nan")
            print(
                f"CAM_TIMING_GAP_MS mean={mean*1e3:.1f} p50={pct(gaps, 50)*1e3:.0f} "
                f"p95={pct(gaps, 95)*1e3:.0f} p99={pct(gaps, 99)*1e3:.0f} "
                f"max={max(gaps, default=float('nan'))*1e3:.0f} "
                f"over_0.3s={sum(g > LIMIT_S for g in gaps)} n={len(gaps)}", flush=True)
            if self.csv:
                self.csv.flush()
            for start, worst in runs:
                print(f"CAM_TIMING_LATE at={start:.2f}s max_age_ms={worst*1e3:.0f}", flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--robot", default="pode3")
    ap.add_argument("--duration", type=float, default=60.0)
    ap.add_argument("--every", type=float, default=5.0, help="중간 보고 간격 s")
    ap.add_argument("--save", type=Path, default=None)
    ap.add_argument("--csv", type=Path, default=None, help="영상마다 받은 시각 · stamp(ns) 기록")
    a = ap.parse_args()
    if a.save:
        a.save.mkdir(parents=True, exist_ok=True)
    rclpy.init()
    node = Probe(a.robot, a.save, a.csv)
    ex = MultiThreadedExecutor(num_threads=3)
    ex.add_node(node)
    end = time.monotonic() + a.duration
    nxt = time.monotonic() + a.every
    try:
        while rclpy.ok() and time.monotonic() < end:
            ex.spin_once(timeout_sec=0.1)
            if time.monotonic() >= nxt:
                nxt += a.every
                node.report()
    except KeyboardInterrupt:
        pass
    finally:
        node.report(final=True)
        ex.shutdown()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
