# ---- 입고(put_empty) 단독 시험 도구: 카메라 화면으로 인식을 보고, 안정 판정이 나면 SPACE로 팔 동작 ----
#
# 관제 · 노드 없이 혼자 쓴다. 노드(swap_node)와 같은 코드를 그대로 불러 쓴다:
#   - 인식 · 안정 판정: basket_vision (detect_baskets · choose_active_target · DetectionStabilizer · BasketCamera)
#   - 관절각: (원본) swap_node.STACK_POSES · AMR_PLACE → (테스트 폴더 판) inbound_poses.py
#   - 팔 동작: remote.run() → ssh -tt → Pi에서 pi_scripts/put_empty_traj.py (노드 _run_pi와 같은 PARAMS)
# 그래서 여기서 본 인식 결과 · 팔 동작은 노드가 put_empty 요청을 받았을 때와 같다.
# 이 파일은 위 모듈을 읽기만 하고 고치지 않는다.
#
# [테스트 폴더 판 · 2026-12-08] 팔 동작은 녹화 궤적 관절각(phony/inbound_poses.py)과
# pi_scripts/put_empty_traj.py를 쓴다. 층은 그 쪽 바구니 개수로 자동 선택(2개=위층, 1개=아래층).
#   python3 -m phony.vision_test --show-plan   # 네 경우 동작 순서 · 관절각만 출력하고 끝 (팔 안 움직임)
#
# 실행:
#   ros2 run phony vision_test --view-only      # 인식만 (팔 안 움직임)
#   ros2 run phony vision_test                  # SPACE = 안정 판정 통과했을 때만 팔 동작
# 키: SPACE 팔 동작 · L/R 우선 쪽 · Q/ESC 끝 (동작 중이면 Pi에 Ctrl-C → mc.stop())
#
# 주의: 노드(swap_node)와 같은 UDP 포트를 같이 쓰면 안 된다. GStreamer udpsrc는 기본 reuse=true라
# 둘 다 오류 없이 열리지만 영상은 한쪽에만 간다. 시작할 때 포트를 검사하고, 도는 동안에도 감시한다.
from __future__ import annotations

import argparse
import errno
import os
import socket
import sys
import threading
import time
from pathlib import Path

import cv2
import numpy as np

from phony import basket_vision as bv
from phony import inbound_poses as ip
from phony import remote

WINDOW = "phony vision_test"
PANEL_H = 300
GREEN = (0, 200, 0)
YELLOW = (0, 220, 255)
RED = (0, 0, 255)
BLUE = (255, 140, 0)
ORANGE = (0, 140, 255)
WHITE = (255, 255, 255)
GRAY = (170, 170, 170)


# ---------------------------------------------------------------- 설정 기본값 (config/phony.yaml)
def load_config_defaults() -> dict:
    """설치된 phony 패키지의 config/phony.yaml 값. 못 읽으면 swap_node 기본값과 같은 값."""
    values = {
        "robot_host": "jetcobot@192.168.0.80",
        "put_empty_python": "/home/jetcobot/venv/mycobot/bin/python",
        "robot_port": "/dev/ttyUSB0",
        "robot_baud": 1000000,
        "camera_port": 5003,
        "target_side": "LEFT",
        "fallback_to_other_side": True,
        "pick_level": 2,
    }
    try:
        import yaml
        from ament_index_python.packages import get_package_share_directory
        path = Path(get_package_share_directory("phony")) / "config" / "phony.yaml"
        with open(path, encoding="utf-8") as f:
            values.update(yaml.safe_load(f)["phony_arm_ship"]["ros__parameters"])
    except Exception as exc:  # ROS 환경 없이 실행한 경우 등
        print(f"[CONFIG] phony.yaml 못 읽음, 기본값 사용: {exc!r}")
    return values


# ---------------------------------------------------------------- UDP 포트 중복 검사
def _udp_inodes(port: int) -> set[str]:
    """/proc/net/udp(6)에서 이 로컬 포트에 묶인 소켓 inode들."""
    inodes = set()
    for table in ("/proc/net/udp", "/proc/net/udp6"):
        try:
            with open(table) as f:
                next(f)
                for line in f:
                    cols = line.split()
                    if int(cols[1].rsplit(":", 1)[1], 16) == port:
                        inodes.add(cols[9])
        except (OSError, StopIteration, IndexError, ValueError):
            pass
    return inodes


