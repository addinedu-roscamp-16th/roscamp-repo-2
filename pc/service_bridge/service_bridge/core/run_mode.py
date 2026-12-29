# ---- 작업 모드 (로드맵 #9, ROS 의존 없음) ----
# run_state 한 줄(현재 값)과 admin_action 한 줄(누른 기록, result LOCAL)을 한 트랜잭션에 쓴다.
# RunModeSync는 central로 보낼 때와 다시 보낼 때를 판단한다(보내기 자체는 브리지 노드 몫).
from collections.abc import Callable
from dataclasses import dataclass

import psycopg
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from service_bridge.core.types import PlaceError

RUN_MODES = ("RUN", "PAUSE")
ACTIONS = {"RUN": "SERVICE_RESUME", "PAUSE": "SERVICE_PAUSE"}
_DEFAULT = "PAUSE"  # 줄이 없으면 정지로 본다


@dataclass(frozen=True)
class RunModeOut:
    run_mode: str
    changed: bool
    replayed: bool = False   # 같은 키로 다시 온 요청(아무것도 쓰지 않음)


@dataclass(frozen=True)
class RunModeView:
    run_mode: str
    applied: bool            # central이 이 값을 받아 적용했는가


INITIAL_VIEW = RunModeView(_DEFAULT, False)


class _KeyRace(Exception):
    """다른 접수가 같은 키를 먼저 커밋했다 (admin_action_request_id_key 충돌)."""


def read_run_mode(conn: psycopg.Connection) -> str:
    row = conn.execute("SELECT run_mode FROM run_state WHERE id = 1").fetchone()
    return row[0] if row else _DEFAULT


def write_run_mode(conn: psycopg.Connection, mode: str, account_id: int | None, via: str,
                   close_id: int | None = None, *, request_id: str | None = None,
                   extra: dict | None = None) -> str:
    """작업 모드를 바꾸고 admin_action 한 줄을 쓴다. 이전 값을 돌려준다.

    부르는 쪽이 이미 run_state FOR UPDATE를 쥔 트랜잭션 안에서 부른다(여기서 트랜잭션을 열지 않음).
    값이 바뀔 때만 쓴다. 같으면 아무것도 쓰지 않는다.
    request_id: admin_action.request_id(마감은 NULL, 모드 전환은 요청 키). extra: payload에 더할 칸
    (모드 전환은 {"switch": {from, to}}, 7회차 C-15 설계 3-3 (바)). 기본 칸(from · to · via)은 덮지 못한다.
    """
    row = conn.execute("SELECT run_mode FROM run_state WHERE id = 1").fetchone()
    if row is None:
        raise RuntimeError("run_state 줄이 없음")
    before = row[0]
    if before != mode:
        conn.execute("UPDATE run_state SET run_mode = %s, updated_by = %s WHERE id = 1",
                     (mode, account_id))
        conn.execute(
            "INSERT INTO admin_action (account_id, action, close_id, request_id, result, payload) "
            "VALUES (%s, %s, %s, %s, 'LOCAL', %s)",
            (account_id, ACTIONS[mode], close_id, request_id,
             # 기본 칸을 뒤에: extra가 from · to · via를 덮지 못한다(Task 5 검토 S5)
             Jsonb({**(extra or {}), "from": before, "to": mode, "via": via})))
    return before


def pause_by_tool(conn: psycopg.Connection) -> bool:
    """사람 없이 도구가 작업 모드를 정지로 쓴다(시험 DB 준비 도구, 7회차 C-15 설계 3-5). 바뀌었으면 True.

    부르는 쪽 트랜잭션 안에서 부른다. `run_state FOR UPDATE` 뒤 값이 정지가 아닐 때만 바꾸고
    `updated_by`는 NULL(사람이 쓰지 않음, order_db.sql run_state 주석). admin_action 줄은 남기지 않는다:
    기록은 누른 사람의 것이고, 도구의 흔적은 도구 출력("작업 모드 정지")이다.
    """
    conn.execute("SELECT run_mode FROM run_state WHERE id = 1 FOR UPDATE")
    return conn.execute("UPDATE run_state SET run_mode = 'PAUSE', updated_by = NULL "
                        "WHERE id = 1 AND run_mode <> 'PAUSE'").rowcount > 0


def set_run_mode(conn: psycopg.Connection, mode: str, account_id: int, key: str, *,
                 switching: Callable[[], bool] = lambda: False,
                 estop: Callable[[], bool | None] = lambda: None) -> RunModeOut | PlaceError:
    """작업 모드를 바꾸고 admin_action 한 줄을 남긴다. 트랜잭션은 여기서 연다.

    잠금 대기 초과 예외는 그대로 올린다(웹이 503 BUSY로 바꿈). mode · 역할은 보지 않는다(웹 몫).
    같은 값으로 눌러도 기록은 남긴다(changed=False). 마감 중이면 409 CLOSING.
    switching: 운영 모드 전환이 진행 중인가. run_state 잠금을 쥐고 마감을 본 뒤에 부른다(7회차 C-15
    설계 3-3 (나)). 참이면 RUN만 409 MODE_SWITCHING, PAUSE는 받는다.
    estop: 비상정지 중인가(True 중 · False 아님 · None 모름). 같은 잠금 뒤 같은 키 답 다음에 부른다.
    RUN은 True · None이면 409 ESTOP(인자를 빠뜨리면 모름 = 안전한 쪽), PAUSE는 받는다.
    마감(close.py)은 이 함수 대신 write_run_mode를 쓴다.
    """
    try:
        with conn.transaction():
            return _set(conn, mode, account_id, key, switching, estop)
    except _KeyRace:
        # 같은 키가 동시에 들어옴: 먼저 커밋된 쪽을 새 트랜잭션에서 읽어 답한다
        with conn.transaction():
            found = _replay_or_conflict(conn, mode, account_id, key)
        return found if found is not None else PlaceError(
            409, "IDEMPOTENCY_CONFLICT", "같은 키로 다른 본문이 왔음")


