# ---- 시험 DB 확인: IPONIC_DB_DSN으로 붙어 select 1 (tmux 브리지 창이 브리지를 띄우기 전에 부름) ----
#   python -m service_bridge.tools.check_db && python -m service_bridge.main ...
# 종료 코드 0 = 붙음, 1 = 못 붙음(할 일을 알려 줌). DB 컨테이너가 막 켜져 아직 받지 못하면 --wait초까지 다시 해 본다.
import argparse
import sys
import time

import psycopg

from service_bridge.core.db import dsn_from_env

HINT_SETUP = ("시험 DB 없음: python -m service_bridge.tools.setup_db 를 돌리세요(DB를 지우고 다시 만듦). "
              "DB 컨테이너는 tmpfs라 PC나 컨테이너를 다시 켜면 비어 있습니다")
HINT_SERVER = "DB 서버에 붙지 못함: docker compose -f design/db/compose.yaml up -d 와 포트를 확인하세요"
RETRY_S = 1.0


# ---- 서버가 답한 거절(DB · 계정 없음, 비밀번호 틀림)인지 ----
# psycopg 연결 오류에는 sqlstate가 비어 와서 문구로 가른다. 켜지는 중(starting up)은 기다리면 풀린다
def server_refused(error: Exception) -> bool:
    text = str(error)
    return "FATAL" in text and "starting up" not in text


# ---- 붙어 보기: (성공 여부, 서버가 답한 거절인지, 마지막 오류 한 줄) ----
def check(dsn: str, wait_s: float, *, connect=None,
          clock=time.monotonic, sleep=time.sleep) -> tuple[bool, bool, str]:
    connect = connect or psycopg.connect
    deadline = clock() + wait_s
    while True:
        try:
            with connect(dsn, connect_timeout=2) as conn:
                conn.execute("select 1")
            return True, False, ""
        except psycopg.Error as error:
            last = " ".join(str(error).split())
            if server_refused(error):
                return False, True, last
            if clock() >= deadline:
                return False, False, last
        sleep(RETRY_S)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="시험 DB에 붙을 수 있는지 확인")
    parser.add_argument("--wait", type=float, default=15.0, help="서버가 켜지기를 기다릴 최대 초 (기본 15)")
    args = parser.parse_args(argv)
    ok, refused, error = check(dsn_from_env(), args.wait)
    if ok:
        print("시험 DB 확인: 연결됨")
        return 0
    print(HINT_SETUP if refused else HINT_SERVER, file=sys.stderr)
    print(f"  ({error})", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
