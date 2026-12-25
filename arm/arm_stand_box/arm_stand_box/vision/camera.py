# ---- USB 카메라 두 대에서 영상을 받아 최신 상자 자세를 내놓는다 ----
# 원본: stereo_marker_lab/capture_pair.py(영상 짝 맞추기)와 실물 코드 vision_worker.py(처리 스레드).
# 시각은 모두 이 PC가 영상을 다 받은 때(time.monotonic)다. 노출 시각이 아니다.
import threading
import time
from collections import deque

import cv2 as cv
import numpy as np

from arm_stand_box.assets import ASSETS
from arm_stand_box.vision.box_pose import BoxPose
from arm_stand_box.vision.box_tracker import BoxTracker
from arm_stand_box.vision.markers import MarkerParams, box_markers, detect, floor_transform


# ---- 카메라 한 대 ----
class _Stream:
    def __init__(self, source, params):
        self.capture = cv.VideoCapture(source, cv.CAP_V4L2)
        if not self.capture.isOpened():
            raise RuntimeError(f"camera_open_failed: {source}")
        for key, value in ((cv.CAP_PROP_FOURCC, cv.VideoWriter_fourcc(*params.fourcc)),
                           (cv.CAP_PROP_FRAME_WIDTH, params.width),
                           (cv.CAP_PROP_FRAME_HEIGHT, params.height),
                           (cv.CAP_PROP_FPS, params.fps),
                           (cv.CAP_PROP_BUFFERSIZE, params.driver_buffers)):
            self.capture.set(key, value)
        self.expected = (params.height, params.width)
        self.frames = deque(maxlen=4)            # (번호, 받은 시각, 영상)
        self.lock = threading.Lock()
        self.running = True
        self.error = None
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        sequence = 0
        try:
            while self.running:
                ok, image = self.capture.read()
                received = time.monotonic()
                if not ok or image is None:
                    raise RuntimeError("camera_read_failed")
                if image.shape[:2] != self.expected:
                    raise RuntimeError(f"camera_resolution {image.shape[1]}x{image.shape[0]}")
                sequence += 1
                with self.lock:
                    self.frames.append((sequence, received, image))
        except Exception as exc:
            self.error = str(exc)

    def close(self):
        self.running = False
        self.thread.join(timeout=3)
        if not self.thread.is_alive():
            self.capture.release()


# ---- 두 영상 짝 맞추기 ----
def choose_pair(left, right, used, now, max_age_ms):
    """아직 쓰지 않은 신선한 영상 가운데 받은 시각이 가장 가까운 짝. 없으면 None."""
    fresh = [[f for f in queue if f[0] > last and (now - f[1]) * 1000 <= max_age_ms]
             for queue, last in zip((left, right), used, strict=True)]
    if not all(fresh):
        return None
    return min(((a, b) for a in fresh[0] for b in fresh[1]),
               key=lambda pair: (abs(pair[0][1] - pair[1][1]), -min(pair[0][1], pair[1][1])))


class _Pair:
    def __init__(self, params):
        self.params = params
        self.left = _Stream(params.left, params)
        try:
            self.right = _Stream(params.right, params)
        except Exception:
            self.left.close()
            raise
        self.used = (0, 0)

    def get(self):
        """→ (왼쪽, 오른쪽) 영상 짝. 짝이 너무 어긋나면 None. 5 s 동안 새 짝이 없으면 RuntimeError."""
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            error = self.left.error or self.right.error
            if error:
                raise RuntimeError(error)
            with self.left.lock, self.right.lock:
                now = time.monotonic()
                queues = [list(self.left.frames), list(self.right.frames)]
            oldest = now - self.params.max_frame_age_ms / 1000
            queues = [[f for f in queue if f[0] > last and f[1] >= oldest]
                      for queue, last in zip(queues, self.used, strict=True)]
            # 한 장 더 기다려 먼저 온 쪽으로 치우치지 않게 한다. 오래 기다리지는 않는다.
            enough = all(len(q) >= 2 for q in queues)
            if not enough and all(queues):
                waited = (now - min(q[0][1] for q in queues)) * 1000
                enough = waited > min(self.params.max_frame_age_ms / 2, 100.0)
            pair = (choose_pair(*queues, self.used, now, self.params.max_frame_age_ms)
                    if enough else None)
            if pair:
                self.used = (pair[0][0], pair[1][0])
                skew = abs(pair[0][1] - pair[1][1]) * 1000
                return pair if skew <= self.params.max_pair_skew_ms else None
            time.sleep(0.001)
        raise RuntimeError("no_fresh_pair_within_5s")

    def close(self):
        try:
            self.left.close()
        finally:
            self.right.close()


# ---- 상자 자세 ----
class StereoBox:
    """처리 스레드가 최신 상자 자세 하나만 들고 있는다. 바닥 좌표계는 처음 본 바닥 마커로 한 번 정한다."""

    def __init__(self, params):
        self.calibration = dict(np.load(ASSETS / "calibration" / "stereo_1280.npz"))
        self.markers = MarkerParams()
        self.tracker = BoxTracker.from_registration()
        self.pair = _Pair(params)
        self.error = None
        self._latest = None
        # 바닥을 잡은 뒤 처리를 끝낸 장면 수 · 마지막 장면 시각(상자가 보였든 안 보였든). 적재 판정(pick_load)이
        # "안 보임"과 "카메라가 못 봄"을 가르는 데만 쓴다. 인식 계산과는 관계없다
        self.frames = 0
        self.last_frame = None
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        floor = None
        try:
            while self._running:
                pair = self.pair.get()
                if pair is None:
                    continue
                left, right = detect(pair[0][2]), detect(pair[1][2])
                if floor is None:
                    a, b = left.get(self.markers.floor_id), right.get(self.markers.floor_id)
                    if a is None or b is None:
                        continue
                    floor = floor_transform(a, b, self.calibration, self.markers)
                seen = box_markers(left, right, self.calibration, floor, self.markers)
                pose = self.tracker.update(seen)
                if pose is not None:
                    self._latest = BoxPose(*pose, received=min(pair[0][1], pair[1][1]))
                self.frames += 1
                self.last_frame = min(pair[0][1], pair[1][1])
        except Exception as exc:
            self.error = str(exc)

    def latest(self) -> BoxPose | None:
        if self.error:
            raise RuntimeError(self.error)
        return self._latest

    def close(self):
        self._running = False
        self._thread.join(timeout=6)
        self.pair.close()
