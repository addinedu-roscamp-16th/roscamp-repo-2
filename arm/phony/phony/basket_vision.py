# ---- 빈 바구니 더미 인식: 카메라(UDP)에서 LEFT/RIGHT 더미 중 집을 쪽을 고른다 ----
#
# 원본: 포니 담당 vision_exc.py 3 ~ 8절 (GStreamer 수신, 후보 검출, 중복 제거, 좌우 분리, 맨 위 선택, 안정화).
# 검출 조건 · 수치는 원본 그대로이다. 단, 에지 마스크 값만 2026-12-08에 바꿨다(아래 CANNY_* · CLOSE_KERNEL).
# 바꾼 것:
#   - 화면 창(cv2.imshow)과 키 입력(스페이스 · L · R)을 뺐다. 노드가 put_empty 요청을 받을 때 detect()를 부른다.
#   - 원본의 전역 TARGET · PICK_LEVEL 대신 생성자 인자로 받는다.
#   - 안정 판정까지 기다리는 시간 한도(timeout_s)를 더했다. 넘으면 None → 노드가 RECOGNITION_ERROR로 보고.
#
# 원본은 "아직 시험 중인 코드"다(2026-12-05 포니 담당). 인식 결과는 어느 더미(LEFT/RIGHT)인지만 쓰고,
# 픽셀 좌표는 로그에만 남긴다(원본도 같음). 실제 잡는 자리는 실측 관절각(LEFT_PICK 등)이다.
from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass

import cv2
import gi
import numpy as np

gi.require_version("Gst", "1.0")
from gi.repository import Gst  # noqa: E402

# ---- 바구니 검출 조건 (원본 값) ----
DIVIDER_RATIO = 0.505          # 화면을 이 비율에서 좌/우로 나눔
MIN_WIDTH_RATIO = 0.22
MAX_WIDTH_RATIO = 0.49
MIN_HEIGHT_RATIO = 0.25
MAX_HEIGHT_RATIO = 0.58
MIN_ASPECT = 0.80
MAX_ASPECT = 1.55
MIN_RECTANGULARITY = 0.35
DUPLICATE_IOU = 0.55

# ---- 마스크 값 (2026-12-08 변경, 원본 Canny 30,100 · 닫힘 5x5) ----
# 흰 바구니 · 흰 벽처럼 대비가 약한 윗변이 끊겨 LEFT가 깜빡이던 문제. 같은 영상 200프레임에서
# LEFT 인식 103 → 200, 안정 판정 4 → 192 (vision_debug로 확인). 원본 백업: ~/phony_backup/
CANNY_LOW = 20
CANNY_HIGH = 60
CLOSE_KERNEL = 7               # 닫힘(MORPH_CLOSE) 커널 한 변 px. 에지 · 적응 이진화 마스크에 같이 씀 (원본도 같은 커널 공유)

# ---- 안정화 조건 (원본 값): 9프레임 연속 같은 쪽 · 같은 개수 · 중심 12 px 안 ----
HISTORY_SIZE = 9
POSITION_TOLERANCE = 12


def pipeline_text(port: int) -> str:
    """Pi가 보내는 RTP JPEG 영상을 받는 GStreamer 파이프라인 (원본 그대로, 포트만 인자)."""
    return (
        f"udpsrc port={port} "
        'caps="application/x-rtp,media=video,clock-rate=90000,'
        'encoding-name=JPEG,payload=26" ! '
        "rtpjpegdepay ! jpegdec ! videoconvert ! "
        "video/x-raw,format=BGR ! "
        "appsink name=sink sync=false max-buffers=1 drop=true"
    )


def calculate_iou(box1, box2):
    x1, y1, w1, h1 = box1
    x2, y2, w2, h2 = box2
    iw = max(0, min(x1 + w1, x2 + w2) - max(x1, x2))
    ih = max(0, min(y1 + h1, y2 + h2) - max(y1, y2))
    intersection = iw * ih
    union = w1 * h1 + w2 * h2 - intersection
    if union <= 0:
        return 0
    return intersection / union


def remove_duplicates(candidates):
    """점수 높은 순으로 남기고, 이미 남긴 것과 IoU 0.55 이상이면 버린다."""
    candidates.sort(key=lambda item: item["score"], reverse=True)
    selected = []
    for candidate in candidates:
        if all(calculate_iou(candidate["box"], saved["box"]) < DUPLICATE_IOU for saved in selected):
            selected.append(candidate)
    return selected


