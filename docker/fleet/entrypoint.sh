#!/bin/bash
# 주행 관제 · central 컨테이너의 시작 스크립트 (이미지 ENTRYPOINT).
#   fleet     망 검사 → source → ros2 launch iponic_bringup estop_it.launch.py (가짜 Pode · 가짜 팔 · fleet,
#             실물 Pode마다 PC 도킹 노드 · 영상 받기. 비상정지는 브리지 컨테이너가 띄움: with_estop:=false).
#             IPONIC_RL이 mock · real이면 RL 설정 파일을 만들어 넘김
#             (운영 화면 설계 docs/superpowers/specs/2026-12-25-ops-rl-and-map-design.md 4-1)
#   central   망 검사 → source → ros2 run central central
#   check     망 검사 → source → 노드 목록 · 서비스 목록(운영 화면이 읽음, tools/run/fleet_launcher_sys.py Probe.network와 같은 글)
# 검사에 걸리면 종료 코드 1, 알림은 표준 오류에 "entrypoint: " 머리를 붙인다.
# 설계: docs/superpowers/specs/2026-12-23-fleet-container-ops-design.md 5-2
#
# local/real 검사와 source 순서는 docker/bridge/entrypoint.sh와 같다(복사본. 한쪽을 고치면 다른 쪽도 본다).
# source 구간에서는 set -u를 쓰지 않는다(ROS setup.bash가 멈춤). 시험은 이 파일을 source해
# 함수를 하나씩 부르므로 맨 끝에서만 ep_main을 부른다.

EP_MODES="fleet central check"
EP_PODES="pode1 pode2 pode3"   # estop_it.launch.py robots 기본값과 같음
EP_SPLIT="---SERVICES---"   # tools/run/fleet_launcher_sys.py SPLIT과 같은 글
EP_SPIN_TIME=4              # 같은 파일 SPIN_TIME_S
EP_RL_PARAMS=/tmp/fleet_params_rl.yaml   # 고래밥(RL) 운영 설정(켤 때마다 다시 만듦). /tmp/home은 bind mount 때문에 root 소유라 쓸 수 없음
EP_PARAMS_REL=pc/fleet_core/fleet_core/data/fleet_params.yaml   # 관제 기본 설정(params_file 없을 때 관제가 읽는 파일)

ep_err() { printf 'entrypoint: %s\n' "$*" >&2; }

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

# 첫 인자 검사: fleet · central · check 중 하나
ep_check_args() {
  local w
  for w in $EP_MODES; do [ "${1:-}" = "$w" ] && return 0; done
  ep_err "첫 인자는 fleet · central · check 중 하나여야 합니다(지금 값: ${1:-})"
  return 1
}

# net_ds.sh 앞에 붙일 "이름=값" 줄. check는 real에서 SUPER=1(디스커버리 서버 아래 모든 노드를 봄)
ep_net_assign() {
  if [ "${IPONIC_NET:-}" = local ]; then
    printf 'FLEET_DOMAIN_ID=%s\nFLEET_LOCAL=1\n' "$EP_DOMAIN"
  else
    [ -n "${IPONIC_FLEET_DS:-}" ] && printf 'FLEET_DS=%s\n' "$IPONIC_FLEET_DS"
    [ -n "${EP_DOMAIN:-}" ] && printf 'FLEET_DOMAIN_ID=%s\n' "$EP_DOMAIN"
    [ "${EP_MODE:-}" = check ] && printf 'SUPER=1\n'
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

# 알림 줄 한 줄
ep_banner() {
  printf "주행 관제 컨테이너: %s, 도메인 %s, 서버 '%s', 커밋 %s\n" \
    "$1" "${ROS_DOMAIN_ID:-}" "${ROS_DISCOVERY_SERVER:-없음}" "${IPONIC_GIT_REV:-unknown}"
}

# 실물 Pode(IPONIC_FAKE_ROBOTS에 없는 Pode, 정해진 순서) → 띄어 쓴 한 줄. none이면 셋 다.
# 이 로봇마다 PC 도킹 노드와 영상 받기를 띄운다(실물 도킹에 둘 다 필요, 로봇은 DOCK_STUB=1 · camera_tx.sh)
ep_dock_robots() {
  local fakes=" ${IPONIC_FAKE_ROBOTS:-$EP_PODES} " p out=()
  for p in $EP_PODES; do
    [[ $fakes == *" $p "* ]] || out+=("$p")
  done
  printf '%s\n' "${out[*]}"
}

# fleet launch 인자(한 줄에 하나). 실물 Pode가 없으면 dock_node_robots 줄을 내지 않는다:
# ros2 launch는 "이름:="처럼 값이 빈 인자를 거절하고, estop_it.launch.py 기본값이 빈 값이다.
# 고래밥(RL): mock · real이면 RL 설정 파일, real이면 가짜 출고 팔의 세우기를 끔(실물 세우기 노드가 맡음)
ep_fleet_args() {
  local dock
  dock=$(ep_dock_robots)
  printf 'with_estop:=false\n'   # 비상정지는 브리지 컨테이너가 띄움(설계 2026-12-28)
  printf 'fake_robots:=%s\n' "${IPONIC_FAKE_ROBOTS:-$EP_PODES}"
  printf 'fake_arms:=%s\n' "${IPONIC_FAKE_ARMS:-arm_left arm_right arm_ship}"
  [ -n "$dock" ] && printf 'dock_node_robots:=%s\n' "$dock"
  case ${IPONIC_RL:-} in
    mock) printf 'params_file:=%s\n' "$EP_RL_PARAMS" ;;
    real) printf 'params_file:=%s\nfake_stand_box:=false\n' "$EP_RL_PARAMS" ;;
  esac
  return 0
}

