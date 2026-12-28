"""운영 화면의 판단. 명령을 실행하지 않는 순수 함수와 자료형만 둔다.

ROS를 import하지 않으므로 ROS 없이 시험한다(tools/ops/test).
설계: docs/superpowers/specs/2026-12-22-lan-container-operations-design.md 2장 · 4장
계획: docs/superpowers/plans/2026-12-22-ops-screen.md Task 4
"""
from __future__ import annotations

import re
import sys
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from urllib.parse import urlsplit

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
            "fleet": ("start", "stop"), "central": ("start", "stop"),
            "pode": ("start", "check", "restart", "stop")}
_BODY_KEYS = frozenset({"target", "verb", "net", "confirmed", "server", "devices", "rl"})
# pode 조작은 망(net) · 장치 칸을 받지 않고 조작마다 받는 칸이 다르다(설계 2026-12-24 5-1)
_PODE_START_KEYS = frozenset({"target", "verb", "confirmed", "server", "pc_ip", "memo", "podes"})
_PODE_KEYS = {"start": _PODE_START_KEYS, "check": _PODE_START_KEYS,
              "restart": frozenset({"target", "verb", "robot"}),
              "stop": frozenset({"target", "verb", "confirmed"})}
_PODE_INPUT_KEYS = frozenset({"host", "home", "spot", "bag", "camera"})
_DEVICE_VALUES = ("mock", "real")
# 고래밥(RL) 처리(설계 2026-12-25-ops-rl-and-map 4-1). fleet_docker.sh --rl과 같은 값
RL_VALUES = ("off", "mock", "real")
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
NO_ANSWER_STOP = "브리지가 응답하지 않습니다. 비상정지도 함께 꺼집니다. 그래도 끌까요?"
BRIDGE_STOP_QUESTION = "브리지를 끕니다. 비상정지도 함께 꺼집니다"
REAL_DEVICES = "실물 장치를 움직입니다: {names}"
FLEET_STOP_NO_ANSWER = "브리지가 응답하지 않아 운반 중인지 모릅니다. 그래도 끌까요?"
CENTRAL_NOT_RUNNING = "주문 처리(central)가 실행 중이 아니라 주문이 흐르지 않습니다"
RUN_BLOCK = "서비스가 실행 중입니다(RUN). 관리자 화면에서 [서비스 정지]를 먼저 누르세요"
SAME_NET = "이미 켜진 {name}({net})와 망 · 주소가 다릅니다. 같은 망 · 주소로 켜세요"
# 출고 자리의 실물 팔은 하나라 RL을 켜면 출고 교환은 가짜 출고 팔(사람이 바구니 교환)이 맡는다(사용자 12-25)
RL_PHONY_REAL = "고래밥(RL) 처리를 켜면 출고 팔(Phony)은 목업만 씁니다"
RL_LOCAL_REAL = "개인 망(local)에서는 고래밥 실물 세우기를 쓸 수 없습니다"
RL_REAL_NOTE = "고래밥 실물 세우기: 세우기 노드는 따로 켜야 하고, 출고 팔 바구니 교환은 사람이 합니다"

# ---- 비상정지를 브리지와 함께(설계 docs/superpowers/specs/2026-12-28-estop-with-bridge-design.md) ----

ESTOP_START_S = 30   # 브리지 컨테이너를 켠 뒤 이 시간이 지나도 값이 없으면 꺼짐으로 본다
ESTOP_EXTERNAL = "호스트에서 띄운 비상정지가 돌고 있습니다({where}). 그 세션을 먼저 끄세요"
ESTOP_SEEN = "망에 이미 비상정지가 떠 있습니다(다른 PC일 수 있음). 먼저 그쪽을 끄세요"
ESTOP_NOT_ON = "비상정지가 켜져 있지 않습니다. 브리지를 먼저 켜세요"
ESTOP_NOT_READY = "비상정지가 아직 준비되지 않았습니다. 잠시 뒤 다시 누르세요"
ESTOP_PORT_BAD = "운영 화면을 띄운 셸의 IPONIC_ESTOP_PORT는 1 ~ 65535의 정수여야 합니다"
FLEET_STILL_ON = "주행 관제가 켜져 있습니다. 주행 관제를 먼저 끄세요"
FLEET_UNKNOWN_BRIDGE_STOP = "주행 관제 상태를 확인하지 못해 브리지를 끄지 않습니다"
ESTOP_GONE = ("비상정지가 꺼졌습니다. 관리자 화면 [비상정지]가 동작하지 않습니다. "
              "주행 관제를 끄고 브리지부터 다시 켜세요")
