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
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

SCRIPT_DIR = Path(__file__).resolve().parent / "pi_scripts"

# ---- Pi 스크립트가 내는 표시 줄 ----
ARM_CONNECTED = "[PHONY_ARM_CONNECTED]"   # 팔에 연결함: 여기부터 움직일 수 있다
AT_HOME = "[PHONY_HOME]"                  # HOME에 멈춘 것을 확인함 (home.py)
NOT_HOME = "[PHONY_NOT_HOME]"             # HOME이 아니라서 움직이지 않음 (home.py)
STOPPED = "[PHONY_STOPPED]"               # mc.stop()을 불렀다
ARM_IN_USE = "[PHONY_ARM_IN_USE]"         # 다른 프로그램이 팔을 쓰고 있어 시작하지 않음 (guard.py)


@dataclass(frozen=True)
class PiResult:
    """Pi 스크립트 한 번의 끝. stopped · stop_confirmed · moved는 세우기(arm_stand_box.client) 결과와 같은 뜻이다."""
    code: int | None
    stopped: bool = False          # should_stop 때문에 끝냄
    stop_confirmed: bool = False   # Pi가 팔을 세웠다고 답함
    moved: bool = False            # 팔이 움직였을 수 있음
    arm_in_use: bool = False       # 다른 프로그램이 팔을 쓰고 있어 시작하지 않음
    home: bool = False             # HOME에 멈춘 것을 확인하고 끝남
    not_home: bool = False         # HOME이 아니라서 시작하지 않음

    @property
    def maybe_moving(self) -> bool:
        """도중에 끝났는데 팔이 섰다는 답이 없다. 사람이 보기 전에는 다음 작업을 시작하면 안 된다."""
        return self.moved and self.code != 0 and not self.stop_confirmed


def build_command(host: str, python: str, script: str, params: dict) -> list[str]:
    return ssh_command(host, python, (SCRIPT_DIR / script).read_text(encoding="utf-8"), params)


def ssh_command(host: str, python: str, source: str, params: dict, args=(), options=()) -> list[str]:
    """파이썬 코드 source를 Pi에서 돌리는 ssh 명령 목록. 팔을 쓰는 프로그램은 모두 이것으로 띄운다(guard.py가 앞에 붙음).

    args: 그 프로그램의 실행 인자. options: 더할 ssh 옵션.
    -tt: 원격에 터미널을 붙여서 stdin으로 보낸 Ctrl-C(\\x03)가 원격 python에 SIGINT로 간다.
    """
    guard = (SCRIPT_DIR / "guard.py").read_text(encoding="utf-8")
    guard += "\n" + (SCRIPT_DIR / "home.py").read_text(encoding="utf-8")
    # 앞에 PARAMS 한 줄과 guard.py · home.py를 붙인다. 스크립트는 globals().get("PARAMS")로 읽는다.
    code = f"import json as _json\nPARAMS = _json.loads({json.dumps(params)!r})\n" + guard + "\n" + source
    encoded = base64.b64encode(code.encode("utf-8")).decode("ascii")
    remote_code = "import base64; exec(base64.b64decode(" + repr(encoded) + "))"
    return [
        "ssh", "-tt", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", *options,
        host,
        " ".join([python, "-u", "-c", shlex.quote(remote_code), *map(shlex.quote, args)]),
    ]


def stop(proc: subprocess.Popen) -> bool:
    """Ctrl-C를 보내 Pi 스크립트가 mc.stop() 하게 하고, 안 끝나면 ssh를 끊는다. → 스스로 끝났는가."""
    try:
        if proc.stdin and not proc.stdin.closed:
            proc.stdin.write("\x03")
            proc.stdin.flush()
    except (BrokenPipeError, OSError):
        pass
    try:
        proc.wait(timeout=5.0)
        return True
    except subprocess.TimeoutExpired:
        proc.terminate()
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        return False


def run(host: str, python: str, script: str, params: dict,
        on_line: Callable[[str], None], should_stop: Callable[[], bool]) -> PiResult:
    """Pi 스크립트를 끝까지 돌린다.

    on_line: 출력 한 줄마다 불린다 ([PHONY_STAGE] 줄로 holding 등을 바꿈).
    should_stop: 공통 중단 요청. True가 되면 팔을 세우고 끝낸다. 왜 멈추는지는 부르는 쪽만 안다.
    멈춘 뒤에도 Pi가 끝나며 낸 줄까지 읽는다.
    """
    proc = subprocess.Popen(
        build_command(host, python, script, params),
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, bufsize=1,
    )
    lines: queue.Queue = queue.Queue()
    marks = set()

    def read_output():
        try:
            for line in proc.stdout:
                lines.put(line.rstrip("\r\n"))
        finally:
            lines.put(None)

    def take(line):
        # 터미널이 되비춘 ^C가 앞에 붙을 수 있어 줄 안에서 찾는다.
        marks.update(m for m in (ARM_CONNECTED, STOPPED, ARM_IN_USE, AT_HOME, NOT_HOME) if m in line)
        on_line(line)

    def result(stopped, ended_itself=True):
        # ssh를 강제로 끊었으면 Pi 쪽이 어디까지 했는지 모르므로 움직였을 수 있다고 본다.
        return PiResult(proc.returncode, stopped, STOPPED in marks,
                        NOT_HOME not in marks and (ARM_CONNECTED in marks or not ended_itself),
                        ARM_IN_USE in marks, AT_HOME in marks, NOT_HOME in marks)

    reader = threading.Thread(target=read_output, daemon=True)
    reader.start()
    output_done = False
    while proc.poll() is None or not output_done:
        if should_stop():
            ended_itself = stop(proc)
            reader.join(timeout=1.0)
            while not lines.empty():
                line = lines.get()
                if line is not None:
                    take(line)
            return result(True, ended_itself)
        try:
            line = lines.get(timeout=0.1)
        except queue.Empty:
            continue
        if line is None:
            output_done = True
            continue
        take(line)
    return result(False)
