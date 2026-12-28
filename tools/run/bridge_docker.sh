#!/usr/bin/env bash
# 서비스 브리지를 컨테이너로 띄우는 호스트 명령 하나.
#   bridge_docker.sh <local|real> up [-d]           빌드 → 띄움 (앞에서 Ctrl+C로 끔, -d는 뒤에서)
#   bridge_docker.sh real up [-d] [--confirmed-real] 실물 망 질문을 건너뜀(운영 화면 확인 창용, 사용자 12-22)
#   bridge_docker.sh [local|real] down              끔 (접속 폴더도 지움)
#   bridge_docker.sh [local|real] logs [-f]
#   bridge_docker.sh <local|real> tool <이름> [인자…] 정해진 시험 도구 (docker/bridge/entrypoint.sh)
# 알림은 표준 오류에 "bridge_docker.sh: " 머리를 붙인다. 실패 · 취소는 종료 1.
# 설계: docs/superpowers/specs/2026-12-17-bridge-docker-design.md 4.4 "비밀" · 4.6
#
# DB 접속 파일은 통째로 붙이지 않는다. up · tool 때마다 mktemp -d로 새 폴더를 만들어
# IPONIC_DB_DSN(_TEST)의 섹션과 그 포트의 .pgpass 줄만 뽑아 쓰고, 그 폴더만 /run/pg에 붙인다.
# 그 폴더를 쓰는 iponic-bridge 컨테이너가 없을 때만 지운다(계획 P-15).
#
# 시험은 이 파일을 source해 함수를 하나씩 부른다(docker/bridge/test_bridge_docker.sh의 bd_call).
# 그래서 set -uo pipefail은 bd_main 안에서 걸고, 맨 끝에서만 bd_main을 부른다.

umask 077

BD_PROJECT=iponic-bridge
BD_CONTAINER=iponic-bridge-bridge-1
BD_MOUNT_FMT='{{range .Mounts}}{{if eq .Destination "/run/pg"}}{{.Source}}{{end}}{{end}}'
BD_INFO_FMT='{{.OperatingSystem}} | {{json .SecurityOptions}}'
BD_USAGE='쓰는 법: bridge_docker.sh <local|real> up [-d] | real up [-d] [--confirmed-real] | [local|real] down | [local|real] logs [-f] | <local|real> tool <이름> [인자…]'
# 이미지에 들어가는 입력(계획 P-10). 여기가 바뀌었으면 커밋 표시에 +dirty
BD_IMAGE_PATHS=(interfaces/fleet_interfaces pc/fleet_core pc/service_bridge pc/estop pc/requirements.txt
  tools/net/net_ds.sh design/db/order_db.sql design/db/order_db_extra.sql
  docker/bridge/Dockerfile docker/bridge/entrypoint.sh)

bd_err() { printf 'bridge_docker.sh: %s\n' "$*" >&2; }