ESTOP_URL_EMPTY = "관리자 화면 [비상정지] 주소가 없습니다. 브리지를 운영 화면에서 다시 켜세요"
ESTOP_URL_LOCAL = "[비상정지] 주소가 이 PC 안 주소입니다. 다른 PC의 관리자 화면에서는 동작하지 않습니다"
ESTOP_FAULT = "비상정지가 꺼져 있습니다(이상)"
_ROUTE_SRC_RE = re.compile(r"\bsrc ([0-9]{1,3}(?:\.[0-9]{1,3}){3})\b")

# ---- Pode 연결 준비(설계 docs/superpowers/specs/2026-12-24-pode-connect-design.md 4-3 · 5-2) ----

SPOTS = {"P-1": (0.12, 0.10), "P-2": (0.38, 0.10), "P-3": (0.64, 0.10)}
SPOT_YAW = 1.5708
DEFAULT_SPOTS = {"pode1": "P-2", "pode2": "P-1", "pode3": "P-3"}
CONSENT_PHRASE = "준비 안 된 Pode 확인"
# pode_connect.sh가 session.env에서 받는 모양과 같다(fullmatch로 씀)
_HOST_RE = re.compile(r"[a-z_][a-z0-9_-]*@[0-9]{1,3}(\.[0-9]{1,3}){3}")
_HOME_RE = re.compile(r"(/[A-Za-z0-9._/-]+)?")
_IPV4_RE = re.compile(r"[0-9]{1,3}(\.[0-9]{1,3}){3}")
_MEMO_RE = re.compile(r"[A-Za-z0-9_-]{1,20}")
BAD_POD_HOST = "로봇 주소는 사용자@IPv4 모양이어야 합니다"
BAD_POD_HOME = "Pode HOME은 비우거나 /로 시작하는 경로(영문 · 숫자 · ._/-)여야 합니다"
BAD_PC_IP = "영상 받을 PC 주소를 IPv4 모양으로 넣으세요"
BAD_MEMO = "메모는 영문 · 숫자 · _-만 20자까지입니다"
NO_PODE = "Pode를 하나 이상 고르세요"
SESSION_EXISTS = "지금 세션을 먼저 정지하세요"
NO_SESSION = "지금 세션이 없습니다"
NOT_IN_SESSION = "{label}{josa} 지금 세션에 없습니다"
FLEET_ON = "로봇을 먼저 띄운 뒤 주행 관제를 켜야 합니다. 주행 관제를 끄고 {what}하세요"
FLEET_UNKNOWN = "주행 관제 상태를 확인하지 못했습니다"
SAME_SPOT = "{names}의 시작 자리가 같습니다({spot}). 자리를 다르게 고르세요"
PODE_QUESTION = "실물 로봇을 띄웁니다: {names}. 계속할까요?"
FLEET_LOSES_PODE = "주행 관제가 켜져 있습니다. 로봇을 내리면 주행 관제가 로봇을 잃습니다. 그래도 내릴까요?"
NO_READY_PODE = "준비된 Pode가 없습니다. Pode 연결이 끝난 뒤 켜세요"
STALE_CONSENT = ("Pode 연결이 멈춰 표시된 준비 상태는 마지막으로 확인한 것이며, 더는 지켜보지 않습니다. "
                 "실패한 Pode는 [다시 시작]하거나 주행 관제에서 목업으로 고르세요.")
CONSENT_GUIDE = ("준비 안 된 Pode는 주행 관제가 위치를 받지 못해 바구니 확인 대기에 걸리거나, "
                 "비상정지를 따르지 않을 수 있습니다. 도킹 실패가 발생할 수 있습니다. "
                 "준비된 Pode로만 운영하려면 나머지를 주행 관제에서 목업으로 고르세요.")
