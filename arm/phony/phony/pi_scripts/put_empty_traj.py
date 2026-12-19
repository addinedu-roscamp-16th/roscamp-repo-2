# ---- 입고: 정해진 관절각 순서로 빈 바구니를 집어 Pode 위에 놓기 (노드 · vision_test 공용) ----
#
# 원본 pi_scripts/put_empty.py를 복사했다. read_angles · wait_until_arrived(도착 확인 · 시간 초과)
# · gripper_open/close · 오류 처리(BaseException → mc.stop())는 원본 그대로이다. 바꾼 것:
#   - 이동 순서를 PC가 PARAMS["plan"]으로 넣어 준다 (phony/inbound_poses.build_plan).
#   - plan의 gripper 단계에 stage가 있으면 [PHONY_STAGE] 줄을 찍는다 (EMPTY_PICKED / EMPTY_PLACED).
#   - 단계마다 [STEP i/n] 줄 (화면 표시용).
#   - HOME에서 시작 · HOME 복귀(home.py)는 PARAMS["home"]이 있을 때만(노드의 return_home: true).
#
import signal
import time

from pymycobot.mycobot280 import MyCobot280

PARAMS = globals().get("PARAMS", {})


def quiet_signals():
    """정지 처리 중에 또 온 신호가 mc.stop()을 끊지 않게 한다."""
    for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, signal.SIG_IGN)


def on_signal(_number, _frame):
    raise KeyboardInterrupt


# PC가 연결을 끊거나(SIGHUP) 끝내라고 할 때(SIGTERM)도 Ctrl-C와 같이 팔을 세운다.
signal.signal(signal.SIGTERM, on_signal)
signal.signal(signal.SIGHUP, on_signal)

PORT = PARAMS.get("port", "/dev/ttyUSB0")
BAUD = PARAMS.get("baud", 1000000)

MOVE_SPEED = 15
GRIPPER_SPEED = 50
GRIPPER_OPEN_WAIT = 0.6
GRIPPER_CLOSE_WAIT = 0.8

# 관절각 이동 완료 판정 (원본 값)
ANGLE_TOLERANCE = 3.0   # deg
STABLE_COUNT = 3
POLL_INTERVAL = 0.05
MOVE_TIMEOUT = 45.0     # s, 이동 1번마다

SIDE = PARAMS["side"]
LEVEL = PARAMS["level"]
PLAN = PARAMS["plan"]


def read_angles(mc, retries=5):
    """get_angles()가 가끔 빈 값을 줘서 몇 번 다시 읽는다."""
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
    """관절각 명령을 보내고, 오차 3도 안 + 멈춤이 3번 연속이면 도착으로 본다."""
    start_angles = read_angles(mc)
    mc.send_angles(target_angles, MOVE_SPEED)
    print(f"[CMD_SENT] {label} -> {target_angles}", flush=True)

    start_time = time.monotonic()
    motion_started = False
    stable_hits = 0
    last_log_time = 0.0
    while (time.monotonic() - start_time) < MOVE_TIMEOUT:
        cur = read_angles(mc)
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
                    print(f"[ARRIVED] {label} ({elapsed:.2f}s, max_err={err:.2f}deg)", flush=True)
                    return
            else:
                stable_hits = 0

            now = time.monotonic()
            if (now - last_log_time) >= 1.0:
                print(f"[MOVING] {label} max_err={err:.2f}deg "
                      f"started={motion_started} is_moving={moving_state}", flush=True)
                last_log_time = now
        time.sleep(POLL_INTERVAL)

    try:
        mc.stop()
    except Exception:
        pass
    time.sleep(0.1)
    final_angles = read_angles(mc)
    try:
        still_moving = mc.is_moving()
    except Exception:
        still_moving = None
    raise RuntimeError(f"{label} 이동 시간 초과 ({MOVE_TIMEOUT}s) | "
                       f"is_moving={still_moving} | angles={final_angles}")


def gripper_open(mc, tag="OPEN"):
    print(f"[GRIPPER] {tag}", flush=True)
    mc.set_gripper_state(0, GRIPPER_SPEED)
    time.sleep(GRIPPER_OPEN_WAIT)


def gripper_close(mc, tag="CLOSE"):
    print(f"[GRIPPER] {tag}", flush=True)
    mc.set_gripper_state(1, GRIPPER_SPEED)
    time.sleep(GRIPPER_CLOSE_WAIT)
    try:
        grip_val = mc.get_gripper_value()
    except Exception:
        grip_val = None
    # 원본도 값을 찍기만 하고 잡힘 판정은 하지 않는다.
    print(f"[GRIPPER] CLOSE COMMAND SENT (gripper_value={grip_val})", flush=True)


def main():
    step = "INIT"
    mc = None
    try:
        step = "CONNECT"
        print("[ROBOT] Phony MyCobot280", flush=True)
        print(f"[ROBOT] TARGET: {SIDE} level={LEVEL} steps={len(PLAN)}", flush=True)
        mc = MyCobot280(PORT, BAUD)
        mc.thread_lock = True
        print("[PHONY_ARM_CONNECTED]", flush=True)           # PC: 여기부터 팔이 움직일 수 있다
        time.sleep(0.5)
        print(f"[INIT_ANGLES] {read_angles(mc)}", flush=True)

        step = "START_FROM_HOME"
        start_from_home(mc)                                 # noqa: F821  HOME이 아니면 여기서 끝(home.py)

        for i, s in enumerate(PLAN, 1):
            step = s["name"]
            print(f"[STEP {i}/{len(PLAN)}] {step}", flush=True)
            if s["op"] == "move":
                wait_until_arrived(mc, s["name"], s["angles"])
            elif s["op"] == "gripper" and s["action"] == "open":
                gripper_open(mc, f"OPEN - {s['name']}")
            elif s["op"] == "gripper" and s["action"] == "close":
                gripper_close(mc, f"CLOSE - {s['name']}")
            else:
                raise ValueError(f"unknown step {s!r}")
            if s.get("stage"):
                print(f"[PHONY_STAGE] {s['stage']}", flush=True)

        step = "RETURN_HOME"
        return_home(mc)                                     # noqa: F821

        step = "COMPLETE"
        print("[COMPLETE] BASKET PLACE SUCCESS", flush=True)
    except SystemExit:                                      # HOME이 아님: 팔에 보낸 것이 없다
        raise
    except BaseException as error:  # KeyboardInterrupt(PC의 취소) 포함
        quiet_signals()
        stopped = mc is None                                # 연결 전이면 팔에 보낸 것이 없다
        if mc is not None:
            try:                                            # 출력보다 팔을 먼저 세운다
                mc.stop()
                stopped = True
            except Exception:
                pass
        if stopped:
            print("[PHONY_STOPPED]", flush=True)
        print(f"[ROBOT ERROR] step={step} | {error!r}", flush=True)
        raise
    finally:
        if mc is not None:
            try:
                print(f"[FINAL_ANGLES] {read_angles(mc)}", flush=True)
            except Exception:
                pass
        print("[ROBOT] Sequence ended", flush=True)


main()