# IPONIC_RL 검사: off · mock · real · 빈 값(= off)
ep_check_rl() {
  case ${IPONIC_RL:-} in
    ""|off|mock|real) return 0 ;;
  esac
  ep_err "IPONIC_RL은 off · mock · real 중 하나여야 합니다(지금 값: ${IPONIC_RL})"
  return 1
}

# RL 설정 파일: <repo>의 관제 기본 설정을 <out>으로 복사하며 "stand_enabled: false" 한 줄만 true로.
# 그 줄이 정확히 하나가 아니면(원본이 바뀜) 만들지 않고 1. 저장소의 원본은 고치지 않는다(RL 운영 안내 1장)
ep_rl_params() {
  local src="$1/$EP_PARAMS_REL" out=$2 n
  if [ ! -r "$src" ]; then
    ep_err "관제 기본 설정을 읽지 못했습니다($src)"
    return 1
  fi
  n=$(grep -c '^stand_enabled: false' "$src")
  if [ "$n" != 1 ]; then
    ep_err "관제 기본 설정에서 stand_enabled: false 줄이 하나가 아닙니다($n줄). 고래밥(RL) 운영 설정을 만들지 않습니다"
    return 1
  fi
  sed 's/^stand_enabled: false/stand_enabled: true/' "$src" > "$out" || { ep_err "RL 설정 파일을 쓰지 못했습니다($out)"; return 1; }
  return 0
}

# 노드 목록 · 서비스 목록(숨은 서비스 포함: 액션 서버 …/_action/send_goal이 보이게). 두 목록을 함께 읽어 시간을 아낌
ep_run_check() {
  local t n
  t=$(mktemp -d) || return 1
  ros2 node list --no-daemon --spin-time "$EP_SPIN_TIME" >"$t/n" & n=$!
  if ! ros2 service list --no-daemon --spin-time "$EP_SPIN_TIME" --include-hidden-services >"$t/s"; then
    rm -rf "$t"; return 1
  fi
  if ! wait "$n"; then rm -rf "$t"; return 1; fi
  cat "$t/n"; echo "$EP_SPLIT"; cat "$t/s"
  rm -rf "$t"
}

ep_main() {
  local repo=${IPONIC_REPO:-/opt/iponic}
  EP_MODE=${1:-}
  mkdir -p "${HOME:-/tmp/home}" || exit 1
  ep_check_args "$@" || exit 1
  ep_check_net || exit 1
  ep_check_rl || exit 1

  # shellcheck disable=SC1091
  source /opt/ros/jazzy/setup.bash || exit 1
  # shellcheck disable=SC1091
  source "$repo/install/setup.bash" || exit 1
  # shellcheck disable=SC1091
  source /opt/venv/bin/activate || exit 1
  ep_source_net "$repo/tools/net/net_ds.sh" || exit 1

  case "$EP_MODE" in
    check)
      ep_run_check ;;     # 알림 줄은 찍지 않음(출력은 운영 화면이 그대로 읽음)
    fleet)
      local args
      case ${IPONIC_RL:-} in
        mock|real) ep_rl_params "$repo" "$EP_RL_PARAMS" || exit 1 ;;
      esac
      mapfile -t args < <(ep_fleet_args)
      ep_banner fleet
      exec ros2 launch iponic_bringup estop_it.launch.py "${args[@]}" ;;
    central)
      ep_banner central
      exec ros2 run central central ;;
  esac
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then ep_main "$@"; fi
