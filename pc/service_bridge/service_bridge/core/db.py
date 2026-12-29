# ---- 브리지 DB 연결 풀과 세션 시간 한도, 모드별 묶음 쥐개 (ROS 의존 없음) ----
from __future__ import annotations

import os
import threading
from collections.abc import Callable
from dataclasses import dataclass

import psycopg
from psycopg_pool import ConnectionPool

# 세션마다 거는 시간 한도: 풀 대기 0.5초 + 실행 1.5초 + 여유가 fleet 호출 한도 3초 안에 들게.
# lock_timeout은 statement_timeout보다 짧게, 트랜잭션을 연 채 멈춘 연결은 10초 뒤 끊는다
SESSION_OPTIONS = (
    "-c statement_timeout=1500 -c lock_timeout=500 "
    "-c idle_in_transaction_session_timeout=10000"
)


# ---- DB 주소 ----
NORMAL_DSN_ENV = "IPONIC_DB_DSN"
TEST_DSN_ENV = "IPONIC_DB_DSN_TEST"  # 시험 모드 DB(ifp_mode_test). 없으면 전환을 받지 않음


def dsn_from_env() -> str:
    # 기본 주소는 없다: 비밀번호가 코드에 남지 않게 pg_service로 주도록 강제
    dsn = os.environ.get(NORMAL_DSN_ENV)
    if not dsn:
        raise SystemExit("IPONIC_DB_DSN이 없습니다. tools/db/setup_db_secrets.sh를 돌린 뒤 "
                         "IPONIC_DB_DSN=service=ifp_test로 주세요")
    return dsn


def dsns_from_env() -> dict[str, str]:
    """{"NORMAL": IPONIC_DB_DSN}, IPONIC_DB_DSN_TEST가 비어 있지 않으면 "TEST"도 (설계 3-2)."""
    dsns = {"NORMAL": dsn_from_env()}
    test = os.environ.get(TEST_DSN_ENV)
    if test:
        dsns["TEST"] = test
    return dsns


# ---- 연결 풀 만들기 ----
def make_pool(dsn: str, *, open: bool = True) -> ConnectionPool:
    # 크기는 실행기 스레드 4개와 같게 고정. 연결을 0.5초 안에 못 얻거나
    # 기다리는 요청이 8개를 넘으면 DB 오류로 답한다.
    # connection() 블록 하나가 트랜잭션 하나(정상이면 커밋, 예외면 롤백)
    return ConnectionPool(
        dsn,
        min_size=4,
        max_size=4,
        timeout=0.5,
        max_waiting=8,
        check=ConnectionPool.check_connection,
        kwargs={"options": SESSION_OPTIONS, "autocommit": False},
        open=open,
    )


# ---- 같은 DB 알아보기 (설계 3-2 "같은 DB 거절", 사용자 결정 12-16) ----
# 이름 규칙(_test로 끝남)은 쓰지 않는다: 운영 DB가 이미 ifp_test다. 서버 주소 · 포트 · DB 이름으로 본다.
# 유닉스 소켓 연결이면 주소 · 포트가 NULL이라 이름만 같아도 같은 DB로 본다(켜지 않는 쪽으로 틀림)
DB_IDENTITY_SQL = "SELECT host(inet_server_addr()), inet_server_port(), current_database()"


def db_identity(dsn: str, timeout: float = 3.0) -> tuple[str | None, int | None, str]:
    """(서버 주소, 포트, DB 이름). 붙지 못하면 psycopg.OperationalError를 그대로 올린다."""
    with psycopg.connect(dsn, connect_timeout=max(1, round(timeout)), autocommit=True) as conn:
        host, port, name = conn.execute(DB_IDENTITY_SQL).fetchone()
    return host, port, name


def same_identity(a: tuple[str | None, int | None, str], b: tuple[str | None, int | None, str]) -> bool:
    """db_identity 두 값이 같은 DB인지. 한쪽이라도 소켓 연결(주소 NULL)이면 이름만 견준다(켜지 않는 쪽)."""
    if a[0] is None or b[0] is None:
        return a[2] == b[2]
    return a == b


def same_database(a_dsn: str, b_dsn: str, timeout: float = 3.0) -> bool:
    """두 DSN이 같은 DB를 가리키는지. 문자열이 달라도(127.0.0.1 · localhost 등) 서버가 보는 값으로 견준다."""
    return same_identity(db_identity(a_dsn, timeout), db_identity(b_dsn, timeout))


# ---- 모드별 연결 묶음 ----
@dataclass(frozen=True)
class DbBundle:
    """한 모드의 연결 묶음. C-14 뒤에는 묶음 안 풀 수 · 계정만 바뀐다(설계 3-2)."""
    dsn: str                      # LISTEN · 같은 DB 검사용
    bridge_pool: ConnectionPool   # 브리지 노드(서버 콜백 · 보내는 객체)
    web_pool: ConnectionPool      # 웹 요청

    def close(self, timeout: float = 5.0) -> None:
        """두 풀을 닫는다. 한 풀을 둘로 쓴 묶음(시험 · 옛 호출)은 한 번만 닫는다.
        부르는 즉시 새 빌리기는 PoolClosed다(timeout은 풀 일꾼 스레드를 기다리는 한도일 뿐).
        빌려 간 연결을 기다려 주려면 부르기 전에 기다린다(전환 ④의 옛 묶음, mode_switch._close_later)."""
        try:
            self.bridge_pool.close(timeout=timeout)
        finally:
            if self.web_pool is not self.bridge_pool:
                self.web_pool.close(timeout=timeout)


