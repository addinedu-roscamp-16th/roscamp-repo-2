# 주행 관제 실행 프로그램 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

- **판:** v0.3 (2026-12-18)
- **브랜치:** `feat/fleet-launcher`, worktree `/home/ane/dev_ws/roscamp-fleet-launcher` (설계 v0.5)

**Goal:** 이 PC에서 창 하나로 Pode · Phody · Phony 실물/목업과 디스커버리 서버를 고르고, 주행 관제(비상정지 노드 포함)를 tmux 세션 `iponic-fleet`으로 켜고 끈다.

**Architecture:** 판단은 ROS · tkinter 없는 `fleet_launcher_core.py`(순수 함수)에, 명령 실행(tmux · `/proc` · ss · ros2 CLI)은 실행기를 주입받는 `fleet_launcher_sys.py`에, 화면은 `fleet_launcher.py`(tkinter)에 둔다. 창은 tmux 세션을 만들고 그 셸에 `estop_it.launch.py` 명령을 보낼 뿐이라 창을 닫아도 주행 관제는 돈다. 상태는 2초마다 세션과 두 프로세스(세션 자손)를 읽어 정한다.

**Tech Stack:** 시스템 python3(3.12) + tkinter(Tk 8.6), 표준 라이브러리만. pytest(ROS 없이), tmux, `/proc`, `ss`, ROS 2 Jazzy CLI.

**Spec:** `docs/superpowers/specs/2026-12-18-fleet-launcher-design.md` (v0.5). 구현자는 계획과 설계를 함께 읽는다.

## Global Constraints

- 새 의존 패키지 없음. `fleet_launcher_core.py` · `fleet_launcher_sys.py`는 `rclpy` · `launch` · `tkinter`를 import하지 않는다(CI pytest는 ROS 없이 돎).
- 세션 이름 `iponic-fleet`, 창 이름 `fleet`, tmux 기본 소켓, `tmux new-session -d`. 모든 자식 프로세스 환경에서 `TMUX` · `TMUX_PANE` · `TMUX_SOCKET`을 지워 조회 · 시작 · 정지가 늘 같은 기본 소켓을 쓰게 한다.
- 망 검사와 실행 셸 모두 `FLEET_DS=<서버> FLEET_DOMAIN_ID=6 FLEET_LOCAL=0`을 명시한다(남은 환경 변수로 다른 도메인 · 서버에 붙지 않게).
- 상태를 읽는 명령이 실패하면(오류 출력 · 반환 코드) "비었음"으로 보지 않고 실행을 막는다. tmux 서버가 없는 것만 "세션 없음"이다.
- 띄우는 명령은 `estop_it.launch.py`에 `fake_robots:=` · `fake_arms:=`만 넘긴다. `estop_state_file` · `scenario` · `dock_*` · 포트는 넘기지 않는다.
- `fake_robots`: Pode 목업 → `pode1 pode2 pode3`, 실물 → `none`. `fake_arms`: Phody 목업 → `arm_left arm_right`, Phony 목업 → `arm_ship`, 목업인 것만 이 순서로 이어 붙이고 둘 다 실물이면 `none`.
- 망 목록이 오류 없이 비면 막지 않고 알림만. 시간 초과 · 명령 오류만 멈춘다.
- 비상정지 포트 8100 고정. 망 검사 시간 제한 15초, 켜짐 판정 30초, 상태 읽기 2초.
- 서버 주소는 `IPv4:포트` 하나(포트 1 ~ 65535). 빈 칸 · 쉼표 목록은 거절.
- 작업 공간: 환경 변수 `IPONIC_WS`가 있으면 그것, 없으면 `~/iponic_ws`. `install/setup.bash`가 없으면 멈춤.
- 설정 파일 `~/.config/iponic/fleet_launcher.json`, 처음 값은 모두 목업 · 서버는 기본 주소(`tools/net/net_ds.sh`의 `DS_FLEET=` 줄 값, 지금 `192.168.0.252:11811`). 주소를 코드에 적지 않는다.
- 상태 글과 색: 꺼짐(회색) · 켜는 중(노랑) · 켜짐(녹색) · 끄는 중(노랑) · 이상(빨강). 버튼: 꺼짐 "실행", 켜짐 · 이상 "정지", 켜는 중 · 끄는 중은 누를 수 없음.
- 화면 글에 내부 이름 · 코드 값(`fleet`, `estop_it`, `fake_robots` 등)을 쓰지 않는다. tmux 세션 이름과 `tmux attach` 명령은 사람이 쳐야 하므로 쓴다.
- 남이 띄운 세션 · 프로세스는 끄지 않는다. 정지는 `tools/run/stop_1cha.sh iponic-fleet`만.
- 시험 중 이 PC의 실가동(tmux `iponic-ds` · `iponic-real` · `iponic-fake` · `iponic-log`, DB 컨테이너)을 끄거나 건드리지 않는다. 실제로 켜고 끄는 확인은 사용자와 함께 한다(Task 5 Step 7).
- ruff `E` · `F` · `I` · `B`로 검사한다(`E501` 줄 길이는 저장소 `ruff.toml`에서 끔).

## Review Focus

1. 서버 칸에 앞뒤 공백 · 줄바꿈이 붙은 값(`" 192.168.0.168:11811\n"`)은 다듬어 받고, 호스트 이름(`localhost:11811`) · 범위 밖 숫자(`256.1.1.1:11811`, `…:0`, `…:70000`)는 거절한다 — Task 1 `test_check_server_*`.
2. 설정 파일이 깨졌거나(JSON 아님) 키가 빠졌거나 값이 이상해도 창이 뜨고 처음 값을 쓴다 — Task 1 `test_load_settings_*`.
3. `grep fleet_manager_node`나 편집기로 연 같은 이름 파일은 "돌고 있는 주행 관제"로 세지 않고, 작업 공간 경로에 공백이 있어도 노드를 찾는다(`/proc/<pid>/cmdline`의 argv) — Task 2 `test_is_exe_*` · `test_read_procs`.
4. 서버 주소가 틀려 노드 목록이 오류 없이 빈 값으로 오면 막지 않되 서버 주소를 확인하라는 알림을 보인다(설계 5.3, 8장 7) — Task 3 `test_network_empty_notes`.
5. `ss`가 반환 코드 0이면서 오류만 내거나(netlink 권한) tmux 소켓 접근이 막히면 실행을 막고, tmux 서버가 아예 없을 때만 세션 없음으로 본다 — Task 4 `test_local_blockers_ss_error_blocks` · `test_pane_sessions_*`.

---

## 파일

| 파일 | 맡는 일 |
|---|---|
| `tools/run/fleet_launcher_core.py` (새) | 상수, 고른 값(`Choice`), 인자 · 셸 명령 만들기, 입력 검사, 설정 읽기 · 쓰기, 프로세스 · 상태 판정, 망 목록 판정, 화면 알림 글 |
| `tools/run/fleet_launcher_sys.py` (새) | 실행기 주입 `Probe`(tmux · `/proc` · ss · ros2 CLI · stop_1cha.sh 호출), `observe` · `prechecks` |
| `tools/run/fleet_launcher.py` (새) | tkinter 창, 작업 스레드, 2초 상태 읽기 |
| `tools/run/test/test_fleet_launcher_core.py` (새) | core 시험 |
| `tools/run/test/test_fleet_launcher_sys.py` (새) | sys 시험(가짜 실행기 · 가짜 Probe) |
| `.github/workflows/ci.yml` | pytest 작업에 단계 하나 |
| `docs/CI_안내.md` | 4-2 명령 줄 하나, 검사 표의 묶음 수 7 → 8 |
| `docs/개발_규칙.md` | 실행 절에 "주행 관제 실행 창" 짧은 절 |

