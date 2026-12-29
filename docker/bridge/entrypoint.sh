#!/bin/bash
# 브리지 컨테이너의 시작 스크립트 (이미지 ENTRYPOINT).
#   (인자 없음)                 망 · 모드 · DSN 검사 → source → check_db → 비상정지 + 브리지
#                               (estop_node와 service_bridge.main을 함께 띄우고, 하나가 끝나면 다른 하나도 끔)
#   tool <이름> [인자…]         같은 검사 → source → 정해진 시험 도구(service_bridge.tools.<이름>)
# 검사에 걸리면 종료 코드 1, 알림은 표준 오류에 "entrypoint: " 머리를 붙인다.
# 설계: docs/superpowers/specs/2026-12-17-bridge-docker-design.md 4.5
#
# local/real 검사와 source 순서는 tools/run/pane_env.sh 12 ~ 46줄(ROS → install → 가상환경 →
# net_ds.sh)을 옮긴 것이다. pane_env.sh나 tools/net/net_ds.sh 사용법이 바뀌면 이 파일도 함께 본다.
#
# source 구간에서는 set -u를 쓰지 않는다(ROS setup.bash가 멈춤). 시험은 이 파일을 source해
# 함수를 하나씩 부른다(docker/bridge/test_bridge_docker.sh의 ep_call). 그래서 맨 끝에서만 ep_main을 부른다.

EP_TOOLS="check_db prepare_test_orders setup_db order ws_watch abort_trip submit_trip switch_roundtrip"
EP_URL_TOOLS="order ws_watch switch_roundtrip"
EP_COMM_DIR=/run/iponic_logs/comm

ep_err() { printf 'entrypoint: %s\n' "$*" >&2; }

# 단어 목록($2) 안에 $1과 똑같은 낱말이 있으면 0
ep_in_list() {
  local w
  for w in $2; do [ "$w" = "$1" ] && return 0; done
  return 1
}

# 도메인 값 → 정수(표준 출력). 숫자만 · 앞 0을 뗀 뒤 3자리 이하 · 0 ~ 101이 아니면 1
ep_parse_domain() {
  local v=$1
  [[ $v =~ ^[0-9]+$ ]] || return 1
  [[ $v =~ ^0*([0-9]*)$ ]] && v=${BASH_REMATCH[1]}
  [ -z "$v" ] && v=0
  [ "${#v}" -ge 4 ] && return 1
  v=$((10#$v))
  [ "$v" -le 101 ] || return 1
  printf '%s\n' "$v"
}

# IPONIC_NET · IPONIC_MY_DOMAIN · IPONIC_FLEET_DOMAIN_ID 검사. 전역 EP_DOMAIN을 정한다
#   local: 정수(6 아님) · real: 정수 또는 빈 값(net_ds.sh 기본 6)
ep_check_net() {
  local d
  EP_DOMAIN=
  case "${IPONIC_NET:-}" in
    local)
      if ! d=$(ep_parse_domain "${IPONIC_MY_DOMAIN:-}") || [ "$d" = 6 ]; then
        ep_err "IPONIC_MY_DOMAIN은 0 ~ 101의 정수이고 6이 아니어야 합니다(지금 값: ${IPONIC_MY_DOMAIN:-})"
        return 1
      fi
      EP_DOMAIN=$d ;;
    real)
      if [ -n "${IPONIC_FLEET_DOMAIN_ID:-}" ]; then
        if ! d=$(ep_parse_domain "$IPONIC_FLEET_DOMAIN_ID"); then
          ep_err "FLEET_DOMAIN_ID는 0 ~ 101의 정수여야 합니다(지금 값: $IPONIC_FLEET_DOMAIN_ID)"
          return 1
        fi
        EP_DOMAIN=$d
      fi ;;
    *)
      ep_err "IPONIC_NET은 local · real 중 하나여야 합니다"
      return 1 ;;
  esac
  return 0
}

ep_check_mode() {
  case "${IPONIC_MODE:-}" in
    NORMAL) ;;
    TEST)
      # 시험 DSN 없이 TEST로 켜면 브리지가 운영 DB를 열고 모드만 TEST로 적는다(core/db.py DbHolder.start)
      if [ -z "${IPONIC_DB_DSN_TEST:-}" ]; then
        ep_err "IPONIC_MODE=TEST는 IPONIC_DB_DSN_TEST(시험 DB)가 있어야 합니다. 없으면 운영 DB를 시험 모드로 엽니다"
        return 1
      fi ;;
    *)
      ep_err "IPONIC_MODE는 NORMAL · TEST 중 하나여야 합니다"
      return 1 ;;
  esac
  return 0
}

