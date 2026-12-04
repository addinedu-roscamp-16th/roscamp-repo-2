import base64
from collections import deque
import subprocess
import threading
import time

import cv2
import gi
import numpy as np

gi.require_version("Gst", "1.0")
from gi.repository import Gst


# ============================================================
# 1. 기본 설정
# ============================================================

PORT = 5003

ROBOT_HOST = "jetcobot@192.168.6.1"
ROBOT_PYTHON = "/home/jetcobot/venv/mycobot/bin/python"

ROBOT_PORT = "/dev/ttyUSB0"
ROBOT_BAUD = 1000000

TARGET = "LEFT"
PICK_LEVEL = 2  # 2: 2단 바구니(실측 완료), 1: 1단 바구니(실측 값 입력 후 사용)
FALLBACK_TO_OTHER_SIDE = True  # 선택한 쪽이 비었을 때 반대쪽 바구니 자동 선택

DIVIDER_RATIO = 0.505

# 바구니 검출 조건
MIN_WIDTH_RATIO = 0.22
MAX_WIDTH_RATIO = 0.49

MIN_HEIGHT_RATIO = 0.25
MAX_HEIGHT_RATIO = 0.58

MIN_ASPECT = 0.80
MAX_ASPECT = 1.55

MIN_RECTANGULARITY = 0.35
DUPLICATE_IOU = 0.55

# 안정화 조건
HISTORY_SIZE = 9
POSITION_TOLERANCE = 12

# 로봇 속도 및 대기 시간
MOVE_SPEED = 15
GRIPPER_SPEED = 50
GRIPPER_OPEN_WAIT = 0.6
GRIPPER_CLOSE_WAIT = 0.8

# 관절각 이동 완료 판정
ANGLE_TOLERANCE = 3.0
STABLE_COUNT = 3
POLL_INTERVAL = 0.05
MOVE_TIMEOUT = 45.0
SSH_TIMEOUT = 240


# ============================================================
# 2. 실제 측정한 로봇 관절각 (J1 ~ J6, 도 단위)
#    ※ 임의 계산 금지: 실제 로봇에서 get_angles()로 읽은 값만 사용
# ============================================================

LEFT_SAFE = [-81.38, -54.14, 25.32, -40.34, -3.86, 12.91]
LEFT_PICK = [-80.15, -48.16, -32.25, 2.46, 2.02, 5.0]

RIGHT_SAFE = [-97.29, -67.32, 21.35, -21.79, -2.1, -8.43]
RIGHT_PICK = [-95.27, -68.11, 15.02, -25.66, -2.02, -8.87]

AMR_PLACE = [14.06, -38.67, -106.25, 53.87, 11.25, 105.99]

# 1단 바구니 픽업 관절각 (실제 1단 위치에서 get_angles()로 측정 후 입력)
LEFT_PICK_LEVEL_1 = None
RIGHT_PICK_LEVEL_1 = None

# 참고용 실측 좌표 (관절각 배열과 혼용 금지)
LEFT_SAFE_COORDS = [-33.5, -232.1, 253.4, -161.91, 0.21, 175.11]
LEFT_PICK_COORDS = [-18.7, -269.9, 189.0, -171.25, 0.48, 171.33]
RIGHT_SAFE_COORDS = [-98.5, -246.5, 223.3, -158.14, -5.12, 179.73]
RIGHT_PICK_COORDS = [-97.0, -252.8, 185.0, -163.31, -3.84, 178.04]
AMR_PLACE_COORDS = [203.9, -5.7, 89.8, 169.46, -4.09, 178.34]


# ============================================================
# 3. GStreamer 초기화
# ============================================================

Gst.init(None)

PIPELINE = (
    f"udpsrc port={PORT} "
    'caps="application/x-rtp,media=video,clock-rate=90000,'
    'encoding-name=JPEG,payload=26" ! '
    "rtpjpegdepay ! jpegdec ! videoconvert ! "
    "video/x-raw,format=BGR ! "
    "appsink name=sink sync=false max-buffers=1 drop=true"
)


