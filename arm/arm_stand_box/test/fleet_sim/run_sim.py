#!/usr/bin/env python3
"""관제 통합 시험대: 진짜 세우기 노드를 가짜 Pi · 가짜 팔 · 대역 세우기 프로세스와 함께 띄운다.

관제(fleet_manager)를 stand_enabled로 켜 이 노드에 붙이면, 실물 없이 StandBox 목표 · stand_state ·
set_lock · 결과(성공 · NOT_READY · 집기 실패 · home_pending · 취소 · 시간 한도)를 함께 확인할 수 있다.

실물과 완전히 나눈다:
  - 설정은 시험 폴더 안에 새로 만든다. config/stand_box.toml은 읽지도 고치지도 않는다.
  - ssh는 test/fake_pi/bin/ssh(이 PC에서 돈다), pymycobot은 test/fake_pi/pymycobot(가짜 팔)만 쓴다.
    둘 중 하나라도 진짜가 잡히면 켜지 않는다. 로봇 주소도 없는 이름(nobody@fake-pi)이다.
  - 실물 망 도메인(6)과 디스커버리 서버가 잡혀 있으면 켜지 않는다.
  - 정책 · 비전은 돌지 않는다. 결과는 시나리오(stand_in_worker.py)가 정한다.

  python3 run_sim.py start  <폴더> [--no-pick] [--stand-only] [--timeout-s 280] [--default success] [--mode TEST]
  python3 run_sim.py queue  <폴더> 시나리오 [시나리오…]     다음 목표들에 차례로 쓸 시나리오
  python3 run_sim.py home   <폴더>                          가짜 팔을 HOME에 두고 .hold를 지움(사람이 HOME 확인한 셈)
  python3 run_sim.py status <폴더>
"""
import argparse
import fcntl
import json
import os
import shutil
import socket
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEST = HERE.parent
FAKE_BIN, FAKE_PY = TEST / "fake_pi" / "bin", TEST / "fake_pi"
EXAMPLE_POSES = HERE / "pick_poses_example.json"
REAL_DOMAIN = "6"
FAKE_HOST = "nobody@fake-pi"
BOX = '[{"pos_m": [0.2732, -0.05, 0.03], "quat_wxyz": [1, 0, 0, 0]}]'   # 카메라 자리 표시(대역은 읽지 않음)


def scenarios():
    sys.path.insert(0, str(HERE))
    from stand_in_worker import SCENARIOS
    return SCENARIOS


def refuse(text):
    sys.exit(f"run_sim: {text}")


def free_port():
    with socket.create_server(("127.0.0.1", 0)) as server:
        return server.getsockname()[1]


def prepare(folder, args):
    """시험 폴더에 설정 · 대역 프로세스 · 가짜 팔 기록 자리를 만든다. → 노드 매개변수"""
    folder.mkdir(parents=True, exist_ok=True)
    worker = folder / "worker"
    worker.write_text(f"#!{sys.executable}\n" + (HERE / "stand_in_worker.py").read_text(encoding="utf-8"),
                      encoding="utf-8")
    worker.chmod(0o755)
    (folder / "box.json").write_text(BOX)
    (folder / "default").write_text(args.default)
    pick = "" if args.no_pick else (f'[pick]\nzero_offset_deg = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0]   # 가짜 팔 전용\n'
                                    f'poses_file = "{EXAMPLE_POSES}"\n')
    (folder / "stand_sim.toml").write_text(
        "# 관제 통합 시험대 전용(run_sim.py가 만듦). 실물에 쓰지 않는다. ssh · 팔이 모두 가짜라 allow_real을 켠다\n"
        f'profile = "ep20s_b1"\nlog_dir = "{folder}/log"\n[robot]\nallow_real = true\n'
        f'[box]\nsource = "replay"\nreplay_file = "{folder}/box.json"\n{pick}', encoding="utf-8")
    return {"robot_host": FAKE_HOST, "robot_port": str(folder / "arm_port"),
            "arm_lock_file": str(folder / "arm.lock"), "worker_python": str(worker),
            "config_file": str(folder / "stand_sim.toml"), "relay_python": sys.executable,
            "relay_port": free_port(), "relay_idle_s": 10.0, "timeout_s": float(args.timeout_s),
            "stand_only": bool(args.stand_only), "probe_period_s": 2.0}


def isolate(folder):
    """가짜 ssh · 가짜 팔만 잡히게 환경을 바꾸고, 실물로 갈 길이 남았으면 켜지 않는다."""
    domain = os.environ.get("ROS_DOMAIN_ID", "")
    if not domain or domain == REAL_DOMAIN:
        refuse(f"ROS_DOMAIN_ID를 실물 망({REAL_DOMAIN})이 아닌 시험 번호로 정하세요. 관제도 같은 번호로 켭니다")
    if os.environ.get("ROS_DISCOVERY_SERVER"):
        refuse("ROS_DISCOVERY_SERVER가 잡혀 있습니다. 실물 망에 붙지 않게 지우고 켜세요")
    os.environ["PATH"] = f"{FAKE_BIN}:{os.environ['PATH']}"
    os.environ["PYTHONPATH"] = f"{FAKE_PY}:{os.environ.get('PYTHONPATH', '')}"
    os.environ["FAKE_ARM_LOG"] = str(folder / "arm.jsonl")
    os.environ.setdefault("FAKE_ARM_MOVE_S", "0.5")
    if Path(shutil.which("ssh") or "") != FAKE_BIN / "ssh":
        refuse("가짜 ssh가 잡히지 않습니다")