UNCONNECTED_NOTE = "{label}{josa} 이 화면에서 연결하지 않았습니다. 따로 띄웠다면 무시하세요"
_STEP_NAMES = {"ssh": "SSH 확인", "deploy": "배포판 확인", "overlap": "겹침 확인", "bag": "bag 녹화",
               "start": "주행 프로그램 시작", "ready": "READY", "status": "상태 확인",
               "camera": "카메라 송출", "watch": "지켜보기"}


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
    estop: bool | None = None      # 컨테이너 자손에 estop_node가 있나, None = 못 읽음 · 컨테이너 없음
    estop_external: tuple[str, ...] = ()   # 컨테이너 자손이 아닌 estop_node의 주인
    estop_url: str | None = None   # 스냅샷 estop_url, None = 스냅샷 못 읽음
    arm_ship: dict | None = None   # 스냅샷 robots의 arm_ship 줄, None = 줄 없음 · 못 읽음
    age_s: float | None = None     # 컨테이너가 시작된 지 몇 초


@dataclass(frozen=True)
class FleetState:
    status: str                    # fleet_launcher_core.Status 값 글 또는 Health.UNKNOWN.value
    external: tuple[str, ...]
    last_choice: Choice | None     # 실행 창이 남긴 마지막 선택(실행 중인 값과 다를 수 있음)
    net: str | None = None
    server: str | None = None
    running: Choice | None = None  # 컨테이너가 도는 값(서버 칸 포함)
    rl: str | None = None          # 컨테이너의 고래밥(RL) 처리 RL_VALUES 중 하나. 꺼져 있으면 None


@dataclass(frozen=True)
class CentralState:
    health: Health
    net: str | None
    server: str | None
    external: tuple[str, ...]


_NO_CENTRAL = CentralState(Health.UNKNOWN, None, None, ())


@dataclass(frozen=True)
class PodeInput:
    host: str       # 사용자@IPv4
    home: str       # 비우면 로봇 계정의 원래 홈(정규판)
    spot: str       # SPOTS의 키
    bag: bool
    camera: bool


@dataclass(frozen=True)
class PodeState:
    """Pode 연결 세션 폴더에서 읽은 값."""
    session: str | None
    phase: str | None              # checking · connecting · ready · stopping · stopped · failed
    runner_alive: bool
    waiting: str | None
    # (pode, <podeN>.state의 키와 값). 세션이 고른 Pode는 상태 파일이 아직 없어도 빈 dict로 넣어야
    # 주행 관제를 켤 때 '준비 안 된 Pode'로 센다
    robots: tuple[tuple[str, dict], ...]
    created: float | None = None   # session.env를 쓴 시각


_NO_PODE_STATE = PodeState(None, None, False, None, ())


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
    estop_port_busy: bool | None = None   # 브리지가 꺼져 있을 때 셸의 비상정지 포트(IPONIC_ESTOP_PORT, 기본 8100), None = 못 읽음
    pode: PodeState = field(default_factory=lambda: _NO_PODE_STATE)


@dataclass(frozen=True)
class Action:
    target: str
    verb: str
    net: str | None = None
    confirmed: bool = False
    server: str | None = None
    devices: tuple[tuple[str, str], ...] | None = None   # DEVICE_KEYS 순서, 값 "mock" | "real"
    podes: tuple[tuple[str, PodeInput], ...] | None = None   # pode start · check, PODES 순서
    pc_ip: str | None = None       # 영상 받을 PC
    memo: str | None = None
    robot: str | None = None       # pode restart 대상
    consent: str | None = None     # 주행 관제 켜기의 입력 문구
    rl: str = "off"                # 주행 관제 켜기의 고래밥(RL) 처리, RL_VALUES 중 하나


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


def _matches(pattern: re.Pattern, value: object) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _parse_podes(podes: object) -> tuple[tuple[tuple[str, PodeInput], ...] | None, str | None]:
    if not isinstance(podes, Mapping) or not set(podes) <= set(PODES):
        return None, BAD_ACTION
    if not podes:
        return None, NO_PODE
    out = []
    for pode in PODES:
        if pode not in podes:
            continue
        v = podes[pode]
        if not isinstance(v, Mapping) or set(v) != _PODE_INPUT_KEYS:
            return None, BAD_ACTION
        if not _matches(_HOST_RE, v["host"]):
            return None, BAD_POD_HOST
        if not _matches(_HOME_RE, v["home"]):
            return None, BAD_POD_HOME
        if not (isinstance(v["spot"], str) and v["spot"] in SPOTS
                and isinstance(v["bag"], bool) and isinstance(v["camera"], bool)):
            return None, BAD_ACTION
        out.append((pode, PodeInput(v["host"], v["home"], v["spot"], v["bag"], v["camera"])))
    return tuple(out), None


