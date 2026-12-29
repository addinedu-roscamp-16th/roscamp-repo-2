# ---- 운영 모드 전환 절차 (7회차 C-15 TM-03, ROS 의존 없음) ----
# 설계: docs/superpowers/specs/2026-12-16-sprint7-test-mode-design.md 2장 · 3-3. 6회차 뼈대(12-10)를 구현으로 바꿈.
# - 요청 경로는 POST /api/admin/system_mode · .../cancel로 정했다(명세 3.1, 2026-12-16, IR-91). 로드맵 U-05
#   (관리 명령에 넣는 안)는 이 경로로 닫혔다. 웹은 ①까지 하고 202로 답한다.
# - ② 뒤는 BridgeNode의 1초 타이머(step, SWITCH_TICK_SEC)가 진행한다. ②에는 시간 제한이 없어 웹 스레드에서 돌리지 않는다.
# - 같은 전환을 가리는 방법(설계 3-3 (다)): central은 T 뒤의 SYNCING → 같은 boot_id RUNNING,
#   fleet은 ④에서 올린 세대 E보다 큰 epoch의 MODE_SWITCHED. 전환 번호 칸은 없다(contract 그대로).
# - 전환 상태는 브리지 메모리에만 둔다(P4). 다시 켜지면 켤 때 모드로 돌아오고, 두 DB는 이미 정지다(P2).
#
# 절차 (phase 값 순서, 설계 2장 표):
#   ① PAUSING      요청 검사 → 7001 · run_state 잠금 뒤 마감 · 전환 확인 → 출발 DB 정지 쓰기 → 커밋 직전 상태를 세움
#   ② WAITING      막는 운반 건(hard_blocking, 재배정 대기 뺌) 0 + central 정지 반영을 기다림.
#                  마지막 검사와 SWITCHING 진입은 전환 잠금 안에서. [전환 취소]는 여기서만 받음
#   ③ ENTRY_CLOSE  [마감 자리 C-13b] 정상 → 시험 진입 마감. 판단 C 전에는 건너뜀
#   ④ SWITCHING    도착 묶음 열기 · 도착 DB 정지 + 세대 올림 → 옛 리스너 멈춤 → 묶음 바꿈 → 새 리스너 → 화면 다시 연결.
#                  실패하면 여기 머물고 missing ["bridge"](다시 시도하지 않음, 복구는 브리지 다시 켬)
#   ⑤ EXIT_CLOSE   [마감 자리 C-13b] 시험 → 정상 해제 마감. /system/mode 발행 **전에** 정상 DB에 OPS_RESUME + 정지를
#                  커밋(마감 설계 5장). 판단 C 전에는 건너뜀
#   ⑥ CONFIRMING   T를 적고 바로 /system/mode 발행 → central · fleet 완료 판정. 60초는 T부터
#   끝             전환 상태를 비움. 작업 모드는 정지 그대로(관리자 [작업 시작])
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace

import psycopg
from psycopg.errors import UniqueViolation
from psycopg.pq import TransactionStatus
from psycopg_pool import PoolTimeout

from service_bridge.core.blocking import BlockingTrip, blocking_trips, hard_blocking
from service_bridge.core.db import DbHolder, same_database
from service_bridge.core.run_mode import write_run_mode
from service_bridge.core.types import PlaceError

log = logging.getLogger(__name__)

MODES = ("NORMAL", "TEST")

# ---- 전환 단계 (전환 상태 phase 값, 뼈대 그대로) ----
PAUSING = "PAUSING"          # ① 출발 DB에 정지를 쓰는 중(커밋 전). central 반영 대기는 ②
WAITING = "WAITING"          # ② 막는 운반 건 · central 정지 반영을 기다림
ENTRY_CLOSE = "ENTRY_CLOSE"  # ③ [마감 자리] 진입 마감 (C-13b 전에는 거치지 않음)
SWITCHING = "SWITCHING"      # ④ 도착 DB로 바꿈
EXIT_CLOSE = "EXIT_CLOSE"    # ⑤ [마감 자리] 해제 마감, /system/mode 발행 전 (C-13b 전에는 거치지 않음)
CONFIRMING = "CONFIRMING"    # ⑥ 완료 판정을 기다림

