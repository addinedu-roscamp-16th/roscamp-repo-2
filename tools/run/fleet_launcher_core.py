"""주행 관제 실행 창의 판단. 창(tkinter)과 명령 실행에서 떨어진 순수 함수만 둔다.

ROS · tkinter를 import하지 않으므로 ROS 없이 시험한다(tools/run/test).
설계: docs/superpowers/specs/2026-12-18-fleet-launcher-design.md
"""
from __future__ import annotations

import ipaddress
import json
import re
import shlex
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

SESSION = "iponic-fleet"
WINDOW = "fleet"
ESTOP_PORT = 8100
NET_TIMEOUT_S = 15
START_TIMEOUT_S = 30
POLL_S = 2
READ_FAIL_LIMIT = 3   # 상태 읽기가 이만큼 이어 실패하면 켜짐 · 켜는 중을 이상으로
SETTINGS_REL = ".config/iponic/fleet_launcher.json"   # 홈 기준

PODES = ("pode1", "pode2", "pode3")
DEVICE_KEYS = (*PODES, "phody", "phony")
PHODY_FAKES = "arm_left arm_right"   # 양팔은 함께(가짜 작업대 하나가 둘을 맡음)
PHONY_FAKES = "arm_ship"


@dataclass(frozen=True)
class Choice:
    """고른 실행 환경. *_mock이 참이면 목업, 거짓이면 실물."""
    pode1_mock: bool = True
    pode2_mock: bool = True
    pode3_mock: bool = True
    phody_mock: bool = True
    phony_mock: bool = True
    server: str = ""

    def mocks(self) -> dict[str, bool]:
        """장치 키(DEVICE_KEYS 순서) → 목업 여부."""
        return {key: getattr(self, f"{key}_mock") for key in DEVICE_KEYS}

    def real_devices(self) -> list[str]:
        """실물로 고른 장치 키(DEVICE_KEYS 순서)."""
        return [key for key, mock in self.mocks().items() if not mock]


def launch_args(c: Choice) -> dict[str, str]:
    """estop_it.launch.py에 넘기는 가짜 장치 인자."""
    arms = [name for mock, name in ((c.phody_mock, PHODY_FAKES), (c.phony_mock, PHONY_FAKES)) if mock]
    return {
        "fake_robots": " ".join(p for p in PODES if c.mocks()[p]) or "none",
        "fake_arms": " ".join(arms) or "none",
    }


def check_server(text: str) -> tuple[str | None, str | None]:
    """디스커버리 서버 주소 검사. (다듬은 값, 오류 글) 중 하나만 None이 아니다."""
    value = text.strip()
    if not value:
        return None, "디스커버리 서버 주소를 넣으세요(IP:포트)"
    if "," in value or ";" in value:
        return None, "디스커버리 서버 주소는 하나만 넣습니다"
    bad = (None, "디스커버리 서버 주소는 IP:포트 모양이어야 합니다")
    host, sep, port = value.rpartition(":")
    # [0-9]만: 전각 · 위 첨자 숫자(\d · isdigit은 참)를 받지 않는다
    ip = r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}"
    if not sep or not re.fullmatch(ip, host) or not re.fullmatch(r"[0-9]{1,5}", port):
        return bad
    try:
        ipaddress.IPv4Address(host)
    except ValueError:
        return bad
    if not 1 <= int(port) <= 65535:
        return bad
    return value, None


def resolve_workspace(env: Mapping[str, str], home: Path) -> tuple[Path, str | None]:
    """빌드된 작업 공간. IPONIC_WS가 있으면 그것, 없으면 ~/iponic_ws."""
    ws = Path(env["IPONIC_WS"]) if env.get("IPONIC_WS") else home / "iponic_ws"
    if not (ws / "install/setup.bash").is_file():
        return ws, f"주행 관제가 빌드되지 않았습니다({ws}에 install/setup.bash 없음)"
    return ws, None


def shell_command(repo: Path, ws: Path, c: Choice) -> str:
    """tmux 셸에 보낼 한 줄. 환경 준비가 실패하면 띄우지 않게 &&로 잇는다."""
    q = shlex.quote
    args = " ".join(q(f"{k}:={v}") for k, v in launch_args(c).items())
    return (f"export IPONIC_REPO={q(str(repo))} IPONIC_WS={q(str(ws))} FLEET_DS={q(c.server)} "
            "FLEET_DOMAIN_ID=6 FLEET_LOCAL=0 && source tools/run/pane_env.sh ros real && "
            f"ros2 launch iponic_bringup estop_it.launch.py {args}")


