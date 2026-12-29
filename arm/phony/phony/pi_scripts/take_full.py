# ---- Pi에서 실행: 찬 바구니를 Pode(AMR)에서 집어 출고대에 놓기 (SwapBasket take_full 단계) ----
#
# 원본: 포니 담당 test_ros_pick_place.py 안의 ROBOT_CODE (2026-12-04 받은 것).
# 동작 · 좌표 · 도착 판정은 원본 그대로이다(2026-12-19 사용자 확정 좌표와 같음). 바꾼 것:
#   - 속도 50 → 30.
#   - 설정 값(포트 · 속도)을 PC 노드가 PARAMS로 넣어 준다 (remote.py가 이 파일 앞에 PARAMS = {...}를 붙여 보냄).
#   - 단계 표시 줄 [PHONY_STAGE] ...: PC 노드가 이 줄을 보고 holding · gripper · took_full을 정한다.
#   - 그리퍼 열기 대기만 0.5초 → 1.5초 (GRIPPER_OPEN_WAIT).
#   - 원본의 try/except/finally를 main() 안으로 옮김. 실패하면 예외로 끝나서 종료 코드가 0이 아니다.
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

SPEED = 30
GRIPPER_SPEED = 80
GRIPPER_WAIT = 0.5         # s, 닫기
GRIPPER_OPEN_WAIT = 1.5    # s, 열기 (원본 0.5: 다 열리기 전에 들어 올리기가 시작될 수 있어 늘림)

# 도착 판정 (원본 값)
POSITION_TOLERANCE = 15   # mm
ANGLE_TOLERANCE = 5       # deg
CHECK_INTERVAL = 0.05
STABLE_COUNT = 2
MOVE_TIMEOUT = 30         # s, 이동 1번마다

# ---- 좌표 (원본에서 실측한 값, [x, y, z, rx, ry, rz]) ----
AMR_ABOVE = [207.6, 11.6, 177.5, 169.93, 4.12, -176.87]
AMR_PICK = [220.6, 25.0, 89.1, 172.1, -2.48, -178.83]
OUTBOUND_ABOVE = [17.6, 191.6, 219.6, 167.96, 6.98, -87.96]
OUTBOUND_PLACE = [7.7, 229.5, 147.3, 171.02, -6.13, -89.27]


def angle_difference(current, target):
    """-180 ~ 180도 넘어감을 고려한 각도 차이."""
    return abs((current - target + 180) % 360 - 180)


def move_coords(mc, name, target):
    """좌표 이동 명령을 보내고, 목표 근처에 2번 연속 들어오면 도착으로 본다."""
    print(f"\n[MOVE] {name}", flush=True)
    mc.send_coords(target, SPEED, 1)
    print(f"[COMMAND SENT] {name}", flush=True)

    start = time.monotonic()
    stable = 0
    last_print = 0
    while time.monotonic() - start < MOVE_TIMEOUT:
        current = mc.get_coords()
        if current is None or len(current) != 6:
            time.sleep(CHECK_INTERVAL)
            continue
        position_error = max(abs(current[i] - target[i]) for i in range(3))
        angle_error = max(angle_difference(current[i], target[i]) for i in range(3, 6))
        elapsed = time.monotonic() - start

        if position_error <= POSITION_TOLERANCE and angle_error <= ANGLE_TOLERANCE:
            stable += 1
        else:
            stable = 0
        if stable >= STABLE_COUNT:
            print(f"[ARRIVED] {name} ({elapsed:.2f}s)", flush=True)
            return

        if elapsed - last_print >= 1:
            print(f"[MOVING] {name} XYZ Error={position_error:.1f}mm "
                  f"Angle Error={angle_error:.1f}deg", flush=True)
            last_print = elapsed
        time.sleep(CHECK_INTERVAL)

    raise RuntimeError(f"{name} 이동 시간 초과")


def gripper_open(mc):
    print("\n[GRIPPER] OPEN", flush=True)
    mc.set_gripper_state(0, GRIPPER_SPEED)
    time.sleep(GRIPPER_OPEN_WAIT)


def gripper_close(mc):
    print("\n[GRIPPER] CLOSE", flush=True)
    mc.set_gripper_state(1, GRIPPER_SPEED)
    time.sleep(GRIPPER_WAIT)


def main():
    print("[CONNECT] Connecting...", flush=True)
    mc = MyCobot280(PORT, BAUD)
    mc.thread_lock = True
    print("[PHONY_ARM_CONNECTED]", flush=True)               # PC: 여기부터 팔이 움직일 수 있다

    try:
        time.sleep(1)
        print("[CONNECTED]", flush=True)
        start_from_home(mc)                                # noqa: F821  HOME이 아니면 여기서 끝(home.py)
        print("\n========== TAKE_FULL START ==========", flush=True)
        gripper_open(mc)                                   # 1. 그리퍼 열기
        move_coords(mc, "AMR_ABOVE", AMR_ABOVE)            # 2. AMR 위 안전 위치
        move_coords(mc, "AMR_PICK", AMR_PICK)              # 3. 바구니 접근
        gripper_close(mc)                                  # 4. 바구니 잡기
        print("[PHONY_STAGE] FULL_PICKED", flush=True)
        move_coords(mc, "AMR_ABOVE_LIFT", AMR_ABOVE)       # 5. 들어 올리기
        move_coords(mc, "OUTBOUND_ABOVE", OUTBOUND_ABOVE)  # 6. 출고 위치 위
        move_coords(mc, "OUTBOUND_PLACE", OUTBOUND_PLACE)  # 7. 내려놓기
        gripper_open(mc)                                   # 8. 놓기
        print("[PHONY_STAGE] FULL_PLACED", flush=True)
        move_coords(mc, "OUTBOUND_RETREAT", OUTBOUND_ABOVE)  # 9. 위로 빠지기
        return_home(mc)                                    # noqa: F821  10. HOME 복귀(home.py)
        print("\n========== TAKE_FULL COMPLETE ==========", flush=True)
    except SystemExit:                                     # HOME이 아님: 팔에 보낸 것이 없다
        raise
    except BaseException as exc:  # KeyboardInterrupt(PC의 취소 = Ctrl-C) 포함
        quiet_signals()
        stopped = False
        try:                                               # 출력보다 팔을 먼저 세운다
            mc.stop()
            stopped = True
        except Exception:
            pass
        if stopped:
            print("[PHONY_STOPPED]", flush=True)
        print(f"\n[ERROR] {exc!r}", flush=True)
        raise
    finally:
        try:
            print("[FINAL COORDS]", mc.get_coords(), flush=True)
        except Exception:
            pass
        print("[FINALIZED]", flush=True)


main()
