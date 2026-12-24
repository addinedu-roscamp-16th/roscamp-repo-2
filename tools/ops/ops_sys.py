"""운영 화면의 상태 읽기와 허용된 명령 실행: docker · tmux · /proc · ss · HTTP · ping.

명령은 주입받은 실행기로 돌려 시험에서 가짜로 바꾼다. ROS를 import하지 않는다.
상태를 읽는 명령이 실패하면 "꺼짐"이 아니라 "확인 불가"로 본다.
설계: docs/superpowers/specs/2026-12-22-lan-container-operations-design.md 2장 · 4장
계획: docs/superpowers/plans/2026-12-22-ops-screen.md Task 5
"""
from __future__ import annotations

import json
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
    ESTOP_PORT,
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
    FLEET_CONTAINER,
    LOG_TAIL,
    NETS,
    Action,
    BridgeState,
    CentralState,
    DbState,
    FleetState,
    Health,
    OpsState,
    choice_of,
    dock_taken,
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
CENTRAL_SEEN = "망에 이미 주문 처리(central)가 떠 있습니다(다른 PC일 수 있음). 먼저 그쪽을 끄세요"
CENTRAL_EXE = "central"
# 컨테이너 상태 · 시작 시각 · 환경(주행 관제 · central은 init PID도). 환경은 줄마다 이름=값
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


def _tail(text: str, n: int) -> str:
    return "\n".join(text.splitlines()[-n:])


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
            estop_port_busy=self._estop_port_busy(fleet))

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

    def _estop_port_busy(self, fleet: FleetState) -> bool | None:
        if fleet.status in _CONTAINER_UP:
            return False   # 8100은 이 컨테이너가 쓰는 것이 정상(켜기는 "이미 켜져 있음"으로 막힘)
        try:
            return Probe(self.repo, self.run, self.proc_root).port_busy(ESTOP_PORT)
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
        r = self._read(["docker", "inspect", "-f",
                        "{{.State.Status}}|{{range .Config.Env}}{{println .}}{{end}}", BRIDGE_CONTAINER])
        net = server = None
        if r.returncode == 0:
            status, _, envs = r.stdout.partition("|")
            container = Health.RUNNING if status.strip() == "running" else Health.STOPPED
            cenv = _env_map(envs)
            net = _env_net(cenv)
            server = _env_server(cenv, net)
            if container is Health.RUNNING and net is None:
                container = Health.UNKNOWN   # 켜져 있는데 망을 모르면 같은 망 비교를 할 수 없다
        elif NO_OBJECT in r.stderr.lower():
            container = Health.STOPPED
        else:
            container = Health.UNKNOWN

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
        return BridgeState(health, net, tuple(dict.fromkeys(external)), port_busy,
                           ws if isinstance(ws, dict) else None, server)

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
        exes = (FLEET_EXE, ESTOP_EXE)
        if not box.running:
            external = self._outside(exes, set(), procs, panes)
            return FleetState(Health.EXTERNAL.value if external else Status.OFF.value, external, last)
        net = _env_net(box.env)
        if net is None:
            return unknown
        mine = descendants([box.pid], procs)
        argvs = [p.argv for p in procs if p.pid in mine]
        age = max(0.0, self.clock() - box.started) if box.started is not None else None
        obs = Observation(True, any(is_exe(a, FLEET_EXE) for a in argvs),
                          any(is_exe(a, ESTOP_EXE) for a in argvs), age)
        server = _env_server(box.env, net)
        return FleetState(status_from(obs, None, self.clock()).value,
                          self._outside(exes, mine, procs, panes), last, net, server,
                          _running_choice(box.env or {}, server))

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
                   "--fake-arms", args["fake_arms"]]
            if choice_of(a).real_devices() and a.confirmed:
                cmd.append("--confirmed-real-devices")
            return cmd, BRIDGE_TIMEOUT_S
        if a.target == "central" and a.verb == "start" and a.net in NETS:
            return [fd, a.net, "up", "central", "-d"], BRIDGE_TIMEOUT_S
        if a.target in ("fleet", "central") and a.verb == "stop":
            return [fd, "down", a.target], BRIDGE_TIMEOUT_S
        return None

    @staticmethod
    def _command_env(a: Action, env: Mapping[str, str]) -> dict[str, str]:
        """env 복사본. real로 켜면 입력한 서버를 FLEET_DS로 덮는다(다른 값은 더하거나 빼지 않음)."""
        out = dict(env)
        if a.verb == "start" and a.net == "real" and a.server:
            out["FLEET_DS"] = a.server
        return out

    def network_blockers(self, a: Action, env: Mapping[str, str]) -> list[str]:
        """real로 주행 관제 · central을 켤 때 망 검사로 막는 까닭. 그 밖은 []. 예외를 내지 않는다."""
        if a.target not in ("fleet", "central") or a.verb != "start" or a.net != "real":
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
        choice = choice_of(a)
        return network_verdict(seen, seen_services, choice)[0] + dock_taken(seen_services, choice)

    def run_action(self, a: Action, env: Mapping[str, str]) -> tuple[bool, str]:
        """(성공, 마지막 출력 20줄). env는 복사해 쓴다(real로 켤 때 FLEET_DS만 입력한 서버로 덮음)."""
        if a.target == "bridge" and a.verb == "start" and a.net == "real" and not a.confirmed:
            return False, REAL_UNCONFIRMED
        if (a.target == "fleet" and a.verb == "start" and not a.confirmed
                and choice_of(a).real_devices()):
            return False, REAL_DEVICES_UNCONFIRMED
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