def default_server(repo: Path) -> str:
    """기본 서버 주소: tools/net/net_ds.sh의 DS_FLEET 값(통신 설정은 그 파일 한 곳). 없으면 빈 글."""
    try:
        text = (repo / "tools/net/net_ds.sh").read_text(encoding="utf-8")
    except OSError:
        return ""
    m = re.search(r"^DS_FLEET=(\S+)", text, re.MULTILINE)
    return m.group(1) if m else ""


def load_settings(path: Path, default_server: str) -> Choice:
    """마지막에 실행한 값. 파일이 없거나 칸이 이상하면 그 칸만 처음 값(목업 · 기본 주소)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict):
        return Choice(server=default_server)

    def mock(key: str) -> bool:
        return data.get(key) != "real"

    server = data.get("server")
    if not isinstance(server, str) or check_server(server)[1]:
        server = default_server   # 모양이 틀린 저장값은 보이지 않는다
    def pode(key: str) -> bool:
        # 옛 저장 파일의 "pode" 한 칸은 새 칸이 없을 때 세 대 모두의 값
        return mock(key) if key in data else mock("pode")

    return Choice(pode("pode1"), pode("pode2"), pode("pode3"), mock("phody"), mock("phony"), server)


def save_settings(path: Path, c: Choice) -> None:
    def kind(mock: bool) -> str:
        return "mock" if mock else "real"

    path.parent.mkdir(parents=True, exist_ok=True)
    data = {**{key: kind(mock) for key, mock in c.mocks().items()}, "server": c.server}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ---- 프로세스 · 상태 ----

@dataclass(frozen=True)
class Proc:
    pid: int
    ppid: int
    argv: tuple[str, ...]


def read_procs(root: Path) -> list[Proc]:
    """root(실제는 /proc) 아래 프로세스. ps는 argv 경계를 잃으므로 cmdline을 직접 읽는다.

    그 사이 사라졌거나 읽지 못하는 프로세스는 건너뛴다. root 자체를 못 읽으면 OSError.
    """
    procs = []
    for d in root.iterdir():
        if not d.name.isdigit():
            continue
        try:
            stat = (d / "stat").read_text(encoding="utf-8", errors="replace")
            raw = (d / "cmdline").read_bytes()
        except OSError:
            continue
        rest = stat[stat.rfind(")") + 1:].split()   # 이름(comm)에 괄호 · 공백이 있을 수 있음
        if len(rest) < 2 or not rest[1].isdigit():
            continue
        argv = tuple(a.decode(errors="replace") for a in raw.split(b"\0")[:-1]) if raw else ()
        procs.append(Proc(int(d.name), int(rest[1]), argv))
    return procs


def is_exe(argv: Sequence[str], exe: str) -> bool:
    """argv가 exe를 실행하는지. 직접 실행이거나 python 인터프리터의 첫 인자일 때만.

    grep · 편집기처럼 이름을 인자로 든 도구는 세지 않는다.
    """
    if not argv:
        return False
    first = Path(argv[0]).name
    if first == exe:
        return True
    return first.startswith("python") and len(argv) > 1 and Path(argv[1]).name == exe


def descendants(roots: Iterable[int], procs: Sequence[Proc]) -> set[int]:
    """roots와 그 자손 PID."""
    children: dict[int, list[int]] = {}
    for p in procs:
        children.setdefault(p.ppid, []).append(p.pid)
    seen: set[int] = set()
    todo = list(roots)
    while todo:
        pid = todo.pop()
        if pid in seen:
            continue
        seen.add(pid)
        todo.extend(children.get(pid, ()))
    return seen


def owner_session(pid: int, procs: Sequence[Proc], pane_sessions: Mapping[int, str]) -> str | None:
    """조상을 따라 올라가 처음 만난 tmux 창 셸의 세션 이름."""
    parent = {p.pid: p.ppid for p in procs}
    seen: set[int] = set()
    while pid not in seen:
        if pid in pane_sessions:
            return pane_sessions[pid]
        seen.add(pid)
        if pid not in parent:
            return None
        pid = parent[pid]
    return None


@dataclass(frozen=True)
class Observation:
    session: bool
    fleet: bool
    estop: bool
    age_s: float | None = None   # 세션이 생긴 지 몇 초. 창을 다시 열어 시작 기한을 모를 때 씀


class Status(Enum):
    OFF = "꺼짐"
    STARTING = "켜는 중"
    ON = "켜짐"
    STOPPING = "끄는 중"
    FAULT = "이상"


def status_from(obs: Observation, start_deadline: float | None, now: float) -> Status:
    """읽은 상태로 정한 상태. STOPPING은 창이 쥐므로 여기서 내지 않는다."""
    if not obs.session:
        return Status.OFF
    if obs.fleet and obs.estop:
        return Status.ON
    if start_deadline is not None and now < start_deadline:
        return Status.STARTING
    if obs.age_s is not None and obs.age_s < START_TIMEOUT_S:
        return Status.STARTING
    return Status.FAULT


def status_on_read_failure(current: Status, failures: int) -> Status:
    """상태 읽기가 failures번 이어 실패했을 때. 녹색인데 실제로는 모르는 채로 두지 않는다."""
    if failures >= READ_FAIL_LIMIT and current in (Status.ON, Status.STARTING):
        return Status.FAULT
    return current


def button_for(status: Status) -> tuple[str, bool]:
    """(버튼 글, 누를 수 있음)."""
    if status is Status.OFF:
        return "실행", True
    if status in (Status.ON, Status.FAULT):
        return "정지", True
    return ("실행" if status is Status.STARTING else "정지"), False


def fault_text(obs: Observation) -> str:
    if not obs.fleet and not obs.estop:
        what = "주행 관제와 비상정지가"
    elif not obs.fleet:
        what = "주행 관제가"
    else:
        what = "비상정지가"
    return (f"{what} 꺼졌습니다. 로그: tmux attach -t {SESSION} · "
            "정지하면 화면 로그가 지워집니다(~/.ros/log는 남음)")


# ---- 망 목록 ----

ALWAYS_NODES: dict[str, str] = {
    "/fleet_manager": "망에 이미 주행 관제가 떠 있습니다(다른 PC일 수 있음). 먼저 그쪽을 끄세요",
    "/estop": "망에 이미 비상정지가 떠 있습니다(다른 PC일 수 있음). 먼저 그쪽을 끄세요",
}
# 목업이 내놓는 액션 이름(sim/fake_robots의 가짜 노드 · contract.yaml). 실물도 같은 이름을 쓴다.
MOCK_ACTIONS: dict[str, tuple[str, ...]] = {
    **{p: tuple(f"/{p}/{a}" for a in ("move_to", "dock", "retreat")) for p in PODES},
    "phody": ("/workcell/fill_basket",),
    "phony": ("/arm_ship/swap_basket",),
}
DEVICE_LABELS = {"pode1": "Pode1", "pode2": "Pode2", "pode3": "Pode3", "phody": "Phody",
                 "phony": "Phony"}
EMPTY_NETWORK = "망에서 아무것도 보이지 않습니다. 디스커버리 서버 주소와 서버가 켜져 있는지 확인하세요"
SEND_GOAL = "/_action/send_goal"


def parse_names(text: str) -> set[str]:
    """ros2 node/service list 출력의 이름. 검사 도구 자신(/_ros2cli…)은 뺀다."""
    names = {line.strip() for line in text.splitlines()}
    return {n for n in names if n.startswith("/") and not n.startswith("/_ros2cli")}


def action_names(services: set[str]) -> set[str]:
    """액션 서버 이름(…/_action/send_goal 서비스의 앞부분)."""
    return {s[:-len(SEND_GOAL)] for s in services if s.endswith(SEND_GOAL)}


def network_verdict(nodes: set[str], services: set[str], c: Choice,
                    estop_expected: bool = False) -> tuple[list[str], list[str]]:
    """(막는 까닭, 알림). 막는 것은 겹침뿐이다(설계 5.3).

    estop_expected가 참이면 비상정지가 이미 떠 있어야 하는 경우(브리지 안에서 띄움)라
    /estop을 거절하지 않는다.
    """
    if not nodes and not services:
        return [], [EMPTY_NETWORK]
    blockers = [text for name, text in ALWAYS_NODES.items()
                if name in nodes and not (estop_expected and name == "/estop")]
    notes = []
    actions = action_names(services)
    for dev, mock in c.mocks().items():
        label = DEVICE_LABELS[dev]
        seen = any(a in actions for a in MOCK_ACTIONS[dev])
        if mock and seen:
            blockers.append(f"망에 이미 {label}가 보입니다. 목업으로 띄우면 이름이 겹칩니다. "
                            "실물로 고르거나 그 장치를 먼저 끄세요")
        elif not mock and not seen:
            notes.append(f"실물 {label}가 아직 망에 보이지 않습니다(켜지면 붙습니다)")
    return blockers, notes


def choice_notes(c: Choice) -> list[str]:
    """고른 값만으로 정해지는 알림(설계 5.6)."""
    return [] if all(c.mocks()[p] for p in PODES) else ["실물 Pode는 로봇 쪽 도킹을 씁니다"]