# 집 폴더 아래 경로는 ~/… 로 보인다
bd_show_path() {
  local p=$1
  case $p in "$HOME"/*) p="~${p#"$HOME"}" ;; esac
  printf '%s\n' "$p"
}

# 저장소 뿌리 (이 파일이 링크로 불려도, 어느 폴더에서 불려도 실제 위치 기준)
bd_root() {
  local self
  self=$(readlink -f -- "${BASH_SOURCE[0]}") || return 1
  self=${self%/*}   # …/tools/run
  self=${self%/*}   # …/tools
  printf '%s\n' "${self%/*}"
}

# 인자 → 전역 BD_NET · BD_CMD · BD_DETACH · BD_FOLLOW · BD_ARGS · BD_CONFIRMED_REAL. 틀리면 쓰는 법을 보이고 1
# BD_CONFIRMED_REAL은 늘 여기서 0으로 시작한다: 셸에 남은 같은 이름의 값으로는 실물 망 질문을 건너뛰지 못함
bd_parse_args() {
  BD_NET= BD_CMD= BD_DETACH=0 BD_FOLLOW=0 BD_ARGS=() BD_CONFIRMED_REAL=0
  case ${1:-} in local|real) BD_NET=$1; shift ;; esac
  BD_CMD=${1:-}
  [ "$#" -gt 0 ] && shift
  case $BD_CMD in
    up)
      if [ -n "$BD_NET" ] && bd_parse_up_opts "$@"; then return 0; fi
      BD_DETACH=0 BD_CONFIRMED_REAL=0 ;;
    down)
      [ "$#" -eq 0 ] && return 0 ;;
    logs)
      [ "$#" -eq 0 ] && return 0
      if [ "$#" -eq 1 ] && [ "$1" = -f ]; then BD_FOLLOW=1; return 0; fi ;;
    tool)
      if [ -n "$BD_NET" ] && [ -n "${1:-}" ]; then BD_ARGS=("$@"); return 0; fi ;;
  esac
  bd_err "$BD_USAGE"
  return 1
}

# docker 데몬 · compose v2 · Linux Engine(rootful) 확인 (모든 명령)
bd_check_docker() {
  local info
  if ! info=$(docker info --format "$BD_INFO_FMT" 2>/dev/null); then
    bd_err "docker에 붙지 못했습니다(데몬이 꺼졌거나 이 계정이 docker 그룹에 없음). sudo usermod -aG docker \$USER 뒤 다시 로그인"
    return 1
  fi
  if ! docker compose version >/dev/null 2>&1; then
    bd_err "docker compose(v2)가 없습니다. docker-compose-v2 또는 docker-compose-plugin 설치"
    return 1
  fi
  # info 모양: "<OperatingSystem> | <SecurityOptions JSON>"
  if [[ ${info%% | *} == *"Docker Desktop"* || ${info#* | } == *rootless* ]]; then
    bd_err "이 브리지 컨테이너는 Linux Docker Engine(rootful)에서만 됩니다. 호스트 방식(pane_env.sh)을 쓰세요"
    return 1
  fi
  return 0
}

# service=<이름> → 이름. 다른 꼴이면 1 (값은 비밀번호가 섞일 수 있어 찍지 않음)
bd_dsn_service() {
  [[ ${1:-} =~ ^service=([A-Za-z0-9_]+)$ ]] || return 1
  printf '%s\n' "${BASH_REMATCH[1]}"
}

# 서비스 파일에서 머리 줄이 정확히 [NAME]인 섹션(머리 줄 + 키 줄). 주석 · 빈 줄은 뺌. 없으면 1
#   libpq와 같이 줄 앞뒤 빈칸을 무시하고, 같은 이름이 또 있으면 처음 것만
bd_pg_section() {
  awk -v head="[$2]" '
    { t = $0; sub(/\r$/, "", t); gsub(/^[ \t]+|[ \t]+$/, "", t) }
    t == "" || t ~ /^#/ { next }
    t ~ /^\[/ { if (insec) exit; insec = (t == head); if (insec) { found = 1; print t }; next }
    insec { print t }
    END { exit !found }
  ' "$1"
}

# bd_pg_section 결과에서 KEY의 값. 없으면 1
bd_section_value() {
  printf '%s\n' "$1" | awk -v k="$2" '
    index($0, "=") == 0 { next }
    { key = substr($0, 1, index($0, "=") - 1); gsub(/^[ \t]+|[ \t]+$/, "", key) }
    key == k { v = substr($0, index($0, "=") + 1); gsub(/^[ \t]+|[ \t]+$/, "", v); print v; found = 1; exit }
    END { exit !found }
  '
}

# .pgpass에서 포트 칸(둘째 칸, \: 이스케이프를 따름)이 PORT와 같은 줄. 주석 줄 · * 포트 줄은 뺌
bd_pgpass_for_port() {
  awk -v want="$2" '
    /^#/ { next }
    {
      s = $0; n = length(s); f = 1; port = ""
      for (i = 1; i <= n; i++) {
        c = substr(s, i, 1)
        if (c == "\\") { if (f == 2) port = port substr(s, i + 1, 1); i++; continue }
        if (c == ":") { f++; if (f > 2) break; continue }
        if (f == 2) port = port c
      }
      if (f > 2 && port == want) print
    }
  ' "$1"
}

# up · tool 전 검사. 전역 BD_PGSERVICE_SRC · BD_PGPASS_SRC · BD_SERVICE · BD_SERVICE_TEST를 정하고
# ~/iponic_logs/comm과 ~/.ros(비상정지 상태 파일, TT-185)를 내 계정으로 만든다(docker가 root로 만들지 않게)
bd_preflight() {
  local f
  BD_PGSERVICE_SRC=${PGSERVICEFILE:-$HOME/.pg_service.conf}
  BD_PGPASS_SRC=${PGPASSFILE:-$HOME/.pgpass}
  for f in "$BD_PGSERVICE_SRC" "$BD_PGPASS_SRC"; do
    if [ ! -r "$f" ]; then
      bd_err "접속 설정 파일이 없습니다($(bd_show_path "$f")). 처음 한 번 bash tools/db/setup_db_secrets.sh를 돌리세요"
      return 1
    fi
  done
  if [ -z "${IPONIC_DB_DSN:-}" ]; then
    bd_err "IPONIC_DB_DSN이 없습니다. export IPONIC_DB_DSN=service=ifp_test를 ~/.bashrc에 넣고 새 터미널을 여세요"
    return 1
  fi
  if ! BD_SERVICE=$(bd_dsn_service "$IPONIC_DB_DSN"); then
    bd_err "IPONIC_DB_DSN 값이 맞지 않습니다(값은 보이지 않음). IPONIC_DB_DSN(또는 _TEST)은 service=이름 꼴만 받습니다"
    return 1
  fi
  BD_SERVICE_TEST=
  if [ -n "${IPONIC_DB_DSN_TEST:-}" ] && ! BD_SERVICE_TEST=$(bd_dsn_service "$IPONIC_DB_DSN_TEST"); then
    bd_err "IPONIC_DB_DSN_TEST 값이 맞지 않습니다(값은 보이지 않음). IPONIC_DB_DSN(또는 _TEST)은 service=이름 꼴만 받습니다"
    return 1
  fi
  if [ "${BD_NET:-}" = local ] && [ -z "${IPONIC_MY_DOMAIN:-}" ]; then
    bd_err "IPONIC_MY_DOMAIN이 없습니다. 개인 도메인 번호(6 아님, 팀 안에서 겹치지 않게, 예 41 ~ 49)를 export하세요"
    return 1
  fi
  if ! mkdir -p "$HOME/iponic_logs/comm"; then
    bd_err "~/iponic_logs/comm을 만들지 못했습니다"
    return 1
  fi
  if ! mkdir -p "$HOME/.ros"; then
    bd_err "~/.ros를 만들지 못했습니다"
    return 1
  fi
  return 0
}

# 접속 폴더 이름의 앞부분 ${XDG_RUNTIME_DIR:-/tmp}/iponic-bridge-<uid>.
# 바탕 폴더는 링크를 푼 실제 경로로 쓴다(끝 / 도 떨어짐). docker가 마운트 원본을 실제 경로로 보여도
# 넘긴 IPONIC_PG_DIR · 쓰는 중 비교 · 지우기가 모두 같은 글자가 되게
bd_pg_prefix() {
  local base=${XDG_RUNTIME_DIR:-/tmp} real
  real=$(readlink -f -- "$base" 2>/dev/null) && [ -n "$real" ] && base=$real
  printf '%s/iponic-bridge-%s.\n' "${base%/}" "$(id -u)"
}

# 이 스크립트가 만든 접속 폴더인가: 무늬 · 링크 아님 · 폴더 · 주인 나 · 700
bd_pg_dir_ok() {
  local p=${1:-} prefix
  prefix=$(bd_pg_prefix)
  case $p in "$prefix"*) ;; *) return 1 ;; esac
  [[ ${p#"$prefix"} =~ ^[A-Za-z0-9]+$ ]] || return 1
  [ -L "$p" ] && return 1
  [ -d "$p" ] || return 1
  [ "$(stat -c '%u %a' -- "$p" 2>/dev/null)" = "$(id -u) 700" ]
}

bd_remove_pg_dir() {
  bd_pg_dir_ok "${1:-}" || return 1
  rm -rf -- "$1"
}

# 접속 폴더 D에 두 파일을 쓴다: SEC(와 SEC_TEST) 섹션, 서로 다른 포트(PORT · PORT_TEST)의 .pgpass 줄.
# .pgpass에 맞는 줄이 없으면 빈 파일로 둔다(붙지 못하면 entrypoint의 check_db가 알림).
# 쓰기가 하나라도 실패하거나 pg_service.conf가 비면 1
bd__write_pg_files() {
  local d=$1 sec=$2 sec_test=$3 p
  { printf '%s\n' "$sec"; [ -z "$sec_test" ] || printf '\n%s\n' "$sec_test"; } > "$d/pg_service.conf" || return 1
  [ -s "$d/pg_service.conf" ] || return 1
  : > "$d/pgpass" || return 1
  for p in "$4" "$5"; do
    [ -n "$p" ] || continue
    bd_pgpass_for_port "$BD_PGPASS_SRC" "$p" >> "$d/pgpass" || return 1
  done
  chmod 600 "$d/pg_service.conf" "$d/pgpass"
}

# 호출마다 새 접속 폴더를 만들어 경로를 찍는다. 실패하면 만든 것을 지우고 1
# (주인 · 권한 확인에 걸린 폴더는 이 스크립트 것인지 모르므로 건드리지 않음)
bd_make_pg_dir() {
  local prefix d sec sec_test= port port_test=
  prefix=$(bd_pg_prefix)
  if ! d=$(mktemp -d "${prefix}XXXXXXXX" 2>/dev/null); then
    bd_err "접속 폴더를 만들지 못했습니다(${prefix%/*}에 쓸 수 없음)"
    return 1
  fi
  if ! bd_pg_dir_ok "$d"; then
    bd_err "접속 폴더의 주인 · 권한이 맞지 않아 멈춥니다: $d"
    return 1
  fi
  if ! sec=$(bd_pg_section "$BD_PGSERVICE_SRC" "$BD_SERVICE"); then
    bd_err "$(bd_show_path "$BD_PGSERVICE_SRC")에 [$BD_SERVICE] 섹션이 없습니다"
    bd_remove_pg_dir "$d"; return 1
  fi
  if [ -n "${BD_SERVICE_TEST:-}" ] && [ "$BD_SERVICE_TEST" != "$BD_SERVICE" ]; then
    if ! sec_test=$(bd_pg_section "$BD_PGSERVICE_SRC" "$BD_SERVICE_TEST"); then
      bd_err "$(bd_show_path "$BD_PGSERVICE_SRC")에 [$BD_SERVICE_TEST] 섹션이 없습니다"
      bd_remove_pg_dir "$d"; return 1
    fi
  fi
  port=$(bd_section_value "$sec" port)
  [ -n "$sec_test" ] && port_test=$(bd_section_value "$sec_test" port)
  [ "$port_test" = "$port" ] && port_test=
  if ! bd__write_pg_files "$d" "$sec" "$sec_test" "$port" "$port_test"; then
    bd_err "접속 파일을 쓰지 못했습니다"
    bd_remove_pg_dir "$d"; return 1
  fi
  printf '%s\n' "$d"
}

# 떠 있는 브리지 컨테이너가 /run/pg에 붙인 폴더. 컨테이너가 없으면 빈 값
bd_running_pg_dir() {
  docker inspect -f "$BD_MOUNT_FMT" "$BD_CONTAINER" 2>/dev/null || true
}

# PATH를 /run/pg로 붙인 iponic-bridge 컨테이너(run 포함)가 돌고 있으면 0. 모를 때(docker 실패)도 0
bd_pg_dir_in_use() {
  local IFS=$' \t\n' ids out rc line
  local -a idv
  ids=$(docker ps -q --filter "label=com.docker.compose.project=$BD_PROJECT" 2>/dev/null) || return 0
  read -r -d '' -a idv <<< "$ids"
  [ "${#idv[@]}" -eq 0 ] && return 1
  out=$(docker inspect -f "$BD_MOUNT_FMT" "${idv[@]}" 2>/dev/null); rc=$?
  while IFS= read -r line; do
    [ "$line" = "$1" ] && return 0
  done <<< "$out"
  [ "$rc" -ne 0 ] && return 0
  return 1
}

# 쓰는 컨테이너가 없을 때만 지운다. 있으면 남기고 알린다
bd_release_pg_dir() {
  if bd_pg_dir_in_use "$1"; then
    bd_err "접속 폴더를 쓰는 컨테이너가 아직 있어 남겨 둡니다: $1. bridge_docker.sh down으로 끈 뒤 다시 지웁니다"
    return 1
  fi
  bd_remove_pg_dir "$1"
}

# 웹 포트 값 (up · tool 공통)
bd_check_port_value() {
  if [[ ${1:-} =~ ^[1-9][0-9]{0,4}$ ]] && [ "$1" -le 65535 ]; then return 0; fi
  bd_err "IPONIC_WEB_PORT는 1 ~ 65535의 숫자여야 합니다(지금 값: ${1:-})"
  return 1
}

# 웹 포트를 누가 듣고 있는가 (up만). ss가 실패하면 빈 포트로 보지 않음
bd_check_port_free() {
  local out
  if ! out=$(ss -ltnH "sport = :$1" 2>/dev/null); then
    bd_err "웹 포트를 확인하지 못했습니다(ss 실패). 멈춥니다"
    return 1
  fi
  if [ -n "$out" ]; then
    bd_err "웹 포트 $1이 이미 쓰이고 있습니다. 호스트 브리지(tmuxp)가 떠 있으면 tools/run/stop_1cha.sh <세션>으로, 컨테이너면 bridge_docker.sh down으로 먼저 끄세요"
    return 1
  fi
  return 0
}

bd_is_tty() { [ -t 0 ]; }

# up 뒤 선택: -d, (real만) --confirmed-real. 순서 무관, 각각 한 번. 틀리면 1(쓰는 법은 부른 쪽이 보임)
bd_parse_up_opts() {
  local a
  for a in "$@"; do
    case $a in
      -d) [ "$BD_DETACH" = 0 ] || return 1; BD_DETACH=1 ;;
      --confirmed-real) [ "$BD_NET" = real ] && [ "$BD_CONFIRMED_REAL" = 0 ] || return 1; BD_CONFIRMED_REAL=1 ;;
      *) return 1 ;;
    esac
  done
  return 0
}

# real up 전에 한 번 묻는다 (사용자 결정 12-17). y · Y만 진행.
# --confirmed-real(BD_CONFIRMED_REAL=1, bd_parse_args만 정함)이면 이미 운영 화면 확인 창 등에서
# 확인한 것으로 보고 묻지 않되 알림 줄은 남긴다(사용자 12-22)
bd_confirm_real() {
  local ans
  if [ "${BD_CONFIRMED_REAL:-0}" = 1 ]; then
    printf '실물 망(도메인 %s, 서버 %s)에 붙습니다.\n' "${FLEET_DOMAIN_ID:-6}" "${FLEET_DS:-net_ds.sh 기본 192.168.0.252}" >&2
    printf '%s\n' '(--confirmed-real 인자로 확인함)' >&2
    return 0
  fi
  if ! bd_is_tty; then
    bd_err "실물 망(real)에 붙을지는 터미널에서만 물을 수 있어 켜지 않습니다"
    return 1
  fi
  printf '실물 망(도메인 %s, 서버 %s)에 붙습니다.\n' "${FLEET_DOMAIN_ID:-6}" "${FLEET_DS:-net_ds.sh 기본 192.168.0.252}" >&2
  printf '%s ' '학원 망에서 켜면 진짜 브리지와 같은 이름의 서비스가 하나 더 생겨 주문 보고가 이 PC의 DB로 갈 수 있습니다. 계속할까요? [y/N]' >&2
  IFS= read -r ans || ans=
  case $ans in y|Y) return 0 ;; esac
  bd_err "취소했습니다"
  return 1
}

# local tool setup_db 전에 DB 이름을 입력받는다 (사용자 결정 12-17 (나)).
# 이번 호출의 복사본 PG_DIR/pg_service.conf에서 읽는다(컨테이너의 setup_db도 같은 복사본을 읽음)
bd_confirm_setup_db() {
  local sec db= port= ans
  if sec=$(bd_pg_section "$1/pg_service.conf" "$2"); then
    db=$(bd_section_value "$sec" dbname)
    port=$(bd_section_value "$sec" port)
  fi
  if [ -z "$db" ] || [ -z "$port" ]; then
    bd_err "$(bd_show_path "$BD_PGSERVICE_SRC")의 [$2] 섹션에서 DB 이름을 찾지 못해 멈춥니다"
    return 1
  fi
  if ! bd_is_tty; then
    bd_err "setup_db는 터미널에서만 물을 수 있어 진행하지 않습니다"
    return 1
  fi
  printf '접속 설정: %s [%s]\n' "$BD_PGSERVICE_SRC" "$2" >&2
  printf 'DB %s(포트 %s)를 지우고 새로 만듭니다. 주문 · 재고 기록이 모두 사라집니다.\n' "$db" "$port" >&2
  printf '%s ' '주문·운영 관제 PC라면 여기서 멈추세요. 계속하려면 DB 이름을 입력하세요:' >&2
  IFS= read -r ans || ans=
  [ "$ans" = "$db" ] && return 0
  bd_err "취소했습니다"
  return 1
}

# 짧은 커밋 해시. 이미지 입력 경로에 바뀜 · 새 파일이 있으면 +dirty. git이 아니면 unknown
bd_git_rev() {
  local rev
  if ! rev=$(git -C "$1" rev-parse --short HEAD 2>/dev/null); then
    printf 'unknown\n'; return 0
  fi
  if [ -n "$(git --no-optional-locks -C "$1" status --porcelain -- "${BD_IMAGE_PATHS[@]}" 2>/dev/null)" ]; then
    rev="$rev+dirty"
  fi
  printf '%s\n' "$rev"
}

# 신호를 받았을 때(bd_wait_child). INT는 같은 프로세스 그룹의 compose가 터미널에서 이미 받으므로
# 넘기지 않고(두 번 받으면 compose가 강제 종료함) 기다리기만 한다. TERM · HUP은 TERM을 한 번 넘긴다.
# 최대 30초(끄기 유예 15초 + 여유) 뒤에도 살아 있으면 KILL. 접속 폴더를 정리하고 128+신호 번호로 끝냄
bd__on_signal() {
  # 신호가 "IFS= read" 중에 오면 그 IFS(빈 값)가 여기까지 이어지므로 되돌린다
  local IFS=$' \t\n' sig=$1 code i
  case $sig in INT) code=130 ;; HUP) code=129 ;; *) code=143 ;; esac
  trap '' INT TERM HUP
  if [ -n "${BD_CHILD:-}" ]; then
    [ "$sig" != INT ] && kill -TERM "$BD_CHILD" 2>/dev/null
    for ((i = 0; i < 300; i++)); do
      kill -0 "$BD_CHILD" 2>/dev/null || break
      sleep 0.1
    done
    if kill -0 "$BD_CHILD" 2>/dev/null; then
      kill -KILL "$BD_CHILD" 2>/dev/null
      bd_err "docker compose가 $sig 뒤 30초 안에 끝나지 않아 KILL했습니다. 컨테이너가 남았을 수 있으니 bridge_docker.sh down으로 끄세요"
    fi
    wait "$BD_CHILD" 2>/dev/null
  fi
  [ -n "${BD_PG_DIR:-}" ] && bd_release_pg_dir "$BD_PG_DIR"
  exit "$code"
}

# 끄기 신호를 bd__on_signal로 받는다. 접속 폴더를 만든 뒤부터 건다(확인 질문 중 Ctrl+C에도 폴더를 지우게)
bd__trap_signals() {
  trap 'bd__on_signal INT' INT
  trap 'bd__on_signal TERM' TERM
  trap 'bd__on_signal HUP' HUP
}

# CMD를 자식으로 띄우고 기다려 그 종료 코드를 돌려준다(계획 P-18).
# 비대화형 bash의 "cmd &" 자식은 SIGINT를 무시한 채 시작해 터미널 Ctrl+C가 compose에 닿지 않으므로,
# 하위 셸에서 신호 처리를 기본으로 되돌린 뒤 exec한다. trap은 띄우기 전에 건다(그 사이 신호도 정리하게).
# 같은 까닭으로 표준 입력도 /dev/null로 바뀌므로 <&0으로 부른 쪽의 것을 그대로 넘긴다(터미널 · tool 입력)
bd_wait_child() {
  local rc
  BD_CHILD=
  bd__trap_signals
  ( trap - INT QUIT TERM; exec "$@" ) <&0 &
  BD_CHILD=$!
  wait "$BD_CHILD"; rc=$?
  trap - INT TERM HUP
  BD_CHILD=
  return "$rc"
}

# docker compose -p iponic-bridge -f <뿌리>/docker/bridge/compose.yaml (BD_COMPOSE는 bd_main이 정함)
bd_compose() { "${BD_COMPOSE[@]}" "$@"; }

bd_main() {
  set -uo pipefail
  local rc old= port
  BD_PG_DIR= BD_CHILD=
  bd_parse_args "$@" || return 1
  BD_ROOT=$(bd_root) || return 1
  BD_COMPOSE=(docker compose -p "$BD_PROJECT" -f "$BD_ROOT/docker/bridge/compose.yaml")
  bd_check_docker || return 1
  IPONIC_UID=$(id -u)
  IPONIC_GID=$(id -g)
  export IPONIC_UID IPONIC_GID

  case $BD_CMD in
    down)
      export IPONIC_PG_DIR=/nonexistent
      old=$(bd_running_pg_dir)
      bd_compose down --remove-orphans; rc=$?
      if [ "$rc" -eq 0 ] && [ -n "$old" ]; then bd_release_pg_dir "$old"; fi
      return "$rc" ;;
    logs)
      export IPONIC_PG_DIR=/nonexistent
      if [ "$BD_FOLLOW" = 1 ]; then exec "${BD_COMPOSE[@]}" logs -f; fi
      exec "${BD_COMPOSE[@]}" logs ;;
  esac

  # ---- up · tool ----
  bd_preflight || return 1
  port=${IPONIC_WEB_PORT:-8000}
  bd_check_port_value "$port" || return 1
  if [ "$BD_CMD" = up ]; then
    bd_check_port_free "$port" || return 1
    if [ "$BD_NET" = real ]; then bd_confirm_real || return 1; fi
  fi
  BD_PG_DIR=$(bd_make_pg_dir) || { BD_PG_DIR=; return 1; }
  bd__trap_signals
  if [ "$BD_CMD" = tool ] && [ "$BD_NET" = local ] && [ "${BD_ARGS[0]}" = setup_db ]; then
    if ! bd_confirm_setup_db "$BD_PG_DIR" "$BD_SERVICE"; then
      bd_remove_pg_dir "$BD_PG_DIR"   # 컨테이너를 띄우기 전이라 바로 지움
      return 1
    fi
  fi

  IPONIC_PG_DIR=$BD_PG_DIR
  IPONIC_NET=$BD_NET
  IPONIC_GIT_REV=$(bd_git_rev "$BD_ROOT")
  IPONIC_WEB_PORT=$port
  if [ "$BD_NET" = real ]; then
    IPONIC_FLEET_DS=${FLEET_DS:-}
    IPONIC_FLEET_DOMAIN_ID=${FLEET_DOMAIN_ID:-}
  else
    IPONIC_FLEET_DS=
    IPONIC_FLEET_DOMAIN_ID=
  fi
  export IPONIC_PG_DIR IPONIC_NET IPONIC_GIT_REV IPONIC_WEB_PORT IPONIC_FLEET_DS IPONIC_FLEET_DOMAIN_ID

  if [ "$BD_CMD" = up ]; then
    if [ "$BD_DETACH" = 1 ]; then
      old=$(bd_running_pg_dir)
      bd_wait_child "${BD_COMPOSE[@]}" up --build -d; rc=$?
    else
      bd_wait_child "${BD_COMPOSE[@]}" up --build; rc=$?
    fi
  else
    bd_wait_child "${BD_COMPOSE[@]}" run --rm --build bridge tool "${BD_ARGS[@]}"; rc=$?
  fi

  # 뒷정리: 실패 · 포그라운드 up · tool이면 이번 폴더, up -d가 성공했으면 앞 컨테이너가 쓰던 폴더
  if [ "$rc" -ne 0 ] || [ "$BD_CMD" = tool ] || [ "$BD_DETACH" = 0 ]; then
    bd_release_pg_dir "$BD_PG_DIR"
  elif [ -n "$old" ] && [ "$old" != "$BD_PG_DIR" ]; then
    bd_release_pg_dir "$old"
  fi
  return "$rc"
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then bd_main "$@"; fi