def create_camera():

    pipeline = Gst.parse_launch(PIPELINE)
    sink = pipeline.get_by_name("sink")

    if sink is None:
        raise RuntimeError("GStreamer appsink 연결 실패")

    result = pipeline.set_state(Gst.State.PLAYING)

    if result == Gst.StateChangeReturn.FAILURE:
        raise RuntimeError("카메라 실행 실패")

    return pipeline, sink


def get_frame(sink):

    sample = sink.emit("try-pull-sample", Gst.SECOND)

    if sample is None:
        return None

    buffer = sample.get_buffer()
    caps = sample.get_caps()
    structure = caps.get_structure(0)

    width = structure.get_value("width")
    height = structure.get_value("height")

    success, info = buffer.map(Gst.MapFlags.READ)

    if not success:
        return None

    try:
        data = np.frombuffer(info.data, dtype=np.uint8)

        if height <= 0 or info.size % height != 0:
            return None

        stride = info.size // height

        if stride < width * 3:
            return None

        image = data.reshape(height, stride)
        frame = image[:, : width * 3]
        frame = frame.reshape(height, width, 3).copy()

        return frame

    finally:
        buffer.unmap(info)


# ============================================================
# 4. 바구니 중복 검출 제거
# ============================================================

def calculate_iou(box1, box2):

    x1, y1, w1, h1 = box1
    x2, y2, w2, h2 = box2

    left = max(x1, x2)
    top = max(y1, y2)

    right = min(x1 + w1, x2 + w2)
    bottom = min(y1 + h1, y2 + h2)

    iw = max(0, right - left)
    ih = max(0, bottom - top)

    intersection = iw * ih
    union = w1 * h1 + w2 * h2 - intersection

    if union <= 0:
        return 0

    return intersection / union


def remove_duplicates(candidates):

    if not candidates:
        return []

    candidates.sort(
        key=lambda item: item["score"],
        reverse=True,
    )

    selected = []

    for candidate in candidates:

        duplicate = False

        for saved in selected:

            if calculate_iou(
                candidate["box"],
                saved["box"],
            ) >= DUPLICATE_IOU:

                duplicate = True
                break

        if not duplicate:
            selected.append(candidate)

    return selected


# ============================================================
# 5. 바구니 후보 검출
# ============================================================

def extract_candidates(roi, full_frame_width, full_frame_height):

    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)

    blur = cv2.GaussianBlur(gray, (5, 5), 0)

    edge = cv2.Canny(blur, 30, 100)

    kernel = cv2.getStructuringElement(
        cv2.MORPH_RECT,
        (5, 5),
    )

    edge = cv2.morphologyEx(
        edge,
        cv2.MORPH_CLOSE,
        kernel,
        iterations=2,
    )

    adaptive = cv2.adaptiveThreshold(
        blur,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY_INV,
        31,
        7,
    )

    adaptive = cv2.morphologyEx(
        adaptive,
        cv2.MORPH_CLOSE,
        kernel,
        iterations=2,
    )

    candidates = []

    for mask in (edge, adaptive):

        contours, _ = cv2.findContours(
            mask,
            cv2.RETR_LIST,
            cv2.CHAIN_APPROX_SIMPLE,
        )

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

            rectangularity = area / float(w * h)

            if rectangularity < MIN_RECTANGULARITY:
                continue

            perimeter = cv2.arcLength(contour, True)

            approx = cv2.approxPolyDP(
                contour,
                0.025 * perimeter,
                True,
            )

            if len(approx) < 4 or len(approx) > 10:
                continue

            expected_aspect = 1.15

            aspect_score = 1.0 - min(
                abs(aspect - expected_aspect) / expected_aspect,
                1.0,
            )

            size_score = 1.0 - min(
                abs(height_ratio - 0.40) / 0.40,
                1.0,
            )

            score = (
                aspect_score * 0.6
                + size_score * 0.4
            )

            candidates.append({
                "box": (x, y, w, h),
                "score": score,
            })

    return remove_duplicates(candidates)


# ============================================================
# 6. 좌우 바구니 분리
# ============================================================