def _set(conn: psycopg.Connection, mode: str, account_id: int, key: str,
         switching: Callable[[], bool],
         estop: Callable[[], bool | None]) -> RunModeOut | PlaceError:
    row = conn.execute("SELECT run_mode FROM run_state WHERE id = 1 FOR UPDATE").fetchone()
    found = _replay_or_conflict(conn, mode, account_id, key)
    if found is not None:
        return found     # 같은 키 다시 보냄은 마감 검사보다 먼저: 처음 답을 그대로 낸다
    if mode == "RUN" and (stopped := estop()) is not False:    # True · None(모름) 모두 거절
        return PlaceError(409, "ESTOP", "비상정지 중에는 작업을 시작할 수 없음",
                          {"estop": "ACTIVE" if stopped else "UNKNOWN"})
    # 마감 검사는 행 잠금을 얻은 뒤 별도 SELECT로 읽는다(read committed에서 최신 상태를 보려고)
    if conn.execute("SELECT 1 FROM stock_close WHERE status = 'IN_PROGRESS'").fetchone():
        return PlaceError(409, "CLOSING", "마감 중에는 작업 모드를 바꿀 수 없음")
    if mode == "RUN" and switching():
        return PlaceError(409, "MODE_SWITCHING", "모드 전환 중에는 작업을 시작할 수 없음")
    before = row[0] if row else _DEFAULT
    changed = before != mode
    if row is None:
        conn.execute(
            "INSERT INTO run_state (id, run_mode, updated_by) VALUES (1, %s, %s) "
            "ON CONFLICT (id) DO UPDATE SET run_mode = EXCLUDED.run_mode, "
            "updated_by = EXCLUDED.updated_by", (mode, account_id))
    elif changed:
        conn.execute("UPDATE run_state SET run_mode = %s, updated_by = %s WHERE id = 1",
                     (mode, account_id))
    try:
        with conn.transaction():  # SAVEPOINT: 충돌해도 바깥 트랜잭션은 산다
            conn.execute(
                "INSERT INTO admin_action (account_id, action, request_id, result, payload) "
                "VALUES (%s, %s, %s, 'LOCAL', %s)",
                (account_id, ACTIONS[mode], key,
                 Jsonb({"from": before, "to": mode, "via": "button"})))
    except UniqueViolation as e:
        if e.diag.constraint_name == "admin_action_request_id_key":
            raise _KeyRace() from e
        raise
    return RunModeOut(mode, changed)


def _replay_or_conflict(conn: psycopg.Connection, mode: str, account_id: int,
                        key: str) -> RunModeOut | PlaceError | None:
    row = conn.execute("SELECT action, account_id, payload FROM admin_action "
                       "WHERE request_id = %s", (key,)).fetchone()
    if row is None:
        return None
    action, account, payload = row
    if action != ACTIONS[mode] or account != account_id:
        return PlaceError(409, "IDEMPOTENCY_CONFLICT", "같은 키로 다른 본문이 왔음")
    # 처음 답을 그대로 낸다(그 뒤 값이 바뀌었어도)
    return RunModeOut(mode, payload["from"] != payload["to"], True)


class RunModeSync:
    """central에 작업 모드를 보낼 때를 정한다. 시간은 monotonic 초를 받는다(시계를 읽지 않음)."""

    TRIES = 5
    RETRY_SEC = 1.0
    SLOW_SEC = 10.0
    REJECTED_SEC = 30.0

    def __init__(self) -> None:
        self._cur: tuple[str, str] | None = None   # 지금 목표 (boot_id, want)
        self._sending = False
        self._tries = 0
        self._next_at = 0.0
        self._rejected_logged = False
        self._applied: tuple[str, str] | None = None

    def is_applied(self, boot_id: str | None, want: str | None) -> bool:
        return boot_id is not None and want is not None and self._applied == (boot_id, want)

    def next_send(self, now: float, boot_id: str | None, view: str,
                  want: str | None) -> tuple[str, str] | None:
        if boot_id is not None and want is not None and (boot_id, want) != self._cur:
            # 목표가 바뀜: 횟수를 비우고 바로 보낼 수 있게 한다
            self._cur = (boot_id, want)
            self._tries = 0
            self._next_at = 0.0
            self._rejected_logged = False
        if self._sending or view == "LOST" or boot_id is None or want is None:
            return None
        if self._applied == self._cur or now < self._next_at:
            return None
        # 다른 값을 실제로 보냄: central이 받았을 수 있으니 옛 반영 표시를 지운다
        self._applied = None
        self._sending = True
        return self._cur

    def on_answer(self, now: float, sent: tuple[str, str], accepted: bool | None) -> str:
        self._sending = False
        if sent != self._cur:
            # 늦게 온 옛 목표의 답: 그 목표만 반영으로 적고 새 목표는 바로 보낸다
            if accepted:
                self._applied = sent
            return "stale"
        if accepted:
            self._applied = sent
            return "applied"
        if accepted is False:
            self._tries = 0
            self._next_at = now + self.REJECTED_SEC
            first = not self._rejected_logged
            self._rejected_logged = True
            return "rejected_first" if first else "rejected"
        self._tries += 1
        if self._tries < self.TRIES:
            self._next_at = now + self.RETRY_SEC
            return "retry"
        self._next_at = now + self.SLOW_SEC
        return "slow" if self._tries == self.TRIES else "retry"
