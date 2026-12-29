#!/usr/bin/env bash
# 로그 서버 끝까지 시험 (CL-12, 관제 PC). 실제 로그 DB(ifp_log)와 실제 계정(comm_ingest)을 쓴다.
#   받는 서비스(127.0.0.1:<시험 포트>)를 띄우고, 표본 jsonl 두 파일을 보내는 도구로 보내 DB 줄 수를 맞춘다.
#   1) --once: 행 수 = 파일 줄 수 - 머리 줄, sender = 'e2e'
#   2) --from-start --once: 행 수 그대로(중복은 DB가 막음)
#   3) 받는 서비스를 끈 채 100줄 더함 -> --once 종료 코드 1, 다시 켜고 --once -> 종료 코드 0, 행 수 +100
# 끝나면(실패해도) 받는 서비스를 끄고, 관리자 연결로 이 시험의 boot_id 행을 지우고, 임시 폴더를 지운다.
#
# 준비: tools/db/setup_logdb_secrets.sh · tools/logdb/migrate.sh 를 마치고 로그 DB가 떠 있어야 한다.
#       ~/.pg_service.conf 에 [ifp_log_ingest](받는 서비스) · [ifp_log_admin](줄 세기 · 지우기)이 있어야 한다.
# 쓰기: bash tools/logdb/e2e_ingest.sh
#   E2E_PORT        시험 포트(기본 18090. 8090 · 8000 · 8765 · 8097은 쓰지 않음)
#   PYTHON          파이썬(기본 ~/venv/iponic/bin/python: FastAPI · uvicorn · psycopg · PyJWT)
#   E2E_SERVER_LOG  주면 끝날 때 받는 서비스 로그를 그 파일로 복사한다
#   TMPDIR          임시 폴더를 만들 곳(기본 /tmp)
# 결과 줄만 찍는다. 하나라도 어긋나면 종료 코드 1.
set -euo pipefail
umask 077

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PY="${PYTHON:-$HOME/venv/iponic/bin/python}"
PORT="${E2E_PORT:-18090}"
ADMIN_DSN="service=ifp_log_admin dbname=ifp_log"
LINES_PER_FILE=1500
EXTRA=100
export PYTHONPATH="$ROOT/pc/log_ingest${PYTHONPATH:+:$PYTHONPATH}"

case "$PORT" in
  8090|8000|8765|8097) echo "실패: 포트 $PORT 는 시험에 쓰지 않음" >&2; exit 1 ;;
esac

TMP="$(mktemp -d "${TMPDIR:-/tmp}/e2e_ingest.XXXXXX")"
BOOT="e2e-$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')"
SERVER_PID=""
FAILED=0

pass() { echo "통과: $*"; }
fail() { echo "실패: $*"; FAILED=1; }

# 관리자 연결로 이 시험 boot_id의 행 수(전체, sender가 e2e가 아닌 것)
db_counts() {
  "$PY" -I - "$ADMIN_DSN" "$BOOT" <<'EOF'
import sys, psycopg
with psycopg.connect(sys.argv[1]) as c:
    n, other = c.execute(
        "SELECT count(*), count(*) FILTER (WHERE sender <> 'e2e') FROM comm_log WHERE boot_id = %s",
        (sys.argv[2],)).fetchone()
print(n, other)
EOF
}

db_delete() {
  "$PY" -I - "$ADMIN_DSN" "$BOOT" <<'EOF'
import sys, psycopg
with psycopg.connect(sys.argv[1]) as c:
    print(c.execute("DELETE FROM comm_log WHERE boot_id = %s", (sys.argv[2],)).rowcount)
EOF
}

stop_server() {
  if [ -n "$SERVER_PID" ] && kill -0 "$SERVER_PID" 2>/dev/null; then
    kill "$SERVER_PID" 2>/dev/null || true
    # 시간 제한을 두고 PID로 기다린다. 끝나지 않으면 KILL
    if ! timeout 15 bash -c "while kill -0 $SERVER_PID 2>/dev/null; do sleep 0.2; done"; then
      kill -9 "$SERVER_PID" 2>/dev/null || true
    fi
    wait "$SERVER_PID" 2>/dev/null || true
  fi
  SERVER_PID=""
}

