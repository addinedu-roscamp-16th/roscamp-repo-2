#!/usr/bin/env bash
# 로그 DB(design/logdb/compose.yaml)의 비밀번호와 접속 설정을 만든다.
#   design/logdb/secrets/{postgres,log_writer,log_reader,comm_ingest}_password (폴더 700, 파일 644: 컨테이너가 읽어야 함)
#   ~/.pgpass            127.0.0.1:55433 줄 넷 (600)
#   ~/.pg_service.conf   [ifp_log] [ifp_log_reader] [ifp_log_ingest] [ifp_log_admin] (600)
# 이미 있는 것은 덮지 않고 건너뛴다. 비밀번호 파일이 있으면 그 값을 쓰고, 없는데 ~/.pgpass 줄이 있으면
# 그 줄의 값으로 파일을 만든다. 둘이 있는데 다르면 값을 보여 주지 않고 멈춘다. 비밀번호는 찍지 않는다.
# 운영 시험 DB(55432)의 줄 · [ifp_test*] 섹션은 읽지도 고치지도 않는다.
set -euo pipefail
umask 077

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SECRET_DIR="$ROOT/design/logdb/secrets"
PGPASS="$HOME/.pgpass"
SERVICE="$HOME/.pg_service.conf"
PORT=55433

mkdir -p "$SECRET_DIR"
chmod 700 "$SECRET_DIR"

valid_pw() { [[ "$1" =~ ^[A-Za-z0-9]{32}$ ]]; }

# setup_user <계정>: 비밀번호 파일과 ~/.pgpass 줄을 맞춘다
setup_user() {
  local user="$1" file="$SECRET_DIR/${1}_password" line="" pgpw="" pw
  if [ -f "$PGPASS" ]; then
    line="$(grep -m1 "^127\.0\.0\.1:$PORT:\*:$user:" "$PGPASS" || true)"
  fi
  [ -z "$line" ] || pgpw="${line#127.0.0.1:$PORT:\*:$user:}"

  if [ -s "$file" ]; then
    pw="$(tr -d '\r\n' < "$file")"
    valid_pw "$pw" || { echo "비밀번호가 영숫자 32자가 아님: $file 을 지우고 다시 돌리세요" >&2; exit 1; }
    if [ -n "$pgpw" ] && [ "$pgpw" != "$pw" ]; then
      echo "오류: $file 과 $PGPASS 의 127.0.0.1:$PORT $user 줄의 비밀번호가 서로 다릅니다(값은 보여 주지 않음)." >&2
      echo "design/logdb/README.md 의 비밀번호 바꾸기대로 둘을 같게 맞추세요." >&2
      exit 1
    fi
    echo "건너뜀: $file 이미 있음 (그 값을 씀)"
  elif [ -n "$line" ]; then
    valid_pw "$pgpw" || { echo "$PGPASS 의 127.0.0.1:$PORT $user 줄 비밀번호가 영숫자 32자가 아님: 그 줄을 지우고 다시 돌리세요" >&2; exit 1; }
    pw="$pgpw"
    printf '%s' "$pw" > "$file"
    echo "만듦: $file ($PGPASS 줄의 비밀번호를 가져옴)"
  else
    pw="$(openssl rand -base64 48 | tr -dc 'A-Za-z0-9' | head -c 32)"
    valid_pw "$pw" || { echo "비밀번호 생성 실패(openssl 확인)" >&2; exit 1; }
    printf '%s' "$pw" > "$file"
    echo "만듦: $file"
  fi
  chmod 644 "$file"

  if [ -n "$line" ]; then
    echo "건너뜀: $PGPASS 에 127.0.0.1:$PORT $user 줄이 이미 있음"
  else
    [ ! -f "$PGPASS" ] || [ -z "$(tail -c1 "$PGPASS")" ] || echo >> "$PGPASS"
    echo "127.0.0.1:$PORT:*:$user:$pw" >> "$PGPASS"
    chmod 600 "$PGPASS"
    echo "더함: $PGPASS ($user)"
  fi
}
setup_user postgres
setup_user log_writer
setup_user log_reader
setup_user comm_ingest

add_section() {
  local name="$1" dbname="$2" user="$3"
  if [ -f "$SERVICE" ] && grep -q "^\[$name\]" "$SERVICE"; then
    echo "건너뜀: $SERVICE 에 [$name] 이미 있음"
    return
  fi
  [ ! -s "$SERVICE" ] || [ -z "$(tail -c1 "$SERVICE")" ] || echo >> "$SERVICE"
  printf '[%s]\nhost=127.0.0.1\nport=%s\ndbname=%s\nuser=%s\n\n' "$name" "$PORT" "$dbname" "$user" >> "$SERVICE"
  echo "더함: $SERVICE [$name]"
}
add_section ifp_log ifp_log log_writer
add_section ifp_log_reader ifp_log log_reader
add_section ifp_log_ingest ifp_log comm_ingest
add_section ifp_log_admin postgres postgres
chmod 600 "$SERVICE"

cat <<MSG

다음에 할 일:
  docker compose -f $ROOT/design/logdb/compose.yaml up -d
  export IPONIC_LOGDB_DSN=service=ifp_log IFP_LOGDB_ADMIN_DSN=service=ifp_log_admin
MSG
