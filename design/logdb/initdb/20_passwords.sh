#!/usr/bin/env bash
# 빈 볼륨으로 처음 뜰 때만 돈다. 세 계정에 로그인을 켜고 비밀번호를 건다. 비밀번호는 찍지 않는다.
set -euo pipefail
for role in log_writer log_reader comm_ingest; do
  pw="$(tr -d '\r\n' < "/run/secrets/${role}_password")"
  # 따옴표가 SQL에 섞이지 않게 영숫자 16자 이상만 받는다(값은 보여 주지 않음)
  [[ "$pw" =~ ^[A-Za-z0-9]{16,}$ ]] || { echo "오류: ${role} 비밀번호가 영숫자 16자 이상이 아님" >&2; exit 1; }
  # printf는 bash 내장이라 프로세스 인자에 비밀번호가 남지 않는다
  printf "ALTER ROLE %s WITH LOGIN PASSWORD '%s';\n" "$role" "$pw" |
    psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB"
done
