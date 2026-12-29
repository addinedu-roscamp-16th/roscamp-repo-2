# ---- 관리 명령 보내기: DB outbox(admin_action SENT)를 읽어 fleet에 같은 request_id로 부름 (설계 4.2 · 4.3) ----
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from fleet_core.common.comm_log import NULL_COMM_LOG
from fleet_interfaces import srv
from rclpy.callback_groups import MutuallyExclusiveCallbackGroup
from rclpy.node import Node

from service_bridge.core.admin_commands import (
    ALL_COMMANDS,
    DETAIL_NO_ANSWER,
    DETAIL_NOT_SENT_BUSY,
    DETAIL_RESTART,
    SEND_WINDOW_SEC,
    SendItem,
    pending_sends,
    record_not_sent,
    record_reply,
    record_unconfirmed,
)
from service_bridge.core.db import DbHolder, DbSnap
from service_bridge.core.dispatch import retry_delay
from service_bridge.ros import convert

TICK_SEC = 1.0           # DB를 읽는 주기(가드 조건을 못 받은 경우의 확인도 겸함)
FAST_SEC = 0.1           # 응답 시간 초과 · 다시 보낼 때를 놓치지 않는 주기. DB는 읽지 않는다
REPLY_TIMEOUT_SEC = 2.0  # IR-40: 응답 한도
MAX_TRIES = 5            # IR-40: 한 명령당 보내는 횟수
MAX_IN_FLIGHT = 4        # 동시에 답을 기다리는 요청 수 (실행기 스레드 · 풀 크기와 맞춤)
DB_TIMEOUT_SEC = 0.2     # 풀에서 연결을 기다리는 한도


@dataclass
class _Row:
    item: SendItem
    inherited: bool        # 켜진 뒤 첫 성공한 읽기에서 본 행(앞 프로세스가 보냈을 수 있음)
    db: DbSnap             # 이 행을 읽은 묶음. 답 · 마무리는 여기에 쓴다(P7)
    tries: int = 0
    due: float = 0.0       # 이 시각(monotonic) 전에는 새로 보내지 않음
    future: Any = None
    client: Any = None
    sent_at: float = field(default=0.0)
    resp: Any = None       # 받았지만 DB에 아직 못 쓴 응답. 다음 확인에서 먼저 다시 쓴다
    resp_at: float = 0.0   # 쥔 응답을 마지막으로 쓰려 한 시각(monotonic)
    capped: bool = False   # 동시 요청 수 한도 때문에 보내지 못한 적이 있음


def _holds_old_reply(row: _Row, snap: DbSnap) -> bool:
    """전환(swap) 전 묶음에서 읽은 줄이 받은 답을 아직 못 썼나. 새 DB 목록에는 없으므로 지우면 답을 잃는다.
    답을 쓰거나(_record_resp가 뺌) 옛 묶음이 닫힐 때까지 남긴다(Task 3 검토 M1)."""
    return (row.resp is not None and row.db.gen != snap.gen
            and not getattr(row.db.bundle.bridge_pool, "closed", False))


