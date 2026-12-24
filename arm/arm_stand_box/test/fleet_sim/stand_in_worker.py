"""관제 통합 시험대의 대역 세우기 프로세스. 정책 · 카메라 없이, 정한 시나리오대로 사건과 결과를 낸다.

진짜 세우기 프로세스(worker.py)와 같은 줄 형식(JSON 한 줄)으로 phase · result를 내고,
노드가 켠 중계에 실제로 붙어 가짜 팔을 움직인다. 그래서 노드의 HOME 확인 · .hold · stand_state가
진짜와 같은 길로 바뀐다. 실물 Pi · 정책 · 비전은 쓰지 않는다.

시나리오는 시험 폴더의 scenarios.json(차례대로 하나씩 꺼냄, 비면 default)에서 읽는다.
"이름" 또는 "이름:phase_s=초"(단계마다 기다리는 시간, 기본 2초).
"""
import fcntl
import json
import select
import sys
import time
from pathlib import Path

from arm_stand_box.robot import Robot, RobotError

FOLDER = Path(sys.argv[0]).resolve().parent         # run_sim.py가 이 파일을 시험 폴더에 worker로 복사한다
AWAY = [30.0, -20.0, -20.0, 0.0, 0.0, 0.0]          # 세우는 동안 가 있을 자리(가짜 팔)
SPEED = 20                                          # 중계 한도 1..30

# 이름 → (지나갈 단계, 끝). 끝: success · reason · code · moved · home · picked · box_at · stop(멈춤 명령 보냄)
#   ok = True이면 성공, home = True이면 HOME으로 돌아와 확인
STAND = ["DETECTING", "STANDING", "VERIFYING"]
PICK = [*STAND, "PICKING"]
LOAD = [*PICK, "LOADING"]
SCENARIOS = {
    "success": (LOAD + ["RETURNING"], dict(ok=True, code="loaded", home=True, picked=True, box_at="BASKET")),
    "home_fail": (LOAD + ["RETURNING"], dict(ok=True, code="loaded", home=False, picked=True, box_at="BASKET")),
    "not_ready": ([], dict(reason="NOT_READY", code="hot_servo_before_move", moved=False)),
    "recognition_error": (["DETECTING"], dict(reason="RECOGNITION_ERROR", code="box_not_found", moved=False)),
    "stand_failed": (STAND, dict(reason="STAND_FAILED", code="not_standing")),
    "pick_failed_plate": (PICK, dict(reason="PICK_FAILED", code="grip_failed", picked=True, box_at="PLATE",
                                     stop=True)),
    "pick_failed_gripper": (LOAD, dict(reason="PICK_FAILED", code="gripper_not_open", picked=True,
                                       box_at="GRIPPER", stop=True)),
    "pick_failed_unknown": (LOAD, dict(reason="PICK_FAILED", code="dropped", picked=True, box_at="UNKNOWN",
                                       stop=True)),
    "path_not_clear": (PICK, dict(reason="PICK_FAILED", code="path_not_clear", picked=True, box_at="PLATE")),
    "arm_fault": (["DETECTING", "STANDING"], dict(reason="ARM_FAULT", code="robot_link", stop=True,
                                                  confirmed=False)),
    "hang": (["DETECTING", "STANDING"], dict(wait_stop=True)),       # 멈춤 요청(취소 · 락 · 비상정지)까지 기다림
    "deaf": (["DETECTING", "STANDING"], dict(wait_stop=True, deaf=True)),  # 멈춤 요청도 듣지 않음 → 노드 시간 한도
}


def say(**event):
    print(json.dumps(event, ensure_ascii=False), flush=True)


def next_scenario():
    """scenarios.json의 첫 항목을 꺼낸다. 비었으면 default 파일. → (이름, 단계 시간)"""
    with open(FOLDER / "scenarios.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = FOLDER / "scenarios.json"
        queue = json.loads(path.read_text()) if path.exists() else []
        if queue:
            text = queue.pop(0)
            path.write_text(json.dumps(queue))
        else:
            text = (FOLDER / "default").read_text().strip() if (FOLDER / "default").exists() else "success"
    name, _, option = text.partition(":")
    phase_s = float(option.split("=", 1)[1]) if option.startswith("phase_s=") else 2.0
    with open(FOLDER / "played.jsonl", "a", encoding="utf-8") as f:   # 무엇을 돌렸는지 남긴다
        f.write(json.dumps({"t": time.time(), "scenario": name, "phase_s": phase_s,
                            "argv": sys.argv[1:]}) + "\n")
    return name, phase_s


class Stopped(Exception):
    pass


def main():
    host, port, session = sys.argv[sys.argv.index("--relay") + 1:][:3]
    pick_load = "--pick-load" in sys.argv
    robot = Robot(host, int(port), 1.0)
    assert robot.call("ping")["session"] == session
    name, phase_s = next_scenario()
    if name not in SCENARIOS:
        say(event="result", success=False, reason="NOT_READY", code=f"unknown_scenario:{name}", steps=0,
            moved=False, stopped=False, stop_sent=False, stop_confirmed=None, home=False, picked=False,
            box_at="PLATE")
        return
    phases, end = SCENARIOS[name]
    if not pick_load:                                  # stand_only로 띄운 노드: 집기 단계는 없다
        phases = [p for p in phases if p in STAND]
    state = {"moved": False, "picked": False, "box_at": "PLATE", "steps": 0}

    def wait(seconds, deaf=False):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            robot.call("get_angles")                   # 중계 watchdog에 살아 있음을 알림
            if select.select([sys.stdin], [], [], 0.05)[0] and not deaf:
                sys.stdin.readline()
                raise Stopped

    def move(angles):
        robot.call("move_to", angles=angles, speed=SPEED)
        state["moved"] = True
        while robot.call("is_moving")["moving"]:
            wait(0.05)

    def result(success, reason, code, stopped=False, stop_sent=False, confirmed=None, home=False):
        say(event="result", success=success, reason=reason, code=code, steps=state["steps"],
            moved=state["moved"], stopped=stopped, stop_sent=stop_sent, stop_confirmed=confirmed, home=home,
            picked=state["picked"], box_at=state["box_at"], detail={"scenario": name})

    try:
        for phase in phases:
            say(event="phase", phase=phase)
            if phase == "STANDING":
                move(AWAY)
                state["steps"] = 20
            if phase == "PICKING":
                state["picked"] = True
            if phase == "LOADING":
                state["box_at"] = "GRIPPER"
            if phase == "RETURNING":
                if end.get("home"):
                    move([0.0] * 6)
                break
            wait(phase_s)
        if end.get("wait_stop"):
            wait(10 ** 6, deaf=end.get("deaf", False))
        if end.get("ok"):
            home = bool(end.get("home")) and robot.call("confirm_home", tolerance_deg=5.0)["home"]
            state["box_at"] = end["box_at"]
            result(True, "", end["code"], home=home)
            return
        state["picked"] = end.get("picked", state["picked"])
        state["box_at"] = end.get("box_at", state["box_at"])
        if end.get("moved") is False:
            state["moved"] = False
        if end.get("stop"):
            robot.stop()
            result(False, end["reason"], end["code"], stop_sent=True, confirmed=end.get("confirmed", True))
        else:
            result(False, end["reason"], end["code"])
    except Stopped:
        result(False, "STOPPED", "stop_requested", stopped=True, stop_sent=True, confirmed=robot.stop())
    except RobotError as exc:
        result(False, "ARM_FAULT", f"robot_link:{exc}", stop_sent=True, confirmed=False)


if __name__ == "__main__":
    main()
