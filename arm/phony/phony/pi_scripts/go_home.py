# ---- Pi에서 실행: 팔이 HOME인지 확인하고 막음(.hold)을 풀기 (arm_home 도구) ----
# PARAMS["move"]가 true일 때만 지금 자세에서 HOME으로 바로 움직인다. 사람이 보면서 쓴다.
import signal

from pymycobot.mycobot280 import MyCobot280


def on_signal(_number, _frame):
    raise KeyboardInterrupt


signal.signal(signal.SIGTERM, on_signal)
signal.signal(signal.SIGHUP, on_signal)


def main():
    mc = MyCobot280(PARAMS["port"], PARAMS["baud"])              # noqa: F821
    mc.thread_lock = True
    time.sleep(0.5)                                              # noqa: F821
    print(f"[ANGLES] {joint_angles(mc)}", flush=True)            # noqa: F821
    if not PARAMS["move"]:                                       # noqa: F821
        start_from_home(mc)                                      # noqa: F821
        os.remove(HOLD_FILE)                                     # noqa: F821  start_from_home이 HOME을 확인하고 만든 것
        print("[PHONY_HOME]", flush=True)
        return
    try:
        print("[PHONY_ARM_CONNECTED]", flush=True)
        return_home(mc)                                          # noqa: F821
    except BaseException:
        mc.stop()
        print("[PHONY_STOPPED]", flush=True)
        raise


main()
