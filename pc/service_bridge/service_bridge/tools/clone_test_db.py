# ---- 시험 모드 DB 준비: 운영 DB를 복제하고 진행 건을 끝냄 (7회차 C-15 TM-07, 설계 3-5) ----
#     IPONIC_DB_DSN=service=ifp_test IPONIC_DB_DSN_TEST=service=ifp_mode_test \
#         python -m service_bridge.tools.clone_test_db
# 원본 IPONIC_DB_DSN(운영 DB), 대상 IPONIC_DB_DSN_TEST(시험 모드 DB). 대상은 지우고 다시 만든다.
# 1. 대상 확인: 두 DSN이 같은 DB(서버 · 포트 · DB 이름)면 멈춤, 원본에 진행 중 마감이 있으면 멈춤,
#    대상 이름이 운영 DB 이름(ifp_test, 이것도 _test로 끝남)이거나 _test로 끝나지 않으면 멈춤(지우는 명령 막기).
# 2. 복제: 관리 DB(postgres)로 대상 DROP · CREATE(TEMPLATE template0) 뒤, 컨테이너 안 pg_dump | pg_restore.
#    이 PC에 pg_dump가 없어 IPONIC_PG_EXEC(기본 "docker exec -i db-pg-1") 뒤에 붙여 부른다. 그래서 두 DB가
#    그 컨테이너의 서버에 있어야 한다. 덤프는 원본에 다른 연결이 있어도 되므로 브리지가 운영 DB를 쥔 채로 된다.
# 3. 정리(한 트랜잭션): 끝 상태가 아닌 운반 건은 취소(이력 OPERATOR_ABORT, SYSTEM), 주문 요약 다시 셈,
#    넘기기 대기 비움, 열린 알림 닫음, 끝나지 않은 관리 명령(SENT · final_result 없음)을 UNCONFIRMED로 닫음
#    (덤프 15초 안의 행이 시험 DB에서 다시 보내지지 않게), 작업 모드 정지(사람 없이: updated_by NULL, admin_action 줄 없음).
#    재고 · 원장은 건드리지 않는다(복제 시각의 운영 재고). 대상에 진행 중 마감이 복제됐으면 멈춤(다시 돌림).
# 4. 출력: 복제 시각, 정리 건수, DEV 계정 수(0이면 경고). 실패는 0이 아닌 종료 코드.
# DB 만들기 · 지우기에 CREATEDB가 필요해 서비스 계정이 아니라 관리 계정(postgres)으로 돌린다(Q-25).
# C-14 뒤에는 시험 서비스 계정 GRANT를 대상 DB에 다시 적용해야 한다(이 브랜치에는 C-14가 없어 하지 않음).
from __future__ import annotations

import argparse
import datetime
import os
import shlex
import subprocess
import sys
import tempfile
from collections.abc import Sequence

import psycopg
from psycopg import sql

from service_bridge.core.db import TEST_DSN_ENV, db_identity, dsn_from_env, same_database, same_identity
from service_bridge.core.order_sync import recompute_order_summary
from service_bridge.core.run_mode import pause_by_tool
from service_bridge.core.transitions import TERMINAL
from service_bridge.tools.setup_db import MAINTENANCE_DB, dsn_dbname, require_test_db

PG_EXEC_ENV = "IPONIC_PG_EXEC"            # 기본 "docker exec -i db-pg-1" (계획 "결정 기록" 3)
DEFAULT_PG_EXEC = "docker exec -i db-pg-1"
PG_USER = "postgres"                      # 컨테이너 안에서 pg_dump · pg_restore를 부르는 DB 계정
DUMP_TIMEOUT_SEC = 600
LOCK_LEDGER = 7001                        # 잠금 순서(SB-05): 7001 공유 → orders → trip
OPERATING_DB = "ifp_test"                 # 운영 DB 이름(설계 8장 9). _test로 끝나도 대상이 되면 안 됨


def pg_exec_from_env() -> list[str]:
    return shlex.split(os.environ.get(PG_EXEC_ENV) or DEFAULT_PG_EXEC)


# ---- 1. 대상 확인 ----
def _identity(dsn: str) -> tuple:
    """(서버 주소, 포트, DB 이름). DB가 아직 없으면(처음 복제) 같은 서버의 관리 DB로 주소를 읽고 이름은 DSN에서."""
    try:
        return db_identity(dsn)
    except psycopg.OperationalError:
        host, port, _ = db_identity(psycopg.conninfo.make_conninfo(dsn, dbname=MAINTENANCE_DB))
        return host, port, dsn_dbname(dsn)


def refuse_same_db(src_dsn: str, dst_dsn: str) -> None:
    """두 DSN이 같은 DB면 SystemExit. 대상 DB가 아직 없어도 된다."""
    try:
        same = same_database(src_dsn, dst_dsn)
    except psycopg.OperationalError:
        same = same_identity(db_identity(src_dsn), _identity(dst_dsn))
    if same:
        raise SystemExit("clone_test_db: 원본과 대상이 같은 DB를 가리켜 멈춤 "
                         f"({TEST_DSN_ENV}를 시험 모드 DB로 주세요)")