CONFIRM_MISSING_SEC = 60.0   # ⑥에 들어간 T부터 이만큼 지나면 빠진 쪽을 보임
OLD_BUNDLE_DRAIN_SEC = 5.0   # 옛 묶음을 닫기 전 빌려 간 연결을 기다리는 한도
SAME_DB_TIMEOUT_SEC = 3.0    # ① 도착 DB에 붙어 같은 DB인지 보는 한도(잠금 밖)
_CLOSE_LOCK_KEY = 7001       # 마감과 같은 잠금(core/close.py _LOCK_KEY). 트랜잭션 첫 문장


@dataclass(frozen=True)
class SwitchState:
    """진행 중인 전환 하나 (설계 3-3 (가)). 바꿀 수 없는 값이라 바뀔 때마다 통째로 새로 둔다.

    from_mode · to_mode: NORMAL · TEST. run_mode_before: ①에서 정지로 쓰기 전 작업 모드(기록 · 화면용,
    끝나도 되돌리지 않음). started_at: 요청을 받은 때(monotonic 초, 기록용). 60초 판정은 started_at이
    아니라 confirm_started_at(T)부터 센다: ②는 시간 제한이 없어 started_at부터 세면 기다림만으로 60초가 지난다.
    request_id: 전환 요청 키(같은 키 다시 보냄). epoch_floor: ④에서 올린 도착 DB 세대 E(fleet 판정).
    blocking: ②의 막는 운반 건. paused_applied: central이 정지를 반영했는가.
    fleet_done: fleet MODE_SWITCHED를 받았는가. missing: 화면에 보일 빠진 쪽(central · fleet · bridge).
    """

    phase: str
    from_mode: str
    to_mode: str
    run_mode_before: str
    account_id: int
    started_at: float
    request_id: str
    epoch_floor: int | None = None
    confirm_started_at: float | None = None
    blocking: tuple[BlockingTrip, ...] = ()
    paused_applied: bool = False
    fleet_done: bool = False
    missing: tuple[str, ...] = ()

    def view(self) -> dict:
        """WS work_state.switch 모양(명세 3.1)."""
        return {
            "phase": self.phase,
            "from": self.from_mode,
            "to": self.to_mode,
            "blocking": [{"trip_id": b.trip_id, "status": b.status, "reason": b.reason}
                         for b in self.blocking],
            "paused_applied": self.paused_applied,
            "cancellable": self.phase == WAITING,
            "missing": list(self.missing),
        }


@dataclass(frozen=True)
class SwitchReply:
    """전환 · 취소의 202 답. replayed는 같은 키 다시 보냄(본문에는 싣지 않음)."""

    system_mode: str
    switching: dict | None
    changed: bool = False
    canceled: bool = False
    replayed: bool = False

    def body(self) -> dict:
        if self.canceled:
            return {"system_mode": self.system_mode, "switching": self.switching, "canceled": True}
        return {"system_mode": self.system_mode, "switching": self.switching, "changed": self.changed}


def _false() -> bool:
    return False


def _nothing(*_args) -> None:
    return None