def start(args):
    folder = Path(args.folder).expanduser().resolve()
    from arm_stand_box.settings import PACKAGE
    if folder == PACKAGE or PACKAGE in folder.parents or (PACKAGE / "config") in folder.parents:
        refuse("시험 폴더를 패키지 안에 두지 마세요")
    isolate(folder)
    parameters = prepare(folder, args)
    import rclpy
    from arm_stand_box import node as stand_node
    from rclpy.executors import ExternalShutdownException, MultiThreadedExecutor

    ros_args = ["--ros-args"]
    for name, value in parameters.items():
        text = str(value).lower() if isinstance(value, bool) else str(value)
        ros_args += ["-p", f"{name}:={text}"]
    rclpy.init(args=ros_args)
    print(f"[시험대] 가짜 Pi · 가짜 팔 · 대역 세우기. 도메인 {os.environ['ROS_DOMAIN_ID']}, 폴더 {folder}", flush=True)
    print(f"[시험대] 집기 설정 {'없음(PICK_LOAD_NOT_READY)' if args.no_pick else '예시'}, "
          f"기본 시나리오 {args.default}, 노드 시간 한도 {args.timeout_s} s", flush=True)
    node = stand_node.StandBoxNode()
    executor = MultiThreadedExecutor(num_threads=4)
    executor.add_node(node)
    if args.mode:                                     # 브리지 없이 할 때만. 브리지를 켜면 브리지가 낸다
        from fleet_interfaces.msg import SystemMode
        from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
        helper = rclpy.create_node("stand_sim_mode")
        latched = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                             durability=DurabilityPolicy.TRANSIENT_LOCAL)
        helper.create_publisher(SystemMode, "/system/mode", latched).publish(SystemMode(mode=args.mode))
        executor.add_node(helper)
        print(f"[시험대] /system/mode = {args.mode} (브리지 대신)", flush=True)
    try:
        executor.spin()
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.close()
        executor.shutdown(timeout_sec=15)
        node.destroy_node()
        rclpy.try_shutdown()


def queue(args):
    folder = Path(args.folder).expanduser().resolve()
    known = scenarios()
    for text in args.names:
        if text.partition(":")[0] not in known:
            refuse(f"모르는 시나리오 {text}. 있는 것: {', '.join(known)}")
    with open(folder / "scenarios.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = folder / "scenarios.json"
        items = json.loads(path.read_text()) if path.exists() else []
        path.write_text(json.dumps(items + args.names))
    print("다음 목표들:", items + args.names)


def home(args):
    """사람이 팔을 HOME에 두고 확인한 것과 같게 한다(실물의 arm_home · .hold 지우기)."""
    folder = Path(args.folder).expanduser().resolve()
    with open(folder / "arm.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"t": 0, "cmd": "move", "value": [0.0] * 6}) + "\n")
    hold = folder / "arm.lock.hold"
    hold.unlink(missing_ok=True)
    print("가짜 팔 HOME, .hold 지움")


def status(args):
    folder = Path(args.folder).expanduser().resolve()
    path = folder / "scenarios.json"
    print("다음 목표들:", json.loads(path.read_text()) if path.exists() else [],
          "| 기본:", (folder / "default").read_text() if (folder / "default").exists() else "-")
    print(".hold:", (folder / "arm.lock.hold").exists())
    played = folder / "played.jsonl"
    for line in played.read_text().splitlines()[-5:] if played.exists() else []:
        print("돌린 것:", json.loads(line)["scenario"])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("start")
    p.add_argument("folder")
    p.add_argument("--no-pick", action="store_true", help="[pick]을 비워 PICK_LOAD_NOT_READY를 본다")
    p.add_argument("--stand-only", action="store_true", help="세우기만(관제와 함께 쓰지 않는 손 시험 모드)")
    p.add_argument("--timeout-s", type=float, default=280.0, help="노드의 회차 시간 한도(실물 기본 280)")
    p.add_argument("--default", default="success", help="줄에 남은 시나리오가 없을 때")
    p.add_argument("--mode", default="", help="브리지 없이 할 때 /system/mode로 낼 값(예: TEST). 브리지와 함께 쓰지 않음")
    p.set_defaults(run=start)
    p = sub.add_parser("queue")
    p.add_argument("folder")
    p.add_argument("names", nargs="+")
    p.set_defaults(run=queue)
    for name, run in (("home", home), ("status", status)):
        p = sub.add_parser(name)
        p.add_argument("folder")
        p.set_defaults(run=run)
    args = parser.parse_args()
    if args.command == "start" and args.default.partition(":")[0] not in scenarios():
        refuse(f"모르는 시나리오 {args.default}")
    args.run(args)


if __name__ == "__main__":
    main()
