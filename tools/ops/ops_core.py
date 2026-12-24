"""운영 화면의 판단. 명령을 실행하지 않는 순수 함수와 자료형만 둔다.

ROS를 import하지 않으므로 ROS 없이 시험한다(tools/ops/test).
설계: docs/superpowers/specs/2026-12-22-lan-container-operations-design.md 2장 · 4장
계획: docs/superpowers/plans/2026-12-22-ops-screen.md Task 4
"""
from __future__ import annotations

import sys
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path

# 주행 관제 실행 창의 판단 코드(tools/run)를 그대로 쓴다. PYTHONPATH 없이 띄워도 찾게 한다
_RUN_DIR = str(Path(__file__).resolve().parents[1] / "run")
if _RUN_DIR not in sys.path:
    sys.path.insert(0, _RUN_DIR)

from fleet_launcher_core import (  # noqa: E402
    DEVICE_KEYS,
    DEVICE_LABELS,
    ESTOP_PORT,
    PODES,
    Choice,
    Status,
    action_names,
    check_server,
)

OPS_HOST = "127.0.0.1"
OPS_PORT = 50001   # 로그 서버 8090과 겹치지 않게(사용자 12-22)
ALLOWED_HOSTS = frozenset({f"127.0.0.1:{OPS_PORT}", f"localhost:{OPS_PORT}"})
ALLOWED_ORIGINS = frozenset({f"http://{h}" for h in ALLOWED_HOSTS})
BRIDGE_PORT = 8000
POLL_S = 5
LOG_TAIL = 200
BRIDGE_CONTAINER = "iponic-bridge-bridge-1"
FLEET_CONTAINER = "iponic-fleet-fleet-1"
CENTRAL_CONTAINER = "iponic-fleet-central-1"
DB_VOLUME = "ifp_orderdb_data"

_SAFE_METHODS = frozenset({"GET", "HEAD"})
NETS = ("local", "real")
_TARGETS = {"db": ("start", "stop"), "bridge": ("start", "stop"),
            "fleet": ("start", "stop"), "central": ("start", "stop")}
_BODY_KEYS = frozenset({"target", "verb", "net", "confirmed", "server", "devices"})
_DEVICE_VALUES = ("mock", "real")
# 실물 장치 이름(fleet_docker.sh의 확인 질문과 같은 글)
REAL_NAMES = dict(zip(DEVICE_KEYS, ("Pode1", "Pode2", "Pode3", "작업셀 팔(Phody)", "출고 팔(Phony)"),
                      strict=True))
# 컨테이너가 살아 있는 상태(이상 · 끄는 중 포함). 꺼짐 · 확인 불가 · 외부 실행은 아님
_RUNNING_FLEET = (Status.ON.value, Status.STARTING.value, Status.STOPPING.value, Status.FAULT.value)
_NAMES = {"bridge": "브리지", "central": "주문 처리(central)", "fleet": "주행 관제"}

BAD_HOST = "허용되지 않은 주소입니다"
BAD_REQUEST = "허용되지 않은 요청입니다"
BAD_ACTION = "허용되지 않은 조작입니다"
NEED_NET = "망(local · real)을 고르세요"

# bridge_docker.sh bd_confirm_real의 두 줄과 같은 글(설계 2장 "실물 망 확인 질문")
REAL_WARNING = ("실물 망(도메인 {domain}, 서버 {server})에 붙습니다.\n"
                "학원 망에서 켜면 진짜 브리지와 같은 이름의 서비스가 하나 더 생겨 "
                "주문 보고가 이 PC의 DB로 갈 수 있습니다. 계속할까요?")
NO_ANSWER_STOP = "브리지가 응답하지 않습니다. 그래도 끌까요?"
REAL_DEVICES_QUESTION = "실물 장치를 움직입니다: {names}. 계속할까요?"
FLEET_STOP_NO_ANSWER = "브리지가 응답하지 않아 운반 중인지 모릅니다. 그래도 끌까요?"
CENTRAL_NOT_RUNNING = "주문 처리(central)가 실행 중이 아니라 주문이 흐르지 않습니다"
RUN_BLOCK = "서비스가 실행 중입니다(RUN). 관리자 화면에서 [서비스 정지]를 먼저 누르세요"
SAME_NET = "이미 켜진 {name}({net})와 망 · 주소가 다릅니다. 같은 망 · 주소로 켜세요"


