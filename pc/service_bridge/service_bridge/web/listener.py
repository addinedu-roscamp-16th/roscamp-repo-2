# ---- LISTEN 전용 연결: 사건 순번을 받아 넘기고, 끊기면 다시 붙는다 (설계 7.2) ----
import asyncio
import json
import logging
from collections.abc import Awaitable, Callable

import psycopg

log = logging.getLogger("service_bridge.web.listener")

CHANNEL = "ifp_events"          # design/db/order_db_extra.sql fn_ws_event_notify
BACKOFF = (1.0, 2.0, 5.0)       # 다시 붙기 간격(초). 마지막 값을 계속 쓴다
POLL = 0.5                      # 멈춤 신호를 확인하는 간격(초)


async def run_listener(dsn: str,
                       on_seq: Callable[[int], Awaitable[None]],
                       on_reconnect: Callable[[], Awaitable[None]],
                       stop: asyncio.Event,
                       on_connect: Callable[[int], None] | None = None,
                       on_status: Callable[[dict], Awaitable[None]] | None = None) -> None:
    """stop이 설 때까지 LISTEN한다. on_connect(backend_pid)는 붙을 때마다 부른다(시험 · 로그용).
    on_status(payload)는 순번 없는 상태 알림(stock_close 등, {"t", "id", "status"})을 받는다.

    처음 붙기가 곧바로 된 경우만 빼고, 붙은 뒤 on_reconnect()를 부른다(끊긴 동안 사건은 스냅샷이 대신함)."""
    failures = 0
    resync = False
    while not stop.is_set():
        try:
            async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
                await conn.execute(f"LISTEN {CHANNEL}")
                pid = conn.info.backend_pid
                log.info("LISTEN %s 붙음 (backend pid %d)", CHANNEL, pid)
                failures = 0
                if on_connect is not None:
                    on_connect(pid)
                if resync:
                    await _safe(on_reconnect, "스냅샷 다시 보내기")
                resync = True
                while not stop.is_set():
                    async for n in conn.notifies(timeout=POLL):
                        await _handle(n.payload, on_seq, on_status)
                        if stop.is_set():
                            break
                    # notifies는 POLL마다 끝나므로 연결이 살았는지 확인한다
                    if conn.closed or conn.broken:
                        raise psycopg.OperationalError("LISTEN 연결 끊김")
        except Exception as e:  # 연결 · 읽기 오류는 모두 다시 붙기로
            resync = True
            if stop.is_set():
                break
            delay = BACKOFF[min(failures, len(BACKOFF) - 1)]
            failures += 1
            log.warning("LISTEN 연결 끊김, %.0f초 뒤 다시 붙음: %s", delay, e)
            try:
                await asyncio.wait_for(stop.wait(), delay)
            except TimeoutError:
                pass


# ---- 리스너 자리 하나: 모드 전환 때 옛 DB 리스너를 멈추고 새 DB로 다시 띄운다 (TM-04, 설계 3-2) ----
class ListenerSlot:
    """run_listener 작업 하나를 쥔다. start · stop은 이벤트 루프 스레드에서만 부른다.

    새로 띄운 리스너의 첫 연결은 on_reconnect를 부르지 않는다(run_listener). 그래서 전환은
    새 리스너를 띄운 뒤 화면 연결을 모두 끊어, 다시 붙는 화면이 새 DB의 첫 스냅샷을 받게 한다."""

    def __init__(self, on_seq: Callable[[int], Awaitable[None]],
                 on_reconnect: Callable[[], Awaitable[None]],
                 on_connect: Callable[[int], None] | None = None,
                 on_status: Callable[[dict], Awaitable[None]] | None = None):
        self._on_seq = on_seq
        self._on_reconnect = on_reconnect
        self._on_connect = on_connect
        self._on_status = on_status
        self._stop: asyncio.Event | None = None
        self._task: asyncio.Task | None = None

    def start(self, dsn: str) -> None:
        """새 stop 이벤트로 dsn에 LISTEN을 띄운다. 이미 돌고 있으면 거절(먼저 stop)."""
        if self._task is not None and not self._task.done():
            raise RuntimeError("리스너가 이미 돌고 있음(먼저 stop)")
        self._stop = asyncio.Event()
        self._task = asyncio.create_task(run_listener(
            dsn, self._on_seq, self._on_reconnect, self._stop, self._on_connect, self._on_status))

    async def stop(self, timeout: float = 2.0) -> None:
        """멈춤 신호를 세우고 작업이 끝날 때까지 기다린다. timeout을 넘으면 취소하고 끝나기를 기다린다.
        돌고 있지 않으면 아무것도 하지 않는다."""
        task, self._task = self._task, None
        if task is None:
            return
        self._stop.set()
        try:
            await asyncio.wait_for(task, timeout)   # 넘으면 wait_for가 취소하고 끝날 때까지 기다림
        except TimeoutError:
            log.warning("리스너가 %.1f초 안에 멈추지 않아 취소함", timeout)
        except asyncio.CancelledError:
            # 리스너 작업이 따로 취소된 것이면 넘어가고, stop을 부른 쪽이 취소된 것이면 그대로 올린다
            if asyncio.current_task().cancelling():
                raise
        except Exception:
            log.exception("리스너가 오류로 끝남")


async def _handle(payload: str, on_seq: Callable[[int], Awaitable[None]],
                  on_status: Callable[[dict], Awaitable[None]] | None = None) -> None:
    # ---- 사건 하나의 실패는 로그만 남기고 다음 사건으로 (한 건이 전달을 멈추면 안 됨) ----
    try:
        data = json.loads(payload)
        seq = data.get("seq")
    except (ValueError, AttributeError):
        log.error("NOTIFY payload를 못 읽음: %r", payload)
        return
    if seq is None:
        # 순번 없는 상태 알림(stock_close 등): ws_event 줄이 없으니 payload를 그대로 넘긴다
        if on_status is None:
            log.debug("순번 없는 NOTIFY 건너뜀: %s", payload)
            return
        try:
            await on_status(data)
        except Exception:
            log.exception("상태 알림 처리 실패, 다음 알림으로 넘어감: %s", payload)
        return
    try:
        await on_seq(int(seq))
    except Exception:
        log.exception("사건 seq %s 처리 실패, 다음 사건으로 넘어감", seq)


async def _safe(fn: Callable[[], Awaitable[None]], what: str) -> None:
    try:
        await fn()
    except Exception:
        log.exception("%s 실패", what)
