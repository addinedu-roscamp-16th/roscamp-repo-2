"""가짜 로봇팔: 명령마다 FAKE_ARM_MOVE_S초 걸려 움직이고, 받은 명령을 FAKE_ARM_LOG에 한 줄씩 적는다."""
import json
import os
import time

HOME = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0]   # phony/pi_scripts/home.py의 HOME_ANGLES와 같게


class MyCobot280:
    def __init__(self, port, baud):
        self.seconds = float(os.environ["FAKE_ARM_MOVE_S"])
        self.start = self.goal = self.last_pose()
        self.t0 = 0.0
        self.log("connect")

    @staticmethod
    def last_pose():
        """앞 프로그램이 두고 간 자세(기록의 마지막 이동 · 정지). 처음이면 HOME."""
        if not os.path.exists(os.environ["FAKE_ARM_LOG"]):
            return list(HOME)
        with open(os.environ["FAKE_ARM_LOG"], encoding="utf-8") as f:
            poses = [r["value"] for r in map(json.loads, f) if r["cmd"] in ("move", "stop")]
        return poses[-1] if poses else list(HOME)

    def log(self, name, value=None):
        with open(os.environ["FAKE_ARM_LOG"], "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.monotonic(), "cmd": name, "value": value}) + "\n")

    def _now(self):
        s = (time.monotonic() - self.t0) / self.seconds
        if s >= 1.0:
            return self.goal
        return [a + (b - a) * s for a, b in zip(self.start, self.goal, strict=True)]

    def _go(self, name, goal):
        self.start, self.goal, self.t0 = self._now(), list(goal), time.monotonic()
        self.log(name, list(goal))

    def send_coords(self, coords, speed, mode):
        self._go("move", coords)

    def send_angles(self, angles, speed):
        if os.environ.get("FAKE_ARM_STUCK_AT_HOME_MOVE") and list(angles) == HOME:
            raise RuntimeError("fake arm refuses to go home")
        self._go("move", angles)

    def get_coords(self):
        return self._now()

    def get_angles(self):
        return self._now()

    def is_moving(self):
        return int(time.monotonic() - self.t0 < self.seconds)

    def set_gripper_state(self, state, speed):
        self.log("gripper", state)

    def get_gripper_value(self):
        return 50

    def stop(self):
        self.start = self.goal = self._now()
        self.t0 = 0.0
        self.log("stop", self.goal)
