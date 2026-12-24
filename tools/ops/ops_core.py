"""운영 화면의 판단. 명령을 실행하지 않는 순수 함수와 자료형만 둔다.

ROS를 import하지 않으므로 ROS 없이 시험한다(tools/ops/test).
설계: docs/superpowers/specs/2026-12-22-lan-container-operations-design.md 2장 · 4장
계획: docs/superpowers/plans/2026-12-22-ops-screen.md Task 4
"""
from __future__ import annotations

import sys
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path

# 주행 관제 실행 창의 판단 코드(tools/run)를 그대로 쓴다. PYTHONPATH 없이 띄워도 찾게 한다
_RUN_DIR = str(Path(__file__).resolve().parents[1] / "run")
if _RUN_DIR not in sys.path:
    sys.path.insert(0, _RUN_DIR)

from fleet_launcher_core import Choice  # noqa: E402

OPS_HOST = "127.0.0.1"
OPS_PORT = 50001   # 로그 서버 8090과 겹치지 않게(사용자 12-22)
ALLOWED_HOSTS = frozenset({f"127.0.0.1:{OPS_PORT}", f"localhost:{OPS_PORT}"})
ALLOWED_ORIGINS = frozenset({f"http://{h}" for h in ALLOWED_HOSTS})
BRIDGE_PORT = 8000
POLL_S = 5
LOG_TAIL = 200
BRIDGE_CONTAINER = "iponic-bridge-bridge-1"
DB_VOLUME = "ifp_orderdb_data"

_SAFE_METHODS = frozenset({"GET", "HEAD"})
NETS = ("local", "real")
_TARGETS = {"db": ("start", "stop"), "bridge": ("start", "stop")}
_BODY_KEYS = frozenset({"target", "verb", "net", "confirmed"})

BAD_HOST = "허용되지 않은 주소입니다"
BAD_REQUEST = "허용되지 않은 요청입니다"
BAD_ACTION = "허용되지 않은 조작입니다"
NEED_NET = "망(local · real)을 고르세요"

# bridge_docker.sh bd_confirm_real의 두 줄과 같은 글(설계 2장 "실물 망 확인 질문")
REAL_WARNING = ("실물 망(도메인 {domain}, 서버 {server})에 붙습니다.\n"
                "학원 망에서 켜면 진짜 브리지와 같은 이름의 서비스가 하나 더 생겨 "
                "주문 보고가 이 PC의 DB로 갈 수 있습니다. 계속할까요?")
NO_ANSWER_STOP = "브리지가 응답하지 않습니다. 그래도 끌까요?"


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


@dataclass(frozen=True)
class FleetState:
    status: str                    # fleet_launcher_core.Status 값 글 또는 Health.UNKNOWN.value
    external: tuple[str, ...]
    last_choice: Choice | None     # 실행 창이 남긴 마지막 선택(실행 중인 값과 다를 수 있음)


@dataclass(frozen=True)
class OpsState:
    db: DbState
    bridge: BridgeState
    fleet: FleetState
    ds_addr: str
    ds_ok: bool | None
    read_at: float


@dataclass(frozen=True)
class Action:
    target: str
    verb: str
    net: str | None = None
    confirmed: bool = False


def request_refusal(method: str, host: str | None, origin: str | None) -> str | None:
    """요청을 거절할 까닭. Host는 늘, Origin은 상태를 바꾸는 요청에서 본다(설계 2장)."""
    if host not in ALLOWED_HOSTS:
        return BAD_HOST
    if method.upper() not in _SAFE_METHODS and origin not in ALLOWED_ORIGINS:
        return BAD_REQUEST
    return None


def parse_action(body: object) -> tuple[Action | None, str | None]:
    """POST 본문 → 허용 목록 안의 조작. 목록 밖이면 (None, 까닭)."""
    if not isinstance(body, Mapping) or not set(body) <= _BODY_KEYS:
        return None, BAD_ACTION
    target, verb, net = body.get("target"), body.get("verb"), body.get("net")
    confirmed = body.get("confirmed", False)
    if target not in _TARGETS or verb not in _TARGETS[target] or not isinstance(confirmed, bool):
        return None, BAD_ACTION
    if target == "bridge" and verb == "start":
        if net is None:
            return None, NEED_NET
        if net not in NETS:
            return None, BAD_ACTION
    elif net is not None:
        return None, BAD_ACTION
    return Action(target, verb, net, confirmed), None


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
    if a.net == "local" and not env.get("IPONIC_MY_DOMAIN"):
        reasons.append("운영 화면을 띄운 셸에 IPONIC_MY_DOMAIN이 없습니다")
    if a.net == "real" and s.ds_ok is not True:
        reasons.append(f"디스커버리 서버({s.ds_addr})가 응답하지 않습니다")
    return reasons


def _bridge_stop(s: OpsState) -> list[str]:
    b = s.bridge
    if b.health is Health.EXTERNAL:
        return ["호스트에서 띄운 브리지는 운영 화면에서 끄지 않습니다"]
    if b.health is Health.UNKNOWN:
        return ["브리지 상태를 확인하지 못했습니다"]
    if b.health is not Health.RUNNING:
        return ["브리지 컨테이너가 켜져 있지 않습니다"]
    run_mode = (b.work_state or {}).get("run_mode")
    if run_mode == "RUN":
        return ["서비스가 실행 중입니다(RUN). 관리자 화면에서 [서비스 정지]를 먼저 누르세요"]
    return []


def blockers(a: Action, s: OpsState, env: Mapping[str, str],
             secrets_present: bool) -> tuple[list[str], str | None]:
    """(막는 까닭 목록, 확인 질문). 까닭이 있으면 질문은 None. 까닭은 여럿이면 모두 돌려준다."""
    if a.target == "db":
        reasons = _db_start(s, secrets_present) if a.verb == "start" else _db_stop(s)
        return reasons, None
    if a.verb == "start":
        reasons = _bridge_start(a, s, env)
        if reasons or a.net != "real" or a.confirmed:
            return reasons, None
        domain = env.get("FLEET_DOMAIN_ID") or "6"
        return [], REAL_WARNING.format(domain=domain, server=s.ds_addr)
    reasons = _bridge_stop(s)
    if reasons or s.bridge.work_state is not None or a.confirmed:
        return reasons, None
    return [], NO_ANSWER_STOP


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
        "ds": {"addr": s.ds_addr, "ok": s.ds_ok},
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
        "ok": ok,
        "detail": detail,
    }
