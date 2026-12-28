#!/usr/bin/env bash
# tools/run/fleet_docker.sh의 셸 시험 (docker 데몬 · ROS 없이 돎, bats 쓰지 않음).
#   bash docker/fleet/test_fleet_docker.sh
# 마지막 줄 "통과 N · 실패 M · 건너뜀 K". M > 0이면 종료 1.
#
# 시험 틀은 docker/bridge/test_bridge_docker.sh와 같은 꼴이다.
#   fd_call 함수 [인자…]   tools/run/fleet_docker.sh를 source한 따로 된 bash에서 함수를 부름(source 실패면 99)
#   sigrun 명령 [인자…]    INT · QUIT · TERM을 기본 처리로 되돌리고 setsid한 뒤 exec (신호 시험용)
#   docker                 가짜. 부를 때마다 $T/docker.log에 "ARGS: $*", $T/docker.env에 "## ARGS: $*"와
#                          env의 IPONIC_* 줄(정렬)을 덧붙임. 받는 모양 밖이면 "UNEXPECTED: $*"를 남기고 97.
#                          compose -f $ROOT/docker/fleet/compose.yaml <up|run|stop|rm|logs> … 은 FAKE_RUN_RC로 끝남
#                          (stop은 FAKE_STOP_RC). up에 FAKE_COMPOSE_SLEEP(초)이 있으면 PID를 $T/compose.pid에
#                          쓰고 그만큼 기다리며 받은 INT · TERM을 $T/signals에 적음(INT 한 번이면 1초 뒤 0).
# 결과 돕기: t_eq · t_has · t_lacks · t_rc · t_case (bridge 시험과 같음)

set -u

T=$(mktemp -d)
ROOT=$(git -C "$(dirname "$(readlink -f "$0")")" rev-parse --show-toplevel)

t_cleanup() {
  local p
  for p in $(cat "$T/bg.pids" 2>/dev/null); do kill -KILL "$p" 2>/dev/null; done
  rm -rf -- "$T"
}
trap t_cleanup EXIT

# shellcheck disable=SC2046
unset ${!IPONIC_@} ${!FLEET_@} ${!FD_@} ROS_DOMAIN_ID ROS_DISCOVERY_SERVER ROS_AUTOMATIC_DISCOVERY_RANGE ROS_SUPER_CLIENT

mkdir -p "$T/bin" "$T/home"
export HOME="$T/home"
export PATH="$T/bin:$PATH"
export T ROOT
export FD="$ROOT/tools/run/fleet_docker.sh"
: > "$T/results"

make_fakes() {
  cat > "$T/bin/fd_call" <<'EOF'
#!/bin/bash
source "$FD" || exit 99
"$@"
EOF
  cat > "$T/bin/fd_pa" <<'EOF'
#!/bin/bash
# fd_parse_args 결과를 한 줄로(net|action|service|detach|robots|arms|confirmed|follow)
source "$FD" || exit 99
fd_parse_args "$@" 2>/dev/null && printf '%s|%s|%s|%s|%s|%s|%s|%s\n' "$FD_NET" "$FD_ACTION" "$FD_SERVICE" "$FD_DETACH" "$FD_FAKE_ROBOTS" "$FD_FAKE_ARMS" "$FD_CONFIRMED_REAL_DEVICES" "$FD_FOLLOW"
EOF
  cat > "$T/bin/fd_nt" <<'EOF'
#!/bin/bash
# fd_main을 터미널 아닌 입력으로 부름
source "$FD" || exit 99
fd_is_tty() { return 1; }
fd_main "$@"
EOF
  cat > "$T/bin/fd_tt" <<'EOF'
#!/bin/bash
# fd_main을 터미널 입력으로 부름
source "$FD" || exit 99
fd_is_tty() { return 0; }
fd_main "$@"
EOF
  cat > "$T/bin/sigrun" <<'EOF'
#!/usr/bin/python3
import os, signal, sys
for s in (signal.SIGINT, signal.SIGQUIT, signal.SIGTERM): signal.signal(s, signal.SIG_DFL)
os.setsid(); os.execvp(sys.argv[1], sys.argv[1:])
EOF
  cat > "$T/bin/docker" <<'EOF'
#!/bin/bash
printf 'ARGS: %s\n' "$*" >> "$T/docker.log"
{ printf '## ARGS: %s\n' "$*"; env | grep -E '^IPONIC_' | sort; } >> "$T/docker.env"
unexpected() { printf 'UNEXPECTED: %s\n' "$*" >> "$T/docker.log"; exit 97; }
case ${1:-} in
  info)
    [ "$#" -eq 3 ] && [ "$2" = --format ] && [ "$3" = '{{.OperatingSystem}} | {{json .SecurityOptions}}' ] || unexpected "$@"
    if [ "${FAKE_INFO_RC:-0}" != 0 ]; then echo "Cannot connect to the Docker daemon" >&2; exit "$FAKE_INFO_RC"; fi
    printf '%s\n' "${FAKE_DOCKER_INFO:-Ubuntu 24.04.5 LTS | [\"name=apparmor\",\"name=seccomp,profile=builtin\"]}"
    exit 0 ;;
  compose)
    if [ "$*" = "compose version" ]; then echo "Docker Compose version v2.40.0"; exit "${FAKE_COMPOSE_RC:-0}"; fi
    [ "${2:-}" = -f ] && [ "${3:-}" = "$ROOT/docker/fleet/compose.yaml" ] || unexpected "$@"
    sub=${4:-}
    case $sub in up|run|stop|rm|logs) ;; *) unexpected "$@" ;; esac
    readlink "/proc/$$/fd/0" > "$T/compose.stdin"
    [ "$sub" = stop ] && exit "${FAKE_STOP_RC:-0}"
    if [ -n "${FAKE_COMPOSE_SLEEP:-}" ] && [ "$sub" = up ]; then
      [ -p "$T/never.fifo" ] || mkfifo "$T/never.fifo" 2>/dev/null
      exec 3<> "$T/never.fifo"
      ints=0 left=$((FAKE_COMPOSE_SLEEP * 5))
      trap 'echo INT >> "$T/signals"; ints=$((ints + 1)); [ "$ints" -ge 2 ] && exit 130; left=5' INT
      if [ "${FAKE_COMPOSE_IGNORE_TERM:-}" = 1 ]; then trap 'echo TERM >> "$T/signals"' TERM
      else trap 'echo TERM >> "$T/signals"; exit 143' TERM; fi
      echo "$$" > "$T/compose.pid.tmp" && mv "$T/compose.pid.tmp" "$T/compose.pid"
      while [ "$left" -gt 0 ]; do read -r -t 0.2 -u 3 _; left=$((left - 1)); done
      [ "$ints" -ge 1 ] && exit 0
    fi
    exit "${FAKE_RUN_RC:-0}" ;;