@dataclass
class SwitchPorts:
    """전환이 브리지 바깥(노드 · 웹)에 부탁하는 일. 기본값은 아무것도 하지 않음(core 시험용, Ruling F4).
    main.build가 앱 · 전환기를 만든 뒤 채운다(Task 6, Ruling F5)."""

    pause_applied: Callable[[], bool] = _false        # central이 지금 boot_id로 정지를 반영했고 RUNNING인가
    wake_run_mode: Callable[[], None] = _nothing      # 작업 모드 전송을 깨움
    stop_listener: Callable[[], None] = _nothing      # ④ 옛 DB 알림 연결 멈춤
    start_listener: Callable[[str], None] = _nothing  # ④ 새 DB 알림 연결
    reset_screens: Callable[[], None] = _nothing      # ④ 열린 화면 연결 모두 끊기
    publish_mode: Callable[[], None] = _nothing       # ⑥ /system/mode 다시 냄
    arm_central: Callable[[float], None] = _nothing   # ⑥ T를 central 판정에 넘김
    central_resynced: Callable[[], bool] = _false     # ⑥ T 뒤 SYNCING → RUNNING을 봤는가
    forget_backoff: Callable[[], None] = _nothing     # ④ 묶음을 바꾼 뒤 넘기기의 다시 보낼 시각을 버림
    #   (출발 DB 줄 때문에 잡힌 쉼이 도착 DB 줄에 걸리지 않게, Task 3 검토 M2)


@dataclass(frozen=True)
class _Canceled:
    """마지막 취소: 취소 요청 키 · 계정 · 처음 답, 취소된 전환의 요청 키."""
    key: str
    account_id: int
    reply: SwitchReply
    switch_key: str


def _unavailable(reason: str) -> PlaceError:
    return PlaceError(409, "SWITCH_UNAVAILABLE", "지금은 운영 모드를 바꿀 수 없음", {"reason": reason})


def _conflict() -> PlaceError:
    return PlaceError(409, "IDEMPOTENCY_CONFLICT", "같은 키로 다른 본문이 왔음")


