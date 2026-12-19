# ==== 쓰지 않는 파일 (2026-12-19부터) ====
# 노드(swap_node.py)와 vision_test는 put_empty_traj.py를 쓴다. 입고 동작을 고치려면 이 파일이 아니라
# phony/inbound_poses.py(자세 · 순서)와 put_empty_traj.py(속도 · 도착 판정)를 고친다. 예전 동작 참고용으로만 남겨 둔다.
#
# ---- Pi에서 실행: 빈 바구니 더미 맨 위 바구니를 집어 Pode(AMR) 위에 놓기 (SwapBasket put_empty 단계) ----
#
# 원본: 포니 담당 vision_exc.py의 build_remote_robot_script() (2026-12-05, 아직 시험 중인 입고 코드).
# 관절각 · 속도 · 도착 판정은 원본 그대로이다. 바꾼 것:
#   - 어느 더미(LEFT/RIGHT)를 집을지와 관절각은 PC 노드가 PARAMS로 넣어 준다 (원본은 f-string으로 끼워 넣음).
#   - 단계 표시 줄 [PHONY_STAGE] EMPTY_PICKED / EMPTY_PLACED 추가 (PC 노드가 holding · put_empty_done을 정함).
#   - KeyboardInterrupt(PC의 취소 = Ctrl-C)에도 mc.stop()을 부르도록 except를 BaseException으로.
#
# 2026-12-18: 놓기 전후에 AMR_SAFE(Pode 놓는 자리 바로 위)를 거친다. 놓은 뒤 팔은 AMR_SAFE에 있다.
#   Pode가 떠나기 전에 팔이 비켜야 하는지(SH-T7)는 포니 담당 · 관제와 정할 일이라 동작을 더하지 않았다.
#
# 이 파일은 PC에서 import하지 않는다. Pi의 python으로만 실행된다 (pymycobot 필요).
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
SAFE_NAME = PARAMS["safe_name"]
SAFE_ANGLES = PARAMS["safe_angles"]
PICK_NAME = PARAMS["pick_name"]
PICK_ANGLES = PARAMS["pick_angles"]
AMR_PLACE_ANGLES = PARAMS["amr_place_angles"]
AMR_SAFE_ANGLES = PARAMS.get("amr_safe_angles")   # Pode 놓는 자리 바로 위. 없으면(옛 호출) 거치지 않음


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
        print(f"[ROBOT] TARGET: {SIDE}", flush=True)
        mc = MyCobot280(PORT, BAUD)
        mc.thread_lock = True
        print("[PHONY_ARM_CONNECTED]", flush=True)           # PC: 여기부터 팔이 움직일 수 있다
        time.sleep(0.5)
        print(f"[INIT_ANGLES] {read_angles(mc)}", flush=True)

        step = "START_FROM_HOME"
        start_from_home(mc)                                 # noqa: F821  HOME이 아니면 여기서 끝(home.py)

        step = "GRIPPER_OPEN_INITIAL"                       # 1. 그리퍼 열기
        gripper_open(mc, "OPEN - INITIAL")

        step = f"MOVE_{SAFE_NAME}"                          # 2. 더미 위 SAFE
        wait_until_arrived(mc, SAFE_NAME, SAFE_ANGLES)

        step = f"MOVE_{PICK_NAME}"                          # 3. 맨 위 바구니 잡는 자리
        wait_until_arrived(mc, PICK_NAME, PICK_ANGLES)

        step = "GRIPPER_CLOSE"                              # 4. 잡기
        gripper_close(mc, "CLOSE")
        print("[PHONY_STAGE] EMPTY_PICKED", flush=True)

        step = f"MOVE_{SAFE_NAME}_LIFT"                     # 5. SAFE로 들어 올리기
        wait_until_arrived(mc, f"{SAFE_NAME} - LIFT", SAFE_ANGLES)

        if AMR_SAFE_ANGLES:                                 # 6. Pode 놓는 자리 바로 위
            step = "MOVE_AMR_SAFE"
            wait_until_arrived(mc, "AMR_SAFE", AMR_SAFE_ANGLES)

        step = "MOVE_AMR_PLACE"                             # 7. Pode 위 놓는 자리
        wait_until_arrived(mc, "AMR_PLACE", AMR_PLACE_ANGLES)

        step = "GRIPPER_OPEN_RELEASE"                       # 8. 놓기
        gripper_open(mc, "OPEN - RELEASE")
        print("[PHONY_STAGE] EMPTY_PLACED", flush=True)

        if AMR_SAFE_ANGLES:                                 # 9. 곧게 위로 빠지기
            step = "MOVE_AMR_SAFE_RETREAT"
            wait_until_arrived(mc, "AMR_SAFE - RETREAT", AMR_SAFE_ANGLES)

        step = "RETURN_HOME"                                # 10. HOME 복귀(home.py)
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
