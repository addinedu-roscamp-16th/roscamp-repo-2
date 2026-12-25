# ---- 세우기 실행 프로세스: 전용 가상환경에서 한 회차를 돌리고 끝난다(ROS 없음) ----
#   python -m arm_stand_box.worker --config stand_box.toml [--profile 이름]
# 표준 출력: JSON 한 줄씩. phase · step · 마지막에 result 하나.
# 표준 입력: {"stop": true}면 팔을 세우고 끝낸다. 입력이 닫혀도(부른 쪽이 죽음) 같다.
import argparse
import json
import os
import signal
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

import numpy as np

from arm_stand_box import assets
from arm_stand_box.episode import ARM_FAULT, NOT_READY, Episode
from arm_stand_box.motion.compensation import make_compensation
from arm_stand_box.motion.step_plan import StepParams
from arm_stand_box.policy.actor import load_actor
from arm_stand_box.robot import Robot, RobotError
from arm_stand_box.settings import (
    load_config,
    load_pick_poses,
    load_profile,
    load_replay,
    pick_not_ready,
)
from arm_stand_box.vision.replay import ReplayBox

NOT_STOPPED = {"stopped": False, "stop_sent": False, "stop_confirmed": None}


class Refused(Exception):
    """로봇에 움직임 명령을 보내기 전에 그만둠."""


def _plain(value):
    return value.tolist() if isinstance(value, (np.ndarray, np.generic)) else str(value)


def listen_for_stop(stop):
    for line in sys.stdin:
        try:
            if json.loads(line)["stop"] is True:
                break
        except (ValueError, KeyError, TypeError):
            continue
    stop.set()


def connect(link, max_step_deg, session=None):
    if not link.host:
        raise Refused("robot_host_not_set")
    robot = Robot(link.host, link.port, link.timeout_s)
    info = robot.call("ping")
    if session and info.get("session") != session:
        robot.close()
        raise Refused("other_relay")
    if not info["dry_run"] and not link.allow_real:
        robot.close()
        raise Refused("real_robot_not_allowed")
    if info["max_step_deg"] < max_step_deg:
        robot.close()
        raise Refused("relay_max_step_too_small")
    return robot, info["dry_run"]


def open_box(config):
    if config.box.source == "replay":
        return ReplayBox(load_replay(config.box.replay_file))
    from arm_stand_box.vision.camera import StereoBox
    return StereoBox(config.camera)


def run(args, stop, emit) -> dict:
    robot = box = log_file = None
    try:
        config = load_config(args.config)
        profile = load_profile(args.profile or config.profile)
        params = StepParams(**profile.step)
        compensate, two_stage = make_compensation(profile.compensation)
        poses = None
        if args.pick_load or args.pick_only:               # 집기 준비(영점 · 녹화 자세)가 없으면 움직이기 전에 끝낸다
            problem = pick_not_ready(config.pick)
            if problem:
                raise Refused(f"pick_load_not_ready: {problem}")
            poses = load_pick_poses(config.pick)
        actor = load_actor(profile.policy)
        link, session = config.robot, None
        if args.relay:
            host, port, session = args.relay
            link = replace(link, host=host, port=int(port))
        robot, dry_run = connect(link, params.max_step_deg, session)
        if not dry_run and config.box.source == "replay":
            raise Refused("replay_box_with_real_robot")
        box = open_box(config)
        folder = Path(config.log_dir).expanduser()
        folder.mkdir(parents=True, exist_ok=True)
        log_file = open(folder / time.strftime(f"%Y%m%d_%H%M%S_{profile.name}_{os.getpid()}.jsonl"),
                        "w", encoding="utf-8")

        def log(kind, **values):
            row = {"t": round(time.monotonic(), 3), "kind": kind, **values}
            log_file.write(json.dumps(row, ensure_ascii=False, default=_plain) + "\n")
            log_file.flush()

        def on_event(event):
            if event["event"] == "step" and isinstance(box, ReplayBox):
                box.step = event["step"] + 1
            emit(event)

        log("start", profile=profile.name, dry_run=dry_run, policy=profile.policy,
            policy_sha256=assets.MANIFEST[profile.policy]["sha256"], params=vars(params),
            run=vars(profile.run), compensation=vars(profile.compensation))
        episode = Episode(robot, box, actor, profile, params, compensate, two_stage, stop, on_event,
                          log, args.return_home and not args.pick_load)
        if args.pick_only:                                 # 현장 시험용: 세우기 없이 선 상자를 집는다
            from arm_stand_box.pick_load import run_pick_only
            return run_pick_only(episode, config.pick, poses, args.from_current)
        result = episode.run()
        result["picked"] = False
        if args.pick_load and result["success"]:          # 섰을 때만 이어서 집는다(HOME을 거치지 않음, N-5)
            from arm_stand_box.pick_load import PickLoad
            result.update(PickLoad(episode, config.pick, poses).run(), picked=True)
        return result
    except Refused as exc:
        return {"success": False, "reason": NOT_READY, "code": str(exc), "steps": 0,
                "moved": False, **NOT_STOPPED}
    except (RobotError, RuntimeError, OSError, TypeError, ValueError, KeyError) as exc:
        return {"success": False, "reason": ARM_FAULT if robot else NOT_READY,
                "code": "setup_failed", "detail": {"error": str(exc)}, "steps": 0, "moved": False, **NOT_STOPPED}
    finally:
        for thing in (box, robot, log_file):
            if thing is not None:
                thing.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", help="장치 설정 파일. 없으면 패키지 기본값")
    ap.add_argument("--profile", help="설정 파일의 profile 대신 쓸 이름이나 .toml 경로")
    ap.add_argument("--relay", nargs=3, metavar=("HOST", "PORT", "SESSION"),
                    help="설정 파일의 로봇 주소 대신 붙을 중계(node.py가 켠 것)")
    ap.add_argument("--return-home", action="store_true",
                    help="섰으면 HOME으로 돌아가 확인한 뒤 끝낸다. 다른 끝에서는 돌아가지 않는다")
    ap.add_argument("--pick-load", action="store_true",
                    help="섰으면 HOME을 거치지 않고 집어 Pode 바구니에 싣고 HOME으로 돌아온다(설정 [pick] 필요)")
    ap.add_argument("--pick-only", action="store_true",
                    help="현장 시험용: 세우기 없이 이미 선 상자를 집어 싣는다(노드 · 관제는 쓰지 않음)")
    ap.add_argument("--from-current", action="store_true",
                    help="--pick-only에서 HOME이 아닌 지금 자세(예: 세우고 끝난 자세)에서 시작")
    args = ap.parse_args()
    # 표준 출력에는 JSON만 나가야 한다. 라이브러리가 찍는 글은 표준 오류로 돌린다.
    out = os.fdopen(os.dup(1), "w", buffering=1, encoding="utf-8")
    os.dup2(2, 1)

    def emit(event):
        try:
            out.write(json.dumps(event, ensure_ascii=False, default=_plain) + "\n")
        except BrokenPipeError:
            stop.set()

    stop = threading.Event()
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: stop.set())
    threading.Thread(target=listen_for_stop, args=(stop,), daemon=True).start()
    result = run(args, stop, emit)
    emit({"event": "result", **result})
    sys.stdout.flush()
    os._exit(0)       # 닫히지 않은 카메라 스레드가 종료를 막지 않게. 로봇 연결과 기록은 이미 닫았다


if __name__ == "__main__":
    main()