class ModeSwitcher:
    """전환 상태 하나와 전환 잠금 하나(설계 3-3 (가)). 상태를 바꾸는 일(①의 세움, ②의 마지막 검사와
    SWITCHING 진입, 취소)은 전환 잠금 안에서만 한다. 읽기(current · view)는 잠금 없이 참조 하나를 읽는다."""

    def __init__(self, db: DbHolder, ports: SwitchPorts, *,
                 clock: Callable[[], float] = time.monotonic):
        self._db = db
        self._ports = ports
        self._clock = clock
        self._lock = threading.Lock()       # 전환 잠금
        self._state: SwitchState | None = None
        # 마지막 취소 하나: 같은 키 다시 보냄에 처음 답. 새 전환이 시작돼도 남긴다(설계 6장 10의 메모리 한계,
        # Task 5 검토 S1). 취소된 전환의 요청 키도 함께 둬 그 키로 다시 오면 충돌로 답한다
        self._last_cancel: _Canceled | None = None
        self._read_failed = False           # ② 읽기 실패 로그를 한 번만
        self.version = 0                    # 상태가 바뀔 때마다 + 1 (웹 ticker가 견줌)
        self.last_check_hook: Callable[[], None] = _nothing   # 시험용: ② 마지막 검사 뒤, 전환 잠금 안

    # ---- 읽기 ----
    def current(self) -> SwitchState | None:
        return self._state

    def is_switching(self) -> bool:
        return self._state is not None

    def view(self) -> dict | None:
        st = self._state
        return st.view() if st is not None else None

    # ---- ① 시작 ----
    def begin(self, conn: psycopg.Connection, from_mode: str, to_mode: str, account_id: int,
              key: str) -> SwitchReply | PlaceError:
        """전환을 시작한다. conn은 웹 요청이 읽은 묶음의 연결(P7), 트랜잭션은 여기서 연다.
        그래서 열린 트랜잭션이 없는 새 연결이어야 한다(7001이 트랜잭션 첫 문장, 아니면 RuntimeError).
        from_mode는 웹이 요청 처음에 읽은 모드. 잠금 안에서 지금 모드와 다르면(그 사이 다른 전환이 끝남)
        목표가 이미 지금 모드이므로 P3대로 바뀐 것 없음으로 답한다(Task 5 검토 S2).

        잠금 대기 초과 등 DB 예외는 그대로 올린다(웹이 503 BUSY로 바꿈). 역할 · NOT_DEV는 웹 몫(같은 모드 뒤).
        """
        if conn.info.transaction_status != TransactionStatus.IDLE:
            raise RuntimeError("begin에는 열린 트랜잭션이 없는 연결을 준다(프로그래밍 오류)")
        if from_mode not in MODES or to_mode not in MODES:
            return PlaceError(400, "BAD_REQUEST", "운영 모드는 NORMAL · TEST")
        with self._lock:
            snap = self._db.current()   # 모드 확인과 같은 DB 검사가 같은 값 하나를 본다
            found = self._existing(from_mode, to_mode, account_id, key, snap.mode)
        if found is not None:
            return found
        if not self._db.has(to_mode):
            return _unavailable("NO_TEST_DB")
        # 도착 DB에 붙어 같은 DB인지 본다. 잠금 밖에서(최대 3초) 한다
        try:
            same = same_database(snap.bundle.dsn, self._db.dsn_for(to_mode), SAME_DB_TIMEOUT_SEC)
        except Exception as e:  # noqa: BLE001  붙지 못한 까닭은 로그로만
            log.warning("전환 거절: %s DB에 붙지 못함 (%s)", to_mode, e)
            return _unavailable("TEST_DB_UNREACHABLE")
        if same:
            log.warning("전환 거절: %s · %s가 같은 DB", from_mode, to_mode)
            return _unavailable("SAME_DB")

        mine: list[SwitchState] = []   # 이 요청이 세운 상태(커밋 실패 때 그것만 지움)
        try:
            with conn.transaction():
                res = self._begin_tx(conn, from_mode, to_mode, account_id, key, mine)
        except UniqueViolation as e:
            self._drop(mine)
            if e.diag.constraint_name == "admin_action_request_id_key":
                return _conflict()   # 다른 요청(끝난 전환 · 작업 모드 등)이 이미 쓴 키
            raise
        except BaseException:
            self._drop(mine)         # 커밋 실패: 세운 상태를 되돌림(설계 2장 ①)
            raise
        if res is not None:
            return res
        with self._lock:
            st = self._state
            if st is mine[0]:
                st = replace(st, phase=WAITING)
                self._state = st
                self.version += 1
            view = st.view() if st is not None else None
        self._ports.wake_run_mode()
        log.info("전환 시작 %s→%s account=%s run_mode_before=%s key=%s",
                 from_mode, to_mode, account_id, mine[0].run_mode_before, key)
        return SwitchReply(from_mode, view, changed=True)

    def _begin_tx(self, conn, from_mode, to_mode, account_id, key,
                  mine: list[SwitchState]) -> SwitchReply | PlaceError | None:
        """잠금 순서: 7001 → stock_close 검사 → run_state FOR UPDATE → 전환 잠금(마감 설계 3장, P6).
        상대(마감 · 다른 전환)는 잠금을 쥔 뒤에 읽는다. 상태를 세웠으면 None."""
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (_CLOSE_LOCK_KEY,))
        if conn.execute("SELECT 1 FROM stock_close WHERE status = 'IN_PROGRESS'").fetchone():
            return PlaceError(409, "CLOSING", "마감 중에는 운영 모드를 바꿀 수 없음")
        row = conn.execute("SELECT run_mode FROM run_state WHERE id = 1 FOR UPDATE").fetchone()
        if row is None:
            raise RuntimeError("run_state 줄이 없음")
        with self._lock:
            # 잠금 안에서 다시 "전환 중?" · "모드가 그 사이 바뀌었나?"
            found = self._existing(from_mode, to_mode, account_id, key, self._db.current().mode)
            if found is not None:
                return found        # 아무것도 쓰지 않았으므로 빈 트랜잭션이 커밋됨
            write_run_mode(conn, "PAUSE", account_id, "mode_switch", request_id=key,
                           extra={"switch": {"from": from_mode, "to": to_mode}})
            st = SwitchState(PAUSING, from_mode, to_mode, row[0], account_id, self._clock(), key)
            self._state = st        # 커밋 직전에 세움
            self.version += 1
            mine.append(st)
        return None

    def _existing(self, from_mode: str, to_mode: str, account_id: int, key: str,
                  mode: str) -> SwitchReply | PlaceError | None:
        """전환 잠금 안에서: 같은 키면 처음 답 · 충돌, 다른 전환이 있으면 409 MODE_SWITCHING.
        mode는 지금 운영 모드. 전환이 없고 목표가 지금 모드면(같은 모드 요청, 또는 출발 모드를 읽은 뒤
        다른 전환이 끝남) P3."""
        last = self._last_cancel
        if last is not None and key in (last.key, last.switch_key):
            return _conflict()       # 취소 요청의 키 · 취소된 전환의 키로 전환을 보냄
        st = self._state
        if st is None:
            if to_mode == from_mode or from_mode != mode:
                return SwitchReply(mode, None, changed=False)   # P3: 아무것도 쓰지 않음
            return None
        if st.request_id == key:
            if st.to_mode == to_mode and st.account_id == account_id:
                return SwitchReply(mode, st.view(), changed=True, replayed=True)
            return _conflict()
        return PlaceError(409, "MODE_SWITCHING", "이미 운영 모드를 바꾸는 중")

    def _drop(self, mine: list[SwitchState]) -> None:
        with self._lock:
            if mine and self._state is mine[0]:
                self._state = None
                self.version += 1

    # ---- 취소 (②에서만, 설계 3-3 (마)) ----
    def cancel(self, account_id: int, key: str) -> SwitchReply | PlaceError:
        """전환만 그만둔다. 출발 DB는 ①의 정지 그대로, 묶음 · 모드도 그대로. DB에 쓰지 않는다(기록은 로그)."""
        with self._lock:
            last = self._last_cancel
            if last is not None and last.key == key:
                return replace(last.reply, replayed=True) if last.account_id == account_id else _conflict()
            if last is not None and last.switch_key == key:
                return _conflict()   # 취소된 전환 요청의 키로 취소를 보냄
            st = self._state
            if st is None:
                return PlaceError(409, "NOT_SWITCHING", "진행 중인 운영 모드 전환이 없음")
            if st.request_id == key:
                return _conflict()   # 전환 요청의 키로 취소를 보냄
            if st.phase != WAITING:
                return PlaceError(409, "NOT_CANCELLABLE", "지금은 전환을 취소할 수 없음")
            self._state = None
            self.version += 1
            reply = SwitchReply(self._db.current().mode, None, canceled=True)
            self._last_cancel = _Canceled(key, account_id, reply, st.request_id)
        log.info("전환 취소 %s→%s account=%s", st.from_mode, st.to_mode, account_id)
        return reply

    # ---- 1초 타이머 ----
    def step(self) -> None:
        """한 번 본다. ②: 막는 건 0이고 정지가 반영됐으면 전환 잠금 안에서 다시 읽어 확인한 뒤
        SWITCHING으로 넘어가 잠금 밖에서 ④를 한다. ⑥: 완료 판정. SWITCHING(④ 실패로 머무름)에서는
        아무것도 하지 않는다(다시 시도하지 않음, 복구는 브리지 다시 켬, 설계 3-3 (라))."""
        st = self._state
        if st is not None and st.phase == CONFIRMING:
            self._confirm(st)
            return
        if st is None or st.phase != WAITING:
            return
        read = self._read_waiting()
        if read is None:
            return
        with self._lock:
            cur = self._same(st)
            if cur is None:
                return                # 그 사이 취소됨
            cur = self._set_waiting(cur, *read)
            if cur.blocking or not cur.paused_applied:
                return
            read = self._read_waiting()   # 마지막 검사: 잠금 안에서 다시 읽음
            if read is None:
                return
            cur = self._set_waiting(cur, *read)
            if cur.blocking or not cur.paused_applied:
                return
            self.last_check_hook()
            self._state = replace(cur, phase=SWITCHING, blocking=())
            self.version += 1
        log.info("전환 넘어감 %s→%s: 막는 운반 건 0, 정지 반영", st.from_mode, st.to_mode)
        self._do_switch()

    def _same(self, st: SwitchState) -> SwitchState | None:
        cur = self._state
        if cur is None or cur.request_id != st.request_id or cur.phase != WAITING:
            return None
        return cur

    def _read_waiting(self) -> tuple[tuple[BlockingTrip, ...], bool] | None:
        """막는 운반 건(지금 묶음의 브리지 풀)과 central 정지 반영. DB를 못 읽으면 None(②에 머묾)."""
        try:
            with self._db.current().bundle.bridge_pool.connection() as c:
                blocking = tuple(hard_blocking(blocking_trips(c)))
        except (psycopg.Error, PoolTimeout) as e:
            if not self._read_failed:
                log.warning("전환 대기: 막는 운반 건을 읽지 못함 (%s)", e)
            self._read_failed = True
            return None
        self._read_failed = False
        return blocking, bool(self._ports.pause_applied())

    def _set_waiting(self, cur: SwitchState, blocking: tuple[BlockingTrip, ...],
                     applied: bool) -> SwitchState:
        """전환 잠금 안에서: ②의 보이는 값이 바뀌었으면 상태를 새로 두고 version + 1."""
        if cur.blocking == blocking and cur.paused_applied == applied:
            return cur
        new = replace(cur, blocking=blocking, paused_applied=applied)
        self._state = new
        self.version += 1
        return new

    # ---- ④ 바꾸기 ----
    def _do_switch(self) -> None:
        """④ 도착 묶음 열기 · 같은 DB 검사 → 도착 DB 한 트랜잭션(정지 + 세대 올림) → 옛 리스너 멈춤 →
        묶음 바꿈 → 새 리스너 → 화면 다시 연결 → ⑥(T를 적고 /system/mode 발행). ③ · ⑤ 자리는 건너뜀.
        step(전환 타이머 스레드)이 SWITCHING에 넣은 뒤 잠금 밖에서 부른다. 어느 자리든 예외면 _fail."""
        st = self._state
        if st is None or st.phase != SWITCHING:
            return
        old_snap = self._db.current()
        bundle = None
        old = None
        try:
            bundle = self._db.open_for(st.to_mode)
            if same_database(old_snap.bundle.dsn, bundle.dsn, SAME_DB_TIMEOUT_SEC):
                raise RuntimeError(f"{st.from_mode} · {st.to_mode}가 같은 DB")
            with old_snap.bundle.bridge_pool.connection() as c:
                row = c.execute("SELECT epoch FROM bridge_session WHERE node = 'fleet'").fetchone()
            from_epoch = row[0] if row else 0
            epoch = self._pause_and_bump(bundle, st, from_epoch)
            self._ports.stop_listener()
            old = self._db.swap(st.to_mode, bundle)
            self._ports.forget_backoff()
            self._ports.start_listener(bundle.dsn)
            self._ports.reset_screens()
            with self._lock:
                cur = self._state = replace(self._state, epoch_floor=epoch)
                self.version += 1
            # ⑥: T(발행 직전)를 적고 central 판정에 넘긴 뒤 /system/mode. 60초도 T부터
            t = self._clock()
            self._ports.arm_central(t)
            with self._lock:
                self._state = replace(cur, phase=CONFIRMING, confirm_started_at=t)
                self.version += 1
            self._ports.publish_mode()
        except Exception as e:  # noqa: BLE001  ④ 실패: 머물고 bridge를 보임
            self._fail(st, e, bundle if old is None else None)
            if old is not None:
                self._close_later(old)
            return
        log.info("전환 바꿈 %s→%s E=%s gen=%s, /system/mode 발행",
                 st.from_mode, st.to_mode, epoch, old_snap.gen + 1)
        self._close_later(old)

    def _pause_and_bump(self, bundle, st: SwitchState, from_epoch: int) -> int:
        """도착 DB 한 트랜잭션: 정지 쓰기(기록은 ①과 같은 꼴) + fleet 세대를 두 DB 값 중 큰 값 + 1로.
        boot_id는 빈 글(NOT NULL): fleet의 새 Hello는 boot_id가 달라 E + 1을 받는다(설계 3-3 (다))."""
        with bundle.bridge_pool.connection(timeout=SAME_DB_TIMEOUT_SEC) as c, c.transaction():
            if c.execute("SELECT run_mode FROM run_state WHERE id = 1 FOR UPDATE").fetchone() is None:
                raise RuntimeError("도착 DB에 run_state 줄이 없음")
            write_run_mode(c, "PAUSE", st.account_id, "mode_switch", request_id=st.request_id,
                           extra={"switch": {"from": st.from_mode, "to": st.to_mode}})
            row = c.execute(
                "SELECT epoch FROM bridge_session WHERE node = 'fleet' FOR UPDATE").fetchone()
            epoch = max(from_epoch, row[0] if row else 0) + 1
            c.execute(
                "INSERT INTO bridge_session (node, epoch, boot_id) VALUES ('fleet', %s, '') "
                "ON CONFLICT (node) DO UPDATE SET epoch = EXCLUDED.epoch, boot_id = '', "
                "hello_at = now()", (epoch,))
        return epoch

    def _fail(self, st: SwitchState, e: Exception, unswapped) -> None:
        """④ 실패: SWITCHING에 머물고 missing ["bridge"]. /system/mode는 내지 않는다.
        아직 바꾸지 않았으면 연 도착 묶음을 닫는다(아무도 빌려 가지 않음)."""
        with self._lock:
            cur = self._state
            if cur is not None and cur.request_id == st.request_id:
                self._state = replace(cur, phase=SWITCHING, missing=("bridge",))
                self.version += 1
        log.error("전환 실패 %s→%s (④에 머묾, 브리지를 다시 켜야 함): %r",
                  st.from_mode, st.to_mode, e, exc_info=True)
        if unswapped is not None:
            try:
                unswapped.close(OLD_BUNDLE_DRAIN_SEC)
            except Exception as ce:  # noqa: BLE001
                log.warning("전환 실패 뒤 도착 묶음 닫기 실패: %r", ce)

    def _close_later(self, old) -> None:
        """옛 묶음을 데몬 스레드에서 OLD_BUNDLE_DRAIN_SEC 기다린 뒤 닫는다(설계 3-2 · 6장 2).
        풀의 close(timeout)는 부르는 즉시 새 빌리기를 PoolClosed로 막고 timeout은 일꾼 스레드 대기에만
        쓰이므로, 기다림은 닫기 전에 따로 한다. 그동안 옛 값을 쥔 요청 · 보내는 객체의 늦은 답
        (fleet 응답 한도 2초 안의 관리 명령 · 넘기기 답 등)은 출발 DB에 쓴다. 빌린 연결이 없어 보여도
        답을 기다리는 줄은 연결을 쥐지 않으므로 기다림을 줄이지 않는다."""
        def close() -> None:
            try:
                time.sleep(OLD_BUNDLE_DRAIN_SEC)
                old.bundle.close(OLD_BUNDLE_DRAIN_SEC)
            except Exception as e:  # noqa: BLE001
                log.warning("옛 묶음 닫기 실패 gen=%s: %r", old.gen, e)
        threading.Thread(target=close, name="old_bundle_close", daemon=True).start()

    # ---- ⑥ 완료 판정 (설계 3-3 (다) · (라)) ----
    def _confirm(self, st: SwitchState) -> None:
        """central(T 뒤 SYNCING → 같은 boot_id RUNNING)과 fleet(E보다 큰 MODE_SWITCHED)이 모두 오면 끝.
        아니면 T부터 CONFIRM_MISSING_SEC가 지난 뒤 빠진 쪽을 보인다(바뀔 때만 version + 1)."""
        central = bool(self._ports.central_resynced())
        with self._lock:
            cur = self._state
            if cur is None or cur.request_id != st.request_id or cur.phase != CONFIRMING:
                return
            if central and cur.fleet_done:
                self._state = None
                self.version += 1
                done = True
            else:
                done = False
                if self._clock() - cur.confirm_started_at >= CONFIRM_MISSING_SEC:
                    missing = tuple(name for name, ok in (("central", central), ("fleet", cur.fleet_done))
                                    if not ok)
                    if missing != cur.missing:
                        self._state = replace(cur, missing=missing)
                        self.version += 1
        if done:
            log.info("전환 끝 %s→%s E=%s", cur.from_mode, cur.to_mode, cur.epoch_floor)

    def on_mode_switched(self, mode: str, epoch: int) -> None:
        """fleet MODE_SWITCHED를 받음(노드가 ACK 전에 부름). ⑥이고, T 뒤에 받았고, 목표 모드이며,
        epoch가 ④에서 올린 세대 E보다 클 때만 센다. 앞 전환의 늦은 신호는 세지 않는다."""
        with self._lock:
            cur = self._state
            if (cur is None or cur.phase != CONFIRMING or cur.fleet_done
                    or cur.confirm_started_at is None or self._clock() < cur.confirm_started_at
                    or mode != cur.to_mode or cur.epoch_floor is None or epoch <= cur.epoch_floor):
                counted = False
            else:
                self._state = replace(cur, fleet_done=True)
                self.version += 1
                counted = True
        if counted:
            log.info("전환 fleet 끝 받음 mode=%s epoch=%s", mode, epoch)
        else:
            log.info("fleet MODE_SWITCHED 세지 않음 mode=%s epoch=%s (전환: %s)", mode, epoch,
                     None if cur is None else f"{cur.phase} {cur.to_mode} E={cur.epoch_floor}")