esac
unexpected "$@"
EOF
  chmod 755 "$T/bin/fd_pa" "$T/bin/fd_nt" "$T/bin/fd_tt" "$T/bin/fd_call" "$T/bin/sigrun" "$T/bin/docker"
}

# ---- 결과 돕기 ----
t_rec() { printf '%s\n' "$*" >> "$T/results"; case $1 in FAIL) printf '%s\n' "$*" ;; esac; }
t_one() { local v=${1//$'\n'/⏎}; printf '%s' "$v"; }
t_eq() {
  if [ "$2" = "$3" ]; then t_rec PASS "$1"
  else t_rec FAIL "$1 (기대 '$(t_one "$2")' · 실제 '$(t_one "$3")')"; fi
  return 0
}
t_has() {
  case $3 in *"$2"*) t_rec PASS "$1" ;; *) t_rec FAIL "$1 (바늘 '$(t_one "$2")' 없음 · 실제 '$(t_one "$3")')" ;; esac
  return 0
}
t_lacks() {
  case $3 in *"$2"*) t_rec FAIL "$1 (있으면 안 되는 '$(t_one "$2")'가 있음)" ;; *) t_rec PASS "$1" ;; esac
  return 0
}
t_rc() {
  local name=$1 want=$2 rc; shift 2
  "$@" > "$T/last.out" 2>&1; rc=$?
  if [ "$rc" = 99 ] && [ "$want" != 99 ]; then t_rec FAIL "$name (source 실패)"
  elif [ "$rc" = "$want" ]; then t_rec PASS "$name"
  else t_rec FAIL "$name (기대 코드 $want · 실제 $rc · 출력 '$(t_one "$(head -c 300 "$T/last.out")")')"; fi
  return 0
}
t_case() {
  local name=$1 body=$2 before after rc
  before=$(wc -l < "$T/results")
  ( eval "$body" ); rc=$?
  after=$(wc -l < "$T/results")
  if [ "$rc" != 0 ] || [ "$after" = "$before" ]; then t_rec FAIL "$name (중단)"; fi
  return 0
}

d_log() { cat -- "$T/docker.log" 2>/dev/null; }
# compose 호출 때의 환경만(앞의 info · version은 바깥 환경 그대로라 뺌)
d_env() { awk '/^## ARGS:/ { p = ($0 ~ /compose -f/) } p' "$T/docker.env" 2>/dev/null; }
fd_reset() {
  rm -f -- "$T/docker.log" "$T/docker.env" "$T/signals" "$T/compose.pid" "$T/compose.stdin"
  rm -rf -- "$HOME/.ros" "$HOME/iponic_logs"
}
# 터미널 아닌 입력으로 main 호출
fd_run() { fd_nt "$@" < /dev/null; }