def extract_candidates(roi, full_frame_width, full_frame_height):
    """에지 · 적응 이진화 두 가지 마스크에서 바구니 크기 · 비율 · 사각형에 맞는 윤곽만 고른다."""
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (CLOSE_KERNEL, CLOSE_KERNEL))
    edge = cv2.morphologyEx(cv2.Canny(blur, CANNY_LOW, CANNY_HIGH), cv2.MORPH_CLOSE, kernel, iterations=2)
    adaptive = cv2.adaptiveThreshold(blur, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                     cv2.THRESH_BINARY_INV, 31, 7)
    adaptive = cv2.morphologyEx(adaptive, cv2.MORPH_CLOSE, kernel, iterations=2)

    candidates = []
    for mask in (edge, adaptive):
        contours, _ = cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            area = cv2.contourArea(contour)
            if area <= 0:
                continue
            x, y, w, h = cv2.boundingRect(contour)
            if w <= 0 or h <= 0:
                continue
            width_ratio = w / full_frame_width
            height_ratio = h / full_frame_height
            if not MIN_WIDTH_RATIO <= width_ratio <= MAX_WIDTH_RATIO:
                continue
            if not MIN_HEIGHT_RATIO <= height_ratio <= MAX_HEIGHT_RATIO:
                continue
            aspect = w / float(h)
            if not MIN_ASPECT <= aspect <= MAX_ASPECT:
                continue
            if area / float(w * h) < MIN_RECTANGULARITY:
                continue
            approx = cv2.approxPolyDP(contour, 0.025 * cv2.arcLength(contour, True), True)
            if len(approx) < 4 or len(approx) > 10:
                continue
            expected_aspect = 1.15
            aspect_score = 1.0 - min(abs(aspect - expected_aspect) / expected_aspect, 1.0)
            size_score = 1.0 - min(abs(height_ratio - 0.40) / 0.40, 1.0)
            candidates.append({"box": (x, y, w, h), "score": aspect_score * 0.6 + size_score * 0.4})
    return remove_duplicates(candidates)


# 2026-12-08 적용 (백업: ~/phony_backup/basket_vision.py.repo_before_wholeframe_*): 화면을 자르지 않고 전체에서 찾은 뒤, 상자 중심 x로 LEFT/RIGHT를 나눈다.
# 원본은 DIVIDER에서 화면을 잘라 따로 검출했는데, 잘린 선이 윤곽을 닫아 가짜 상자(바구니+책상)가 생겼다.
# 기본 True = 전체+중심x (2026-12-08 사용자 결정). 원본 방식(잘라서 검출)으로 보려면 PHONY_WHOLE_FRAME=0
import os as _os
WHOLE_FRAME = _os.environ.get("PHONY_WHOLE_FRAME", "1") == "1"


def detect_baskets(frame):
    """돌려주는 값: (왼쪽 상자들, 오른쪽 상자들). 각각 위에서 아래 순서.

    화면 전체에서 후보를 찾고, 상자 중심 x가 DIVIDER보다 왼쪽이면 LEFT, 아니면 RIGHT.
    """
    height, width = frame.shape[:2]
    divider = int(width * DIVIDER_RATIO)
    if WHOLE_FRAME:
        boxes = [c["box"] for c in extract_candidates(frame, width, height)]
        left_boxes = [b for b in boxes if b[0] + b[2] / 2 < divider]
        right_boxes = [b for b in boxes if b[0] + b[2] / 2 >= divider]
    else:   # 원본 그대로
        left_boxes = [c["box"] for c in extract_candidates(frame[:, :divider], width, height)]
        right_boxes = [(x + divider, y, w, h)
                       for (x, y, w, h) in (c["box"] for c in extract_candidates(frame[:, divider:], width, height))]
    left_boxes.sort(key=lambda box: box[1])
    right_boxes.sort(key=lambda box: box[1])
    return left_boxes, right_boxes


