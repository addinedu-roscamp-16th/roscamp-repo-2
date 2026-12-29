"""DB 넣기 (CL-12). 요청 하나 = 트랜잭션 하나.

줄마다 SAVEPOINT를 열어 값 오류(SQLSTATE 22 · 23)만 그 줄에서 되돌리고,
그 밖의 DB 오류는 요청 전체를 되돌려 StoreUnavailable로 올린다(서버는 503).
결과는 커밋이 끝난 뒤에만 돌려준다.
"""
import time
from dataclasses import dataclass, field

import psycopg
import psycopg_pool

from .lines import FIELDS

# 시간 한도: 보내는 도구는 응답을 10초 기다린다(sender.http_send). 풀 대기 3초 + 쓰기 4초
# + 커밋이 그 안에 끝나야, 응답이 오기 전에 보내는 쪽이 끊고 같은 묶음을 또 보내는 일이 줄어든다.
# - POOL_WAIT_S: 빈 연결을 기다리는 시간(겹친 요청 · DB 재시작 직후).
# - WRITE_BUDGET_S: 한 요청의 모든 줄을 넣는 데 쓰는 시간. 문장마다 한도 안이어도 합이 길어질 수 있어 따로 본다.
#   1,000줄 요청은 관제 PC에서 0.4 ~ 0.7초(2026-12-10 임시 DB 측정)라 여유가 있다.
# - STATEMENT_TIMEOUT_MS · LOCK_TIMEOUT_MS: 문장 하나 · 잠금 대기 하나의 한도(같은 줄을 다른 요청이
#   넣는 중이면 유일 색인 잠금을 기다린다). set_config(..., true)라 이 트랜잭션에만 걸리고
#   풀로 돌아간 연결에는 남지 않는다.
# 어느 한도든 넘으면 요청 전체를 되돌리고 StoreUnavailable(503). 보내는 도구가 위치를 넘기지 않고 다시 보낸다.
POOL_WAIT_S = 3
WRITE_BUDGET_S = 4
STATEMENT_TIMEOUT_MS = 2000
LOCK_TIMEOUT_MS = 1000

_SQL = ("INSERT INTO comm_log (" + ", ".join(FIELDS) + ", sender) VALUES ("
        + ", ".join(["%s"] * (len(FIELDS) + 1)) + ") ON CONFLICT DO NOTHING RETURNING 1")
_SET_LIMITS = ("SELECT set_config('statement_timeout', %s, true), "
               "set_config('lock_timeout', %s, true)")


class StoreUnavailable(Exception):
    """DB 오류 · 연결 실패 · 쓰기 시간 초과. 요청의 커밋이 확인되지 않았다."""


@dataclass
class InsertResult:
    inserted: list[int] = field(default_factory=list)
    duplicate: list[int] = field(default_factory=list)
    rejected: list[tuple[int, str]] = field(default_factory=list)


class Store:
    def __init__(self, conninfo: str, max_size: int = 4):
        # open=True여도 연결을 기다리지 않는다. DB가 꺼져 있어도 만들어진다
        self._pool = psycopg_pool.ConnectionPool(
            conninfo, min_size=1, max_size=max_size, open=True, timeout=POOL_WAIT_S,
            check=psycopg_pool.ConnectionPool.check_connection)

    def insert(self, rows: list[dict], sender: str) -> InsertResult:
        """rows를 한 트랜잭션으로 넣는다. 돌려준 번호는 rows 안의 순번(0부터).

        값 오류 줄만 rejected에 넣고 나머지는 이어 넣는다. 그 밖의 오류 · 시간 초과는
        아무것도 남기지 않고 StoreUnavailable. 결과는 커밋이 끝난 뒤에만 돌려준다.
        """
        res = InsertResult()
        try:
            with self._pool.connection() as conn:
                deadline = time.monotonic() + WRITE_BUDGET_S
                with conn.transaction():
                    # 풀 대기 제한은 연결을 받은 뒤의 SQL 실행이나 잠금 대기에 적용되지 않는다.
                    conn.execute(_SET_LIMITS, (f"{STATEMENT_TIMEOUT_MS}ms", f"{LOCK_TIMEOUT_MS}ms"))
                    for i, row in enumerate(rows):
                        # 여러 문장이 각각 시간 안에 끝나도 묶음 처리 시간이 쌓일 수 있다.
                        if time.monotonic() >= deadline:
                            raise StoreUnavailable("DB 묶음 쓰기 시간 초과")
                        params = [row[f] for f in FIELDS] + [sender]
                        try:
                            with conn.transaction():  # 줄마다 SAVEPOINT
                                got = conn.execute(_SQL, params).fetchone()
                        except (psycopg.errors.DataError, psycopg.errors.IntegrityError) as e:
                            res.rejected.append((i, f"db:{e.sqlstate}"))
                            continue
                        (res.inserted if got else res.duplicate).append(i)
                    if time.monotonic() >= deadline:
                        raise StoreUnavailable("DB 묶음 쓰기 시간 초과")
        except (psycopg.Error, psycopg_pool.PoolTimeout) as e:
            # 연결 문자열 · 비밀번호가 새지 않게 오류 종류만 적는다
            raise StoreUnavailable(f"DB 넣기 실패: {type(e).__name__}") from e
        return res

    def ping(self) -> bool:
        try:
            with self._pool.connection(timeout=2) as conn:
                conn.execute("SELECT 1")
            return True
        except Exception:
            return False

    def close(self) -> None:
        self._pool.close()