def open_bundle(dsn: str) -> DbBundle:
    """풀 둘을 만들고 기다리지 않고 연다: DB가 없어도 /system/mode는 바로 내야 하므로(첫 확인은 노드 타이머)."""
    bridge_pool = make_pool(dsn, open=False)
    bridge_pool.open(wait=False)
    web_pool = make_pool(dsn, open=False)
    web_pool.open(wait=False)
    return DbBundle(dsn, bridge_pool, web_pool)


@dataclass(frozen=True)
class DbSnap:
    """쥐개가 내주는 바꿀 수 없는 값. 요청 하나 · 보내기 하나는 처음 읽은 값을 끝까지 쓴다(P7)."""
    gen: int      # 켤 때 1, swap마다 + 1
    mode: str     # NORMAL · TEST
    bundle: DbBundle


class DbHolder:
    """모드별 DSN과 지금 묶음(DbSnap) 하나를 쥔다. 노드 · 보내는 객체 · 웹이 풀 대신 이것을 받는다.

    has(mode): 그 모드의 DSN이 따로 있는가(= 그 모드로 바꿀 수 있는가).
    start(mode): 자기 DSN이 없는 모드는 NORMAL DSN 하나로 켠다(6회차 방식, Ruling F2).
    묶음을 닫는 일은 부른 쪽 몫이다(swap이 돌려준 옛 값, 끌 때 current())."""

    def __init__(self, dsns: dict[str, str],
                 opener: Callable[[str], DbBundle] = open_bundle):
        self._dsns = dict(dsns)
        self._opener = opener
        self._lock = threading.Lock()
        self._snap: DbSnap | None = None
        self._fixed: DbBundle | None = None  # fixed()의 묶음: start가 열지 않고 이것을 쓴다

    @classmethod
    def fixed(cls, bridge_pool, web_pool, dsn: str, mode: str | None = None,
              dsns: dict[str, str] | None = None) -> DbHolder:
        """이미 만든 풀 묶음 하나(시험 · 옛 호출). mode가 있으면 그 모드로 시작된 상태(gen 1),
        None이면 start(mode)가 모드만 정한다. dsns를 주면 has · dsn_for · open_for가 그것을 본다
        (두 DB 시험). 안 주면 {"NORMAL": dsn}."""
        holder = cls(dsns if dsns is not None else {"NORMAL": dsn})
        holder._fixed = DbBundle(dsn, bridge_pool, web_pool)
        if mode is not None:
            holder._snap = DbSnap(1, mode, holder._fixed)
        return holder

    def start(self, mode: str) -> DbSnap:
        """켤 때 한 번: 그 모드 묶음을 열고 gen 1. 같은 모드로 이미 시작됐으면 그 값을 돌려준다."""
        with self._lock:
            if self._snap is not None:
                if self._snap.mode != mode:
                    raise RuntimeError(f"이미 {self._snap.mode} 모드로 시작됨, start({mode!r}) 거절")
                return self._snap
            if self._fixed is not None:
                bundle = self._fixed
            else:
                bundle = self._opener(self._dsns.get(mode) or self._dsns["NORMAL"])
            self._snap = DbSnap(1, mode, bundle)
            return self._snap

    def current(self) -> DbSnap:
        """지금 값. 잠금 안에서 읽어 (세대, 모드, 묶음)이 한 번에 맞는다."""
        with self._lock:
            if self._snap is None:
                raise RuntimeError("DbHolder가 아직 시작되지 않음(start 전)")
            return self._snap

    def has(self, mode: str) -> bool:
        return mode in self._dsns

    def dsn_for(self, mode: str) -> str | None:
        return self._dsns.get(mode)

    def open_for(self, mode: str) -> DbBundle:
        """④ 도착 묶음을 연다. 닫은 풀은 다시 열 수 없어 매번 새 묶음이다."""
        dsn = self._dsns.get(mode)
        if dsn is None:
            raise ValueError(f"{mode} 모드의 DB 연결이 없음")
        return self._opener(dsn)

    def swap(self, mode: str, bundle: DbBundle) -> DbSnap:
        """묶음을 통째로 바꾸고(gen + 1) 옛 값을 돌려준다. 옛 묶음 닫기는 부른 쪽."""
        with self._lock:
            if self._snap is None:
                raise RuntimeError("DbHolder가 아직 시작되지 않음(start 전)")
            old = self._snap
            self._snap = DbSnap(old.gen + 1, mode, bundle)
            return old
