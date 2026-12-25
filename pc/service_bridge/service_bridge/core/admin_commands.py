# ---- 관리 명령 접수 · 읽기 (설계 4.1 · 4.2 ①, ROS 의존 없음) ----
import dataclasses
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

import psycopg
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from service_bridge.core.commands import write_final
from service_bridge.core.estop import UNKNOWN, EStopView, record_estop_locked
from service_bridge.core.hold_buttons import HOLD_COMMANDS, HoldView, hold_buttons
from service_bridge.core.resume_arm import WORKCELL_ARMS, resume_waiting
from service_bridge.core.types import CommandIn, PlaceError


@dataclass(frozen=True)
class CommandSpec:
    srv: str            # "TripCommand" · "RobotCommand" · "Reinstate" · "ForceInput" (srv 이름)
    target_field: str | None   # "trip_id" · "robot_id". 대상이 없는 명령(estop_release)은 None
    actions: tuple[str, ...]  # admin_action.action 후보. 첫째가 기본
    targets: frozenset[str] = frozenset()  # 로봇 명령이 받는 이름. 빈 값이면 trip 명령
    final_on_reply: bool = False  # 접수 답이 곧 최종 결과(estop_release)

    @property
    def action(self) -> str:
        return self.actions[0]


def action_of(command: str, mark_missing: dict[str, int], force: dict | None = None) -> str:
    """접수할 admin_action.action. resume_fill은 mark_missing이 있으면 MARK_MISSING (설계 4-3).
    force_input은 강제 입력 종류(kind)로 FORCE_* (7회차 C-15 TM-13)."""
    if command == "resume_fill" and mark_missing:
        return "MARK_MISSING"
    if command == "force_input":
        # 표 밖 kind는 빈 값: 어느 행과도 같지 않아 다시 보냄은 충돌, 새 접수는 _place가 먼저 거름
        kind = force.get("kind") if isinstance(force, dict) else None
        return FORCE_ACTIONS.get(kind, "") if isinstance(kind, str) else ""
    return ALL_COMMANDS[command].action


# contract placeholders.arm. core는 contract를 읽지 않으므로 시험이 같음을 지킨다.
# fleet의 fault_resolved 대상은 arm_left · arm_right뿐이고 arm_ship은 fleet이 거절한다(판단은 fleet 몫, IR-60)
ARMS = frozenset({"arm_left", "arm_right", "arm_ship"})
# config/robots.yaml의 type: pode. core는 설정을 읽지 않으므로 시험이 같음을 지킨다(ARMS와 같은 방식)
PODES = frozenset({"pode1", "pode2", "pode3"})