# DSN 모양 검사: service=<영문 · 숫자 · _> 한 항목만. 값은 비밀번호가 섞일 수 있어 찍지 않는다
ep_check_dsn() {
  local name val
  if [ -z "${IPONIC_DB_DSN:-}" ]; then
    ep_err "IPONIC_DB_DSN이 비었습니다. IPONIC_DB_DSN(또는 _TEST)은 service=이름 꼴만 받습니다"
    return 1
  fi
  for name in IPONIC_DB_DSN IPONIC_DB_DSN_TEST; do
    val=${!name:-}
    [ "$name" = IPONIC_DB_DSN_TEST ] && [ -z "$val" ] && continue
    if ! [[ $val =~ ^service=[A-Za-z0-9_]+$ ]]; then
      ep_err "$name 값이 맞지 않습니다(값은 보이지 않음). IPONIC_DB_DSN(또는 _TEST)은 service=이름 꼴만 받습니다"
      return 1
    fi
  done
  return 0
}

# 인자 검사: 없음(브리지) 또는 tool <목록 안 이름> [인자…]. real의 setup_db는 거절
ep_check_args() {
  [ "$#" -eq 0 ] && return 0
  if [ "$1" != tool ]; then
    ep_err "인자는 없음(브리지) 또는 tool <이름> [인자…]만 받습니다"
    ep_err "받는 도구: $EP_TOOLS"
    return 1
  fi
  local name=${2:-}
  if [ -z "$name" ] || ! ep_in_list "$name" "$EP_TOOLS"; then
    ep_err "도구 '$name'은(는) 받지 않습니다"
    ep_err "받는 도구: $EP_TOOLS"
    return 1
  fi
  if [ "$name" = setup_db ] && [ "${IPONIC_NET:-}" = real ]; then
    ep_err "실물 망(real)에서는 setup_db를 받지 않습니다(운영 DB ifp_test가 _test 검사를 통과함)"
    return 1
  fi
  return 0
}

# net_ds.sh 앞에 붙일 "이름=값" 줄 (설계 4.5 3단계. real은 값이 있는 것만)
ep_net_assign() {
  if [ "${IPONIC_NET:-}" = local ]; then
    printf 'FLEET_DOMAIN_ID=%s\nFLEET_LOCAL=1\n' "$EP_DOMAIN"
  else
    [ -n "${IPONIC_FLEET_DS:-}" ] && printf 'FLEET_DS=%s\n' "$IPONIC_FLEET_DS"
    [ -n "${EP_DOMAIN:-}" ] && printf 'FLEET_DOMAIN_ID=%s\n' "$EP_DOMAIN"
  fi
  return 0
}

# ep_net_assign의 값만 두고(밖에서 들어온 FLEET_* · SUPER는 지움) net_ds.sh를 source. 종료 코드는 net_ds.sh의 것
ep_source_net() {
  local line
  unset FLEET_DS FLEET_DOMAIN_ID FLEET_LOCAL SUPER
  while IFS= read -r line; do
    [ -n "$line" ] && export "$line"
  done < <(ep_net_assign)
  # shellcheck disable=SC1090
  source "$1"
}