class Health(Enum):
    RUNNING = "켜짐"
    STOPPED = "꺼짐"
    EXTERNAL = "외부 실행"
    UNKNOWN = "확인 불가"


@dataclass(frozen=True)
class DbState:
    health: Health
    ready: bool | None
    others: tuple[str, ...] = ()   # 같은 볼륨을 쓰는 compose 밖 컨테이너 이름


@dataclass(frozen=True)
class BridgeState:
    health: Health                 # 컨테이너 기준. 호스트 tmux 브리지만 있으면 EXTERNAL
    net: str | None                # 컨테이너의 IPONIC_NET
    external: tuple[str, ...]      # 호스트 브리지의 tmux 세션 이름 또는 "프로세스 <pid>"
    port_busy: bool | None         # 8000을 누가 듣는가, None = 못 읽음
    work_state: dict | None        # /api/snapshot?view=admin 의 work_state, None = 응답 없음
    server: str | None = None      # 컨테이너 IPONIC_FLEET_DS(real일 때)


@dataclass(frozen=True)
class FleetState:
    status: str                    # fleet_launcher_core.Status 값 글 또는 Health.UNKNOWN.value
    external: tuple[str, ...]
    last_choice: Choice | None     # 실행 창이 남긴 마지막 선택(실행 중인 값과 다를 수 있음)
    net: str | None = None
    server: str | None = None
    running: Choice | None = None  # 컨테이너가 도는 값(서버 칸 포함)


@dataclass(frozen=True)
class CentralState:
    health: Health
    net: str | None
    server: str | None
    external: tuple[str, ...]


_NO_CENTRAL = CentralState(Health.UNKNOWN, None, None, ())


@dataclass(frozen=True)
class OpsState:
    db: DbState
    bridge: BridgeState
    fleet: FleetState
    ds_addr: str
    ds_ok: bool | None
    read_at: float
    central: CentralState = field(default_factory=lambda: _NO_CENTRAL)
    ds_locked: bool = False
    estop_port_busy: bool | None = None   # 8100, None = 못 읽음


@dataclass(frozen=True)
class Action:
    target: str
    verb: str
    net: str | None = None
    confirmed: bool = False
    server: str | None = None
    devices: tuple[tuple[str, str], ...] | None = None   # DEVICE_KEYS 순서, 값 "mock" | "real"


def choice_of(a: Action) -> Choice:
    """조작의 장치 · 서버 칸 → 실행 창과 같은 Choice(devices가 없으면 모두 목업)."""
    mocks = {k: v != "real" for k, v in (a.devices or ())}
    return Choice(**{f"{k}_mock": mocks.get(k, True) for k in DEVICE_KEYS}, server=a.server or "")


def request_refusal(method: str, host: str | None, origin: str | None) -> str | None:
    """요청을 거절할 까닭. Host는 늘, Origin은 상태를 바꾸는 요청에서 본다(설계 2장)."""
    if host not in ALLOWED_HOSTS:
        return BAD_HOST
    if method.upper() not in _SAFE_METHODS and origin not in ALLOWED_ORIGINS:
        return BAD_REQUEST
    return None


def _parse_devices(devices: object) -> tuple[tuple[str, str], ...] | None:
    if not isinstance(devices, Mapping) or set(devices) != set(DEVICE_KEYS):
        return None
    if any(devices[k] not in _DEVICE_VALUES for k in DEVICE_KEYS):
        return None
    return tuple((k, devices[k]) for k in DEVICE_KEYS)


def parse_action(body: object) -> tuple[Action | None, str | None]:
    """POST 본문 → 허용 목록 안의 조작. 목록 밖이면 (None, 까닭)."""
    if not isinstance(body, Mapping) or not set(body) <= _BODY_KEYS:
        return None, BAD_ACTION
    target, verb, net = body.get("target"), body.get("verb"), body.get("net")
    confirmed = body.get("confirmed", False)
    server, devices = body.get("server"), body.get("devices")
    if target not in _TARGETS or verb not in _TARGETS[target] or not isinstance(confirmed, bool):
        return None, BAD_ACTION
    needs_net = verb == "start" and target != "db"
    if not needs_net:
        if net is not None or server is not None or devices is not None:
            return None, BAD_ACTION
        return Action(target, verb, None, confirmed), None
    if net is None:
        return None, NEED_NET
    if net not in NETS:
        return None, BAD_ACTION
    if net == "local":
        if server is not None:
            return None, BAD_ACTION
    else:
        if server is not None and not isinstance(server, str):
            return None, BAD_ACTION
        server, err = check_server(server or "")
        if err:
            return None, err
    parsed = None
    if target == "fleet":
        parsed = _parse_devices(devices)
        if parsed is None:
            return None, BAD_ACTION
    elif devices is not None:
        return None, BAD_ACTION
    return Action(target, verb, net, confirmed, server, parsed), None