# 이번에 여는 명령 (설계 4.1 명령 표). contract 키와 같은 이름
COMMANDS: dict[str, CommandSpec] = {
    "force_partial": CommandSpec("TripCommand", "trip_id", ("FORCE_PARTIAL",)),
    "abort_trip": CommandSpec("TripCommand", "trip_id", ("ABORT_TRIP",)),
    "resume_fill": CommandSpec("TripCommand", "trip_id", ("RESUME_FILL", "MARK_MISSING")),
    "fault_resolved": CommandSpec("RobotCommand", "robot_id", ("FAULT_RESOLVED",), targets=ARMS),
    # 수동 출고 완료(C-05): 대상은 Pode. fleet이 /fleet/manual_ship으로 받는다
    "manual_ship": CommandSpec("RobotCommand", "robot_id", ("MANUAL_SHIP",), targets=PODES),
    # [RL 바구니 준비](RL 계획 2): 사람이 RL 바구니를 비우고 팔을 복구함. 대상은 출고 팔 하나, fleet이 /fleet/rl_basket_ready로 받는다
    "rl_basket_ready": CommandSpec("RobotCommand", "robot_id", ("RL_BASKET_READY",),
                                   targets=frozenset({"arm_ship"})),
    # [복구](TT-124 설계 5-6 K-2): 작업대 팔. 담기가 [복구]를 기다릴 때만 접수(core/resume_arm.py), fleet이 /fleet/resume_arm으로 받는다
    "resume_arm": CommandSpec("RobotCommand", "robot_id", ("RESUME_ARM",), targets=WORKCELL_ARMS),
    # 떨어진 보류 마무리(C-01 ④): 출고 강제 처리 · 선반 복귀 · 치운 Pode 다시 투입
    "force_ship": CommandSpec("TripCommand", "trip_id", ("FORCE_SHIP",)),
    "requeue_trip": CommandSpec("TripCommand", "trip_id", ("REQUEUE_TRIP",)),
    "reinstate": CommandSpec("Reinstate", "robot_id", ("REINSTATE",), targets=PODES),
    # 운행 복귀 확인(C-15 보완): 치운 Pode를 알리고 푸는 구역을 담아 /fleet/confirm_clear로. 역할은 reinstate와 같다
    "confirm_clear": CommandSpec("ConfirmClear", "robot_id", ("CONFIRM_CLEAR",), targets=PODES),
    # 비상정지 해제(ES-04 4-3): 대상 없음. 접수 때 stamp를 고정해 /safety/release로 보내고, 답이 곧 최종 결과
    "estop_release": CommandSpec("EStopRelease", None, ("ESTOP_RELEASE",), final_on_reply=True),
}
# ---- 시험 명령 (7회차 C-15 TM-13): 시험 API(POST /api/admin/test/*)만 받는다 ----
# 일반 관리 명령 경로(POST /api/admin/commands/{command})는 COMMANDS만 읽으므로 시험 명령을 받지 않는다.
# 보내기 · 결과 읽기는 ALL_COMMANDS를 읽는다
ALL_ROBOTS = PODES | ARMS
# ForceInput.KIND_* → admin_action.action (DB CHECK에 이미 있는 값)
FORCE_ACTIONS = {"CONDITION": "FORCE_CONDITION", "STATE": "FORCE_STATE", "CLEAR": "FORCE_CLEAR"}
TEST_COMMANDS: dict[str, CommandSpec] = {
    "force_input": CommandSpec("ForceInput", "robot_id",
                               ("FORCE_CONDITION", "FORCE_STATE", "FORCE_CLEAR"), targets=ALL_ROBOTS),
    "charge_end": CommandSpec("RobotCommand", "robot_id", ("CHARGE_END",), targets=PODES),
}
ALL_COMMANDS: dict[str, CommandSpec] = {**COMMANDS, **TEST_COMMANDS}


# 로봇 이름이 아닐 때의 404 문구 (대상 집합별)
_NOT_TARGET = {ARMS: "팔 이름이 아님", PODES: "Pode 이름이 아님", ALL_ROBOTS: "로봇 이름이 아님",
               frozenset({"arm_ship"}): "RL 바구니 준비 대상이 아님", WORKCELL_ARMS: "작업대 팔 이름이 아님"}

# 강제 입력 키 표 (명세 4.4 끝 "강제 입력 키"). 한 줄 = (로봇들, kind, key, 값 규칙) = 사례 파일
# static/test/force_keys_cases.json의 한 줄(시험이 같음을 지킴, 화면도 그 파일을 읽음).
# 값 규칙: "int>=1" 1 이상 정수 · "any" 아무 글 · "empty" 값 없이 · "one_of:a,b" 그 값 중 하나
_ARM_PAIR = WORKCELL_ARMS
_FORCE_ROWS = (
    # nav_fail: 일정이 넘치면 가장 먼저 빼는 줄(설계 9장 ①). 이 줄과 사례 파일의 같은 줄만 지우면 됨
    (PODES, "CONDITION", "nav_fail", "int>=1"),
    (PODES, "STATE", "ERROR", "any"),
    (_ARM_PAIR, "STATE", "ERROR", "any"),
    (_ARM_PAIR, "STATE", "PAUSED", "empty"),
    # hide_kind 값은 팀 상품 코드(실물 Phody는 상품표가 바뀔 때까지 choco_ball을 거절, 신초희 님 협의)
    (_ARM_PAIR, "CONDITION", "hide_kind", "one_of:choco_bar,mentos,choco_ball"),
    # 출고 팔 교환 단계 (Phony 요청 문서 RQ-S1 표, Ruling F7)
    (frozenset({"arm_ship"}), "CONDITION", "swap_fail", "one_of:TAKE_FULL,PUT_EMPTY"),
)
# "int>=1"의 상한: 10자리 · int32 (mark_missing의 MISSING_QTY_MAX와 같은 값, 긴 숫자 글의 int 변환 오류를 막음)
FORCE_INT_MAX = 2**31 - 1
# 로봇 이름 → {(kind, key): 값 규칙}
FORCE_KEYS: dict[str, dict[tuple[str, str], str]] = {}
for _robots, _kind, _key, _rule in _FORCE_ROWS:
    for _robot in _robots:
        FORCE_KEYS.setdefault(_robot, {})[(_kind, _key)] = _rule


