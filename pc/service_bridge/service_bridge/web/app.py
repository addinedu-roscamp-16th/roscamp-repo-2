# ---- FastAPI 앱: 주문 접수 · 스냅샷 REST, 고객 · 관리자 WS, LISTEN 사건 전달 (설계 5 · 7) ----
import asyncio
import contextlib
import datetime
import logging
import re
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import anyio.from_thread
import psycopg
from fastapi import Depends, FastAPI, Header, Query, Request, WebSocket
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg.errors import LockNotAvailable, QueryCanceled
from psycopg_pool import PoolTimeout, TooManyRequests
from pydantic import BaseModel, ConfigDict, Field

from service_bridge.core import snapshot
from service_bridge.core.customer import rl_wait_of
from service_bridge.core.events import Outgoing, envelope, read_event, route
from service_bridge.core.admin_commands import (ADMIN_ROLES, COMMANDS, MISSING_QTY_MAX,
                                                AdminCommandIn, check_key,
                                                kinds_of_products, place_command, read_command,
                                                replay_command)
from service_bridge.core.close import (CloseOk, CountItem, cancel_close, confirm_close,
                                       open_counting, save_counts, start_close)
from service_bridge.core.estop import EStopState
from service_bridge.core.close_view import close_counts, read_close_view
from service_bridge.core.db import DbHolder, DbSnap
from service_bridge.core.intake import (account_exists, account_role, check_shape, find_replay,
                                        place_order)
from service_bridge.core.mode_switch import MODES, ModeSwitcher, SwitchPorts
from service_bridge.core.run_mode import INITIAL_VIEW, RUN_MODES, RunModeView, set_run_mode
from service_bridge.core.stock import (check_inbound, check_outbound, correctable_inbound,
                                       inbound, outbound, read_available)
from service_bridge.core.stock_ledger import LEDGER_LIMIT_DEFAULT, LEDGER_LIMIT_MAX, read_ledger
from service_bridge.core.types import (InboundRequest, OrderLine, OrderRequest, OutboundRequest,
                                       PlaceError, PlaceOk)
from service_bridge.web.hub import Client, Hub
from service_bridge.web.listener import ListenerSlot

log = logging.getLogger("service_bridge.web")

ROBOTS_PERIOD = 0.2   # robots · work_state를 보내는 간격(초). 새 값이 있을 때만 보낸다
# 마감이 실사 전(WAIT_HOLD · WAITING)이면 이 간격(초)마다 다시 읽는다. 정지 반영 10초 경과(HOLD_SETTLING)는
# DB 사건 없이 풀리기 때문 (7회차 C-13)
CLOSE_RECHECK_PERIOD = 1.0
_CLOSE_RECHECK_PHASES = ("WAIT_HOLD", "WAITING")
CLOSE_UNKNOWN_ACCOUNT = 4404
# 화면 파일 폴더 (N-07). 설치본에도 같은 자리에 깔린다(setup.py package_data)
STATIC_DIR = Path(__file__).resolve().parent / "static"
# 잠금 · 풀 대기 초과, 기다리는 요청 넘침, statement_timeout: 잠시 뒤 다시 보내면 되는 오류 (503 BUSY)
BUSY_ERRORS = (LockNotAvailable, PoolTimeout, TooManyRequests, QueryCanceled)
# 전환 절차(다른 스레드)가 이벤트 루프의 일을 기다리는 한도(초). 리스너 멈춤 대기(2초)보다 길게
WEB_SWITCH_TIMEOUT = 5.0
# confirm_clear의 zone_ids: 구역 코드 모양과 최대 개수(명세 3.1)
ZONE_ID_RE = re.compile(r"[A-Z][A-Z0-9_]{0,31}")
ZONE_IDS_MAX = 8


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


# ---- 오류 답: {"code", "message", "detail"} (설계 5.1) ----
class ApiError(Exception):
    def __init__(self, error: PlaceError, headers: dict | None = None):
        self.error = error
        self.headers = headers


def _error_response(e: PlaceError, headers: dict | None = None) -> JSONResponse:
    return JSONResponse(status_code=e.status, headers=headers,
                        content={"code": e.code, "message": e.message, "detail": e.detail})


# ---- 고객 구분을 읽는 유일한 곳. 인증을 붙일 때 이 함수만 바꾼다 ----
def current_account(conn: psycopg.Connection, account_id: int | None,
                    roles: frozenset[str] | None = None) -> int:
    """roles가 있으면 그 역할의 계정만 받는다(관리 명령은 ADMIN · DEV)."""
    if account_id is None or not account_exists(conn, account_id):
        raise ApiError(PlaceError(404, "UNKNOWN_ACCOUNT", "모르는 계정"))
    if roles is not None and account_role(conn, account_id) not in roles:
        raise ApiError(PlaceError(403, "NOT_ADMIN", "관리자 계정이 아님"))
    return account_id


# 마감 상자의 "아직 DB를 읽지 못함". None(마감이 한 번도 없음)과 구분한다 (7회차 C-13 R-02)
_UNKNOWN = object()


# ---- 브리지가 가진 마지막 값 (로봇 상태 · central 상태, 브리지 → 웹) ----
class LatestBox:
    """마지막 값만 쥔다. put은 어느 스레드에서 불러도 되고, 값은 이벤트 루프 스레드에서 바뀐다."""

    def __init__(self, initial):
        self._value = initial
        self.version = 0
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock = threading.Lock()

    def bind(self, loop: asyncio.AbstractEventLoop | None) -> None:
        with self._lock:
            self._loop = loop

    def put(self, value) -> None:
        """value는 바꾸지 않는 값으로 넘긴다(목록이면 새 목록)."""
        with self._lock:
            loop = self._loop
        if loop is None:
            self._set(value)  # 루프가 아직 없음(켜기 전 · 끈 뒤): 그대로 둔다
            return
        try:
            loop.call_soon_threadsafe(self._set, value)
        except RuntimeError:  # 루프가 닫힘
            self._set(value)

    def _set(self, value) -> None:
        self._value = value
        self.version += 1

    def latest(self):
        return self._value


# ---- 주문 요청 본문 ----
class _Item(BaseModel):
    model_config = ConfigDict(strict=True)
    product_id: int
    qty: int


class _MissingItem(BaseModel):
    """관리 명령 mark_missing 줄. TripCommand에 int32로 실리므로 qty 상한을 둔다(넘으면 400)."""
    model_config = ConfigDict(strict=True)
    product_id: int
    qty: int = Field(le=MISSING_QTY_MAX)


class _OrderBody(BaseModel):
    model_config = ConfigDict(strict=True)
    account_id: int
    items: list[_Item]


