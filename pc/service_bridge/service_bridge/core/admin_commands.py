# ---- 관리 명령 접수 · 읽기 (설계 4.1 · 4.2 ①, ROS 의존 없음) ----
import uuid
from dataclasses import dataclass, field

import psycopg
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from service_bridge.core.commands import write_final
from service_bridge.core.hold_buttons import HOLD_COMMANDS, HoldView, hold_buttons
from service_bridge.core.types import CommandIn, PlaceError


@dataclass(frozen=True)
class CommandSpec:
    srv: str            # "TripCommand" · "RobotCommand" (fleet_interfaces/srv 이름)
    target_field: str   # "trip_id" · "robot_id"
    actions: tuple[str, ...]  # admin_action.action 후보. 첫째가 기본
    targets: frozenset[str] = frozenset()  # 로봇 명령이 받는 이름. 빈 값이면 trip 명령

    @property
    def action(self) -> str:
        return self.actions[0]


def action_of(command: str, mark_missing: dict[str, int]) -> str:
    """접수할 admin_action.action. resume_fill은 mark_missing이 있으면 MARK_MISSING (설계 4-3)."""
    if command == "resume_fill" and mark_missing:
        return "MARK_MISSING"
    return COMMANDS[command].action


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
    # 떨어진 보류 마무리(C-01 ④): 출고 강제 처리 · 선반 복귀 · 치운 Pode 다시 투입
    "force_ship": CommandSpec("TripCommand", "trip_id", ("FORCE_SHIP",)),
    "requeue_trip": CommandSpec("TripCommand", "trip_id", ("REQUEUE_TRIP",)),
    "reinstate": CommandSpec("Reinstate", "robot_id", ("REINSTATE",), targets=PODES),
}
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

_COMMAND_OF_ACTION = {a: name for name, spec in COMMANDS.items() for a in spec.actions}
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

    def body(self) -> dict:
        return {"request_id": self.request_id, "command": self.command, "target": self.target,
                "result": self.result, "reason": self.reason, "final_result": self.final_result}

    def get_body(self) -> dict:
        return {**self.body(), "trip_status": self.trip_status}


class _KeyRace(Exception):
    """다른 접수가 같은 키를 먼저 커밋했다 (admin_action_request_id_key 충돌)."""


def check_key(key: str | None) -> PlaceError | None:
    try:
        uuid.UUID(key or "")
    except ValueError:
        return PlaceError(400, "BAD_REQUEST", "Idempotency-Key가 없거나 UUID가 아님")
    return None


def _view_of(row: tuple, trip_status: str | None, replayed: bool) -> tuple[AdminCommandView, str]:
    request_id, action, _account, trip_id, robot_id, result, detail, final, _payload = row
    command = _COMMAND_OF_ACTION[action]
    target = trip_id if COMMANDS[command].target_field == "trip_id" else robot_id
    return AdminCommandView(request_id, command, target, result, detail or "", final,
                            trip_status, replayed), action


def place_command(conn: psycopg.Connection, req: AdminCommandIn) -> AdminCommandView | PlaceError:
    """관리 명령 하나를 접수한다(admin_action 행 SENT). 트랜잭션은 여기서 연다.

    잠금 대기 초과 예외는 그대로 올린다(웹이 503 BUSY로 바꿈). 역할은 보지 않는다(웹 몫).
    """
    try:
        with conn.transaction():
            return _place(conn, req)
    except _KeyRace:
        # 같은 키가 동시에 들어옴: 먼저 커밋된 쪽을 새 트랜잭션에서 읽어 답한다
        with conn.transaction():
            return _replay_or_conflict(conn, req)


def _place(conn: psycopg.Connection, req: AdminCommandIn) -> AdminCommandView | PlaceError:
    found = _replay_or_conflict(conn, req)
    if found is not None:
        return found
    spec = COMMANDS[req.command]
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
            return PlaceError(404, "UNKNOWN_ROBOT",
                              "팔 이름이 아님" if spec.targets is ARMS else "Pode 이름이 아님")
        robot_id = req.target
    payload = {"via": req.via, "confirm": req.confirm}
    if req.mark_missing:
        payload["mark_missing"] = req.mark_missing
    if req.basket:
        payload["basket"] = req.basket
    try:
        with conn.transaction():  # SAVEPOINT: 충돌해도 바깥 트랜잭션은 산다
            conn.execute(
                "INSERT INTO admin_action (account_id, action, order_id, trip_id, robot_id, "
                "request_id, result, payload) VALUES (%s, %s, %s, %s, %s, %s, 'SENT', %s)",
                (req.account_id, action_of(req.command, req.mark_missing), order_id, trip_id,
                 robot_id, req.request_id, Jsonb(payload)))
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
    if row[1] != action_of(req.command, req.mark_missing):
        return conflict
    view, _ = _view_of(row, None, True)
    # via · confirm은 비교하지 않는다. mark_missing · basket은 비교한다(없으면 빈 칸)
    if (row[2] != req.account_id or view.target != req.target
            or (row[8] or {}).get("mark_missing", {}) != req.mark_missing
            or (row[8] or {}).get("basket", "") != req.basket):
        return conflict
    return view


def read_command(conn: psycopg.Connection, request_id: str) -> AdminCommandView | None:
    row = conn.execute(f"SELECT {_COLUMNS} FROM admin_action WHERE request_id = %s",
                       (request_id,)).fetchone()
    if row is None or row[1] not in _COMMAND_OF_ACTION:
        return None
    status = None
    if row[3] is not None:
        r = conn.execute("SELECT status FROM trip WHERE trip_id = %s", (row[3],)).fetchone()
        status = r[0] if r else None
    return _view_of(row, status, False)[0]


# ---- 보내기 결과 쓰기 (설계 4.2 ②~⑦). 각 함수가 자기 트랜잭션을 연다 ----
@dataclass(frozen=True)
class SendItem:
    request_id: str
    command: str
    target: str
    expired: bool        # created_at <= now() - window
    mark_missing: dict[str, int] = field(default_factory=dict)  # kind → 수 (resume_fill)
    basket: str = ""     # reinstate의 바구니 상태(BASKETS)


def pending_sends(conn: psycopg.Connection, window_s: float) -> list[SendItem]:
    """아직 보낼 · 답을 기다리는 행(SENT, 끝 상태 없음). 창이 지난 행도 돌려준다(Task 4가 가름)."""
    rows = conn.execute(
        "SELECT request_id, action, trip_id, robot_id, "
        "created_at <= now() - make_interval(secs => %s), payload "
        "FROM admin_action WHERE result = 'SENT' AND final_result IS NULL AND action = ANY(%s) "
        "ORDER BY created_at, action_id", (window_s, [a for s in COMMANDS.values() for a in s.actions])
    ).fetchall()
    out = []
    for request_id, action, trip_id, robot_id, expired, payload in rows:
        command = _COMMAND_OF_ACTION[action]
        target = trip_id if COMMANDS[command].target_field == "trip_id" else robot_id
        out.append(SendItem(request_id, command, target, expired,
                            dict((payload or {}).get("mark_missing", {})),
                            (payload or {}).get("basket", "")))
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
    target = row[2] if COMMANDS[command].target_field == "trip_id" else row[3]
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