def _net_name(net: str | None, server: str | None) -> str:
    return "개인 망" if net == "local" else f"실물 망 {server}"


def same_net_reasons(target: str, net: str, server: str | None, s: OpsState) -> list[str]:
    """이미 켜진 다른 컨테이너와 망 · 주소가 다르면 컨테이너마다 까닭 하나(설계 6-3)."""
    running = {
        "bridge": (s.bridge.health is Health.RUNNING, s.bridge.net, s.bridge.server),
        "central": (s.central.health is Health.RUNNING, s.central.net, s.central.server),
        "fleet": (s.fleet.status in _RUNNING_FLEET, s.fleet.net, s.fleet.server),
    }
    reasons = []
    for name, (on, other_net, other_server) in running.items():
        if name == target or not on or other_net is None:
            continue
        if other_net != net or (net == "real" and other_server != server):
            reasons.append(SAME_NET.format(name=_NAMES[name], net=_net_name(other_net, other_server)))
    return reasons


def _bridge_in_use(b: BridgeState) -> bool:
    return b.health in (Health.RUNNING, Health.EXTERNAL) or bool(b.external)


def _db_start(s: OpsState, secrets_present: bool) -> list[str]:
    if s.db.health is Health.RUNNING:
        return ["DB가 이미 켜져 있습니다"]
    if s.db.health is Health.UNKNOWN:
        return ["DB 상태를 확인하지 못했습니다"]
    reasons = []
    if not secrets_present:
        reasons.append("DB 비밀번호 파일이 없습니다. bash tools/db/setup_db_secrets.sh를 먼저 돌리세요")
    if s.db.others:
        reasons.append(f"볼륨 {DB_VOLUME}를 다른 컨테이너({', '.join(s.db.others)})가 쓰고 있습니다")
    return reasons


def _db_stop(s: OpsState) -> list[str]:
    if s.db.health is not Health.RUNNING:
        return ["DB가 켜져 있지 않습니다"]
    if s.bridge.health is Health.UNKNOWN:
        return ["브리지 상태를 확인하지 못해 DB를 끄지 않습니다"]
    if _bridge_in_use(s.bridge):
        return ["브리지가 DB를 쓰고 있습니다. 브리지를 먼저 끄세요"]
    return []


DOMAIN_MISSING = "운영 화면을 띄운 셸에 IPONIC_MY_DOMAIN이 없습니다"
DOMAIN_BAD = "운영 화면을 띄운 셸의 IPONIC_MY_DOMAIN은 0 ~ 101의 정수이고 6이 아니어야 합니다"


def _domain_reasons(env: Mapping[str, str]) -> list[str]:
    """local 시작: 진입 스크립트와 같은 규칙(앞의 0을 뗀 정수 0 ~ 101, 6 아님)."""
    raw = env.get("IPONIC_MY_DOMAIN")
    if not raw:
        return [DOMAIN_MISSING]
    if not (raw.isascii() and raw.isdigit()):
        return [DOMAIN_BAD]
    d = int(raw.lstrip("0") or "0")
    return [DOMAIN_BAD] if d > 101 or d == 6 else []