class _RunModeBody(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    account_id: int
    mode: str


# ---- 운영 모드 전환 · 전환 취소 본문 (7회차 C-15 TM-01 · TM-05, 명세 3.1). 모르는 칸은 거절 ----
class _SystemModeBody(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    account_id: int
    mode: str                     # NORMAL · TEST (웹이 검사)


class _SwitchCancelBody(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    account_id: int


class _CommandBody(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    account_id: int
    trip_id: str | None = None
    robot_id: str | None = None
    via: Literal["button", "script"] = "button"
    confirm: dict | None = None
    mark_missing: list[_MissingItem] | None = None  # resume_fill 전용
    basket: Literal["EMPTY", "NONE"] | None = None  # reinstate 전용(Reinstate.srv BASKET_*)
    zone_ids: list[str] | None = None  # confirm_clear 전용(0 ~ 8개, 대문자 구역 코드)


# ---- 시험 API 본문 (7회차 C-15 TM-13, 명세 3.1). 모르는 칸은 거절 ----
class _ForceBody(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    account_id: int
    robot_id: str
    kind: str                     # CONDITION · STATE · CLEAR (check_force가 검사)
    key: str = ""
    value: str = ""


class _RobotBody(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    account_id: int
    robot_id: str


class _OutboundBody(BaseModel):
    """재고 반출 본문(C-03 설계 4-3). 한 요청 = 한 상품."""
    model_config = ConfigDict(strict=True, extra="forbid")
    account_id: int
    product_id: int
    qty: int
    reason: str                   # LOST · DAMAGED · EXPIRED · INPUT_ERROR · OTHER
    note: str | None = None
    trip_id: str | None = None    # [보충 불가]에서 온 반출이면 그 운반 건
    corrects_ledger_id: int | None = None  # INPUT_ERROR면 반드시: 되돌리는 입고 기록


class _InboundBody(BaseModel):
    """재고 입고 본문(TT-126). 한 요청 = 한 상품."""
    model_config = ConfigDict(strict=True, extra="forbid")
    account_id: int
    product_id: int
    qty: int
    reason: str                   # REGULAR · ADDITIONAL · OTHER
    note: str | None = None


# ---- 재고 마감 본문 (7회차 C-13, 명세 3.1). 모르는 칸은 거절 ----
class _CloseBody(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    account_id: int


class _CancelBody(_CloseBody):
    note: str | None = None


class _CountIn(BaseModel):
    """실사 저장 한 줄. 칸이 없음 · null · 값을 model_fields_set으로 가린다(CountItem)."""
    model_config = ConfigDict(strict=True, extra="forbid")
    product_id: int
    counted_qty: int | None = None
    reason: str | None = None
    note: str | None = None


class _CountsBody(_CloseBody):
    items: list[_CountIn]


class _AlertResolution(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    alert_id: int
    resolution: str            # COUNTED_ALREADY · NO_STOCK_IMPACT (core가 검사)


class _ConfirmBody(_CloseBody):
    alerts: list[_AlertResolution] = Field(default_factory=list)


def _count_items(items: list[_CountIn]) -> list[CountItem]:
    """요청 줄을 CountItem으로. 수량 · 사유 · 메모 칸이 하나도 없는 줄은 400(빈 이력 줄을 쓰지 않게)."""
    out = []
    for it in items:
        given = it.model_fields_set
        if not given & {"counted_qty", "reason", "note"}:
            raise ApiError(PlaceError(400, "BAD_REQUEST", "바꿀 칸이 없는 줄",
                                      {"product_id": it.product_id}))
        out.append(CountItem(it.product_id, "counted_qty" in given, it.counted_qty,
                             bool(given & {"reason", "note"}), it.reason, it.note))
    return out


def _close_reply(res: CloseOk) -> dict:
    return {"close_id": res.close_id, "status": res.status, "run_mode": res.run_mode}


# ---- 전환 절차가 웹에 시키는 일 셋 (TM-04, 설계 3-2 "알림 연결 · 열린 화면") ----
@dataclass(frozen=True)
class WebSwitchPort:
    """app.state.web_switch. 이벤트 루프 밖 스레드(전환 타이머)에서 부르는 동기 함수들.
    안에서 이벤트 루프에 넘기고 끝날 때까지(WEB_SWITCH_TIMEOUT초) 기다린다. 넘으면 TimeoutError.
    순서는 부르는 쪽이 지킨다: stop_listener → 묶음 바꿈 → start_listener → reset_screens."""
    stop_listener: Callable[[], None]       # 옛 DB 리스너를 멈추고 끝날 때까지 기다림
    start_listener: Callable[[str], None]   # 그 DSN으로 새 리스너
    reset_screens: Callable[[], None]       # 마감 · 재고 다시 읽기를 걸고 열린 화면 연결을 모두 끊음


def create_app(db: DbHolder,
               wake_dispatch: Callable[[], None],
               wake_commands: Callable[[], None] = lambda: None,
               wake_run_mode: Callable[[], None] = lambda: None,
               switcher: ModeSwitcher | None = None,
               estop: EStopState | None = None,
               estop_url: str = "") -> FastAPI:
    """db: 시작된 쥐개. 웹은 묶음의 web_pool(웹 전용 동기 풀)과 dsn(LISTEN 전용 연결 주소),
    모드(NORMAL · TEST)를 여기서 읽는다(TM-04). 요청 하나는 처음에 db.current()를 한 번 읽고
    그 값만 쓴다(P7). 스냅샷 만들기 · ticker · 재고 · 마감 일꾼 · 사건 읽기는 부를 때마다 읽는다.
    wake_dispatch: 브리지 넘기기 깨우기(어느 스레드에서 불러도 됨).
    wake_commands: 관리 명령 보내기 깨우기(같음). wake_run_mode: 작업 모드 보내기 깨우기(같음).
    switcher: 운영 모드 전환기(TM-03, main.build가 만들어 넘김). None이면 포트가 빈 전환기(웹 시험용:
    전환 API는 ②에서 멈춤). 전환 · 취소 API, 작업 시작 · 마감 시작의 전환 확인, work_state.switch가 쓴다.
    estop: 비상정지 값 칸(노드와 함께 씀, ES-04). None이면 새 칸 = 값 모름. estop_url: 화면이 부를 주소(관리자 스냅샷)"""
    if switcher is None:
        switcher = ModeSwitcher(db, SwitchPorts())
    if estop is None:
        estop = EStopState()

    def _mode() -> str:
        return db.current().mode

    def _web_pool():
        return db.current().bundle.web_pool

    robots = LatestBox([])
    # 브리지가 /central/state를 한 번도 못 받은 동안은 LOST (central_watch.VIEW_LOST)
    central = LatestBox("LOST")
    # 브리지가 DB에서 읽은 마지막 작업 모드와 central 반영 여부. 못 읽었으면 PAUSE (설계 4.5)
    run_mode = LatestBox(INITIAL_VIEW)
    # 가장 최근 마감의 work_state.close (close_view.read_close_view). 처음엔 "아직 모름"(_UNKNOWN),
    # 켜질 때 DB에서 채움. 모르는 동안 work_state는 close 칸을 싣지 않는다(화면이 이전 값을 지킴)
    close = LatestBox(_UNKNOWN)

    # ---- 첫 메시지 만들기 (DB 읽기는 스레드로) ----
    # snap: 요청이 처음 읽은 값(REST). 없으면 지금 값(WS 첫 메시지 · 다시 보내기)
    def _customer_snapshot(account_id: int, snap: DbSnap | None = None) -> dict:
        snap = snap or db.current()
        with snap.bundle.web_pool.connection() as conn:
            return snapshot.customer_snapshot(conn, account_id, snap.mode,
                                              run_mode.latest().run_mode)

    def _admin_snapshot(latest: list[dict], central_view: str, run_view: RunModeView,
                        snap: DbSnap | None = None) -> dict:
        # 마감 단계 · 실사 저장 상태는 메모리 상자가 아니라 DB에서 읽는다(재접속 · 재시작 뒤 복원).
        # 운영 모드 전환 상태는 전환기 메모리(TM-03)
        snap = snap or db.current()
        with snap.bundle.web_pool.connection() as conn:
            return snapshot.admin_snapshot(conn, snap.mode, latest, central_view, run_view,
                                           read_close_view(conn), close_counts(conn),
                                           switcher.view(), estop.get(), estop_url)

    async def build_snapshot(client: Client, snap: DbSnap | None = None) -> list[dict]:
        # snap: 고객 WS 첫 메시지는 계정을 확인한 값을 그대로 쓴다(Task 4 검토 W1). 다시 보내기는 None
        if client.audience == "admin":
            data = await asyncio.to_thread(_admin_snapshot, robots.latest(), central.latest(),
                                         run_mode.latest())
            return [envelope("snapshot", data, _now())]
        data = await asyncio.to_thread(_customer_snapshot, client.account_id, snap)
        msgs = [envelope("snapshot", data, _now())]
        if data["notice"] is not None:
            msgs.append(envelope("customer_notice", data["notice"], _now()))
        return msgs

    hub = Hub(build_snapshot)

    # ---- stock 다시 보내기: 접수 뒤 · trip_changed 사건 뒤 (C-03 설계 4-3) ----
    # 가용은 운반 건이 끝나거나(취소 · 출고) 못 담은 수가 바뀔 때 늘어난다. 요청은 이벤트 루프에서만 받고
    # 일꾼 하나가 차례로 읽고 보낸다(늦게 읽은 값이 먼저 보낸 값 뒤에 가지 않게). 일꾼이 도는 동안 온
    # 요청은 한 번 더 읽기로 묶고, 지난번 보낸 값과 같으면 보내지 않는다(같은 접수의 사건이 여럿이어도 한 번)
    # closing: 끝내는 중이면 새 일꾼을 띄우지 않는다
    stock_push = {"dirty": False, "task": None, "sent": None, "closing": False}

    def _read_stock() -> dict:
        with _web_pool().connection() as conn:
            return snapshot.stock(conn)

    async def _stock_worker() -> None:
        try:
            while stock_push["dirty"]:
                stock_push["dirty"] = False
                try:
                    data = await asyncio.to_thread(_read_stock)
                    if data == stock_push["sent"]:
                        continue
                    msg = envelope("stock", data, _now())
                    await hub.deliver([Outgoing("admin", None, msg),
                                       Outgoing("customer", None, msg)])
                    stock_push["sent"] = data
                except Exception:
                    # 다음 요청(접수 · 사건) 때 다시 읽는다
                    log.exception("stock 보내기 실패")
        finally:
            stock_push["task"] = None

    def request_stock() -> None:
        """stock을 다시 보내 달라고 한다. 이벤트 루프 스레드에서만 부른다."""
        if stock_push["closing"]:
            return
        stock_push["dirty"] = True
        if stock_push["task"] is None:
            stock_push["task"] = asyncio.create_task(_stock_worker())

    # ---- 마감 상태 다시 읽기 (7회차 C-13): 재고 일꾼과 같은 모양 ----
    # 부르는 때: stock_close 알림, trip_changed · alert_raised · alert_resolved 사건, 마감 API 성공,
    # 켜질 때 · LISTEN 다시 붙을 때, 실사 전 단계의 1초 주기. 지난번 값과 다를 때만 상자를 바꾸고,
    # 상자 버전이 바뀌면 robots_ticker가 work_state를 다시 보낸다
    close_push = {"dirty": False, "task": None, "sent": _UNKNOWN, "closing": False}

    def _read_close() -> dict | None:
        with _web_pool().connection() as conn:
            return read_close_view(conn)

    async def _close_worker() -> None:
        try:
            while close_push["dirty"]:
                close_push["dirty"] = False
                try:
                    data = await asyncio.to_thread(_read_close)
                    if data != close_push["sent"]:
                        close_push["sent"] = data
                        close.put(data)
                except Exception:
                    # 다음 요청(알림 · 사건 · 1초 주기) 때 다시 읽는다
                    log.exception("마감 상태 읽기 실패")
        finally:
            close_push["task"] = None

    def request_close() -> None:
        """마감 상태를 다시 읽어 달라고 한다. 이벤트 루프 스레드에서만 부른다."""
        if close_push["closing"]:
            return
        close_push["dirty"] = True
        if close_push["task"] is None:
            close_push["task"] = asyncio.create_task(_close_worker())

    async def on_status(payload: dict) -> None:
        # 순번 없는 상태 알림 (stock_close INSERT · UPDATE, order_db_extra.sql fn_notify_change)
        if payload.get("t") == "stock_close":
            request_close()

    async def on_reconnect() -> None:
        # 끊긴 동안 놓친 마감 알림이 있을 수 있다
        request_close()
        await hub.resend_snapshots()

    # ---- LISTEN이 받은 사건 하나: 읽기 → 나누기 → 보내기 ----
    def _read(seq: int):
        # 리스너가 붙은 DB = 지금 묶음의 DB(전환은 리스너를 멈춘 뒤 묶음을 바꾼다)
        with _web_pool().connection() as conn:
            row = read_event(conn, seq)
            # RL 상품 준비 중인 주문은 고객 말이 달라진다. 주문 상태 사건이거나 끝난 운반 건 사건일 때만 본다
            rl = None
            if row is not None and (row[0] == "order_changed" or (
                    row[0] == "trip_changed" and row[1].get("status") in snapshot.TERMINAL)):
                rl = rl_wait_of(conn, row[1]["order_id"])
            return row, rl

    async def on_seq(seq: int) -> None:
        try:
            row, rl_wait = await asyncio.to_thread(_read, seq)
        except psycopg.OperationalError:
            # 일시 DB 오류(풀 대기 초과 등): 커밋된 사건을 놓쳤으니 다시 붙을 때처럼 스냅샷으로 맞춘다.
            # 데이터 오류(줄 없음 · 잘못된 data)는 아래처럼 로그만 남기고 다음 사건으로
            log.exception("ws_event seq %d 읽기 실패, 모든 연결에 스냅샷 다시 보냄", seq)
            request_close()
            try:
                await hub.resend_snapshots()
            except Exception:
                log.exception("스냅샷 다시 보내기 실패")
            return
        if row is None:
            log.warning("ws_event seq %d 줄이 없음", seq)
            return
        event_type, data = row
        if event_type == "trip_changed":
            # 가용이 바뀌었을 수 있다: 같은 때 여러 사건이 와도 한 번 읽어 보낸다
            request_stock()
        if event_type in ("trip_changed", "alert_raised", "alert_resolved"):
            # 마감을 막는 운반 건 · 알림이 바뀌었을 수 있다 (막는 목록 다시 계산)
            request_close()
        outgoings = route(event_type, seq, data, _now(), rl_wait)
        if not outgoings:
            log.debug("보내지 않는 사건 %s seq %d", event_type, seq)
            return
        await hub.deliver(outgoings)

    def on_connect(pid: int) -> None:
        app.state.listener_pid = pid

    # 리스너 자리 하나: 켤 때 지금 묶음 DB로 띄우고, 전환 때 옮긴다(web_switch)
    listener = ListenerSlot(on_seq, on_reconnect, on_connect, on_status)

    # ---- robots · work_state: 0.2초마다, 바뀌었을 때만 관리자에게 ----
    async def robots_ticker() -> None:
        sent, sent_central, sent_run = robots.version, central.version, run_mode.version
        sent_close, sent_switch = close.version, switcher.version
        sent_estop = estop.version
        sent_mode = _mode()
        sent_notice = snapshot.customer_notice(sent_mode, run_mode.latest().run_mode)
        recheck_every = max(1, round(CLOSE_RECHECK_PERIOD / ROBOTS_PERIOD))
        ticks = 0
        while True:
            await asyncio.sleep(ROBOTS_PERIOD)
            ticks += 1
            if ticks % recheck_every == 0:
                view = close.latest()
                if isinstance(view, dict) and view["phase"] in _CLOSE_RECHECK_PHASES:
                    request_close()
            out = []
            if robots.version != sent:
                sent = robots.version
                out.append(Outgoing("admin", None, envelope(
                    "robots", {"robots": robots.latest()}, _now())))
            mode = _mode()
            estop_version = estop.version       # 값보다 먼저 읽음(같은 까닭)
            switch_version = switcher.version   # view보다 먼저 읽음: 그 사이 바뀌면 다음 틱에 다시 보냄
            if (central.version != sent_central or run_mode.version != sent_run
                    or close.version != sent_close or mode != sent_mode
                    or switch_version != sent_switch or estop_version != sent_estop):
                # central 상태 · 작업 모드 · 마감 상태 · 운영 모드 · 전환 상태가 바뀜: work_state를 다시 보낸다
                # (재시작 설계 6.4, 로드맵 #9, 7회차 C-13, TM-04 · TM-05)
                sent_central, sent_run, sent_close = central.version, run_mode.version, close.version
                sent_mode, sent_switch = mode, switch_version
                sent_estop = estop_version
                view = close.latest()
                state = snapshot.work_state(mode, central.latest(), run_mode.latest(),
                                            None if view is _UNKNOWN else view, switcher.view(),
                                            estop.get())
                if view is _UNKNOWN:
                    del state["close"]   # 첫 읽기 전: "마감 없음"(null)과 구분되게 칸을 뺀다
                out.append(Outgoing("admin", None, envelope("work_state", state, _now())))
                # 고객 안내가 지난번과 다르면 모든 고객에게 (None이면 빈 글로 지움)
                notice = snapshot.customer_notice(mode, run_mode.latest().run_mode)
                if notice != sent_notice:
                    sent_notice = notice
                    out.append(Outgoing("customer", None, envelope(
                        "customer_notice", notice or {"kind": "", "message": ""}, _now())))
            if out:
                await hub.deliver(out)

    # ---- 전환 절차가 부르는 웹 쪽 일 (app.state.web_switch) ----
    loop_box: dict = {"loop": None}   # lifespan 동안의 이벤트 루프

    def _on_loop(make_coro):
        """이벤트 루프에서 make_coro()를 돌리고 끝날 때까지 기다린다(다른 스레드 전용)."""
        loop = loop_box["loop"]
        if loop is None:
            raise RuntimeError("웹이 켜져 있지 않음")
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            raise RuntimeError("web_switch는 이벤트 루프 밖 스레드에서 부른다(기다리면 멈춤)")
        fut = asyncio.run_coroutine_threadsafe(make_coro(), loop)
        try:
            return fut.result(timeout=WEB_SWITCH_TIMEOUT)
        except TimeoutError:
            fut.cancel()   # 늦게 끝나 순서가 뒤섞이지 않게
            raise

    async def _stop_listener() -> None:
        await listener.stop()

    async def _start_listener(new_dsn: str) -> None:
        # 넘겨진 뒤 lifespan이 끝나기 시작했으면(loop_box를 먼저 비움) 새 리스너를 켜지 않는다:
        # 끝내기가 이미 리스너를 멈췄거나 멈추는 중이라 켜면 남는다(Task 4 검토 W2)
        if loop_box["loop"] is None:
            raise RuntimeError("웹이 끝나는 중이라 새 리스너를 켜지 않음")
        listener.start(new_dsn)

    async def _reset_screens() -> None:
        # 새 DB 값으로 마감 상자 · 재고를 다시 채우고(지난번 마감 값과 같아도 work_state가 다시 나가게
        # "모름"으로 되돌림), 열린 화면을 모두 끊는다. 새 리스너의 첫 연결은 스냅샷을 다시 보내지 않으므로
        # 화면은 다시 붙으면서 새 DB의 첫 스냅샷을 받는다(설계 3-2)
        close_push["sent"] = _UNKNOWN
        request_close()
        request_stock()
        hub.close_all()

    def stop_listener() -> None:
        _on_loop(_stop_listener)

    def start_listener(new_dsn: str) -> None:
        _on_loop(lambda: _start_listener(new_dsn))

    def reset_screens() -> None:
        _on_loop(_reset_screens)

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI):
        loop = asyncio.get_running_loop()
        robots.bind(loop)
        central.bind(loop)
        run_mode.bind(loop)
        close.bind(loop)
        listener.start(db.current().bundle.dsn)
        ticker = asyncio.create_task(robots_ticker())
        loop_box["loop"] = loop
        # 켜질 때 마감 상태를 DB에서 한 번 읽는다(브리지 재시작 뒤 work_state가 null로 가지 않게)
        request_close()
        try:
            yield
        finally:
            loop_box["loop"] = None
            # 끝내는 동안 들어온 사건 · 접수가 새 stock 일꾼을 띄우지 않게 먼저 막는다
            stock_push["closing"] = True
            close_push["closing"] = True
            hub.close_all()
            ticker.cancel()
            await listener.stop(2.0)
            # 리스너가 멈춘 뒤 남은 일꾼을 거둔다
            for pending in (stock_push["task"], close_push["task"]):
                if pending is not None:
                    pending.cancel()
                    await asyncio.gather(pending, return_exceptions=True)
            await asyncio.gather(ticker, return_exceptions=True)
            robots.bind(None)
            central.bind(None)
            run_mode.bind(None)
            close.bind(None)

    app = FastAPI(title="iponic order intake", lifespan=lifespan)

    # ---- 요청마다 한 줄 (C-3): 메서드 · 경로 · 상태 · 걸린 시간 [· 쓰기는 Idempotency-Key] ----
    http_log = logging.getLogger("service_bridge.http")

    @app.middleware("http")
    async def _request_line(request: Request, call_next):
        t0 = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            ms = (time.perf_counter() - t0) * 1000
            line = f"{request.method} {request.url.path} {status} {ms:.1f}ms"
            if request.method in ("POST", "PUT", "PATCH", "DELETE"):
                key = "-"
                try:
                    key = str(uuid.UUID(request.headers.get("Idempotency-Key", "")))
                except ValueError:
                    pass
                line += f" key={key}"
            http_log.info(line)
    app.state.robots = robots
    app.state.central = central
    app.state.run_mode = run_mode
    app.state.close = close
    app.state.hub = hub
    app.state.listener_pid = None
    app.state.web_switch = WebSwitchPort(stop_listener, start_listener, reset_screens)
    app.state.switcher = switcher
    app.state.estop = estop

    # ---- 오류 답 모양 맞추기 ----
    @app.exception_handler(ApiError)
    async def _api_error(_req: Request, e: ApiError):
        return _error_response(e.error, e.headers)

    @app.exception_handler(RequestValidationError)
    async def _bad_request(_req: Request, e: RequestValidationError):
        return _error_response(PlaceError(400, "BAD_REQUEST", "요청 모양이 틀림",
                                          {"errors": jsonable_encoder(e.errors())}))

    # ---- POST /api/orders (설계 5.2) ----
    @app.post("/api/orders", status_code=202)
    def post_order(body: _OrderBody,
                   idempotency_key: str | None = Header(default=None)):
        # 모드 확인 · 계정 확인 · 기록이 모두 이 값 하나로(P7): 도중에 묶음이 바뀌어도 출발 DB에서 끝냄
        snap = db.current()
        pool = snap.bundle.web_pool
        if snap.mode == "TEST":
            raise ApiError(PlaceError(503, "MAINTENANCE", "점검 중"))
        req = OrderRequest(body.account_id,
                           tuple(OrderLine(i.product_id, i.qty) for i in body.items))
        if run_mode.latest().run_mode != "RUN":
            # 서비스 정지 중(로드맵 #9, 설계 4.5): 같은 키 재요청은 처음 답, 새 주문은 거절
            found = None
            if idempotency_key and check_shape(req) is None:
                try:
                    with pool.connection() as conn:
                        found = find_replay(conn, req, idempotency_key)
                except BUSY_ERRORS:
                    raise ApiError(PlaceError(503, "BUSY", "잠시 뒤 같은 키로 다시 보내 주세요"),
                                   {"Retry-After": "1"}) from None
            if found is None:
                raise ApiError(PlaceError(503, "SERVICE_PAUSED", "운영 준비 중입니다."))
            if isinstance(found, PlaceError):
                raise ApiError(found)
            return {"order_id": found.order_id, "status": "RECEIVED",
                    "trip_ids": list(found.trip_ids)}
        if not idempotency_key:
            raise ApiError(PlaceError(400, "BAD_REQUEST", "Idempotency-Key 헤더가 없음"))
        error = check_shape(req)
        if error:
            raise ApiError(error)
        try:
            with pool.connection() as conn:
                current_account(conn, req.account_id)
            with pool.connection() as conn:
                res = place_order(conn, req, idempotency_key)
        except BUSY_ERRORS:
            raise ApiError(PlaceError(503, "BUSY", "잠시 뒤 같은 키로 다시 보내 주세요"),
                           {"Retry-After": "1"}) from None
        if isinstance(res, PlaceError):
            raise ApiError(res)
        assert isinstance(res, PlaceOk)
        if not res.replayed:
            # 다시 온 요청은 아무것도 쓰지 않으므로 깨우거나 재고를 다시 보낼 일이 없다
            wake_dispatch()
            _send_stock()
        return {"order_id": res.order_id, "status": "RECEIVED", "trip_ids": list(res.trip_ids)}

    def _send_stock() -> None:
        # 접수는 이미 커밋됨: 재고 보내기 실패가 202를 바꾸지 않게 로그만 남긴다.
        # 요청 스레드(FastAPI 스레드 풀)에서 이벤트 루프의 일꾼에게 넘긴다(읽기 · 보내기는 일꾼이 함)
        try:
            anyio.from_thread.run_sync(request_stock)
        except Exception:
            log.exception("주문 뒤 stock 보내기 실패")

    def _send_close() -> None:
        # 마감 전이는 이미 커밋됨: 다시 읽기 요청 실패가 202를 바꾸지 않게 로그만 남긴다
        try:
            anyio.from_thread.run_sync(request_close)
        except Exception:
            log.exception("마감 뒤 마감 상태 다시 읽기 실패")

    # ---- POST · GET /api/admin/commands (관리 명령 설계 4.1) ----
    @app.post("/api/admin/commands/{command}", status_code=202)
    def post_admin_command(command: str, body: _CommandBody,
                           idempotency_key: str | None = Header(default=None)):
        # 시험 모드도 받는다(D-05e). 웹은 ROS를 부르지 않고 깨우기만 한다
        error = check_key(idempotency_key)
        if error:
            raise ApiError(error)
        spec = COMMANDS.get(command)
        if spec is None:
            raise ApiError(PlaceError(404, "UNKNOWN_COMMAND", "열지 않은 명령", {"command": command}))
        if spec.target_field is None:
            # 대상 없는 명령(estop_release): account_id 말고는 어떤 칸도(null이어도) 거절
            if body.model_fields_set - {"account_id"}:
                raise ApiError(PlaceError(400, "BAD_REQUEST", f"{command}는 account_id만 받음"))
            target = ""
        else:
            target = getattr(body, spec.target_field)
            if not target:
                raise ApiError(PlaceError(400, "BAD_REQUEST", f"{spec.target_field}가 없음"))
        if body.mark_missing is not None and command != "resume_fill":
            raise ApiError(PlaceError(400, "BAD_REQUEST", "mark_missing은 resume_fill에만 쓴다"))
        if command == "reinstate" and body.basket is None:
            raise ApiError(PlaceError(400, "BAD_REQUEST", "reinstate는 basket(EMPTY · NONE)이 필요"))
        if command != "reinstate" and body.basket is not None:
            raise ApiError(PlaceError(400, "BAD_REQUEST", "basket은 reinstate에만 쓴다"))
        if command == "confirm_clear":
            zones = body.zone_ids
            if (zones is None or len(zones) > ZONE_IDS_MAX
                    or not all(ZONE_ID_RE.fullmatch(z) for z in zones)):
                raise ApiError(PlaceError(
                    400, "BAD_REQUEST", "confirm_clear는 zone_ids(0 ~ 8개, 대문자 구역 코드)가 필요"))
        elif body.zone_ids is not None:
            raise ApiError(PlaceError(400, "BAD_REQUEST", "zone_ids는 confirm_clear에만 쓴다"))
        pool = db.current().bundle.web_pool
        try:
            with pool.connection() as conn:
                current_account(conn, body.account_id, ADMIN_ROLES)
                kinds = kinds_of_products(
                    conn, [(i.product_id, i.qty) for i in body.mark_missing or []])
                if isinstance(kinds, PlaceError):
                    raise ApiError(kinds)
            req = AdminCommandIn(command, idempotency_key, body.account_id, target,
                                 body.via, body.confirm, kinds, body.basket or "",
                                 zone_ids=None if body.zone_ids is None else tuple(body.zone_ids))
            with pool.connection() as conn:
                res = place_command(conn, req, estop=estop.get)
        except BUSY_ERRORS:
            raise ApiError(PlaceError(503, "BUSY", "잠시 뒤 같은 키로 다시 보내 주세요"),
                           {"Retry-After": "1"}) from None
        if isinstance(res, PlaceError):
            raise ApiError(res)
        if not res.replayed:
            wake_commands()
        return res.body()

    # ---- POST /api/admin/run_mode (로드맵 #9, 설계 4.3) ----
    @app.post("/api/admin/run_mode", status_code=202)
    def post_run_mode(body: _RunModeBody,
                      idempotency_key: str | None = Header(default=None)):
        # 시험 모드도 받는다. 웹은 ROS를 부르지 않고 깨우기만 한다
        error = check_key(idempotency_key)
        if error:
            raise ApiError(error)
        if body.mode not in RUN_MODES:
            raise ApiError(PlaceError(400, "BAD_REQUEST", "mode는 RUN · PAUSE 중 하나",
                                      {"mode": body.mode}))
        pool = db.current().bundle.web_pool
        try:
            with pool.connection() as conn:
                current_account(conn, body.account_id, ADMIN_ROLES)
            with pool.connection() as conn:
                out = set_run_mode(conn, body.mode, body.account_id, idempotency_key,
                                   switching=switcher.is_switching, estop=estop.active)
        except BUSY_ERRORS:
            raise ApiError(PlaceError(503, "BUSY", "잠시 뒤 같은 키로 다시 보내 주세요"),
                           {"Retry-After": "1"}) from None
        if isinstance(out, PlaceError):
            raise ApiError(out)
        if not out.replayed:
            wake_run_mode()
        # 값이 그대로면 브리지가 이미 읽은 상자로 반영 여부를 바로 답한다.
        # 같은 키로 다시 온 요청도 changed는 처음 답, applied는 지금 반영 상태다
        applied = (not out.changed
                   and run_mode.latest() == RunModeView(out.run_mode, True))
        return {"run_mode": out.run_mode, "changed": out.changed, "applied": applied}

    # ---- POST /api/admin/system_mode · .../cancel (7회차 C-15 TM-01 · TM-05, 명세 3.1) ----
    # 웹은 ①(출발 DB 정지)까지 하고 202. ② 뒤는 노드의 1초 타이머가 진행한다. 진행은 work_state.switch로 보인다
    def _switch_busy() -> ApiError:
        return ApiError(PlaceError(503, "BUSY", "잠시 뒤 같은 키로 다시 보내 주세요"),
                        {"Retry-After": "1"})

    @app.post("/api/admin/system_mode", status_code=202)
    def post_system_mode(body: _SystemModeBody,
                         idempotency_key: str | None = Header(default=None)):
        error = check_key(idempotency_key)
        if error:
            raise ApiError(error)
        if body.mode not in MODES:
            raise ApiError(PlaceError(400, "BAD_REQUEST", "mode는 NORMAL · TEST 중 하나",
                                      {"mode": body.mode}))
        snap = db.current()   # 출발 모드 · 계정 확인 · 정지 쓰기가 모두 이 묶음(P7)
        pool = snap.bundle.web_pool
        try:
            with pool.connection() as conn:
                current_account(conn, body.account_id, ADMIN_ROLES)
                role = account_role(conn, body.account_id)
            # 같은 모드(P3)는 NOT_DEV보다 먼저 202 changed false(Ruling F11): begin이 같은 키 · 전환 중을
            # 먼저 보고 바뀐 것 없음으로 답하므로, 같은 모드 요청은 역할을 보지 않고 begin에 넘긴다
            if body.mode != snap.mode and body.mode == "TEST" and role != "DEV":
                raise ApiError(PlaceError(403, "NOT_DEV", "시험 모드로는 개발자 계정만 바꿈"))
            # begin은 트랜잭션을 직접 연다: 계정 확인과 다른, 열린 트랜잭션이 없는 새 연결을 준다
            with pool.connection() as conn:
                reply = switcher.begin(conn, snap.mode, body.mode, body.account_id,
                                       idempotency_key)
        except BUSY_ERRORS:
            raise _switch_busy() from None
        if isinstance(reply, PlaceError):
            raise ApiError(reply)
        return reply.body()

    @app.post("/api/admin/system_mode/cancel", status_code=202)
    def post_system_mode_cancel(body: _SwitchCancelBody,
                                idempotency_key: str | None = Header(default=None)):
        # ②에서만 받는다. DB에 쓰지 않는다(출발 DB 정지는 그대로, 기록은 브리지 로그)
        error = check_key(idempotency_key)
        if error:
            raise ApiError(error)
        try:
            with db.current().bundle.web_pool.connection() as conn:
                current_account(conn, body.account_id, ADMIN_ROLES)
        except BUSY_ERRORS:
            raise _switch_busy() from None
        reply = switcher.cancel(body.account_id, idempotency_key)
        if isinstance(reply, PlaceError):
            raise ApiError(reply)
        return reply.body()

    # ---- 시험 API: 강제 입력 · 충전 끝내기 (7회차 C-15 TM-13, 명세 3.1) ----
    # 정상 운영 모드는 시험 API가 없는 것과 같다(COM-06): 키 · 본문 · 계정보다 먼저 404 UNKNOWN_COMMAND.
    # 그래서 모드 확인은 본문 검사보다 먼저 도는 의존성에 두고, 그때 읽은 묶음 하나로 끝까지 간다(P7)
    def _test_mode_only(command: str):
        def gate() -> DbSnap:
            snap = db.current()
            if snap.mode != "TEST":
                raise ApiError(PlaceError(404, "UNKNOWN_COMMAND", "열지 않은 명령",
                                          {"command": command}))
            return snap
        return gate

    def _place_test(snap: DbSnap, command: str, key: str | None, account_id: int, robot_id: str,
                    force: dict | None = None) -> dict:
        """키 400 → 계정 404 · 403 NOT_ADMIN → 403 NOT_DEV → 전환 중 409 → 접수(같은 키 → 표 검사) → 새 줄만 깨움.
        전환 중이라도 같은 키의 행이 있으면 처음 답(또는 본문이 다르면 409 충돌)을 먼저 낸다(IR-50)."""
        error = check_key(key)
        if error:
            raise ApiError(error)
        pool = snap.bundle.web_pool
        try:
            with pool.connection() as conn:
                current_account(conn, account_id, ADMIN_ROLES)
                role = account_role(conn, account_id)
            if role != "DEV":
                raise ApiError(PlaceError(403, "NOT_DEV", "시험 명령은 개발자 계정만 보냄"))
            req = AdminCommandIn(command, key, account_id, robot_id, force=force)
            if switcher.is_switching():
                with pool.connection() as conn:
                    found = replay_command(conn, req)
                if found is None:
                    raise ApiError(PlaceError(409, "MODE_SWITCHING", "운영 모드를 바꾸는 중"))
                res = found
            else:
                # 표 검사(check_force)는 place_command가 같은 키 다시 보냄 다음에 한다
                with pool.connection() as conn:
                    res = place_command(conn, req)
        except BUSY_ERRORS:
            raise _switch_busy() from None
        if isinstance(res, PlaceError):
            raise ApiError(res)
        if not res.replayed:
            wake_commands()
        return res.body()

    @app.post("/api/admin/test/force", status_code=202)
    def post_test_force(body: _ForceBody,
                        snap: DbSnap = Depends(_test_mode_only("force_input")),
                        idempotency_key: str | None = Header(default=None)):
        return _place_test(snap, "force_input", idempotency_key, body.account_id, body.robot_id,
                           {"kind": body.kind, "key": body.key, "value": body.value})

    @app.post("/api/admin/test/charge_end", status_code=202)
    def post_test_charge_end(body: _RobotBody,
                             snap: DbSnap = Depends(_test_mode_only("charge_end")),
                             idempotency_key: str | None = Header(default=None)):
        return _place_test(snap, "charge_end", idempotency_key, body.account_id, body.robot_id)

    # ---- 재고 마감 API 다섯 (7회차 C-13, 명세 3.1) ----
    # 공통: 시험 모드면 처음에 409 TEST_MODE, Idempotency-Key UUID 필수, ADMIN · DEV만, 잠금 대기 초과 503 BUSY.
    # 웹은 ROS를 부르지 않는다. 새로 쓴 요청만 작업 모드 보내기를 깨우고(시작 · 확정 · 취소) 마감 상태를 다시 읽는다
    # 마감 요청은 처음에 snap = db.current()를 한 번 읽어 _close_gate · _close_run에 넘긴다(P7)
    def _close_gate(snap: DbSnap, key: str | None) -> None:
        # 시험 모드 거절이 가장 먼저(C-9), 그다음 요청 키
        if snap.mode == "TEST":
            raise ApiError(PlaceError(409, "TEST_MODE", "시험 모드에서는 마감할 수 없음"))
        error = check_key(key)
        if error:
            raise ApiError(error)

    def _close_run(snap: DbSnap, account_id: int, run: Callable[[psycopg.Connection], object]):
        pool = snap.bundle.web_pool
        try:
            with pool.connection() as conn:
                current_account(conn, account_id, ADMIN_ROLES)
            with pool.connection() as conn:
                res = run(conn)
        except BUSY_ERRORS:
            raise ApiError(PlaceError(503, "BUSY", "잠시 뒤 같은 키로 다시 보내 주세요"),
                           {"Retry-After": "1"}) from None
        if isinstance(res, PlaceError):
            raise ApiError(res)
        return res

    def _after_close(res, *, run_mode_changed: bool, stock_changed: bool = False) -> None:
        if res.replayed:
            return     # 다시 온 요청은 아무것도 쓰지 않았다
        if run_mode_changed:
            wake_run_mode()
        if stock_changed:
            _send_stock()
        _send_close()

    @app.post("/api/admin/close", status_code=202)
    def post_close(body: _CloseBody, idempotency_key: str | None = Header(default=None)):
        # 모드 전환 중이면 core가 409 CLOSE_BLOCKED MODE_SWITCHING(7001을 쥔 뒤에 전환기를 읽음)
        snap = db.current()
        _close_gate(snap, idempotency_key)
        res = _close_run(snap, body.account_id, lambda conn: start_close(
            conn, body.account_id, idempotency_key, switching=switcher.is_switching))
        _after_close(res, run_mode_changed=True)
        return _close_reply(res)

    @app.post("/api/admin/close/{close_id}/counting", status_code=202)
    def post_close_counting(close_id: int, body: _CloseBody,
                            idempotency_key: str | None = Header(default=None)):
        snap = db.current()
        _close_gate(snap, idempotency_key)
        res = _close_run(snap, body.account_id, lambda conn: open_counting(
            conn, close_id, body.account_id, idempotency_key))
        _after_close(res, run_mode_changed=False)
        return _close_reply(res)

    @app.put("/api/admin/close/{close_id}/counts", status_code=202)
    def put_close_counts(close_id: int, body: _CountsBody,
                         idempotency_key: str | None = Header(default=None)):
        snap = db.current()
        _close_gate(snap, idempotency_key)
        items = _count_items(body.items)
        res = _close_run(snap, body.account_id, lambda conn: save_counts(
            conn, close_id, body.account_id, idempotency_key, items))
        _after_close(res, run_mode_changed=False)
        return {"items": list(res.items)}

    @app.post("/api/admin/close/{close_id}/confirm", status_code=202)
    def post_close_confirm(close_id: int, body: _ConfirmBody,
                           idempotency_key: str | None = Header(default=None)):
        snap = db.current()
        _close_gate(snap, idempotency_key)
        resolutions = {a.alert_id: a.resolution for a in body.alerts}
        if len(resolutions) != len(body.alerts):
            raise ApiError(PlaceError(400, "BAD_REQUEST", "같은 알림이 두 번 있음"))
        res = _close_run(snap, body.account_id, lambda conn: confirm_close(
            conn, close_id, body.account_id, idempotency_key, resolutions,
            estop=estop.active))
        # 재고가 조정됐다: 관리자 · 고객에 stock을 다시 보낸다
        _after_close(res, run_mode_changed=True, stock_changed=True)
        return {**_close_reply(res), "adjusted": list(res.adjusted),
                "recheck_short": list(res.recheck_short)}

    @app.post("/api/admin/close/{close_id}/cancel", status_code=202)
    def post_close_cancel(close_id: int, body: _CancelBody,
                          idempotency_key: str | None = Header(default=None)):
        snap = db.current()
        _close_gate(snap, idempotency_key)
        res = _close_run(snap, body.account_id, lambda conn: cancel_close(
            conn, close_id, body.account_id, idempotency_key, body.note,
            estop=estop.active))
        _after_close(res, run_mode_changed=True)
        return _close_reply(res)

    # ---- POST /api/admin/stock/outbound · GET /api/admin/stock/available (C-03 설계 4-3, PR ②) ----
    @app.post("/api/admin/stock/outbound")
    def post_stock_outbound(body: _OutboundBody,
                            idempotency_key: str | None = Header(default=None)):
        # fleet을 거치지 않고 동기로 끝낸다. 시험 모드도 받는다(관리 명령과 같음)
        error = check_key(idempotency_key)
        if error:
            raise ApiError(error)
        req = OutboundRequest(body.account_id, body.product_id, body.qty, body.reason,
                              body.note, body.trip_id, body.corrects_ledger_id)
        error = check_outbound(req)
        if error:
            raise ApiError(error)
        pool = db.current().bundle.web_pool
        try:
            with pool.connection() as conn:
                current_account(conn, body.account_id, ADMIN_ROLES)
            with pool.connection() as conn:
                res = outbound(conn, req, idempotency_key)
        except BUSY_ERRORS:
            raise ApiError(PlaceError(503, "BUSY", "잠시 뒤 같은 키로 다시 보내 주세요"),
                           {"Retry-After": "1"}) from None
        if isinstance(res, PlaceError):
            raise ApiError(res)
        if not res.replayed:
            # 재고 · 가용이 줄었다: 관리자 · 고객에 stock을 다시 보낸다(다시 온 요청은 쓴 것이 없음)
            _send_stock()
        return {"ledger_id": res.ledger_id, "stock_qty": res.stock_qty,
                "available_qty": res.available_qty}

    # ---- POST /api/admin/stock/inbound · GET .../inbound/correctable (TT-126, 명세 3.1) ----
    @app.post("/api/admin/stock/inbound")
    def post_stock_inbound(body: _InboundBody,
                           idempotency_key: str | None = Header(default=None)):
        # 반출과 같은 꼴: fleet을 거치지 않고 동기로 끝낸다
        error = check_key(idempotency_key)
        if error:
            raise ApiError(error)
        req = InboundRequest(body.account_id, body.product_id, body.qty, body.reason, body.note)
        error = check_inbound(req)
        if error:
            raise ApiError(error)
        pool = db.current().bundle.web_pool
        try:
            with pool.connection() as conn:
                current_account(conn, body.account_id, ADMIN_ROLES)
            with pool.connection() as conn:
                res = inbound(conn, req, idempotency_key)
        except BUSY_ERRORS:
            raise ApiError(PlaceError(503, "BUSY", "잠시 뒤 같은 키로 다시 보내 주세요"),
                           {"Retry-After": "1"}) from None
        if isinstance(res, PlaceError):
            raise ApiError(res)
        if not res.replayed:
            # 재고 · 가용이 늘었다: 관리자 · 고객에 stock을 다시 보낸다
            _send_stock()
        return {"ledger_id": res.ledger_id, "stock_qty": res.stock_qty,
                "available_qty": res.available_qty}

    @app.get("/api/admin/stock/inbound/correctable")
    def get_stock_correctable(account_id: int, product_id: int):
        # 반출 창의 "입력 오류"에서 고를 입고 기록. 화면 표시용이라 잠그지 않는다
        snap = db.current()
        try:
            with snap.bundle.web_pool.connection() as conn:
                current_account(conn, account_id, ADMIN_ROLES)
                items = (None if read_available(conn, product_id) is None
                         else correctable_inbound(conn, product_id))
        except BUSY_ERRORS:
            raise ApiError(PlaceError(503, "BUSY", "잠시 뒤 다시 시도해 주세요"),
                           {"Retry-After": "1"}) from None
        if items is None:
            raise ApiError(PlaceError(404, "UNKNOWN_PRODUCT", "모르는 상품",
                                      {"product_id": product_id}))
        return {"product_id": product_id, "items": items}

    @app.get("/api/admin/stock/available")
    def get_stock_available(product_id: int):
        # 반출 창이 다시 읽을 때. 화면 표시용이라 잠그지 않는다
        with _web_pool().connection() as conn:
            view = read_available(conn, product_id)
        if view is None:
            raise ApiError(PlaceError(404, "UNKNOWN_PRODUCT", "모르는 상품",
                                      {"product_id": product_id}))
        return view

    @app.get("/api/admin/stock/ledger")
    def get_stock_ledger(account_id: int, product_id: int, before: int | None = Query(default=None, ge=1),
                         limit: int = Query(default=LEDGER_LIMIT_DEFAULT, ge=1, le=LEDGER_LIMIT_MAX)):
        # 재고 이력 읽기(AW-07 5-1): 요청 하나는 묶음 하나(P7). 읽기만이라 잠그지 않는다
        snap = db.current()
        try:
            with snap.bundle.web_pool.connection() as conn:
                current_account(conn, account_id, ADMIN_ROLES)
                view = read_ledger(conn, product_id, before, limit)
        except BUSY_ERRORS:
            raise ApiError(PlaceError(503, "BUSY", "잠시 뒤 다시 시도해 주세요"),
                           {"Retry-After": "1"}) from None
        if view is None:
            raise ApiError(PlaceError(404, "UNKNOWN_PRODUCT", "모르는 상품",
                                      {"product_id": product_id}))
        return view

    @app.get("/api/admin/commands/{request_id}")
    def get_admin_command(request_id: str):
        with _web_pool().connection() as conn:
            view = read_command(conn, request_id)
        if view is None:
            raise ApiError(PlaceError(404, "UNKNOWN_REQUEST", "모르는 요청"))
        return view.get_body()

    # ---- GET /api/snapshot (설계 5.5) ----
    @app.get("/api/snapshot")
    def get_snapshot(view: str, account_id: int | None = None):
        snap = db.current()
        if view == "customer":
            with snap.bundle.web_pool.connection() as conn:
                acc = current_account(conn, account_id)
            return _customer_snapshot(acc, snap)
        if view == "admin":
            # 역할 읽기(7회차 C-15 3-4): 화면이 역할별 버튼을 보이고 숨기는 데 씀. 숨김은 막는 힘이 없고
            # 서버의 403 NOT_DEV가 그대로 막는다. 계정이 없으면 role None(옛 호출 그대로), 모르는 번호 404
            role = None
            if account_id is not None:
                with snap.bundle.web_pool.connection() as conn:
                    current_account(conn, account_id)
                    role = account_role(conn, account_id)
            data = _admin_snapshot(robots.latest(), central.latest(), run_mode.latest(), snap)
            return {**data, "role": role}
        raise ApiError(PlaceError(400, "BAD_REQUEST", "view는 customer · admin 중 하나",
                                  {"view": view}))

    # ---- WS (설계 7.1) ----
    @app.websocket("/ws/admin")
    async def ws_admin(ws: WebSocket):
        await ws.accept()
        await _serve(ws, "admin", None)

    @app.websocket("/ws/customer")
    async def ws_customer(ws: WebSocket, account_id: int | None = None):
        await ws.accept()
        # 계정 확인과 첫 스냅샷이 같은 값 하나를 쓴다(P7, Task 4 검토 W1)
        snap = db.current()

        def check() -> int:
            # 전환 뒤 다시 붙으면 새 DB에서 본다: 새 DB에 없는 고객은 4404 (설계 3-2)
            with snap.bundle.web_pool.connection() as conn:
                return current_account(conn, account_id)

        try:
            acc = await asyncio.to_thread(check)
        except ApiError:
            await ws.close(code=CLOSE_UNKNOWN_ACCOUNT)
            return
        await _serve(ws, "customer", acc, snap)

    async def _serve(ws: WebSocket, audience, account_id, snap: DbSnap | None = None) -> None:
        # 먼저 등록해 스냅샷을 만드는 동안의 사건도 줄에 쌓고, 스냅샷을 맨 앞에 보낸다
        client = hub.register(ws, audience, account_id)
        try:
            initial = await build_snapshot(client, snap)
        except Exception:
            hub.unregister(client)
            log.exception("WS 첫 스냅샷 실패 (%s, account %s)", audience, account_id)
            await ws.close(code=1011)
            return
        await hub.serve(client, initial)

    # ---- 화면 파일 (N-07): /customer/ 고객, /admin/ 관리자, / → 고객 화면 ----
    # 모든 경로를 받는 마운트라 API · WS 경로를 다 등록한 뒤 맨 끝에 붙인다(먼저 붙이면 가로챔)
    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")

    return app