# ---- [마감 자리 C-13b] 판단 C 전에는 거치지 않는다(설계 2장 ③ · ⑤). 아무도 부르지 않는다 ----
def entry_close_slot(conn):
    """③ 정상 → 시험 진입 마감. ② 다음, ④ 전.

    의사 코드:
        if 정상 → 시험:
            정상 DB에서 TEST_ENTRY 마감을 시작 · 확정한다(stock_close.close_kind = 'TEST_ENTRY')
            그 실사 수량으로 시험 DB 재고를 만든다([DB] 5절)
        phase = SWITCHING

    - C-13b 전 한계(설계 6장 7): 시험 DB 재고는 복제 시각의 운영 재고다.
    """
    raise NotImplementedError("C-13b: 진입 마감 자리")


def exit_close_slot(conn):
    """⑤ 시험 → 정상 해제 마감. ④ 다음, ⑥의 /system/mode 발행 **전**(마감 설계 5장).

    의사 코드:
        if 시험 → 정상:
            정상 DB에 OPS_RESUME 마감 진행 중(배정 보류) + 정지를 커밋한다(stock_close.close_kind = 'OPS_RESUME')
            실사 · 확정은 마감 절차가 이어 받는다
        phase = CONFIRMING

    - C-13b 전 한계(설계 6장 7): 정상으로 돌아온 뒤 [작업 시작] 전에 기존 마감(실사)을 한 번 한다.
    """
    raise NotImplementedError("C-13b: 해제 마감 자리")