시험 명령(ROS 없이, 저장소 뿌리에서). 이 계획의 모든 "시험 실행"은 이 꼴이다:

```bash
cd /home/ane/dev_ws/roscamp-fleet-launcher
env -i HOME="$HOME" PATH=/usr/bin:/bin PYTHONPATH=tools/run ~/venv/iponic/bin/python -m pytest tools/run/test -q
```

---

### Task 1: core — 고른 값 · 인자 · 셸 명령 · 입력 검사 · 설정

**Files:**
- Create: `tools/run/fleet_launcher_core.py`
- Test: `tools/run/test/test_fleet_launcher_core.py`

**Interfaces:**
- Produces:
  - 상수 `SESSION = "iponic-fleet"`, `WINDOW = "fleet"`, `ESTOP_PORT = 8100`, `NET_TIMEOUT_S = 15`, `START_TIMEOUT_S = 30`, `POLL_S = 2`, `SETTINGS_REL = ".config/iponic/fleet_launcher.json"`(홈 기준).
  - `@dataclass(frozen=True) class Choice: pode_mock: bool = True; phody_mock: bool = True; phony_mock: bool = True; server: str = ""`
  - `launch_args(c: Choice) -> dict[str, str]` — 키 `fake_robots` · `fake_arms`.
  - `check_server(text: str) -> tuple[str | None, str | None]` — (다듬은 값, 오류 글). 둘 중 하나만 None 아님.
  - `resolve_workspace(env: Mapping[str, str], home: Path) -> tuple[Path, str | None]` — (경로, 오류 글).
  - `shell_command(repo: Path, ws: Path, c: Choice) -> str` — tmux 셸에 보낼 한 줄(환경 준비가 실패하면 띄우지 않게 `&&`로 이음). 저장소로 가는 것은 `new-session -c`가 맡는다.
  - `default_server(repo: Path) -> str` — `repo/tools/net/net_ds.sh`에서 `^DS_FLEET=(\S+)` 줄 값(뒤 주석 제외). 파일 · 줄이 없으면 `""`.
  - `load_settings(path: Path, default_server: str) -> Choice` — 파일이 없거나 JSON이 아니거나 서버 칸이 문자열이 아니면 서버는 `default_server`(문자열이면 모양이 틀려도 그대로, 검사는 [실행] 때). `save_settings(path: Path, c: Choice) -> None`.

- [ ] **Step 1: 실패하는 시험을 쓴다**

시험 파일의 import는 파일 맨 위 한 묶음에 한 줄 한 문장으로 둔다. Task 2 · 3은 새 이름을 이 묶음의 `from fleet_launcher_core import (...)`에 더한다. import 순서 · 빈 줄은 `ruff check --fix --select I`로 맞춘다(저장소 설정에서 `fleet_launcher_core`를 어느 묶음으로 보는지에 따름).

```python
import itertools
from pathlib import Path

import pytest

from fleet_launcher_core import (Choice, check_server, default_server, launch_args,
                                 load_settings, resolve_workspace, save_settings, shell_command)

@pytest.mark.parametrize("pode,phody,phony", list(itertools.product([True, False], repeat=3)))
def test_launch_args_eight_combos(pode, phody, phony):
    a = launch_args(Choice(pode, phody, phony, "1.2.3.4:11811"))
    assert a["fake_robots"] == ("pode1 pode2 pode3" if pode else "none")
    arms = (["arm_left", "arm_right"] if phody else []) + (["arm_ship"] if phony else [])
    assert a["fake_arms"] == (" ".join(arms) or "none")
    assert set(a) == {"fake_robots", "fake_arms"}

def test_check_server_ok_and_trimmed():
    assert check_server(" 192.168.0.168:11811\n") == ("192.168.0.168:11811", None)
    assert check_server("10.0.0.1:1")[1] is None and check_server("10.0.0.1:65535")[1] is None

@pytest.mark.parametrize("bad", ["", "   ", "localhost:11811", "256.1.1.1:11811", "1.2.3:11811",
                                 "1.2.3.4", "1.2.3.4:0", "1.2.3.4:70000", "1.2.3.4:x",
                                 "1.2.3.4:11811,1.2.3.5:11811", "1.2.3.4:11811;1.2.3.5:11811"])
def test_check_server_rejects(bad):
    value, err = check_server(bad)
    assert value is None and err

def test_check_server_messages():
    assert "넣으세요" in check_server("")[1]
    assert "하나만" in check_server("1.2.3.4:1,1.2.3.5:1")[1]
    assert "IP:포트" in check_server("localhost:11811")[1]

def test_resolve_workspace(tmp_path):
    (tmp_path / "ws/install").mkdir(parents=True)
    (tmp_path / "ws/install/setup.bash").write_text("")
    assert resolve_workspace({"IPONIC_WS": str(tmp_path / "ws")}, tmp_path) == (tmp_path / "ws", None)
    path, err = resolve_workspace({}, tmp_path)          # 없으면 ~/iponic_ws
    assert path == tmp_path / "iponic_ws" and "빌드되지 않았습니다" in err and str(path) in err

def test_shell_command():
    cmd = shell_command(Path("/r"), Path("/w"), Choice(True, False, True, "1.2.3.4:11811"))
    assert cmd == ("export IPONIC_REPO=/r IPONIC_WS=/w FLEET_DS=1.2.3.4:11811 FLEET_DOMAIN_ID=6 "
                   "FLEET_LOCAL=0 && source tools/run/pane_env.sh ros real && ros2 launch "
                   "iponic_bringup estop_it.launch.py 'fake_robots:=pode1 pode2 pode3' "
                   "fake_arms:=arm_ship")

def test_shell_command_quotes_paths():
    cmd = shell_command(Path("/a b/r"), Path("/c d/w"), Choice(server="1.2.3.4:11811"))
    assert "IPONIC_REPO='/a b/r'" in cmd and "IPONIC_WS='/c d/w'" in cmd

def test_settings_round_trip(tmp_path):
    p = tmp_path / "x/fleet_launcher.json"
    c = Choice(False, True, False, "1.2.3.4:11811")
    save_settings(p, c)
    assert load_settings(p, "9.9.9.9:11811") == c

def test_default_server(tmp_path):
    (tmp_path / "tools/net").mkdir(parents=True)
    (tmp_path / "tools/net/net_ds.sh").write_text("# x\nDS_FLEET=10.0.0.9:11811   # 0번\nDS_CENTRAL=\n")
    assert default_server(tmp_path) == "10.0.0.9:11811"
    assert default_server(tmp_path / "none") == ""

def test_default_server_real_file_is_valid():
    repo = Path(__file__).resolve().parents[3]
    assert check_server(default_server(repo))[1] is None

@pytest.mark.parametrize("text", [None, "not json", "[]", '{"pode": "real"}',
                                  '{"pode": 3, "phody": "x", "phony": null, "server": 5}'])
def test_load_settings_falls_back(tmp_path, text):
    p = tmp_path / "s.json"
    if text is not None:
        p.write_text(text)
    c = load_settings(p, "9.9.9.9:11811")
    assert isinstance(c, Choice) and isinstance(c.server, str)
    if text in (None, "not json", "[]", '{"pode": 3, "phody": "x", "phony": null, "server": 5}'):
        assert c == Choice(server="9.9.9.9:11811")
```