def detect_baskets(frame):

    height, width = frame.shape[:2]

    divider = int(width * DIVIDER_RATIO)

    left_roi = frame[:, :divider]
    right_roi = frame[:, divider:]

    left_candidates = extract_candidates(
        left_roi,
        width,
        height,
    )

    right_candidates = extract_candidates(
        right_roi,
        width,
        height,
    )

    left_boxes = [
        item["box"]
        for item in left_candidates
    ]

    right_boxes = []

    for item in right_candidates:

        x, y, w, h = item["box"]

        right_boxes.append(
            (x + divider, y, w, h)
        )

    left_boxes.sort(key=lambda box: box[1])
    right_boxes.sort(key=lambda box: box[1])

    return left_boxes, right_boxes, divider


# ============================================================
# 7. 최상단 바구니 및 대상 방향 선택 (빈 쪽이면 반대쪽 자동 선택)
# ============================================================

def select_top_basket(boxes):

    if not boxes:
        return None

    return min(
        boxes,
        key=lambda box: box[1] + box[3] // 2,
    )


def choose_active_target(preferred_side, left_boxes, right_boxes):

    other_side = "RIGHT" if preferred_side == "LEFT" else "LEFT"

    preferred_boxes = left_boxes if preferred_side == "LEFT" else right_boxes
    other_boxes = right_boxes if preferred_side == "LEFT" else left_boxes

    preferred_top = select_top_basket(preferred_boxes)
    if preferred_top is not None:
        return preferred_side, preferred_top, False

    if FALLBACK_TO_OTHER_SIDE:
        other_top = select_top_basket(other_boxes)
        if other_top is not None:
            return other_side, other_top, True

    return preferred_side, None, False


# ============================================================
# 8. 검출 안정성 확인
# ============================================================

class DetectionStabilizer:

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

        center = (
            x + w // 2,
            y + h // 2,
        )

        self.history.append({
            "side": active_side,
            "counts": (left_count, right_count),
            "center": center,
        })

        if len(self.history) < HISTORY_SIZE:
            return False

        sides = [item["side"] for item in self.history]
        if len(set(sides)) != 1:
            return False

        counts = [
            item["counts"]
            for item in self.history
        ]

        if len(set(counts)) != 1:
            return False

        centers = [
            item["center"]
            for item in self.history
        ]

        xs = [point[0] for point in centers]
        ys = [point[1] for point in centers]

        if max(xs) - min(xs) > POSITION_TOLERANCE:
            return False

        if max(ys) - min(ys) > POSITION_TOLERANCE:
            return False

        return True


# ============================================================
# 9. Raspberry Pi 로봇 시퀀스 생성
# ============================================================

def resolve_target_angles(side, level):

    if side == "LEFT":
        safe_name = "LEFT_SAFE"
        safe_angles = LEFT_SAFE
        if level == 2:
            pick_name = "LEFT_PICK"
            pick_angles = LEFT_PICK
        elif level == 1:
            pick_name = "LEFT_PICK_LEVEL_1"
            pick_angles = LEFT_PICK_LEVEL_1
        else:
            raise ValueError(f"지원하지 않는 픽업 단수: {level}")
    elif side == "RIGHT":
        safe_name = "RIGHT_SAFE"
        safe_angles = RIGHT_SAFE
        if level == 2:
            pick_name = "RIGHT_PICK"
            pick_angles = RIGHT_PICK
        elif level == 1:
            pick_name = "RIGHT_PICK_LEVEL_1"
            pick_angles = RIGHT_PICK_LEVEL_1
        else:
            raise ValueError(f"지원하지 않는 픽업 단수: {level}")
    else:
        raise ValueError(f"지원하지 않는 대상 방향: {side}")

    if pick_angles is None:
        raise RuntimeError(
            f"{pick_name} 관절각이 아직 측정되지 않았습니다. "
            "실제 1단 위치에서 get_angles()로 측정한 값을 입력해 주세요."
        )

    return safe_name, safe_angles, pick_name, pick_angles