# contract.yaml의 version 값(따옴표 · 뒤 주석을 뗌). 없으면 ?
ep_contract_version() {
  local v
  v=$(sed -n 's/^version:[[:space:]]*//p' "$1" 2>/dev/null | head -n 1)
  v=${v%%#*}
  v=${v//\"/}
  v=${v//\'/}
  v=${v//[[:space:]]/}
  printf '%s\n' "${v:-?}"
}

# 알림 줄 한 줄 (pane_env.sh 모양에 칸을 더함, 설계 4.5 4단계)
ep_banner() {
  local where test_db=없음
  [ -n "${IPONIC_DB_DSN_TEST:-}" ] && test_db=있음
  if [ "${IPONIC_NET:-}" = real ]; then where="[bridge · real] 실물 망 도메인"
  else where="[bridge · local] 도메인"; fi
  printf "%s %s, 서버 '%s', 모드 %s, 시험 DB %s, contract %s, 커밋 %s\n" \
    "$where" "${ROS_DOMAIN_ID:-}" "${ROS_DISCOVERY_SERVER:-없음}" "${IPONIC_MODE:-}" "$test_db" \
    "$(ep_contract_version "$1")" "${IPONIC_GIT_REV:-unknown}"
}

# 도구가 붙을 웹 주소. 0.0.0.0 · 빈 값이면 127.0.0.1
ep_web_url() {
  local host=${IPONIC_WEB_HOST:-}
  if [ -z "$host" ] || [ "$host" = 0.0.0.0 ]; then host=127.0.0.1; fi
  printf 'http://%s:%s\n' "$host" "${IPONIC_WEB_PORT:-8000}"
}

# 자식들(PID 여럿)에게 SIG를 함께 보냄 → 공통으로 최대 10초 → 살아 있는 것만 KILL → 모두 기다림
ep__stop_pids() {
  local sig=$1 i p alive; shift
  [ "$#" -eq 0 ] && return 0
  kill -s "$sig" "$@" 2>/dev/null
  for ((i = 0; i < 100; i++)); do
    alive=0
    for p in "$@"; do kill -0 "$p" 2>/dev/null && alive=1; done
    [ "$alive" = 0 ] && break
    sleep 0.1
  done
  for p in "$@"; do
    if kill -0 "$p" 2>/dev/null; then
      ep_err "자식(PID $p)이 $sig 뒤 10초 안에 끝나지 않아 KILL합니다"
      kill -KILL "$p" 2>/dev/null
    fi
  done
  wait "$@" 2>/dev/null
  return 0
}

# 신호를 받았을 때(ep_wait_child · ep_wait_pair): EP_CHILD(빈칸으로 나눈 PID들)와 띄운 작업 모두에게 같은 신호 →
# 공통 10초 → 살아 있으면 KILL → 130 · 143
ep__forward() {
  local sig=$1 code=143 p pids=()
  [ "$sig" = INT ] && code=130
  trap '' INT TERM
  # fork와 EP_CHILD 대입 사이에 신호가 오면 EP_CHILD에 빠진 자식이 있으므로 jobs -p를 더한다.
  # 같은 PID에 두 번 보내지 않는다(두 번째 INT는 강제 종료로 받는 자식이 있음)
  # shellcheck disable=SC2086,SC2046
  for p in $EP_CHILD $(jobs -p); do
    [[ " ${pids[*]} " == *" $p "* ]] || pids+=("$p")
  done
  ep__stop_pids "$sig" "${pids[@]}"
  exit "$code"
}

# CMD를 자식으로 띄우고 기다림. 끄기 신호는 자식에게 넘긴다.
# 비대화형 bash에서 "cmd &"로 띄운 자식은 SIGINT를 무시한 채 시작하므로, 하위 셸에서 기본 처리로
# 되돌린 뒤 exec한다(bash 5.2 확인, 계획 P-18). bash는 trap이 걸려 있어야 wait 중에 곧바로 깨어난다.
ep_wait_child() {
  local rc
  ( trap - INT QUIT TERM; exec "$@" ) &
  EP_CHILD=$!
  trap 'ep__forward INT' INT
  trap 'ep__forward TERM' TERM
  wait "$EP_CHILD"; rc=$?
  trap - INT TERM
  return "$rc"
}

# 비상정지 + 브리지: ep_wait_pair <비상정지 명령…> -- <브리지 명령…>
# 두 자식을 띄워 먼저 끝난 쪽의 코드로 돌아온다. 남은 자식은 TERM → 10초 → KILL.
# 끄기 신호(INT · TERM)는 두 자식에 함께 넘기고 공통 10초 뒤 남은 것만 KILL, 130 · 143으로 끝낸다.
# 자식은 ep_wait_child처럼 하위 셸에서 신호 처리를 되돌린 뒤 exec한다. wait -n -p는 bash 5.1 이상.
ep_wait_pair() {
  local est=() estop bridge first='' rc
  while [ "$#" -gt 0 ] && [ "$1" != -- ]; do est+=("$1"); shift; done
  [ "$#" -gt 0 ] && shift
  EP_CHILD=
  trap 'ep__forward INT' INT
  trap 'ep__forward TERM' TERM
  ( trap - INT QUIT TERM; exec "${est[@]}" ) &
  estop=$!
  EP_CHILD=$estop
  ( trap - INT QUIT TERM; exec "$@" ) &
  bridge=$!
  EP_CHILD="$estop $bridge"
  # 여기(fork와 wait -n 사이)에는 바깥 명령을 두지 않는다. bash는 바깥 명령을 기다릴 때 이미 끝난
  # 백그라운드 작업을 작업 목록에서 지울 수 있어, 먼저 끝난 자식(예: 바로 죽은 비상정지)을 wait -n이 놓친다
  wait -n -p first "$estop" "$bridge"; rc=$?
  # 남은 자식은 이미 TERM을 받고 10초 안에 끝나므로, 그동안 오는 끄기 신호는 무시한다
  trap '' INT TERM
  if [ "$first" = "$estop" ]; then
    ep_err "비상정지가 끝나 브리지도 끕니다(코드 $rc)"
    ep__stop_pids TERM "$bridge"
  else
    ep__stop_pids TERM "$estop"
  fi
  trap - INT TERM
  return "$rc"
}

# 비상정지 HTTP 포트(IPONIC_ESTOP_PORT, 빈 값 = 8100). 1 ~ 65535 정수가 아니면 1. 전역 EP_ESTOP_PORT를 정한다
ep_check_estop_port() {
  local v=${IPONIC_ESTOP_PORT:-8100}
  EP_ESTOP_PORT=
  if ! [[ $v =~ ^[0-9]{1,5}$ ]] || [ "$((10#$v))" -lt 1 ] || [ "$((10#$v))" -gt 65535 ]; then
    ep_err "IPONIC_ESTOP_PORT는 1 ~ 65535의 정수여야 합니다(지금 값: $v)"
    return 1
  fi
  EP_ESTOP_PORT=$((10#$v))
  return 0
}

# 브리지에 더할 estop_url 인자(표준 출력, "-p"와 "estop_url:=값" 두 줄). IPONIC_ESTOP_URL이 비었거나
# IPONIC_BRIDGE_ARGS에 estop_url:=이 있으면(사용자 값이 이김) 아무것도 찍지 않는다. 모양이 틀리면 1
ep_estop_url_args() {
  local url=${IPONIC_ESTOP_URL:-}
  [ -z "$url" ] && return 0
  [[ ${IPONIC_BRIDGE_ARGS:-} == *estop_url:=* ]] && return 0
  if ! [[ $url =~ ^https?://[^[:space:]]+$ ]]; then
    ep_err "IPONIC_ESTOP_URL은 http:// 또는 https://로 시작하고 빈칸이 없어야 합니다"
    return 1
  fi
  printf -- '-p\nestop_url:=%s\n' "$url"
}

# 브리지: check_db(TEST면 시험 DB도) → 포트 · 주소 검사 → 비상정지 + service_bridge.main (TT-185)
ep_run_bridge() {
  local repo=${IPONIC_REPO:-/opt/iponic} extra=() url=() out
  ep_wait_child python -m service_bridge.tools.check_db --wait 15 || exit $?
  if [ "${IPONIC_MODE:-}" = TEST ]; then
    ep_wait_child env "IPONIC_DB_DSN=${IPONIC_DB_DSN_TEST:-}" python -m service_bridge.tools.check_db --wait 15 || exit $?
  fi
  ep_check_estop_port || exit 1
  out=$(ep_estop_url_args) || exit 1
  [ -n "$out" ] && mapfile -t url <<< "$out"
  # IPONIC_BRIDGE_ARGS는 빈칸으로만 나눈다(글롭 없음). 빈칸이 든 값은 넘기지 못한다(설계 4.5 5단계)
  if [ -n "${IPONIC_BRIDGE_ARGS:-}" ]; then
    set -f
    read -r -d '' -a extra <<< "$IPONIC_BRIDGE_ARGS"
    set +f
  fi
  # 비상정지는 ros2 run을 거치지 않고 실행 파일을 바로 띄운다(ros2 run은 TERM을 노드에 넘기지 않음)
  ep_wait_pair "$repo/install/estop/lib/estop/estop_node" --ros-args -p http_host:=0.0.0.0 \
      -p "http_port:=$EP_ESTOP_PORT" -p state_file:=/run/iponic_ros/estop_state.json \
    -- python -m service_bridge.main --ros-args -p "mode:=${IPONIC_MODE:-}" -p "comm_log_dir:=$EP_COMM_DIR" \
      "${url[@]}" "${extra[@]}"
  exit $?
}

# 도구: order · ws_watch · switch_roundtrip은 맨 앞에 --url(사용자 --url이 뒤에서 이김),
#       abort_trip은 IPONIC_WEB_URL을 넣는다
ep_run_tool() {
  local name=${1:-}
  ep_check_args tool "$@" || exit 1
  shift
  if ep_in_list "$name" "$EP_URL_TOOLS"; then
    exec python -m "service_bridge.tools.$name" --url "$(ep_web_url)" "$@"
  fi
  if [ "$name" = abort_trip ]; then
    IPONIC_WEB_URL=$(ep_web_url)
    export IPONIC_WEB_URL
  fi
  exec python -m "service_bridge.tools.$name" "$@"
}

ep_main() {
  local repo=${IPONIC_REPO:-/opt/iponic}
  mkdir -p "${HOME:-/tmp/home}" || exit 1
  ep_check_net || exit 1
  ep_check_mode || exit 1
  ep_check_dsn || exit 1
  ep_check_args "$@" || exit 1

  # ---- ROS → install → 가상환경 → net_ds.sh (pane_env.sh 28 ~ 44줄과 같은 순서) ----
  # shellcheck disable=SC1091
  source /opt/ros/jazzy/setup.bash || exit 1
  # shellcheck disable=SC1091
  source "$repo/install/setup.bash" || exit 1
  # shellcheck disable=SC1091
  source /opt/venv/bin/activate || exit 1
  ep_source_net "$repo/tools/net/net_ds.sh" || exit 1

  ep_banner "$repo/install/fleet_interfaces/share/fleet_interfaces/contract.yaml"

  if [ "$#" -eq 0 ]; then
    ep_run_bridge
  else
    shift
    ep_run_tool "$@"
  fi
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then ep_main "$@"; fi
