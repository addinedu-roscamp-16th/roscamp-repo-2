#!/usr/bin/env bash
# 주문 DB(design/db/compose.yaml)의 비밀번호와 접속 설정을 만든다.
# 비밀번호 파일은 DB 볼륨이 비어 처음 만들 때만 쓰인다. 이미 있는 DB의 비밀번호 바꾸기는 design/db/DB_접속_안내.md 5절(ALTER ROLE).
#   design/db/secrets/postgres_password  (폴더 700, 파일 644: 컨테이너 postgres 사용자가 읽어야 함)
#   ~/.pgpass                            (600)
#   ~/.pg_service.conf                   ([ifp_test] 운영, [ifp_mode_test] 시험 모드, [ifp_test_admin] 관리. 600)
# 이미 있는 것은 덮지 않고 건너뛴다. 비밀번호 파일이 있으면 그 값을 ~/.pgpass에 쓰고,
# 파일이 없는데 ~/.pgpass 줄이 있으면(같은 PC의 다른 저장소 복사본) 그 줄의 값으로 파일을 만든다.
# 둘이 있는데 값이 다르면 값을 보여 주지 않고 멈춘다.
# 비밀번호를 바꾸려면 비밀번호 파일과 ~/.pgpass의 127.0.0.1:55432 줄을 지우고 다시 돌린 뒤,
# 컨테이너를 --force-recreate로 다시 띄운다. (~/.pg_service.conf 섹션은 그대로 둬도 된다.)
set -euo pipefail
umask 077  # ~/.pgpass 등이 만들어지는 순간에도 다른 사용자가 읽지 못하게 한다

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SECRET_DIR="$ROOT/design/db/secrets"
SECRET_FILE="$SECRET_DIR/postgres_password"
PGPASS="$HOME/.pgpass"
SERVICE="$HOME/.pg_service.conf"

mkdir -p "$SECRET_DIR"
chmod 700 "$SECRET_DIR"

PGPASS_LINE=""
if [ -f "$PGPASS" ]; then
  PGPASS_LINE="$(grep -m1 '^127\.0\.0\.1:55432:' "$PGPASS" || true)"
fi
PGPASS_PW=""
[ -z "$PGPASS_LINE" ] || PGPASS_PW="$(printf '%s' "$PGPASS_LINE" | cut -d: -f5)"

valid_pw() { [[ "$1" =~ ^[A-Za-z0-9]{32}$ ]]; }

if [ -s "$SECRET_FILE" ]; then
  PASSWORD="$(tr -d '\r\n' < "$SECRET_FILE")"
  valid_pw "$PASSWORD" || { echo "비밀번호가 영숫자 32자가 아님: $SECRET_FILE 을 지우고 다시 돌리세요" >&2; exit 1; }
  if [ -n "$PGPASS_PW" ] && [ "$PGPASS_PW" != "$PASSWORD" ]; then
    echo "오류: $SECRET_FILE 과 $PGPASS 의 127.0.0.1:55432 줄의 비밀번호가 서로 다릅니다(값은 보여 주지 않음)." >&2
    echo "어느 쪽이 맞는지 정한 뒤 design/db/DB_접속_안내.md 5절(비밀번호 변경)대로 둘을 같게 맞추세요." >&2
    exit 1
  fi
  echo "건너뜀: $SECRET_FILE 이미 있음 (그 값을 씀)"
elif [ -n "$PGPASS_LINE" ]; then
  # 같은 PC의 다른 저장소 복사본(worktree · 새 clone · git clean 뒤): 이미 DB가 쓰는 값을 따른다
  valid_pw "$PGPASS_PW" || { echo "$PGPASS 의 127.0.0.1:55432 줄 비밀번호가 영숫자 32자가 아님: 그 줄을 지우고 다시 돌리세요" >&2; exit 1; }
  PASSWORD="$PGPASS_PW"
  printf '%s' "$PASSWORD" > "$SECRET_FILE"
  echo "만듦: $SECRET_FILE ($PGPASS 의 127.0.0.1:55432 줄 비밀번호를 가져옴)"
else
  PASSWORD="$(openssl rand -base64 32 | tr -dc 'A-Za-z0-9' | head -c 32)"
  valid_pw "$PASSWORD" || { echo "비밀번호 생성 실패(openssl 확인)" >&2; exit 1; }
  printf '%s' "$PASSWORD" > "$SECRET_FILE"
  echo "만듦: $SECRET_FILE"
fi
chmod 644 "$SECRET_FILE"

if [ -n "$PGPASS_LINE" ]; then
  echo "건너뜀: $PGPASS 에 127.0.0.1:55432 줄이 이미 있음"
else
  [ ! -f "$PGPASS" ] || [ -z "$(tail -c1 "$PGPASS")" ] || echo >> "$PGPASS"
  echo "127.0.0.1:55432:*:postgres:$PASSWORD" >> "$PGPASS"
  chmod 600 "$PGPASS"
  echo "더함: $PGPASS"
fi

add_section() {
  local name="$1" dbname="$2"
  if [ -f "$SERVICE" ] && grep -q "^\[$name\]" "$SERVICE"; then
    echo "건너뜀: $SERVICE 에 [$name] 이미 있음"
    return
  fi
  [ ! -s "$SERVICE" ] || [ -z "$(tail -c1 "$SERVICE")" ] || echo >> "$SERVICE"
  printf '[%s]\nhost=127.0.0.1\nport=55432\ndbname=%s\nuser=postgres\n\n' "$name" "$dbname" >> "$SERVICE"
  echo "더함: $SERVICE [$name]"
}
add_section ifp_test ifp_test
add_section ifp_mode_test ifp_mode_test   # 시험 모드 DB (7회차 C-15, docs/시험_모드_실행_안내.md)
add_section ifp_test_admin postgres
chmod 600 "$SERVICE"

cat <<MSG

다음에 할 일:
  docker compose -f $ROOT/design/db/compose.yaml up -d --force-recreate
  export IPONIC_DB_DSN=service=ifp_test IFP_PG_DSN=service=ifp_test_admin
  (시험 모드를 쓸 때) export IPONIC_DB_DSN_TEST=service=ifp_mode_test
MSG