def _pids_for_inodes(inodes: set[str]) -> list[str]:
    """inode를 가진 프로세스 (내 사용자 것만 보임)."""
    found = []
    targets = {f"socket:[{i}]" for i in inodes}
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            for fd in os.listdir(f"/proc/{pid}/fd"):
                if os.readlink(f"/proc/{pid}/fd/{fd}") in targets:
                    with open(f"/proc/{pid}/cmdline", "rb") as f:
                        cmd = f.read().replace(b"\0", b" ").decode(errors="replace").strip()
                    found.append(f"pid {pid}: {cmd[:120]}")
                    break
        except OSError:
            continue
    return found


def check_port_free(port: int) -> None:
    """이미 누가 포트를 쓰고 있으면 이유를 찍고 끝낸다."""
    inodes = _udp_inodes(port)
    busy = bool(inodes)
    # reuse 없이 bind 시도: 다른 소켓이 있으면 EADDRINUSE (리눅스 UDP)
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.bind(("0.0.0.0", port))
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE:
            busy = True
        else:
            raise
    finally:
        probe.close()
    if busy:
        print(f"[PORT] UDP {port}를 이미 쓰는 프로세스가 있습니다. 끄고 다시 실행하세요.")
        for who in _pids_for_inodes(inodes) or ["(다른 사용자 프로세스라 이름을 못 봄)"]:
            print(f"       {who}")
        print("       노드(swap_node) · vision_exc.py · gst-launch 수신 창 등을 확인하세요.")
        sys.exit(2)


def find_processes(words: tuple[str, ...]) -> list[str]:
    """명령줄에 words 중 하나가 들어간 다른 프로세스."""
    found = []
    me = str(os.getpid())
    for pid in filter(str.isdigit, os.listdir("/proc")):
        if pid == me:
            continue
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                cmd = f.read().replace(b"\0", b" ").decode(errors="replace").strip()
        except OSError:
            continue
        if any(w in cmd for w in words) and "vision_test" not in cmd:
            found.append(f"pid {pid}: {cmd[:120]}")
    return found


# ---------------------------------------------------------------- 안정 판정 진단 (읽기만)
def diagnose(stabilizer: bv.DetectionStabilizer, side_changed: bool, box, stable: bool):
    """DetectionStabilizer.update() 뒤의 history를 읽어 (연속 일치 프레임 수, 실패 원인 문자열).

    안정 판정 자체는 basket_vision의 update() 결과(stable)만 쓴다. 여기서는 화면 표시용 설명만 만든다.
    """
    need = bv.HISTORY_SIZE
    if stable:
        return need, "STABLE"
    if box is None:
        return 0, "NO_TARGET: no basket on preferred side (and fallback side)"
    history = list(stabilizer.history)
    if side_changed and len(history) == 1:
        return 1, "SIDE_CHANGED: target side switched -> history reset"

    # 최신 프레임부터 거꾸로: 같은 쪽 · 같은 개수 · 중심 흔들림 허용 안인 연속 프레임 수
    last = history[-1]
    run = 0
    xs, ys = [], []
    break_reason = None
    for item in reversed(history):
        if item["side"] != last["side"]:
            break_reason = "SIDE_MISMATCH"
            break
        if item["counts"] != last["counts"]:
            break_reason = (f"COUNT_FLICKER: L/R {item['counts'][0]}/{item['counts'][1]}"
                            f" -> {last['counts'][0]}/{last['counts'][1]}")
            break
        xs.append(item["center"][0])
        ys.append(item["center"][1])
        dx, dy = max(xs) - min(xs), max(ys) - min(ys)
        if dx > bv.POSITION_TOLERANCE or dy > bv.POSITION_TOLERANCE:
            break_reason = f"POSITION_JITTER: dx={dx} dy={dy} > {bv.POSITION_TOLERANCE}px"
            break
        run += 1
    if break_reason:
        return run, break_reason
    return run, f"COLLECTING: {len(history)}/{need} frames"