설정 파일 꼴: `{"pode": "mock"|"real", "phody": …, "phony": …, "server": "…"}`. 키 하나가 빠지거나 값이 이상하면 그 칸만 처음 값(목업 · 기본 주소 `default_server`)을 쓴다. 서버 칸은 저장한 글(문자열)을 그대로 돌려준다(검사는 [실행] 때).

- [ ] **Step 2: 시험이 실패하는지 본다** — 시험 명령. Expected: `ModuleNotFoundError: fleet_launcher_core`.

- [ ] **Step 3: `fleet_launcher_core.py`에 위 Interfaces를 만든다**

오류 글은 이대로 쓴다.
- 빈 칸: `디스커버리 서버 주소를 넣으세요(IP:포트)`
- 쉼표 · 세미콜론: `디스커버리 서버 주소는 하나만 넣습니다`
- 그 밖: `디스커버리 서버 주소는 IP:포트 모양이어야 합니다`
- 작업 공간: `주행 관제가 빌드되지 않았습니다({경로}에 install/setup.bash 없음)`

IPv4는 `ipaddress.IPv4Address`로 검사하고 네 칸 점 표기만 받는다. 셸 인용은 값 · `이름:=값` 인자마다 `shlex.quote`. `save_settings`는 부모 폴더를 만들고 UTF-8 JSON으로 쓴다.

- [ ] **Step 4: 시험 통과 확인** — 시험 명령. Expected: 모두 PASS. ruff: `~/.local/bin/uvx "ruff==0.17.6" check tools/run` → `All checks passed!`

- [ ] **Step 5: 커밋**

```bash
git add tools/run/fleet_launcher_core.py tools/run/test/test_fleet_launcher_core.py
git commit -m "feat(tools): 주행 관제 실행 창 판단 — 인자 · 서버 주소 · 설정"
```

---

### Task 2: core — 프로세스 · 상태 판정과 알림 글

**Files:**
- Modify: `tools/run/fleet_launcher_core.py`
- Test: `tools/run/test/test_fleet_launcher_core.py`

**Interfaces:**
- Consumes: Task 1 상수.
- Produces:
  - `@dataclass(frozen=True) class Proc: pid: int; ppid: int; argv: tuple[str, ...]`
  - `read_procs(root: Path) -> list[Proc]` — `root`(실제는 `/proc`) 아래 숫자 폴더마다 `stat`의 부모 PID(마지막 `)` 뒤 둘째 칸)와 `cmdline`(NUL로 나눈 argv, 끝 빈 칸 제외). 그 사이 사라졌거나 읽지 못하는 폴더는 건너뜀. `root` 자체를 읽지 못하면 `OSError`를 그대로 낸다. `ps`는 argv 경계를 잃으므로 쓰지 않는다.
  - `is_exe(argv: Sequence[str], exe: str) -> bool`
  - `descendants(roots: Iterable[int], procs: Sequence[Proc]) -> set[int]` — 뿌리 포함.
  - `owner_session(pid: int, procs: Sequence[Proc], pane_sessions: Mapping[int, str]) -> str | None` — 조상을 따라 올라가 처음 만난 tmux 창 셸의 세션 이름.
  - `@dataclass(frozen=True) class Observation: session: bool; fleet: bool; estop: bool`
  - `class Status(Enum): OFF = "꺼짐"; STARTING = "켜는 중"; ON = "켜짐"; STOPPING = "끄는 중"; FAULT = "이상"`
  - `status_from(obs: Observation, start_deadline: float | None, now: float) -> Status` — OFF · STARTING · ON · FAULT만 낸다(STOPPING은 창이 쥠).
  - `button_for(status: Status) -> tuple[str, bool]` — (글, 누를 수 있음).
  - `fault_text(obs: Observation) -> str`

- [ ] **Step 1: 실패하는 시험을 쓴다**

(아래 import 줄은 파일 위 묶음에 합친다.)

```python
from fleet_launcher_core import (Proc, read_procs, is_exe, descendants, owner_session,
                                 Observation, Status, status_from, button_for, fault_text)

FM = "/a b/ws/install/fleet_manager/lib/fleet_manager/fleet_manager_node"   # 공백 든 경로
TREE = [
    (1, 0, ["/sbin/init"]),
    (100, 1, ["tmux", "new-session", "-d"]),
    (200, 100, ["bash"]),
    (300, 200, ["/usr/bin/python3", "/opt/ros/jazzy/bin/ros2", "launch", "iponic_bringup",
                "estop_it.launch.py"]),
    (400, 300, ["/usr/bin/python3", FM, "--ros-args", "-r", "__node:=fleet_manager"]),
    (500, 300, ["/a b/ws/install/estop/lib/estop/estop_node", "--ros-args"]),
    (600, 200, ["grep", "fleet_manager_node"]),
]

def make_proc(root, pid, ppid, argv, comm="x"):
    d = root / str(pid)
    d.mkdir(parents=True)
    (d / "stat").write_text(f"{pid} ({comm}) S {ppid} 1 1 0 -1\n")
    (d / "cmdline").write_bytes(b"".join(a.encode() + b"\0" for a in argv))

def procs_of(tree):
    return [Proc(pid, ppid, tuple(argv)) for pid, ppid, argv in tree]

def test_read_procs(tmp_path):
    for pid, ppid, argv in TREE:
        make_proc(tmp_path, pid, ppid, argv)
    make_proc(tmp_path, 700, 2, [], comm="kworker/0:1 (x) y")   # 커널 스레드, 이름에 괄호 · 공백
    (tmp_path / "self").mkdir()                                  # 숫자 아닌 이름
    (tmp_path / "800").mkdir()                                   # stat 없음(사라진 프로세스)
    procs = {p.pid: p for p in read_procs(tmp_path)}
    assert set(procs) == {1, 100, 200, 300, 400, 500, 600, 700}
    assert procs[400].ppid == 300 and procs[400].argv[1] == FM
    assert procs[700] == Proc(700, 2, ())

def test_is_exe_interpreter_or_direct():
    assert is_exe(("/usr/bin/python3", FM, "--ros-args"), "fleet_manager_node")
    assert is_exe(("/x/lib/estop/estop_node", "--ros-args"), "estop_node")
    assert is_exe(("python3.12", "/x/estop_node"), "estop_node")

def test_is_exe_not_tools_mentioning_name():
    assert not is_exe(("grep", "fleet_manager_node"), "fleet_manager_node")
    assert not is_exe(("vim", FM), "fleet_manager_node")
    assert not is_exe(("/usr/bin/python3", "-m", "pytest", "fleet_manager_node"), "fleet_manager_node")
    assert not is_exe((FM + "_old",), "fleet_manager_node")
    assert not is_exe((), "fleet_manager_node")

def test_descendants_and_owner():
    procs = procs_of(TREE)
    assert descendants([200], procs) == {200, 300, 400, 500, 600}
    assert owner_session(400, procs, {200: "iponic-fleet"}) == "iponic-fleet"
    assert owner_session(400, procs, {}) is None

def test_descendants_survives_cycle():
    assert descendants([1], [Proc(1, 2, ("a",)), Proc(2, 1, ("b",))]) == {1, 2}

@pytest.mark.parametrize("obs,deadline,now,want", [
    (Observation(False, False, False), None, 0, Status.OFF),
    (Observation(False, True, True), 10, 0, Status.OFF),      # 세션 없으면 꺼짐
    (Observation(True, True, True), None, 0, Status.ON),
    (Observation(True, True, True), 10, 0, Status.ON),
    (Observation(True, False, True), 10, 5, Status.STARTING),
    (Observation(True, True, False), 10, 10, Status.FAULT),   # 기한이 되면 이상
    (Observation(True, False, False), None, 0, Status.FAULT),
])
def test_status_from(obs, deadline, now, want):
    assert status_from(obs, deadline, now) is want

def test_button_for():
    assert button_for(Status.OFF) == ("실행", True)
    assert button_for(Status.ON) == ("정지", True)
    assert button_for(Status.FAULT) == ("정지", True)
    assert button_for(Status.STARTING)[1] is False and button_for(Status.STOPPING)[1] is False

def test_fault_text():
    t = fault_text(Observation(True, False, True))
    assert t.startswith("주행 관제가 꺼졌습니다") and "tmux attach -t iponic-fleet" in t
    assert "정지하면 화면 로그가 지워집니다" in t and "~/.ros/log" in t
    assert fault_text(Observation(True, True, False)).startswith("비상정지가 꺼졌습니다")
    assert fault_text(Observation(True, False, False)).startswith("주행 관제와 비상정지가 꺼졌습니다")
    for t in (fault_text(Observation(True, a, b)) for a, b in [(False, True), (True, False)]):
        assert "fleet_manager" not in t and "estop" not in t   # 세션 이름 iponic-fleet은 쳐야 하므로 둠
```