cleanup() {
  local rc=$?
  set +e
  stop_server
  if [ -n "${E2E_SERVER_LOG:-}" ] && [ -f "$TMP/server.log" ]; then
    cp "$TMP/server.log" "$E2E_SERVER_LOG"
  fi
  if [ "$FAILED" -ne 0 ] || [ "$rc" -ne 0 ]; then
    echo "--- 받는 서비스 로그(끝 20줄) ---"
    tail -n 20 "$TMP/server.log" 2>/dev/null
    for f in "$TMP"/sender_*.log; do
      [ -f "$f" ] || continue
      echo "--- $(basename "$f") (끝 10줄) ---"
      tail -n 10 "$f"
    done
  fi
  local deleted
  deleted="$(db_delete 2>/dev/null)" || deleted="(지우기 실패: boot_id $BOOT 를 관리자 연결로 지우세요)"
  echo "정리: 받는 서비스 끔, $BOOT 행 지움 $deleted, 임시 폴더 지움"
  rm -rf "$TMP"
  if [ "$FAILED" -ne 0 ] && [ "$rc" -eq 0 ]; then rc=1; fi
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 1' INT TERM

port_free() {
  "$PY" -I - "$PORT" <<'EOF'
import socket, sys
s = socket.socket()
# 받는 서비스처럼 SO_REUSEADDR: 앞 시험의 TIME_WAIT는 비어 있는 것으로, 듣는 소켓만 쓰는 중으로 본다
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
try:
    s.bind(("127.0.0.1", int(sys.argv[1])))
except OSError:
    sys.exit(1)
finally:
    s.close()
EOF
}

start_server() {
  "$PY" -m log_ingest.server --config "$TMP/server.toml" >> "$TMP/server.log" 2>&1 &
  SERVER_PID=$!
  local i body
  for i in $(seq 1 100); do
    if ! kill -0 "$SERVER_PID" 2>/dev/null; then
      SERVER_PID=""
      fail "받는 서비스가 뜨지 않음"
      exit 1
    fi
    if body="$(curl -fsS --max-time 2 "http://127.0.0.1:$PORT/v1/health" 2>/dev/null)"; then
      if [ "$body" != '{"ok":true,"db":true}' ]; then
        fail "health 응답이 다름: $body"
        exit 1
      fi
      return 0
    fi
    sleep 0.2
  done
  fail "받는 서비스가 20초 안에 health에 답하지 않음"
  exit 1
}

# sender <이름> [옵션...]: 보내는 도구를 돌리고 종료 코드를 돌려준다(로그는 임시 폴더에)
sender() {
  local name="$1"; shift
  local rc=0
  timeout 120 "$PY" -m log_ingest.sender --config "$TMP/sender.toml" "$@" \
    > "$TMP/sender_$name.log" 2>&1 || rc=$?
  echo "$rc"
}

check_rows() {
  local what="$1" want="$2" got other
  read -r got other < <(db_counts)
  if [ "$got" = "$want" ] && [ "$other" = "0" ]; then
    pass "$what: DB 행 $got = 기대 $want, sender 모두 e2e"
  else
    fail "$what: DB 행 $got, 기대 $want, sender가 e2e가 아닌 행 $other"
  fi
}

if ! port_free; then
  fail "포트 $PORT 가 이미 쓰이는 중"
  exit 1
fi

# ---- 준비: 키 · 등록 목록 · 설정 · 표본 파일 ----
mkdir -p "$TMP/comm" "$TMP/state"
"$PY" -m log_ingest.keys new --private "$TMP/keys/sender_key.pem" \
  --public "$TMP/keys/sender_key.pub.pem" > /dev/null

cat > "$TMP/registry.toml" <<EOF
[senders.e2e]
public_key = "$TMP/keys/sender_key.pub.pem"
EOF
cat > "$TMP/server.toml" <<EOF
listen = ["127.0.0.1"]
port = $PORT
registry = "$TMP/registry.toml"
pg_service = "ifp_log_ingest"
EOF
SINCE="$(date -d '1 hour ago' --iso-8601=seconds)"
cat > "$TMP/sender.toml" <<EOF
server_url = "http://127.0.0.1:$PORT"
sub = "e2e"
private_key = "$TMP/keys/sender_key.pem"
comm_log_dir = "$TMP/comm"
state_file = "$TMP/state/sender.json"
since = "$SINCE"
EOF

# 표본 줄: comm_log.py _line()과 같은 19칸 · 같은 순서. 파일 첫 줄은 머리 줄(seq 0)
# gen <노드> <첫 seq> <줄 수> <파일> [header]
gen() {
  "$PY" -I - "$BOOT" "$@" <<'EOF'
import json, sys
from datetime import datetime, timedelta, timezone
boot, node, first, n, path = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), sys.argv[5]
header = len(sys.argv) > 6 and sys.argv[6] == "header"
host = "e2e-host"
base = datetime.now(timezone.utc) - timedelta(minutes=10)
iso = lambda t: t.isoformat(timespec="milliseconds")
with open(path, "a", encoding="utf-8") as f:
    if header:
        f.write(json.dumps({"v": 1, "seq": 0, "kind": "header", "host": host, "node": node,
                            "boot_id": boot, "ros_domain_id": "", "discovery_server": "",
                            "ts": iso(base)}, ensure_ascii=False) + "\n")
    for seq in range(first, first + n):
        line = {
            "v": 1, "ts": iso(base + timedelta(milliseconds=seq)), "seq": seq, "host": host,
            "node": node, "boot_id": boot, "up_s": round(seq * 0.001, 3),
            "system_mode": "TEST", "kind": "srv", "side": "client", "name": "/e2e/check",
            "target": "e2e", "ref": f"r{seq}", "attempt": 1, "phase": "done",
            "result": "ok", "reason": "", "ms": 1.5, "limit_ms": 1000,
        }
        f.write(json.dumps(line, ensure_ascii=False) + "\n")
EOF
}
FILE_A="$TMP/comm/e2e-host_e2e_a_${BOOT}.jsonl"
FILE_B="$TMP/comm/e2e-host_e2e_b_${BOOT}.jsonl"
gen e2e_a 1 "$LINES_PER_FILE" "$FILE_A" header
gen e2e_b 1 "$LINES_PER_FILE" "$FILE_B" header

