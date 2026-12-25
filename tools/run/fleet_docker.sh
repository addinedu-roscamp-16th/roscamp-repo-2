#!/usr/bin/env bash
# 주행 관제(fleet) · central을 컨테이너로 띄우는 호스트 명령 하나. 운영 화면(tools/ops)도 이 명령을 부른다.
#   fleet_docker.sh <local|real> up fleet [-d] [--fake-robots "<pode1 pode2 pode3 중 일부>|none"]
#                                         [--fake-arms "<arm_left arm_right arm_ship|arm_left arm_right|arm_ship|none>"]
#                                         [--confirmed-real-devices] [--rl <off|mock|real>]
#   fleet_docker.sh <local|real> up central [-d]
#   fleet_docker.sh <local|real> check           망 검사 출력(entrypoint check). 이미지가 없으면 빌드
#   fleet_docker.sh down <fleet|central>         그 서비스만 멈추고 지움
#   fleet_docker.sh logs <fleet|central> [-f]
# 환경에서 읽는 값: IPONIC_MY_DOMAIN(local 필수, 0 ~ 101, 6 아님) · FLEET_DS(real 필수, IP:포트 하나) ·
#   FLEET_DOMAIN_ID(real, 없으면 net_ds.sh 기본 6)
# 가짜(목업)로 두지 않은 장치가 실물이다. 실물이 있으면 켜기 전에 한 번 묻는다(터미널이 아니면
# --confirmed-real-devices 인자로 확인한 것으로 봄). local(개인 망)에서는 실물을 쓸 수 없다.
# --rl: 고래밥(RL) 처리. mock · real이면 출고 팔(arm_ship)은 가짜여야 하고(실물 팔 하나를 세우기가 씀),
#   real(실물 세우기 노드, 따로 켬)은 real 망에서만. 설계 docs/superpowers/specs/2026-12-25-ops-rl-and-map-design.md 4-1
# 알림은 표준 오류에 "fleet_docker.sh: " 머리를 붙인다. 쓰는 법 오류는 종료 2, 검사 · 취소 실패는 1.
# 설계: docs/superpowers/specs/2026-12-23-fleet-container-ops-design.md 5-3 · 6-1
#
# 시험은 이 파일을 source해 함수를 하나씩 부른다(docker/fleet/test_fleet_docker.sh의 fd_call).
# 그래서 set -uo pipefail은 fd_main 안에서 걸고, 맨 끝에서만 fd_main을 부른다.
# 구조는 tools/run/bridge_docker.sh를 따른다.

umask 077

FD_USAGE='쓰는 법: fleet_docker.sh <local|real> up fleet [-d] [--fake-robots "…|none"] [--fake-arms "…|none"] [--confirmed-real-devices] [--rl off|mock|real] | <local|real> up central [-d] | <local|real> check | down <fleet|central> | logs <fleet|central> [-f]'
FD_ALL_ROBOTS="pode1 pode2 pode3"
FD_ALL_ARMS="arm_left arm_right arm_ship"
# 이미지에 들어가는 입력(docker/fleet/Dockerfile의 COPY). 여기가 바뀌었으면 커밋 표시에 +dirty
FD_IMAGE_PATHS=(interfaces/fleet_interfaces pc/fleet_core pc/fleet_manager pc/estop pc/central
  pode/pode_fsm pode/pode_nav_config sim/fake_robots bringup/iponic_bringup pc/requirements.txt
  pode/pode_dock pode/pode_vision pode/podeamr config/robots.yaml
  tools/net/net_ds.sh docker/fleet/Dockerfile docker/fleet/entrypoint.sh)

fd_err() { printf 'fleet_docker.sh: %s\n' "$*" >&2; }