- [ ] **Step 2: 시험이 실패하는지 본다** — Expected: `ImportError` (Proc 등 없음).

- [ ] **Step 3: Interfaces를 만든다**

`is_exe` 규칙: argv 첫 칸의 basename이 `exe`이거나, 첫 칸의 basename이 `python`으로 시작하고 둘째 칸의 basename이 `exe`일 때만 참. `fault_text` 꼴: `{무엇이} 꺼졌습니다. 로그: tmux attach -t iponic-fleet · 정지하면 화면 로그가 지워집니다(~/.ros/log는 남음)`. 무엇이 = `주행 관제가` / `비상정지가` / `주행 관제와 비상정지가`. `descendants`는 방문 표시로 순환을 막는다.

- [ ] **Step 4: 시험 통과 · ruff 확인** — Task 1과 같은 명령. Expected: 모두 PASS, ruff 통과.

- [ ] **Step 5: 커밋**

```bash
git add tools/run/fleet_launcher_core.py tools/run/test/test_fleet_launcher_core.py
git commit -m "feat(tools): 주행 관제 실행 창 판단 — 프로세스 · 상태"
```

---

### Task 3: core — 망 목록 판정

**Files:**
- Modify: `tools/run/fleet_launcher_core.py`
- Test: `tools/run/test/test_fleet_launcher_core.py`

**Interfaces:**
- Consumes: `Choice`.
- Produces:
  - `ALWAYS_NODES: dict[str, str]` — `{"/fleet_manager": …, "/estop": …}` 노드 이름 → 알림 글.
  - `MOCK_ACTIONS: dict[str, tuple[str, ...]]` — `"pode"`: `/pode{1,2,3}/{move_to,dock,retreat}` 아홉, `"phody"`: `("/workcell/fill_basket",)`, `"phony"`: `("/arm_ship/swap_basket",)` (`sim/fake_robots`의 `fake_pode_node` · `fake_workcell_node` · `fake_arm_node`와 contract `move_to` · `dock` · `retreat` · `fill_basket` · `swap_basket` 이름).
  - `parse_names(text: str) -> set[str]` — 한 줄에 이름 하나(앞뒤 공백 뺌), `/`로 시작하는 줄만. 검사 도구 자신의 이름(`/_ros2cli`로 시작)은 뺀다.
  - `action_names(services: set[str]) -> set[str]` — `…/_action/send_goal`에서 앞부분.
  - `network_verdict(nodes: set[str], services: set[str], c: Choice) -> tuple[list[str], list[str]]` — (막는 까닭, 알림).
  - `choice_notes(c: Choice) -> list[str]` — 고른 값만으로 정해지는 알림. 창이 고를 때마다 바로 보인다(설계 5.6).

- [ ] **Step 1: 실패하는 시험을 쓴다**

(아래 import 줄은 파일 위 묶음에 합친다.)

```python
from fleet_launcher_core import (Choice, ALWAYS_NODES, MOCK_ACTIONS, parse_names, action_names,
                                 network_verdict, choice_notes)

ALL_MOCK = Choice(True, True, True, "1.2.3.4:11811")
ALL_REAL = Choice(False, False, False, "1.2.3.4:11811")
BRIDGE = {"/service_bridge"}

def svc(*actions):
    return {f"{a}/_action/send_goal" for a in actions} | {"/x/get_parameters"}

def test_parse_and_actions():
    assert parse_names("/a\n\n  /b \nWARNING x\n/_ros2cli_123/get_parameters\n") == {"/a", "/b"}
    assert action_names(svc("/pode1/move_to")) == {"/pode1/move_to"}

def test_network_clean_all_mock():
    assert network_verdict(BRIDGE, svc(), ALL_MOCK) == ([], [])

def test_network_empty_notes():
    blockers, notes = network_verdict(set(), set(), ALL_MOCK)
    assert blockers == [] and len(notes) == 1 and "아무것도 보이지 않습니다" in notes[0]

def test_network_services_only_still_blocks():          # 노드 목록이 비어도 서비스 증거로 막음
    blockers, notes = network_verdict(set(), svc("/pode3/dock"), ALL_MOCK)
    assert len(blockers) == 1 and "Pode" in blockers[0]
    assert not any("아무것도 보이지 않습니다" in n for n in notes)

@pytest.mark.parametrize("node", ["/fleet_manager", "/estop"])
def test_network_always_blocks_even_all_real(node):
    blockers, _ = network_verdict(BRIDGE | {node}, svc(), ALL_REAL)
    assert blockers == [ALWAYS_NODES[node]]

@pytest.mark.parametrize("dev,action,label", [("pode", "/pode2/move_to", "Pode"),
                                              ("phody", "/workcell/fill_basket", "Phody"),
                                              ("phony", "/arm_ship/swap_basket", "Phony")])
def test_network_mock_name_taken(dev, action, label):
    blockers, _ = network_verdict(BRIDGE, svc(action), ALL_MOCK)
    assert len(blockers) == 1 and label in blockers[0] and "목업" in blockers[0]
    blockers, _ = network_verdict(BRIDGE, svc(action), ALL_REAL)   # 실물로 고르면 정상
    assert blockers == []

def test_network_real_notes():
    _, notes = network_verdict(BRIDGE, svc(), ALL_REAL)
    assert any("실물 Pode가 아직 망에 보이지 않습니다" in n for n in notes)
    assert not any("로봇 쪽 도킹" in n for n in notes)      # 고를 때 choice_notes로
    _, notes = network_verdict(BRIDGE, svc(*MOCK_ACTIONS["pode"]), ALL_REAL)
    assert not any("실물 Pode가 아직" in n for n in notes)

def test_choice_notes_docking():
    assert choice_notes(ALL_REAL) == ["실물 Pode는 로봇 쪽 도킹을 씁니다"]
    assert choice_notes(ALL_MOCK) == []

def test_network_texts_have_no_internal_names():
    blockers, notes = network_verdict(BRIDGE | set(ALWAYS_NODES),
                                      svc(*sum(MOCK_ACTIONS.values(), ())), ALL_MOCK)
    for t in blockers + notes:
        assert "fleet" not in t and "estop" not in t and "_action" not in t
```

- [ ] **Step 2: 시험이 실패하는지 본다** — Expected: `ImportError`.

- [ ] **Step 3: Interfaces를 만든다**