def _value_ok(rule: str, value: str) -> bool:
    if rule == "any":
        return True
    if rule == "empty":
        return value == ""
    if rule == "int>=1":
        return (value.isascii() and value.isdigit() and len(value) <= 10
                and 1 <= int(value) <= FORCE_INT_MAX)
    if rule.startswith("one_of:"):
        return value in rule.removeprefix("one_of:").split(",")
    raise ValueError(f"모르는 값 규칙: {rule}")


def check_force(robot_id: str, kind: str, key: str, value: str) -> PlaceError | None:
    """강제 입력 표 검사 (명세 4.4 끝). 표 밖은 400 BAD_REQUEST {robot_id, kind, key}.

    CLEAR는 key가 빈 값(그 로봇의 강제 값 모두) 또는 그 로봇 표의 키, value는 빈 값.
    로봇 이름이 아니면 관리 명령과 같은 404 UNKNOWN_ROBOT. 로봇이 받는지는 fleet · 로봇이 다시 판단.
    """
    keys = FORCE_KEYS.get(robot_id)
    if keys is None:
        return PlaceError(404, "UNKNOWN_ROBOT", "로봇 이름이 아님")
    if kind == "CLEAR":
        ok = value == "" and (key == "" or any(k == key for _kind, k in keys))
    else:
        rule = keys.get((kind, key))
        ok = rule is not None and _value_ok(rule, value)
    if ok:
        return None
    return PlaceError(400, "BAD_REQUEST", "강제 입력 표에 없는 값",
                      {"robot_id": robot_id, "kind": kind, "key": key})


# reinstate 본문 basket 값. Reinstate.srv BASKET_*와 같다(core는 srv를 읽지 않으므로 시험이 지킴)
BASKETS = ("EMPTY", "NONE")
ADMIN_ROLES = frozenset({"ADMIN", "DEV"})
# mark_missing 수의 상한: TripCommand.mark_missing[].count(OrderItem.count)가 int32
MISSING_QTY_MAX = 2**31 - 1

# 보내기 창 (Q-09 임시 값, 설계 4.3)
SEND_WINDOW_SEC = 15.0
DETAIL_NO_ANSWER = "fleet 응답 없음 5번"
DETAIL_NOT_SENT = "fleet 서비스 없음, 보내지 않음"
DETAIL_NOT_SENT_BUSY = "기다리는 명령이 많아 창 안에 보내지 못함"
DETAIL_RESTART = "브리지 재시작"

_COMMAND_OF_ACTION = {a: name for name, spec in ALL_COMMANDS.items() for a in spec.actions}
_COLUMNS = ("request_id, action, account_id, trip_id, robot_id, result, result_detail, "
            "final_result, payload")


@dataclass(frozen=True)
class AdminCommandIn:
    command: str
    request_id: str          # = Idempotency-Key
    account_id: int
    target: str              # trip_id 또는 robot_id
    via: str = "button"      # button · script
    confirm: dict | None = None
    mark_missing: dict[str, int] = field(default_factory=dict)  # kind → 수 (resume_fill 전용)
    basket: str = ""         # reinstate 전용(BASKETS). 비어 있으면 payload에 두지 않음
    force: dict | None = None  # force_input 전용 {kind, key, value}. payload["force"]에 저장
    # confirm_clear 전용 구역 코드. None이면 payload에 두지 않음, 빈 튜플은 빈 목록으로 둠(둘을 구분)
    zone_ids: tuple[str, ...] | None = None


@dataclass(frozen=True)
class AdminCommandView:
    request_id: str
    command: str
    target: str
    result: str              # SENT · ACCEPTED · REJECTED
    reason: str              # result_detail, 없으면 ""
    final_result: str | None
    trip_status: str | None = None
    replayed: bool = False   # 같은 키로 다시 온 요청(아무것도 쓰지 않음)
    detail: str = ""         # 최종 결과 command_result 사건의 fleet 문장(뷰에는 늘 있고 POST body()에서만 뺌). 없으면 ""

    def body(self) -> dict:
        return {"request_id": self.request_id, "command": self.command, "target": self.target,
                "result": self.result, "reason": self.reason, "final_result": self.final_result}

    def get_body(self) -> dict:
        return {**self.body(), "trip_status": self.trip_status, "detail": self.detail}


