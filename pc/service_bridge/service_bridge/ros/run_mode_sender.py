# ---- 작업 모드 보내기: DB의 run_state 값을 central에 SetRunMode로 맞춤 (로드맵 #9, 설계 (가-2)) ----
from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from fleet_core.common.comm_log import NULL_COMM_LOG
from fleet_interfaces.srv import SetRunMode
from rclpy.callback_groups import MutuallyExclusiveCallbackGroup
from rclpy.node import Node

from service_bridge.core.central_watch import CentralWatch
from service_bridge.core.close import record_acks
from service_bridge.core.db import DbHolder
from service_bridge.core.estop import UNKNOWN, EStopView, record_estop
from service_bridge.core.run_mode import RunModeSync, read_run_mode

TICK_SEC = 1.0           # DB를 읽는 주기
FAST_SEC = 0.1           # 응답 시간 초과 · 다시 보낼 때를 놓치지 않는 주기. DB는 읽지 않는다
REPLY_TIMEOUT_SEC = 2.0  # IR-40: 응답 한도
DB_TIMEOUT_SEC = 0.2     # 풀에서 연결을 기다리는 한도


class RunModeSender:
    """상태는 한 콜백 그룹 안(_tick · _fast)에서만 바꾼다. done 콜백과 wake()는 가드 조건만 울린다.
    DB는 1 s 확인마다 쥐개에서 한 번 읽은 묶음으로 읽고 쓴다(P7)."""

    def __init__(self, node: Node, db: DbHolder, contract, watch: CentralWatch,
                 on_run_mode: Callable[[str, bool], None] | None = None, *, comm=NULL_COMM_LOG,
                 estop: Callable[[], EStopView] = lambda: UNKNOWN):
        self._node = node
        self._comm = comm
        self._estop = estop
        self._db = db
        self._contract = contract
        self._watch = watch
        self._on_run_mode = on_run_mode
        self._group = MutuallyExclusiveCallbackGroup()
        self._sync = RunModeSync()
        self._client = None
        self._guard = None
        self._timer = None
        self._fast_timer = None
        self._want: str | None = None      # 마지막으로 읽은 DB 값 (읽기 실패 때 이 값을 쓴다)
        self._future: Any = None
        self._sent: tuple[str, str] | None = None
        self._sent_at = 0.0
        self._logged: tuple[str, str] | None = None   # "보냄" 로그를 낸 마지막 목표
        self._notified: tuple[str, bool] | None = None

    def start(self) -> None:
        self._client = self._node.create_client(
            SetRunMode, self._contract.name("set_run_mode"), callback_group=self._group)
        self._guard = self._node.create_guard_condition(self._tick, callback_group=self._group)
        self._timer = self._node.create_timer(TICK_SEC, self._tick, callback_group=self._group)
        self._fast_timer = self._node.create_timer(FAST_SEC, self._fast, callback_group=self._group)
        self._guard.trigger()

    def wake(self) -> None:
        """어느 스레드에서 불러도 됨."""
        if self._guard is not None:
            self._guard.trigger()

    def is_applied(self, want: str) -> bool:
        """지금 central(boot_id)이 작업 모드 want를 받았는가. 전환 절차가 정지 반영을 볼 때 쓴다."""
        return self._sync.is_applied(self._watch.current_boot_id(), want)

    # ---- 1 s 확인: DB를 읽고 보낼지 정한다 ----
    def _tick(self) -> None:
        try:
            self._collect()
            pool = self._db.current().bundle.bridge_pool   # 한 번 읽은 묶음으로 둘 다 (P7)
            self._record_estop(pool)
            try:
                with pool.connection(timeout=DB_TIMEOUT_SEC) as conn:
                    self._want = read_run_mode(conn)
                    self._record_acks(conn)
            except Exception as e:  # 지난 값을 그대로 쓴다. 한 번도 못 읽었으면 보내지 않는다
                self._node.get_logger().warning(f"작업 모드 읽기 실패: {e!r}",
                                                throttle_duration_sec=5.0)
            self._send()
            self._notify()
        except Exception as e:
            self._node.get_logger().warning(f"작업 모드 보내기 확인 실패: {e!r}",
                                            throttle_duration_sec=5.0)

    def _record_estop(self, pool) -> None:
        """정지 값이 active일 때만 새 연결에서 자기 트랜잭션으로 기록하고 곧 반납한다.
        마감 ACK(stock_close 갱신)와 이어지지 않는다. 모름 · 해제는 쓰지 않는다. 실패는 경고만.
        값은 run_state 잠금 뒤 다시 읽는다(읽는 함수를 넘김): 잠금을 기다리는 사이 해제 · RUN이
        커밋되었으면 PAUSE로 되돌리지 않는다."""
        try:
            if self._estop().active is not True:
                return
            with pool.connection(timeout=DB_TIMEOUT_SEC) as c:
                record_estop(c, self._estop)
        except Exception as e:
            self._node.get_logger().warning(f"비상정지 기록 실패: {e!r}",
                                            throttle_duration_sec=5.0)

    def _record_acks(self, conn) -> None:
        """central이 RUNNING일 때 반영된 정지 · 재개를 마감에 적는다. 실패는 경고 로그만."""
        try:
            running = self._watch.view(time.monotonic()) == "RUNNING"
            boot = self._watch.current_boot_id()
            record_acks(conn,
                        pause_applied=running and self._sync.is_applied(boot, "PAUSE"),
                        run_applied=running and self._sync.is_applied(boot, "RUN"))
        except Exception as e:
            self._node.get_logger().warning(f"마감 반영 기록 실패: {e!r}",
                                            throttle_duration_sec=5.0)

    # ---- 0.1 s 확인: DB 없이 답 · 시간 초과 · 다시 보낼 때 ----
    def _fast(self) -> None:
        try:
            self._collect()
            self._send()
            self._notify()
        except Exception as e:
            self._node.get_logger().warning(f"작업 모드 빠른 확인 실패: {e!r}",
                                            throttle_duration_sec=5.0)

    def _collect(self) -> None:
        if self._future is None:
            return
        now = time.monotonic()
        if self._future.done():
            future, sent = self._future, self._sent
            self._future = None
            try:
                resp = future.result()
                accepted, reason = bool(resp.accepted), resp.reason
            except Exception as e:
                self._node.get_logger().warning(f"작업 모드 응답 처리 실패: {e!r}",
                                                throttle_duration_sec=5.0)
                accepted, reason = None, ""
            self._answer(now, sent, accepted, reason)
        elif now - self._sent_at > REPLY_TIMEOUT_SEC:
            future, sent = self._future, self._sent
            self._future = None
            self._client.remove_pending_request(future)
            self._comm.dropped(future, "TIMEOUT")
            self._answer(now, sent, None, "")

    def _answer(self, now: float, sent: tuple[str, str], accepted: bool | None,
                reason: str) -> None:
        out = self._sync.on_answer(now, sent, accepted)
        if out == "slow":
            self._node.get_logger().warning("central이 작업 모드에 답하지 않음 5번: 10초마다 다시 보냄")
        elif out == "rejected_first":
            self._node.get_logger().error(
                f"central이 작업 모드를 거절: mode={sent[1]} reason={reason}")

    def _send(self) -> None:
        if self._future is not None or self._want is None:
            return
        if not self._comm.ready(self._client, "set_run_mode"):
            return  # 보내지도 세지도 않는다
        now = time.monotonic()
        boot_id = self._watch.current_boot_id()
        target = self._sync.next_send(now, boot_id, self._watch.view(now), self._want)
        if target is None:
            return
        self._sent, self._sent_at = target, now
        self._future = self._client.call_async(SetRunMode.Request(mode=target[1]))
        self._comm.sent(self._future, "set_run_mode", limit_ms=int(REPLY_TIMEOUT_SEC * 1000))
        self._future.add_done_callback(lambda _f: self._guard.trigger())
        if target != self._logged:
            self._logged = target
            self._node.get_logger().info(
                f"작업 모드 보냄 boot_id={target[0]} mode={target[1]}")

    def _notify(self) -> None:
        if self._want is None:
            return
        state = (self._want, self._sync.is_applied(self._watch.current_boot_id(), self._want))
        if state == self._notified:
            return
        self._notified = state
        if self._on_run_mode is not None:
            try:
                self._on_run_mode(*state)
            except Exception as e:
                self._node.get_logger().error(f"on_run_mode 예외: {e!r}")