글은 이대로 쓴다.
- `/fleet_manager`: `망에 이미 주행 관제가 떠 있습니다(다른 PC일 수 있음). 먼저 그쪽을 끄세요`
- `/estop`: `망에 이미 비상정지가 떠 있습니다(다른 PC일 수 있음). 먼저 그쪽을 끄세요`
- 노드 · 서비스 목록이 둘 다 빔(알림, 막지 않음): `망에서 아무것도 보이지 않습니다. 디스커버리 서버 주소와 서버가 켜져 있는지 확인하세요` (이 알림 하나만). 하나라도 있으면 노드 · 서비스 양쪽으로 모든 판정을 한다.
- 목업 이름 겹침: `망에 이미 {장치}가 보입니다. 목업으로 띄우면 이름이 겹칩니다. 실물로 고르거나 그 장치를 먼저 끄세요` (장치 = `Pode` · `Phody` · `Phony`)
- 실물인데 안 보임(알림, 막지 않음): `실물 {장치}가 아직 망에 보이지 않습니다(켜지면 붙습니다)` — 그 장치의 `MOCK_ACTIONS` 이름이 하나도 없을 때.
- `choice_notes`: Pode 실물이면 `실물 Pode는 로봇 쪽 도킹을 씁니다` 하나, 아니면 빈 목록.

- [ ] **Step 4: 시험 통과 · ruff 확인** — Expected: 모두 PASS.

- [ ] **Step 5: 커밋**

```bash
git add tools/run/fleet_launcher_core.py tools/run/test/test_fleet_launcher_core.py
git commit -m "feat(tools): 주행 관제 실행 창 판단 — 망 목록"
```

---

### Task 4: sys — 명령 실행 · 상태 읽기 · 실행 전 검사

**Files:**
- Create: `tools/run/fleet_launcher_sys.py`
- Test: `tools/run/test/test_fleet_launcher_sys.py`

**Interfaces:**
- Consumes: core 전부(Task 1 ~ 3).
- Produces:
  - `Runner = Callable[[list[str], float], subprocess.CompletedProcess[str]]` — 시간이 넘으면 `subprocess.TimeoutExpired`를 낸다.
  - `child_env() -> dict[str, str]` — `os.environ`에서 `TMUX` · `TMUX_PANE` · `TMUX_SOCKET`을 뺀 것.
  - `default_runner(cmd: list[str], timeout: float) -> subprocess.CompletedProcess[str]` — `Popen(cmd, stdout/stderr=PIPE, text=True, env=child_env(), start_new_session=True)` 후 `communicate(timeout)`. 시간이 넘으면 프로세스 그룹에 `SIGTERM`, 2초 안에 안 끝나면 `SIGKILL`, 회수한 뒤 `TimeoutExpired`를 다시 낸다(검사 셸 아래 ros2 CLI까지 정리).
  - `class CheckError(Exception)` — 상태를 읽는 명령이 실패함(글은 무엇을 못 읽었는지).
  - `class Probe(repo: Path, run: Runner = default_runner, proc_root: Path = Path("/proc"))` 메서드:
    - `session_exists() -> bool` — `["tmux", "has-session", "-t", "=iponic-fleet"]`. 반환 코드 0 → 참. 0이 아니고 오류 글에 `can't find session` · `no server running` · `No such file or directory`가 있으면 거짓, 그 밖은 `CheckError`.
    - `pane_sessions() -> dict[int, str]` — `["tmux", "list-panes", "-a", "-F", "#{pane_pid} #{session_name}"]`. 서버 없음(위 두 글)이면 `{}`, 그 밖 실패는 `CheckError`.
    - `session_panes() -> list[int]` — `["tmux", "list-panes", "-s", "-t", "=iponic-fleet", "-F", "#{pane_pid}"]`, 실패하면 `CheckError`.
    - `procs() -> list[Proc]` — `read_procs(proc_root)`, `OSError`는 `CheckError`로.
    - `port_busy(port: int) -> bool` — `["ss", "-ltnH", f"sport = :{port}"]`. 반환 코드가 0이 아니거나 오류 글이 있으면 `CheckError`, 아니면 빈 줄 아닌 줄이 있을 때 참.
    - `network(ws: Path, server: str) -> tuple[set[str], set[str]] | None` — `["bash", "-c", script]` 하나, 시간 제한 `NET_TIMEOUT_S`. 시간 초과 · 반환 코드 0 아님 · 구분 줄 없음이면 None.
    - `start(command: str) -> None` — `["tmux", "new-session", "-d", "-P", "-F", "#{pane_id}", "-s", SESSION, "-n", WINDOW, "-c", str(repo), "bash"]`로 만들고 받은 창 ID(`%n`)에 `["tmux", "send-keys", "-t", <창 ID>, "-l", command]`, `["tmux", "send-keys", "-t", <창 ID>, "Enter"]`. 실패하면 `RuntimeError`(오류 글 포함).
    - `stop() -> None` — `[str(repo / "tools/run/stop_1cha.sh"), SESSION]`, 시간 제한 60초.
  - `observe(p: Probe) -> Observation` — 세션이 있으면 `session_panes()`의 자손 중 `fleet_manager_node` · `estop_node`가 있는지. `CheckError`는 그대로 낸다.
  - `local_blockers(p: Probe) -> list[str]`
  - `prechecks(p: Probe, c: Choice, ws: Path) -> tuple[list[str], list[str]]` — (막는 까닭, 알림). 로컬 검사 → 망 검사 → 로컬 검사 한 번 더(15초 사이에 다른 주행 관제가 뜬 경우). 로컬에 걸리면 그 자리에서 멈춘다.

`network` 스크립트(값은 `shlex.quote`, 저장소에서 돎):

```bash
cd <repo> && export IPONIC_REPO=<repo> IPONIC_WS=<ws> FLEET_DS=<server> FLEET_DOMAIN_ID=6 FLEET_LOCAL=0 &&
source tools/run/pane_env.sh super real >/dev/null &&
ros2 node list --no-daemon --spin-time 4 && echo ---SERVICES--- &&
ros2 service list --no-daemon --spin-time 4 --include-hidden-services
```

`--include-hidden-services`가 없으면 `…/_action/send_goal`이 빠져 목업 이름 겹침을 못 본다(Jazzy에서 확인).

- [ ] **Step 1: 실패하는 시험을 쓴다**

가짜 실행기는 명령의 가장 긴 앞부분이 맞는 답을 고르고 받은 명령을 적어 둔다. 가짜 `/proc`는 Task 2 시험의 `make_proc`과 같은 꼴(이 파일에 같은 도우미를 둔다).