def build_remote_robot_script(side, level):

    safe_name, safe_angles, pick_name, pick_angles = resolve_target_angles(side, level)

    return f"""
import time
from pymycobot.mycobot280 import MyCobot280

PORT = {ROBOT_PORT!r}
BAUD = {ROBOT_BAUD!r}

MOVE_SPEED = {MOVE_SPEED!r}
GRIPPER_SPEED = {GRIPPER_SPEED!r}
GRIPPER_OPEN_WAIT = {GRIPPER_OPEN_WAIT!r}
GRIPPER_CLOSE_WAIT = {GRIPPER_CLOSE_WAIT!r}

ANGLE_TOLERANCE = {ANGLE_TOLERANCE!r}
STABLE_COUNT = {STABLE_COUNT!r}
POLL_INTERVAL = {POLL_INTERVAL!r}
MOVE_TIMEOUT = {MOVE_TIMEOUT!r}

SIDE = {side!r}
SAFE_NAME = {safe_name!r}
SAFE_ANGLES = {safe_angles!r}
PICK_NAME = {pick_name!r}
PICK_ANGLES = {pick_angles!r}
AMR_PLACE_ANGLES = {AMR_PLACE!r}


def read_angles(mc, retries=5):
    for _ in range(retries):
        angles = mc.get_angles()
        if isinstance(angles, list) and len(angles) == 6:
            try:
                return [float(a) for a in angles]
            except (TypeError, ValueError):
                pass
        time.sleep(0.02)
    return None


def max_joint_diff(cur, target):
    return max(abs(cur[i] - target[i]) for i in range(6))


def wait_until_arrived(mc, label, target_angles):
    start_angles = read_angles(mc)
    mc.send_angles(target_angles, MOVE_SPEED)
    print(f"[CMD_SENT] {{label}} -> {{target_angles}}", flush=True)

    start_time = time.monotonic()
    motion_started = False
    stable_hits = 0
    last_log_time = 0.0

    while (time.monotonic() - start_time) < MOVE_TIMEOUT:
        cur = read_angles(mc)
        moving_state = None
        try:
            moving_state = mc.is_moving()
        except Exception:
            moving_state = None

        if cur is not None:
            err = max_joint_diff(cur, target_angles)
            if start_angles is not None and max_joint_diff(cur, start_angles) > 1.0:
                motion_started = True
            if moving_state == 1:
                motion_started = True

            if err <= ANGLE_TOLERANCE and moving_state != 1:
                stable_hits += 1
                if stable_hits >= STABLE_COUNT:
                    elapsed = time.monotonic() - start_time
                    print(
                        f"[ARRIVED] {{label}} ({{elapsed:.2f}}s, max_err={{err:.2f}}deg)",
                        flush=True,
                    )
                    return
            else:
                stable_hits = 0

            now = time.monotonic()
            if (now - last_log_time) >= 1.0:
                print(
                    f"[MOVING] {{label}} max_err={{err:.2f}}deg "
                    f"started={{motion_started}} is_moving={{moving_state}}",
                    flush=True,
                )
                last_log_time = now

        time.sleep(POLL_INTERVAL)

    try:
        mc.stop()
    except Exception:
        pass
    time.sleep(0.1)
    final_angles = read_angles(mc)
    still_moving = None
    try:
        still_moving = mc.is_moving()
    except Exception:
        pass
    raise RuntimeError(
        f"{{label}} 이동 시간 초과 ({{MOVE_TIMEOUT}}s) | "
        f"is_moving={{still_moving}} | angles={{final_angles}}"
    )


def gripper_open(mc, tag="OPEN"):
    print(f"[GRIPPER] {{tag}}", flush=True)
    mc.set_gripper_state(0, GRIPPER_SPEED)
    time.sleep(GRIPPER_OPEN_WAIT)


def gripper_close(mc, tag="CLOSE"):
    print(f"[GRIPPER] {{tag}}", flush=True)
    mc.set_gripper_state(1, GRIPPER_SPEED)
    time.sleep(GRIPPER_CLOSE_WAIT)
    try:
        grip_val = mc.get_gripper_value()
    except Exception:
        grip_val = None
    print(f"[GRIPPER] CLOSE COMMAND SENT (gripper_value={{grip_val}})", flush=True)


def main():
    step = "INIT"
    mc = None

    try:
        step = "CONNECT"
        print("[ROBOT] Phony MyCobot280", flush=True)
        print(f"[ROBOT] TARGET: {{SIDE}}", flush=True)
        print("[ROBOT] Connecting...", flush=True)
        mc = MyCobot280(PORT, BAUD)
        mc.thread_lock = True
        time.sleep(0.5)
        print(f"[INIT_ANGLES] {{read_angles(mc)}}", flush=True)

        # 1. 그리퍼 열기
        step = "GRIPPER_OPEN_INITIAL"
        gripper_open(mc, "OPEN - INITIAL")

        # 2. SAFE 위치 이동
        step = f"MOVE_{{SAFE_NAME}}"
        print(f"[MOVE] {{SAFE_NAME}}", flush=True)
        wait_until_arrived(mc, SAFE_NAME, SAFE_ANGLES)

        # 3. PICK 위치 이동
        step = f"MOVE_{{PICK_NAME}}"
        print(f"[MOVE] {{PICK_NAME}}", flush=True)
        wait_until_arrived(mc, PICK_NAME, PICK_ANGLES)

        # 4. 그리퍼 닫기 및 잡기 확인
        step = "GRIPPER_CLOSE"
        gripper_close(mc, "CLOSE")

        # 5. SAFE 위치로 복귀하여 바구니 들어 올리기
        step = f"MOVE_{{SAFE_NAME}}_LIFT"
        print(f"[MOVE] {{SAFE_NAME}} - LIFT", flush=True)
        wait_until_arrived(mc, f"{{SAFE_NAME}} - LIFT", SAFE_ANGLES)

        # 6. AMR_PLACE로 이동
        step = "MOVE_AMR_PLACE"
        print("[MOVE] AMR_PLACE", flush=True)
        wait_until_arrived(mc, "AMR_PLACE", AMR_PLACE_ANGLES)

        # 7. AMR_PLACE에서 그리퍼 열어 내려놓기
        step = "GRIPPER_OPEN_RELEASE"
        gripper_open(mc, "OPEN - RELEASE")

        step = "COMPLETE"
        print("[COMPLETE] BASKET PLACE SUCCESS", flush=True)

    except Exception as error:
        print(f"[ROBOT ERROR] step={{step}} | {{repr(error)}}", flush=True)
        if mc is not None:
            try:
                mc.stop()
            except Exception:
                pass
        raise

    finally:
        if mc is not None:
            try:
                print(f"[FINAL_ANGLES] {{read_angles(mc)}}", flush=True)
            except Exception:
                pass
        print("[ROBOT] Sequence ended", flush=True)


if __name__ == "__main__":
    main()
"""