sec_fleet_docker() {
  local out rc CF="compose -f $ROOT/docker/fleet/compose.yaml" e
  local ALLF="pode1 pode2 pode3" ALLA="arm_left arm_right arm_ship"
  fd_reset

  # ---- fd_parse_args ----
  t_eq "인자 local up fleet -d" "local|up|fleet|1|$ALLF|$ALLA|0|0" "$(fd_pa local up fleet -d)"
  t_eq "인자 real up fleet 실물 하나" "real|up|fleet|0|pode2|none|1|0" \
    "$(fd_pa real up fleet --fake-robots "pode2" --fake-arms none --confirmed-real-devices)"
  t_eq "인자 local up central" "local|up|central|0|$ALLF|$ALLA|0|0" "$(fd_pa local up central)"
  t_eq "인자 local up central -d" "local|up|central|1|$ALLF|$ALLA|0|0" "$(fd_pa local up central -d)"
  t_eq "인자 down central" "|down|central|0|$ALLF|$ALLA|0|0" "$(fd_pa down central)"
  t_eq "인자 logs fleet -f" "|logs|fleet|0|$ALLF|$ALLA|0|1" "$(fd_pa logs fleet -f)"
  t_eq "인자 logs central" "|logs|central|0|$ALLF|$ALLA|0|0" "$(fd_pa logs central)"
  t_eq "인자 real check" "real|check||0|$ALLF|$ALLA|0|0" "$(fd_pa real check)"
  t_eq "인자 순서 무관" "local|up|fleet|1|pode1 pode3|arm_ship|0|0" \
    "$(fd_pa local up fleet --fake-arms "arm_ship" -d --fake-robots "pode3 pode1")"
  t_eq "robots 정규 순서로 맞춤" "local|up|fleet|0|pode1 pode2|none|0|0" \
    "$(fd_pa local up fleet --fake-robots "pode2 pode1" --fake-arms none)"
  t_eq "arms 양팔" "local|up|fleet|0|$ALLF|arm_left arm_right|0|0" \
    "$(fd_pa local up fleet --fake-arms "arm_right arm_left")"
  t_eq "바깥 FD_CONFIRMED_REAL_DEVICES=1 무시" "real|up|fleet|0|$ALLF|$ALLA|0|0" \
    "$(FD_CONFIRMED_REAL_DEVICES=1 fd_pa real up fleet)"

  # 쓰는 법 오류(종료 2)
  local bad=(
    "인자 없음:"
    "서비스 없음:local up"
    "서비스 틀림:local up bridge"
    "망 없이 up:up fleet"
    "망 없이 check:check"
    "central에 fake-robots:local up central --fake-robots pode1"
    "central에 fake-arms:local up central --fake-arms none"
    "central에 확인 인자:real up central --confirmed-real-devices"
    "pode4:local up fleet --fake-robots pode4"
    "pode 중복:local up fleet --fake-robots pode1\ pode1"
    "빈 robots:local up fleet --fake-robots ''"
    "none 섞임:local up fleet --fake-robots none\ pode1"
    "왼팔만:local up fleet --fake-arms arm_left"
    "오른팔만:local up fleet --fake-arms arm_right"
    "왼팔+출고팔:local up fleet --fake-arms arm_left\ arm_ship"
    "값 없는 fake-robots:local up fleet --fake-robots"
    "fake-robots 두 번:local up fleet --fake-robots pode1 --fake-robots pode2"
    "-d 두 번:local up fleet -d -d"
    "확인 인자 두 번:real up fleet --confirmed-real-devices --confirmed-real-devices"
    "확인 인자 =1:real up fleet --confirmed-real-devices=1"
    "모르는 인자:local up fleet --bogus"
    "down 서비스 없음:down"
    "down 서비스 틀림:down bridge"
    "down에 망:local down fleet"
    "down 덧붙임:down fleet -d"
    "logs 서비스 없음:logs"
    "logs 덧붙임:logs fleet -x"
    "check에 덧붙임:real check fleet"
    "모르는 명령:local restart fleet"
  )
  local item name args
  fd_reset
  for item in "${bad[@]}"; do
    name=${item%%:*}; args=${item#*:}
    # shellcheck disable=SC2086
    eval "set -- $args"
    t_rc "거절(2): $name" 2 fd_run "$@"
  done
  t_eq "거절 때 docker 안 불림" "" "$(d_log)"
  t_has "쓰는 법 출력" "쓰는 법:" "$(fd_run local up 2>&1)"
  t_has "stderr 머리" "fleet_docker.sh: " "$(fd_run local up 2>&1)"

  t_rc "주입 ; 거절(2)" 2 fd_run local up fleet --fake-robots 'pode1;rm -rf /'
  t_rc "주입 \$(id) 거절(2)" 2 fd_run local up fleet --fake-robots '$(id)'
  t_rc "주입 arms 거절(2)" 2 fd_run local up fleet --fake-arms 'arm_ship;id'
  t_rc "줄 바꿈 거절(2)" 2 fd_run local up fleet --fake-robots $'pode1\npode2'
  t_eq "주입 때 docker 안 불림(compose 포함)" "" "$(d_log)"

  # ---- 환경 검사 ----
  fd_reset
  t_rc "local 도메인 없음 → 1" 1 fd_run local up fleet
  t_rc "local 도메인 6 → 1" 1 env IPONIC_MY_DOMAIN=6 "$T/bin/fd_nt" local up fleet
  t_rc "local 도메인 102 → 1" 1 env IPONIC_MY_DOMAIN=102 "$T/bin/fd_nt" local up fleet
  t_rc "local 도메인 문자 → 1" 1 env IPONIC_MY_DOMAIN='4;7' "$T/bin/fd_nt" local up fleet
  t_rc "local check 도메인 없음 → 1" 1 fd_run local check
  t_rc "real FLEET_DS 없음 → 1" 1 fd_run real up central
  t_rc "real FLEET_DS 모양 틀림(포트 없음) → 1" 1 env FLEET_DS=192.168.0.252 "$T/bin/fd_nt" real up central
  t_rc "real FLEET_DS 모양 틀림(옥텟 256) → 1" 1 env FLEET_DS=192.168.0.256:11811 "$T/bin/fd_nt" real up central
  t_rc "real FLEET_DS 포트 0 → 1" 1 env FLEET_DS=192.168.0.252:0 "$T/bin/fd_nt" real up central
  t_rc "real FLEET_DS 둘 → 1" 1 env FLEET_DS="192.168.0.252:11811;192.168.0.253:11811" "$T/bin/fd_nt" real up central
  t_rc "real FLEET_DS 주입 → 1" 1 env FLEET_DS='1.2.3.4:5$(id)' "$T/bin/fd_nt" real up central
  t_rc "real check FLEET_DS 없음 → 1" 1 fd_run real check
  t_rc "real FLEET_DOMAIN_ID 틀림 → 1" 1 env FLEET_DS=192.168.0.252:11811 FLEET_DOMAIN_ID=abc "$T/bin/fd_nt" real up central
  t_lacks "환경 거절 때 up 안 불림" "up --build" "$(d_log)"

  # ---- docker 확인 ----
  fd_reset
  t_rc "docker 데몬 없음 → 1" 1 env FAKE_INFO_RC=1 IPONIC_MY_DOMAIN=47 "$T/bin/fd_nt" local up central
  t_has "docker 데몬 없음 알림" "docker에 붙지 못했습니다" "$(env FAKE_INFO_RC=1 IPONIC_MY_DOMAIN=47 "$T/bin/fd_nt" local up central 2>&1)"
  t_rc "compose v2 없음 → 1" 1 env FAKE_COMPOSE_RC=1 IPONIC_MY_DOMAIN=47 "$T/bin/fd_nt" local up central
  t_rc "Docker Desktop → 1" 1 env FAKE_DOCKER_INFO='Docker Desktop | []' IPONIC_MY_DOMAIN=47 "$T/bin/fd_nt" local up central
  t_rc "rootless → 1" 1 env FAKE_DOCKER_INFO='Ubuntu | ["name=rootless"]' IPONIC_MY_DOMAIN=47 "$T/bin/fd_nt" local up central

  # ---- 실물 장치 목록 · 이름 ----
  t_eq "실물 없음" "" "$(fd_call fd_real_names "$ALLF" "$ALLA")"
  t_eq "실물 전부" "Pode1 · Pode2 · Pode3 · 작업셀 팔(Phody) · 출고 팔(Phony)" "$(fd_call fd_real_names none none)"
  t_eq "실물 Pode1 · 출고 팔" "Pode1 · 출고 팔(Phony)" "$(fd_call fd_real_names "pode2 pode3" "arm_left arm_right")"
  t_eq "실물 작업셀 팔" "작업셀 팔(Phody)" "$(fd_call fd_real_names "$ALLF" "arm_ship")"

  # ---- up fleet: compose 호출 모양 ----
  fd_reset
  t_rc "local up fleet -d → 0" 0 env IPONIC_MY_DOMAIN=47 FLEET_DS=1.2.3.4:5 FLEET_DOMAIN_ID=9 "$T/bin/fd_nt" local up fleet -d
  out=$(d_log)
  t_has "up 호출 모양" "ARGS: $CF up --build -d fleet" "$out"
  t_has "docker info 불림" "ARGS: info --format" "$out"
  e=$(d_env)
  t_has "env IPONIC_NET" "IPONIC_NET=local" "$e"
  t_has "env IPONIC_MY_DOMAIN" "IPONIC_MY_DOMAIN=47" "$e"
  t_has "env IPONIC_FAKE_ROBOTS" "IPONIC_FAKE_ROBOTS=$ALLF" "$e"
  t_has "env IPONIC_FAKE_ARMS" "IPONIC_FAKE_ARMS=$ALLA" "$e"
  t_has "env IPONIC_UID" "IPONIC_UID=$(id -u)" "$e"
  t_has "env IPONIC_GID" "IPONIC_GID=$(id -g)" "$e"
  t_has "env IPONIC_GIT_REV" "IPONIC_GIT_REV=" "$e"
  t_has "local은 IPONIC_FLEET_DS 비움" "IPONIC_FLEET_DS=" "$e"
  t_lacks "local은 IPONIC_FLEET_DS 안 넘김(바깥 FLEET_DS)" "IPONIC_FLEET_DS=1.2.3.4" "$e"
  t_lacks "local은 도메인 번호 안 넘김" "IPONIC_FLEET_DOMAIN_ID=9" "$e"
  t_eq "홈 폴더 .ros 만듦" 1 "$([ -d "$HOME/.ros" ] && echo 1)"
  t_eq "홈 폴더 comm 만듦" 1 "$([ -d "$HOME/iponic_logs/comm" ] && echo 1)"

  fd_reset
  env FLEET_DS=192.168.0.252:11811 "$T/bin/fd_nt" real up fleet --fake-robots pode1 --fake-arms none --confirmed-real-devices > /dev/null 2>&1
  t_has "fake 값이 compose env로" "IPONIC_FAKE_ROBOTS=pode1" "$(d_env)"
  t_has "fake arms none이 env로" "IPONIC_FAKE_ARMS=none" "$(d_env)"
  t_has "RL 없으면 off가 env로" "IPONIC_RL=off" "$(d_env)"

  # ---- 고래밥(RL) 처리 --rl (설계 2026-12-25 4-1) ----
  rl_of() { bash -c 'source "$FD" || exit 99; fd_parse_args "$@" 2>/dev/null && echo "$FD_RL"' _ "$@"; }
  t_eq "RL 기본 off" off "$(rl_of local up fleet)"
  t_eq "RL mock" mock "$(rl_of local up fleet --rl mock)"
  t_eq "RL real" real "$(rl_of real up fleet --rl real -d)"
  t_eq "RL off 명시" off "$(rl_of local up fleet --rl off)"
  t_eq "바깥 FD_RL=real 무시" off "$(FD_RL=real rl_of local up fleet)"
  t_rc "RL 틀린 값 거절(2)" 2 fd_run local up fleet --rl on
  t_rc "RL 두 번 거절(2)" 2 fd_run local up fleet --rl mock --rl real
  t_rc "RL 값 없음 거절(2)" 2 fd_run local up fleet --rl
  t_rc "central에 RL 거절(2)" 2 fd_run local up central --rl mock
  fd_reset
  out=$(env IPONIC_MY_DOMAIN=47 "$T/bin/fd_nt" local up fleet --rl mock --fake-arms "arm_left arm_right" 2>&1); rc=$?
  t_eq "RL + 출고 팔 실물 → 1" 1 "$rc"
  t_has "RL + 출고 팔 실물 문구" "고래밥(RL) 처리를 켜면 출고 팔(Phony)은 목업만 씁니다" "$out"
  t_lacks "그때 up 안 불림" "up --build" "$(d_log)"
  fd_reset
  out=$(env IPONIC_MY_DOMAIN=47 "$T/bin/fd_nt" local up fleet --rl real 2>&1); rc=$?
  t_eq "local + RL 실물 → 1" 1 "$rc"
  t_has "local + RL 실물 문구" "개인 망(local)에서는 고래밥 실물 세우기를 쓸 수 없습니다" "$out"
  t_lacks "그때 up 안 불림(RL 실물)" "up --build" "$(d_log)"
  fd_reset
  t_rc "local + RL 목업 → 0" 0 env IPONIC_MY_DOMAIN=47 "$T/bin/fd_nt" local up fleet -d --rl mock
  t_has "RL mock이 env로" "IPONIC_RL=mock" "$(d_env)"
  fd_reset
  env FLEET_DS=192.168.0.252:11811 "$T/bin/fd_nt" real up fleet -d --rl real > /dev/null 2>&1
  t_has "RL real이 env로" "IPONIC_RL=real" "$(d_env)"
  fd_reset
  env IPONIC_MY_DOMAIN=47 "$T/bin/fd_nt" local up central -d > /dev/null 2>&1
  t_has "central은 RL 빈 값" "IPONIC_RL=" "$(d_env)"
  t_lacks "central은 RL off도 안 넘김" "IPONIC_RL=off" "$(d_env)"

  fd_reset
  out=$(env IPONIC_MY_DOMAIN=47 "$T/bin/fd_nt" local up fleet --fake-robots "pode2 pode3" 2>&1); rc=$?
  t_eq "local에서 pode1 실물 → 1" 1 "$rc"
  t_has "local 실물 거절 문구" "개인 망(local)에서는 실물 장치를 쓸 수 없습니다" "$out"
  t_lacks "local 실물 거절 때 up 안 불림" "up --build" "$(d_log)"

  # real
  fd_reset
  env FLEET_DS=192.168.0.252:11811 FLEET_DOMAIN_ID=6 "$T/bin/fd_nt" real up central -d > /dev/null 2>&1
  t_has "real up central 호출" "ARGS: $CF up --build -d central" "$(d_log)"
  e=$(d_env)
  t_has "real IPONIC_NET" "IPONIC_NET=real" "$e"
  t_has "real IPONIC_FLEET_DS" "IPONIC_FLEET_DS=192.168.0.252:11811" "$e"
  t_has "real IPONIC_FLEET_DOMAIN_ID" "IPONIC_FLEET_DOMAIN_ID=6" "$e"
  t_lacks "real은 IPONIC_MY_DOMAIN 안 넘김" "IPONIC_MY_DOMAIN=47" "$e"
  fd_reset
  env IPONIC_MY_DOMAIN=47 FLEET_DS=192.168.0.252:11811 "$T/bin/fd_nt" real up central -d > /dev/null 2>&1
  t_lacks "real은 IPONIC_MY_DOMAIN 안 넘김(바깥 값)" "IPONIC_MY_DOMAIN=47" "$(d_env)"
  fd_reset
  env FLEET_DS=192.168.0.252:11811 "$T/bin/fd_nt" real up central -d > /dev/null 2>&1
  t_has "FLEET_DOMAIN_ID 없으면 빈 값" "IPONIC_FLEET_DOMAIN_ID=" "$(d_env)"
  t_lacks "FLEET_DOMAIN_ID 없으면 6도 안 넣음" "IPONIC_FLEET_DOMAIN_ID=6" "$(d_env)"

  # ---- 실물 장치 확인 ----
  local RENV=(env FLEET_DS=192.168.0.252:11811)
  fd_reset
  out=$("${RENV[@]}" "$T/bin/fd_nt" real up fleet --fake-robots none --fake-arms none 2>&1 < /dev/null); rc=$?
  t_eq "실물 있고 터미널 아님 · 인자 없음 → 1" 1 "$rc"
  t_has "실물 목록 알림" "실물 장치를 움직입니다: Pode1 · Pode2 · Pode3 · 작업셀 팔(Phody) · 출고 팔(Phony)" "$out"
  t_has "터미널 안내" "터미널에서 실행하거나 운영 화면에서 켜세요" "$out"
  t_lacks "그때 up 안 불림" "up --build" "$(d_log)"

  fd_reset
  out=$("${RENV[@]}" "$T/bin/fd_nt" real up fleet --fake-robots pode3 --fake-arms arm_ship --confirmed-real-devices -d 2>&1 < /dev/null); rc=$?
  t_eq "확인 인자 있으면 진행" 0 "$rc"
  t_has "확인 인자 알림 줄" "실물 장치를 움직입니다: Pode1 · Pode2 · 작업셀 팔(Phody)" "$out"
  t_has "확인 인자 표시" "(--confirmed-real-devices 인자로 확인함)" "$out"
  t_has "그때 up 불림" "ARGS: $CF up --build -d fleet" "$(d_log)"
  t_has "그때 fake 값" "IPONIC_FAKE_ROBOTS=pode3" "$(d_env)"

  fd_reset
  out=$(FD_CONFIRMED_REAL_DEVICES=1 "${RENV[@]}" "$T/bin/fd_nt" real up fleet --fake-robots none --fake-arms none 2>&1 < /dev/null); rc=$?
  t_eq "바깥 FD_CONFIRMED_REAL_DEVICES=1로는 안 됨" 1 "$rc"

  fd_reset
  out=$("${RENV[@]}" "$T/bin/fd_nt" real up fleet --fake-robots "pode1 pode2 pode3" --fake-arms "arm_left arm_right arm_ship" --confirmed-real-devices -d 2>&1 < /dev/null); rc=$?
  t_eq "실물 없으면 인자 있어도 진행" 0 "$rc"
  t_lacks "실물 없으면 알림 없음" "실물 장치를 움직입니다" "$out"
  t_lacks "실물 없으면 확인 표시 없음" "인자로 확인함" "$out"

  fd_reset
  out=$("${RENV[@]}" "$T/bin/fd_tt" real up fleet --fake-robots none --fake-arms none -d 2>&1 <<< "y"); rc=$?
  t_eq "터미널에서 y → 진행" 0 "$rc"
  t_has "질문 문구" "실물 장치를 움직입니다: Pode1 · Pode2 · Pode3 · 작업셀 팔(Phody) · 출고 팔(Phony). 계속할까요? [y/N]" "$out"
  t_has "y면 up 불림" "up --build -d fleet" "$(d_log)"
  fd_reset
  out=$("${RENV[@]}" "$T/bin/fd_tt" real up fleet --fake-robots none --fake-arms none -d 2>&1 <<< "Y"); rc=$?
  t_eq "터미널에서 Y → 진행" 0 "$rc"
  local ans
  for ans in "n" "" "yes" "예" " y"; do
    fd_reset
    out=$("${RENV[@]}" "$T/bin/fd_tt" real up fleet --fake-robots none --fake-arms none -d 2>&1 <<< "$ans"); rc=$?
    t_eq "터미널에서 '$ans' → 취소(1)" 1 "$rc"
    t_has "'$ans' 취소 문구" "취소했습니다" "$out"
    t_lacks "'$ans' 때 up 안 불림" "up --build" "$(d_log)"
  done
  fd_reset
  out=$("${RENV[@]}" "$T/bin/fd_tt" real up fleet --fake-robots none --fake-arms none -d 2>&1 < /dev/null); rc=$?
  t_eq "입력 끝(EOF) → 취소(1)" 1 "$rc"
  fd_reset
  "${RENV[@]}" "$T/bin/fd_tt" real up fleet --fake-robots "pode1 pode2 pode3" --fake-arms "arm_left arm_right arm_ship" -d > "$T/last.out" 2>&1 < /dev/null; rc=$?
  t_eq "실물 없으면 질문 없이 진행(터미널)" 0 "$rc"
  t_lacks "실물 없으면 질문 없음" "계속할까요" "$(cat "$T/last.out")"
  fd_reset
  out=$("${RENV[@]}" "$T/bin/fd_nt" real up central -d 2>&1 < /dev/null); rc=$?
  t_eq "central은 질문 없음" 0 "$rc"

  # ---- check ----
  fd_reset
  env IPONIC_MY_DOMAIN=47 "$T/bin/fd_nt" local check > /dev/null 2>&1; rc=$?
  t_eq "local check → 0" 0 "$rc"
  t_has "check 호출 모양" "ARGS: $CF run --rm --build fleet check" "$(d_log)"
  t_eq "check는 홈 폴더 만듦" 1 "$([ -d "$HOME/.ros" ] && echo 1)"
  t_has "check env NET" "IPONIC_NET=local" "$(d_env)"
  fd_reset
  env FLEET_DS=192.168.0.252:11811 "$T/bin/fd_nt" real check > /dev/null 2>&1; rc=$?
  t_eq "real check → 0(질문 없음)" 0 "$rc"
  t_has "real check env DS" "IPONIC_FLEET_DS=192.168.0.252:11811" "$(d_env)"
  fd_reset
  env IPONIC_MY_DOMAIN=47 FAKE_RUN_RC=1 "$T/bin/fd_nt" local check > /dev/null 2>&1; rc=$?
  t_eq "check 실패 코드 그대로(1)" 1 "$rc"
  fd_reset
  env IPONIC_MY_DOMAIN=47 FAKE_RUN_RC=7 "$T/bin/fd_nt" local up central -d > /dev/null 2>&1; rc=$?
  t_eq "up 실패 코드 그대로(7)" 7 "$rc"

  # ---- down · logs ----
  fd_reset
  env "$T/bin/fd_nt" down central > /dev/null 2>&1; rc=$?
  t_eq "down central → 0" 0 "$rc"
  t_eq "down 호출: stop 다음 rm -f" "ARGS: info --format {{.OperatingSystem}} | {{json .SecurityOptions}}
ARGS: compose version
ARGS: $CF stop central
ARGS: $CF rm -f central" "$(d_log)"
  t_lacks "down 명령 안 씀" " down" "$(d_log)"
  t_has "down에도 UID" "IPONIC_UID=$(id -u)" "$(d_env)"
  t_eq "down은 홈 폴더 안 만듦" "" "$([ -e "$HOME/.ros" ] && echo 1)"
  fd_reset
  env FAKE_STOP_RC=3 "$T/bin/fd_nt" down fleet > /dev/null 2>&1; rc=$?
  t_eq "stop 실패 → 그 코드" 3 "$rc"
  t_lacks "stop 실패면 rm 안 함" "rm -f" "$(d_log)"
  fd_reset
  t_rc "logs fleet" 0 "$T/bin/fd_nt" logs fleet
  t_has "logs 호출" "ARGS: $CF logs fleet" "$(d_log)"
  t_lacks "logs는 --build 없음" "--build" "$(d_log)"
  fd_reset
  "$T/bin/fd_nt" logs central -f > /dev/null 2>&1
  t_has "logs -f 호출" "ARGS: $CF logs -f central" "$(d_log)"

  # ---- 홈 폴더 만들기 실패 ----
  fd_reset
  : > "$HOME/.ros"
  out=$(env IPONIC_MY_DOMAIN=47 "$T/bin/fd_nt" local up central -d 2>&1); rc=$?
  t_eq "홈 폴더 못 만들면 1" 1 "$rc"
  t_has "홈 폴더 알림" "만들지 못했습니다" "$out"
  t_lacks "그때 up 안 불림" "up --build" "$(d_log)"
  rm -f "$HOME/.ros"

  # ---- 신호 ----
  fd_sig_case "TERM" TERM 143 40
  fd_sig_case "INT" INT 130 40
  # ---- 파일 ----
  t_rc "fleet_docker.sh 실행 권한" 0 test -x "$FD"
  t_rc "bash -n" 0 bash -n "$FD"
  t_eq "직접 실행해도 틀린 인자는 2" 2 "$(PATH="$T/bin:$PATH" bash "$FD" 2>/dev/null; echo $?)"
}

# entrypoint.sh 함수 시험: 따로 된 bash에서 source(맨 끝 ep_main은 source일 때 안 불림)
ep_call() { bash -c 'source "$ROOT/docker/fleet/entrypoint.sh" || exit 99; "$@"' _ "$@"; }

sec_entrypoint() {
  # 실물 Pode(가짜 목록에 없는 Pode) → 도킹 노드 · 영상 받기
  t_eq "도킹 노드: 모두 가짜면 없음" "" "$(IPONIC_FAKE_ROBOTS="pode1 pode2 pode3" ep_call ep_dock_robots)"
  t_eq "도킹 노드: 값 없으면 기본(모두 가짜)" "" "$(ep_call ep_dock_robots)"
  t_eq "도킹 노드: none이면 셋 다" "pode1 pode2 pode3" "$(IPONIC_FAKE_ROBOTS=none ep_call ep_dock_robots)"
  t_eq "도킹 노드: pode2만 가짜" "pode1 pode3" "$(IPONIC_FAKE_ROBOTS=pode2 ep_call ep_dock_robots)"
  t_eq "도킹 노드: pode1 · pode3 가짜" "pode2" "$(IPONIC_FAKE_ROBOTS="pode3 pode1" ep_call ep_dock_robots)"
  # fleet launch 인자(한 줄에 하나)
  # 실물 Pode가 없으면 dock_node_robots 줄을 내지 않음(ros2 launch는 "이름:="처럼 값이 빈 인자를 거절)
  t_eq "fleet 인자: 모두 가짜(기본)" "with_estop:=false
fake_robots:=pode1 pode2 pode3
fake_arms:=arm_left arm_right arm_ship" "$(ep_call ep_fleet_args)"
  t_eq "fleet 인자: 모두 가짜(명시)" "with_estop:=false
fake_robots:=pode1 pode2 pode3
fake_arms:=none" "$(IPONIC_FAKE_ROBOTS="pode1 pode2 pode3" IPONIC_FAKE_ARMS=none ep_call ep_fleet_args)"
  t_eq "fleet 인자: 실물 pode1 · pode3" "with_estop:=false
fake_robots:=pode2
fake_arms:=none
dock_node_robots:=pode1 pode3" "$(IPONIC_FAKE_ROBOTS=pode2 IPONIC_FAKE_ARMS=none ep_call ep_fleet_args)"
  t_eq "fleet 인자: 모두 실물" "with_estop:=false
fake_robots:=none
fake_arms:=none
dock_node_robots:=pode1 pode2 pode3" "$(IPONIC_FAKE_ROBOTS=none IPONIC_FAKE_ARMS=none ep_call ep_fleet_args)"
  # 고래밥(RL): 목업은 RL 설정 파일, 실물은 그에 더해 가짜 출고 팔의 세우기를 끔(설계 2026-12-25 4-1)
  t_eq "fleet 인자: RL off" "with_estop:=false
fake_robots:=pode1 pode2 pode3
fake_arms:=arm_left arm_right arm_ship" "$(IPONIC_RL=off ep_call ep_fleet_args)"
  t_eq "fleet 인자: RL mock" "with_estop:=false
fake_robots:=pode1 pode2 pode3
fake_arms:=arm_left arm_right arm_ship
params_file:=/tmp/fleet_params_rl.yaml" "$(IPONIC_RL=mock ep_call ep_fleet_args)"
  t_eq "fleet 인자: RL real" "with_estop:=false
fake_robots:=pode1 pode2 pode3
fake_arms:=arm_left arm_right arm_ship
params_file:=/tmp/fleet_params_rl.yaml
fake_stand_box:=false" "$(IPONIC_RL=real ep_call ep_fleet_args)"
  t_rc "RL 값 off · mock · real · 빈 값 통과" 0 bash -c 'for v in off mock real ""; do IPONIC_RL=$v; source "$ROOT/docker/fleet/entrypoint.sh" && ep_check_rl || exit 1; done'
  t_rc "RL 값 on 거절" 1 env IPONIC_RL=on bash -c 'source "$ROOT/docker/fleet/entrypoint.sh" && ep_check_rl 2>/dev/null'
  t_has "RL 값 거절 문구" "IPONIC_RL은 off · mock · real 중 하나여야 합니다" "$(IPONIC_RL='a;b' ep_call ep_check_rl 2>&1)"
  # RL 설정 파일: 원본의 stand_enabled: false 한 줄만 true로
  local rp="$T/rlp" got
  mkdir -p "$rp/pc/fleet_core/fleet_core/data"
  printf 'a: 1\nstand_enabled: false  # RL\nb: 2\n' > "$rp/pc/fleet_core/fleet_core/data/fleet_params.yaml"
  t_rc "RL 설정 만들기 → 0" 0 ep_call ep_rl_params "$rp" "$T/rl_out.yaml"
  got=$(cat "$T/rl_out.yaml" 2>/dev/null)
  t_eq "RL 설정: 그 줄만 true" "a: 1
stand_enabled: true  # RL
b: 2" "$got"
  printf 'a: 1\n' > "$rp/pc/fleet_core/fleet_core/data/fleet_params.yaml"
  t_rc "원본에 줄 없음 → 1" 1 ep_call ep_rl_params "$rp" "$T/rl_out2.yaml"
  t_has "줄 없음 문구" "stand_enabled: false 줄이 하나가 아닙니다" "$(ep_call ep_rl_params "$rp" "$T/rl_out2.yaml" 2>&1)"
  printf 'stand_enabled: false\nstand_enabled: false\n' > "$rp/pc/fleet_core/fleet_core/data/fleet_params.yaml"
  t_rc "원본에 줄 둘 → 1" 1 ep_call ep_rl_params "$rp" "$T/rl_out3.yaml"
  t_rc "원본 파일 없음 → 1" 1 ep_call ep_rl_params "$T/nowhere" "$T/rl_out4.yaml"
  t_has "실제 원본에 줄 하나" "1" "$(grep -c '^stand_enabled: false' "$ROOT/pc/fleet_core/fleet_core/data/fleet_params.yaml")"
  t_has "fleet은 RL이면 설정 파일을 만든 뒤 launch" 'ep_rl_params "$repo" "$EP_RL_PARAMS"' "$(cat "$ROOT/docker/fleet/entrypoint.sh")"
  t_has "compose가 IPONIC_RL을 넘김" 'IPONIC_RL: ${IPONIC_RL:-}' "$(cat "$ROOT/docker/fleet/compose.yaml")"
  t_has "fleet은 ep_fleet_args로 launch" 'estop_it.launch.py "${args[@]}"' "$(cat "$ROOT/docker/fleet/entrypoint.sh")"
  # ros2 launch 인자 해석기에 실제로 넣어 봄(호스트에 ROS Jazzy가 있을 때만)
  local fr out
  if [ -r /opt/ros/jazzy/setup.bash ]; then
    for fr in "pode1 pode2 pode3" "pode2" "none" ""; do
      out=$(IPONIC_FAKE_ROBOTS="$fr" ep_call ep_fleet_args | bash -c 'source /opt/ros/jazzy/setup.bash >/dev/null 2>&1
        python3 -c "import sys; from ros2launch.api.api import parse_launch_arguments as p; r = p(sys.stdin.read().splitlines()); print(len(r), *[k for k, _ in r if k == \"with_estop\"])"' 2>&1)
      t_eq "launch 인자 해석 통과(가짜 '$fr')" 1 "$([[ $out =~ ^[34]\ with_estop$ ]] && echo 1 || echo "$out")"
    done
  else
    t_rec SKIP "launch 인자 해석(ROS Jazzy 없음)"
  fi

  # 이미지: 실물 도킹 · 영상 받기에 드는 것
  local dtxt ig
  dtxt=$(cat "$ROOT/docker/fleet/Dockerfile")
  ig=$(cat "$ROOT/.dockerignore")
  local w
  for w in "COPY pode/pode_dock pode/pode_dock" "COPY pode/pode_vision pode/pode_vision" \
           "COPY config/robots.yaml config/robots.yaml" "gstreamer1.0-plugins-good" \
           "gstreamer1.0-plugins-bad" "gstreamer1.0-libav"; do
    t_has "Dockerfile: $w" "$w" "$dtxt"
  done
  t_has "Dockerfile: colcon에 pode_dock · pode_vision" "fake_robots iponic_bringup pode_dock pode_vision" "$dtxt"
  t_has "Dockerfile: rosdep에 pode_dock · pode_vision" "pode/pode_dock pode/pode_vision" "$dtxt"
  # pode_vision이 exec 의존으로 적은 저장소 안 podeamr(기본 YOLO 모델). 빠지면 rosdep이 키를 못 찾아 빌드 실패
  for w in "COPY pode/podeamr/package.xml pode/podeamr/package.xml" "COPY pode/podeamr pode/podeamr"; do
    t_has "Dockerfile: $w" "$w" "$dtxt"
  done
  t_has "Dockerfile: rosdep에 podeamr" "pode/pode_dock pode/pode_vision pode/podeamr" "$dtxt"
  t_has "Dockerfile: colcon에 podeamr" "pode_dock pode_vision podeamr" "$dtxt"
  for w in '!pode/pode_dock' '!pode/pode_vision' '!pode/podeamr' '!config/robots.yaml'; do
    t_has ".dockerignore: $w" "$w" "$ig"
  done
  # Dockerfile의 COPY 원본이 모두 fleet_docker.sh FD_IMAGE_PATHS(커밋 표시 +dirty 대상) 안에 있음
  local paths src miss=
  paths=$(bash -c 'source "$FD" >/dev/null 2>&1; printf "%s\n" "${FD_IMAGE_PATHS[@]}"')
  for src in $(awk '$1 == "COPY" { print $2 }' "$ROOT/docker/fleet/Dockerfile"); do
    printf '%s\n' "$paths" | awk -v s="$src" '$0 == s || index(s, $0 "/") == 1 { f = 1 } END { exit !f }' || miss="$miss $src"
  done
  t_eq "FD_IMAGE_PATHS가 COPY 원본을 모두 덮음" "" "$miss"
  # rosdep에 넘기는 패키지가 기대는 저장소 안 패키지는 모두 함께 넘기거나 skip-keys에 있음
  # (없으면 rosdep이 키를 못 찾아 이미지 빌드가 실패한다. #110 podeamr, #124 pode_tray_filter)
  local froms skips repo dep pkgdir lost=
  froms=$(sed -n '/--from-paths/,/-t buildtool/p' "$ROOT/docker/fleet/Dockerfile" | tr ' \\' '\n\n' | grep -E '^[a-z_]+/[a-z_]+$')
  skips=$(sed -n 's/.*--skip-keys "\([^"]*\)".*/\1/p' "$ROOT/docker/fleet/Dockerfile")
  repo=$(cd "$ROOT" && git ls-files '*package.xml' | xargs -r sed -n 's:.*<name>\(.*\)</name>.*:\1:p' | sort -u)
  for pkgdir in $froms; do
    for dep in $(sed -n 's:.*<[a-z_]*depend>\([^<]*\)</[a-z_]*depend>.*:\1:p' "$ROOT/$pkgdir/package.xml"); do
      printf '%s\n' "$repo" | grep -qx "$dep" || continue
      printf '%s\n' "$froms" | grep -q "/$dep\$" && continue
      printf ' %s ' "$skips" | grep -q " $dep " && continue
      lost="$lost $pkgdir:$dep"
    done
  done
  t_eq "저장소 안 의존은 rosdep 경로나 skip-keys에 있음" "" "$lost"
}

# 신호 시험: 뒤에서 sigrun fd_call fd_main local up central(앞에서)을 띄우고 가짜 compose가 잠들면 SIG를 보낸다
fd_sig_case() {
  local name=$1 sig=$2 want=$3 maxs=$4 pid i rc t0 t1 ms cpid
  fd_reset
  env IPONIC_MY_DOMAIN=47 FAKE_COMPOSE_SLEEP=30 sigrun fd_call fd_main local up central < /dev/null > "$T/sig.out" 2>&1 &
  pid=$!
  echo "$pid" >> "$T/bg.pids"
  for ((i = 0; i < 100; i++)); do
    [ -s "$T/compose.pid" ] && break
    kill -0 "$pid" 2>/dev/null || break
    sleep 0.1
  done
  if [ ! -s "$T/compose.pid" ]; then
    kill -KILL -- "-$pid" 2>/dev/null; timeout 5 tail --pid="$pid" -f /dev/null; wait "$pid" 2>/dev/null
    t_rec FAIL "신호 $name (가짜 compose가 뜨지 않음 · 출력 '$(t_one "$(head -c 300 "$T/sig.out")")')"
    return 0
  fi
  cpid=$(cat "$T/compose.pid")
  t0=${EPOCHREALTIME/./}
  kill -s "$sig" "$pid"
  timeout $((maxs + 15)) tail --pid="$pid" -f /dev/null
  t1=${EPOCHREALTIME/./}
  kill -KILL -- "-$pid" 2>/dev/null
  wait "$pid"; rc=$?
  sed -i "/^$pid\$/d" "$T/bg.pids"
  ms=$(( (t1 - t0) / 1000 ))
  t_eq "신호 $name: 종료 코드" "$want" "$rc"
  if [ "$ms" -le $((maxs * 1000)) ]; then t_rec PASS "신호 $name: ${maxs}초 안에 끝남"
  else t_rec FAIL "신호 $name: ${maxs}초 안에 끝남 (실제 ${ms}ms)"; fi
  if kill -0 "$cpid" 2>/dev/null; then t_rec FAIL "신호 $name: 가짜 compose 남음 (PID $cpid)"; kill -KILL "$cpid" 2>/dev/null
  else t_rec PASS "신호 $name: 가짜 compose 없음"; fi
  return 0
}

# ======================================================================
# 실행
make_fakes
for _sec in sec_fleet_docker sec_entrypoint; do
  if declare -F "$_sec" > /dev/null; then "$_sec"; fi
done

_pass=$(grep -c '^PASS ' "$T/results")
_fail=$(grep -c '^FAIL ' "$T/results")
_skip=$(grep -c '^SKIP ' "$T/results")
grep '^SKIP ' "$T/results"
echo "통과 $_pass · 실패 $_fail · 건너뜀 $_skip"
[ "$_fail" -eq 0 ]
