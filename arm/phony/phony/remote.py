# ---- Pi에서 pi_scripts/*.py를 ssh로 실행하고, 출력 줄을 PC 노드에 넘긴다 ----
#
# 원본: 포니 담당 test_ros_pick_place.py의 _remote_command · _run_remote · _stop_remote.
# 바꾼 것:
#   - 원본은 스크립트를 파이썬 문자열로 들고 있었다. 여기서는 pi_scripts/ 파일을 읽고 앞에 PARAMS 한 줄을 붙여 보낸다.
#   - 입고(vision_exc.py)는 `echo ... | base64 -d | python -` 방식이라 취소(Ctrl-C)를 못 보냈다.
#     두 단계 모두 출고 코드 방식(ssh -tt + python -c exec)으로 통일해서 취소가 같게 동작한다.
#
# 보안 검사(Slack 등)가 `exec(base64...)` + 비밀번호 없는 ssh를 악성 스크립트로 오인할 수 있다(12-04에 막힘).
# 실제로 하는 일은 이 패키지의 pi_scripts/ 파일을 Pi의 python에서 돌리는 것뿐이다.
from __future__ import annotations

import base64
import json
import queue
import shlex
import subprocess
import threading
from pathlib import Path
from typing import Callable

SCRIPT_DIR = Path(__file__).resolve().parent / "pi_scripts"


def build_command(host: str, python: str, script: str, params: dict) -> list[str]:
    """ssh 명령 목록. -tt: 원격에 터미널을 붙여서 stdin으로 보낸 Ctrl-C(\\x03)가 원격 python에 SIGINT로 간다."""
    source = (SCRIPT_DIR / script).read_text(encoding="utf-8")
    # 스크립트 맨 앞에 PARAMS 한 줄을 붙인다. 스크립트는 globals().get("PARAMS")로 읽는다.
    code = f"import json as _json\nPARAMS = _json.loads({json.dumps(params)!r})\n" + source
    encoded = base64.b64encode(code.encode("utf-8")).decode("ascii")
    remote_code = "import base64; exec(base64.b64decode(" + repr(encoded) + "))"
    return [
        "ssh", "-tt", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
        host,
        python + " -u -c " + shlex.quote(remote_code),
    ]


def stop(proc: subprocess.Popen) -> None:
    """Ctrl-C를 보내 Pi 스크립트가 mc.stop() 하게 하고, 안 끝나면 ssh를 끊는다."""
    try:
        if proc.stdin and not proc.stdin.closed:
            proc.stdin.write("\x03")
            proc.stdin.flush()
    except (BrokenPipeError, OSError):
        pass
    try:
        proc.wait(timeout=5.0)
    except subprocess.TimeoutExpired:
        proc.terminate()
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def run(host: str, python: str, script: str, params: dict,
        on_line: Callable[[str], None], should_stop: Callable[[], bool]) -> tuple[int | None, bool]:
    """Pi 스크립트를 끝까지 돌린다. 돌려주는 값: (종료 코드, 취소했는지).

    on_line: 출력 한 줄마다 불린다 ([PHONY_STAGE] 줄로 holding 등을 바꿈).
    should_stop: True가 되면 취소한다 (액션 취소 · 노드 종료).
    """
    proc = subprocess.Popen(
        build_command(host, python, script, params),
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, bufsize=1,
    )
    lines: queue.Queue = queue.Queue()

    def read_output():
        try:
            for line in proc.stdout:
                lines.put(line.rstrip("\r\n"))
        finally:
            lines.put(None)

    threading.Thread(target=read_output, daemon=True).start()
    output_done = False
    while proc.poll() is None or not output_done:
        if should_stop():
            stop(proc)
            return proc.returncode, True
        try:
            line = lines.get(timeout=0.1)
        except queue.Empty:
            continue
        if line is None:
            output_done = True
            continue
        on_line(line)
    return proc.returncode, False