# ============================================================
# 10. SSH 비동기 실행 제어
# ============================================================

class RobotExecutionController:

    def __init__(self):
        self.lock = threading.Lock()
        self.running = False
        self.done = False
        self.last_status = "IDLE"

    def is_busy(self):
        with self.lock:
            return self.running

    def is_done(self):
        with self.lock:
            return self.done

    def get_status(self):
        with self.lock:
            return self.last_status

    def start_async(self, side, level, on_finish=None):
        with self.lock:
            if self.running:
                print("[BLOCKED] Robot sequence is already running.", flush=True)
                return False
            self.running = True
            self.done = False
            self.last_status = f"RUNNING ({side})"

        worker = threading.Thread(
            target=self._worker,
            args=(side, level, on_finish),
            daemon=True,
        )
        worker.start()
        return True

    def _worker(self, side, level, on_finish):
        success = False
        try:
            resolve_target_angles(side, level)
            print("\n[SSH] Preparing robot command...", flush=True)
            remote_script = build_remote_robot_script(side, level)
            encoded_script = base64.b64encode(
                remote_script.encode("utf-8"),
            ).decode("ascii")

            remote_command = (
                "bash -lc '"
                f"echo {encoded_script} | "
                f"base64 -d | {ROBOT_PYTHON} -u -"
                "'"
            )

            print("[SSH] Connecting to Raspberry Pi...", flush=True)
            proc = subprocess.Popen(
                [
                    "ssh",
                    "-o", "ConnectTimeout=8",
                    ROBOT_HOST,
                    remote_command,
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )

            start_t = time.monotonic()
            if proc.stdout is not None:
                for line in proc.stdout:
                    print(line.rstrip("\r\n"), flush=True)
                    if (time.monotonic() - start_t) > SSH_TIMEOUT:
                        proc.kill()
                        raise RuntimeError("SSH execution timeout")

            rc = proc.wait(timeout=10)
            if rc == 0:
                success = True
                print("[SUCCESS] Robot sequence finished", flush=True)
            else:
                print(f"[ERROR] Robot command failed: rc={rc}", flush=True)

        except Exception as error:
            print(f"[ERROR] SSH/Robot execution: {repr(error)}", flush=True)

        finally:
            with self.lock:
                self.running = False
                self.done = success
                self.last_status = "COMPLETE" if success else "FAILED"
            if on_finish is not None:
                on_finish(success)


# ============================================================
# 11. 화면 표시
# ============================================================

def draw_box(frame, box, label, color):

    x, y, w, h = box

    cv2.rectangle(
        frame,
        (x, y),
        (x + w, y + h),
        color,
        2,
    )

    cv2.putText(
        frame,
        label,
        (x + 5, max(y - 8, 20)),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.55,
        color,
        2,
    )


def draw_interface(
    frame,
    left_boxes,
    right_boxes,
    divider,
    active_side,
    fallback_used,
    target_box,
    stable,
    robot_status,
    robot_done,
):

    height, width = frame.shape[:2]

    cv2.line(
        frame,
        (divider, 0),
        (divider, height),
        (255, 255, 0),
        2,
    )

    for index, box in enumerate(left_boxes):

        draw_box(
            frame,
            box,
            f"LEFT {index + 1}",
            (0, 255, 0),
        )

    for index, box in enumerate(right_boxes):

        draw_box(
            frame,
            box,
            f"RIGHT {index + 1}",
            (0, 255, 0),
        )

    if target_box is not None:

        x, y, w, h = target_box

        center_x = x + w // 2
        center_y = y + h // 2

        cv2.circle(
            frame,
            (center_x, center_y),
            8,
            (0, 0, 255),
            -1,
        )

        cv2.putText(
            frame,
            f"X={center_x} Y={center_y}",
            (25, 225),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.65,
            (0, 255, 255),
            2,
        )

    pick_label = f"{active_side} (AUTO)" if fallback_used else active_side
    cv2.putText(
        frame,
        f"TARGET: {TARGET} -> PICK: {pick_label}",
        (25, 35),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.75,
        (0, 255, 255),
        2,
    )

    cv2.putText(
        frame,
        f"LEFT: {len(left_boxes)}",
        (25, 75),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.7,
        (255, 255, 255),
        2,
    )

    cv2.putText(
        frame,
        f"RIGHT: {len(right_boxes)}",
        (25, 115),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.7,
        (255, 255, 255),
        2,
    )

    if stable:
        status = "STABLE"
        color = (0, 255, 0)
    else:
        status = "DETECTING"
        color = (0, 0, 255)

    cv2.putText(
        frame,
        status,
        (25, 165),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.8,
        color,
        2,
    )

    cv2.putText(
        frame,
        f"ROBOT: {robot_status}",
        (25, 270),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.65,
        (0, 255, 0) if robot_done else (255, 255, 255),
        2,
    )

    return frame


# ============================================================
# 12. 메인 실행
# ============================================================

def main():

    global TARGET

    print("========================================")
    print("[START] PHONY VISION + PICK AND PLACE")
    print("[INFO] UDP PORT:", PORT)
    print("[INFO] ROBOT:", ROBOT_HOST)
    print("[INFO] ROBOT PYTHON:", ROBOT_PYTHON)
    print("[INFO] FALLBACK_TO_OTHER_SIDE:", FALLBACK_TO_OTHER_SIDE)
    print("[INFO] SPACE = PICK AND PLACE")
    print("[INFO] L = LEFT / R = RIGHT / Q = QUIT")
    print("========================================", flush=True)

    pipeline = None

    stabilizer = DetectionStabilizer()
    robot_ctrl = RobotExecutionController()

    last_log = 0
    last_wait_log = 0

    try:

        pipeline, sink = create_camera()

        print("[CAMERA] Connected", flush=True)

        while True:

            frame = get_frame(sink)

            if frame is None:

                now = time.time()

                if now - last_wait_log >= 3:

                    print(
                        "[WAIT] Waiting for camera...",
                        flush=True,
                    )

                    last_wait_log = now

                key = cv2.waitKey(1) & 0xFF
                if key == ord("q"):
                    break
                continue

            left_boxes, right_boxes, divider = detect_baskets(frame)

            active_side, target_box, fallback_used = choose_active_target(
                TARGET,
                left_boxes,
                right_boxes,
            )

            stable = stabilizer.update(
                active_side,
                len(left_boxes),
                len(right_boxes),
                target_box,
            )

            display = draw_interface(
                frame.copy(),
                left_boxes,
                right_boxes,
                divider,
                active_side,
                fallback_used,
                target_box,
                stable,
                robot_ctrl.get_status(),
                robot_ctrl.is_done(),
            )

            cv2.imshow(
                "PHONY BASKET VISION",
                display,
            )

            now = time.time()

            if now - last_log >= 1:

                if target_box is not None:

                    x, y, w, h = target_box

                    center_x = x + w // 2
                    center_y = y + h // 2

                    coordinate_text = (
                        f"X={center_x} Y={center_y}"
                    )

                else:

                    coordinate_text = "NO TARGET"

                print(
                    f"[VISION] LEFT={len(left_boxes)} "
                    f"RIGHT={len(right_boxes)} "
                    f"TARGET={TARGET} "
                    f"PICK={active_side} "
                    f"{coordinate_text} "
                    f"STABLE={stable} "
                    f"ROBOT={robot_ctrl.get_status()}",
                    flush=True,
                )

                last_log = now

            key = cv2.waitKey(1) & 0xFF

            if key == ord("q"):
                break

            elif key == ord("l"):

                TARGET = "LEFT"
                stabilizer = DetectionStabilizer()

                print("[TARGET] LEFT", flush=True)

            elif key == ord("r"):

                TARGET = "RIGHT"
                stabilizer = DetectionStabilizer()

                print("[TARGET] RIGHT", flush=True)

            elif key == ord(" "):

                if robot_ctrl.is_busy():

                    print(
                        "[BLOCKED] Robot sequence is already running.",
                        flush=True,
                    )

                    continue

                if target_box is None:

                    print(
                        "[BLOCKED] No target basket detected.",
                        flush=True,
                    )

                    continue

                if not stable:

                    print(
                        "[BLOCKED] Detection is not stable.",
                        flush=True,
                    )

                    continue

                cx = target_box[0] + target_box[2] // 2
                cy = target_box[1] + target_box[3] // 2

                print("\n================================", flush=True)
                if fallback_used:
                    print(
                        f"[AUTO_SWITCH] {TARGET} empty -> picking {active_side} TOP BASKET",
                        flush=True,
                    )
                print(f"[READY] {active_side} TOP BASKET", flush=True)
                print("[READY] Detection stable", flush=True)
                print(f"[READY] Target pixel: ({cx}, {cy})", flush=True)
                print("[ACTION] Starting robot pick and place sequence", flush=True)
                print("================================", flush=True)

                def on_robot_finish(ok):
                    if ok:
                        print("[COMPLETE] Basket pick and place finished.", flush=True)
                    else:
                        print(
                            "[FAILED] Robot state must be checked before "
                            "any further movement.",
                            flush=True,
                        )

                robot_ctrl.start_async(active_side, PICK_LEVEL, on_finish=on_robot_finish)
                stabilizer = DetectionStabilizer()

    except KeyboardInterrupt:

        print(
            "\n[STOP] Keyboard interrupt",
            flush=True,
        )

    except Exception as error:

        print(
            "[ERROR]",
            repr(error),
            flush=True,
        )

        raise

    finally:

        if pipeline is not None:

            pipeline.set_state(Gst.State.NULL)

        cv2.destroyAllWindows()

        print(
            "[END] PHONY SYSTEM STOPPED",
            flush=True,
        )


if __name__ == "__main__":
    main()