class _KeyRace(Exception):
    """다른 접수가 같은 키를 먼저 커밋했다 (admin_action_request_id_key 충돌)."""


def check_key(key: str | None) -> PlaceError | None:
    try:
        uuid.UUID(key or "")
    except ValueError:
        return PlaceError(400, "BAD_REQUEST", "Idempotency-Key가 없거나 UUID가 아님")
    return None


def _target_of(spec: CommandSpec, trip_id: str | None, robot_id: str | None) -> str:
    """명령의 대상 글. 대상이 없는 명령은 빈 글."""
    if spec.target_field is None:
        return ""
    return trip_id if spec.target_field == "trip_id" else robot_id


def _view_of(row: tuple, trip_status: str | None, replayed: bool) -> tuple[AdminCommandView, str]:
    request_id, action, _account, trip_id, robot_id, result, detail, final, _payload = row
    command = _COMMAND_OF_ACTION[action]
    target = _target_of(ALL_COMMANDS[command], trip_id, robot_id)
    return AdminCommandView(request_id, command, target, result, detail or "", final,
                            trip_status, replayed), action


def replay_command(conn: psycopg.Connection,
                   req: AdminCommandIn) -> AdminCommandView | PlaceError | None:
    """같은 키의 행이 있으면 처음 답(replayed) 또는 409 IDEMPOTENCY_CONFLICT, 없으면 None. 쓰지 않는다.
    시험 API가 전환 중 409 MODE_SWITCHING보다 먼저 부른다(IR-50: 같은 키는 같은 결과)."""
    with conn.transaction():
        return _replay_or_conflict(conn, req)


def _force_error(req: AdminCommandIn) -> PlaceError | None:
    """force_input의 force 칸 모양 · 표 검사(core 계약: 웹을 거치지 않는 호출도 막음)."""
    f = req.force
    if (not isinstance(f, dict) or set(f) != {"kind", "key", "value"}
            or not all(isinstance(v, str) for v in f.values())):
        return PlaceError(400, "BAD_REQUEST", "force는 {kind, key, value} 글 칸")
    return check_force(req.target, f["kind"], f["key"], f["value"])


def place_command(conn: psycopg.Connection, req: AdminCommandIn, *,
                  estop: Callable[[], EStopView] = lambda: UNKNOWN) -> AdminCommandView | PlaceError:
    """관리 명령 하나를 접수한다(admin_action 행 SENT). 트랜잭션은 여기서 연다.

    잠금 대기 초과 예외는 그대로 올린다(웹이 503 BUSY로 바꿈). 역할은 보지 않는다(웹 몫).
    estop은 estop_release만 읽는다(기본 = 모름, 안전한 쪽).
    """
    try:
        with conn.transaction():
            if req.command == "estop_release":
                return _place_release(conn, req, estop)
            return _place(conn, req)
    except _KeyRace:
        # 같은 키가 동시에 들어옴: 먼저 커밋된 쪽을 새 트랜잭션에서 읽어 답한다
        with conn.transaction():
            return _replay_or_conflict(conn, req)


def _place_release(conn: psycopg.Connection, req: AdminCommandIn,
                   estop: Callable[[], EStopView]) -> AdminCommandView | PlaceError:
    """estop_release 접수 (설계 4-3). run_state 잠금 → 같은 키 확인 → 정지 값 확인 → 같은 잠금 아래
    정지 기록(PAUSE · ESTOP 줄, 이미 있으면 안 씀) → 해제 줄. 한 트랜잭션이라 함께 커밋되거나 함께 되돌려진다."""
    conn.execute("SELECT 1 FROM run_state WHERE id = 1 FOR UPDATE")
    found = _replay_or_conflict(conn, req)
    if found is not None:
        return found
    view = estop()
    if view.active is None:
        return PlaceError(409, "ESTOP", "비상정지 값을 아직 모름", {"estop": "UNKNOWN"})
    if view.active is False:
        return PlaceError(409, "NOT_ESTOP", "비상정지 중이 아님")
    record_estop_locked(conn, view)
    _insert_release(conn, req, view)
    return AdminCommandView(req.request_id, "estop_release", "", "SENT", "", None)


