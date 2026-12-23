# ---- 세우기 프로세스를 띄우고 결과를 받는다. 시스템 파이썬에서 쓴다(torch · numpy 필요 없음) ----
# node.py가 부른다. 한 번에 한 회차.
import json
import os
import queue
import subprocess
import threading
import time
from pathlib import Path

ARM_FAULT = "ARM_FAULT"
STOP_GRACE_S = 5.0          # 정지를 요청한 뒤 이 안에 끝나지 않으면 프로세스를 죽인다


def worker_command(python, config, profile=None, relay=None, return_home=False, pick_load=False) -> list:
    """relay: (주소, 포트, 이름)을 주면 설정 파일의 주소 대신 그 중계에 붙고, 이름이 다르면 움직이지 않는다."""
    command = [str(Path(python).expanduser()), "-m", "arm_stand_box.worker", "--config", str(config)]
    command += ["--profile", str(profile)] if profile else []
    if relay:
        host, port, session = relay
        command += ["--relay", host, str(port), session]
    if return_home:
        command.append("--return-home")
    if pick_load:
        command.append("--pick-load")
    return command


def _environment():
    """ROS의 PYTHONPATH가 가상환경의 numpy를 가리지 않도록 이 패키지 위치만 넘긴다."""
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME")}
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    return env


def _failed(code, moved=True, stopped=False, **detail):
    """결과를 받지 못한 실패. moved: 팔이 움직였을 수 있는가."""
    return {"event": "result", "success": False, "reason": ARM_FAULT, "code": code,
            "detail": detail, "steps": None, "moved": moved, "stopped": stopped,
            "stop_sent": moved, "stop_confirmed": False}


def run(command, on_event, should_stop, timeout_s, on_start=None, on_log=None) -> dict:
    """한 회차가 끝날 때까지 기다린다. → result 사건(dict). 어떤 경우에도 프로세스를 남기지 않는다.

    should_stop(): 공통 중단 요청. True가 되면 팔을 세우고 끝낸다. 왜 멈추는지는 부르는 쪽만 안다. 0.02 s마다 부른다.
    결과의 stopped(중단 요청 때문에 끝남) · stop_confirmed(섰다는 답을 받음) · moved(팔이 움직였을 수 있음).
    팔이 선 것은 중계를 끌 때 한 번 더 확인한다(relay.py).
    프로세스가 결과 없이 죽으면 ARM_FAULT다. 그때 로봇은 중계가 연결 끊김을 보고 멈춘다.
    """
    try:
        process = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", env=_environment(), start_new_session=True)
    except OSError as exc:
        return _failed("worker_start_failed", moved=False, error=str(exc))
    if on_start:
        on_start(process)
    lines = queue.Queue()

    def read(stream, name):
        for line in stream:
            lines.put((name, line))
        lines.put((name, None))

    threads = [threading.Thread(target=read, args=(s, n), daemon=True)
               for s, n in ((process.stdout, "out"), (process.stderr, "err"))]
    for thread in threads:
        thread.start()

    result, kill_at, why, killed = None, None, None, False
    deadline = time.monotonic() + timeout_s

    def request_stop():
        nonlocal kill_at
        kill_at = time.monotonic() + STOP_GRACE_S
        try:
            process.stdin.write(json.dumps({"stop": True}) + "\n")
            process.stdin.flush()
        except OSError:
            pass

    try:
        open_streams = 2
        while open_streams:
            now = time.monotonic()
            if kill_at is None and should_stop():
                request_stop()
            if kill_at is None and now > deadline:
                why = "timeout"
                request_stop()
            if kill_at is not None and now > kill_at:
                killed = True
                break
            try:
                name, line = lines.get(timeout=0.02)
            except queue.Empty:
                continue
            if line is None:
                open_streams -= 1
            elif name == "err":
                if on_log:
                    on_log(line.rstrip())
            else:
                event = json.loads(line)
                if event["event"] == "result":
                    result = event
                else:
                    on_event(event)
    finally:
        if process.poll() is None and result is None:
            process.kill()
        try:
            process.wait(timeout=STOP_GRACE_S)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        process.stdin.close()
    if result is None:
        return _failed("worker_killed" if killed else why or "worker_died",
                       stopped=kill_at is not None and why is None, exit_code=process.returncode)
    if why == "timeout":
        result = {**result, "reason": ARM_FAULT, "code": "timeout", "stopped": False}
    return result