def _parse_pode(body: Mapping) -> tuple[Action | None, str | None]:
    verb = body.get("verb")
    confirmed = body.get("confirmed", False)
    if verb not in _TARGETS["pode"] or not set(body) <= _PODE_KEYS[verb] or not isinstance(confirmed, bool):
        return None, BAD_ACTION
    if verb == "stop":
        return Action("pode", verb, confirmed=confirmed), None
    if verb == "restart":
        robot = body.get("robot")
        return (Action("pode", verb, robot=robot), None) if robot in PODES else (None, BAD_ACTION)
    server = body.get("server")
    if server is not None and not isinstance(server, str):
        return None, BAD_ACTION
    server, err = check_server(server or "")
    if err:
        return None, err
    podes, err = _parse_podes(body.get("podes"))
    if err:
        return None, err
    pc_ip = body.get("pc_ip", "")
    if pc_ip == "":   # 칸이 없거나 빈 글만 '주소 없음'. 카메라를 켜면 필요하다
        if any(p.camera for _, p in podes):
            return None, BAD_PC_IP
        pc_ip = None
    elif not _matches(_IPV4_RE, pc_ip):
        return None, BAD_PC_IP
    memo = body.get("memo")
    if memo == "":
        memo = None
    if memo is not None and not _matches(_MEMO_RE, memo):
        return None, BAD_MEMO
    return Action("pode", verb, confirmed=confirmed, server=server, podes=podes,
                  pc_ip=pc_ip, memo=memo), None


def parse_action(body: object) -> tuple[Action | None, str | None]:
    """POST 본문 → 허용 목록 안의 조작. 목록 밖이면 (None, 까닭)."""
    if not isinstance(body, Mapping):
        return None, BAD_ACTION
    if body.get("target") == "pode":
        return _parse_pode(body)
    consent = None
    if "consent" in body:
        # 동의 문구는 주행 관제 켜기에서만 받는다
        consent = body["consent"]
        if body.get("target") != "fleet" or body.get("verb") != "start" or not isinstance(consent, str):
            return None, BAD_ACTION
    if not set(body) <= _BODY_KEYS | {"consent"}:
        return None, BAD_ACTION
    target, verb, net = body.get("target"), body.get("verb"), body.get("net")
    confirmed = body.get("confirmed", False)
    server, devices = body.get("server"), body.get("devices")
    if target not in _TARGETS or verb not in _TARGETS[target] or not isinstance(confirmed, bool):
        return None, BAD_ACTION
    rl = "off"
    if "rl" in body:
        # 고래밥(RL) 처리는 주행 관제 켜기에서만 받는다
        rl = body["rl"]
        if target != "fleet" or verb != "start" or not isinstance(rl, str) or rl not in RL_VALUES:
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
        if rl != "off" and dict(parsed)["phony"] == "real":
            return None, RL_PHONY_REAL
    elif devices is not None:
        return None, BAD_ACTION
    # 문구 동의는 실물 장치 확인 질문을 겸하므로 실행 단계까지 확인 값이 넘어가게 한다
    confirmed = confirmed or consent == CONSENT_PHRASE
    return Action(target, verb, net, confirmed, server, parsed, consent=consent, rl=rl), None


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


def estop_port(env: Mapping[str, str]) -> int | None:
    """셸의 IPONIC_ESTOP_PORT. 비었으면 기본 포트, 1 ~ 65535 정수가 아니면 None."""
    raw = env.get("IPONIC_ESTOP_PORT")
    if not raw:
        return ESTOP_PORT
    if not (raw.isascii() and raw.isdigit()):
        return None
    port = int(raw)
    return port if 1 <= port <= 65535 else None


def estop_url_for(net: str, src: str | None, port: int) -> str | None:
    """브리지에 넘길 [비상정지] 주소. real에서 이 PC의 주소를 모르면 None."""
    host = "127.0.0.1" if net == "local" else src
    return f"http://{host}:{port}/estop" if host else None


def route_src(text: str) -> str | None:
    """`ip route get` 출력의 src 주소."""
    m = _ROUTE_SRC_RE.search(text)
    return m.group(1) if m else None


def shell_has_estop_url(env: Mapping[str, str]) -> bool:
    return "estop_url:=" in env.get("IPONIC_BRIDGE_ARGS", "")