def _insert_release(conn: psycopg.Connection, req: AdminCommandIn, view: EStopView) -> None:
    payload = {"via": req.via, "confirm": req.confirm, "stamp": view.stamp_json()}
    try:
        with conn.transaction():  # SAVEPOINT
            conn.execute(
                "INSERT INTO admin_action (account_id, action, order_id, trip_id, robot_id, "
                "request_id, result, payload) VALUES (%s, 'ESTOP_RELEASE', NULL, NULL, NULL, %s, 'SENT', %s)",
                (req.account_id, req.request_id, Jsonb(payload)))
    except UniqueViolation as e:
        if e.diag.constraint_name == "admin_action_request_id_key":
            raise _KeyRace() from e
        raise


def _place(conn: psycopg.Connection, req: AdminCommandIn) -> AdminCommandView | PlaceError:
    found = _replay_or_conflict(conn, req)
    if found is not None:
        return found
    if req.command == "force_input":
        error = _force_error(req)
        if error:
            return error
    spec = ALL_COMMANDS[req.command]
    order_id = trip_id = robot_id = None
    if spec.target_field == "trip_id":
        row = conn.execute("SELECT order_id, robot_id FROM trip WHERE trip_id = %s",
                           (req.target,)).fetchone()
        if row is None:
            return PlaceError(404, "UNKNOWN_TRIP", "모르는 운반 건")
        order_id, robot_id = row
        trip_id = req.target
        if req.command in HOLD_COMMANDS:
            # 로봇에서 떨어진 보류는 5-1 표 밖의 명령을 접수 때 거른다. 잠그지 않는다(fleet이 다시 판단)
            data = conn.execute("SELECT trip_event_data(%s)", (req.target,)).fetchone()[0]
            allowed = hold_buttons(HoldView.of(data))
            if allowed is not None and req.command not in allowed:
                return PlaceError(409, "ORDER_STATE", "보류 직전 상태 · 담은 수로는 받을 수 없는 명령",
                                  {"allowed": list(allowed)})
    else:
        if req.target not in spec.targets:
            return PlaceError(404, "UNKNOWN_ROBOT", _NOT_TARGET.get(spec.targets, "Pode 이름이 아님"))
        robot_id = req.target
        if req.command == "resume_arm" and not resume_waiting(conn):
            # 일시정지만 풀리는 [복구](L-01 · 12-24 취소)는 받지 않는다
            return PlaceError(409, "ORDER_STATE", "[복구]를 기다리는 담기가 없음")
    payload = {"via": req.via, "confirm": req.confirm}
    if req.mark_missing:
        payload["mark_missing"] = req.mark_missing
    if req.basket:
        payload["basket"] = req.basket
    if req.force is not None:
        payload["force"] = req.force
    if req.zone_ids is not None:
        payload["zone_ids"] = list(req.zone_ids)
    try:
        with conn.transaction():  # SAVEPOINT: 충돌해도 바깥 트랜잭션은 산다
            conn.execute(
                "INSERT INTO admin_action (account_id, action, order_id, trip_id, robot_id, "
                "request_id, result, payload) VALUES (%s, %s, %s, %s, %s, %s, 'SENT', %s)",
                (req.account_id, action_of(req.command, req.mark_missing, req.force), order_id,
                 trip_id, robot_id, req.request_id, Jsonb(payload)))
    except UniqueViolation as e:
        if e.diag.constraint_name == "admin_action_request_id_key":
            raise _KeyRace() from e
        raise
    return AdminCommandView(req.request_id, req.command, req.target, "SENT", "", None)


def _replay_or_conflict(conn: psycopg.Connection,
                        req: AdminCommandIn) -> AdminCommandView | PlaceError | None:
    row = conn.execute(f"SELECT {_COLUMNS} FROM admin_action WHERE request_id = %s",
                       (req.request_id,)).fetchone()
    if row is None:
        return None
    conflict = PlaceError(409, "IDEMPOTENCY_CONFLICT", "같은 키로 다른 본문이 왔음")
    # 명령 표 밖의 action 행(DB는 다른 action도 허용)은 view를 만들기 전에 충돌로 답한다
    if row[1] != action_of(req.command, req.mark_missing, req.force):
        return conflict
    view, _ = _view_of(row, None, True)
    # via · confirm은 비교하지 않는다. mark_missing · basket · force는 비교한다(없으면 빈 칸)
    payload = row[8] or {}
    if (row[2] != req.account_id or view.target != req.target
            or payload.get("mark_missing", {}) != req.mark_missing
            or payload.get("basket", "") != req.basket
            or payload.get("force") != req.force
            or payload.get("zone_ids") != (None if req.zone_ids is None else list(req.zone_ids))):
        return conflict
    return view


