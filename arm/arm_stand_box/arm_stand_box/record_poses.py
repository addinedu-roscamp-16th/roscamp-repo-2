# ---- 집기 · 적재 녹화 도구(F-2): 팔을 움직이는 명령은 보내지 않는다 ----
#   python -m arm_stand_box.record_poses capture --host 192.168.0.80 --port 5099 --out pick_poses.json
#       사람이 팔을 자세에 두고 Enter → 관절각(서보 각)을 읽어 지금 칸에 넣는다. 칸 바꾸기: carry · place · exit · home_path
#       보내는 명령은 ping · get_angles · get_gripper뿐이다(READ_ONLY). 서보 힘 빼기 · 옮기기는 이 도구가 하지 않는다.
#   python -m arm_stand_box.record_poses check pick_poses.json [--config stand_box.toml] [--box 314,-44,0]
#       실물 없이 검사: 집기 실행(pick_load)과 같은 함수로 들기 → 운반 → 놓기 → 이탈 → HOME 구간의 바닥 · 관절 한계 ·
#       매달린 상자를 본다. 하나라도 걸리면 종료 코드 1.
# 각도는 서보 각 그대로 적는다. 노트북 relay_client를 거친 값(J6 − 39.19)을 넣으면 안 된다(정리_J6영점 문서).
import argparse
import json
import socket
import sys
from pathlib import Path

import numpy as np

from arm_stand_box.motion import pick_geom as pg
from arm_stand_box.settings import load_config

SLOTS = ("carry", "place", "exit", "home_path")
READ_ONLY = ("ping", "get_angles", "get_gripper")
READS = 5                         # 한 자세에 읽는 횟수(중앙값)
MAX_SPREAD_DEG = 0.5              # 읽는 동안 이보다 흔들리면 다시(손으로 잡고 있는 중)


class ReadOnlyLink:
    """한 줄 JSON 중계(세우기 노드 중계 · RL 실험 중계 둘 다)에 붙는다. READ_ONLY 밖의 명령은 보내지 않는다.

    RL 실험 중계는 요청 번호(id)를 돌려주지 않으므로 응답을 한 줄씩 차례로 받는다.
    """

    def __init__(self, host, port, timeout_s=2.0):
        self.sock = socket.create_connection((host, port), timeout=timeout_s)
        self.file = self.sock.makefile("rwb")

    def call(self, command, **values):
        if command not in READ_ONLY:
            raise RuntimeError(f"record_poses does not send {command!r}")
        self.file.write((json.dumps({"cmd": command, **values}) + "\n").encode())
        self.file.flush()
        answer = json.loads(self.file.readline())
        if not answer.get("ok"):
            raise RuntimeError(f"{command}: {answer.get('error')}")
        return answer

    def close(self):
        self.file.close()
        self.sock.close()


def read_pose(robot):
    """→ (관절각 중앙값, 흔들림°, 그리퍼 값)."""
    rows = np.array([robot.call("get_angles")["angles"] for _ in range(READS)], float)
    spread = float((rows.max(0) - rows.min(0)).max())
    grip = robot.call("get_gripper")
    return np.median(rows, 0), spread, grip.get("value", grip.get("measured_value"))   # 노드 중계 · RL 중계


def empty():
    return {"recorded": "", "note": "서보 각(SDK). 새 팔에서 녹화", "carry": [], "place": None, "exit": [],
            "home_path": [], "gripper": {}}


def capture(robot, out_path, ask=input, say=print):
    data = json.loads(out_path.read_text(encoding="utf-8")) if out_path.exists() else empty()
    slot = "carry"
    say("명령: Enter = 지금 자세 넣기 · carry/place/exit/home_path = 칸 바꾸기 · undo · show · quit")
    while True:
        line = ask(f"[{slot}] > ").strip()
        if line == "quit":
            break
        if line in SLOTS:
            slot = line
            continue
        if line == "show":
            say(json.dumps({k: data[k] for k in SLOTS}, ensure_ascii=False))
            continue
        if line == "undo":
            if slot == "place":
                data["place"] = None
            elif data[slot]:
                data[slot].pop()
            continue
        if line:
            say(f"모르는 명령 {line!r}")
            continue
        q, spread, grip = read_pose(robot)
        if spread > MAX_SPREAD_DEG:
            say(f"흔들림 {spread:.2f}° > {MAX_SPREAD_DEG}°: 팔을 놓고 멈춘 뒤 다시")
            continue
        q = [round(float(x), 2) for x in q]
        if slot == "place":
            data["place"] = q
        else:
            data[slot].append(q)
        data["gripper"][f"{slot}_{len(data[slot]) if slot != 'place' else 0}"] = grip
        out_path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        say(f"{slot}: {q} (그리퍼 {grip})")
    return data


def check(poses_path, pick, box=(314.0, -44.0, 0.0), say=print) -> bool:
    data = json.loads(Path(poses_path).read_text(encoding="utf-8"))
    missing = [k for k in ("carry", "exit") if not data.get(k)] + ([] if data.get("place") else ["place"])
    if missing:
        say(f"비어 있음: {missing}")
        return False
    if len(pick.zero_offset_deg) != 6:
        say("설정 [pick] zero_offset_deg가 없습니다(F-8)")
        return False
    frame = pg.Frame(pick.zero_offset_deg)
    try:
        plan = pg.plan_grasp(frame, *box, pick)
    except pg.PlanError as exc:
        say(f"상자 {box}에서 집기 계획이 없음: {exc}")
        return False
    poses = {k: data.get(k) or [] for k in SLOTS}
    report = pg.check_legs(frame, pg.recorded_legs(frame, plan, poses, pick), pick)
    for row in report:
        say(f"{'통과' if row['ok'] else '걸림'} {row['leg']:8s} 손가락 {row['finger_floor']:6.1f} "
            f"몸체 {row['body_floor']:6.1f} mm, 관절 여유 {row['margin']:5.1f}°")
    return all(row["ok"] for row in report)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="record_poses")
    sub = ap.add_subparsers(dest="what", required=True)
    c = sub.add_parser("capture")
    c.add_argument("--host", required=True)
    c.add_argument("--port", type=int, default=5099)
    c.add_argument("--out", required=True)
    k = sub.add_parser("check")
    k.add_argument("poses")
    k.add_argument("--config")
    k.add_argument("--box", default="314,-44,0", help="상자 x,y mm,회전° (집기 계획 · 들기 구간 검사용)")
    args = ap.parse_args(argv)
    if args.what == "check":
        box = tuple(float(x) for x in args.box.split(","))
        return 0 if check(args.poses, load_config(args.config).pick, box) else 1
    try:
        robot = ReadOnlyLink(args.host, args.port)
        robot.call("ping")
    except (OSError, RuntimeError, ValueError) as exc:
        sys.exit(f"중계에 붙지 못함: {exc}")
    try:
        capture(robot, Path(args.out).expanduser())
    finally:
        robot.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