```python
import os
import subprocess
import time
from pathlib import Path

import pytest

from fleet_launcher_core import SESSION, Choice, Observation
from fleet_launcher_sys import (CheckError, Probe, default_runner, local_blockers, observe,
                                prechecks)

NO_SESSION = (1, "", "can't find session: =iponic-fleet")
NO_SERVER = (1, "", "no server running on /tmp/tmux-1000/default")
FM = "/w/install/fleet_manager/lib/fleet_manager/fleet_manager_node"
TREE = [(200, 100, ["bash"]),
        (300, 200, ["/usr/bin/python3", "/opt/ros/jazzy/bin/ros2", "launch", "x"]),
        (400, 300, ["/usr/bin/python3", FM]),
        (500, 300, ["/w/install/estop/lib/estop/estop_node"]),
        (900, 800, ["bash"]),
        (910, 900, ["/usr/bin/python3", FM])]

def make_proc(root, pid, ppid, argv):
    d = root / str(pid)
    d.mkdir(parents=True)
    (d / "stat").write_text(f"{pid} (x) S {ppid} 1 1 0 -1\n")
    (d / "cmdline").write_bytes(b"".join(a.encode() + b"\0" for a in argv))

class FakeRun:
    def __init__(self, answers):           # {명령 앞부분 튜플: (rc, stdout, stderr) 또는 예외}
        self.answers, self.calls = answers, []

    def __call__(self, cmd, timeout):
        self.calls.append((cmd, timeout))
        keys = [k for k in self.answers if tuple(cmd[:len(k)]) == k]
        a = self.answers[max(keys, key=len)] if keys else (0, "", "")
        if isinstance(a, BaseException):
            raise a
        return subprocess.CompletedProcess(cmd, a[0], a[1], a[2])

def probe(tmp_path, overrides=None, tree=TREE):
    root = tmp_path / "proc"
    root.mkdir()
    for pid, ppid, argv in tree:
        make_proc(root, pid, ppid, argv)
    run = FakeRun({("tmux", "has-session"): (0, "", ""),
                   ("tmux", "list-panes", "-a"): (0, "200 iponic-fleet\n900 iponic-fake\n", ""),
                   ("tmux", "list-panes", "-s"): (0, "200\n", ""),
                   ("bash", "-c"): (0, "/service_bridge\n---SERVICES---\n", ""),
                   **(overrides or {})})
    return Probe(Path("/r"), run, proc_root=root), run

def test_observe_on(tmp_path):
    assert observe(probe(tmp_path)[0]) == Observation(True, True, True)

def test_observe_only_session_descendants(tmp_path):    # 다른 세션(900)의 관제는 세지 않음
    p, _ = probe(tmp_path, {("tmux", "list-panes", "-s"): (0, "900\n", "")})
    assert observe(p) == Observation(True, True, False)

def test_observe_no_session(tmp_path):
    p, run = probe(tmp_path, {("tmux", "has-session"): NO_SESSION})
    assert observe(p) == Observation(False, False, False)
    assert not any(c[0][:3] == ["tmux", "list-panes", "-s"] for c in run.calls)

def test_session_exists_socket_error_raises(tmp_path):
    p, _ = probe(tmp_path, {("tmux", "has-session"): (1, "", "error connecting to /tmp/tmux-1000/default (Permission denied)")})
    with pytest.raises(CheckError):
        p.session_exists()

def test_pane_sessions_no_server(tmp_path):
    p, _ = probe(tmp_path, {("tmux", "list-panes", "-a"): NO_SERVER})
    assert p.pane_sessions() == {}

def test_pane_sessions_other_error_raises(tmp_path):
    p, _ = probe(tmp_path, {("tmux", "list-panes", "-a"): (1, "", "unknown format")})
    with pytest.raises(CheckError):
        p.pane_sessions()

def test_local_blockers_names_other_session(tmp_path):
    p, _ = probe(tmp_path, {("tmux", "has-session"): NO_SESSION,
                            ("tmux", "list-panes", "-a"): (0, "900 iponic-fake\n", "")})
    b = local_blockers(p)
    assert any("iponic-fake" in x and "주행 관제" in x for x in b)
    assert any("프로세스 400" in x for x in b)              # 세션 밖(200은 창이 아님)

def test_local_blockers_port(tmp_path):
    p, _ = probe(tmp_path, {("tmux", "has-session"): NO_SESSION,
                            ("ss", "-ltnH"): (0, "LISTEN 0 5 0.0.0.0:8100 0.0.0.0:*\n", "")}, tree=[])
    assert local_blockers(p) == ["비상정지 포트 8100을 다른 프로그램이 쓰고 있습니다"]

def test_local_blockers_ss_error_blocks(tmp_path):
    p, _ = probe(tmp_path, {("tmux", "has-session"): NO_SESSION,
                            ("ss", "-ltnH"): (0, "", "Cannot open netlink socket: Permission denied")}, tree=[])
    b = local_blockers(p)
    assert len(b) == 1 and "확인하지 못했습니다" in b[0]

def test_prechecks_skips_network_when_local_blocked(tmp_path):
    p, run = probe(tmp_path, {("tmux", "has-session"): NO_SESSION})
    blockers, _ = prechecks(p, Choice(server="1.2.3.4:11811"), Path("/w"))
    assert blockers and not any(c[0][0] == "bash" for c in run.calls)

def test_prechecks_network_timeout_blocks(tmp_path):
    p, run = probe(tmp_path, {("tmux", "has-session"): NO_SESSION,
                              ("bash", "-c"): subprocess.TimeoutExpired("bash", 15)}, tree=[])
    blockers, _ = prechecks(p, Choice(server="1.2.3.4:11811"), Path("/w"))
    assert blockers == ["망의 노드 목록을 15초 안에 읽지 못했습니다. 디스커버리 서버 주소와 망을 확인하세요"]
    cmd, timeout = [c for c in run.calls if c[0][0] == "bash"][0]
    assert timeout == 15
    for part in ("FLEET_DS=1.2.3.4:11811", "FLEET_DOMAIN_ID=6", "FLEET_LOCAL=0", "--no-daemon",
                 "--include-hidden-services"):
        assert part in cmd[2]

def test_prechecks_clean_rechecks_local(tmp_path):
    p, run = probe(tmp_path, {("tmux", "has-session"): NO_SESSION}, tree=[])
    assert prechecks(p, Choice(server="1.2.3.4:11811"), Path("/w")) == ([], [])
    assert sum(c[0][:2] == ["tmux", "has-session"] for c in run.calls) == 2

def test_prechecks_session_exists(tmp_path):
    p, _ = probe(tmp_path)
    blockers, _ = prechecks(p, Choice(server="1.2.3.4:11811"), Path("/w"))
    assert blockers == ["이미 실행 중입니다"]

def test_network_parses_two_lists(tmp_path):
    p, _ = probe(tmp_path, {("bash", "-c"): (0, "/a\n/b\n---SERVICES---\n/p/_action/send_goal\n", "")})
    assert p.network(Path("/w"), "1.2.3.4:11811") == ({"/a", "/b"}, {"/p/_action/send_goal"})

def test_start_targets_new_pane(tmp_path):
    p, run = probe(tmp_path, {("tmux", "new-session"): (0, "%7\n", "")})
    p.start("echo 1")
    cmds = [c[0] for c in run.calls]
    new = cmds[0]
    assert new[:2] == ["tmux", "new-session"] and new[-1] == "bash"
    for part in (["-d"], ["-P"], ["-F", "#{pane_id}"], ["-s", SESSION], ["-n", "fleet"], ["-c", "/r"]):
        assert any(new[i:i + len(part)] == part for i in range(len(new)))
    assert cmds[1:] == [["tmux", "send-keys", "-t", "%7", "-l", "echo 1"],
                        ["tmux", "send-keys", "-t", "%7", "Enter"]]

def test_start_failure_raises(tmp_path):
    p, _ = probe(tmp_path, {("tmux", "new-session"): (1, "", "duplicate session: iponic-fleet")})
    with pytest.raises(RuntimeError, match="duplicate"):
        p.start("echo 1")

def test_stop_calls_stop_script(tmp_path):
    p, run = probe(tmp_path)
    p.stop()
    assert run.calls[-1] == (["/r/tools/run/stop_1cha.sh", SESSION], 60)

def test_default_runner_strips_tmux_env(monkeypatch):
    monkeypatch.setenv("TMUX_SOCKET", "other")
    monkeypatch.setenv("TMUX", "/tmp/tmux-1000/other,1,0")
    r = default_runner(["bash", "-c", 'echo "[${TMUX_SOCKET:-}][${TMUX:-}]"'], 5)
    assert r.returncode == 0 and r.stdout == "[][]\n"

def test_default_runner_timeout_kills_group(tmp_path):
    f = tmp_path / "pid"
    with pytest.raises(subprocess.TimeoutExpired):
        default_runner(["bash", "-c", f"sleep 30 & echo $! > {f}; wait"], 1)
    pid = int(f.read_text())
    for _ in range(20):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    else:
        pytest.fail("검사 셸 아래 자식이 남음")
```