def estop_readiness(b: BridgeState) -> str | None:
    """브리지 줄의 비상정지 표시. 브리지가 켜져 있지 않으면 None."""
    if b.health is not Health.RUNNING:
        return None
    if b.work_state is None:
        return "확인 못 함"
    # 브리지는 마지막 /safety/estop 값을 계속 들고 있으므로 값보다 프로세스를 먼저 본다(None = 못 읽음은 값으로 판단)
    if b.estop is False:
        return "꺼짐"
    estop = b.work_state.get("estop")
    if isinstance(estop, dict) and isinstance(estop.get("active"), bool):
        return "준비됨"
    if b.age_s is not None and b.age_s >= ESTOP_START_S:
        return "꺼짐"
    return "준비 중"


def _url_host(url: str) -> str | None:
    """주소의 호스트. 모양이 틀린 주소는 None(상태 화면이 예외로 죽지 않게)."""
    try:
        return urlsplit(url).hostname
    except ValueError:
        return None


def bridge_notes(s: OpsState) -> list[str]:
    """브리지 줄의 알림(막지 않음)."""
    b = s.bridge
    notes = [ESTOP_FAULT] if estop_readiness(b) == "꺼짐" else []
    if b.health is Health.STOPPED and s.fleet.status in _RUNNING_FLEET:
        notes.append(ESTOP_GONE)
    if b.health is Health.RUNNING and b.estop_url is not None:
        if b.estop_url == "":
            notes.append(ESTOP_URL_EMPTY)
        elif b.net == "real" and _url_host(b.estop_url) in ("127.0.0.1", "localhost"):
            notes.append(ESTOP_URL_LOCAL)
    return notes


def stand_text(s: OpsState) -> str | None:
    """세우기 노드 연결 표시. 주행 관제가 켜져 있고 고래밥이 real일 때만."""
    if s.fleet.status not in _RUNNING_FLEET or s.fleet.rl != "real":
        return None
    arm = s.bridge.arm_ship
    if s.bridge.work_state is None or arm is None:
        return "세우기 노드 상태 모름"
    if arm.get("fault") == "COMM_LOST":
        return "세우기 노드 연결 안 됨"
    return f"세우기 노드 연결됨({arm.get('fsm_state')})"


def _bridge_start(a: Action, s: OpsState, env: Mapping[str, str]) -> list[str]:
    b = s.bridge
    if b.health is Health.RUNNING:
        return ["브리지가 이미 켜져 있습니다"]
    if b.health is Health.UNKNOWN:
        return ["브리지 상태를 확인하지 못했습니다"]
    if b.external or b.health is Health.EXTERNAL:
        where = ", ".join(b.external) or "외부 실행"
        return [f"호스트에서 띄운 브리지가 돌고 있습니다({where}). 그 세션을 먼저 끄세요"]
    if b.estop_external:
        return [ESTOP_EXTERNAL.format(where=", ".join(b.estop_external))]
    reasons = []
    if b.port_busy is None:
        reasons.append(f"웹 포트 {BRIDGE_PORT}을 확인하지 못했습니다")
    elif b.port_busy:
        reasons.append(f"웹 포트 {BRIDGE_PORT}을 다른 프로그램이 쓰고 있습니다")
    port = estop_port(env)
    if port is None:
        reasons.append(ESTOP_PORT_BAD)
    elif s.estop_port_busy is None:
        reasons.append(f"비상정지 포트 {port}을 확인하지 못했습니다")
    elif s.estop_port_busy:
        reasons.append(f"비상정지 포트 {port}을 다른 프로그램이 쓰고 있습니다")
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
    ready = estop_readiness(s.bridge)
    if s.bridge.health is Health.UNKNOWN:
        reasons.append(ESTOP_NOT_READY)
    elif ready in (None, "꺼짐"):
        reasons.append(ESTOP_NOT_ON)
    elif ready != "준비됨":
        reasons.append(ESTOP_NOT_READY)
    if a.net == "local":
        reasons += _domain_reasons(env)
        real = choice_of(a).real_devices()
        if real:
            names = ", ".join(REAL_NAMES[k] for k in real)
            reasons.append(f"개인 망(local)에서는 실물 장치를 쓸 수 없습니다({names})")
        if a.rl == "real":
            reasons.append(RL_LOCAL_REAL)
    reasons += same_net_reasons("fleet", a.net, a.server, s)
    return reasons


