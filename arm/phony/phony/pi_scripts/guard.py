# ---- Pi에서 동작 스크립트보다 먼저 실행: 팔을 쓰는 프로그램이 이미 있으면 시작하지 않는다 ----
#
# 혼자 쓰는 파일이 아니다. remote.py가 PARAMS 줄과 동작 스크립트 사이에 붙여 보낸다.
# 왜: 상자 세우기용 Pi 중계(jetcobot_relay.py)는 5 s 동안 명령이 없으면 팔을 세운다(watchdog).
#     중계를 켜 둔 채 교환하면 그 안전장치가 교환 동작을 끊는다. watchdog은 그대로 두고, 겹쳐 켜지지 않게 한다.
import fcntl
import os
import sys

ARM_LOCK_FILE = PARAMS.get("lock_file", "/tmp/jetcobot_serial.lock")  # noqa: F821  중계와 같은 파일


def port_users(port):
    """팔 시리얼 포트를 열고 있는 다른 프로세스 번호(같은 사용자 것만 보인다).

    잠금 파일을 쓰지 않는 프로그램(이전 실험용 중계 등)까지 찾는다.
    """
    port, users = os.path.realpath(port), []
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            for fd in os.listdir(f"/proc/{pid}/fd"):
                if int(pid) != os.getpid() and os.path.realpath(f"/proc/{pid}/fd/{fd}") == port:
                    users.append(int(pid))
                    break
        except OSError:
            continue
    return users


def hold_arm():
    """잠금 파일을 잡는다. 돌려준 파일을 닫거나 프로세스가 끝나면 풀린다."""
    why = None
    lock = None
    try:
        lock = open(ARM_LOCK_FILE, "a")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        why = f"{ARM_LOCK_FILE}: {exc}"
    # 다른 프로그램이 팔을 홈이 아닌 곳(상자 옆 등)에 두고 끝났다는 표시. 사람이 팔을 옮긴 뒤 이 파일을 지운다.
    if not why and not PARAMS.get("allow_hold") and os.path.exists(ARM_LOCK_FILE + ".hold"):  # noqa: F821
        why = f"{ARM_LOCK_FILE}.hold: the arm was left away from home, move it home and remove this file"
    users = [] if why else port_users(PARAMS.get("port", "/dev/ttyUSB0"))  # noqa: F821
    if users:
        why = f"pid {users} opened the arm port"
    if why:
        print(f"[PHONY_ARM_IN_USE] {why}", flush=True)
        sys.exit(75)
    return lock


arm_lock = hold_arm()