- [ ] **Step 2: 시험이 실패하는지 본다** — Expected: `ModuleNotFoundError: fleet_launcher_sys`.

- [ ] **Step 3: `fleet_launcher_sys.py`에 Interfaces를 만든다**

`local_blockers` 순서와 글(`CheckError`가 나면 그 자리에서 `[f"이 PC의 상태를 확인하지 못했습니다({까닭}). 실행하지 않습니다"]`):
1. 세션 있음 → `["이미 실행 중입니다"]`만 돌려주고 끝(`prechecks`도 그대로 돌려줌).
2. `fleet_manager_node` 프로세스마다: 주인 세션이 있으면 `이 PC에서 주행 관제가 이미 돌고 있습니다(tmux 세션 {세션}). 그 세션을 먼저 끄세요`, 없으면 `이 PC에서 주행 관제가 이미 돌고 있습니다(프로세스 {pid}). 먼저 끄세요`.
3. `estop_node` 프로세스: 같은 꼴로 `비상정지가 이미 돌고 있습니다`.
4. 포트: `비상정지 포트 8100을 다른 프로그램이 쓰고 있습니다`(2 · 3에서 이미 비상정지를 알렸으면 생략).

`prechecks`: 로컬이 깨끗하면 `network`; None이면 `망의 노드 목록을 15초 안에 읽지 못했습니다. 디스커버리 서버 주소와 망을 확인하세요`; 읽었으면 `network_verdict(nodes, services, c)`. 망에 막는 까닭이 없으면 `local_blockers`를 한 번 더 돌려 걸리면 그것을 돌려준다.

- [ ] **Step 4: 시험 통과 · ruff 확인** — Expected: 모두 PASS.

- [ ] **Step 5: 읽기만 하는 실제 확인** (실가동을 건드리지 않음)

```bash
cd /home/ane/dev_ws/roscamp-fleet-launcher
PYTHONPATH=tools/run /usr/bin/python3 -c '
from pathlib import Path; import fleet_launcher_sys as s; import fleet_launcher_core as c
p = s.Probe(Path.cwd())
print(s.observe(p)); print(s.local_blockers(p))
r = p.network(Path.home()/"iponic_ws", "<그날 서버>")
print(None if r is None else (len(r[0]), "/fleet_manager" in r[0], len(c.action_names(r[1]))))'
```

Expected: `Observation(session=False, fleet=False, estop=False)`. `local_blockers`에 `iponic-fake` 세션 이름이 든 주행 관제 알림. `network`는 None이 아니고 `/fleet_manager`가 참(iponic-fake의 관제가 망에 보임), 액션 수가 0보다 큼(숨은 서비스를 읽음). 이 확인은 망을 읽기만 한다. 망이 None이면 `--spin-time`을 늘려 다시 보고(15초 안), 고친 값을 보고서에 적는다. `<그날 서버>`는 그날 쓰는 디스커버리 서버 주소로, 모르면 사용자에게 묻는다(기본 주소 `.252`와 다를 수 있음).

- [ ] **Step 6: 커밋**

```bash
git add tools/run/fleet_launcher_sys.py tools/run/test/test_fleet_launcher_sys.py
git commit -m "feat(tools): 주행 관제 실행 창 — 상태 읽기 · 실행 전 검사 · 켜고 끄기"
```

---

### Task 5: 창 · 안내 · CI

**Files:**
- Create: `tools/run/fleet_launcher.py`
- Modify: `.github/workflows/ci.yml` (pytest 작업, "estop 순수 시험" 단계 뒤)
- Modify: `docs/CI_안내.md` (4-2 검사 명령 블록, 검사 표 `pytest` 줄)
- Modify: `docs/개발_규칙.md` (`## 실행` 절 끝, `## 규칙` 앞)

**Interfaces:**
- Consumes: core · sys 전부.
- Produces: `main() -> None`, 실행 `python3 tools/run/fleet_launcher.py`(저장소 뿌리에서, 다른 곳에서 불러도 저장소 뿌리는 파일 위치로 정함).

- [ ] **Step 1: 창을 만든다** (설계 5.2 그림의 배치)

동작:
- 열 때: 설정을 `load_settings(경로, default_server(저장소 뿌리))`로 읽어 칸을 채우고 곧바로 상태를 한 번 읽는다. 세션이 있으면 고른 칸 · 서버 칸을 잠근다(설정 파일은 실행에 성공했을 때만 쓰므로 지금 도는 값이다).
- 고른 값이 바뀔 때마다(열 때 포함) `choice_notes`를 알림 줄 아래 한 줄로 보인다.
- [실행]: `check_server` · `resolve_workspace` 오류면 알림 줄에 보이고 끝. 아니면 STARTING, 작업 스레드에서 `prechecks` → 막히면 OFF로 되돌리고 까닭을 모두 알림 줄에(여러 줄), 아니면 `start(shell_command(...))`, 성공하면 설정을 저장하고 `start_deadline = now + START_TIMEOUT_S`. `start`가 실패하면 곧바로 상태를 다시 읽고 오류 글을 보인다. 알림(notes)은 실행이 되어도 보인다.
- 2초마다 `observe` → `status_from`. 작업 스레드가 검사 · 시작 · 정지를 하는 동안(바쁨 표시)은 읽은 상태로 버튼 · 상태를 덮지 않는다(망 검사 15초 중 재클릭 막음). ON이 되면 기한을 지운다. FAULT면 `fault_text`. `observe`가 `CheckError`를 내면 상태는 그대로 두고 알림 줄에 `상태를 읽지 못했습니다({까닭})`.
- [정지]: STOPPING, 작업 스레드에서 `stop()`, 끝나면 바로 상태를 읽는다.
- tkinter 호출은 주 스레드에서만. 작업 스레드는 `queue.Queue`로 결과를 넘기고 창은 `after`로 꺼낸다. 주 스레드에서 0.2초 넘게 막는 호출을 하지 않는다(`observe`도 작업 스레드에서).
- 창을 닫아도 세션은 그대로 둔다.
- 색: 꺼짐 회색, 켜는 중 · 끄는 중 노랑, 켜짐 녹색, 이상 빨강. 창 제목 `주행 관제`.

- [ ] **Step 2: 화면 글 검사** — 내부 이름이 화면 글에 없는지:

```bash
grep -nE '"[^"]*(fleet_manager|estop_it|fake_robots|fake_arms|FLEET_DS)[^"]*"' tools/run/fleet_launcher.py
```

Expected: 출력 없음(명령 인자를 만드는 core 호출만 있음).

- [ ] **Step 3: CI 단계를 더한다** — `ci.yml`의 "estop 순수 시험" 단계 다음에:

```yaml
      - name: 주행 관제 실행 창 판단 (tools/run/test)
        if: ${{ !cancelled() && steps.deps.outcome == 'success' }}
        run: PYTHONPATH=tools/run python -m pytest tools/run/test -q
```

`docs/CI_안내.md`:
- 4-2 명령 블록의 estop 줄 다음에 `PYTHONPATH=tools/run python -m pytest tools/run/test -q        # 주행 관제 실행 창 판단`.
- 5장 검사 표 `pytest` 줄의 "7묶음"을 "8묶음"으로 하고 목록에 "주행 관제 실행 창 판단(`tools/run/test`)"을 더한다.
- "ROS 없는 시험" 행 설명의 확인 대상 목록에 "주행 관제 실행 창의 판단"을 더한다.
- 머리의 버전을 v1.2(오늘 날짜)로 올리고 끝 "변경 이력" 표에 한 행: `주행 관제 실행 창 판단 시험(tools/run/test)을 pytest 작업에 더함`.

