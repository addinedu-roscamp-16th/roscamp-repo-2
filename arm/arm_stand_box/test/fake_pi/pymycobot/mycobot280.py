"""가짜 로봇팔: 명령마다 FAKE_ARM_MOVE_S초 걸려 움직이고, 받은 명령을 FAKE_ARM_LOG에 한 줄씩 적는다."""
import json
import os
import threading
import time

# 실물 라이브러리는 불러올 때 스레드를 만든다. 종료 신호가 그 스레드로 가도 중계가 놓치지 않는지 보려고 흉내 낸다.
threading.Thread(target=threading.Event().wait, daemon=True).start()


class Serial:
    """중계(pi/jetcobot_relay.py)가 쓰는 낮은 수준의 관절 조회: 요청을 보낸 그 자리에서 답한다."""

    def _mesg(self, genre):
        return [genre], False, False

    def _flatten(self, command):
        return command

    def _write(self, command):
        pass

    def _read(self, genre, timeout):
        return bytes([0xFE, 0xFE, 14, genre])

    def _process_received(self, data, genre):
        return self.get_angles()

    def _int2angle(self, value):
        return value

    @property
    def _serial_port(self):
        return self

    def reset_input_buffer(self):
        pass


class MyCobot280(Serial):
    def __init__(self, port, baud):
        self.seconds = float(os.environ["FAKE_ARM_MOVE_S"])
        self.lock = threading.RLock()
        self.start = self.goal = self.last_pose()
        self.t0 = 0.0
        self.log("connect")
        time.sleep(float(os.environ.get("FAKE_ARM_CONNECT_S", 0)))
        if "FAKE_ARM_STARTS_MOVING_S" in os.environ:          # 다른 무언가가 이미 움직이는 중
            self.seconds = float(os.environ["FAKE_ARM_STARTS_MOVING_S"])
            self.goal, self.t0 = [90.0] * 6, time.monotonic()

    @staticmethod
    def last_pose():
        """앞 프로그램이 두고 간 자세(기록의 마지막 이동 · 정지). 처음이면 HOME."""
        if not os.path.exists(os.environ["FAKE_ARM_LOG"]):
            return [0.0] * 6
        with open(os.environ["FAKE_ARM_LOG"], encoding="utf-8") as f:
            poses = [r["value"] for r in map(json.loads, f) if r["cmd"] in ("move", "stop")]
        return poses[-1] if poses else [0.0] * 6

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

    def send_angles(self, angles, speed, _async=False):
        self._go("move", angles)

    def get_coords(self):
        return self._now()

    def get_angles(self):
        return self._now()

    def is_moving(self):
        return int(time.monotonic() - self.t0 < self.seconds)

    def set_gripper_state(self, state, speed):
        self.log("gripper", state)

    def set_gripper_value(self, value, speed):
        self.log("gripper", value)

    def is_gripper_moving(self):
        return 0

    def get_servo_temps(self):
        return [30] * 6

    def get_servo_status(self):
        return [0] * 6

    def get_gripper_value(self):
        return 50

    def stop(self):
        self.start = self.goal = self._now()
        self.t0 = 0.0
        self.log("stop", self.goal)
