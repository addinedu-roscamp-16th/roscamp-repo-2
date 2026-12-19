# ---- Pi에서 동작 스크립트보다 먼저 실행: HOME에서 시작하고 HOME으로 돌아오기 ----
#
# 혼자 쓰는 파일이 아니다. remote.py가 guard.py와 동작 스크립트 사이에 붙여 보낸다.
# PARAMS["home"]이 없으면(노드의 return_home: false) 아래 함수는 아무것도 하지 않는다.
#   {"tolerance_deg": 도착으로 볼 관절 오차, "speed": 이동 속도, "via": HOME 전에 거칠 관절각 목록}
# 움직이기 전에 <잠금 파일>.hold를 만들고 HOME을 확인하면 지운다. 도중에 무엇이 잘못되든 이 파일이 남아
# 사람이 확인할 때까지 교환도 상자 세우기도 시작되지 않는다.
import os
import sys
import time

HOME = PARAMS.get("home")                       # noqa: F821
HOLD_FILE = ARM_LOCK_FILE + ".hold"             # noqa: F821  guard.py의 값
HOME_ANGLES = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0]   # 2026-12-18 저녁 J6 영점을 예전 -40° 자리로 다시 잡음 → 같은 물리 자세가 모두 0°
HOME_MOVE_TIMEOUT_S = 45.0


def joint_angles(mc):
    for _ in range(5):
        q = mc.get_angles()
        if isinstance(q, (list, tuple)) and len(q) == 6:
            return [float(v) for v in q]
        time.sleep(0.05)
    raise RuntimeError("관절각을 읽지 못했습니다")


def farthest(a, b):
    return max(abs(a[i] - b[i]) for i in range(6))


def resting_at(mc, target, tolerance):
    """target에서 tolerance 안이고, 0.2 s 사이 관절이 0.5도 넘게 움직이지 않는가."""
    first = joint_angles(mc)
    time.sleep(0.2)
    second = joint_angles(mc)
    return (mc.is_moving() != 1 and farthest(first, second) < 0.5
            and farthest(second, target) <= tolerance)


def start_from_home(mc):
    """HOME이 아니면 팔을 움직이지 않고 끝난다."""
    if not HOME:
        return
    if not resting_at(mc, HOME_ANGLES, HOME["tolerance_deg"]):
        print(f"[PHONY_NOT_HOME] {[round(v, 1) for v in joint_angles(mc)]}", flush=True)
        sys.exit(76)
    open(HOLD_FILE, "a").close()


def return_home(mc):
    """정상으로 끝났을 때만 부른다. 실패하면 예외를 내고, 부른 스크립트가 팔을 세운다."""
    if not HOME:
        return
    for target in [*HOME["via"], HOME_ANGLES]:
        print(f"[HOME] {target}", flush=True)
        mc.send_angles(target, HOME["speed"])
        deadline = time.monotonic() + HOME_MOVE_TIMEOUT_S
        while not resting_at(mc, target, HOME["tolerance_deg"]):
            if time.monotonic() > deadline:
                raise RuntimeError(f"HOME 복귀 시간 초과: {joint_angles(mc)}")
    if os.path.exists(HOLD_FILE):
        os.remove(HOLD_FILE)
    print("[PHONY_HOME]", flush=True)