def _real_devices_line(real: list[str]) -> str:
    return REAL_DEVICES.format(names=", ".join(REAL_NAMES[k] for k in real))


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
    # 비상정지가 브리지와 함께 꺼지므로 주행 관제를 먼저 끈다
    if s.fleet.status == Health.UNKNOWN.value:
        return [FLEET_UNKNOWN_BRIDGE_STOP]
    if _fleet_on(s.fleet):
        return [FLEET_STILL_ON]
    return _run_block(b)


def session_name(now: float, memo: str | None) -> str:
    """세션 이름(로봇의 bag 폴더 이름도 됨). 관제 PC 현지 시각."""
    name = datetime.fromtimestamp(now).strftime("s%Y%m%d-%H%M%S")
    return f"{name}_{memo}" if memo else name


def pode_ready(d: Mapping) -> bool:
    """<podeN>.state → 상태 확인(7단계)을 지났는가. 카메라 실패는 주행에 영향이 없어 준비됨이다.

    지켜보기는 정상이면 상태를 새로 쓰지 않으므로 'watch ok'를 요구하지 않는다.
    """
    step, result = d.get("STEP"), d.get("RESULT")
    if step == "camera" and result == "fail":
        return True
    return step in ("status", "camera", "watch") and result in ("ok", "skip")


def _pode_text(d: Mapping) -> str:
    """준비 안 된 Pode의 상태 한 줄(Pode 이름 뺀 것)."""
    step, result = d.get("STEP"), d.get("RESULT")
    if not step:
        return "아직 시작하지 않음"
    if step == "stop":
        return {"run": "정지 중", "ok": "정지됨", "fail": "정지 실패"}.get(result, "정지 결과 확인 못함")
    if step == "watch" and d.get("MSG"):
        return d["MSG"]
    name = _STEP_NAMES.get(step, step)
    if step == "status" and "비상정지를 따르지" in d.get("MSG", ""):
        name = "비상정지 설정 확인"
    if result == "run":
        return f"{name} 기다리는 중"
    if result == "fail":
        return f"{name}에서 멈춤"
    if result == "unknown":
        return f"{name} 결과 확인 못함"
    return f"연결 중({name}까지 끝남)"


def _josa(pode: str) -> str:
    return "는" if pode == "pode2" else "은"   # 숫자를 읽는 소리(일 · 이 · 삼)에 맞춤


def _has_session(p: PodeState) -> bool:
    """정지가 끝난(stopped) 세션은 없는 것으로 본다."""
    return p.session is not None and p.phase != "stopped"


def _robot_ready(p: PodeState, d: Mapping) -> bool:
    # 정지를 누른 직후에는 상태 파일이 아직 '준비됨'일 수 있다
    return p.phase != "stopping" and pode_ready(d)


def _fleet_on(f: FleetState) -> bool:
    return f.status in _RUNNING_FLEET or bool(f.external) or f.status == Health.EXTERNAL.value


def _fleet_off_reasons(s: OpsState, what: str) -> list[str]:
    """로봇을 띄우려면 주행 관제가 꺼져 있어야 한다(로봇 먼저)."""
    if _fleet_on(s.fleet):
        return [FLEET_ON.format(what=what)]
    if s.fleet.status == Health.UNKNOWN.value:
        return [FLEET_UNKNOWN]
    return []


def pode_blockers(a: Action, s: OpsState) -> tuple[list[str], str | None]:
    """Pode 조작의 (막는 까닭 목록, 확인 질문)."""
    p = s.pode
    if a.verb in ("start", "check"):
        reasons = [SESSION_EXISTS] if _has_session(p) else []
        reasons += _fleet_off_reasons(s, "연결")
        for spot in SPOTS:
            names = [DEVICE_LABELS[k] for k, v in a.podes if v.spot == spot]
            if len(names) > 1:
                reasons.append(SAME_SPOT.format(names=", ".join(names), spot=spot))
        reasons += same_net_reasons("pode", "real", a.server, s)
        if reasons or a.verb == "check" or a.confirmed:
            return reasons, None
        names = ", ".join(f"{DEVICE_LABELS[k]}({f'시험판 {v.home}' if v.home else '정규판'})"
                          for k, v in a.podes)
        return [], PODE_QUESTION.format(names=names)
    if a.verb == "restart":
        if not _has_session(p):
            return [NO_SESSION], None
        reasons = []
        if a.robot not in dict(p.robots):
            reasons.append(NOT_IN_SESSION.format(label=DEVICE_LABELS[a.robot], josa=_josa(a.robot)))
        return reasons + _fleet_off_reasons(s, "다시 시작"), None
    # stop: 정지에 실패해 남은 세션은 다시 누를 수 있어야 하므로 phase를 보지 않는다
    reasons = [NO_SESSION] if p.session is None else _run_block(s.bridge)
    if reasons or a.confirmed:
        return reasons, None
    questions = []
    if s.bridge.work_state is None:
        questions.append(FLEET_STOP_NO_ANSWER)
    if _fleet_on(s.fleet):
        questions.append(FLEET_LOSES_PODE)
    return [], "\n".join(questions) or None