def _bridge_start(a: Action, s: OpsState, env: Mapping[str, str]) -> list[str]:
    b = s.bridge
    if b.health is Health.RUNNING:
        return ["브리지가 이미 켜져 있습니다"]
    if b.health is Health.UNKNOWN:
        return ["브리지 상태를 확인하지 못했습니다"]
    if b.external or b.health is Health.EXTERNAL:
        where = ", ".join(b.external) or "외부 실행"
        return [f"호스트에서 띄운 브리지가 돌고 있습니다({where}). 그 세션을 먼저 끄세요"]
    reasons = []
    if b.port_busy is None:
        reasons.append(f"웹 포트 {BRIDGE_PORT}을 확인하지 못했습니다")
    elif b.port_busy:
        reasons.append(f"웹 포트 {BRIDGE_PORT}을 다른 프로그램이 쓰고 있습니다")
    if s.db.health is not Health.RUNNING or s.db.ready is not True:
        reasons.append("DB가 응답하지 않습니다. DB를 먼저 켜세요")
    if not env.get("IPONIC_DB_DSN"):
        reasons.append("운영 화면을 띄운 셸에 IPONIC_DB_DSN이 없습니다")
    if a.net == "local":
        reasons += _domain_reasons(env)
    reasons += same_net_reasons("bridge", a.net, a.server, s)
    return reasons


def _run_block(b: BridgeState) -> list[str]:
    if (b.work_state or {}).get("run_mode") == "RUN":
        return [RUN_BLOCK]
    return []


def _fleet_start(a: Action, s: OpsState, env: Mapping[str, str]) -> list[str]:
    f = s.fleet
    if f.status in _RUNNING_FLEET:
        return ["주행 관제가 이미 켜져 있습니다"]
    if f.status == Health.UNKNOWN.value:
        return ["주행 관제 상태를 확인하지 못했습니다"]
    if f.external or f.status == Health.EXTERNAL.value:
        where = ", ".join(f.external) or "외부 실행"
        return [f"호스트에서 띄운 주행 관제가 돌고 있습니다({where}). 그 세션을 먼저 끄세요"]
    reasons = []
    if s.estop_port_busy is None:
        reasons.append(f"비상정지 포트 {ESTOP_PORT}을 확인하지 못했습니다")
    elif s.estop_port_busy:
        reasons.append(f"비상정지 포트 {ESTOP_PORT}을 다른 프로그램이 쓰고 있습니다")
    if a.net == "local":
        reasons += _domain_reasons(env)
        real = choice_of(a).real_devices()
        if real:
            names = ", ".join(REAL_NAMES[k] for k in real)
            reasons.append(f"개인 망(local)에서는 실물 장치를 쓸 수 없습니다({names})")
    reasons += same_net_reasons("fleet", a.net, a.server, s)
    return reasons


def _central_start(a: Action, s: OpsState, env: Mapping[str, str]) -> list[str]:
    c = s.central
    if c.health is Health.RUNNING:
        return ["주문 처리(central)가 이미 켜져 있습니다"]
    if c.health is Health.UNKNOWN:
        return ["주문 처리(central) 상태를 확인하지 못했습니다"]
    if c.external or c.health is Health.EXTERNAL:
        where = ", ".join(c.external) or "외부 실행"
        return [f"호스트에서 띄운 주문 처리(central)가 돌고 있습니다({where}). 그 세션을 먼저 끄세요"]
    reasons = []
    if a.net == "local":
        reasons += _domain_reasons(env)
    reasons += same_net_reasons("central", a.net, a.server, s)
    return reasons


def _fleet_stop(s: OpsState) -> list[str]:
    f = s.fleet
    if f.status == Health.EXTERNAL.value:
        return ["호스트에서 띄운 주행 관제는 운영 화면에서 끄지 않습니다"]
    if f.status == Health.UNKNOWN.value:
        return ["주행 관제 상태를 확인하지 못했습니다"]
    if f.status == Status.OFF.value:
        return ["주행 관제 컨테이너가 켜져 있지 않습니다"]
    return _run_block(s.bridge)


def _central_stop(s: OpsState) -> list[str]:
    c = s.central
    if c.health is Health.EXTERNAL:
        return ["호스트에서 띄운 주문 처리(central)는 운영 화면에서 끄지 않습니다"]
    if c.health is Health.UNKNOWN:
        return ["주문 처리(central) 상태를 확인하지 못했습니다"]
    if c.health is not Health.RUNNING:
        return ["주문 처리(central) 컨테이너가 켜져 있지 않습니다"]
    return _run_block(s.bridge)