# ---------------------------------------------------------------- 팔 동작 (노드 _put_empty 2단계와 같음)
class RobotRunner:
    def __init__(self, host, python, robot_port, baud, use_transit=True, start_home=True, place_fwd=0):
        self.host = host
        self.python = python
        self.robot_port = robot_port
        self.baud = baud
        self.use_transit = use_transit
        self.start_home = start_home
        self.place_fwd = place_fwd
        self._stop = threading.Event()
        self._thread = None
        self.status = "IDLE"
        self.last_line = ""
        self.step = ""

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, side: str, level: int):
        plan = ip.build_plan(side, level, self.use_transit, self.start_home, self.place_fwd)
        print(f"[PLAN] {side} {ip.LEVEL_NAME[level]} ({len(plan)} steps)", flush=True)
        for line in ip.plan_lines(plan):
            print(f"[PLAN] {line}", flush=True)
        params = {"side": side, "level": level, "plan": plan, "port": self.robot_port, "baud": self.baud}
        self._stop.clear()
        self.status = f"RUNNING {side} {ip.LEVEL_NAME[level]}"
        self.step = ""
        self._thread = threading.Thread(target=self._run, args=(params,), daemon=True)
        self._thread.start()

    def _run(self, params):
        seen = set()

        def on_line(line):
            print(f"[PI] {line}", flush=True)
            self.last_line = line
            if line.startswith("[STEP "):
                self.step = line
            if line.startswith("[PHONY_STAGE] "):
                seen.add(line.split(" ", 1)[1].strip())

        try:
            run = remote.run(self.host, self.python, "put_empty_traj.py", params,
                             on_line, self._stop.is_set)
        except Exception as exc:
            self.status = f"FAILED (exception {exc!r})"
            print(f"[ROBOT] 실행 예외: {exc!r}", flush=True)
            return
        holding = "EMPTY_PICKED" in seen and "EMPTY_PLACED" not in seen
        if run.arm_in_use:
            self.status = "REFUSED - ARM IN USE (relay or node is on)"
        elif run.stopped:
            self.status = "CANCELED" + (" - HOLDING BASKET!" if holding else "")
        elif run.code == 0 and "EMPTY_PLACED" in seen:
            self.status = "SUCCESS (EMPTY_PLACED)"
        else:
            self.status = f"FAILED code={run.code} stages={sorted(seen)}" + (" - HOLDING BASKET!" if holding else "")
        if run.maybe_moving:
            self.status += " - STOP NOT CONFIRMED"
        print(f"[ROBOT] 결과: {self.status}", flush=True)

    def cancel(self, wait=True):
        self._stop.set()
        if wait and self._thread is not None:
            self._thread.join(timeout=15.0)


# ---------------------------------------------------------------- 화면
def put(img, text, org, color=WHITE, scale=0.5, thick=1):
    cv2.putText(img, text, org, cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), thick + 2, cv2.LINE_AA)
    cv2.putText(img, text, org, cv2.FONT_HERSHEY_SIMPLEX, scale, color, thick, cv2.LINE_AA)