def _real_in_session(a: Action, p: PodeState) -> list[tuple[str, dict]]:
    """세션의 Pode 가운데 주행 관제에서 실물로 고른 것. 목업으로 고른 Pode는 켜기 규칙에서 뺀다."""
    if not _has_session(p):
        return []
    mocks = choice_of(a).mocks()
    return [(k, d) for k, d in p.robots if not mocks[k]]


def fleet_pode_reasons(a: Action, s: OpsState) -> list[str]:
    """주행 관제 켜기: 실물로 고른 세션 Pode가 있는데 그 가운데 준비된 것이 없으면 막음."""
    robots = _real_in_session(a, s.pode)
    if robots and not any(_robot_ready(s.pode, d) for _, d in robots):
        return [NO_READY_PODE]
    return []


def fleet_pode_consent(a: Action, s: OpsState) -> dict | None:
    """실물로 고른 Pode가 준비 안 됐거나 상태가 낡았고 문구가 정확히 같지 않으면
    {"text": 안내, "phrase": 입력할 문구}.

    상태가 낡았으면(지켜보는 스크립트가 없음) 모두 준비됨이어도 동의를 받는다.
    이 동의는 실물 장치 확인 질문을 대신하므로 움직이는 실물 장치 이름도 적는다.
    """
    p = s.pode
    if a.consent == CONSENT_PHRASE:
        return None
    lines = [f"{DEVICE_LABELS[k]} {'정지 중' if p.phase == 'stopping' else _pode_text(d)}"
             for k, d in _real_in_session(a, p) if not _robot_ready(p, d)]
    stale = bool(_real_in_session(a, p)) and _pode_stale(p, s.read_at)
    if not lines and not stale:
        return None
    parts = ["\n".join(lines)] if lines else []
    if stale:
        parts.append(STALE_CONSENT)
    if lines:   # 준비 안 된 Pode 안내는 그런 Pode가 있을 때만
        parts.append(CONSENT_GUIDE)
    last = _real_devices_line(choice_of(a).real_devices())
    if a.rl == "real":
        last += f"\n{RL_REAL_NOTE}"
    text = "\n\n".join((*parts, last))
    return {"text": text, "phrase": CONSENT_PHRASE}


def fleet_pode_notes(a: Action, s: OpsState) -> list[str]:
    """실물로 고른 Pode가 세션에 없으면 알림(터미널에서 따로 띄웠을 수 있어 막지 않음)."""
    p = s.pode
    in_session = {k for k, _ in p.robots} if _has_session(p) else set()
    return [UNCONNECTED_NOTE.format(label=DEVICE_LABELS[k], josa=_josa(k))
            for k, v in (a.devices or ()) if k in PODES and v == "real" and k not in in_session]