# 저장소 뿌리 (이 파일이 링크로 불려도, 어느 폴더에서 불려도 실제 위치 기준)
fd_root() {
  local self
  self=$(readlink -f -- "${BASH_SOURCE[0]}") || return 1
  self=${self%/*}   # …/tools/run
  self=${self%/*}   # …/tools
  printf '%s\n' "${self%/*}"
}

# 값(VALUE)이 허용 낱말(나머지 인자)의 부분 집합이면 기본 순서로 맞춰 찍는다. none 하나만도 됨.
# 빈 값 · 허용 밖 낱말 · 중복 · none 섞임 · 줄 바꿈이면 1. 값은 비교만 하고 셸이 풀지 않는다
fd_norm_words() {
  local v=$1 c x n out= IFS=$' \t\n'
  local -a w
  shift
  [[ $v == *$'\n'* ]] && return 1
  if [ "$v" = none ]; then printf 'none\n'; return 0; fi
  read -r -a w <<< "$v"
  [ "${#w[@]}" -gt 0 ] || return 1
  for x in "${w[@]}"; do
    case " $* " in *" $x "*) ;; *) return 1 ;; esac
  done
  for c in "$@"; do
    n=0
    for x in "${w[@]}"; do [ "$x" = "$c" ] && n=$((n + 1)); done
    [ "$n" -le 1 ] || return 1
    [ "$n" -eq 1 ] && out=${out:+$out }$c
  done
  printf '%s\n' "$out"
}

# 팔 값: 양팔은 함께(작업셀 팔 Phody = arm_left + arm_right), 출고 팔(Phony) = arm_ship.
# 전체 · arm_left arm_right · arm_ship · none만 받는다(tools/run/fleet_launcher_core.py launch_args와 같은 조합)
fd_norm_arms() {
  local v
  v=$(fd_norm_words "$1" arm_left arm_right arm_ship) || return 1
  case $v in
    "arm_left arm_right arm_ship"|"arm_left arm_right"|arm_ship|none) printf '%s\n' "$v" ;;
    *) return 1 ;;
  esac
}

# up 뒤 선택 인자. 틀리면 1(쓰는 법은 부른 쪽이 보임). central은 -d만 받는다
fd_parse_up_opts() {
  local seen_r=0 seen_a=0 seen_l=0 v
  while [ "$#" -gt 0 ]; do
    case $1 in
      -d) [ "$FD_DETACH" = 0 ] || return 1; FD_DETACH=1 ;;
      --fake-robots)
        [ "$FD_SERVICE" = fleet ] && [ "$seen_r" = 0 ] && [ "$#" -ge 2 ] || return 1
        v=$(fd_norm_words "$2" $FD_ALL_ROBOTS) || return 1
        FD_FAKE_ROBOTS=$v seen_r=1; shift ;;
      --fake-arms)
        [ "$FD_SERVICE" = fleet ] && [ "$seen_a" = 0 ] && [ "$#" -ge 2 ] || return 1
        v=$(fd_norm_arms "$2") || return 1
        FD_FAKE_ARMS=$v seen_a=1; shift ;;
      --confirmed-real-devices)
        [ "$FD_SERVICE" = fleet ] && [ "$FD_CONFIRMED_REAL_DEVICES" = 0 ] || return 1
        FD_CONFIRMED_REAL_DEVICES=1 ;;
      --rl)
        [ "$FD_SERVICE" = fleet ] && [ "$seen_l" = 0 ] && [ "$#" -ge 2 ] || return 1
        case $2 in off|mock|real) FD_RL=$2 seen_l=1 ;; *) return 1 ;; esac
        shift ;;
      *) return 1 ;;
    esac
    shift
  done
  return 0
}

# 인자 → 전역 FD_NET · FD_ACTION · FD_SERVICE · FD_DETACH · FD_FOLLOW · FD_FAKE_ROBOTS · FD_FAKE_ARMS · FD_CONFIRMED_REAL_DEVICES · FD_RL.
# 틀리면 쓰는 법을 보이고 2. FD_CONFIRMED_REAL_DEVICES는 늘 여기서 0으로 시작한다:
# 셸에 남은 같은 이름의 값으로는 실물 장치 확인을 건너뛰지 못함
fd_parse_args() {
  FD_NET= FD_ACTION= FD_SERVICE= FD_DETACH=0 FD_FOLLOW=0
  FD_FAKE_ROBOTS=$FD_ALL_ROBOTS FD_FAKE_ARMS=$FD_ALL_ARMS FD_CONFIRMED_REAL_DEVICES=0 FD_RL=off
  case ${1:-} in local|real) FD_NET=$1; shift ;; esac
  FD_ACTION=${1:-}
  [ "$#" -gt 0 ] && shift
  case $FD_ACTION in
    up)
      if [ -n "$FD_NET" ]; then
        case ${1:-} in
          fleet|central)
            FD_SERVICE=$1; shift
            if fd_parse_up_opts "$@"; then return 0; fi ;;
        esac
      fi
      FD_SERVICE= FD_DETACH=0 FD_FAKE_ROBOTS=$FD_ALL_ROBOTS FD_FAKE_ARMS=$FD_ALL_ARMS FD_CONFIRMED_REAL_DEVICES=0 FD_RL=off ;;
    check)
      [ -n "$FD_NET" ] && [ "$#" -eq 0 ] && return 0 ;;
    down)
      case ${1:-} in fleet|central) [ -z "$FD_NET" ] && [ "$#" -eq 1 ] && { FD_SERVICE=$1; return 0; } ;; esac ;;
    logs)
      case ${1:-} in
        fleet|central)
          [ -z "$FD_NET" ] || { fd_err "$FD_USAGE"; return 2; }
          FD_SERVICE=$1
          if [ "$#" -eq 1 ]; then return 0; fi
          if [ "$#" -eq 2 ] && [ "$2" = -f ]; then FD_FOLLOW=1; return 0; fi ;;
      esac
      FD_SERVICE= ;;
  esac
  fd_err "$FD_USAGE"
  return 2
}

# docker 데몬 · compose v2 · Linux Engine(rootful) 확인 (모든 명령)
fd_check_docker() {
  local info
  if ! info=$(docker info --format '{{.OperatingSystem}} | {{json .SecurityOptions}}' 2>/dev/null); then
    fd_err "docker에 붙지 못했습니다(데몬이 꺼졌거나 이 계정이 docker 그룹에 없음). sudo usermod -aG docker \$USER 뒤 다시 로그인"
    return 1
  fi
  if ! docker compose version >/dev/null 2>&1; then
    fd_err "docker compose(v2)가 없습니다. docker-compose-v2 또는 docker-compose-plugin 설치"
    return 1
  fi
  if [[ ${info%% | *} == *"Docker Desktop"* || ${info#* | } == *rootless* ]]; then
    fd_err "이 컨테이너는 Linux Docker Engine(rootful)에서만 됩니다(호스트 파일 권한 · host 망)"
    return 1
  fi
  return 0
}

# 도메인 값 → 정수(표준 출력). 숫자만 · 앞 0을 뗀 뒤 3자리 이하 · 0 ~ 101이 아니면 1 (docker/fleet/entrypoint.sh ep_parse_domain과 같은 규칙)
fd_parse_domain() {
  local v=$1
  [[ $v =~ ^[0-9]+$ ]] || return 1
  [[ $v =~ ^0*([0-9]*)$ ]] && v=${BASH_REMATCH[1]}
  [ -z "$v" ] && v=0
  [ "${#v}" -ge 4 ] && return 1
  v=$((10#$v))
  [ "$v" -le 101 ] || return 1
  printf '%s\n' "$v"
}

# IP:포트 하나 (옥텟 0 ~ 255, 포트 1 ~ 65535)
fd_ds_ok() {
  local re='^([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3}):([0-9]{1,5})$' i
  [[ ${1:-} =~ $re ]] || return 1
  for i in 1 2 3 4; do [ $((10#${BASH_REMATCH[i]})) -le 255 ] || return 1; done
  [ $((10#${BASH_REMATCH[5]})) -ge 1 ] && [ $((10#${BASH_REMATCH[5]})) -le 65535 ]
}

# 망 값 검사 (up · check). local은 IPONIC_MY_DOMAIN, real은 FLEET_DS · FLEET_DOMAIN_ID
fd_check_net() {
  local d
  if [ "$FD_NET" = local ]; then
    if ! d=$(fd_parse_domain "${IPONIC_MY_DOMAIN:-}") || [ "$d" = 6 ]; then
      fd_err "IPONIC_MY_DOMAIN은 0 ~ 101의 정수이고 6이 아니어야 합니다(지금 값: ${IPONIC_MY_DOMAIN:-없음}). 개인 도메인 번호(예 41 ~ 49)를 export하세요"
      return 1
    fi
  else
    if ! fd_ds_ok "${FLEET_DS:-}"; then
      fd_err "FLEET_DS는 'IP:포트' 하나여야 합니다(예 192.168.0.252:11811, 지금 값: ${FLEET_DS:-없음})"
      return 1
    fi
    if [ -n "${FLEET_DOMAIN_ID:-}" ] && ! fd_parse_domain "$FLEET_DOMAIN_ID" > /dev/null; then
      fd_err "FLEET_DOMAIN_ID는 0 ~ 101의 정수여야 합니다(지금 값: $FLEET_DOMAIN_ID)"
      return 1
    fi
  fi
  return 0
}

# 가짜로 두지 않은 장치 이름("Pode1 · … · 출고 팔(Phony)"). 인자: robots 값, arms 값. 실물이 없으면 빈 줄
fd_real_names() {
  local r=" $1 " a=" $2 " out=() p
  for p in pode1 pode2 pode3; do
    case $r in *" $p "*) ;; *) out+=("Pode${p#pode}") ;; esac
  done
  case $a in *" arm_left "*) ;; *) out+=("작업셀 팔(Phody)") ;; esac
  case $a in *" arm_ship "*) ;; *) out+=("출고 팔(Phony)") ;; esac
  local IFS=,
  local s="${out[*]}"
  printf '%s\n' "${s//,/ · }"
}

fd_is_tty() { [ -t 0 ]; }

# 실물 장치가 있는 fleet up 전에 한 번 확인한다. y · Y만 진행.
# --confirmed-real-devices(FD_CONFIRMED_REAL_DEVICES=1, fd_parse_args만 정함)이면 이미 운영 화면 확인 창 등에서
# 확인한 것으로 보고 묻지 않되 알림 줄은 남긴다
fd_confirm_real_devices() {
  local names=$1 ans
  if [ "${FD_CONFIRMED_REAL_DEVICES:-0}" = 1 ]; then
    printf '실물 장치를 움직입니다: %s.\n' "$names" >&2
    printf '%s\n' '(--confirmed-real-devices 인자로 확인함)' >&2
    return 0
  fi
  if ! fd_is_tty; then
    fd_err "실물 장치를 움직입니다: $names. 터미널에서 실행하거나 운영 화면에서 켜세요"
    return 1
  fi
  printf '실물 장치를 움직입니다: %s. 계속할까요? [y/N] ' "$names" >&2
  IFS= read -r ans || ans=
  case $ans in y|Y) return 0 ;; esac
  fd_err "취소했습니다"
  return 1
}

# 짧은 커밋 해시. 이미지 입력 경로에 바뀜 · 새 파일이 있으면 +dirty. git이 아니면 unknown
fd_git_rev() {
  local rev
  if ! rev=$(git -C "$1" rev-parse --short HEAD 2>/dev/null); then
    printf 'unknown\n'; return 0
  fi
  if [ -n "$(git --no-optional-locks -C "$1" status --porcelain -- "${FD_IMAGE_PATHS[@]}" 2>/dev/null)" ]; then
    rev="$rev+dirty"
  fi
  printf '%s\n' "$rev"
}

# 신호를 받았을 때(fd_wait_child). INT는 같은 프로세스 그룹의 compose가 터미널에서 이미 받으므로
# 넘기지 않고(두 번 받으면 compose가 강제 종료함) 기다리기만 한다. TERM · HUP은 TERM을 한 번 넘긴다.
# 최대 35초(끄기 유예 20초 + 여유) 뒤에도 살아 있으면 KILL. 128+신호 번호로 끝냄
fd__on_signal() {
  # 신호가 "IFS= read" 중에 오면 그 IFS(빈 값)가 여기까지 이어지므로 되돌린다
  local IFS=$' \t\n' sig=$1 code i
  case $sig in INT) code=130 ;; HUP) code=129 ;; *) code=143 ;; esac
  trap '' INT TERM HUP
  if [ -n "${FD_CHILD:-}" ]; then
    [ "$sig" != INT ] && kill -TERM "$FD_CHILD" 2>/dev/null
    for ((i = 0; i < 350; i++)); do
      kill -0 "$FD_CHILD" 2>/dev/null || break
      sleep 0.1
    done
    if kill -0 "$FD_CHILD" 2>/dev/null; then
      kill -KILL "$FD_CHILD" 2>/dev/null
      fd_err "docker compose가 $sig 뒤 35초 안에 끝나지 않아 KILL했습니다. 컨테이너가 남았을 수 있으니 fleet_docker.sh down ${FD_SERVICE:-<fleet|central>}로 끄세요"
    fi
    wait "$FD_CHILD" 2>/dev/null
  fi
  exit "$code"
}

fd__trap_signals() {
  trap 'fd__on_signal INT' INT
  trap 'fd__on_signal TERM' TERM
  trap 'fd__on_signal HUP' HUP
}

# CMD를 자식으로 띄우고 기다려 그 종료 코드를 돌려준다.
# 비대화형 bash의 "cmd &" 자식은 SIGINT를 무시한 채 시작해 터미널 Ctrl+C가 compose에 닿지 않으므로,
# 하위 셸에서 신호 처리를 기본으로 되돌린 뒤 exec한다. trap은 띄우기 전에 건다(그 사이 신호도 정리하게).
# 같은 까닭으로 표준 입력도 /dev/null로 바뀌므로 <&0으로 부른 쪽의 것을 그대로 넘긴다
fd_wait_child() {
  local rc
  FD_CHILD=
  fd__trap_signals
  ( trap - INT QUIT TERM; exec "$@" ) <&0 &
  FD_CHILD=$!
  wait "$FD_CHILD"; rc=$?
  trap - INT TERM HUP
  FD_CHILD=
  return "$rc"
}

# docker compose -f <뿌리>/docker/fleet/compose.yaml (프로젝트 이름은 compose.yaml이 정함, FD_COMPOSE는 fd_main이 정함)
fd_compose() { "${FD_COMPOSE[@]}" "$@"; }

fd_main() {
  set -uo pipefail
  local rc names
  FD_CHILD=
  fd_parse_args "$@" || return $?
  FD_ROOT=$(fd_root) || return 1
  FD_COMPOSE=(docker compose -f "$FD_ROOT/docker/fleet/compose.yaml")
  fd_check_docker || return 1
  IPONIC_UID=$(id -u)
  IPONIC_GID=$(id -g)
  export IPONIC_UID IPONIC_GID

  case $FD_ACTION in
    down)
      fd_compose stop "$FD_SERVICE"; rc=$?
      [ "$rc" -eq 0 ] || return "$rc"
      fd_compose rm -f "$FD_SERVICE"
      return $? ;;
    logs)
      if [ "$FD_FOLLOW" = 1 ]; then exec "${FD_COMPOSE[@]}" logs -f "$FD_SERVICE"; fi
      exec "${FD_COMPOSE[@]}" logs "$FD_SERVICE" ;;
  esac

  # ---- up · check ----
  fd_check_net || return 1
  if [ "$FD_ACTION" = up ] && [ "$FD_SERVICE" = fleet ]; then
    if [ "$FD_RL" != off ] && [[ " $FD_FAKE_ARMS " != *" arm_ship "* ]]; then
      fd_err "고래밥(RL) 처리를 켜면 출고 팔(Phony)은 목업만 씁니다(출고 자리의 실물 팔 하나를 세우기가 씀)"
      return 1
    fi
    if [ "$FD_RL" = real ] && [ "$FD_NET" = local ]; then
      fd_err "개인 망(local)에서는 고래밥 실물 세우기를 쓸 수 없습니다. 실물은 실물 망(real)에서만 켭니다"
      return 1
    fi
    names=$(fd_real_names "$FD_FAKE_ROBOTS" "$FD_FAKE_ARMS")
    if [ -n "$names" ]; then
      if [ "$FD_NET" = local ]; then
        fd_err "개인 망(local)에서는 실물 장치를 쓸 수 없습니다(실물로 고른 장치: $names). 실물은 실물 망(real)에서만 켭니다"
        return 1
      fi
      fd_confirm_real_devices "$names" || return 1
    fi
  fi
  # docker가 root 소유로 만들지 않게 먼저 내 계정으로 만든다
  if ! mkdir -p "$HOME/.ros" "$HOME/iponic_logs/comm"; then
    fd_err "~/.ros 또는 ~/iponic_logs/comm을 만들지 못했습니다"
    return 1
  fi

  IPONIC_NET=$FD_NET
  IPONIC_GIT_REV=$(fd_git_rev "$FD_ROOT")
  if [ "$FD_NET" = real ]; then
    IPONIC_MY_DOMAIN=
    IPONIC_FLEET_DS=$FLEET_DS
    IPONIC_FLEET_DOMAIN_ID=${FLEET_DOMAIN_ID:-}
  else
    IPONIC_MY_DOMAIN=$IPONIC_MY_DOMAIN
    IPONIC_FLEET_DS=
    IPONIC_FLEET_DOMAIN_ID=
  fi
  if [ "$FD_ACTION" = up ] && [ "$FD_SERVICE" = fleet ]; then
    IPONIC_FAKE_ROBOTS=$FD_FAKE_ROBOTS
    IPONIC_FAKE_ARMS=$FD_FAKE_ARMS
    IPONIC_RL=$FD_RL
  else
    IPONIC_FAKE_ROBOTS=
    IPONIC_FAKE_ARMS=
    IPONIC_RL=
  fi
  export IPONIC_NET IPONIC_GIT_REV IPONIC_MY_DOMAIN IPONIC_FLEET_DS IPONIC_FLEET_DOMAIN_ID IPONIC_FAKE_ROBOTS IPONIC_FAKE_ARMS IPONIC_RL

  if [ "$FD_ACTION" = check ]; then
    fd_wait_child "${FD_COMPOSE[@]}" run --rm --build fleet check; return $?
  fi
  if [ "$FD_DETACH" = 1 ]; then
    fd_wait_child "${FD_COMPOSE[@]}" up --build -d "$FD_SERVICE"; return $?
  fi
  fd_wait_child "${FD_COMPOSE[@]}" up --build "$FD_SERVICE"
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then fd_main "$@"; fi