def refuse_operating_db(dst_dsn: str, tool: str = "clone_test_db") -> None:
    """대상 이름이 운영 DB(ifp_test)면 SystemExit. 붙지 않고 DSN(과 pg_service)만 읽는다.
    두 환경 변수를 바꿔 주면 운영 DB도 _test로 끝나 다른 검사를 모두 지나므로 이름으로 먼저 막는다.
    tool은 오류 글 머리(시험 주문 도구도 같은 검사를 씀)."""
    if dsn_dbname(dst_dsn) == OPERATING_DB:
        raise SystemExit(f"{tool}: 대상이 운영 DB({OPERATING_DB})라 멈춤. {TEST_DSN_ENV}와 "
                         "IPONIC_DB_DSN이 바뀌지 않았는지 보세요")


def refuse_open_close(src_dsn: str) -> None:
    """원본에 진행 중 마감(stock_close IN_PROGRESS)이 있으면 SystemExit."""
    with psycopg.connect(src_dsn, autocommit=True) as conn:
        row = conn.execute("SELECT close_id FROM stock_close WHERE status = 'IN_PROGRESS'").fetchone()
    if row is not None:
        raise SystemExit(f"clone_test_db: 원본에 진행 중 마감(close_id {row[0]})이 있어 멈춤. "
                         "마감을 끝내거나 취소한 뒤 다시 돌리세요")


