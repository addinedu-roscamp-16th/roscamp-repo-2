# ---- FastAPI 앱: 주문 접수 · 스냅샷 REST, 고객 · 관리자 WS, LISTEN 사건 전달 (설계 5 · 7) ----
import asyncio
import contextlib
import datetime
import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Literal

import anyio.from_thread
import psycopg
from fastapi import FastAPI, Header, Request, WebSocket
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg.errors import LockNotAvailable, QueryCanceled
from psycopg_pool import ConnectionPool, PoolTimeout, TooManyRequests
from pydantic import BaseModel, ConfigDict, Field

from service_bridge.core import snapshot
from service_bridge.core.events import Outgoing, envelope, read_event, route
from service_bridge.core.admin_commands import (ADMIN_ROLES, COMMANDS, MISSING_QTY_MAX,
                                                AdminCommandIn, check_key, kinds_of_products,
                                                place_command, read_command)
from service_bridge.core.intake import (account_exists, account_role, check_shape, find_replay,
                                        place_order)
from service_bridge.core.run_mode import INITIAL_VIEW, RUN_MODES, RunModeView, set_run_mode
from service_bridge.core.stock import check_outbound, outbound, read_available
from service_bridge.core.types import (OrderLine, OrderRequest, OutboundRequest, PlaceError,
                                       PlaceOk)
from service_bridge.web.hub import Client, Hub
from service_bridge.web.listener import run_listener

log = logging.getLogger("service_bridge.web")

ROBOTS_PERIOD = 0.2   # robots · work_state를 보내는 간격(초). 새 값이 있을 때만 보낸다
CLOSE_UNKNOWN_ACCOUNT = 4404
# 화면 파일 폴더 (N-07). 설치본에도 같은 자리에 깔린다(setup.py package_data)
STATIC_DIR = Path(__file__).resolve().parent / "static"
# 잠금 · 풀 대기 초과, 기다리는 요청 넘침, statement_timeout: 잠시 뒤 다시 보내면 되는 오류 (503 BUSY)
BUSY_ERRORS = (LockNotAvailable, PoolTimeout, TooManyRequests, QueryCanceled)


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