def _bridge_stop(s: OpsState) -> list[str]:
    b = s.bridge
    if b.health is Health.EXTERNAL:
        return ["호스트에서 띄운 브리지는 운영 화면에서 끄지 않습니다"]
    if b.health is Health.UNKNOWN:
        return ["브리지 상태를 확인하지 못했습니다"]
    if b.health is not Health.RUNNING:
        return ["브리지 컨테이너가 켜져 있지 않습니다"]
    return _run_block(b)


def blockers(a: Action, s: OpsState, env: Mapping[str, str],
             secrets_present: bool) -> tuple[list[str], str | None]:
    """(막는 까닭 목록, 확인 질문). 까닭이 있으면 질문은 None. 까닭은 여럿이면 모두 돌려준다."""
    if a.target == "db":
        reasons = _db_start(s, secrets_present) if a.verb == "start" else _db_stop(s)
        return reasons, None
    if a.verb == "start":
        reasons = {"bridge": _bridge_start, "fleet": _fleet_start,
                   "central": _central_start}[a.target](a, s, env)
        if reasons or a.confirmed:
            return reasons, None
        if a.target == "bridge" and a.net == "real":
            domain = env.get("FLEET_DOMAIN_ID") or "6"
            return [], REAL_WARNING.format(domain=domain, server=a.server)
        if a.target == "fleet":
            real = choice_of(a).real_devices()
            if real:
                return [], REAL_DEVICES_QUESTION.format(names=", ".join(REAL_NAMES[k] for k in real))
        return [], None
    reasons = {"bridge": _bridge_stop, "fleet": _fleet_stop, "central": _central_stop}[a.target]
    reasons = reasons(s)
    if reasons or s.bridge.work_state is not None or a.confirmed:
        return reasons, None
    return [], NO_ANSWER_STOP if a.target == "bridge" else FLEET_STOP_NO_ANSWER


DOCK_TAKEN = ("{label}의 도킹이 이미 망에 보입니다. 로봇이 PC 도킹 모드로 시작되지 않았습니다. "
              "로봇을 PC 도킹 모드(DOCK_STUB=1)로 다시 시작한 뒤 켜세요")


def dock_taken(services: set[str], c: Choice) -> list[str]:
    """실물로 고른 Pode의 도킹(/podeN/dock 액션 서버)이 켜기 전에 이미 보이면 막는 까닭(설계 6-4, v0.4).

    컨테이너는 실물 Pode마다 PC 도킹 노드를 띄워 /podeN/dock을 맡는다. 로봇이 PC 도킹 모드(DOCK_STUB=1)면
    로봇 쪽 도킹 서버는 /podeN/dock_fsm으로 비켜 있으므로, /podeN/dock이 보이면 도킹 서버가 둘이 된다.
    실행 창(로봇 쪽 도킹을 씀)의 망 검사 network_verdict에는 넣지 않는다.
    """
    actions = action_names(services)
    mocks = c.mocks()
    return [DOCK_TAKEN.format(label=DEVICE_LABELS[p]) for p in PODES
            if not mocks[p] and f"/{p}/dock" in actions]


def start_notes(a: Action, s: OpsState) -> list[str]:
    """막지 않는 알림(설계 6-4)."""
    if a.target == "fleet" and a.verb == "start" and s.central.health is not Health.RUNNING:
        return [CENTRAL_NOT_RUNNING]
    return []


def _plain(value: object) -> object:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def state_json(s: OpsState) -> dict:
    """화면에 보내는 상태(JSON으로 바꿀 수 있는 값만)."""
    return {
        "db": _plain(asdict(s.db)),
        "bridge": _plain(asdict(s.bridge)),
        "fleet": _plain(asdict(s.fleet)),
        "central": _plain(asdict(s.central)),
        "ds": {"addr": s.ds_addr, "ok": s.ds_ok, "locked": s.ds_locked},
        "read_at": s.read_at,
    }


def history_record(a: Action, ok: bool, detail: str, user: str, now: float) -> dict:
    """조작 이력 한 줄. 환경 변수 · 접속 값은 넣지 않는다(설계 2장 "조작 이력")."""
    return {
        "at": datetime.fromtimestamp(now).astimezone().isoformat(timespec="seconds"),
        "user": user,
        "target": a.target,
        "verb": a.verb,
        "net": a.net,
        "server": a.server,
        "devices": dict(a.devices) if a.devices else None,
        "ok": ok,
        "detail": detail,
    }