- [ ] **Step 4: 안내를 더한다** — `docs/개발_규칙.md` `## 실행` 끝에 `### 주행 관제 실행 창 (주문·운영 관제 PC)` 절, 다섯 줄 안팎: 여는 명령, 무엇을 띄우는지(비상정지 노드 + 주행 관제 + 고른 목업, 세션 `iponic-fleet`), 로그 `tmux attach -t iponic-fleet`, 이 PC에 다른 주행 관제(예: `iponic-fake`)가 있으면 막힘, 실물 Pode 날 PC가 도킹을 받아야 하면(DOCK_STUB=1) 이 창이 아니라 명령으로 띄움. 설계 문서 경로를 단다.

- [ ] **Step 5: 시험 · ruff** — 시험 명령(ROS 없이) 전체 PASS, `~/.local/bin/uvx "ruff==0.17.6" check tools/run` 통과. ROS를 source한 셸에서도 한 번: `source /opt/ros/jazzy/setup.bash && source ~/iponic_ws/install/setup.bash && PYTHONPATH=tools/run python3 -m pytest tools/run/test -q` → PASS(ROS를 source하면 pytest 플러그인이 달라져 시험이 깨진 일이 있었음, 12-17).

- [ ] **Step 6: 손 확인 (실가동을 건드리지 않는 것만)** — `/usr/bin/python3 tools/run/fleet_launcher.py`로 창을 연다(화면이 있는 세션에서. 없으면 사용자에게 맡김). 비상정지 노드(포트 8100 · 운영 상태 파일)가 뜰 수 있는 [실행]은 막힘이 확실할 때만 누른다.
  - 처음: 상태 꺼짐 · 버튼 "실행", 칸은 설정 값(설정 파일이 없으면 모두 목업 · 서버는 기본 주소).
  - 서버 칸 빈 칸으로 [실행] → 빈 칸 알림, 아무것도 띄우지 않음.
  - 막힘 확인은 바로 앞에서 `tmux has-session -t =iponic-fake`가 성공하고 Task 4 Step 5의 `local_blockers`에 `iponic-fake`가 나올 때만 한다: 서버 칸을 그날 쓰는 서버 주소로 두고(모르면 사용자에게 묻는다) [실행] → 켜는 중을 거쳐 꺼짐, 알림에 `iponic-fake` 세션 이름. `tmux has-session -t =iponic-fleet` → 없음. 조건이 맞지 않으면 이 확인은 하지 않고 Step 7로 넘긴다.
  - 막힌 실행 뒤 설정 파일이 바뀌지 않았는지 본다(성공 때만 씀).

- [ ] **Step 7: 실제 켜고 끄기 — 사용자와 함께** (사용자가 `iponic-fake`를 내린 뒤에만. 구현자는 하지 않고 보고서에 "사용자 확인 대기"로 남긴다)
  - 모두 목업으로 [실행] → 30초 안에 켜짐 · "정지". `tmux attach -t iponic-fleet`에서 비상정지 노드와 관제 로그.
  - 창을 닫았다 다시 열면 켜짐 · 칸 잠김 · 칸 값이 실행한 값.
  - [정지] → 끄는 중 → 꺼짐 · "실행", 세션 없음.
  - 이상 확인: 켜진 상태에서 tmux 창에 Ctrl+C로 launch만 끄면 이상 · "정지"와 로그 안내 → [정지]로 정리.

- [ ] **Step 8: 커밋**

```bash
git add tools/run/fleet_launcher.py .github/workflows/ci.yml docs/CI_안내.md docs/개발_규칙.md
git commit -m "feat(tools): 주행 관제 실행 창, CI 시험 단계 · 실행 안내"
```

---

## 이 계획 밖

- 박정욱 님께 보낼 협의 문서(사람용 · AI용, "상황 | 제안"): 구현이 끝난 뒤 사용자와 따로(설계 6장). 둘 곳은 그때 사용자에게 묻는다.
- push · PR은 사용자가 요청할 때. PR에 `ci-ros` 라벨은 붙이지 않는다.

## 판 기록

| 판 | 내용 |
|---|---|
| v0.3 | codex 리뷰 반영(12-18). 규격 검토 반영: 설계를 v0.5로 맞춤, `parse_names`는 앞뒤 공백 뺌. 구현에서 시험 셋을 더함(`test_read_procs_missing_root_raises` · `test_owner_session_survives_cycle` · `test_mock_actions_table`)과 `{"pode": "real"}` 단언. 받음: 숨은 서비스(`--include-hidden-services`, 없으면 액션을 못 봄 — 확인함), 검사 · 실행 셸에 `FLEET_DOMAIN_ID=6 FLEET_LOCAL=0` 명시, 상태 읽기 실패(`ss` 오류 글 · tmux 소켓 오류 · `/proc`)는 막음(`CheckError`), 자식 환경에서 `TMUX` · `TMUX_SOCKET` 지움, 손 확인의 [실행]은 막힘이 확실할 때만, 프로세스는 `/proc/<pid>/cmdline` argv로(공백 경로), Task 4 시험의 튜플 키 `**` 오류 → `overrides` 매핑, 바쁜 동안 상태 읽기가 버튼을 덮지 않음, 세 줄 대신 한 줄 · `new-session -P`의 창 ID로 보냄, `observe`는 `list-panes -s -t`로 그 세션만, 망 판정은 노드 · 서비스 증거를 모두 보고 Pode는 `move_to` · `dock` · `retreat`, 검사 도구 이름 뺌, 시간 초과 때 프로세스 그룹 정리, 설정은 실행 성공 때만 저장 · 서버 칸 규칙 하나로, import 순서는 `ruff --fix`. 안 받음: 세션 ID · 창 공유 검증과 PID마다 세션 집합(같은 이름 세션 · link-window는 이 PC에서 쓰지 않음, 장치만 늘어남), 두 창 동시 사용 동기화(드묾), ROS를 source한 시험 한 번 더 돌리기 빼기(12-17에 이것으로만 잡힌 실패가 있었음) |
| v0.2 | 설계 v0.4 반영(12-18 사용자 결정): 서버 칸 기본 주소(`default_server`, `net_ds.sh`의 `DS_FLEET`), 빈 망 목록은 알림만(`test_network_empty_notes`). 규격 검토 반영: 손 확인의 서버는 그날 주소(고정 값 뺌), 오류 글의 주소 예 뺌, ruff E501은 꺼져 있음 |
| v0.1 | 처음 씀(12-18). 설계 v0.3을 다섯 작업으로. 계획에서 정한 것: 파일을 셋으로(판단 · 명령 실행 · 창), 망 검사는 `ros2 node list` · `ros2 service list`(`--no-daemon --spin-time 4`) 한 번의 bash로, 목업 이름표(`/podeN/move_to` · `/workcell/fill_basket` · `/arm_ship/swap_basket`), 시험 폴더 `tools/run/test/`, 안내는 `docs/개발_규칙.md` 실행 절. 커밋 전 규격 검토 반영: 시험 import를 파일 위 한 묶음으로, `docs/CI_안내.md` v1.2 · 이력 · "ROS 없는 시험" 행, 실물 Pode 도킹 알림은 고를 때 `choice_notes`로, 보내는 줄에 `IPONIC_REPO`도 붙임 |
