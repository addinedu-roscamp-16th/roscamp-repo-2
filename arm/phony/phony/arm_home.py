# ---- 사람이 쓰는 도구: 팔이 HOME인지 확인하고, 확인되면 다음 작업의 막음(.hold)을 푼다 ----
#   ros2 run phony arm_home           HOME인지 확인만. 팔을 움직이지 않는다
#   ros2 run phony arm_home --move    지금 자세에서 HOME으로 바로 움직인다. 경로에 부딪힐 것이 없는지 사람이 먼저 본다
# Phony가 ERROR면 이 뒤에 락 해제 → 잠금을 한다. 설정은 config/phony.yaml을 쓴다.
import argparse
import signal
import sys
import threading
from pathlib import Path

import yaml

from phony import remote


def run(values, move, host, speed, should_stop, on_line=print):
    params = {"port": values["robot_port"], "baud": values["robot_baud"], "lock_file": values["arm_lock_file"],
              "allow_hold": True, "move": move,
              "home": {"tolerance_deg": values["home_tolerance_deg"], "speed": speed, "via": []}}
    return remote.run(host, values["put_empty_python"], "go_home.py", params, on_line, should_stop)


def main():
    from ament_index_python.packages import get_package_share_directory
    config = Path(get_package_share_directory("phony"), "config", "phony.yaml")
    values = yaml.safe_load(config.read_text(encoding="utf-8"))["phony_arm_ship"]["ros__parameters"]
    p = argparse.ArgumentParser()
    p.add_argument("--move", action="store_true", help="지금 자세에서 HOME으로 바로 움직임")
    p.add_argument("--robot-host", default=values["robot_host"])
    p.add_argument("--speed", type=int, default=10)
    args = p.parse_args()
    if args.move and input("팔이 지금 자세에서 HOME(모든 관절 0도)으로 바로 움직입니다. 경로에 사람 · 상자 · 바구니가 "
                           "없는 것을 눈으로 확인했으면 yes: ").strip() != "yes":
        sys.exit("움직이지 않았습니다")
    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    result = run(values, args.move, args.robot_host, args.speed, stop.is_set)
    if result.home:
        print("HOME 확인. 막음을 풀었습니다. Phony가 ERROR면 락 해제 → 잠금을 하세요")
        return
    if result.maybe_moving:
        print("팔이 멈췄다는 답을 받지 못했습니다. 다가가지 마세요")
    sys.exit("HOME이 아닙니다. 막음은 그대로입니다")


if __name__ == "__main__":
    main()