def render(frame, info) -> np.ndarray:
    h, w = frame.shape[:2]
    view = frame.copy()
    divider = int(w * bv.DIVIDER_RATIO)
    cv2.line(view, (divider, 0), (divider, h), WHITE, 1)
    put(view, "LEFT", (8, 20), BLUE)
    put(view, "RIGHT", (divider + 8, 20), ORANGE)
    for i, (x, y, bw, bh) in enumerate(info["left"]):
        cv2.rectangle(view, (x, y), (x + bw, y + bh), BLUE, 1)
        put(view, f"L{i}", (x + 3, y + 15), BLUE, 0.45)
    for i, (x, y, bw, bh) in enumerate(info["right"]):
        cv2.rectangle(view, (x, y), (x + bw, y + bh), ORANGE, 1)
        put(view, f"R{i}", (x + 3, y + 15), ORANGE, 0.45)
    if info["box"] is not None:
        x, y, bw, bh = info["box"]
        color = GREEN if info["stable"] else YELLOW
        cv2.rectangle(view, (x, y), (x + bw, y + bh), color, 3)
        cv2.circle(view, (x + bw // 2, y + bh // 2), 5, color, -1)
        put(view, f"TOP {info['side']}", (x + 3, max(y - 6, 14)), color, 0.6, 2)

    panel = np.zeros((PANEL_H, w, 3), dtype=np.uint8)
    mode = "VIEW-ONLY (arm disabled)" if info["view_only"] else "ARM ENABLED: SPACE = pick & place"
    put(panel, mode, (8, 20), GRAY if info["view_only"] else RED, 0.55, 1)
    put(panel, f"preferred={info['preferred']}  fallback={'on' if info['fallback'] else 'off'}  "
               f"target={info['side']}{' (fallback used)' if info['fallback_used'] else ''}  "
               f"L={len(info['left'])} R={len(info['right'])}", (8, 44))
    # 안정 진행 막대
    need = bv.HISTORY_SIZE
    bar_w = w - 120
    cv2.rectangle(panel, (8, 56), (8 + bar_w, 74), GRAY, 1)
    fill = int(bar_w * min(info["run"], need) / need)
    cv2.rectangle(panel, (8, 56), (8 + fill, 74), GREEN if info["stable"] else YELLOW, -1)
    put(panel, f"{info['run']}/{need}", (bar_w + 16, 71))
    put(panel, info["reason"], (8, 96), GREEN if info["stable"] else YELLOW)
    put(panel, f"fps={info['fps']:.1f}  frames={info['frames']}", (8, 118), GRAY)
    if info["warning"]:
        put(panel, info["warning"], (8, 140), RED, 0.5, 1)
    put(panel, f"ROBOT: {info['robot']}", (8, 162),
        RED if "HOLDING" in info["robot"] or "FAIL" in info["robot"] else WHITE)
    # 선택될 층 · 관절각 · 순서 (SPACE를 누르면 이 계획으로 동작)
    y = 184
    level = info.get("level")
    if info["box"] is None or level is None:
        put(panel, f"PLAN: none (target count={info.get('count')} -> need 1 or 2 baskets)", (8, y), YELLOW, 0.45)
    else:
        put(panel, f"PLAN: {info['side']} {ip.LEVEL_NAME[level]}  (count on {info['side']}={info['count']})"
                   f"{'  transit on' if info.get('transit') else '  transit OFF'}", (8, y), GREEN, 0.45)
        p = ip.POSES[(info["side"], level)]
        y += 18
        for name in ("ABOVE", "PICK", "TRANSIT"):
            if name not in p:   # TRANSIT 없는 경우(MID 사용)
                continue
            put(panel, f"{name:8s} {p[name]}", (8, y), WHITE, 0.4)
            y += 16
        put(panel, f"PINKY_ABOVE {p.get('PINKY_ABOVE', ip.PINKY_ABOVE)}", (8, y), WHITE, 0.4)
        y += 16
        fwd = info.get("place_fwd", 0)
        place_v = p.get("PLACE_FWD", {}).get(fwd) if fwd else None
        put(panel, f"PLACE{'+%dmm' % fwd if place_v else ''}    {place_v or p.get('PLACE', ip.PLACE)}", (8, y), WHITE, 0.4)
        y += 18
        put(panel, ("HOME>" if info.get("home") else "") + "open>" + ("PRE>" if p.get("PRE") else "") + "ABOVE>PICK>close>ABOVE>" + ("TRANSIT>" if info.get("transit") else "")
                   + "PINKY_ABOVE>PLACE>open>PINKY_ABOVE" + (">HOME" if info.get("home") else ""), (8, y), GRAY, 0.4)
    if info.get("step"):
        put(panel, info["step"], (w - 230, 184), YELLOW, 0.45)
    return np.vstack([view, panel])


def blank(w=640, h=480, text="waiting for camera frames..."):
    img = np.zeros((h, w, 3), dtype=np.uint8)
    put(img, text, (20, h // 2), YELLOW, 0.7, 2)
    return img


# ---------------------------------------------------------------- main
def parse_args(cfg):
    p = argparse.ArgumentParser(description="Phony 입고 단독 시험: 카메라 인식 보기 + SPACE로 put_empty")
    p.add_argument("--view-only", action="store_true", help="인식만 보기. 팔은 절대 움직이지 않음")
    p.add_argument("--side", default=str(cfg["target_side"]).upper(), choices=["LEFT", "RIGHT"],
                   help="우선 더미 쪽 (기본: phony.yaml target_side)")
    p.add_argument("--no-fallback", action="store_true",
                   help="우선 쪽이 비어도 반대쪽을 고르지 않음 (기본: phony.yaml fallback_to_other_side)")
    p.add_argument("--camera-port", type=int, default=int(cfg["camera_port"]))
    p.add_argument("--robot-host", default=cfg["robot_host"])
    p.add_argument("--python", default=cfg["put_empty_python"], help="Pi에서 put_empty_traj.py를 돌릴 python")
    p.add_argument("--robot-port", default=cfg["robot_port"])
    p.add_argument("--baud", type=int, default=int(cfg["robot_baud"]))
    p.add_argument("--no-transit", action="store_true",
                   help="ABOVE에서 PINKY_ABOVE로 바로 감 (녹화 경로와 47~86mm 차이). 기본은 녹화 경유점 사용")
    p.add_argument("--no-home", action="store_true", help="시작 · 끝에 HOME(0,0,0,0,0,0)으로 가지 않음")
    p.add_argument("--place-fwd", type=int, default=0, choices=[0, 5, 10],
                   help="놓는 자리를 바깥쪽으로 mm만큼 (값이 녹화된 경우만: 지금은 RIGHT 아래층)")
    p.add_argument("--show-plan", action="store_true", help="네 경우 계획만 출력하고 끝 (카메라 · 팔 안 씀)")
    return p.parse_args()


def main():
    cfg = load_config_defaults()
    args = parse_args(cfg)
    fallback = bool(cfg["fallback_to_other_side"]) and not args.no_fallback
    if args.show_plan:
        for (side, level) in ip.POSES:
            print(f"\n== {side} {ip.LEVEL_NAME[level]}")
            print("\n".join(ip.plan_lines(ip.build_plan(side, level, not args.no_transit, not args.no_home, args.place_fwd))))
        return
    preferred = args.side

    # 1) 노드와 같이 돌지 않게
    others = find_processes(("swap_node", "phony.launch", "vision_exc"))
    if others:
        print("[CHECK] Phony 노드 / vision_exc가 돌고 있습니다 (같은 카메라 포트 · 같은 팔):")
        for who in others:
            print(f"        {who}")
        if not args.view_only:
            print("        팔 동작 모드는 노드를 끄고 실행하세요. 종료합니다.")
            sys.exit(2)
        print("        --view-only라 계속하지만, 노드가 put_empty를 받으면 영상을 뺏길 수 있습니다.")
    check_port_free(args.camera_port)

    robot = None
    if not args.view_only:
        robot = RobotRunner(args.robot_host, args.python, args.robot_port, args.baud, not args.no_transit, not args.no_home,
                            args.place_fwd)
        print(f"[ROBOT] 팔 동작 모드: Pi {args.robot_host}, python {args.python}, 층=바구니 개수로 자동. "
              "SPACE는 안정 판정(STABLE)일 때만 동작합니다.")
    else:
        print("[VIEW] --view-only: 팔은 움직이지 않습니다.")

    # 2) 카메라 (노드와 같은 BasketCamera · 파이프라인)
    camera = bv.BasketCamera(args.camera_port)
    baseline = len(_udp_inodes(args.camera_port))
    print(f"[CAMERA] UDP {args.camera_port} 수신 시작 (내 소켓 {baseline}개). 키: SPACE 팔 · L/R 쪽 · Q 끝")

    stabilizer = bv.DetectionStabilizer()
    cv2.namedWindow(WINDOW, cv2.WINDOW_AUTOSIZE)
    frames = 0
    fps = 0.0
    fps_t, fps_n = time.monotonic(), 0
    last_frame_t = time.monotonic()
    last_port_check = 0.0
    port_shared = False
    last_reason_kind = None
    info = None
    message = ""
    message_until = 0.0

    try:
        while True:
            now = time.monotonic()
            # 포트 감시: 내 소켓 말고 누가 붙으면 경고 (영상이 그쪽으로 갈 수 있음)
            if now - last_port_check > 1.0:
                last_port_check = now
                count = len(_udp_inodes(args.camera_port))
                if count > baseline and not port_shared:
                    print(f"[PORT] 경고: 다른 프로세스가 UDP {args.camera_port}를 열었습니다 "
                          f"{_pids_for_inodes(_udp_inodes(args.camera_port))}")
                port_shared = count > baseline

            frame = camera._frame(wait_s=0.05)   # 노드 detect()와 같은 프레임 읽기
            if frame is not None:
                frames += 1
                fps_n += 1
                last_frame_t = now
                if now - fps_t >= 1.0:
                    fps, fps_t, fps_n = fps_n / (now - fps_t), now, 0

                # ---- 노드 BasketCamera.detect() 한 바퀴와 같은 계산 ----
                left, right = bv.detect_baskets(frame)
                side, box, fallback_used = bv.choose_active_target(preferred, left, right, fallback)
                prev_side = stabilizer.last_side
                stable = stabilizer.update(side, len(left), len(right), box)
                side_changed = prev_side is not None and box is not None and prev_side != side
                run, reason = diagnose(stabilizer, side_changed, box, stable)

                kind = reason.split(":")[0]
                if kind != last_reason_kind:
                    print(f"[VISION] {reason} | target={side} box={box} L={len(left)} R={len(right)}")
                    last_reason_kind = kind
                count = len(left) if side == "LEFT" else len(right)
                info = {"left": left, "right": right, "side": side, "box": box, "stable": stable,
                        "fallback_used": fallback_used, "run": run, "reason": reason, "frame": frame,
                        "count": count, "level": ip.level_for_count(side, count) if box is not None else None}

            warning = ""
            if port_shared:
                warning = f"PORT {args.camera_port} SHARED with another process - frames unreliable, arm blocked"
            elif now - last_frame_t > 1.0:
                warning = f"NO FRAME for {now - last_frame_t:.1f}s - check Pi camera sender"
            if now < message_until:
                warning = message

            if info is None:
                img = blank(text=warning or "waiting for camera frames...")
            else:
                img = render(info["frame"], dict(
                    info, view_only=args.view_only, preferred=preferred, fallback=fallback,
                    fps=fps, frames=frames, warning=warning,
                    robot=robot.status if robot else "disabled (--view-only)",
                    transit=not args.no_transit, home=not args.no_home, place_fwd=args.place_fwd, step=robot.step if robot and robot.running else ""))
            cv2.imshow(WINDOW, img)

            key = cv2.waitKey(1) & 0xFF
            if key in (ord("q"), ord("Q"), 27):
                break
            if key in (ord("l"), ord("L"), ord("r"), ord("R")):
                preferred = "LEFT" if key in (ord("l"), ord("L")) else "RIGHT"
                stabilizer = bv.DetectionStabilizer()   # 노드도 요청마다 새로 만든다
                last_reason_kind = None
                print(f"[KEY] 우선 쪽 -> {preferred}")
            if key == ord(" "):
                refuse = None
                if robot is None:
                    refuse = "SPACE ignored: --view-only"
                elif robot.running:
                    refuse = "SPACE ignored: arm is already running"
                elif port_shared:
                    refuse = "SPACE refused: camera port shared"
                elif info is None or now - last_frame_t > 0.5:
                    refuse = "SPACE refused: no fresh frame"
                elif not info["stable"]:
                    refuse = f"SPACE refused: not STABLE ({info['reason']})"
                elif info["level"] is None:
                    refuse = f"SPACE refused: {info['side']} count={info['count']} (need 1 or 2)"
                if refuse:
                    print(f"[KEY] {refuse}")
                    message, message_until = refuse, now + 2.0
                else:
                    x, y, bw, bh = info["box"]
                    print(f"[VISION] {info['side']} 맨 위 바구니 (LEFT={len(info['left'])} "
                          f"RIGHT={len(info['right'])}, 중심 픽셀 {x + bw // 2},{y + bh // 2}"
                          f"{', 반대쪽 자동 선택' if info['fallback_used'] else ''}) "
                          f"-> {ip.LEVEL_NAME[info['level']]} put_empty_traj 실행")
                    robot.start(info["side"], info["level"])
    except KeyboardInterrupt:
        pass
    finally:
        if robot is not None and robot.running:
            print("[ROBOT] 끝내는 중: Pi에 Ctrl-C (mc.stop())")
            robot.cancel()
        camera.close()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