class CommandSender:
    """상태(_rows)는 _tick(한 콜백 그룹) 안에서만 바꾼다. done 콜백은 가드 조건만 울린다.
    목록은 쥐개의 지금 묶음에서 읽고, 행마다 읽은 묶음을 기억해 답 · 마무리를 그 묶음에 쓴다."""

    def __init__(self, node: Node, db: DbHolder, contract,
                 window_s: float = SEND_WINDOW_SEC, *, comm=NULL_COMM_LOG):
        self._node = node
        self._comm = comm
        self._db = db
        self._contract = contract
        self._window_s = window_s
        self._group = MutuallyExclusiveCallbackGroup()
        self._clients: dict[str, Any] = {}
        self._timer = None
        self._fast_timer = None
        self._items: list[SendItem] = []  # 마지막으로 읽은 목록(빠른 확인이 씀)
        self._guard = None
        self._rows: dict[str, _Row] = {}
        self._read_ok = False  # 첫 읽기가 성공했는가
        self._read_at = 0.0    # 마지막으로 성공한 읽기의 시각(monotonic)
        self._trigger_at = 0.0  # 빠른 확인이 마무리를 부탁한 마지막 시각

    def start(self) -> None:
        """명령마다 클라이언트 하나(시험 명령 force_input · charge_end 포함, TM-13).
        켜질 때 남은 행도 이어서 보내도록 첫 확인을 바로 시킨다."""
        for name, spec in ALL_COMMANDS.items():
            self._clients[name] = self._node.create_client(
                getattr(srv, spec.srv), self._contract.name(name), callback_group=self._group)
        self._guard = self._node.create_guard_condition(self._tick, callback_group=self._group)
        self._timer = self._node.create_timer(TICK_SEC, self._tick, callback_group=self._group)
        self._fast_timer = self._node.create_timer(FAST_SEC, self._fast, callback_group=self._group)
        self._guard.trigger()

    def wake(self) -> None:
        """어느 스레드에서 불러도 됨."""
        if self._guard is not None:
            self._guard.trigger()

    # ---- 한 번 확인 ----
    def _tick(self) -> None:
        try:
            self._collect_replies()
            items = self._read()
            if items is None:
                return
            self._finish_rows(items)
            self._send(items)
        except Exception as e:  # 실행기를 멈추지 않는다. 다음 확인에 다시
            self._node.get_logger().warning(f"관리 명령 보내기 확인 실패: {e!r}",
                                            throttle_duration_sec=5.0)

    def _fast(self) -> None:
        """DB를 읽지 않고, 마지막 목록으로 시간 초과 · 다시 보내기만 처리한다 (IR-40의 2 s · 1 s 간격을 지키려고)."""
        try:
            self._collect_replies()
            now = time.monotonic()
            if self._read_ok and now - self._read_at < 1.5 * TICK_SEC:
                # 읽기가 계속 실패해 목록이 낡았으면 보내지 않는다. 다시 보내기만. 처음 보내는 것은 방금 DB로 창을 확인한 한 번 확인에서만 한다
                self._send([i for i in self._items if not i.expired
                            and self._rows.get(i.request_id) is not None
                            and self._rows[i.request_id].tries > 0])
            if (now - self._trigger_at >= TICK_SEC
                    and any(r.future is None and r.tries >= MAX_TRIES for r in self._rows.values())):
                self._trigger_at = now  # 못 끝나도 DB는 TICK_SEC에 한 번만 두드린다
                self._guard.trigger()  # 마지막 시도가 끝났으니 마무리(④)는 한 번 확인에서
        except Exception as e:
            self._node.get_logger().warning(f"관리 명령 빠른 확인 실패: {e!r}",
                                            throttle_duration_sec=5.0)

    def _collect_replies(self) -> None:
        now = time.monotonic()
        for request_id, row in list(self._rows.items()):
            if row.resp is not None:  # 앞에서 DB에 못 쓴 응답이 먼저 (TICK_SEC에 한 번만)
                if now - row.resp_at >= TICK_SEC:
                    row.resp_at = now
                    self._record_resp(request_id, row)
            elif row.future is None:
                continue
            elif row.future.done():  # 응답이 먼저. 시간 초과 판정보다 앞
                self._handle_reply(request_id, row)
            elif now - row.sent_at > REPLY_TIMEOUT_SEC:
                future, row.future = row.future, None
                row.client.remove_pending_request(future)
                self._comm.dropped(future, "TIMEOUT")
                # 간격은 시간 초과 시각부터 센다 (확인이 늦어도 5번이 창 안에 들게)
                row.due = row.sent_at + REPLY_TIMEOUT_SEC + retry_delay(0)

    def _handle_reply(self, request_id: str, row: _Row) -> None:
        future = row.future
        row.future = None
        try:
            row.resp = future.result()
        except Exception as e:
            self._node.get_logger().warning(f"관리 명령 응답 처리 실패 {request_id}: {e!r}",
                                            throttle_duration_sec=5.0)
            row.due = time.monotonic() + retry_delay(0)
            return
        self._record_resp(request_id, row)

    def _record_resp(self, request_id: str, row: _Row) -> None:
        """받은 응답을 행을 읽은 묶음에 쓴다. 실패하면 응답을 쥐고 있다가 다음 확인에서 다시 쓴다
        (진짜 답을 잃지 않게). 전환으로 그 묶음이 닫혔으면 경고 로그만 남는다."""
        resp = row.resp
        try:
            with row.db.bundle.bridge_pool.connection(timeout=DB_TIMEOUT_SEC) as conn:
                record_reply(conn, request_id, resp.accepted, resp.reason, resp.detail)
            del self._rows[request_id]  # DB에 적은 뒤에야 뺀다
        except Exception as e:
            self._node.get_logger().warning(f"관리 명령 응답 기록 실패 {request_id}: {e!r}",
                                            throttle_duration_sec=5.0)

    def _read(self) -> list[SendItem] | None:
        snap = self._db.current()
        try:
            with snap.bundle.bridge_pool.connection(timeout=DB_TIMEOUT_SEC) as conn:
                items = pending_sends(conn, self._window_s)
        except Exception as e:
            self._node.get_logger().warning(f"관리 명령 읽기 실패: {e!r}",
                                            throttle_duration_sec=5.0)
            return None
        listed = {i.request_id for i in items}
        for item in items:
            row = self._rows.get(item.request_id)
            if row is None:
                self._rows[item.request_id] = _Row(item, inherited=not self._read_ok, db=snap)
            else:
                row.item = item
                if row.future is None and row.resp is None:
                    row.db = snap  # 쉬는 행은 방금 읽은 묶음의 행이다. 답을 기다리는 행은 보낸 묶음 그대로
        self._read_ok = True
        self._read_at = time.monotonic()
        self._items = items
        for request_id in [r for r, row in self._rows.items()
                           if r not in listed and row.future is None
                           and not _holds_old_reply(row, snap)]:
            del self._rows[request_id]  # ⑥ 등으로 끝남
        return items

    def _finish_rows(self, items: list[SendItem]) -> None:
        """기다리는 요청이 없는 행 중 더 보내지 않을 것을 마무리한다 ④ ⑤ ⑦."""
        for item in items:
            row = self._rows.get(item.request_id)
            if row is None or row.future is not None or row.resp is not None:
                continue  # 답을 기다리는 중이거나, 받은 답을 아직 못 썼다(거짓 결과 모름으로 덮지 않는다)
            if row.tries >= MAX_TRIES or (item.expired and row.tries > 0):
                write, args = record_unconfirmed, (DETAIL_NO_ANSWER,)
            elif item.expired and not row.inherited:
                write, args = record_not_sent, ((DETAIL_NOT_SENT_BUSY,) if row.capped else ())
            elif item.expired:
                write, args = record_unconfirmed, (DETAIL_RESTART,)
            else:
                continue
            try:
                with row.db.bundle.bridge_pool.connection(timeout=DB_TIMEOUT_SEC) as conn:
                    write(conn, item.request_id, *args)
                del self._rows[item.request_id]
            except Exception as e:
                self._node.get_logger().warning(
                    f"관리 명령 마무리 실패 {item.request_id}: {e!r}", throttle_duration_sec=5.0)

    def _send(self, items: list[SendItem]) -> None:
        now = time.monotonic()
        in_flight = sum(1 for r in self._rows.values() if r.future is not None)
        for item in items:  # created_at 순
            row = self._rows.get(item.request_id)
            if (row is None or row.future is not None or row.resp is not None or now < row.due
                    or row.tries >= MAX_TRIES or item.expired):
                continue  # 5번을 다 썼거나 창이 지난 행은 보내지 않는다(마무리는 _finish_rows)
            if in_flight >= MAX_IN_FLIGHT:
                row.capped = True
                continue
            client = self._clients[item.command]
            if not self._comm.ready(client, item.command):
                continue  # 세지 않는다
            row.tries += 1
            row.client = client
            row.sent_at = now
            row.future = client.call_async(
                convert.command_request(ALL_COMMANDS[item.command].srv, item.request_id,
                                        item.target, item.mark_missing, item.basket, item.force, item.zone_ids,
                                        item.stamp))
            # 대상이 주문(trip_id)인 명령은 ref(request_id)가 이미 식별자라 target을 비운다
            log_target = "" if ALL_COMMANDS[item.command].target_field in ("trip_id", None) else item.target
            self._comm.sent(row.future, item.command, target=log_target,
                            ref=item.request_id, limit_ms=int(REPLY_TIMEOUT_SEC * 1000))
            row.future.add_done_callback(lambda _f: self._guard.trigger())
            in_flight += 1