def blockers(a: Action, s: OpsState, env: Mapping[str, str],
             secrets_present: bool) -> tuple[list[str], str | dict | None]:
    """(막는 까닭 목록, 확인 질문). 까닭이 있으면 질문은 None. 까닭은 여럿이면 모두 돌려준다.

    주행 관제 켜기에서 문구 동의가 필요하면 질문 자리에 fleet_pode_consent의 dict를 돌려준다.
    """
    if a.target == "pode":
        return pode_blockers(a, s)
    if a.target == "db":
        reasons = _db_start(s, secrets_present) if a.verb == "start" else _db_stop(s)
        return reasons, None
    if a.verb == "start":
        reasons = {"bridge": _bridge_start, "fleet": _fleet_start,
                   "central": _central_start}[a.target](a, s, env)
        if a.target == "fleet":
            reasons += fleet_pode_reasons(a, s)
            consent = None if reasons else fleet_pode_consent(a, s)
            if consent:
                return [], consent
        if reasons or a.confirmed:
            return reasons, None
        if a.target == "bridge" and a.net == "real":
            domain = env.get("FLEET_DOMAIN_ID") or "6"
            return [], REAL_WARNING.format(domain=domain, server=a.server)
        if a.target == "fleet":
            lines = []
            real = choice_of(a).real_devices()
            if real:
                lines.append(_real_devices_line(real))
            if a.rl == "real":
                lines.append(RL_REAL_NOTE)
            if lines:
                return [], ".\n".join(lines) + ". 계속할까요?"
        return [], None
    reasons = {"bridge": _bridge_stop, "fleet": _fleet_stop, "central": _central_stop}[a.target]
    reasons = reasons(s)
    if reasons or a.confirmed:
        return reasons, None
    if s.bridge.work_state is None:
        return [], NO_ANSWER_STOP if a.target == "bridge" else FLEET_STOP_NO_ANSWER
    return [], BRIDGE_STOP_QUESTION if a.target == "bridge" else None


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
    """막지 않는 알림(설계 6-4, Pode 연결 설계 5-2)."""
    if a.target != "fleet" or a.verb != "start":
        return []
    notes = [CENTRAL_NOT_RUNNING] if s.central.health is not Health.RUNNING else []
    return notes + fleet_pode_notes(a, s)


def _plain(value: object) -> object:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


STARTING_LIMIT_S = 60   # 연결 스크립트가 첫 phase를 쓰기까지 기다려 주는 시간


def _pode_stale(p: PodeState, now: float) -> bool:
    """스크립트가 죽었는데 세션이 남아 상태가 낡았을 수 있는가(설계 5-3)."""
    if not _has_session(p) or p.runner_alive:
        return False
    if p.phase is None:
        return p.created is not None and now - p.created > STARTING_LIMIT_S
    # failed: 연결 스크립트가 실패로 끝나면 앞서 준비된 Pode도 더는 지켜보지 않는다(다시 시작 중이면 살아 있음)
    return p.phase in ("checking", "connecting", "ready", "failed")


def state_json(s: OpsState) -> dict:
    """화면에 보내는 상태(JSON으로 바꿀 수 있는 값만)."""
    return {
        "db": _plain(asdict(s.db)),
        "bridge": {**_plain(asdict(s.bridge)), "notes": bridge_notes(s),
                   "estop_ready": estop_readiness(s.bridge)},
        "fleet": {**_plain(asdict(s.fleet)), "stand": stand_text(s)},
        "central": _plain(asdict(s.central)),
        "ds": {"addr": s.ds_addr, "ok": s.ds_ok, "locked": s.ds_locked},
        "pode": {"session": s.pode.session, "phase": s.pode.phase,
                 "runner_alive": s.pode.runner_alive, "waiting": s.pode.waiting,
                 "robots": {k: {**d, "ready": _robot_ready(s.pode, d)} for k, d in s.pode.robots},
                 "stale": _pode_stale(s.pode, s.read_at)},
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
        "rl": a.rl if a.target == "fleet" and a.verb == "start" else None,
        "ok": ok,
        "detail": detail,
    }


def pode_history_record(verb: str, session: str | None, rows, ok: bool, detail: str, user: str,
                        now: float, server: str | None = None) -> dict:
    """Pode 연결 이력 한 줄(설계 5-5).

    rows: 연결(start · check · restart)은 (pode, PodeInput) 목록, 정지(stop)는 (pode, 상태 dict) 목록.
    """
    if verb == "stop":
        podes = {k: {"step": "준비됨" if pode_ready(d) else _pode_text(d),
                     "bag_path": d.get("BAG_PATH", ""), "bag_size": d.get("BAG_SIZE", "")}
                 for k, d in rows}
        result = "정지됨" if ok else "정지 실패"
    else:
        podes = {k: {**asdict(v), "home": v.home or "정규판"} for k, v in rows}
        result = ("확인됨" if verb == "check" else "시작함") if ok else "실패"
    return {
        "at": datetime.fromtimestamp(now).astimezone().isoformat(timespec="seconds"),
        "user": user,
        "target": "pode",
        "verb": verb,
        "session": session,
        "server": server,
        "podes": podes,
        "ok": ok,
        "result": result,
        "detail": detail,
    }