file_rows() {  # 파일 줄 수 - 머리 줄(파일마다 1줄)
  local files lines
  files=$(ls "$TMP"/comm/*.jsonl | wc -l)
  lines=$(cat "$TMP"/comm/*.jsonl | wc -l)
  echo $((lines - files))
}

start_server
pass "받는 서비스 127.0.0.1:$PORT health {\"ok\":true,\"db\":true} (boot_id $BOOT)"

# ---- 1) --once ----
want="$(file_rows)"
rc="$(sender once1 --once)"
[ "$rc" = 0 ] && pass "1) --once 종료 코드 0" || fail "1) --once 종료 코드 $rc"
check_rows "1) 파일 줄 수 - 머리 줄" "$want"

# ---- 2) --from-start --once ----
rc="$(sender fromstart --from-start --once)"
[ "$rc" = 0 ] && pass "2) --from-start --once 종료 코드 0" || fail "2) --from-start --once 종료 코드 $rc"
check_rows "2) 다시 보낸 뒤 행 수 그대로" "$want"

# ---- 3) 받는 서비스가 꺼진 동안 ----
stop_server
gen e2e_a $((LINES_PER_FILE + 1)) "$EXTRA" "$FILE_A"
rc="$(sender down --once)"
[ "$rc" = 1 ] && pass "3) 서비스 꺼짐 --once 종료 코드 1" || fail "3) 서비스 꺼짐 --once 종료 코드 $rc (기대 1)"
check_rows "3) 꺼진 동안 행 수 그대로" "$want"
start_server
rc="$(sender up --once)"
[ "$rc" = 0 ] && pass "3) 다시 켠 뒤 --once 종료 코드 0" || fail "3) 다시 켠 뒤 --once 종료 코드 $rc"
check_rows "3) 다시 켠 뒤 행 수 +$EXTRA" "$((want + EXTRA))"
[ "$(file_rows)" = "$((want + EXTRA))" ] || fail "3) 파일 줄 수가 기대와 다름"

if [ -s "$TMP/state/rejected.jsonl" ]; then
  fail "rejected.jsonl 에 $(wc -l < "$TMP/state/rejected.jsonl")줄"
else
  pass "rejected.jsonl 비어 있음"
fi

[ "$FAILED" -eq 0 ] && echo "결과: 모두 통과" || echo "결과: 실패 있음"
