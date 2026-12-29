"""운영 화면의 상태 읽기와 허용된 명령 실행: docker · tmux · /proc · ss · HTTP · ping.

명령은 주입받은 실행기로 돌려 시험에서 가짜로 바꾼다. ROS를 import하지 않는다.
상태를 읽는 명령이 실패하면 "꺼짐"이 아니라 "확인 불가"로 본다.
설계: docs/superpowers/specs/2026-12-22-lan-container-operations-design.md 2장 · 4장
계획: docs/superpowers/plans/2026-12-22-ops-screen.md Task 5
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

# 주행 관제 실행 창의 코드(tools/run)를 그대로 쓴다. PYTHONPATH 없이 띄워도 찾게 한다
_RUN_DIR = str(Path(__file__).resolve().parents[1] / "run")
if _RUN_DIR not in sys.path:
    sys.path.insert(0, _RUN_DIR)

from fleet_launcher_core import (  # noqa: E402
    PODES,
    SETTINGS_REL,
    Choice,
    Observation,
    Proc,
    Status,
    check_server,
    default_server,
    descendants,
    is_exe,
    launch_args,
    load_settings,
    network_verdict,
    owner_session,
    parse_names,
    save_settings,
    status_from,
)
from fleet_launcher_sys import (  # noqa: E402
    ESTOP_EXE,
    FLEET_EXE,
    NET_ERROR,
    SPLIT,
    CheckError,
    Probe,
    Runner,
    default_runner,
)
from ops_core import (  # noqa: E402
    BRIDGE_CONTAINER,
    BRIDGE_PORT,
    CENTRAL_CONTAINER,
    DB_VOLUME,
    DEFAULT_SPOTS,
    ESTOP_SEEN,
    FLEET_CONTAINER,
    LOG_TAIL,
    NETS,
    NO_SESSION,
    RL_VALUES,
    SPOT_YAW,
    SPOTS,
    Action,
    BridgeState,
    CentralState,
    DbState,
    FleetState,
    Health,
    OpsState,
    PodeState,
    choice_of,
    dock_taken,
    estop_port,
    estop_url_for,
    route_src,
    session_name,
    shell_has_estop_url,
)

_CONTAINER_UP = (Status.ON.value, Status.STARTING.value, Status.STOPPING.value, Status.FAULT.value)

Exec = Callable[[list[str], float, Mapping[str, str]], "subprocess.CompletedProcess[str]"]

READ_TIMEOUT_S = 10
DB_TIMEOUT_S = 120
BRIDGE_TIMEOUT_S = 900
HTTP_TIMEOUT_S = 2.0
PING_TIMEOUT_S = 1.0
DETAIL_LINES = 20
SNAPSHOT_URL = f"http://127.0.0.1:{BRIDGE_PORT}/api/snapshot?view=admin"
NO_OBJECT = "no such object"   # docker 판마다 "Error: No such object" · "error: no such object"
REAL_UNCONFIRMED = "실물 망 확인이 없어 켜지 않습니다"
REAL_DEVICES_UNCONFIRMED = "실물 장치 확인이 없어 켜지 않습니다"
RL_REAL_UNCONFIRMED = "고래밥 실물 세우기 확인이 없어 켜지 않습니다"
CENTRAL_SEEN = "망에 이미 주문 처리(central)가 떠 있습니다(다른 PC일 수 있음). 먼저 그쪽을 끄세요"
CENTRAL_EXE = "central"
# Pode 연결(설계 2026-12-24 4-3 · 4-4). 폴더 · 마지막 값은 운영 화면을 띄운 계정의 홈 아래
PODE_DIR_REL = Path(".local/state/iponic/pode_connect")
PODE_SAVED_REL = Path(".local/state/iponic/pode_connect.json")
PODE_LAUNCH_TIMEOUT_S = 10
# 스크립트의 ssh 한 번 제한(PC_SSH_TIMEOUT 60초)보다 길어야 "결과 확인 못함"을 스크립트가 남긴다.
# Pode 세 대가 한 단계씩 답이 없는 경우(3 × 60초)에 여유를 더함
PODE_CHECK_TIMEOUT_S = 240
PODE_STOP_TIMEOUT_S = 240
STARTED = "시작함"
VIDEO_TIMEOUT_S = 20   # 컨테이너 안 source + timeout 5
# 컨테이너 시작 스크립트의 함수로 같은 망 설정을 만든다(EP_MODE=check: real이면 SUPER=1)
_VIDEO_SCRIPT = ("source /opt/iponic/docker/fleet/entrypoint.sh; EP_MODE=check; ep_check_net || exit 1; "
                 "source /opt/ros/jazzy/setup.bash && source /opt/iponic/install/setup.bash && "
                 "ep_source_net /opt/iponic/tools/net/net_ds.sh || exit 1; "
                 "timeout 5 ros2 topic echo --once --no-arr /{}/camera/image_raw sensor_msgs/msg/Image")
_PORT_RE = re.compile(r"^(pode[123]):.*udp_port:\s*(\d+)", re.MULTILINE)
_IPV4_RE = re.compile(r"[0-9]{1,3}(\.[0-9]{1,3}){3}")
# 컨테이너 상태 · init PID · 시작 시각 · 환경. 환경은 줄마다 이름=값
INSPECT_FMT = ("{{.State.Status}}|{{.State.Pid}}|{{.State.StartedAt}}|"
               "{{range .Config.Env}}{{println .}}{{end}}")


@dataclass(frozen=True)
class _Box:
    """docker inspect로 읽은 컨테이너. state None = 컨테이너 없음."""
    state: str | None
    pid: int = 0
    started: float | None = None
    env: Mapping[str, str] | None = None

    @property
    def running(self) -> bool:
        return self.state == "running"


def _parse_started(text: str) -> float | None:
    """docker StartedAt(2026-12-23T01:02:03.123456789Z) → 에포크 초. 못 읽으면 None."""
    head, dot, rest = text.strip().partition(".")
    if dot:
        digits = "".join(ch for ch in rest.rstrip("Z") if ch.isdigit())[:6]
        head = f"{head}.{digits}" if digits else head
    try:
        dt = datetime.fromisoformat(head.replace("Z", "") + "+00:00")
    except ValueError:
        return None
    return dt.timestamp() if dt.year > 1 else None   # docker의 "시작한 적 없음"은 0001-01-01


def _env_map(lines: str) -> dict[str, str]:
    out = {}
    for line in lines.splitlines():
        name, eq, value = line.partition("=")
        if eq:
            out[name] = value
    return out


def _env_net(env: Mapping[str, str] | None) -> str | None:
    net = (env or {}).get("IPONIC_NET")
    return net if net in NETS else None


def _env_server(env: Mapping[str, str] | None, net: str | None) -> str | None:
    """real일 때만 의미가 있는 서버 주소. 모양이 틀리면 None."""
    if net != "real":
        return None
    value, error = check_server((env or {}).get("IPONIC_FLEET_DS", ""))
    return None if error else value


def _running_choice(env: Mapping[str, str], server: str | None) -> Choice | None:
    """컨테이너 환경의 가짜 장치 목록 → 도는 값(목록이 없으면 None)."""
    robots, arms = env.get("IPONIC_FAKE_ROBOTS"), env.get("IPONIC_FAKE_ARMS")
    if robots is None or arms is None:
        return None
    fake_robots, fake_arms = robots.split(), arms.split()
    return Choice(pode1_mock="pode1" in fake_robots, pode2_mock="pode2" in fake_robots,
                  pode3_mock="pode3" in fake_robots, phody_mock="arm_left" in fake_arms,
                  phony_mock="arm_ship" in fake_arms, server=server or "")


def _running_rl(env: Mapping[str, str]) -> str:
    """컨테이너 환경의 고래밥(RL) 처리. 없거나(이 기능 전 이미지) 빈 값 · 모르는 값은 끔."""
    value = env.get("IPONIC_RL", "")
    return value if value in RL_VALUES else "off"


def is_bridge_argv(argv: Sequence[str]) -> bool:
    """python 인터프리터가 `-m service_bridge.main`으로 도는지(grep 등 이름만 든 도구는 아님)."""
    if not argv or not Path(argv[0]).name.startswith("python"):
        return False
    return any(a == "-m" and b == "service_bridge.main" for a, b in zip(argv, argv[1:], strict=False))


def _http_json(url: str, timeout: float) -> dict | None:
    """GET 해서 JSON 객체. 응답 없음 · 200 아님 · JSON 아님이면 None."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:   # noqa: S310 (127.0.0.1 고정 주소)
            if r.status != 200:
                return None
            data = json.loads(r.read().decode("utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _host_ok(addr: str, timeout: float) -> bool:
    """서버 PC가 닿는가(ping 한 번). 디스커버리 서버는 UDP로만 들어 TCP 접속으로는 알 수 없다.

    서버 프로그램이 실제로 도는지는 운영 화면이 알 수 없다. 망 검사는 빈 노드 목록을 막지 않으므로
    사용 안내 5-1의 손 확인에 맡긴다(LAN 설계 R-9, v0.5).
    """
    host, sep, _ = addr.rpartition(":")
    if not sep or not host or host.startswith("-"):
        return False
    try:
        r = subprocess.run(["ping", "-c", "1", "-W", str(max(1, round(timeout))), host],
                           capture_output=True, timeout=timeout + 2)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


def _arm_ship(snap: Mapping) -> dict | None:
    """스냅샷 robots의 arm_ship 줄. 줄이 없거나 모양이 틀리면 None."""
    rows = snap.get("robots")
    if not isinstance(rows, list):
        return None
    return next((x for x in rows if isinstance(x, dict) and x.get("robot_id") == "arm_ship"), None)


def _tail(text: str, n: int) -> str:
    return "\n".join(text.splitlines()[-n:])


def _kv(path: Path) -> dict[str, str]:
    """KEY=값 파일(session.env · 상태 파일). 없거나 못 읽으면 빈 dict."""
    try:
        return _env_map(path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return {}


def _write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _session_podes(folder: Path) -> list[str]:
    names = _kv(folder / "session.env").get("PODES", "").split(",")
    return [n for n in names if n in PODES]


def _append_log(folder: Path, text: str) -> None:
    try:
        with (folder / "run.log").open("a", encoding="utf-8") as f:
            f.write(text)
    except OSError:
        pass   # 로그를 못 남겨도 조작 결과는 그대로 돌려준다


def _partial(e: subprocess.TimeoutExpired) -> str:
    """시간 초과 전까지 받은 출력. subprocess는 text=True여도 bytes를 줄 수 있고 없으면 None."""
    text = ""
    for part in (e.stdout, e.stderr):
        if part:
            part = part.decode("utf-8", errors="replace") if isinstance(part, bytes) else part
            text += part if part.endswith("\n") else part + "\n"
    return text


def _reason(r: subprocess.CompletedProcess[str]) -> str:
    lines = [x for x in r.stderr.strip().splitlines() if x.strip()]
    return lines[-1][-160:] if lines else f"종료 코드 {r.returncode}"


class OpsProbe:
    """이 PC의 DB · 브리지 · 주행 관제 · 디스커버리 서버 상태를 읽고, 허용된 조작만 실행한다."""

    def __init__(self, repo: Path, run: Runner = default_runner, proc_root: Path = Path("/proc"),
                 http_get: Callable[[str, float], dict | None] = _http_json,
                 host_ok: Callable[[str, float], bool] = _host_ok, home: Path | None = None,
                 exec_cmd: Exec | None = None):
        self.repo = repo
        self.run = run
        self.proc_root = proc_root
        self.http_get = http_get
        self.host_ok = host_ok
        self.home = home if home is not None else Path.home()
        self.exec_cmd = exec_cmd or self._default_exec
        self.clock = time.time
        self.compose = ["docker", "compose", "-f", str(repo / "design/db/compose.yaml")]
        self.script = str(repo / "tools/run/bridge_docker.sh")

    # ---- 실행기 ----

    def _default_exec(self, cmd: list[str], timeout: float,
                      env: Mapping[str, str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              timeout=timeout, env=dict(env), cwd=self.repo)

    def _read(self, cmd: list[str]) -> subprocess.CompletedProcess[str]:
        """상태 읽기. 시간 초과 · 실행 실패도 실패한 결과로 돌려준다(예외를 내지 않음)."""
        try:
            return self.run(cmd, READ_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            return subprocess.CompletedProcess(cmd, -1, "", f"{READ_TIMEOUT_S}초 안에 답이 없습니다")
        except OSError as e:
            return subprocess.CompletedProcess(cmd, -1, "", str(e))

    # ---- 상태 ----

    def read_state(self, env: Mapping[str, str]) -> OpsState:
        fleet_probe = Probe(self.repo, self.run, self.proc_root)
        try:
            procs: list[Proc] | None = fleet_probe.procs()
            panes: dict[int, str] | None = fleet_probe.pane_sessions()
        except CheckError:
            procs = panes = None
        bridge = self._bridge(procs, panes)
        fleet = self._fleet(procs, panes)
        central = self._central(procs, panes)
        ds_addr, ds_locked = self._ds(bridge, central, fleet)
        return OpsState(
            db=self._db(), bridge=bridge, fleet=fleet,
            ds_addr=ds_addr,
            ds_ok=self.host_ok(ds_addr, PING_TIMEOUT_S) if ds_addr else None,
            read_at=self.clock(), central=central, ds_locked=ds_locked,
            estop_port_busy=self._estop_port_busy(bridge, estop_port(env)), pode=self.read_pode())

    def _ds(self, bridge: BridgeState, central: CentralState, fleet: FleetState) -> tuple[str, bool]:
        """(주소, 잠김). 켜진 real 컨테이너의 주소가 먼저(브리지 → central → 주행 관제), 없으면 저장값 · 기본값."""
        running = ((bridge.health is Health.RUNNING, bridge.net, bridge.server),
                   (central.health is Health.RUNNING, central.net, central.server),
                   (fleet.status in _CONTAINER_UP, fleet.net, fleet.server))
        for on, net, server in running:
            if on and net == "real" and server:
                return server, True
        default = default_server(self.repo)
        path = self.home / SETTINGS_REL
        return (load_settings(path, default).server if path.is_file() else default), False

    def _estop_port_busy(self, bridge: BridgeState, port: int | None) -> bool | None:
        if bridge.health is Health.RUNNING:
            return False   # 비상정지 포트는 브리지 컨테이너가 쓰는 것이 정상
        if port is None:
            return None    # 셸의 포트 값이 틀려 검사할 포트를 모름
        try:
            return Probe(self.repo, self.run, self.proc_root).port_busy(port)
        except (CheckError, subprocess.TimeoutExpired, OSError):
            return None

    def server_ok(self, addr: str) -> bool:
        return self.host_ok(addr, PING_TIMEOUT_S)

    def _db(self) -> DbState:
        r = self._read([*self.compose, "ps", "--all", "--format", "json"])
        if r.returncode != 0:
            return DbState(Health.UNKNOWN, None)
        try:
            text = r.stdout.strip()
            rows = json.loads(text) if text.startswith("[") else [json.loads(x) for x in text.splitlines() if x.strip()]
        except ValueError:
            return DbState(Health.UNKNOWN, None)
        if not all(isinstance(x, dict) for x in rows):
            return DbState(Health.UNKNOWN, None)
        names = {x.get("Name") for x in rows}
        running = any(x.get("Service") == "pg" and x.get("State") == "running" for x in rows)
        v = self._read(["docker", "ps", "-a", "--filter", f"volume={DB_VOLUME}", "--format", "{{.Names}}"])
        if v.returncode != 0:
            return DbState(Health.UNKNOWN, None)
        others = tuple(n for n in v.stdout.split() if n not in names)
        if not running:
            return DbState(Health.STOPPED, None, others)
        ready = self._read([*self.compose, "exec", "-T", "pg", "pg_isready", "-U", "postgres"])
        return DbState(Health.RUNNING, ready.returncode == 0, others)

    def _bridge(self, procs: list[Proc] | None, panes: dict[int, str] | None) -> BridgeState:
        box = self._inspect(BRIDGE_CONTAINER)
        net = server = None
        if box is None:
            container = Health.UNKNOWN
        else:
            container = Health.RUNNING if box.running else Health.STOPPED
            net = _env_net(box.env)
            server = _env_server(box.env, net)
            if container is Health.RUNNING and net is None:
                container = Health.UNKNOWN   # 켜져 있는데 망을 모르면 같은 망 비교를 할 수 없다

        external: list[str] = []
        if procs is not None and panes is not None:
            for p in procs:
                if not is_bridge_argv(p.argv):
                    continue
                owner = owner_session(p.pid, procs, panes)
                if owner:
                    external.append(owner)
                elif container is Health.STOPPED:
                    # 컨테이너 안 프로세스도 호스트 /proc에 보이므로, 컨테이너가 없을 때만 외부로 셈
                    external.append(f"프로세스 {p.pid}")

        if container is Health.UNKNOWN or procs is None or panes is None:
            health = Health.UNKNOWN
        elif container is Health.RUNNING:
            health = Health.RUNNING
        elif external:
            health = Health.EXTERNAL
        else:
            health = Health.STOPPED

        try:
            port_busy: bool | None = Probe(self.repo, self.run, self.proc_root).port_busy(BRIDGE_PORT)
        except (CheckError, subprocess.TimeoutExpired, OSError):
            port_busy = None
        snap = self.http_get(SNAPSHOT_URL, HTTP_TIMEOUT_S)
        ws = snap.get("work_state") if isinstance(snap, dict) else None
        estop = age = None
        estop_external: tuple[str, ...] = ()
        if box is not None:   # 컨테이너를 못 읽으면 그 안의 비상정지를 외부로 셀 수 있어 판단하지 않음
            mine = descendants([box.pid], procs) if box.running and procs is not None else set()
            if box.running:
                if procs is not None:
                    estop = any(is_exe(p.argv, ESTOP_EXE) for p in procs if p.pid in mine)
                if box.started is not None:
                    age = max(0.0, self.clock() - box.started)
            if procs is not None and panes is not None:
                estop_external = self._outside((ESTOP_EXE,), mine, procs, panes)
        url = snap.get("estop_url") if isinstance(snap, dict) else None
        return BridgeState(health, net, tuple(dict.fromkeys(external)), port_busy,
                           ws if isinstance(ws, dict) else None, server,
                           estop=estop, estop_external=estop_external,
                           estop_url=url if isinstance(url, str) else None,
                           arm_ship=_arm_ship(snap) if isinstance(snap, dict) else None, age_s=age)

    def _inspect(self, name: str) -> _Box | None:
        """컨테이너 하나. 없으면 state None인 _Box, 읽지 못하면 None."""
        r = self._read(["docker", "inspect", "-f", INSPECT_FMT, name])
        if r.returncode != 0:
            return _Box(None) if NO_OBJECT in r.stderr.lower() else None
        parts = r.stdout.split("|", 3)
        if len(parts) < 4 or not parts[1].strip().isdigit():
            return None
        return _Box(parts[0].strip(), int(parts[1]), _parse_started(parts[2]), _env_map(parts[3]))

    def _outside(self, exes: Sequence[str], mine: set[int], procs: list[Proc],
                 panes: dict[int, str]) -> tuple[str, ...]:
        """컨테이너의 자손이 아닌 해당 프로세스의 주인(tmux 세션 이름, 없으면 "프로세스 <pid>")."""
        found = []
        for p in procs:
            if p.pid in mine or not any(is_exe(p.argv, exe) for exe in exes):
                continue
            found.append(owner_session(p.pid, procs, panes) or f"프로세스 {p.pid}")
        return tuple(dict.fromkeys(found))

    def _fleet(self, procs: list[Proc] | None, panes: dict[int, str] | None) -> FleetState:
        path = self.home / SETTINGS_REL
        last = load_settings(path, default_server(self.repo)) if path.is_file() else None
        unknown = FleetState(Health.UNKNOWN.value, (), last)
        box = self._inspect(FLEET_CONTAINER)
        if box is None or procs is None or panes is None:
            return unknown
        exes = (FLEET_EXE,)   # 비상정지는 브리지 컨테이너의 것이라 외부 실행 판단에 넣지 않음
        if not box.running:
            external = self._outside(exes, set(), procs, panes)
            return FleetState(Health.EXTERNAL.value if external else Status.OFF.value, external, last)
        net = _env_net(box.env)
        if net is None:
            return unknown
        mine = descendants([box.pid], procs)
        argvs = [p.argv for p in procs if p.pid in mine]
        age = max(0.0, self.clock() - box.started) if box.started is not None else None
        # 이 컨테이너는 비상정지를 띄우지 않으므로 비상정지 칸은 참으로 넘김
        obs = Observation(True, any(is_exe(a, FLEET_EXE) for a in argvs), True, age)
        server = _env_server(box.env, net)
        return FleetState(status_from(obs, None, self.clock()).value,
                          self._outside(exes, mine, procs, panes), last, net, server,
                          _running_choice(box.env or {}, server), _running_rl(box.env or {}))

    def _central(self, procs: list[Proc] | None, panes: dict[int, str] | None) -> CentralState:
        box = self._inspect(CENTRAL_CONTAINER)
        if box is None or procs is None or panes is None:
            return CentralState(Health.UNKNOWN, None, None, ())
        if not box.running:
            external = self._outside((CENTRAL_EXE,), set(), procs, panes)
            return CentralState(Health.EXTERNAL if external else Health.STOPPED, None, None, external)
        net = _env_net(box.env)
        if net is None:
            return CentralState(Health.UNKNOWN, None, None, ())
        external = self._outside((CENTRAL_EXE,), descendants([box.pid], procs), procs, panes)
        return CentralState(Health.RUNNING, net, _env_server(box.env, net), external)

    def secrets_present(self) -> bool:
        return (self.repo / "design/db/secrets/postgres_password").is_file()

    # ---- 로그 ----

    def logs(self, target: str) -> str:
        """마지막 LOG_TAIL줄. 실패하면 "로그를 읽지 못했습니다(…)" 한 줄(예외를 내지 않음)."""
        if target == "pode":
            return self._pode_log()
        cmds = {
            "db": [*self.compose, "logs", "--tail", str(LOG_TAIL), "pg"],
            # docker logs는 컨테이너 표준 오류를 표준 오류로 내므로 합쳐 순서를 지킨다
            "bridge": ["bash", "-c", f"docker logs --tail {LOG_TAIL} {BRIDGE_CONTAINER} 2>&1"],
            "fleet": ["bash", "-c", f"docker logs --tail {LOG_TAIL} {FLEET_CONTAINER} 2>&1"],
            "central": ["bash", "-c", f"docker logs --tail {LOG_TAIL} {CENTRAL_CONTAINER} 2>&1"],
        }
        if target not in cmds:
            return f"로그를 읽지 못했습니다(모르는 대상 {target})"
        r = self._read(cmds[target])
        if r.returncode != 0:
            return f"로그를 읽지 못했습니다({_reason(r)})"
        return r.stdout

    # ---- 실행 ----

    def _command(self, a: Action) -> tuple[list[str], float] | None:
        fd = str(self.repo / "tools/run/fleet_docker.sh")
        if a.target == "db" and a.verb == "start":
            return [*self.compose, "up", "-d"], DB_TIMEOUT_S
        if a.target == "db" and a.verb == "stop":
            return [*self.compose, "stop"], DB_TIMEOUT_S   # down · down -v는 쓰지 않음(설계 2장)
        if a.target == "bridge" and a.verb == "start" and a.net in NETS:
            cmd = [self.script, a.net, "up", "-d"]
            if a.net == "real":
                cmd.append("--confirmed-real")
            return cmd, BRIDGE_TIMEOUT_S
        if a.target == "bridge" and a.verb == "stop":
            return [self.script, "down"], BRIDGE_TIMEOUT_S
        if a.target == "fleet" and a.verb == "start" and a.net in NETS:
            args = launch_args(choice_of(a))
            cmd = [fd, a.net, "up", "fleet", "-d", "--fake-robots", args["fake_robots"],
                   "--fake-arms", args["fake_arms"], "--rl", a.rl]
            if choice_of(a).real_devices() and a.confirmed:
                cmd.append("--confirmed-real-devices")
            return cmd, BRIDGE_TIMEOUT_S
        if a.target == "central" and a.verb == "start" and a.net in NETS:
            return [fd, a.net, "up", "central", "-d"], BRIDGE_TIMEOUT_S
        if a.target in ("fleet", "central") and a.verb == "stop":
            return [fd, "down", a.target], BRIDGE_TIMEOUT_S
        return None

    def _command_env(self, a: Action, env: Mapping[str, str]) -> dict[str, str]:
        """env 복사본. real로 켜면 입력한 서버를 FLEET_DS로 덮는다.

        브리지를 켤 때는 셸의 IPONIC_ESTOP_URL을 버리고 여기서 정한 주소만 넘긴다(사용자 12-28).
        IPONIC_BRIDGE_ARGS에 estop_url:=이 있으면 그 값이 이기므로 넘기지 않는다.
        """
        out = dict(env)
        if a.verb == "start" and a.net == "real" and a.server:
            out["FLEET_DS"] = a.server
        if a.target == "bridge" and a.verb == "start" and a.net in NETS:
            out.pop("IPONIC_ESTOP_URL", None)
            if not shell_has_estop_url(env):
                url = self._estop_url(a, env)
                if url:
                    out["IPONIC_ESTOP_URL"] = url
        return out

    def _estop_url(self, a: Action, env: Mapping[str, str]) -> str | None:
        """브리지에 넘길 [비상정지] 주소. 포트나 이 PC의 주소를 모르면 None(예외를 내지 않음)."""
        port = estop_port(env)
        if port is None:
            return None
        src = None
        if a.net == "real":
            host = (a.server or "").rsplit(":", 1)[0]
            if not host:
                return None
            r = self._read(["ip", "route", "get", host])   # 서버로 가는 경로의 내 주소
            src = route_src(r.stdout) if r.returncode == 0 else None
        return estop_url_for(a.net, src, port)

    def network_blockers(self, a: Action, env: Mapping[str, str]) -> list[str]:
        """real로 브리지 · 주행 관제 · central을 켤 때 망 검사로 막는 까닭. 그 밖은 []. 예외를 내지 않는다."""
        if a.target not in ("bridge", "fleet", "central") or a.verb != "start" or a.net != "real":
            return []
        cmd = [str(self.repo / "tools/run/fleet_docker.sh"), "real", "check"]
        try:
            r = self.exec_cmd(cmd, BRIDGE_TIMEOUT_S, self._command_env(a, env))
        except subprocess.TimeoutExpired:
            return [NET_ERROR.format(f"{BRIDGE_TIMEOUT_S}초 안에 끝나지 않았습니다")]
        except OSError as e:
            return [NET_ERROR.format(e)]
        if r.returncode != 0 or SPLIT not in r.stdout:
            return [NET_ERROR.format(_reason(r))]
        nodes, _, services = r.stdout.partition(SPLIT)
        seen, seen_services = parse_names(nodes), parse_names(services)
        if a.target == "central":
            return [CENTRAL_SEEN] if "/central" in seen else []
        if a.target == "bridge":
            return [ESTOP_SEEN] if "/estop" in seen else []
        choice = choice_of(a)
        # 브리지의 비상정지가 먼저 떠 있으므로 /estop은 막지 않음
        verdict = network_verdict(seen, seen_services, choice, estop_expected=True)[0]
        return verdict + dock_taken(seen_services, choice)

    def run_action(self, a: Action, env: Mapping[str, str]) -> tuple[bool, str]:
        """(성공, 마지막 출력 20줄). env는 복사해 쓴다(바꾸는 값은 _command_env)."""
        if a.target == "pode":
            return self._run_pode(a, env)
        if a.target == "bridge" and a.verb == "start" and a.net == "real" and not a.confirmed:
            return False, REAL_UNCONFIRMED
        if (a.target == "fleet" and a.verb == "start" and not a.confirmed
                and choice_of(a).real_devices()):
            return False, REAL_DEVICES_UNCONFIRMED
        if a.target == "fleet" and a.verb == "start" and not a.confirmed and a.rl == "real":
            return False, RL_REAL_UNCONFIRMED
        found = self._command(a)
        if found is None:
            return False, "허용되지 않은 조작입니다"
        cmd, timeout = found
        try:
            r = self.exec_cmd(cmd, timeout, self._command_env(a, env))
        except subprocess.TimeoutExpired:
            return False, f"{int(timeout)}초 안에 끝나지 않았습니다"
        except OSError as e:
            return False, f"실행하지 못했습니다({e})"
        if r.returncode == 0 and a.target == "fleet" and a.verb == "start":
            self._save_choice(a)
        return r.returncode == 0, _tail(r.stdout + r.stderr, DETAIL_LINES)

    def _save_choice(self, a: Action) -> None:
        """켠 값을 실행 창과 같은 저장 파일에 남긴다. local이면 서버 칸은 지난 값을 지킨다."""
        path = self.home / SETTINGS_REL
        choice = choice_of(a)
        if not choice.server:
            choice = replace(choice, server=load_settings(path, default_server(self.repo)).server)
        try:
            save_settings(path, choice)
        except OSError:
            pass   # 켜기는 이미 성공했다. 저장하지 못해도 다음 화면은 마지막 값을 못 보일 뿐

    # ---- Pode 연결 준비(설계 2026-12-24). 상태 파일은 읽기만 하고 SSH는 pode_connect.sh만 한다 ----

    def current_folder(self) -> Path | None:
        """지금 세션 폴더. current 링크가 없거나 가리키는 폴더가 없으면 None."""
        link = self.home / PODE_DIR_REL / "current"
        if not link.is_symlink():
            return None
        folder = link.resolve()
        return folder if folder.is_dir() else None

    def read_pode(self) -> PodeState:
        folder = self.current_folder()
        if folder is None:
            return PodeState(None, None, False, None, ())
        state = _kv(folder / "session.state")
        try:
            pid = (folder / "runner.pid").read_text(encoding="utf-8").strip()
        except OSError:
            pid = ""
        # 아직 상태 파일이 없는 Pode도 빈 dict로 넣어야 '준비 안 된 Pode'로 센다
        inputs = _kv(folder / "session.env")
        robots = []
        for k in _session_podes(folder):
            d = _kv(folder / f"{k}.state")
            # 상태 파일의 HOME은 로봇의 $HOME. 정규판 · 시험판은 넣은 값(비면 정규판)으로 가린다
            if f"{k.upper()}_HOME" in inputs:
                d["home_input"] = inputs[f"{k.upper()}_HOME"]
            robots.append((k, d))
        try:
            created = (folder / "session.env").stat().st_mtime
        except OSError:
            created = None
        return PodeState(inputs.get("SESSION") or folder.name,
                         state.get("PHASE") or None,
                         pid.isdigit() and (self.proc_root / pid).is_dir(),
                         state.get("WAITING") or None, tuple(robots), created)

    def pode_rows(self, folder: Path) -> list[dict]:
        """세션의 Pode마다 {"pode": 이름, <podeN>.state의 키와 값}. 정지 이력에 쓴다."""
        return [{"pode": k, **_kv(folder / f"{k}.state")} for k in _session_podes(folder)]

    def camera_ports(self) -> dict[str, int]:
        try:
            text = (self.repo / "config/robots.yaml").read_text(encoding="utf-8")
        except OSError:
            return {}
        return {name: int(port) for name, port in _PORT_RE.findall(text)}

    def default_pc_ip(self, robot_ip: str) -> str | None:
        """로봇으로 가는 경로의 내 주소(영상 받을 PC의 처음 값)."""
        if not _IPV4_RE.fullmatch(robot_ip):
            return None
        r = self._read(["ip", "route", "get", robot_ip])
        words = r.stdout.split()
        if r.returncode != 0 or "src" not in words[:-1]:
            return None
        return words[words.index("src") + 1]

    def pode_saved(self) -> dict:
        """마지막으로 연결한 값. 없거나 모양이 틀린 칸은 처음 값."""
        out = {"pc_ip": "",
               "podes": {k: {"host": "", "home": "", "spot": DEFAULT_SPOTS[k], "bag": True,
                             "camera": True} for k in PODES}}
        try:
            data = json.loads((self.home / PODE_SAVED_REL).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return out
        if not isinstance(data, dict):
            return out
        if isinstance(data.get("pc_ip"), str):
            out["pc_ip"] = data["pc_ip"]
        podes = data.get("podes")
        for name, slot in out["podes"].items():
            saved = podes.get(name) if isinstance(podes, dict) else None
            if not isinstance(saved, dict):
                continue
            for key, default in slot.items():
                value = saved.get(key)
                if type(value) is type(default) and (key != "spot" or value in SPOTS):
                    slot[key] = value
        return out

    def write_session(self, a: Action, now: float) -> Path:
        """세션 폴더와 session.env를 쓴다. start만 current 링크를 걸고 마지막 값을 저장한다."""
        base = self.home / PODE_DIR_REL
        name = session_name(now, a.memo)
        folder = base / ("check" if a.verb == "check" else name)
        folder.mkdir(parents=True, exist_ok=True)
        # check 폴더는 덮어쓴다. 지난 결과가 이번 것으로 보이지 않게 지움
        for old in (*folder.glob("*.state"), folder / "run.log", folder / "runner.pid"):
            old.unlink(missing_ok=True)
        ports = self.camera_ports()
        rows = {"SESSION": name, "SERVER": a.server or "", "PC_IP": a.pc_ip or "",
                "PODES": ",".join(k for k, _ in a.podes)}
        for pode, v in a.podes:
            x, y = SPOTS[v.spot]
            values = {"HOST": v.host, "HOME": v.home, "X": f"{x:.2f}", "Y": f"{y:.2f}",
                      "YAW": f"{SPOT_YAW:.4f}", "BAG": int(v.bag), "CAMERA": int(v.camera),
                      "PORT": ports.get(pode, "")}
            rows |= {f"{pode.upper()}_{k}": val for k, val in values.items()}
        _write_atomic(folder / "session.env", "".join(f"{k}={v}\n" for k, v in rows.items()))
        if a.verb == "start":
            link = base / "current.tmp"
            link.unlink(missing_ok=True)
            link.symlink_to(folder)
            os.replace(link, base / "current")
            self._save_pode(a)
        return folder

    def _save_pode(self, a: Action) -> None:
        """고르지 않은 Pode의 값은 지난 것을 지킨다."""
        data = self.pode_saved()
        data["pc_ip"] = a.pc_ip or data["pc_ip"]
        for pode, v in a.podes:
            data["podes"][pode] = {"host": v.host, "home": v.home, "spot": v.spot,
                                   "bag": v.bag, "camera": v.camera}
        try:
            _write_atomic(self.home / PODE_SAVED_REL, json.dumps(data, ensure_ascii=False))
        except OSError:
            pass   # 저장하지 못해도 연결은 한다. 다음 화면이 마지막 값을 못 보일 뿐

    def _run_pode(self, a: Action, env: Mapping[str, str]) -> tuple[bool, str]:
        if a.verb == "start" and not a.confirmed:
            return False, REAL_UNCONFIRMED
        try:
            folder = self.write_session(a, self.clock()) if a.verb in ("start", "check") \
                else self.current_folder()
        except OSError as e:
            return False, f"세션 폴더를 쓰지 못했습니다({e})"
        if folder is None:
            return False, NO_SESSION
        # HOME은 SSH 키를 찾는 데 필요해 그대로. 시험용 PC_* 손잡이는 넘기지 않는다
        env = {k: v for k, v in env.items() if not k.startswith("PC_")}
        script = str(self.repo / "tools/ops/pode_connect.sh")
        if a.verb in ("start", "restart"):
            # setsid -f로 띄운 스크립트가 실행기의 파이프를 물고 있지 않게 run.log로 돌린다
            cmd = ["bash", "-c", 'log=$1; shift; exec "$@" >>"$log" 2>&1 </dev/null', "pode_connect",
                   str(folder / "run.log"), "setsid", "-f", "bash", script, a.verb, str(folder)]
            if a.verb == "restart":
                cmd.append(a.robot)
            timeout = PODE_LAUNCH_TIMEOUT_S
        else:
            cmd = ["bash", script, a.verb, str(folder)]
            timeout = PODE_CHECK_TIMEOUT_S if a.verb == "check" else PODE_STOP_TIMEOUT_S
        try:
            r = self.exec_cmd(cmd, timeout, env)
        except subprocess.TimeoutExpired as e:
            ok, out = False, f"{_partial(e)}{timeout}초 안에 끝나지 않았습니다\n"
        except OSError as e:
            ok, out = False, f"실행하지 못했습니다({e})"
        else:
            ok, out = r.returncode == 0, r.stdout + r.stderr
            if not ok and not out.strip():
                out = _reason(r)
        if a.verb in ("start", "restart"):
            if ok:
                return True, STARTED
            if a.verb == "start":   # 띄우지 못한 세션이 다음 [연결]을 막지 않게
                self._drop_current()
            return False, _tail(out, DETAIL_LINES)
        _append_log(folder, out)
        if a.verb == "check":
            return ok, _tail(out, DETAIL_LINES)
        rows = [" ".join([row["pode"], *(f"{k}={row.get(k, '')}"
                                         for k in ("STEP", "RESULT", "BAG_PATH", "BAG_SIZE"))])
                for row in self.pode_rows(folder)]
        if ok:
            self._drop_current()
        return ok, "\n".join([*_tail(out, DETAIL_LINES - len(rows)).splitlines(), *rows])

    def _drop_current(self) -> None:
        (self.home / PODE_DIR_REL / "current").unlink(missing_ok=True)

    def _pode_log(self) -> str:
        """지금 세션의 run.log 끝. 세션이 없으면(확인 · 정지 뒤) 가장 최근에 쓴 run.log."""
        folder = self.current_folder()
        try:
            if folder is not None:
                path = folder / "run.log"
            else:
                logs = (self.home / PODE_DIR_REL).glob("*/run.log")
                path = max(logs, key=lambda x: x.stat().st_mtime, default=None)
            if path is None or not path.exists():
                return ""
            return _tail(path.read_text(encoding="utf-8", errors="replace"), LOG_TAIL)
        except OSError as e:
            return f"로그를 읽지 못했습니다({e})"

    def video_seen(self, robots: list[str]) -> dict[str, bool | None]:
        """주행 관제 컨테이너 안에서 영상 토픽을 한 번 받아 본다. 꺼져 있거나 확인 못 하면 None.

        Pode마다 몇 초 걸리므로 상태 읽기(5초)에 넣지 않고 화면 버튼으로만 부른다.
        """
        out: dict[str, bool | None] = dict.fromkeys(robots)
        box = self._inspect(FLEET_CONTAINER)
        if box is None or not box.running:
            return out
        for pode in robots:
            if pode not in PODES:
                continue
            cmd = ["docker", "exec", FLEET_CONTAINER, "bash", "-c", _VIDEO_SCRIPT.format(pode)]
            try:
                r = self.exec_cmd(cmd, VIDEO_TIMEOUT_S, dict(os.environ))
            except (subprocess.TimeoutExpired, OSError):
                continue
            out[pode] = {0: True, 124: False}.get(r.returncode)
        return out