# 최종 결과(final_result)와 같은 result의 command_result 사건 글만 (결과 모름 → 거절처럼 사건이 여럿일 때 가장 나중 것)
_EVENT_DETAIL = ("coalesce((SELECT e.data->>'detail' FROM ws_event e "
                 "WHERE e.type = 'command_result' AND e.data->>'request_id' = a.request_id::text "
                 "AND e.data->>'result' = a.final_result ORDER BY e.seq DESC LIMIT 1), '')")


def read_command(conn: psycopg.Connection, request_id: str) -> AdminCommandView | None:
    row = conn.execute(
        f"SELECT {_COLUMNS}, {_EVENT_DETAIL} FROM admin_action a WHERE a.request_id = %s",
        (request_id,)).fetchone()
    if row is None or row[1] not in _COMMAND_OF_ACTION:
        return None
    event_detail, row = row[-1], row[:-1]
    status = None
    if row[3] is not None:
        r = conn.execute("SELECT status FROM trip WHERE trip_id = %s", (row[3],)).fetchone()
        status = r[0] if r else None
    return dataclasses.replace(_view_of(row, status, False)[0], detail=event_detail)


# ---- 보내기 결과 쓰기 (설계 4.2 ②~⑦). 각 함수가 자기 트랜잭션을 연다 ----
@dataclass(frozen=True)
class SendItem:
    request_id: str
    command: str
    target: str
    expired: bool        # created_at <= now() - window
    mark_missing: dict[str, int] = field(default_factory=dict)  # kind → 수 (resume_fill)
    basket: str = ""     # reinstate의 바구니 상태(BASKETS)
    force: dict = field(default_factory=dict)  # force_input의 {kind, key, value} (payload에서 다시 읽음)
    zone_ids: tuple[str, ...] = ()  # confirm_clear가 푸는 구역 (payload에서 다시 읽음)
    stamp: tuple[int, int] | None = None  # estop_release가 접수 때 고정한 정지 stamp (sec, nanosec)


def _stamp_of(payload: dict) -> tuple[int, int] | None:
    st = payload.get("stamp")
    return None if not st else (int(st["sec"]), int(st["nanosec"]))


def pending_sends(conn: psycopg.Connection, window_s: float) -> list[SendItem]:
    """아직 보낼 · 답을 기다리는 행(SENT, 끝 상태 없음). 창이 지난 행도 돌려준다(Task 4가 가름)."""
    rows = conn.execute(
        "SELECT request_id, action, trip_id, robot_id, "
        "created_at <= now() - make_interval(secs => %s), payload "
        "FROM admin_action WHERE result = 'SENT' AND final_result IS NULL AND action = ANY(%s) "
        "ORDER BY created_at, action_id",
        (window_s, [a for s in ALL_COMMANDS.values() for a in s.actions])
    ).fetchall()
    out = []
    for request_id, action, trip_id, robot_id, expired, payload in rows:
        command = _COMMAND_OF_ACTION[action]
        target = _target_of(ALL_COMMANDS[command], trip_id, robot_id)
        payload = payload or {}
        out.append(SendItem(request_id, command, target, expired,
                            dict(payload.get("mark_missing", {})), payload.get("basket", ""),
                            dict(payload.get("force") or {}),
                            tuple(payload.get("zone_ids") or ()), _stamp_of(payload)))
    return out


def _lock(conn: psycopg.Connection, request_id: str):
    """행을 잠그고 읽는다 (commands._apply와 같은 순서). 없거나 명령 표 밖이면 None."""
    row = conn.execute(
        "SELECT action_id, action, trip_id, robot_id, order_id, result, final_result "
        "FROM admin_action WHERE request_id = %s FOR UPDATE", (request_id,)).fetchone()
    if row is None or row[1] not in _COMMAND_OF_ACTION:
        return None
    return row


