#!/usr/bin/env bash
# 이미 돌고 있는 로그 DB(볼륨 ifp_logdb_data)에 002_comm_log.sql을 적용한다. 새 볼륨은 compose가 알아서 적용한다.
# 순서: 비밀번호 파일 확인 -> pg_dump 백업 -> 행 수 세기 -> 002 적용 -> comm_ingest 로그인 켜기 -> 행 수 대조(줄었을 때만 오류).
# 이 PC에는 psql · pg_dump가 없으므로 모두 컨테이너 안에서 돌린다. 비밀번호는 찍지 않고 인자에 싣지 않는다.
set -euo pipefail
umask 077

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
COMPOSE=(docker compose -f "$ROOT/design/logdb/compose.yaml")
SECRET="$ROOT/design/logdb/secrets/comm_ingest_password"
SQL="$ROOT/design/logdb/migrations/002_comm_log.sql"
BACKUP_DIR="$HOME/iponic_backups/logdb"

dbexec() { "${COMPOSE[@]}" exec -T db "$@"; }
psql_ifp() { dbexec psql -U postgres -d ifp_log -v ON_ERROR_STOP=1 -qAt "$@"; }

counts() {
  psql_ifp -c "SELECT (SELECT count(*) FROM topic_log) || ' ' || (SELECT count(*) FROM recorder_log)"
}

if [ ! -s "$SECRET" ]; then
  echo "오류: $SECRET 이 없습니다. 먼저 bash tools/db/setup_logdb_secrets.sh 를 돌리세요." >&2
  exit 1
fi
pw="$(tr -d '\r\n' < "$SECRET")"
[[ "$pw" =~ ^[A-Za-z0-9]{16,}$ ]] || { echo "오류: comm_ingest 비밀번호가 영숫자 16자 이상이 아님" >&2; exit 1; }

before="$(counts)"
echo "적용 전 topic_log · recorder_log 행 수: $before"

mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"
dump="$BACKUP_DIR/ifp_log_$(date +%Y%m%d-%H%M%S).dump"
dbexec pg_dump -U postgres -Fc ifp_log > "$dump"
chmod 600 "$dump"
if [ ! -s "$dump" ]; then
  echo "오류: 백업 파일이 비었습니다: $dump" >&2
  exit 1
fi
echo "백업: $dump"

dbexec psql -U postgres -d ifp_log -v ON_ERROR_STOP=1 -q < "$SQL"
echo "적용: $SQL"

# printf는 bash 내장이라 프로세스 인자에 비밀번호가 남지 않는다
printf "ALTER ROLE comm_ingest WITH LOGIN PASSWORD '%s';\n" "$pw" | psql_ifp > /dev/null
echo "comm_ingest 로그인을 켬"

after="$(counts)"
read -r before_t before_r <<< "$before"
read -r after_t after_r <<< "$after"
echo "적용 후 topic_log · recorder_log 행 수: $after"
echo "log_schema_version: $(psql_ifp -c "SELECT string_agg(version::text, ',' ORDER BY version) FROM log_schema_version")"
# 기록 노드가 쓰는 중이면 행이 늘 수 있으므로 줄어든 경우만 오류로 본다
if [ "$after_t" -lt "$before_t" ] || [ "$after_r" -lt "$before_r" ]; then
  echo "오류: 적용 뒤 행 수가 줄었습니다(전 $before, 후 $after). 백업($dump)으로 확인하세요." >&2
  exit 1
fi