# ---- 2. 복제 ----
def dump_restore(src_dsn: str, dst_dsn: str, pg_exec: list[str],
                 timeout: float = DUMP_TIMEOUT_SEC) -> None:
    """대상 DB를 지우고 빈 DB로 만든 뒤 원본 덤프를 복원한다. 실패하면 SystemExit(대상은 빈 채로 남음).

    대상 이름 확인(require_test_db)은 부르는 쪽(main) 몫이다(시험 틀의 t_ DB에서도 돌게).
    """
    src = db_identity(src_dsn)[2]
    dst = dsn_dbname(dst_dsn)
    if not dst:
        raise SystemExit("clone_test_db: 대상 DB 이름을 알 수 없어 멈춤")
    admin = psycopg.conninfo.make_conninfo(dst_dsn, dbname=MAINTENANCE_DB)
    with psycopg.connect(admin, autocommit=True) as c:
        # FORCE는 대상에 남은 연결(지난 시험의 브리지 등)을 끊는다
        c.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(dst)))
        c.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(dst)))
    dump_cmd = [*pg_exec, "pg_dump", "-U", PG_USER, "-Fc", src]
    restore_cmd = [*pg_exec, "pg_restore", "-U", PG_USER, "-d", dst,
                   "--exit-on-error", "--single-transaction"]
    # 덤프의 오류 글은 파일로 받는다(파이프로 받으면 복원을 기다리는 동안 버퍼가 차 멈출 수 있음)
    with tempfile.TemporaryFile() as dump_err:
        try:
            dump = subprocess.Popen(dump_cmd, stdout=subprocess.PIPE, stderr=dump_err)
        except OSError as e:
            raise SystemExit(f"clone_test_db: 덤프 명령을 부르지 못함 ({PG_EXEC_ENV} 확인): {e}") from e
        try:
            restore = subprocess.run(restore_cmd, stdin=dump.stdout, capture_output=True,
                                     timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as e:
            dump.kill()
            raise SystemExit(f"clone_test_db: 복원 명령 실패: {e}") from e
        finally:
            dump.stdout.close()   # 복원이 먼저 끝나도 덤프가 쓰기에서 멈추지 않게
            try:
                dump.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                dump.kill()
                dump.wait()
        dump_err.seek(0)
        dump_msg = dump_err.read().decode(errors="replace").strip()
    if dump.returncode != 0:
        raise SystemExit(f"clone_test_db: pg_dump 실패({dump.returncode}): {dump_msg}")
    if restore.returncode != 0:
        raise SystemExit(f"clone_test_db: pg_restore 실패({restore.returncode}): "
                         f"{restore.stderr.decode(errors='replace').strip()}")


# ---- 3. 정리 ----
def close_trips(conn: psycopg.Connection, trip_ids: Sequence[str] | None = None) -> dict:
    """끝 상태가 아닌 운반 건을 취소로 끝낸다(이력 OPERATOR_ABORT, actor SYSTEM). trip_ids가 없으면 모두.

    주문 요약을 다시 세고, 끝낸 건의 넘기기 대기 줄을 지운다. 재고 · 원장은 건드리지 않는다.
    끝난 건 · 없는 번호는 건너뛴다. {"trips", "orders", "dispatch"} 건수.
    실행 안내의 손 정리(버튼이 받지 않는 보류 건)도 이 함수를 번호를 주어 부른다.
    """
    ended = sorted(TERMINAL)
    want = None if trip_ids is None else list(trip_ids)
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock_shared(%s)", (LOCK_LEDGER,))
        order_ids = [r[0] for r in conn.execute(
            "SELECT DISTINCT order_id FROM trip WHERE status <> ALL(%s) "
            "AND (%s::text[] IS NULL OR trip_id = ANY(%s)) ORDER BY order_id",
            (ended, want, want)).fetchall()]
        order_cur = {oid: conn.execute(
            "SELECT status FROM orders WHERE order_id = %s FOR UPDATE", (oid,)).fetchone()[0]
            for oid in order_ids}
        trips = conn.execute(
            "SELECT trip_id, order_id, status, robot_id FROM trip "
            "WHERE status <> ALL(%s) AND (%s::text[] IS NULL OR trip_id = ANY(%s)) "
            "ORDER BY trip_id FOR UPDATE", (ended, want, want)).fetchall()
        for trip_id, order_id, status, robot_id in trips:
            conn.execute("UPDATE trip SET status = 'CANCELLED', finished_at = now() "
                         "WHERE trip_id = %s", (trip_id,))
            conn.execute(
                "INSERT INTO status_history (order_id, trip_id, from_status, to_status, reason, "
                "robot_id, actor) VALUES (%s, %s, %s, 'CANCELLED', 'OPERATOR_ABORT', %s, 'SYSTEM')",
                (order_id, trip_id, status, robot_id))
        for oid, cur in order_cur.items():
            recompute_order_summary(conn, oid, cur)
        done = [t[0] for t in trips]
        dispatch = conn.execute("DELETE FROM trip_dispatch WHERE trip_id = ANY(%s)", (done,)).rowcount
    return {"trips": len(trips), "orders": len(order_cur), "dispatch": dispatch}


def cleanup(conn: psycopg.Connection) -> dict:
    """복제한 운영 진행 건을 한 트랜잭션에서 끝낸다. {"trips", "orders", "dispatch", "alerts"} 건수."""
    with conn.transaction():
        # 원본 검사와 덤프 사이에 시작된 마감이 복제됐으면 멈춘다(되돌림). 다시 돌리면 원본 검사가 막는다
        row = conn.execute("SELECT close_id FROM stock_close WHERE status = 'IN_PROGRESS'").fetchone()
        if row is not None:
            raise SystemExit(f"clone_test_db: 복제한 DB에 진행 중 마감(close_id {row[0]})이 있어 멈춤. "
                             "운영 DB의 마감을 끝내거나 취소한 뒤 다시 돌리세요")
        out = close_trips(conn)
        out["dispatch"] += conn.execute("DELETE FROM trip_dispatch").rowcount
        out["alerts"] = conn.execute(
            "UPDATE alert SET status = 'RESOLVED', resolved_at = now() WHERE status = 'OPEN'").rowcount
        conn.execute("UPDATE admin_action SET final_result = 'UNCONFIRMED' "
                     "WHERE result = 'SENT' AND final_result IS NULL")
        pause_by_tool(conn)
    return out


# ---- 실행 ----
def main(args=None) -> int:
    argparse.ArgumentParser(
        description="운영 DB(IPONIC_DB_DSN)를 시험 모드 DB(IPONIC_DB_DSN_TEST)로 복제하고 진행 건을 끝낸다. "
                    "대상 DB는 지우고 다시 만든다(이름이 _test로 끝날 때만)").parse_args(args)
    src = dsn_from_env()
    dst = os.environ.get(TEST_DSN_ENV)
    if not dst:
        raise SystemExit(f"clone_test_db: {TEST_DSN_ENV}가 없습니다. 예: {TEST_DSN_ENV}=service=ifp_mode_test")
    refuse_operating_db(dst)      # 가장 먼저: 어느 DB에도 붙기 전에
    try:
        refuse_same_db(src, dst)
        refuse_open_close(src)
        name = require_test_db(dst)   # 지우는 명령: DROP 바로 앞에서 이름을 다시 본다
        at = datetime.datetime.now().astimezone()
        dump_restore(src, dst, pg_exec_from_env())
        with psycopg.connect(dst, autocommit=True) as conn:
            out = cleanup(conn)
            devs = conn.execute("SELECT count(*) FROM account WHERE role = 'DEV'").fetchone()[0]
    except psycopg.Error as e:
        print(f"clone_test_db: DB 오류로 멈춤: {e}", file=sys.stderr)
        return 1
    print(f"clone_test_db: {db_identity(src)[2]} → {name} 복제함, 복제 시각 {at.isoformat(timespec='seconds')}")
    print(f"clone_test_db: 정리 — 운반 건 취소 {out['trips']}, 주문 {out['orders']}, "
          f"넘기기 대기 {out['dispatch']}, 알림 닫음 {out['alerts']}, 작업 모드 정지")
    print(f"clone_test_db: DEV 계정 {devs}개")
    if devs == 0:
        print("clone_test_db: 경고 — DEV 계정이 없습니다. 운영 DB에 DEV 한 줄을 넣고(시험 모드 실행 안내 1) "
              "다시 복제하세요", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