def select_top_basket(boxes):
    """중심이 가장 위인 상자 = 더미 맨 위 바구니."""
    if not boxes:
        return None
    return min(boxes, key=lambda box: box[1] + box[3] // 2)


def choose_active_target(preferred_side, left_boxes, right_boxes, fallback):
    """원하는 쪽이 비었으면(fallback=True일 때) 반대쪽을 고른다. 돌려주는 값: (쪽, 상자, 반대쪽으로 바꿨는지)."""
    other_side = "RIGHT" if preferred_side == "LEFT" else "LEFT"
    preferred_boxes = left_boxes if preferred_side == "LEFT" else right_boxes
    other_boxes = right_boxes if preferred_side == "LEFT" else left_boxes
    top = select_top_basket(preferred_boxes)
    if top is not None:
        return preferred_side, top, False
    if fallback:
        top = select_top_basket(other_boxes)
        if top is not None:
            return other_side, top, True
    return preferred_side, None, False


class DetectionStabilizer:
    """원본 그대로: 최근 9프레임이 같은 쪽 · 같은 개수 · 중심 흔들림 12 px 안이면 안정."""

    def __init__(self):
        self.history = deque(maxlen=HISTORY_SIZE)
        self.last_side = None

    def update(self, active_side, left_count, right_count, target_box):
        if target_box is None:
            self.history.clear()
            self.last_side = None
            return False
        if self.last_side is not None and self.last_side != active_side:
            self.history.clear()
        self.last_side = active_side
        x, y, w, h = target_box
        self.history.append({"side": active_side, "counts": (left_count, right_count),
                             "center": (x + w // 2, y + h // 2)})
        if len(self.history) < HISTORY_SIZE:
            return False
        if len({item["side"] for item in self.history}) != 1:
            return False
        if len({item["counts"] for item in self.history}) != 1:
            return False
        xs = [item["center"][0] for item in self.history]
        ys = [item["center"][1] for item in self.history]
        return max(xs) - min(xs) <= POSITION_TOLERANCE and max(ys) - min(ys) <= POSITION_TOLERANCE


@dataclass(frozen=True)
class Detection:
    side: str            # "LEFT" | "RIGHT"
    box: tuple           # (x, y, w, h) 픽셀, 로그용
    fallback_used: bool  # 원하는 쪽이 비어 반대쪽을 골랐는지
    left_count: int
    right_count: int


class BasketCamera:
    """UDP 카메라를 열어 두고, detect()를 부를 때 안정된 결과가 나올 때까지 프레임을 읽는다."""

    def __init__(self, port: int):
        Gst.init(None)
        self._pipeline = Gst.parse_launch(pipeline_text(port))
        self._sink = self._pipeline.get_by_name("sink")
        if self._sink is None:
            raise RuntimeError("GStreamer appsink 연결 실패")
        if self._pipeline.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
            raise RuntimeError("카메라 실행 실패")

    def close(self):
        self._pipeline.set_state(Gst.State.NULL)

    def _frame(self, wait_s: float):
        """프레임 하나 (원본 get_frame). 없으면 None."""
        sample = self._sink.emit("try-pull-sample", int(wait_s * Gst.SECOND))
        if sample is None:
            return None
        buffer = sample.get_buffer()
        structure = sample.get_caps().get_structure(0)
        width = structure.get_value("width")
        height = structure.get_value("height")
        ok, info = buffer.map(Gst.MapFlags.READ)
        if not ok:
            return None
        try:
            data = np.frombuffer(info.data, dtype=np.uint8)
            if height <= 0 or info.size % height != 0:
                return None
            stride = info.size // height
            if stride < width * 3:
                return None
            return data.reshape(height, stride)[:, : width * 3].reshape(height, width, 3).copy()
        finally:
            buffer.unmap(info)

    def detect(self, preferred_side: str, fallback: bool, timeout_s: float,
               should_stop=lambda: False, log=print) -> Detection | None:
        """안정 판정이 나면 Detection, timeout_s 안에 못 나면(또는 should_stop) None."""
        stabilizer = DetectionStabilizer()
        deadline = time.monotonic() + timeout_s
        frames = 0
        last = None
        while time.monotonic() < deadline and not should_stop():
            frame = self._frame(wait_s=0.5)
            if frame is None:
                continue
            frames += 1
            left_boxes, right_boxes = detect_baskets(frame)
            side, box, fallback_used = choose_active_target(preferred_side, left_boxes, right_boxes, fallback)
            last = (len(left_boxes), len(right_boxes), side, box)
            if stabilizer.update(side, len(left_boxes), len(right_boxes), box):
                return Detection(side, box, fallback_used, len(left_boxes), len(right_boxes))
        log(f"[VISION] 안정 판정 실패: frames={frames}, 마지막 LEFT/RIGHT/쪽/상자={last}")
        return None