def _report(request_id: str, row: tuple, result: str, reason: str, detail: str) -> CommandIn:
    command = _COMMAND_OF_ACTION[row[1]]
    target = _target_of(ALL_COMMANDS[command], row[2], row[3])
    return CommandIn(request_id, command, target, result, reason, detail)


def record_reply(conn: psycopg.Connection, request_id: str, accepted: bool,
                 reason: str, detail: str) -> None:
    """fleet 접수 응답 ② ③. 접수는 result만, 거절은 끝 상태까지(NULL 또는 UNCONFIRMED일 때)."""
    with conn.transaction():
        row = _lock(conn, request_id)
        if row is None:
            return
        action_id, cur_result, cur_final = row[0], row[5], row[6]
        if accepted:
            if cur_result == "SENT":
                conn.execute("UPDATE admin_action SET result = 'ACCEPTED' WHERE action_id = %s",
                             (action_id,))
            if ALL_COMMANDS[_COMMAND_OF_ACTION[row[1]]].final_on_reply and cur_final is None:
                write_final(conn, action_id, _report(request_id, row, "ACCEPTED", "", ""))
            return
        if cur_result == "SENT":
            conn.execute("UPDATE admin_action SET result = 'REJECTED', result_detail = %s "
                         "WHERE action_id = %s", (reason, action_id))
        if cur_final is None or cur_final == "UNCONFIRMED":
            write_final(conn, action_id, _report(request_id, row, "REJECTED", reason, detail))


def record_unconfirmed(conn: psycopg.Connection, request_id: str, detail: str) -> bool:
    """결과 모름 ④ ⑦. 끝 상태가 아직 없을 때만 쓰고 알림 하나를 연다. 썼으면 True."""
    with conn.transaction():
        row = _lock(conn, request_id)
        if row is None or row[6] is not None:
            return False
        rep = _report(request_id, row, "UNCONFIRMED", "", detail)
        write_final(conn, row[0], rep)
        conn.execute(
            "INSERT INTO alert (level, code, event_id, source, order_id, trip_id, robot_id, "
            "message, detail) VALUES ('WARN', 'COMMAND_UNCONFIRMED', %s, 'service_bridge', "
            "%s, %s, %s, %s, %s) ON CONFLICT (event_id) DO NOTHING",
            (request_id, row[4], row[2], row[3],
             f"관리 명령 결과 모름: {rep.command} {rep.target}",
             Jsonb({"request_id": request_id, "command": rep.command, "target": rep.target,
                    "why": detail})))
        return True


def record_not_sent(conn: psycopg.Connection, request_id: str,
                    detail: str = DETAIL_NOT_SENT) -> bool:
    """보내지 못함 ⑤(기본은 fleet 서비스가 없어서). 끝 상태가 아직 없을 때만 REJECTED로 쓴다. 알림 없음."""
    with conn.transaction():
        row = _lock(conn, request_id)
        if row is None or row[6] is not None:
            return False
        write_final(conn, row[0], _report(request_id, row, "REJECTED", "", detail))
        return True


def kinds_of_products(conn: psycopg.Connection,
                      items: list[tuple[int, int]]) -> dict[str, int] | PlaceError:
    """mark_missing 줄(product_id, qty)을 kind → 수로 바꾼다. 같은 상품은 더한다.

    모르는 상품은 422, qty < 1 · 더한 수가 int32를 넘으면(MISSING_QTY_MAX) 400.
    범위(담은 수 · 주문 수 대비)는 보지 않는다(주문 코어 몫, IR-60).
    """
    if any(qty < 1 for _pid, qty in items):
        return PlaceError(400, "BAD_REQUEST", "mark_missing의 qty는 1 이상")
    kinds = dict(conn.execute("SELECT product_id, kind FROM product WHERE product_id = ANY(%s)",
                              ([pid for pid, _q in items],)).fetchall())
    unknown = [pid for pid, _q in items if pid not in kinds]
    if unknown:
        return PlaceError(422, "UNKNOWN_PRODUCT", "모르는 상품", {"product_ids": unknown})
    out: dict[str, int] = {}
    for pid, qty in items:
        out[kinds[pid]] = out.get(kinds[pid], 0) + qty
    if any(n > MISSING_QTY_MAX for n in out.values()):
        return PlaceError(400, "BAD_REQUEST", f"mark_missing의 qty는 {MISSING_QTY_MAX} 이하")
    return out