class _CommandBody(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    account_id: int
    trip_id: str | None = None
    robot_id: str | None = None
    via: Literal["button", "script"] = "button"
    confirm: dict | None = None
    mark_missing: list[_MissingItem] | None = None  # resume_fill 전용
    basket: Literal["EMPTY", "NONE"] | None = None  # reinstate 전용(Reinstate.srv BASKET_*)


class _OutboundBody(BaseModel):
    """재고 반출 본문(C-03 설계 4-3). 한 요청 = 한 상품."""
    model_config = ConfigDict(strict=True, extra="forbid")
    account_id: int
    product_id: int
    qty: int
    reason: str                   # LOST · DAMAGED · EXPIRED · OTHER
    note: str | None = None
    trip_id: str | None = None    # [보충 불가]에서 온 반출이면 그 운반 건


def create_app(pool: ConnectionPool, dsn: str, mode: str,
               wake_dispatch: Callable[[], None],
               wake_commands: Callable[[], None] = lambda: None,
               wake_run_mode: Callable[[], None] = lambda: None) -> FastAPI:
    """pool: 웹 전용 동기 풀(브리지 풀과 따로). dsn: LISTEN 전용 연결 주소.
    mode: NORMAL · TEST. wake_dispatch: 브리지 넘기기 깨우기(어느 스레드에서 불러도 됨).
    wake_commands: 관리 명령 보내기 깨우기(같음). wake_run_mode: 작업 모드 보내기 깨우기(같음)."""
    robots = LatestBox([])
    # 브리지가 /central/state를 한 번도 못 받은 동안은 LOST (central_watch.VIEW_LOST)
    central = LatestBox("LOST")
    # 브리지가 DB에서 읽은 마지막 작업 모드와 central 반영 여부. 못 읽었으면 PAUSE (설계 4.5)
    run_mode = LatestBox(INITIAL_VIEW)

    # ---- 첫 메시지 만들기 (DB 읽기는 스레드로) ----
    def _customer_snapshot(account_id: int) -> dict:
        with pool.connection() as conn:
            return snapshot.customer_snapshot(conn, account_id, mode,
                                              run_mode.latest().run_mode)

    def _admin_snapshot(latest: list[dict], central_view: str, run_view: RunModeView) -> dict:
        with pool.connection() as conn:
            return snapshot.admin_snapshot(conn, mode, latest, central_view, run_view)

    async def build_snapshot(client: Client) -> list[dict]:
        if client.audience == "admin":
            data = await asyncio.to_thread(_admin_snapshot, robots.latest(), central.latest(),
                                         run_mode.latest())
            return [envelope("snapshot", data, _now())]
        data = await asyncio.to_thread(_customer_snapshot, client.account_id)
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
        with pool.connection() as conn:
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

    # ---- LISTEN이 받은 사건 하나: 읽기 → 나누기 → 보내기 ----
    def _read(seq: int):
        with pool.connection() as conn:
            return read_event(conn, seq)

    async def on_seq(seq: int) -> None:
        try:
            row = await asyncio.to_thread(_read, seq)
        except psycopg.OperationalError:
            # 일시 DB 오류(풀 대기 초과 등): 커밋된 사건을 놓쳤으니 다시 붙을 때처럼 스냅샷으로 맞춘다.
            # 데이터 오류(줄 없음 · 잘못된 data)는 아래처럼 로그만 남기고 다음 사건으로
            log.exception("ws_event seq %d 읽기 실패, 모든 연결에 스냅샷 다시 보냄", seq)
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
        outgoings = route(event_type, seq, data, _now())
        if not outgoings:
            log.debug("보내지 않는 사건 %s seq %d", event_type, seq)
            return
        await hub.deliver(outgoings)

    def on_connect(pid: int) -> None:
        app.state.listener_pid = pid

    # ---- robots · work_state: 0.2초마다, 바뀌었을 때만 관리자에게 ----
    async def robots_ticker() -> None:
        sent, sent_central, sent_run = robots.version, central.version, run_mode.version
        sent_notice = snapshot.customer_notice(mode, run_mode.latest().run_mode)
        while True:
            await asyncio.sleep(ROBOTS_PERIOD)
            out = []
            if robots.version != sent:
                sent = robots.version
                out.append(Outgoing("admin", None, envelope(
                    "robots", {"robots": robots.latest()}, _now())))
            if central.version != sent_central or run_mode.version != sent_run:
                # central 상태나 작업 모드가 바뀜: work_state를 다시 보낸다 (재시작 설계 6.4, 로드맵 #9)
                sent_central, sent_run = central.version, run_mode.version
                out.append(Outgoing("admin", None, envelope(
                    "work_state",
                    snapshot.work_state(mode, central.latest(), run_mode.latest()), _now())))
                # 고객 안내가 지난번과 다르면 모든 고객에게 (None이면 빈 글로 지움)
                notice = snapshot.customer_notice(mode, run_mode.latest().run_mode)
                if notice != sent_notice:
                    sent_notice = notice
                    out.append(Outgoing("customer", None, envelope(
                        "customer_notice", notice or {"kind": "", "message": ""}, _now())))
            if out:
                await hub.deliver(out)

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI):
        robots.bind(asyncio.get_running_loop())
        central.bind(asyncio.get_running_loop())
        run_mode.bind(asyncio.get_running_loop())
        stop = asyncio.Event()
        listener = asyncio.create_task(
            run_listener(dsn, on_seq, hub.resend_snapshots, stop, on_connect))
        ticker = asyncio.create_task(robots_ticker())
        try:
            yield
        finally:
            stop.set()
            # 끝내는 동안 들어온 사건 · 접수가 새 stock 일꾼을 띄우지 않게 먼저 막는다
            stock_push["closing"] = True
            hub.close_all()
            ticker.cancel()
            try:
                await asyncio.wait_for(listener, 2)
            except (TimeoutError, asyncio.CancelledError):
                pass
            # 리스너가 멈춘 뒤 남은 일꾼을 거둔다
            pending_stock = stock_push["task"]
            if pending_stock is not None:
                pending_stock.cancel()
                await asyncio.gather(pending_stock, return_exceptions=True)
            await asyncio.gather(ticker, return_exceptions=True)
            robots.bind(None)
            central.bind(None)
            run_mode.bind(None)

    app = FastAPI(title="iponic order intake", lifespan=lifespan)
    app.state.robots = robots
    app.state.central = central
    app.state.run_mode = run_mode
    app.state.hub = hub
    app.state.listener_pid = None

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
        if mode == "TEST":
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
        target = getattr(body, spec.target_field)
        if not target:
            raise ApiError(PlaceError(400, "BAD_REQUEST", f"{spec.target_field}가 없음"))
        if body.mark_missing is not None and command != "resume_fill":
            raise ApiError(PlaceError(400, "BAD_REQUEST", "mark_missing은 resume_fill에만 쓴다"))
        if command == "reinstate" and body.basket is None:
            raise ApiError(PlaceError(400, "BAD_REQUEST", "reinstate는 basket(EMPTY · NONE)이 필요"))
        if command != "reinstate" and body.basket is not None:
            raise ApiError(PlaceError(400, "BAD_REQUEST", "basket은 reinstate에만 쓴다"))
        try:
            with pool.connection() as conn:
                current_account(conn, body.account_id, ADMIN_ROLES)
                kinds = kinds_of_products(
                    conn, [(i.product_id, i.qty) for i in body.mark_missing or []])
                if isinstance(kinds, PlaceError):
                    raise ApiError(kinds)
            req = AdminCommandIn(command, idempotency_key, body.account_id, target,
                                 body.via, body.confirm, kinds, body.basket or "")
            with pool.connection() as conn:
                res = place_command(conn, req)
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
        try:
            with pool.connection() as conn:
                current_account(conn, body.account_id, ADMIN_ROLES)
            with pool.connection() as conn:
                out = set_run_mode(conn, body.mode, body.account_id, idempotency_key)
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

    # ---- POST /api/admin/stock/outbound · GET /api/admin/stock/available (C-03 설계 4-3, PR ②) ----
    @app.post("/api/admin/stock/outbound")
    def post_stock_outbound(body: _OutboundBody,
                            idempotency_key: str | None = Header(default=None)):
        # fleet을 거치지 않고 동기로 끝낸다. 시험 모드도 받는다(관리 명령과 같음)
        error = check_key(idempotency_key)
        if error:
            raise ApiError(error)
        req = OutboundRequest(body.account_id, body.product_id, body.qty, body.reason,
                              body.note, body.trip_id)
        error = check_outbound(req)
        if error:
            raise ApiError(error)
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

    @app.get("/api/admin/stock/available")
    def get_stock_available(product_id: int):
        # 반출 창이 다시 읽을 때. 화면 표시용이라 잠그지 않는다
        with pool.connection() as conn:
            view = read_available(conn, product_id)
        if view is None:
            raise ApiError(PlaceError(404, "UNKNOWN_PRODUCT", "모르는 상품",
                                      {"product_id": product_id}))
        return view

    @app.get("/api/admin/commands/{request_id}")
    def get_admin_command(request_id: str):
        with pool.connection() as conn:
            view = read_command(conn, request_id)
        if view is None:
            raise ApiError(PlaceError(404, "UNKNOWN_REQUEST", "모르는 요청"))
        return view.get_body()

    # ---- GET /api/snapshot (설계 5.5) ----
    @app.get("/api/snapshot")
    def get_snapshot(view: str, account_id: int | None = None):
        if view == "customer":
            with pool.connection() as conn:
                acc = current_account(conn, account_id)
            return _customer_snapshot(acc)
        if view == "admin":
            return _admin_snapshot(robots.latest(), central.latest(), run_mode.latest())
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

        def check() -> int:
            with pool.connection() as conn:
                return current_account(conn, account_id)

        try:
            acc = await asyncio.to_thread(check)
        except ApiError:
            await ws.close(code=CLOSE_UNKNOWN_ACCOUNT)
            return
        await _serve(ws, "customer", acc)

    async def _serve(ws: WebSocket, audience, account_id) -> None:
        # 먼저 등록해 스냅샷을 만드는 동안의 사건도 줄에 쌓고, 스냅샷을 맨 앞에 보낸다
        client = hub.register(ws, audience, account_id)
        try:
            initial = await build_snapshot(client)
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

