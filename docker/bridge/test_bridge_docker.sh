#!/usr/bin/env bash
# 브리지 컨테이너 실행 틀의 셸 시험 (docker 데몬 없이 돎, bats 쓰지 않음).
#   bash docker/bridge/test_bridge_docker.sh
# 마지막 줄 "통과 N · 실패 M · 건너뜀 K". M > 0이면 종료 1.
#
# ---- 시험 틀 (다음 묶음도 이것을 씀) ----
# 실행기 ($T/bin, PATH 맨 앞)
#   ep_call 함수 [인자…]   docker/bridge/entrypoint.sh를 source한 따로 된 bash에서 함수를 부름.
#                          source가 실패하면 종료 99. 여러 함수를 이어 부를 때: ep_call eval 'a && b'
#   bd_call 함수 [인자…]   tools/run/bridge_docker.sh로 같은 일을 함.
#   sigrun 명령 [인자…]    INT · QUIT · TERM을 기본 처리로 되돌리고 setsid한 뒤 exec (신호 시험용)
#   python                 가짜. 부를 때마다 $T/python.log에 "ARGV: …"와 "DSN=… URL=…" 두 줄.
#                          service_bridge.tools.check_db면 FAKE_CHECK_FAIL_DSN · FAKE_CHECK_SLEEP ·
#                          FAKE_CHECK_IGNORE_TERM · FAKE_CHECK_RC를 따름(아래 make_fakes).
#                          service_bridge.main이면 PID를 $T/main.pid에, FAKE_MAIN_SLEEP(초)만큼 기다린 뒤
#                          FAKE_MAIN_RC(기본 0)로 끝남. 기다리는 중 TERM을 받으면 $T/main.term에 적고 143
#   $T/eprepo              시험용 IPONIC_REPO. install/estop/lib/estop/estop_node는 가짜 비상정지 노드:
#                          $T/estop.log에 "ARGV: …", PID를 $T/estop.pid에. FAKE_ESTOP_SLEEP(초, 기본 30) 뒤
#                          FAKE_ESTOP_RC(기본 0). TERM을 받으면 $T/estop.term에 적고 143
#                          (FAKE_ESTOP_IGNORE_TERM=1이면 적기만 하고 계속 기다림)
#   docker                 가짜. 부를 때마다 $T/docker.log에 "ARGS: $*", $T/docker.env에 "## ARGS: $*"와
#                          env의 IPONIC_* · PG* 줄(정렬)을 덧붙임. 받는 모양 밖이면 "UNEXPECTED: $*"를 log에
#                          남기고 97. 받는 모양과 조종 값:
#                            info --format '{{.OperatingSystem}} | {{json .SecurityOptions}}'
#                                 → $FAKE_DOCKER_INFO 출력(기본 Ubuntu · apparmor · seccomp), 종료 FAKE_INFO_RC
#                            compose version → 종료 FAKE_COMPOSE_RC
#                            inspect -f <마운트 틀> iponic-bridge-bridge-1 → $FAKE_RUNNING_PG_DIR (없으면 1)
#                            ps -q --filter label=com.docker.compose.project=iponic-bridge
#                                 → $FAKE_PS_IDS를 한 줄에 하나씩, 종료 FAKE_PS_RC
#                            inspect -f <마운트 틀> <FAKE_PS_IDS의 id들> → id마다 $FAKE_INUSE_DIR 한 줄
#                                 (값이 @IPONIC_PG_DIR이면 부른 쪽의 IPONIC_PG_DIR, @IPONIC_PG_DIR_REAL이면
#                                 그 경로의 링크를 푼 것 = docker가 보일 수 있는 실제 경로)
#                            compose -p iponic-bridge -f $ROOT/docker/bridge/compose.yaml <up|run|down|logs> …
#                                 → $IPONIC_PG_DIR의 두 파일 내용을 $T/pgdir.seen에, 자기 SigIgn을
#                                 $T/compose.sigign에, 자기 표준 입력(readlink /proc/$$/fd/0)을
#                                 $T/compose.stdin에, 그때 ~/.ros가 있었는지(yes · no)를 $T/compose.ros에. down은 종료 FAKE_DOWN_RC, 그 밖은 FAKE_RUN_RC.
#                                 up · run에 FAKE_COMPOSE_SLEEP(초)이 있으면 PID를 $T/compose.pid에 쓰고
#                                 그만큼 기다림. 받은 INT · TERM을 $T/signals에 한 줄씩. INT 한 번이면
#                                 1초 뒤 0(두 번째 INT는 130), TERM이면 143(FAKE_COMPOSE_IGNORE_TERM=1이면
#                                 적기만 하고 계속 기다림)
#   ss                     가짜. 인자가 정확히 -ltnH "sport = :$FAKE_SS_PORT"면 $FAKE_SS_OUT 출력(비면 없음),
#                          종료 FAKE_SS_RC. 아니면 97. 부를 때마다 $T/ss.log에 "ARGS: $*"
# 결과 돕기 (모두 늘 0을 돌려줌. 결과는 $T/results에 "PASS 이름" · "FAIL 이름 (…)" · "SKIP 이름 (…)")
#   t_eq    이름 기대 실제
#   t_has   이름 바늘 건초        건초에 바늘(고정 문자열)이 있어야 함
#   t_lacks 이름 바늘 건초        없어야 함
#   t_rc    이름 기대코드 명령…   명령의 종료 코드 비교. 출력은 $T/last.out. 실제 99이고 기대가 99가
#                                 아니면 "FAIL 이름 (source 실패)"
#   t_skip  이름 까닭
#   t_case  이름 '본문'           본문을 하위 셸에서 eval. 0이 아닌 코드로 끝났거나 결과 줄을 하나도
#                                 남기지 않았으면 "FAIL 이름 (중단)"
#   py_reset / py_log             $T/python.log(와 가짜 비상정지 · 브리지 기록) 지우기 / python.log 읽기
#   es_log                        $T/estop.log 읽기 (없으면 빈 글)
#   pid_alive 파일                PID 파일의 프로세스가 남았으면 0
#   bd_reset                      bridge_docker.sh 시험 한 경우 전: 가짜 기록 · 접속 폴더 · ~/iponic_logs를
#                                 지우고 모의 ~/.pg_service.conf · ~/.pgpass를 새로 씀(bd_fix)
#   d_log / d_env                 $T/docker.log / $T/docker.env 읽기
#   pg_dirs / pg_dir_used         남은 접속 폴더 목록 / 가짜 compose가 받은 IPONIC_PG_DIR
#   new_pg_dir                    무늬에 맞는 접속 폴더 하나(앞서 띄운 컨테이너의 폴더 흉내)
#   bd_sig_case 이름 pid|group SIG 기대코드 최대초 [env…]   bd_main local tool order 신호 시험
# 묶음: sec_entrypoint · sec_bridge_docker · sec_image_files. 새 묶음 함수는 파일 끝 "실행" 줄 위에 더함.
# 가짜 명령을 조종하는 FAKE_* 값은 경우마다 env FAKE_…=… 명령으로 넘긴다.

set -u

T=$(mktemp -d)
ROOT=$(git -C "$(dirname "$(readlink -f "$0")")" rev-parse --show-toplevel)

# 뒤에서 띄운 것이 남지 않게: 기록한 PID와 가짜 check_db가 남긴 PID를 끈다
t_cleanup() {
  local p
  for p in $(cat "$T/bg.pids" "$T/check.pid" 2>/dev/null); do
    kill -KILL "$p" 2>/dev/null
  done
  rm -rf -- "$T"
}
trap t_cleanup EXIT

# 사용자 셸에서 새어 들어오는 값을 지운다
# shellcheck disable=SC2046
unset ${!IPONIC_@} ${!FLEET_@} ROS_DOMAIN_ID ROS_DISCOVERY_SERVER ROS_AUTOMATIC_DISCOVERY_RANGE \
  ROS_SUPER_CLIENT PGSERVICEFILE PGPASSFILE

REAL_DOCKER=$(command -v docker || true)   # Task 3에서 씀
export REAL_DOCKER

mkdir -p "$T/bin" "$T/home" "$T/run"
chmod 700 "$T/run"
export HOME="$T/home"
export XDG_RUNTIME_DIR="$T/run"
export PATH="$T/bin:$PATH"
export T ROOT
export EP="$ROOT/docker/bridge/entrypoint.sh"
export BD="$ROOT/tools/run/bridge_docker.sh"
: > "$T/results"

# ---- 실행기 · 가짜 명령 ----
make_fakes() {
  cat > "$T/bin/ep_call" <<'EOF'
#!/bin/bash
source "$EP" || exit 99
"$@"
EOF
  cat > "$T/bin/bd_call" <<'EOF'
#!/bin/bash
source "$BD" || exit 99
"$@"
EOF
  cat > "$T/bin/sigrun" <<'EOF'
#!/usr/bin/python3
import os, signal, sys
for s in (signal.SIGINT, signal.SIGQUIT, signal.SIGTERM): signal.signal(s, signal.SIG_DFL)
os.setsid(); os.execvp(sys.argv[1], sys.argv[1:])
EOF
  cat > "$T/bin/python" <<'EOF'
#!/bin/bash
# 가짜 python: 부른 모양을 남기고, check_db면 FAKE_* 값대로 끝난다
{ printf 'ARGV: %s\n' "$*"; printf 'DSN=%s URL=%s\n' "${IPONIC_DB_DSN:-}" "${IPONIC_WEB_URL:-}"; } >> "$T/python.log"
if [ "${2:-}" = service_bridge.tools.check_db ]; then
  if [ -n "${FAKE_CHECK_FAIL_DSN:-}" ] && [ "${IPONIC_DB_DSN:-}" = "$FAKE_CHECK_FAIL_DSN" ]; then exit 1; fi
  if [ -n "${FAKE_CHECK_SLEEP:-}" ]; then
    sed -n 's/^SigIgn:[[:space:]]*//p' "/proc/$$/status" > "$T/check.sigign"
    if [ "${FAKE_CHECK_IGNORE_TERM:-}" = 1 ]; then trap '' TERM; fi
    echo "$$" > "$T/check.pid.tmp" && mv "$T/check.pid.tmp" "$T/check.pid"
    exec sleep "$FAKE_CHECK_SLEEP"
  fi
  exit "${FAKE_CHECK_RC:-0}"
fi
if [ "${2:-}" = service_bridge.main ]; then
  [ -n "${FAKE_MAIN_SLEEP:-}" ] && trap 'echo TERM >> "$T/main.term"; exit 143' TERM
  echo "$$" > "$T/main.pid.tmp" && mv "$T/main.pid.tmp" "$T/main.pid"
  if [ -n "${FAKE_MAIN_SLEEP:-}" ]; then
    exec 3<> "$T/never.fifo"
    left=$((FAKE_MAIN_SLEEP * 5))
    while [ "$left" -gt 0 ]; do read -r -t 0.2 -u 3 _; left=$((left - 1)); done
  fi
  exit "${FAKE_MAIN_RC:-0}"
fi
exit 0
EOF
  mkdir -p "$T/eprepo/install/estop/lib/estop"
  cat > "$T/eprepo/install/estop/lib/estop/estop_node" <<'EOF'
#!/bin/bash
# 가짜 비상정지 노드: 부른 인자를 남기고 FAKE_ESTOP_SLEEP(초, 기본 30) 뒤 FAKE_ESTOP_RC로 끝난다.
# TERM을 받으면 $T/estop.term에 적고 143(FAKE_ESTOP_IGNORE_TERM=1이면 적기만 하고 계속 기다림)
if [ "${FAKE_ESTOP_IGNORE_TERM:-}" = 1 ]; then trap 'echo TERM >> "$T/estop.term"' TERM
else trap 'echo TERM >> "$T/estop.term"; exit 143' TERM; fi
printf 'ARGV: %s\n' "$*" >> "$T/estop.log"
echo "$$" > "$T/estop.pid.tmp" && mv "$T/estop.pid.tmp" "$T/estop.pid"
exec 3<> "$T/never.fifo"
left=$((${FAKE_ESTOP_SLEEP:-30} * 5))
while [ "$left" -gt 0 ]; do read -r -t 0.2 -u 3 _; left=$((left - 1)); done
exit "${FAKE_ESTOP_RC:-0}"
EOF
  chmod 755 "$T/eprepo/install/estop/lib/estop/estop_node"
  [ -p "$T/never.fifo" ] || mkfifo "$T/never.fifo"
  cat > "$T/bin/docker" <<'EOF'
#!/bin/bash
# 가짜 docker: 받는 모양만 처리한다 (시험 틀 머리 주석)
printf 'ARGS: %s\n' "$*" >> "$T/docker.log"
{ printf '## ARGS: %s\n' "$*"; env | grep -E '^(IPONIC_|PG)' | sort; } >> "$T/docker.env"
FMT='{{range .Mounts}}{{if eq .Destination "/run/pg"}}{{.Source}}{{end}}{{end}}'
unexpected() { printf 'UNEXPECTED: %s\n' "$*" >> "$T/docker.log"; exit 97; }
case ${1:-} in
  info)
    [ "$#" -eq 3 ] && [ "$2" = --format ] && [ "$3" = '{{.OperatingSystem}} | {{json .SecurityOptions}}' ] || unexpected "$@"
    if [ "${FAKE_INFO_RC:-0}" != 0 ]; then echo "Cannot connect to the Docker daemon" >&2; exit "$FAKE_INFO_RC"; fi
    printf '%s\n' "${FAKE_DOCKER_INFO:-Ubuntu 24.04.5 LTS | [\"name=apparmor\",\"name=seccomp,profile=builtin\"]}"
    exit 0 ;;
  ps)
    [ "$*" = "ps -q --filter label=com.docker.compose.project=iponic-bridge" ] || unexpected "$@"
    for id in ${FAKE_PS_IDS:-}; do printf '%s\n' "$id"; done
    exit "${FAKE_PS_RC:-0}" ;;
  inspect)
    [ "${2:-}" = -f ] && [ "${3:-}" = "$FMT" ] && [ "$#" -ge 4 ] || unexpected "$@"
    shift 3
    if [ "$*" = iponic-bridge-bridge-1 ]; then
      [ -n "${FAKE_RUNNING_PG_DIR:-}" ] || { echo "Error: No such object: iponic-bridge-bridge-1" >&2; exit 1; }
      printf '%s\n' "$FAKE_RUNNING_PG_DIR"; exit 0
    fi
    read -r -a want <<< "${FAKE_PS_IDS:-}"
    [ "$*" = "${want[*]}" ] || unexpected inspect -f "$FMT" "$@"
    dir=${FAKE_INUSE_DIR:-}
    [ "$dir" = @IPONIC_PG_DIR ] && dir=${IPONIC_PG_DIR:-}
    [ "$dir" = @IPONIC_PG_DIR_REAL ] && dir=$(readlink -f -- "${IPONIC_PG_DIR:-}")
    for id in "$@"; do printf '%s\n' "$dir"; done
    exit 0 ;;
  compose)
    if [ "$*" = "compose version" ]; then
      echo "Docker Compose version v2.40.0"; exit "${FAKE_COMPOSE_RC:-0}"
    fi
    [ "${2:-}" = -p ] && [ "${3:-}" = iponic-bridge ] && [ "${4:-}" = -f ] \
      && [ "${5:-}" = "$ROOT/docker/bridge/compose.yaml" ] || unexpected "$@"
    sub=${6:-}
    case $sub in up|run|down|logs) ;; *) unexpected "$@" ;; esac
    sed -n 's/^SigIgn:[[:space:]]*//p' "/proc/$$/status" > "$T/compose.sigign"
    readlink "/proc/$$/fd/0" > "$T/compose.stdin"
    if [ -d "$HOME/.ros" ]; then echo yes > "$T/compose.ros"; else echo no > "$T/compose.ros"; fi
    cat "${IPONIC_PG_DIR:-/nonexistent}/pg_service.conf" "${IPONIC_PG_DIR:-/nonexistent}/pgpass" > "$T/pgdir.seen" 2>/dev/null
    [ "$sub" = down ] && exit "${FAKE_DOWN_RC:-0}"
    if [ -n "${FAKE_COMPOSE_SLEEP:-}" ] && [ "$sub" != logs ]; then
      # read -t는 내장 명령이라 신호에 곧바로 깨고, 자식 프로세스를 남기지 않는다
      [ -p "$T/never.fifo" ] || mkfifo "$T/never.fifo" 2>/dev/null
      exec 3<> "$T/never.fifo"
      ints=0 left=$((FAKE_COMPOSE_SLEEP * 5))
      trap 'echo INT >> "$T/signals"; ints=$((ints + 1)); [ "$ints" -ge 2 ] && exit 130; left=5' INT
      if [ "${FAKE_COMPOSE_IGNORE_TERM:-}" = 1 ]; then trap 'echo TERM >> "$T/signals"' TERM
      else trap 'echo TERM >> "$T/signals"; exit 143' TERM; fi
      echo "$$" > "$T/compose.pid.tmp" && mv "$T/compose.pid.tmp" "$T/compose.pid"
      while [ "$left" -gt 0 ]; do
        read -r -t 0.2 -u 3 _
        left=$((left - 1))
      done
      [ "$ints" -ge 1 ] && exit 0
    fi
    exit "${FAKE_RUN_RC:-0}" ;;
esac
unexpected "$@"
EOF
  cat > "$T/bin/ss" <<'EOF'
#!/bin/bash
# 가짜 ss: 웹 포트 점유 검사 모양만 받는다
printf 'ARGS: %s\n' "$*" >> "$T/ss.log"
if [ "$#" -eq 2 ] && [ "$1" = -ltnH ] && [ "$2" = "sport = :${FAKE_SS_PORT:-}" ]; then
  [ -n "${FAKE_SS_OUT:-}" ] && printf '%s\n' "$FAKE_SS_OUT"
  exit "${FAKE_SS_RC:-0}"
fi
exit 97
EOF
  chmod 755 "$T/bin/ep_call" "$T/bin/bd_call" "$T/bin/sigrun" "$T/bin/python" "$T/bin/docker" "$T/bin/ss"
}

# ---- 결과 돕기 ----
t_rec() { printf '%s\n' "$*" >> "$T/results"; case $1 in FAIL) printf '%s\n' "$*" ;; esac; }
t_one() { local v=${1//$'\n'/⏎}; printf '%s' "$v"; }   # 여러 줄 값을 한 줄로 보임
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
t_skip() { t_rec SKIP "$1 ($2)"; return 0; }
t_case() {
  local name=$1 body=$2 before after rc
  before=$(wc -l < "$T/results")
  ( eval "$body" ); rc=$?
  after=$(wc -l < "$T/results")
  if [ "$rc" != 0 ] || [ "$after" = "$before" ]; then t_rec FAIL "$name (중단)"; fi
  return 0
}
py_reset() { rm -f -- "$T/python.log" "$T/estop.log" "$T/estop.term" "$T/estop.pid" "$T/main.term" "$T/main.pid"; }
py_log() { cat -- "$T/python.log" 2>/dev/null; }
es_log() { cat -- "$T/estop.log" 2>/dev/null; }
# PID 파일($1)의 프로세스가 남았으면 0
pid_alive() { [ -s "$1" ] && kill -0 "$(cat "$1")" 2>/dev/null; }

# 신호 시험: 뒤에서 sigrun ep_call ep_run_bridge를 띄우고 가짜 check_db가 잠들면 SIG를 보낸다.
#   sig_case 이름 SIG 기대코드 최대초 [env 값…]
sig_case() {
  local name=$1 sig=$2 want=$3 maxs=$4 pid i rc t0 t1 ms cpid; shift 4
  rm -f -- "$T/check.pid" "$T/check.sigign" "$T/sig.ms"; py_reset
  env IPONIC_MODE=NORMAL IPONIC_DB_DSN=service=ifp_test IPONIC_REPO="$T/eprepo" FAKE_CHECK_SLEEP=30 "$@" \
    sigrun ep_call ep_run_bridge > "$T/sig.out" 2>&1 &
  pid=$!
  echo "$pid" >> "$T/bg.pids"
  for ((i = 0; i < 100; i++)); do
    [ -s "$T/check.pid" ] && break
    kill -0 "$pid" 2>/dev/null || break
    sleep 0.1
  done
  if [ ! -s "$T/check.pid" ]; then
    kill -KILL "$pid" 2>/dev/null; wait "$pid" 2>/dev/null
    t_rec FAIL "$name (가짜 check_db가 뜨지 않음 · 출력 '$(t_one "$(head -c 300 "$T/sig.out")")')"
    return 0
  fi
  cpid=$(cat "$T/check.pid")
  t0=${EPOCHREALTIME/./}
  kill -s "$sig" "$pid"
  timeout 30 tail --pid="$pid" -f /dev/null
  wait "$pid"; rc=$?
  t1=${EPOCHREALTIME/./}
  ms=$(( (t1 - t0) / 1000 ))
  t_eq "$name: 종료 코드" "$want" "$rc"
  if [ "$ms" -le $((maxs * 1000)) ]; then t_rec PASS "$name: ${maxs}초 안에 끝남"
  else t_rec FAIL "$name: ${maxs}초 안에 끝남 (실제 ${ms}ms)"; fi
  if kill -0 "$cpid" 2>/dev/null; then t_rec FAIL "$name: 자식 남음 (PID $cpid)"; kill -KILL "$cpid" 2>/dev/null
  else t_rec PASS "$name: 자식 없음"; fi
  t_lacks "$name: main 안 부름" "service_bridge.main" "$(py_log)"
  t_eq "$name: 비상정지 안 부름" "" "$(es_log)"
  echo "$ms" > "$T/sig.ms"
  return 0
}

# 신호 시험(비상정지 + 브리지): 뒤에서 sigrun ep_call ep_run_bridge를 띄우고 가짜 비상정지 · 브리지가
# 둘 다 뜨면 SIG를 보낸다. 시간은 $T/sig.ms에.
#   pair_sig_case 이름 SIG 기대코드 최대초 [env 값…]
pair_sig_case() {
  local name=$1 sig=$2 want=$3 maxs=$4 pid i rc t0 t1 ms; shift 4
  py_reset; rm -f -- "$T/sig.ms"
  env IPONIC_MODE=NORMAL IPONIC_DB_DSN=service=ifp_test IPONIC_REPO="$T/eprepo" FAKE_MAIN_SLEEP=30 "$@" \
    sigrun ep_call ep_run_bridge > "$T/sig.out" 2>&1 &
  pid=$!
  echo "$pid" >> "$T/bg.pids"
  for ((i = 0; i < 100; i++)); do
    [ -s "$T/estop.pid" ] && [ -s "$T/main.pid" ] && break
    kill -0 "$pid" 2>/dev/null || break
    sleep 0.1
  done
  if ! { [ -s "$T/estop.pid" ] && [ -s "$T/main.pid" ]; }; then
    kill -KILL "$pid" 2>/dev/null; wait "$pid" 2>/dev/null
    t_rec FAIL "$name (가짜 비상정지 · 브리지가 뜨지 않음 · 출력 '$(t_one "$(head -c 300 "$T/sig.out")")')"
    return 0
  fi
  cat "$T/estop.pid" "$T/main.pid" >> "$T/bg.pids"
  t0=${EPOCHREALTIME/./}
  kill -s "$sig" "$pid"
  timeout 30 tail --pid="$pid" -f /dev/null
  wait "$pid"; rc=$?
  t1=${EPOCHREALTIME/./}
  ms=$(( (t1 - t0) / 1000 ))
  t_eq "$name: 종료 코드" "$want" "$rc"
  if [ "$ms" -le $((maxs * 1000)) ]; then t_rec PASS "$name: ${maxs}초 안에 끝남"
  else t_rec FAIL "$name: ${maxs}초 안에 끝남 (실제 ${ms}ms)"; fi
  if pid_alive "$T/estop.pid"; then t_rec FAIL "$name: 비상정지 남음"; else t_rec PASS "$name: 비상정지 없음"; fi
  if pid_alive "$T/main.pid"; then t_rec FAIL "$name: 브리지 남음"; else t_rec PASS "$name: 브리지 없음"; fi
  echo "$ms" > "$T/sig.ms"
  return 0
}

# ======================================================================
sec_entrypoint() {
  local bad d n out rc ign

  # ---- ep_parse_domain ----
  t_eq "도메인 43"          43 "$(ep_call ep_parse_domain 43)"
  t_eq "도메인 06은 6"       6 "$(ep_call ep_parse_domain 06)"
  t_eq "도메인 0043은 43"   43 "$(ep_call ep_parse_domain 0043)"
  t_eq "도메인 0 · 0000"    "0 0" "$(ep_call ep_parse_domain 0) $(ep_call ep_parse_domain 0000)"
  t_eq "도메인 101 경계"   101 "$(ep_call ep_parse_domain 101)"
  for bad in 102 abc "" -1 " 43" 99999999999999999999 1000 0001000; do
    t_rc "도메인 '$bad' 거절" 1 ep_call ep_parse_domain "$bad"
  done

  # ---- ep_check_net ----
  t_eq "local 43 → EP_DOMAIN" 43 "$(IPONIC_NET=local IPONIC_MY_DOMAIN=43 ep_call eval 'ep_check_net && echo "$EP_DOMAIN"')"
  t_eq "local 0043 → EP_DOMAIN 43" 43 "$(IPONIC_NET=local IPONIC_MY_DOMAIN=0043 ep_call eval 'ep_check_net && echo "$EP_DOMAIN"')"
  for d in 6 06 0006 102 abc ""; do
    t_rc "local 도메인 '$d' 거절" 1 env IPONIC_NET=local IPONIC_MY_DOMAIN="$d" ep_call ep_check_net
  done
  t_rc "local 도메인 없음 거절"   1 env IPONIC_NET=local ep_call ep_check_net
  t_has "local 거절 문구" "IPONIC_MY_DOMAIN은 0 ~ 101의 정수이고 6이 아니어야 합니다(지금 값: 06)" \
    "$(IPONIC_NET=local IPONIC_MY_DOMAIN=06 ep_call ep_check_net 2>&1)"
  t_rc "local 도메인 0 통과"     0 env IPONIC_NET=local IPONIC_MY_DOMAIN=0000 ep_call ep_check_net
  t_rc "real 도메인 없음 통과"   0 env IPONIC_NET=real ep_call ep_check_net
  t_eq "real 도메인 없음 → EP_DOMAIN 빈 값" "[]" "$(IPONIC_NET=real EP_DOMAIN=9 ep_call eval 'ep_check_net && echo "[$EP_DOMAIN]"')"
  t_rc "real 도메인 6 통과"      0 env IPONIC_NET=real IPONIC_FLEET_DOMAIN_ID=6 ep_call ep_check_net
  t_rc "real 도메인 abc 거절"    1 env IPONIC_NET=real IPONIC_FLEET_DOMAIN_ID=abc ep_call ep_check_net
  t_rc "real 도메인 102 거절"    1 env IPONIC_NET=real IPONIC_FLEET_DOMAIN_ID=102 ep_call ep_check_net
  t_has "real 거절 문구" "FLEET_DOMAIN_ID는 0 ~ 101의 정수여야 합니다(지금 값: abc)" \
    "$(IPONIC_NET=real IPONIC_FLEET_DOMAIN_ID=abc ep_call ep_check_net 2>&1)"
  t_rc "IPONIC_NET 없음 거절"    1 ep_call ep_check_net
  t_rc "IPONIC_NET=lan 거절"     1 env IPONIC_NET=lan ep_call ep_check_net
  t_has "망 거절 문구" "entrypoint: IPONIC_NET은 local · real 중 하나여야 합니다" "$(IPONIC_NET=lan ep_call ep_check_net 2>&1)"

  # ---- ep_check_mode ----
  t_rc "NORMAL 통과"                 0 env IPONIC_MODE=NORMAL ep_call ep_check_mode
  t_rc "test(소문자) 거절"           1 env IPONIC_MODE=test ep_call ep_check_mode
  t_rc "모드 없음 거절"              1 ep_call ep_check_mode
  t_has "모드 거절 문구" "IPONIC_MODE는 NORMAL · TEST 중 하나여야 합니다" "$(IPONIC_MODE=test ep_call ep_check_mode 2>&1)"
  t_rc "TEST인데 시험 DSN 없음 거절" 1 env IPONIC_MODE=TEST ep_call ep_check_mode
  t_has "TEST 거절 문구" "IPONIC_MODE=TEST는 IPONIC_DB_DSN_TEST(시험 DB)가 있어야 합니다. 없으면 운영 DB를 시험 모드로 엽니다" \
    "$(IPONIC_MODE=TEST ep_call ep_check_mode 2>&1)"
  t_rc "TEST + 시험 DSN 통과"        0 env IPONIC_MODE=TEST IPONIC_DB_DSN_TEST=service=ifp_mode_test ep_call ep_check_mode

  # ---- ep_check_dsn: 값을 찍지 않음 ----
  out=$(IPONIC_DB_DSN='postgresql://u:x@127.0.0.1/db' ep_call ep_check_dsn 2>&1); rc=$?
  t_eq "URI DSN 거절" 1 "$rc"; t_lacks "URI 값 안 찍음" "u:x@" "$out"; t_has "문구" "service=이름 꼴만 받습니다" "$out"
  out=$(IPONIC_DB_DSN=service=ifp_test IPONIC_DB_DSN_TEST='host=h password=x' ep_call ep_check_dsn 2>&1); rc=$?
  t_eq "키워드 시험 DSN 거절" 1 "$rc"
  t_lacks "키워드 DSN 값 안 찍음" "password=x" "$out"
  t_rc "service=ifp test(빈칸) 거절" 1 env IPONIC_DB_DSN='service=ifp test' ep_call ep_check_dsn
  t_rc "service=ifp-test 거절"       1 env IPONIC_DB_DSN='service=ifp-test' ep_call ep_check_dsn
  t_rc "service= (이름 없음) 거절"    1 env IPONIC_DB_DSN='service=' ep_call ep_check_dsn
  t_rc "DSN 없음 거절"               1 ep_call ep_check_dsn
  t_rc "한 service DSN 통과(시험 없음)" 0 env IPONIC_DB_DSN=service=ifp_test ep_call ep_check_dsn
  t_rc "두 service DSN 통과"         0 env IPONIC_DB_DSN=service=ifp_test IPONIC_DB_DSN_TEST=service=ifp_mode_test ep_call ep_check_dsn

  # ---- ep_check_args ----
  t_rc "인자 없음(브리지)"     0 env IPONIC_NET=local ep_call ep_check_args
  t_rc "local tool setup_db"   0 env IPONIC_NET=local ep_call ep_check_args tool setup_db
  t_rc "local tool order 인자" 0 env IPONIC_NET=local ep_call ep_check_args tool order --account 1
  t_rc "real tool check_db"    0 env IPONIC_NET=real  ep_call ep_check_args tool check_db
  t_rc "real setup_db 거절"    1 env IPONIC_NET=real  ep_call ep_check_args tool setup_db
  t_has "real setup_db 문구" "실물 망(real)에서는 setup_db를 받지 않습니다(운영 DB ifp_test가 _test 검사를 통과함)" \
    "$(IPONIC_NET=real ep_call ep_check_args tool setup_db 2>&1)"
  for n in fake_fleet board_trips_stub clone_test_db common trips seed switch_roundtrip_judge ../order "" \
           "check_db prepare_test_orders" "order "; do
    t_rc "tool '$n' 거절" 1 env IPONIC_NET=local ep_call ep_check_args tool "$n"
  done
  t_rc "tool 이름 없음 거절" 1 env IPONIC_NET=local ep_call ep_check_args tool
  t_has "받는 이름을 보임" "받는 도구: check_db prepare_test_orders setup_db order ws_watch abort_trip submit_trip switch_roundtrip" \
    "$(IPONIC_NET=local ep_call ep_check_args tool fake_fleet 2>&1)"
  t_rc "첫 인자 bash 거절" 1 env IPONIC_NET=local ep_call ep_check_args bash

  # ---- ep_net_assign ----
  t_eq "local 43" $'FLEET_DOMAIN_ID=43\nFLEET_LOCAL=1' "$(IPONIC_NET=local EP_DOMAIN=43 ep_call ep_net_assign)"
  t_eq "real 값 없음 → 아무것도" "" "$(IPONIC_NET=real EP_DOMAIN='' ep_call ep_net_assign)"
  t_eq "real FLEET_DS만" "FLEET_DS=10.0.0.5:11811;10.0.0.6:11811" \
    "$(IPONIC_NET=real EP_DOMAIN='' IPONIC_FLEET_DS='10.0.0.5:11811;10.0.0.6:11811' ep_call ep_net_assign)"
  t_eq "real 도메인 07 → 7" "FLEET_DOMAIN_ID=7" "$(IPONIC_NET=real IPONIC_FLEET_DOMAIN_ID=07 ep_call eval 'ep_check_net && ep_net_assign')"
  t_eq "real 둘 다" $'FLEET_DS=10.0.0.5:11811\nFLEET_DOMAIN_ID=43' \
    "$(IPONIC_NET=real IPONIC_FLEET_DS=10.0.0.5:11811 IPONIC_FLEET_DOMAIN_ID=43 ep_call eval 'ep_check_net && ep_net_assign')"

  # ---- ep_source_net: 진짜 net_ds.sh ----
  local probe='ep_check_net && ep_source_net "$ROOT/tools/net/net_ds.sh" && echo "$ROS_DOMAIN_ID|$ROS_AUTOMATIC_DISCOVERY_RANGE|${ROS_DISCOVERY_SERVER:-}"'
  if [ -f /opt/ros/jazzy/setup.bash ]; then
    t_eq "net local 43" "43|LOCALHOST|" "$(IPONIC_NET=local IPONIC_MY_DOMAIN=43 ep_call eval "$probe" 2>/dev/null)"
    t_eq "net real 값 없음" "6|SUBNET|192.168.0.252:11811" "$(IPONIC_NET=real ep_call eval "$probe" 2>/dev/null)"
    t_eq "net real 도메인 43 + 시험 서버" "43|SUBNET|10.0.0.5:11811" \
      "$(IPONIC_NET=real IPONIC_FLEET_DOMAIN_ID=43 IPONIC_FLEET_DS=10.0.0.5:11811 ep_call eval "$probe" 2>/dev/null)"
    t_rc "net real 도메인 43, 서버 없음 → net_ds.sh 거절" 1 env IPONIC_NET=real IPONIC_FLEET_DOMAIN_ID=43 ep_call eval "$probe"
    t_has "net_ds.sh 거절 문구가 보임" "net_ds.sh: 도메인 43 인데 서버 목록이 없습니다" "$(cat "$T/last.out")"
    t_eq "호출 셸의 FLEET_* 는 쓰지 않음" "43|LOCALHOST|" \
      "$(IPONIC_NET=local IPONIC_MY_DOMAIN=43 FLEET_DS=10.9.9.9:11811 FLEET_LOCAL=0 ep_call eval "$probe" 2>/dev/null)"
  else
    for n in "net local 43" "net real 값 없음" "net real 도메인 43 + 시험 서버" "net real 도메인 43, 서버 없음" \
             "net_ds.sh 거절 문구" "호출 셸의 FLEET_*"; do
      t_skip "$n" "/opt/ros/jazzy/setup.bash 없음"
    done
  fi

  # ---- ep_contract_version · ep_banner ----
  printf 'version: "1.10"   # 따옴표 필수: …\n' > "$T/contract.yaml"
  printf "name: x\nversion: '1.9'\n" > "$T/contract2.yaml"
  printf 'name: x\n' > "$T/contract3.yaml"
  t_eq "contract 판"  1.10 "$(ep_call ep_contract_version "$T/contract.yaml")"
  t_eq "contract 판 작은따옴표" 1.9 "$(ep_call ep_contract_version "$T/contract2.yaml")"
  t_eq "contract version 줄 없음" "?" "$(ep_call ep_contract_version "$T/contract3.yaml")"
  t_eq "contract 없음" "?" "$(ep_call ep_contract_version "$T/none.yaml")"
  t_eq "contract 저장소 판" "$(sed -n 's/^version:[[:space:]]*"\([^"]*\)".*/\1/p' "$ROOT/interfaces/fleet_interfaces/contract.yaml")" \
    "$(ep_call ep_contract_version "$ROOT/interfaces/fleet_interfaces/contract.yaml")"
  t_eq "알림 local" "[bridge · local] 도메인 43, 서버 '없음', 모드 NORMAL, 시험 DB 없음, contract 1.10, 커밋 36e6848" \
    "$(IPONIC_NET=local ROS_DOMAIN_ID=43 IPONIC_MODE=NORMAL IPONIC_GIT_REV=36e6848 ep_call ep_banner "$T/contract.yaml")"
  t_eq "알림 real" "[bridge · real] 실물 망 도메인 6, 서버 '192.168.0.252:11811', 모드 NORMAL, 시험 DB 있음, contract 1.10, 커밋 36e6848" \
    "$(IPONIC_NET=real ROS_DOMAIN_ID=6 ROS_DISCOVERY_SERVER=192.168.0.252:11811 IPONIC_MODE=NORMAL IPONIC_DB_DSN_TEST=service=ifp_mode_test IPONIC_GIT_REV=36e6848 ep_call ep_banner "$T/contract.yaml")"
  t_has "커밋 없으면 unknown" "커밋 unknown" "$(IPONIC_NET=local ROS_DOMAIN_ID=43 IPONIC_MODE=NORMAL ep_call ep_banner "$T/contract.yaml")"

  # ---- ep_web_url ----
  t_eq "0.0.0.0:18080" http://127.0.0.1:18080 "$(IPONIC_WEB_HOST=0.0.0.0 IPONIC_WEB_PORT=18080 ep_call ep_web_url)"
  t_eq "빈 주소"        http://127.0.0.1:18080 "$(IPONIC_WEB_HOST='' IPONIC_WEB_PORT=18080 ep_call ep_web_url)"
  t_eq "PC 주소"        http://192.168.0.148:18080 "$(IPONIC_WEB_HOST=192.168.0.148 IPONIC_WEB_PORT=18080 ep_call ep_web_url)"

  # ---- ep_run_tool (가짜 python, python.log 전체 비교) ----
  local W=(env IPONIC_NET=local IPONIC_DB_DSN=service=ifp_test IPONIC_WEB_HOST=0.0.0.0 IPONIC_WEB_PORT=18080)
  py_reset; "${W[@]}" IPONIC_REPO="$T/eprepo" ep_call ep_run_tool order --account 1 >/dev/null 2>&1
  t_eq "tool order → 비상정지 안 부름" "" "$(es_log)"
  t_eq "tool order 주소 넣기" $'ARGV: -m service_bridge.tools.order --url http://127.0.0.1:18080 --account 1\nDSN=service=ifp_test URL=' "$(py_log)"
  py_reset; "${W[@]}" ep_call ep_run_tool order --url http://h:9 --account 1 >/dev/null 2>&1
  t_eq "tool order 사용자 --url이 뒤" $'ARGV: -m service_bridge.tools.order --url http://127.0.0.1:18080 --url http://h:9 --account 1\nDSN=service=ifp_test URL=' "$(py_log)"
  py_reset; "${W[@]}" ep_call ep_run_tool ws_watch --admin >/dev/null 2>&1
  t_eq "tool ws_watch 주소 넣기" $'ARGV: -m service_bridge.tools.ws_watch --url http://127.0.0.1:18080 --admin\nDSN=service=ifp_test URL=' "$(py_log)"
  py_reset; "${W[@]}" ep_call ep_run_tool switch_roundtrip --account 1 >/dev/null 2>&1
  t_eq "tool switch_roundtrip 주소 넣기" $'ARGV: -m service_bridge.tools.switch_roundtrip --url http://127.0.0.1:18080 --account 1\nDSN=service=ifp_test URL=' "$(py_log)"
  py_reset; "${W[@]}" ep_call ep_run_tool abort_trip --account 3 >/dev/null 2>&1
  t_eq "tool abort_trip은 IPONIC_WEB_URL" $'ARGV: -m service_bridge.tools.abort_trip --account 3\nDSN=service=ifp_test URL=http://127.0.0.1:18080' "$(py_log)"
  py_reset; "${W[@]}" ep_call ep_run_tool check_db >/dev/null 2>&1
  t_eq "tool check_db 넣는 것 없음" $'ARGV: -m service_bridge.tools.check_db\nDSN=service=ifp_test URL=' "$(py_log)"
  py_reset; t_rc "tool 종료 코드 그대로" 3 env FAKE_CHECK_RC=3 "${W[@]}" ep_call ep_run_tool check_db --wait 1
  py_reset; t_rc "tool 목록 밖은 부르지 않음" 1 "${W[@]}" ep_call ep_run_tool fake_fleet
  t_eq "tool 목록 밖 python 호출 없음" "" "$(py_log)"

  # ---- ep_run_bridge (가짜 python, 실행 폴더에 a:=zz · b:=xy가 있어도 글롭하지 않음) ----
  mkdir -p "$T/cwd"; : > "$T/cwd/a:=zz"; : > "$T/cwd/b:=xy"
  local B=(env IPONIC_DB_DSN=service=ifp_test IPONIC_REPO="$T/eprepo"
           IPONIC_BRIDGE_ARGS='-p estop_url:=http://127.0.0.1:18199/estop -p a:=* -p b:=x?')
  py_reset; (cd "$T/cwd" && "${B[@]}" IPONIC_MODE=NORMAL ep_call ep_run_bridge >/dev/null 2>&1); rc=$?
  t_eq "bridge NORMAL 종료 0" 0 "$rc"
  t_eq "bridge NORMAL 호출" "ARGV: -m service_bridge.tools.check_db --wait 15
DSN=service=ifp_test URL=
ARGV: -m service_bridge.main --ros-args -p mode:=NORMAL -p comm_log_dir:=/run/iponic_logs/comm -p estop_url:=http://127.0.0.1:18199/estop -p a:=* -p b:=x?
DSN=service=ifp_test URL=" "$(py_log)"
  py_reset; (cd "$T/cwd" && env IPONIC_DB_DSN=service=ifp_test IPONIC_REPO="$T/eprepo" IPONIC_MODE=NORMAL ep_call ep_run_bridge >/dev/null 2>&1)
  t_eq "bridge 추가 인자 없음" "ARGV: -m service_bridge.tools.check_db --wait 15
DSN=service=ifp_test URL=
ARGV: -m service_bridge.main --ros-args -p mode:=NORMAL -p comm_log_dir:=/run/iponic_logs/comm
DSN=service=ifp_test URL=" "$(py_log)"
  py_reset; (cd "$T/cwd" && env IPONIC_DB_DSN=service=ifp_test IPONIC_REPO="$T/eprepo" IPONIC_MODE=NORMAL \
      IPONIC_BRIDGE_ARGS=$'  -p\tx:=1\n -p y:=2  ' ep_call ep_run_bridge >/dev/null 2>&1)
  t_has "bridge 탭 · 줄바꿈도 나눔" "-p mode:=NORMAL -p comm_log_dir:=/run/iponic_logs/comm -p x:=1 -p y:=2
" "$(py_log)"
  py_reset; (cd "$T/cwd" && "${B[@]}" IPONIC_MODE=TEST IPONIC_DB_DSN_TEST=service=ifp_mode_test ep_call ep_run_bridge >/dev/null 2>&1); rc=$?
  t_eq "bridge TEST 종료 0" 0 "$rc"
  t_eq "bridge TEST 호출" "ARGV: -m service_bridge.tools.check_db --wait 15
DSN=service=ifp_test URL=
ARGV: -m service_bridge.tools.check_db --wait 15
DSN=service=ifp_mode_test URL=
ARGV: -m service_bridge.main --ros-args -p mode:=TEST -p comm_log_dir:=/run/iponic_logs/comm -p estop_url:=http://127.0.0.1:18199/estop -p a:=* -p b:=x?
DSN=service=ifp_test URL=" "$(py_log)"
  py_reset; (cd "$T/cwd" && "${B[@]}" IPONIC_MODE=TEST IPONIC_DB_DSN_TEST=service=ifp_mode_test \
      FAKE_CHECK_FAIL_DSN=service=ifp_mode_test ep_call ep_run_bridge >/dev/null 2>&1); rc=$?
  t_eq "bridge TEST 시험 DB 실패 → 1" 1 "$rc"
  t_eq "bridge TEST 시험 DB 실패 호출" "ARGV: -m service_bridge.tools.check_db --wait 15
DSN=service=ifp_test URL=
ARGV: -m service_bridge.tools.check_db --wait 15
DSN=service=ifp_mode_test URL=" "$(py_log)"
  t_eq "bridge TEST 시험 DB 실패 → 비상정지 안 부름" "" "$(es_log)"
  py_reset; (cd "$T/cwd" && "${B[@]}" IPONIC_MODE=NORMAL FAKE_CHECK_RC=1 ep_call ep_run_bridge >/dev/null 2>&1); rc=$?
  t_eq "bridge check_db 실패 → 1" 1 "$rc"
  t_eq "bridge check_db 실패 호출" "ARGV: -m service_bridge.tools.check_db --wait 15
DSN=service=ifp_test URL=" "$(py_log)"
  t_eq "bridge check_db 실패 → 비상정지 안 부름" "" "$(es_log)"

  # ---- 비상정지 포트 · 주소 (TT-185) ----
  t_eq "비상정지 포트 빈 값 → 8100" "0 8100" "$(IPONIC_ESTOP_PORT='' ep_call eval 'ep_check_estop_port; echo "$? $EP_ESTOP_PORT"')"
  t_eq "비상정지 포트 없음 → 8100" "0 8100" "$(ep_call eval 'ep_check_estop_port; echo "$? $EP_ESTOP_PORT"')"
  t_eq "비상정지 포트 8101" "0 8101" "$(IPONIC_ESTOP_PORT=8101 ep_call eval 'ep_check_estop_port; echo "$? $EP_ESTOP_PORT"')"
  t_rc "비상정지 포트 65535 통과" 0 env IPONIC_ESTOP_PORT=65535 ep_call ep_check_estop_port
  for bad in 0 65536 abc -1 " 8100" 99999999999999999999; do
    t_rc "비상정지 포트 '$bad' 거절" 1 env IPONIC_ESTOP_PORT="$bad" ep_call ep_check_estop_port
  done
  t_has "비상정지 포트 거절 문구" "entrypoint: IPONIC_ESTOP_PORT는 1 ~ 65535의 정수여야 합니다(지금 값: abc)" \
    "$(IPONIC_ESTOP_PORT=abc ep_call ep_check_estop_port 2>&1)"
  t_eq "비상정지 주소 → 두 줄" $'-p\nestop_url:=http://192.168.2.19:8100/estop' \
    "$(IPONIC_ESTOP_URL=http://192.168.2.19:8100/estop ep_call ep_estop_url_args)"
  t_eq "비상정지 주소 https" $'-p\nestop_url:=https://h/estop' "$(IPONIC_ESTOP_URL=https://h/estop ep_call ep_estop_url_args)"
  t_eq "비상정지 주소 없음 → 빈 출력" "" "$(ep_call ep_estop_url_args)"
  t_rc "비상정지 주소 없음 → 0" 0 ep_call ep_estop_url_args
  t_eq "IPONIC_BRIDGE_ARGS에 estop_url:= → 빈 출력" "" \
    "$(IPONIC_ESTOP_URL=http://192.168.2.19:8100/estop IPONIC_BRIDGE_ARGS='-p estop_url:=http://x/estop' ep_call ep_estop_url_args)"
  for bad in ftp://x "http://a b" "http://" "x http://a" $'http://a\tb'; do
    t_rc "비상정지 주소 '$bad' 거절" 1 env IPONIC_ESTOP_URL="$bad" ep_call ep_estop_url_args
  done
  t_has "비상정지 주소 거절 문구" "entrypoint: IPONIC_ESTOP_URL은 http:// 또는 https://로 시작하고 빈칸이 없어야 합니다" \
    "$(IPONIC_ESTOP_URL=ftp://x ep_call ep_estop_url_args 2>&1)"

  # ---- ep_run_bridge: 비상정지 + 브리지 ----
  local E=(env IPONIC_DB_DSN=service=ifp_test IPONIC_REPO="$T/eprepo" IPONIC_MODE=NORMAL)
  py_reset; (cd "$T/cwd" && "${E[@]}" FAKE_MAIN_SLEEP=1 IPONIC_ESTOP_URL=http://192.168.2.19:8100/estop \
      IPONIC_BRIDGE_ARGS='-p a:=1' ep_call ep_run_bridge >/dev/null 2>&1); rc=$?
  t_eq "비상정지+브리지 종료 0" 0 "$rc"
  t_eq "비상정지 명령" "ARGV: --ros-args -p http_host:=0.0.0.0 -p http_port:=8100 -p state_file:=/run/iponic_ros/estop_state.json" "$(es_log)"
  t_has "브리지 줄: estop_url 뒤에 사용자 인자" "ARGV: -m service_bridge.main --ros-args -p mode:=NORMAL -p comm_log_dir:=/run/iponic_logs/comm -p estop_url:=http://192.168.2.19:8100/estop -p a:=1
" "$(py_log)"
  t_has "브리지가 끝나면 비상정지에 TERM" TERM "$(cat "$T/estop.term" 2>/dev/null)"
  t_case "브리지가 끝나면 비상정지 남지 않음" 'if pid_alive "$T/estop.pid"; then t_rec FAIL "브리지가 끝나면 비상정지 남지 않음"; else t_rec PASS "브리지가 끝나면 비상정지 남지 않음"; fi'
  py_reset; (cd "$T/cwd" && "${E[@]}" FAKE_MAIN_SLEEP=1 IPONIC_ESTOP_PORT=8101 IPONIC_ESTOP_URL=http://h/estop \
      IPONIC_BRIDGE_ARGS='-p estop_url:=http://x/estop' ep_call ep_run_bridge >/dev/null 2>&1)
  t_has "비상정지 포트 8101" "-p http_port:=8101 " "$(es_log)"
  t_has "사용자 estop_url만 넘김" "-p comm_log_dir:=/run/iponic_logs/comm -p estop_url:=http://x/estop
" "$(py_log)"
  t_lacks "IPONIC_ESTOP_URL은 넣지 않음" "http://h/estop" "$(py_log)"

  py_reset; out=$(cd "$T/cwd" && "${E[@]}" FAKE_ESTOP_SLEEP=1 FAKE_ESTOP_RC=3 FAKE_MAIN_SLEEP=30 \
      ep_call ep_run_bridge 2>&1 >/dev/null); rc=$?
  t_eq "비상정지가 먼저 끝남 → 그 코드" 3 "$rc"
  t_has "비상정지가 먼저 끝남 안내" "entrypoint: 비상정지가 끝나 브리지도 끕니다(코드 3)" "$out"
  t_has "비상정지가 먼저 끝남 → 브리지에 TERM" TERM "$(cat "$T/main.term" 2>/dev/null)"
  t_case "비상정지가 먼저 끝남 → 브리지 남지 않음" 'if pid_alive "$T/main.pid"; then t_rec FAIL "비상정지가 먼저 끝남 → 브리지 남지 않음"; else t_rec PASS "비상정지가 먼저 끝남 → 브리지 남지 않음"; fi'
  py_reset; out=$(cd "$T/cwd" && "${E[@]}" FAKE_ESTOP_SLEEP=0 FAKE_ESTOP_RC=3 FAKE_MAIN_SLEEP=30 \
      ep_call ep_run_bridge 2>&1 >/dev/null); rc=$?
  t_eq "비상정지가 바로 죽음 → 그 코드" 3 "$rc"
  t_has "비상정지가 바로 죽음 안내" "entrypoint: 비상정지가 끝나 브리지도 끕니다(코드 3)" "$out"
  t_case "비상정지가 바로 죽음 → 남지 않음" 'if pid_alive "$T/main.pid" || pid_alive "$T/estop.pid"; then t_rec FAIL "비상정지가 바로 죽음 → 남지 않음"; else t_rec PASS "비상정지가 바로 죽음 → 남지 않음"; fi'

  py_reset; out=$(cd "$T/cwd" && "${E[@]}" FAKE_MAIN_SLEEP=1 FAKE_MAIN_RC=5 ep_call ep_run_bridge 2>&1 >/dev/null); rc=$?
  t_eq "브리지가 먼저 끝남 → 그 코드" 5 "$rc"
  t_lacks "브리지가 먼저 끝남 → 비상정지 안내 없음" "비상정지가 끝나" "$out"
  t_has "브리지가 먼저 끝남 → 비상정지에 TERM" TERM "$(cat "$T/estop.term" 2>/dev/null)"
  t_case "브리지가 먼저 끝남 → 비상정지 남지 않음" 'if pid_alive "$T/estop.pid"; then t_rec FAIL "브리지가 먼저 끝남 → 비상정지 남지 않음"; else t_rec PASS "브리지가 먼저 끝남 → 비상정지 남지 않음"; fi'

  py_reset; t_rc "비상정지 주소 틀림 → 1" 1 "${E[@]}" IPONIC_ESTOP_URL=ftp://x ep_call ep_run_bridge
  t_eq "비상정지 주소 틀림 → 비상정지 안 부름" "" "$(es_log)"
  t_lacks "비상정지 주소 틀림 → 브리지 안 부름" "service_bridge.main" "$(py_log)"
  py_reset; t_rc "비상정지 포트 틀림 → 1" 1 "${E[@]}" IPONIC_ESTOP_PORT=0 ep_call ep_run_bridge
  t_eq "비상정지 포트 틀림 → 비상정지 안 부름" "" "$(es_log)"
  t_lacks "비상정지 포트 틀림 → 브리지 안 부름" "service_bridge.main" "$(py_log)"

  # ---- 신호 전달 (ep_wait_child) ----
  sig_case "TERM 전달" TERM 143 3
  ign=$(cat "$T/check.sigign" 2>/dev/null)
  if [ -n "$ign" ]; then t_eq "자식 SIGINT 무시 안 함(TERM 경우)" 0 "$(( 0x$ign & 0x2 ))"
  else t_rec FAIL "자식 SIGINT 무시 안 함(TERM 경우) (sigign 없음)"; fi
  sig_case "INT 전달" INT 130 3
  ign=$(cat "$T/check.sigign" 2>/dev/null)
  if [ -n "$ign" ]; then t_eq "자식 SIGINT 무시 안 함(INT 경우)" 0 "$(( 0x$ign & 0x2 ))"
  else t_rec FAIL "자식 SIGINT 무시 안 함(INT 경우) (sigign 없음)"; fi
  sig_case "TERM 무시하는 자식 → KILL" TERM 143 15 FAKE_CHECK_IGNORE_TERM=1
  t_case "KILL은 10초 뒤" '[ "$(cat "$T/sig.ms")" -ge 9500 ] && t_rec PASS "KILL은 10초 뒤"'

  # ---- 신호 전달 (비상정지 + 브리지, ep_wait_pair) ----
  pair_sig_case "둘 도는 중 TERM" TERM 143 3
  t_has "둘 도는 중 TERM: 비상정지가 받음" TERM "$(cat "$T/estop.term" 2>/dev/null)"
  t_has "둘 도는 중 TERM: 브리지가 받음" TERM "$(cat "$T/main.term" 2>/dev/null)"
  pair_sig_case "둘 도는 중 INT" INT 130 3
  pair_sig_case "TERM 무시하는 비상정지 → KILL" TERM 143 12 FAKE_ESTOP_IGNORE_TERM=1
  t_case "비상정지 KILL은 10초 뒤" '[ "$(cat "$T/sig.ms")" -ge 9500 ] && t_rec PASS "비상정지 KILL은 10초 뒤"'
  t_has "비상정지 KILL 안내" "TERM 뒤 10초 안에 끝나지 않아 KILL합니다" "$(cat "$T/sig.out")"
  t_has "TERM 무시: 브리지는 받음" TERM "$(cat "$T/main.term" 2>/dev/null)"

  # ---- fork와 EP_CHILD 대입 사이에 온 신호: EP_CHILD에 아직 없는 자식에게도 넘김 ----
  local gap first_set
  for first_set in '' '$a'; do
    if [ -n "$first_set" ]; then gap="ep__forward, EP_CHILD에 첫 자식만"
    else gap="ep__forward, EP_CHILD 비어 있음"; fi
    rm -f -- "$T/gap.pids"
    t_rc "$gap: 143" 143 timeout 20 ep_call eval 'sleep 30 >/dev/null 2>&1 & a=$!
      sleep 30 >/dev/null 2>&1 & b=$!
      echo "$a $b" > "'"$T"'/gap.pids"; EP_CHILD='"$first_set"'; ep__forward TERM'
    for p in $(cat "$T/gap.pids" 2>/dev/null); do
      echo "$p" >> "$T/bg.pids"
      if kill -0 "$p" 2>/dev/null; then t_rec FAIL "$gap: 자식 남음 (PID $p)"; kill -KILL "$p" 2>/dev/null
      else t_rec PASS "$gap: 자식 없음"; fi
    done
  done

  # ---- 직접 실행 (ep_main): 검사에서 멈추면 아무것도 부르지 않음 ----
  py_reset
  t_rc "직접 실행: IPONIC_NET 없음 → 1" 1 bash "$EP"
  t_has "직접 실행: entrypoint 머리" "entrypoint: IPONIC_NET은 local · real 중 하나여야 합니다" "$(cat "$T/last.out")"
  t_rc "직접 실행: real tool setup_db → 1" 1 env IPONIC_NET=real IPONIC_MODE=NORMAL IPONIC_DB_DSN=service=ifp_test \
    bash "$EP" tool setup_db
  t_rc "직접 실행: install 없음 → 1" 1 env IPONIC_NET=local IPONIC_MY_DOMAIN=43 IPONIC_MODE=NORMAL \
    IPONIC_DB_DSN=service=ifp_test IPONIC_REPO="$T/norepo" bash "$EP"
  t_eq "직접 실행: python 호출 없음" "" "$(py_log)"

  # ---- 실행 비트 ----
  t_rc "entrypoint 실행 비트" 0 test -x "$ROOT/docker/bridge/entrypoint.sh"
  t_rc "시험 파일 실행 비트"  0 test -x "$ROOT/docker/bridge/test_bridge_docker.sh"
}

# ======================================================================
# ---- sec_bridge_docker 돕기 ----
BD_UID=$(id -u)
# 모의 접속 파일: 앞이 같은 섹션([ifp_test_admin]을 [ifp_test] 앞에) · 주석 · 빈 줄 · 끝 줄 바꿈 없는
# 마지막 섹션, .pgpass는 주석 줄 · * 포트 줄
bd_fix() {
  printf '%s\n' '# 주문 DB' '[ifp_test_admin]' 'host=127.0.0.1' 'port=55432' 'dbname=postgres' 'user=postgres' '' \
    '[ifp_test]' 'host=127.0.0.1' 'port=55432' 'dbname=ifp_test' 'user=postgres' '' '  # 들여쓴 주석' \
    '[ifp_mode_test]' 'host=127.0.0.1' 'port=55432' 'dbname=ifp_mode_test' 'user=postgres' '' > "$HOME/.pg_service.conf"
  printf '%s' $'[logdb]\nhost=127.0.0.1\nport=55433\ndbname=logdb\nuser=log_writer' >> "$HOME/.pg_service.conf"
  printf '%s\n' '# 127.0.0.1:55432:*:commented:logpw' '127.0.0.1:55432:*:postgres:ordpw' \
    '127.0.0.1:55433:*:log_writer:logpw' '127.0.0.1:55433:*:postgres:logpw' '127.0.0.1:*:*:star:logpw' > "$HOME/.pgpass"
  chmod 600 "$HOME/.pg_service.conf" "$HOME/.pgpass"
}
# 경우마다: 가짜 기록 · 접속 폴더 · comm 폴더를 지우고 모의 파일을 새로 씀
bd_reset() {
  rm -f -- "$T/docker.log" "$T/docker.env" "$T/pgdir.seen" "$T/compose.sigign" "$T/signals" "$T/ss.log" "$T/compose.pid" \
    "$T/compose.stdin" "$T/compose.ros"
  rm -rf -- "$T/run"/iponic-bridge-* "$HOME/iponic_logs" "$HOME/.ros"
  bd_fix
}
d_log() { cat -- "$T/docker.log" 2>/dev/null; }
d_env() { cat -- "$T/docker.env" 2>/dev/null; }
pg_dirs() { compgen -G "$T/run/iponic-bridge-*"; }                 # 남은 접속 폴더
pg_dir_used() { sed -n 's/^IPONIC_PG_DIR=//p' "$T/docker.env" 2>/dev/null | grep -vx /nonexistent | tail -n 1; }
new_pg_dir() { mktemp -d "$T/run/iponic-bridge-$BD_UID.XXXXXXXX"; }  # 앞서 띄운 컨테이너의 폴더 흉내
# bd_main 신호 시험: sigrun bd_call bd_main local tool order를 띄우고 가짜 compose가 잠들면 SIG를 보낸다.
#   bd_sig_case 이름 pid|group SIG 기대코드 최대초 [env 값…]   (group이면 세션 프로세스 그룹 전체에)
bd_sig_case() {
  local name=$1 to=$2 sig=$3 want=$4 maxs=$5 pid i rc t0 t1 ms cpid pd; shift 5
  bd_reset
  env "${BDM[@]}" FAKE_COMPOSE_SLEEP=30 "$@" sigrun bd_call bd_main local tool order < /dev/null > "$T/sig.out" 2>&1 &
  pid=$!
  echo "$pid" >> "$T/bg.pids"
  for ((i = 0; i < 100; i++)); do
    [ -s "$T/compose.pid" ] && break
    kill -0 "$pid" 2>/dev/null || break
    sleep 0.1
  done
  if [ ! -s "$T/compose.pid" ]; then
    kill -KILL -- "-$pid" 2>/dev/null; timeout 5 tail --pid="$pid" -f /dev/null; wait "$pid" 2>/dev/null
    t_rec FAIL "$name (가짜 compose가 뜨지 않음 · 출력 '$(t_one "$(head -c 300 "$T/sig.out")")')"
    return 0
  fi
  cpid=$(cat "$T/compose.pid")
  pd=$(pg_dir_used)
  t0=${EPOCHREALTIME/./}
  if [ "$to" = group ]; then kill -s "$sig" -- "-$pid"; else kill -s "$sig" "$pid"; fi
  timeout $((maxs + 15)) tail --pid="$pid" -f /dev/null
  t1=${EPOCHREALTIME/./}
  kill -KILL -- "-$pid" 2>/dev/null   # 시간 안에 끝나지 않았으면 그룹째 끔 (기다림이 끝나게)
  wait "$pid"; rc=$?
  sed -i "/^$pid\$/d" "$T/bg.pids"
  ms=$(( (t1 - t0) / 1000 ))
  t_eq "$name: 종료 코드" "$want" "$rc"
  if [ "$ms" -le $((maxs * 1000)) ]; then t_rec PASS "$name: ${maxs}초 안에 끝남"
  else t_rec FAIL "$name: ${maxs}초 안에 끝남 (실제 ${ms}ms)"; fi
  if kill -0 "$cpid" 2>/dev/null; then t_rec FAIL "$name: 가짜 compose 남음 (PID $cpid)"; kill -KILL "$cpid" 2>/dev/null
  else t_rec PASS "$name: 가짜 compose 없음"; fi
  t_has "$name: 접속 폴더 무늬" "$T/run/iponic-bridge-$BD_UID." "$pd"
  t_rc "$name: 접속 폴더 지워짐" 1 test -e "$pd"
  echo "$ms" > "$T/sig.ms"
  return 0
}

sec_bridge_docker() {
  local out rc sec d d1 d2 pd prev v line e R
  local CF="compose -p iponic-bridge -f $ROOT/docker/bridge/compose.yaml"
  local INFO_L="ARGS: info --format {{.OperatingSystem}} | {{json .SecurityOptions}}"
  local VER_L="ARGS: compose version"
  local INS_L='ARGS: inspect -f {{range .Mounts}}{{if eq .Destination "/run/pg"}}{{.Source}}{{end}}{{end}} iponic-bridge-bridge-1'
  local PS_L="ARGS: ps -q --filter label=com.docker.compose.project=iponic-bridge"
  BDM=(IPONIC_DB_DSN=service=ifp_test IPONIC_MY_DOMAIN=43 IPONIC_WEB_PORT=18080 FAKE_SS_PORT=18080)
  local M=(env "${BDM[@]}")
  bd_reset

  # ---- bd_parse_args ----
  local pa='pa() { bd_parse_args "$@" && printf "%s|%s|%s|%s|%s|%s\n" "$BD_NET" "$BD_CMD" "$BD_DETACH" "$BD_FOLLOW" "${BD_ARGS[*]}" "$BD_CONFIRMED_REAL"; }; pa'
  t_eq "인자 local up"    "local|up|0|0||0"  "$(bd_call eval "$pa" local up)"
  t_eq "인자 local up -d" "local|up|1|0||0"  "$(bd_call eval "$pa" local up -d)"
  t_eq "인자 down"        "|down|0|0||0"     "$(bd_call eval "$pa" down)"
  t_eq "인자 real down"   "real|down|0|0||0" "$(bd_call eval "$pa" real down)"
  t_eq "인자 logs -f"     "|logs|0|1||0"     "$(bd_call eval "$pa" logs -f)"
  t_eq "인자 local tool order --account 1" "local|tool|0|0|order --account 1|0" "$(bd_call eval "$pa" local tool order --account 1)"
  t_rc "인자 up 거절"           1 bd_call bd_parse_args up
  t_has "쓰는 법" "bridge_docker.sh: 쓰는 법: bridge_docker.sh <local|real> up [-d] | real up [-d] [--confirmed-real] | [local|real] down | [local|real] logs [-f] | <local|real> tool <이름> [인자…]" "$(cat "$T/last.out")"
  t_rc "인자 tool order 거절"   1 bd_call bd_parse_args tool order
  t_rc "인자 local tool 거절"   1 bd_call bd_parse_args local tool
  t_rc "인자 foo 거절"          1 bd_call bd_parse_args foo
  t_rc "인자 local up -x 거절"  1 bd_call bd_parse_args local up -x
  t_rc "인자 없음 거절"         1 bd_call bd_parse_args
  t_rc "인자 lan up 거절"       1 bd_call bd_parse_args lan up
  t_rc "인자 down 뒤 군더더기 거절" 1 bd_call bd_parse_args down now
  # --confirmed-real (운영 화면 확인 창용, 사용자 12-22): real up에서만, -d와 순서 무관, 각각 한 번
  t_eq "인자 real up --confirmed-real"    "real|up|0|0||1" "$(bd_call eval "$pa" real up --confirmed-real)"
  t_eq "인자 real up -d --confirmed-real" "real|up|1|0||1" "$(bd_call eval "$pa" real up -d --confirmed-real)"
  t_eq "인자 real up --confirmed-real -d" "real|up|1|0||1" "$(bd_call eval "$pa" real up --confirmed-real -d)"
  t_eq "인자 real up: 바깥 BD_CONFIRMED_REAL 무시" "real|up|0|0||0" "$(BD_CONFIRMED_REAL=1 bd_call eval "$pa" real up)"
  t_rc "인자 local up --confirmed-real 거절"      1 bd_call bd_parse_args local up --confirmed-real
  t_rc "인자 real down --confirmed-real 거절"     1 bd_call bd_parse_args real down --confirmed-real
  t_rc "인자 real tool --confirmed-real은 도구 인자" 0 bd_call bd_parse_args real tool check_db --confirmed-real
  t_rc "인자 real up --confirmed-real 두 번 거절" 1 bd_call bd_parse_args real up --confirmed-real --confirmed-real
  t_rc "인자 real up -d -d 거절"                  1 bd_call bd_parse_args real up -d -d
  t_rc "인자 real up --confirmed-real=1 거절"     1 bd_call bd_parse_args real up --confirmed-real=1

  # ---- bd_dsn_service ----
  t_eq "service 이름" ifp_test "$(bd_call bd_dsn_service service=ifp_test)"
  out=$(bd_call bd_dsn_service 'postgresql://u:x@h/db' 2>&1); rc=$?
  t_eq "URI 거절" 1 "$rc"; t_lacks "값 안 찍음" "u:x@" "$out"
  t_rc "service=a b 거절" 1 bd_call bd_dsn_service 'service=a b'

  # ---- bd_pg_section · bd_section_value (Review Focus 3) ----
  sec=$(bd_call bd_pg_section "$HOME/.pg_service.conf" ifp_test)
  t_eq "ifp_test 섹션 그대로" $'[ifp_test]\nhost=127.0.0.1\nport=55432\ndbname=ifp_test\nuser=postgres' "$sec"
  t_has "ifp_test 머리" "[ifp_test]" "$sec"; t_lacks "admin 안 섞임" "ifp_test_admin" "$sec"
  t_lacks "앞 섹션(admin) 안 섞임" "dbname=postgres" "$sec"; t_lacks "다음 섹션 안 섞임" "ifp_mode_test" "$sec"
  t_lacks "뒤 섹션 안 섞임" "55433" "$sec"
  t_eq "dbname" ifp_test "$(bd_call bd_section_value "$sec" dbname)"
  t_eq "port" 55432 "$(bd_call bd_section_value "$sec" port)"
  t_rc "없는 키" 1 bd_call bd_section_value "$sec" sslmode
  sec=$(bd_call bd_pg_section "$HOME/.pg_service.conf" ifp_mode_test)
  t_eq "주석 뒤 섹션" $'[ifp_mode_test]\nhost=127.0.0.1\nport=55432\ndbname=ifp_mode_test\nuser=postgres' "$sec"
  t_eq "끝 줄 바꿈 없는 마지막 섹션" $'[logdb]\nhost=127.0.0.1\nport=55433\ndbname=logdb\nuser=log_writer' \
    "$(bd_call bd_pg_section "$HOME/.pg_service.conf" logdb)"
  t_rc "없는 섹션" 1 bd_call bd_pg_section "$HOME/.pg_service.conf" nope
  t_rc "앞만 같은 이름(ifp) 없음" 1 bd_call bd_pg_section "$HOME/.pg_service.conf" ifp
  printf '%s\n' '[a]' 'port=1' '[b]' 'port=2' '[a]' 'port=3' > "$T/dup.conf"
  t_eq "같은 이름이 또 있으면 처음 것만(libpq와 같음)" $'[a]\nport=1' "$(bd_call bd_pg_section "$T/dup.conf" a)"

  # ---- bd_pgpass_for_port ----
  t_eq "55432 줄만" "127.0.0.1:55432:*:postgres:ordpw" "$(bd_call bd_pgpass_for_port "$HOME/.pgpass" 55432)"
  t_eq "55433 두 줄" $'127.0.0.1:55433:*:log_writer:logpw\n127.0.0.1:55433:*:postgres:logpw' \
    "$(bd_call bd_pgpass_for_port "$HOME/.pgpass" 55433)"
  printf '%s\n' '\:\:1:55432:*:v6:ordpw' 'h\:55432:5:x:logpw' > "$T/esc.pgpass"
  t_eq "\\: 이스케이프" '\:\:1:55432:*:v6:ordpw' "$(bd_call bd_pgpass_for_port "$T/esc.pgpass" 55432)"

  # ---- bd_make_pg_dir ----
  local MK=(env IPONIC_DB_DSN=service=ifp_test IPONIC_DB_DSN_TEST=service=ifp_mode_test)
  d1=$("${MK[@]}" bd_call eval 'bd_preflight && bd_make_pg_dir' < /dev/null)
  d2=$("${MK[@]}" bd_call eval 'bd_preflight && bd_make_pg_dir' < /dev/null)
  t_rc "두 번 부르면 서로 다른 폴더" 0 test -n "$d1" -a -n "$d2" -a "$d1" != "$d2"
  t_has "폴더 무늬 1" "$T/run/iponic-bridge-$BD_UID." "$d1"
  t_has "폴더 무늬 2" "$T/run/iponic-bridge-$BD_UID." "$d2"
  t_eq "폴더 700 · 내 uid" "700 $BD_UID" "$(stat -c '%a %u' "$d1" 2>&1)"
  t_rc "폴더 링크 아님" 1 test -L "$d1"
  t_eq "파일 600 · 내 uid" "600 $BD_UID 600 $BD_UID" "$(stat -c '%a %u' "$d1/pg_service.conf" "$d1/pgpass" 2>&1 | tr '\n' ' ' | sed 's/ $//')"
  v=$(cat "$d1/pg_service.conf" 2>/dev/null)
  t_has "conf에 [ifp_test]" "[ifp_test]" "$v"; t_has "conf에 [ifp_mode_test]" "[ifp_mode_test]" "$v"
  t_lacks "conf에 admin 없음" "ifp_test_admin" "$v"; t_lacks "conf에 logdb 없음" "logdb" "$v"
  t_eq "pgpass 55432 한 줄만" "127.0.0.1:55432:*:postgres:ordpw" "$(cat "$d1/pgpass" 2>/dev/null)"
  t_lacks "pgpass에 logpw 없음" "logpw" "$(cat "$d1/pgpass" 2>/dev/null)"
  d=$(env IPONIC_DB_DSN=service=ifp_test IPONIC_DB_DSN_TEST=service=ifp_test bd_call eval 'bd_preflight && bd_make_pg_dir' < /dev/null)
  t_eq "같은 service면 섹션 하나" 1 "$(grep -c '^\[' "$d/pg_service.conf" 2>/dev/null)"
  bd_reset
  out=$(env IPONIC_DB_DSN=service=ifp_test IPONIC_DB_DSN_TEST=service=nope bd_call eval 'bd_preflight && bd_make_pg_dir' < /dev/null 2>&1); rc=$?
  t_eq "없는 섹션 → 1" 1 "$rc"
  t_has "없는 섹션 문구" "~/.pg_service.conf에 [nope] 섹션이 없습니다" "$out"
  t_eq "없는 섹션 → 폴더 안 남음" "" "$(pg_dirs)"
  printf '%s\n' '[ifp_test]' 'host=127.0.0.1' 'port=55499' 'dbname=other_test' > "$T/other.conf"
  printf '%s\n' '127.0.0.1:55499:*:postgres:ordpw' '127.0.0.1:55432:*:postgres:logpw' > "$T/other.pgpass"
  d=$(env IPONIC_DB_DSN=service=ifp_test PGSERVICEFILE="$T/other.conf" PGPASSFILE="$T/other.pgpass" \
      bd_call eval 'bd_preflight && bd_make_pg_dir' < /dev/null)
  t_eq "PGSERVICEFILE에서 뽑음" $'[ifp_test]\nhost=127.0.0.1\nport=55499\ndbname=other_test' "$(cat "$d/pg_service.conf" 2>/dev/null)"
  t_eq "PGPASSFILE에서 뽑음" "127.0.0.1:55499:*:postgres:ordpw" "$(cat "$d/pgpass" 2>/dev/null)"

  # ---- bd_pg_dir_ok · bd_remove_pg_dir ----
  bd_reset
  d=$(env IPONIC_DB_DSN=service=ifp_test bd_call eval 'bd_preflight && bd_make_pg_dir' < /dev/null)
  t_rc "만든 폴더 → 지움" 0 bd_call bd_remove_pg_dir "$d"
  t_rc "만든 폴더가 지워짐" 1 test -e "$d"
  t_rc "무늬 밖(HOME) → 1" 1 bd_call bd_remove_pg_dir "$HOME"
  t_rc "HOME 남음" 0 test -f "$HOME/.pgpass"
  ln -s "$HOME" "$T/run/iponic-bridge-$BD_UID.evil"
  t_rc "무늬에 맞는 링크 → 1" 1 bd_call bd_remove_pg_dir "$T/run/iponic-bridge-$BD_UID.evil"
  t_rc "링크 대상 HOME 그대로" 0 test -f "$HOME/.pgpass" -a -L "$T/run/iponic-bridge-$BD_UID.evil"
  rm -f -- "$T/run/iponic-bridge-$BD_UID.evil"
  mkdir -m 755 "$T/run/iponic-bridge-$BD_UID.wide"
  t_rc "무늬에 맞지만 755 → 1" 1 bd_call bd_remove_pg_dir "$T/run/iponic-bridge-$BD_UID.wide"
  t_rc "755 폴더 남음" 0 test -d "$T/run/iponic-bridge-$BD_UID.wide"
  d=$(new_pg_dir)
  t_rc "무늬 뒤 ../ → 1" 1 bd_call bd_pg_dir_ok "$d/../../home"
  t_rc "다른 uid 무늬 → 1" 1 bd_call bd_pg_dir_ok "$T/run/iponic-bridge-$((BD_UID + 1)).abc"
  d=$(env XDG_RUNTIME_DIR="$T/run/" IPONIC_DB_DSN=service=ifp_test bd_call eval 'bd_preflight && bd_make_pg_dir' < /dev/null)
  t_has "XDG_RUNTIME_DIR 끝 / → 경로에 // 없음" "$T/run/iponic-bridge-$BD_UID." "$d"
  t_rc "XDG_RUNTIME_DIR 끝 / 없이 불러도 지움" 0 bd_call bd_remove_pg_dir "$d"

  # ---- bd_preflight 문구 ----
  bd_reset; rm -f "$HOME/.pgpass"
  out=$(IPONIC_DB_DSN=service=ifp_test bd_call bd_preflight 2>&1); rc=$?
  t_eq ".pgpass 없음 → 1" 1 "$rc"; t_has ".pgpass 없음 문구" "처음 한 번 bash tools/db/setup_db_secrets.sh를 돌리세요" "$out"
  bd_reset; rm -f "$HOME/.pg_service.conf"
  t_rc ".pg_service.conf 없음 → 1" 1 env IPONIC_DB_DSN=service=ifp_test bd_call bd_preflight
  bd_reset
  out=$(bd_call bd_preflight 2>&1); rc=$?
  t_eq "DSN 없음 → 1" 1 "$rc"
  t_has "DSN 없음 문구" "export IPONIC_DB_DSN=service=ifp_test를 ~/.bashrc에 넣고 새 터미널을 여세요" "$out"
  out=$(IPONIC_DB_DSN='postgresql://u:x@h/db' bd_call bd_preflight 2>&1); rc=$?
  t_eq "URI DSN → 1" 1 "$rc"; t_has "DSN 꼴 문구" "service=이름 꼴만 받습니다" "$out"; t_lacks "DSN 값 안 찍음" "u:x@" "$out"
  out=$(IPONIC_DB_DSN=service=ifp_test IPONIC_DB_DSN_TEST='host=h password=x' bd_call bd_preflight 2>&1); rc=$?
  t_eq "시험 DSN 키워드 → 1" 1 "$rc"; t_lacks "시험 DSN 값 안 찍음" "password=x" "$out"
  out=$(IPONIC_DB_DSN=service=ifp_test bd_call eval 'BD_NET=local; bd_preflight' 2>&1); rc=$?
  t_eq "local 도메인 없음 → 1" 1 "$rc"
  t_has "도메인 문구" "개인 도메인 번호(6 아님, 팀 안에서 겹치지 않게, 예 41 ~ 49)를 export하세요" "$out"
  t_rc "real 도메인 없음 통과" 0 env IPONIC_DB_DSN=service=ifp_test bd_call eval 'BD_NET=real; bd_preflight'
  t_rc "통과하면 ~/iponic_logs/comm 생김" 0 test -d "$HOME/iponic_logs/comm"
  t_rc "통과하면 ~/.ros 생김" 0 test -d "$HOME/.ros"

  # ---- bd_check_docker ----
  bd_reset
  t_rc "docker info 실패 → 1" 1 env FAKE_INFO_RC=1 bd_call bd_check_docker
  t_has "docker 그룹 문구" 'sudo usermod -aG docker $USER 뒤 다시 로그인' "$(cat "$T/last.out")"
  t_rc "compose 없음 → 1" 1 env FAKE_COMPOSE_RC=1 bd_call bd_check_docker
  t_has "compose 문구" "docker-compose-v2 또는 docker-compose-plugin 설치" "$(cat "$T/last.out")"
  t_rc "Docker Desktop → 1" 1 env FAKE_DOCKER_INFO='Docker Desktop | []' bd_call bd_check_docker
  t_has "Desktop 문구" "이 브리지 컨테이너는 Linux Docker Engine(rootful)에서만 됩니다. 호스트 방식(pane_env.sh)을 쓰세요" "$(cat "$T/last.out")"
  t_rc "rootless → 1" 1 env FAKE_DOCKER_INFO='Ubuntu | ["name=rootless"]' bd_call bd_check_docker
  t_has "rootless 문구" "Linux Docker Engine(rootful)에서만" "$(cat "$T/last.out")"
  t_rc "기본값 통과" 0 bd_call bd_check_docker
  t_lacks "가짜 docker 밖 호출 없음" "UNEXPECTED" "$(d_log)"

  # ---- bd_check_port_value · bd_check_port_free (Review Focus 5) ----
  for v in 80a 0 65536 08080 "" " 80" 99999999999999999999; do
    t_rc "웹 포트 '$v' 거절" 1 bd_call bd_check_port_value "$v"
  done
  t_has "웹 포트 문구" "IPONIC_WEB_PORT는 1 ~ 65535의 숫자여야 합니다" "$(cat "$T/last.out")"
  for v in 1 18080 65535; do t_rc "웹 포트 $v 통과" 0 bd_call bd_check_port_value "$v"; done
  t_rc "웹 포트 점유 → 1" 1 env FAKE_SS_PORT=18080 FAKE_SS_OUT='LISTEN 0 2048 0.0.0.0:18080 0.0.0.0:*' bd_call bd_check_port_free 18080
  t_has "점유 문구" "웹 포트 18080이 이미 쓰이고 있습니다. 호스트 브리지(tmuxp)가 떠 있으면 tools/run/stop_1cha.sh <세션>으로, 컨테이너면 bridge_docker.sh down으로 먼저 끄세요" "$(cat "$T/last.out")"
  t_rc "웹 포트 빔 → 0" 0 env FAKE_SS_PORT=18080 FAKE_SS_OUT='' bd_call bd_check_port_free 18080
  t_rc "ss 실패 → 1" 1 env FAKE_SS_PORT=18080 FAKE_SS_RC=1 bd_call bd_check_port_free 18080
  t_has "ss 실패 문구" "웹 포트를 확인하지 못했습니다(ss 실패)" "$(cat "$T/last.out")"

  # ---- bd_pg_dir_in_use ----
  d=$(new_pg_dir)
  t_rc "쓰는 컨테이너 있음 → 0" 0 env FAKE_PS_IDS='a1 b2' FAKE_INUSE_DIR="$d" bd_call bd_pg_dir_in_use "$d"
  t_rc "컨테이너 없음 → 1"     1 env FAKE_PS_IDS='' bd_call bd_pg_dir_in_use "$d"
  t_rc "다른 폴더 → 1"         1 env FAKE_PS_IDS='a1' FAKE_INUSE_DIR="$d.x" bd_call bd_pg_dir_in_use "$d"
  t_rc "docker ps 실패 → 0"    0 env FAKE_PS_RC=1 bd_call bd_pg_dir_in_use "$d"

  # ---- bd_confirm_real ----
  local TTY='bd_is_tty() { return 0; }; '
  t_rc "real 확인: 터미널 아님 → 1" 1 bd_call bd_confirm_real < /dev/null
  t_has "real 확인: 터미널 문구" "터미널에서만 물을 수 있어 켜지 않습니다" "$(cat "$T/last.out")"
  t_rc "real 확인: y" 0 bd_call eval "${TTY}bd_confirm_real" <<< y
  t_rc "real 확인: Y" 0 bd_call eval "${TTY}bd_confirm_real" <<< Y
  t_rc "real 확인: n" 1 bd_call eval "${TTY}bd_confirm_real" <<< n
  t_has "real 확인: 취소 문구" "취소했습니다" "$(cat "$T/last.out")"
  t_rc "real 확인: 빈 입력" 1 bd_call eval "${TTY}bd_confirm_real" <<< ''
  t_rc "real 확인: ' y'" 1 bd_call eval "${TTY}bd_confirm_real" <<< ' y'
  t_rc "real 확인: yes" 1 bd_call eval "${TTY}bd_confirm_real" <<< yes
  out=$(bd_call eval "${TTY}bd_confirm_real" 2>&1 <<< y)
  t_eq "real 질문 첫 줄(기본)" "실물 망(도메인 6, 서버 net_ds.sh 기본 192.168.0.252)에 붙습니다." "$(sed -n 1p <<< "$out")"
  line=$(sed -n 2p <<< "$out")
  t_eq "real 질문 둘째 줄" "학원 망에서 켜면 진짜 브리지와 같은 이름의 서비스가 하나 더 생겨 주문 보고가 이 PC의 DB로 갈 수 있습니다. 계속할까요? [y/N]" "${line% }"
  out=$(FLEET_DS=10.0.0.5:11811 FLEET_DOMAIN_ID=43 bd_call eval "${TTY}bd_confirm_real" 2>&1 <<< y)
  t_eq "real 질문 첫 줄(FLEET_*)" "실물 망(도메인 43, 서버 10.0.0.5:11811)에 붙습니다." "$(sed -n 1p <<< "$out")"
  # --confirmed-real: 질문을 건너뛰되 알림 줄은 남김. 터미널이 아니어도 됨
  t_rc "real 확인: 인자 있음 + 터미널 아님 → 0" 0 bd_call eval 'bd_parse_args real up --confirmed-real && bd_confirm_real' < /dev/null
  out=$(bd_call eval 'bd_parse_args real up --confirmed-real && bd_confirm_real' 2>&1 < /dev/null)
  t_eq "real 확인: 인자 있음 첫 줄" "실물 망(도메인 6, 서버 net_ds.sh 기본 192.168.0.252)에 붙습니다." "$(sed -n 1p <<< "$out")"
  t_eq "real 확인: 인자 있음 둘째 줄" "(--confirmed-real 인자로 확인함)" "$(sed -n 2p <<< "$out")"
  t_lacks "real 확인: 인자 있음이면 묻지 않음" "[y/N]" "$out"
  t_rc "real 확인: 환경 변수로는 건너뛰지 않음" 1 env BD_CONFIRMED_REAL=1 IPONIC_REAL_CONFIRMED=1 \
       bd_call eval 'bd_parse_args real up && bd_confirm_real' < /dev/null

  # ---- bd_confirm_setup_db (이번 호출의 복사본에서 읽음) ----
  # bd_csd 답 tty|notty [복사본을 만든 뒤 할 일]
  bd_csd() {
    local code='bd_preflight && d=$(bd_make_pg_dir) || exit 9; '"${3:-:}"'; bd_confirm_setup_db "$d" "$BD_SERVICE"; rc=$?; bd_remove_pg_dir "$d"; exit $rc'
    [ "$2" = tty ] && code="${TTY}${code}"
    env IPONIC_DB_DSN=service=ifp_test bd_call eval "$code" <<< "$1"
  }
  bd_reset
  t_rc "setup_db 확인: ifp_test → 0" 0 bd_csd ifp_test tty
  t_eq "setup_db 질문 첫 줄" "접속 설정: $HOME/.pg_service.conf [ifp_test]" "$(sed -n 1p "$T/last.out")"
  t_eq "setup_db 질문 둘째 줄" "DB ifp_test(포트 55432)를 지우고 새로 만듭니다. 주문 · 재고 기록이 모두 사라집니다." "$(sed -n 2p "$T/last.out")"
  line=$(sed -n 3p "$T/last.out")
  t_eq "setup_db 질문 셋째 줄" "주문·운영 관제 PC라면 여기서 멈추세요. 계속하려면 DB 이름을 입력하세요:" "${line% }"
  t_rc "setup_db 확인: ifp → 1" 1 bd_csd ifp tty
  t_has "setup_db 확인: 취소 문구" "취소했습니다" "$(cat "$T/last.out")"
  t_rc "setup_db 확인: 빈 입력 → 1" 1 bd_csd '' tty
  t_rc "setup_db 확인: 터미널 아님 → 1" 1 bd_csd ifp_test notty
  t_has "setup_db 확인: 터미널 문구" "터미널에서만 물을 수 있어 진행하지 않습니다" "$(cat "$T/last.out")"
  t_lacks "setup_db 확인: 터미널 아니면 묻지 않음" "지우고 새로 만듭니다" "$(cat "$T/last.out")"
  t_rc "setup_db 확인: 원본을 바꿔도 복사본으로 → 0" 0 bd_csd ifp_test tty \
    'sed -i "s/^dbname=ifp_test\$/dbname=other_test/" "$HOME/.pg_service.conf"'
  t_has "setup_db 확인: 복사본의 이름을 보임" "DB ifp_test(포트 55432)" "$(cat "$T/last.out")"
  t_rc "setup_db 확인: 원본이 바뀌었음(시험 전제)" 0 grep -qx 'dbname=other_test' "$HOME/.pg_service.conf"
  bd_reset
  printf '%s\n' '[ifp_test]' 'host=127.0.0.1' 'port=55432' > "$T/nodb.conf"
  t_rc "setup_db 확인: dbname 없음 → 1" 1 env PGSERVICEFILE="$T/nodb.conf" bash -c 'source "$BD"; '"${TTY}"'
    IPONIC_DB_DSN=service=ifp_test; bd_preflight && d=$(bd_make_pg_dir) || exit 9; bd_confirm_setup_db "$d" ifp_test; rc=$?; bd_remove_pg_dir "$d"; exit $rc' <<< ifp_test
  t_has "setup_db 확인: dbname 없음 문구" "섹션에서 DB 이름을 찾지 못해 멈춥니다" "$(cat "$T/last.out")"
  t_lacks "setup_db 확인: dbname 없으면 묻지 않음" "지우고 새로 만듭니다" "$(cat "$T/last.out")"
  t_eq "setup_db 확인: 폴더 안 남음" "" "$(pg_dirs)"

  # ---- bd_git_rev (임시 git 저장소) ----
  R="$T/repo"
  mkdir -p "$R/docker/bridge" "$R/pc/service_bridge" "$R/pc/estop"
  for f in docker/bridge/README.md docker/bridge/test_bridge_docker.sh docker/bridge/entrypoint.sh pc/service_bridge/a.py \
           pc/estop/b.py; do
    echo v1 > "$R/$f"
  done
  git -C "$R" init -q 2>/dev/null; git -C "$R" add -A
  git -C "$R" -c user.name=t -c user.email=t@t -c commit.gpgsign=false commit -qm init
  bd_git_reset() { git -C "$R" checkout -q -- . && git -C "$R" clean -qfd; }
  v=$(bd_call bd_git_rev "$R")
  if [[ $v =~ ^[0-9a-f]{7,}$ ]]; then t_rec PASS "git rev 깨끗함"; else t_rec FAIL "git rev 깨끗함 (실제 '$v')"; fi
  echo v2 >> "$R/docker/bridge/README.md"
  t_lacks "README만 고침 → dirty 아님" "+dirty" "$(bd_call bd_git_rev "$R")"; bd_git_reset
  echo v2 >> "$R/docker/bridge/test_bridge_docker.sh"
  t_lacks "셸 시험만 고침 → dirty 아님" "+dirty" "$(bd_call bd_git_rev "$R")"; bd_git_reset
  echo v2 >> "$R/docker/bridge/entrypoint.sh"
  t_eq "entrypoint 고침 → +dirty" "$v+dirty" "$(bd_call bd_git_rev "$R")"; bd_git_reset
  echo new > "$R/pc/service_bridge/새파일.py"
  t_eq "새 파일 → +dirty" "$v+dirty" "$(bd_call bd_git_rev "$R")"; bd_git_reset
  echo v2 >> "$R/pc/estop/b.py"
  t_eq "pc/estop만 고침 → +dirty" "$v+dirty" "$(bd_call bd_git_rev "$R")"; bd_git_reset
  t_has "이미지 입력에 pc/estop" " pc/estop " " $(bd_call eval 'echo "${BD_IMAGE_PATHS[*]}"') "
  t_eq "git 아님 → unknown" unknown "$(bd_call bd_git_rev "$T/home")"

  # ======== bd_main 끝까지 (가짜 docker · ss) ========
  # local up (포그라운드)
  bd_reset
  t_rc "main local up → 0" 0 "${M[@]}" FLEET_DS=10.0.0.5:11811 bd_call bd_main local up < /dev/null
  t_eq "main local up: docker 호출" "$INFO_L
$VER_L
ARGS: $CF up --build
$PS_L" "$(d_log)"
  e=$(d_env)
  t_eq "main local up: compose 전에 ~/.ros 있음" yes "$(cat "$T/compose.ros" 2>/dev/null)"
  t_rc "main local up: IPONIC_UID" 0 grep -qx "IPONIC_UID=$(id -u)" "$T/docker.env"
  t_rc "main local up: IPONIC_GID" 0 grep -qx "IPONIC_GID=$(id -g)" "$T/docker.env"
  t_rc "main local up: IPONIC_NET" 0 grep -qx "IPONIC_NET=local" "$T/docker.env"
  t_rc "main local up: IPONIC_WEB_PORT" 0 grep -qx "IPONIC_WEB_PORT=18080" "$T/docker.env"
  t_rc "main local up: IPONIC_GIT_REV" 0 grep -qE '^IPONIC_GIT_REV=[0-9a-f]{7,}(\+dirty)?$' "$T/docker.env"
  t_rc "main local up: FLEET_DS를 줘도 IPONIC_FLEET_DS 빔" 0 grep -qx "IPONIC_FLEET_DS=" "$T/docker.env"
  t_rc "main local up: IPONIC_FLEET_DOMAIN_ID 빔" 0 grep -qx "IPONIC_FLEET_DOMAIN_ID=" "$T/docker.env"
  pd=$(pg_dir_used)
  t_has "main local up: 접속 폴더 무늬" "$T/run/iponic-bridge-$BD_UID." "$pd"
  t_rc "main local up: 끝나면 폴더 지워짐" 1 test -e "$pd"
  v=$(cat "$T/pgdir.seen" 2>/dev/null)
  t_has "main local up: compose가 본 pgpass" "127.0.0.1:55432:*:postgres:ordpw" "$v"
  t_has "main local up: compose가 본 conf" "[ifp_test]" "$v"
  t_lacks "비밀: docker.log에 ordpw 없음" "ordpw" "$(d_log)"; t_lacks "비밀: docker.env에 ordpw 없음" "ordpw" "$e"
  t_lacks "비밀: docker.log에 logpw 없음" "logpw" "$(d_log)"; t_lacks "비밀: docker.env에 logpw 없음" "logpw" "$e"
  t_rc "main local up: 웹 포트 검사함" 0 grep -qx "ARGS: -ltnH sport = :18080" "$T/ss.log"

  # local up -d
  bd_reset
  t_rc "main local up -d → 0" 0 "${M[@]}" bd_call bd_main local up -d < /dev/null
  t_eq "main local up -d: docker 호출" "$INFO_L
$VER_L
$INS_L
ARGS: $CF up --build -d" "$(d_log)"
  pd=$(pg_dir_used)
  t_rc "main local up -d: 폴더 남음" 0 test -d "$pd"
  bd_reset; prev=$(new_pg_dir)
  t_rc "main local up -d (앞 컨테이너 있음) → 0" 0 "${M[@]}" FAKE_RUNNING_PG_DIR="$prev" bd_call bd_main local up -d < /dev/null
  t_eq "main local up -d (앞 컨테이너 있음): docker 호출" "$INFO_L
$VER_L
$INS_L
ARGS: $CF up --build -d
$PS_L" "$(d_log)"
  t_rc "main local up -d: 앞 폴더 지워짐" 1 test -e "$prev"
  t_rc "main local up -d: 새 폴더 남음" 0 test -d "$(pg_dir_used)"
  bd_reset
  t_rc "main local up -d 실패 → 1" 1 "${M[@]}" FAKE_RUN_RC=1 bd_call bd_main local up -d < /dev/null
  t_eq "main local up -d 실패: 새 폴더 지워짐" "" "$(pg_dirs)"
  bd_reset
  t_rc "main local up -d 실패, 새 폴더를 쓰는 컨테이너 남음 → 1" 1 "${M[@]}" FAKE_RUN_RC=1 FAKE_PS_IDS=c1 \
    FAKE_INUSE_DIR=@IPONIC_PG_DIR bd_call bd_main local up -d < /dev/null
  t_has "main local up -d 실패: 남겨 둡니다" "접속 폴더를 쓰는 컨테이너가 아직 있어 남겨 둡니다: $T/run/iponic-bridge-$BD_UID." "$(cat "$T/last.out")"
  t_rc "main local up -d 실패: 쓰는 폴더 남음" 0 test -d "$(pg_dir_used)"

  # real up
  bd_reset
  t_rc "main real up, 터미널 아님 → 1" 1 "${M[@]}" bd_call bd_main real up < /dev/null
  t_lacks "main real up, 터미널 아님: compose 없음" "$CF" "$(d_log)"
  t_rc "main real up -d, 터미널 아님 → 1" 1 "${M[@]}" bd_call bd_main real up -d < /dev/null
  t_lacks "main real up -d, 터미널 아님: compose 없음" "$CF" "$(d_log)"
  t_eq "main real up, 터미널 아님: 폴더 없음" "" "$(pg_dirs)"
  t_rc "main real up, n → 1" 1 "${M[@]}" bd_call eval "${TTY}bd_main real up" <<< n
  t_lacks "main real up, n: compose 없음" "$CF" "$(d_log)"
  bd_reset
  t_rc "main real up, y → 0" 0 "${M[@]}" FLEET_DS=10.0.0.5:11811 FLEET_DOMAIN_ID=6 bd_call eval "${TTY}bd_main real up" <<< y
  t_has "main real up, y: compose up" "ARGS: $CF up --build" "$(d_log)"
  t_rc "main real up: IPONIC_FLEET_DS" 0 grep -qx "IPONIC_FLEET_DS=10.0.0.5:11811" "$T/docker.env"
  t_rc "main real up: IPONIC_FLEET_DOMAIN_ID" 0 grep -qx "IPONIC_FLEET_DOMAIN_ID=6" "$T/docker.env"
  t_rc "main real up: IPONIC_NET" 0 grep -qx "IPONIC_NET=real" "$T/docker.env"
  bd_reset
  t_rc "main real up -d --confirmed-real, 터미널 아님 → 0" 0 "${M[@]}" bd_call bd_main real up -d --confirmed-real < /dev/null
  t_has "main real up -d --confirmed-real: compose up" "ARGS: $CF up --build" "$(d_log)"
  bd_reset
  t_rc "main real up -d, 바깥 BD_CONFIRMED_REAL=1 · 터미널 아님 → 1" 1 "${M[@]}" BD_CONFIRMED_REAL=1 bd_call bd_main real up -d < /dev/null
  t_lacks "main real up -d, 바깥 값: compose 없음" "$CF" "$(d_log)"

  # down · logs (DSN 없이)
  bd_reset; d=$(new_pg_dir)
  t_rc "main down → 0" 0 env FAKE_RUNNING_PG_DIR="$d" bd_call bd_main down < /dev/null
  t_eq "main down: docker 호출" "$INFO_L
$VER_L
$INS_L
ARGS: $CF down --remove-orphans
$PS_L" "$(d_log)"
  t_rc "main down: 폴더 지워짐" 1 test -e "$d"
  t_rc "main down: IPONIC_PG_DIR=/nonexistent" 0 grep -qx "IPONIC_PG_DIR=/nonexistent" "$T/docker.env"
  t_rc "main down: IPONIC_UID" 0 grep -qx "IPONIC_UID=$(id -u)" "$T/docker.env"
  bd_reset; d=$(new_pg_dir)
  t_rc "main down 실패 → 1" 1 env FAKE_DOWN_RC=1 FAKE_RUNNING_PG_DIR="$d" bd_call bd_main down < /dev/null
  t_rc "main down 실패: 폴더 남음" 0 test -d "$d"
  bd_reset; d=$(new_pg_dir)
  t_rc "main down, run 컨테이너 남음 → 0" 0 env FAKE_RUNNING_PG_DIR="$d" FAKE_PS_IDS=r1 FAKE_INUSE_DIR="$d" bd_call bd_main real down < /dev/null
  t_has "main down, run 컨테이너 남음: 알림" "접속 폴더를 쓰는 컨테이너가 아직 있어 남겨 둡니다: $d. bridge_docker.sh down으로 끈 뒤 다시 지웁니다" "$(cat "$T/last.out")"
  t_rc "main down, run 컨테이너 남음: 폴더 남음" 0 test -d "$d"
  bd_reset
  t_rc "main down, 붙인 폴더가 HOME → 0" 0 env FAKE_RUNNING_PG_DIR="$HOME" bd_call bd_main down < /dev/null
  t_rc "main down: HOME 그대로" 0 test -f "$HOME/.pgpass"
  bd_reset
  t_rc "main down, 컨테이너 없음 → 0" 0 bd_call bd_main down < /dev/null
  t_eq "main down, 컨테이너 없음: docker 호출" "$INFO_L
$VER_L
$INS_L
ARGS: $CF down --remove-orphans" "$(d_log)"
  bd_reset
  t_rc "main logs -f → 0" 0 bd_call bd_main logs -f < /dev/null
  t_eq "main logs -f: 마지막 호출" "ARGS: $CF logs -f" "$(d_log | tail -n 1)"
  t_rc "main logs: IPONIC_PG_DIR=/nonexistent" 0 grep -qx "IPONIC_PG_DIR=/nonexistent" "$T/docker.env"
  bd_reset
  t_rc "main local logs → 0" 0 bd_call bd_main local logs < /dev/null
  t_eq "main local logs: 마지막 호출" "ARGS: $CF logs" "$(d_log | tail -n 1)"

  # tool
  bd_reset
  t_rc "main local tool order → 0" 0 "${M[@]}" bd_call bd_main local tool order --account 1 < /dev/null
  t_eq "main local tool order: docker 호출" "$INFO_L
$VER_L
ARGS: $CF run --rm --build bridge tool order --account 1
$PS_L" "$(d_log)"
  t_rc "main local tool order: 폴더 지워짐" 1 test -e "$(pg_dir_used)"
  bd_reset
  t_rc "main local tool order 실패 → 3" 3 "${M[@]}" FAKE_RUN_RC=3 bd_call bd_main local tool order < /dev/null
  t_eq "main local tool 실패: 폴더 없음" "" "$(pg_dirs)"
  bd_reset
  t_rc "main local tool setup_db, 터미널 아님 → 1" 1 "${M[@]}" bd_call bd_main local tool setup_db < /dev/null
  t_lacks "main local tool setup_db, 터미널 아님: compose 없음" "$CF" "$(d_log)"
  t_eq "main local tool setup_db, 터미널 아님: 폴더 없음" "" "$(pg_dirs)"
  t_rc "main local tool setup_db, 틀린 이름 → 1" 1 "${M[@]}" bd_call eval "${TTY}bd_main local tool setup_db" <<< ifp_wrong
  t_lacks "main local tool setup_db, 틀린 이름: compose 없음" "$CF" "$(d_log)"
  t_eq "main local tool setup_db, 틀린 이름: 폴더 없음" "" "$(pg_dirs)"
  # 질문하는 순간 원본을 바꿔도 compose는 질문 때 읽은 복사본을 받는다
  bd_reset
  t_rc "main local tool setup_db, ifp_test → 0" 0 "${M[@]}" bd_call eval \
    'bd_is_tty() { sed -i "s/^dbname=ifp_test\$/dbname=other_test/" "$HOME/.pg_service.conf"; return 0; }; bd_main local tool setup_db' <<< ifp_test
  t_has "main local tool setup_db: 질문" "DB ifp_test(포트 55432)를 지우고" "$(cat "$T/last.out")"
  t_has "main local tool setup_db: compose run" "ARGS: $CF run --rm --build bridge tool setup_db" "$(d_log)"
  v=$(cat "$T/pgdir.seen" 2>/dev/null)
  t_has "main local tool setup_db: compose가 본 복사본" "dbname=ifp_test" "$v"
  t_lacks "main local tool setup_db: 바뀐 원본은 안 봄" "other_test" "$v"
  t_lacks "비밀: setup_db docker.log에 ordpw 없음" "ordpw" "$(d_log)"; t_lacks "비밀: setup_db docker.env에 ordpw 없음" "ordpw" "$(d_env)"
  t_eq "main local tool setup_db: 폴더 없음" "" "$(pg_dirs)"
  bd_reset
  t_rc "main real tool setup_db → 0 (거절은 entrypoint)" 0 "${M[@]}" bd_call bd_main real tool setup_db < /dev/null
  t_has "main real tool setup_db: compose run" "ARGS: $CF run --rm --build bridge tool setup_db" "$(d_log)"
  t_lacks "main real tool setup_db: 묻지 않음" "지우고 새로 만듭니다" "$(cat "$T/last.out")"

  # 웹 포트 (Review Focus 5)
  bd_reset
  t_rc "main local up, 포트 점유 → 1" 1 "${M[@]}" FAKE_SS_OUT='LISTEN 0 2048 0.0.0.0:18080 0.0.0.0:*' bd_call bd_main local up < /dev/null
  t_lacks "main local up, 포트 점유: compose 없음" "$CF" "$(d_log)"
  t_has "main local up, 포트 점유: 문구" "웹 포트 18080이 이미 쓰이고 있습니다" "$(cat "$T/last.out")"
  t_eq "main local up, 포트 점유: 폴더 없음" "" "$(pg_dirs)"
  bd_reset
  t_rc "main local up, ss 실패 → 1" 1 "${M[@]}" FAKE_SS_RC=1 bd_call bd_main local up < /dev/null
  t_lacks "main local up, ss 실패: compose 없음" "$CF" "$(d_log)"
  t_has "main local up, ss 실패: 문구" "웹 포트를 확인하지 못했습니다(ss 실패)" "$(cat "$T/last.out")"
  bd_reset
  t_rc "main local tool ws_watch, 포트 점유여도 → 0" 0 "${M[@]}" FAKE_SS_OUT='LISTEN 0 2048 0.0.0.0:18080 0.0.0.0:*' \
    bd_call bd_main local tool ws_watch < /dev/null
  t_rc "main local tool ws_watch: ss 부르지 않음" 1 test -e "$T/ss.log"
  t_has "main local tool ws_watch: compose run" "ARGS: $CF run --rm --build bridge tool ws_watch" "$(d_log)"
  bd_reset
  t_rc "main local tool order, 포트 80a → 1" 1 "${M[@]}" IPONIC_WEB_PORT=80a bd_call bd_main local tool order < /dev/null
  t_has "main local tool order, 포트 80a: 문구" "IPONIC_WEB_PORT는 1 ~ 65535의 숫자여야 합니다" "$(cat "$T/last.out")"
  t_lacks "main local tool order, 포트 80a: compose 없음" "$CF" "$(d_log)"
  bd_reset
  t_rc "main local up, 포트 65536 → 1" 1 "${M[@]}" IPONIC_WEB_PORT=65536 bd_call bd_main local up < /dev/null
  t_rc "main local up, 포트 65536: ss 부르지 않음" 1 test -e "$T/ss.log"

  # 그 밖의 멈춤: 검사에서 멈추면 compose를 부르지 않음
  bd_reset
  t_rc "main 인자 없음 → 1" 1 bd_call bd_main < /dev/null
  t_eq "main 인자 없음: docker 부르지 않음" "" "$(d_log)"
  t_rc "main down, docker info 실패 → 1" 1 env FAKE_INFO_RC=1 bd_call bd_main down < /dev/null
  t_lacks "main down, docker info 실패: compose 없음" "$CF" "$(d_log)"
  bd_reset
  t_rc "main local up, DSN 없음 → 1" 1 env IPONIC_MY_DOMAIN=43 IPONIC_WEB_PORT=18080 FAKE_SS_PORT=18080 bd_call bd_main local up < /dev/null
  t_eq "main local up, DSN 없음: docker 호출" "$INFO_L
$VER_L" "$(d_log)"
  bd_reset
  mkdir -p "$T/ro"; chmod 500 "$T/ro"
  t_rc "main local up, 접속 폴더 못 만듦 → 1" 1 "${M[@]}" XDG_RUNTIME_DIR="$T/ro" bd_call bd_main local up < /dev/null
  t_has "main local up, 접속 폴더 못 만듦: 문구" "접속 폴더를 만들지 못했습니다" "$(cat "$T/last.out")"
  t_lacks "main local up, 접속 폴더 못 만듦: compose 없음" "$CF" "$(d_log)"
  chmod 700 "$T/ro"

  # compose는 부른 쪽의 표준 입력을 그대로 받는다(비대화형 bash의 & 가 /dev/null로 바꾸지 않게)
  bd_reset; echo hello > "$T/stdin.txt"
  t_rc "main local tool order, 표준 입력이 파일 → 0" 0 "${M[@]}" bd_call bd_main local tool order < "$T/stdin.txt"
  t_eq "main local tool order: compose 표준 입력이 부른 쪽 것" "$T/stdin.txt" "$(cat "$T/compose.stdin" 2>/dev/null)"
  bd_reset
  t_rc "main local up, 표준 입력이 파일 → 0" 0 "${M[@]}" bd_call bd_main local up < "$T/stdin.txt"
  t_eq "main local up: compose 표준 입력이 부른 쪽 것" "$T/stdin.txt" "$(cat "$T/compose.stdin" 2>/dev/null)"

  # XDG_RUNTIME_DIR가 링크: docker가 링크를 푼 경로를 보여도 쓰는 중인 폴더를 지우지 않음
  bd_reset
  mkdir -m 700 "$T/realrun"; ln -sfn "$T/realrun" "$T/lnrun"
  t_rc "링크 XDG, up -d 실패, 쓰는 컨테이너 있음 → 1" 1 "${M[@]}" XDG_RUNTIME_DIR="$T/lnrun" FAKE_RUN_RC=1 \
    FAKE_PS_IDS=c1 FAKE_INUSE_DIR=@IPONIC_PG_DIR_REAL bd_call bd_main local up -d < /dev/null
  t_has "링크 XDG, up -d 실패: 남겨 둡니다" "접속 폴더를 쓰는 컨테이너가 아직 있어 남겨 둡니다: $T/realrun/iponic-bridge-$BD_UID." "$(cat "$T/last.out")"
  t_eq "링크 XDG, up -d 실패: 폴더 남음" 1 "$(compgen -G "$T/realrun/iponic-bridge-*" | wc -l)"
  pd=$(pg_dir_used)
  t_eq "링크 XDG: 넘긴 IPONIC_PG_DIR은 링크를 푼 경로" "$(readlink -f -- "$pd")" "$pd"
  rm -rf -- "$T/realrun"/iponic-bridge-*
  bd_reset
  t_rc "링크 XDG, tool, 쓰는 컨테이너 있음 → 0" 0 "${M[@]}" XDG_RUNTIME_DIR="$T/lnrun" \
    FAKE_PS_IDS=c1 FAKE_INUSE_DIR=@IPONIC_PG_DIR_REAL bd_call bd_main local tool order < /dev/null
  t_has "링크 XDG, tool: 남겨 둡니다" "남겨 둡니다: $T/realrun/iponic-bridge-$BD_UID." "$(cat "$T/last.out")"
  t_eq "링크 XDG, tool: 폴더 남음" 1 "$(compgen -G "$T/realrun/iponic-bridge-*" | wc -l)"
  rm -rf -- "$T/realrun"/iponic-bridge-*
  bd_reset
  t_rc "링크 XDG, tool, 컨테이너 없음 → 0" 0 "${M[@]}" XDG_RUNTIME_DIR="$T/lnrun" bd_call bd_main local tool order < /dev/null
  t_eq "링크 XDG, tool, 컨테이너 없음: 폴더 지워짐" 0 "$(compgen -G "$T/realrun/iponic-bridge-*" | wc -l)"

  # 링크 · 다른 폴더에서 부름 (Review Focus 4)
  bd_reset
  mkdir -p "$T/link" "$T/ws/src"
  ln -sfn "$BD" "$T/link/bridge_docker.sh"
  ln -sfn "$ROOT" "$T/ws/src/roscamp-repo-2"
  t_rc "링크 파일 · / 에서 logs → 0" 0 bash -c 'cd / && exec "$0" logs' "$T/link/bridge_docker.sh" < /dev/null
  t_eq "링크 파일: -f 뿌리" "ARGS: $CF logs" "$(d_log | tail -n 1)"
  bd_reset
  t_rc "링크 폴더 · / 에서 local up → 0" 0 "${M[@]}" bash -c 'cd / && exec "$0" local up' \
    "$T/ws/src/roscamp-repo-2/tools/run/bridge_docker.sh" < /dev/null
  t_has "링크 폴더: -f 뿌리" "ARGS: $CF up --build" "$(d_log)"
  t_lacks "링크 폴더: 가짜 docker 밖 호출 없음" "UNEXPECTED" "$(d_log)"
  t_rc "bridge_docker.sh 실행 비트" 0 test -x "$BD"

  # ---- 신호 (bd_wait_child) ----
  bd_sig_case "TERM(스크립트에만)" pid TERM 143 5
  v=$(cat "$T/compose.sigign" 2>/dev/null)
  if [ -n "$v" ]; then t_eq "compose SIGINT 무시 안 함" 0 "$(( 0x$v & 0x2 ))"
  else t_rec FAIL "compose SIGINT 무시 안 함 (sigign 없음)"; fi
  t_eq "TERM(스크립트에만): compose가 받은 신호" TERM "$(cat "$T/signals" 2>/dev/null)"
  bd_sig_case "INT(프로세스 그룹)" group INT 130 5
  t_eq "INT(프로세스 그룹): compose는 INT 한 번만" INT "$(cat "$T/signals" 2>/dev/null)"
  bd_sig_case "TERM 무시하는 compose → KILL" pid TERM 143 40 FAKE_COMPOSE_IGNORE_TERM=1 FAKE_COMPOSE_SLEEP=90
  t_case "KILL은 30초 뒤" '[ "$(cat "$T/sig.ms")" -ge 29500 ] && t_rec PASS "KILL은 30초 뒤"'
  t_has "KILL: down 안내" "bridge_docker.sh down으로 끄세요" "$(cat "$T/sig.out")"
  t_eq "KILL: compose가 받은 신호" TERM "$(cat "$T/signals" 2>/dev/null)"

  # setup_db 질문을 기다리는 중 Ctrl+C(그룹에 INT) → compose 없이 130, 접속 폴더 지워짐
  local pid i
  bd_reset
  rm -f -- "$T/q.fifo"; mkfifo "$T/q.fifo"
  env "${BDM[@]}" sigrun bd_call eval 'bd_is_tty() { return 0; }; bd_main local tool setup_db' \
    0<> "$T/q.fifo" > "$T/q.out" 2>&1 &
  pid=$!
  echo "$pid" >> "$T/bg.pids"
  for ((i = 0; i < 100; i++)); do
    grep -q "DB 이름을 입력하세요" "$T/q.out" 2>/dev/null && break
    sleep 0.1
  done
  t_rc "질문 중 Ctrl+C: 질문이 떴음" 0 grep -q "DB 이름을 입력하세요" "$T/q.out"
  t_has "질문 중 Ctrl+C: 접속 폴더가 있었음" "$T/run/iponic-bridge-$BD_UID." "$(pg_dirs)"
  kill -INT -- "-$pid" 2>/dev/null
  timeout 10 tail --pid="$pid" -f /dev/null
  kill -KILL -- "-$pid" 2>/dev/null
  wait "$pid"; rc=$?
  sed -i "/^$pid\$/d" "$T/bg.pids"
  t_eq "질문 중 Ctrl+C: 종료 130" 130 "$rc"
  t_eq "질문 중 Ctrl+C: 폴더 지워짐" "" "$(pg_dirs)"
  t_lacks "질문 중 Ctrl+C: compose 없음" "compose -p" "$(d_log)"
}

# ======================================================================
sec_image_files() {
  local D="$ROOT/docker/bridge/Dockerfile" C="$ROOT/docker/bridge/compose.yaml" dtxt
  # .dockerignore: 브리지 설계 4.2 목록 + 주행 관제 이미지(docker/fleet) 경로. 이름 차단 줄(P-20)은 목록 끝에 있음
  t_eq ".dockerignore 목록" "$(cat <<'EOF'
# 저장소 뿌리를 빌드 맥락으로 쓰는 모든 이미지에 아래 `*`가 걸립니다. 다른 이미지를 더하면 필요한 경로를 다시 `!`로 넣으세요.
*
!interfaces/fleet_interfaces
!pc/fleet_core
!pc/service_bridge
!pc/requirements.txt
!tools/net/net_ds.sh
!design/db/order_db.sql
!design/db/order_db_extra.sql
!docker/bridge
!pc/fleet_manager
!pc/estop
!pc/central
!sim/fake_robots
!pode/pode_fsm
!pode/pode_nav_config
!bringup/iponic_bringup
!docker/fleet
!pode/pode_dock
!pode/pode_vision
!pode/podeamr
!config/robots.yaml
# 허용한 폴더 안에서도 다시 막음
**/__pycache__
**/.pytest_cache
**/.ruff_cache
**/secrets
**/.env*
**/*.pem
**/*.key
**/.pgpass*
**/pg_service.conf
**/.pg_service.conf
**/postgres_password
EOF
)" "$(cat "$ROOT/.dockerignore" 2>/dev/null)"

  # Dockerfile 정적 검사
  dtxt=$(cat "$D" 2>/dev/null)
  t_rc   "Dockerfile 있음" 0 test -f "$D"
  t_rc   "바탕"          0 grep -qE '^FROM ros:jazzy-ros-base(@sha256:[0-9a-f]+)?$' "$D"
  t_eq   "COPY . 금지"   "" "$(grep -E '^\s*(COPY|ADD)(\s+--\S+)*\s+\.\s' "$D" 2>/dev/null)"
  t_eq   "ADD 안 씀"     "" "$(grep -E '^\s*ADD\s' "$D" 2>/dev/null)"
  t_eq   "docker/bridge 통째 복사 안 함" "" "$(grep -E '^\s*COPY\s.*docker/bridge/?\s' "$D" 2>/dev/null)"
  t_has  "ENTRYPOINT JSON" 'ENTRYPOINT ["/opt/iponic/docker/bridge/entrypoint.sh"]' "$dtxt"
  t_has  "rosdep 범위"   "-t buildtool -t build -t exec" "$dtxt"
  t_has  "skip-keys"     '--skip-keys "rviz2 nav2_rviz_plugins python3-fastapi python3-uvicorn python3-websockets python3-httpx"' "$dtxt"
  t_has  "rosdep 경로"   "--from-paths interfaces/fleet_interfaces pc/fleet_core pc/service_bridge pc/estop" "$dtxt"
  t_has  "estop package.xml 먼저 복사" "COPY pc/estop/package.xml pc/estop/package.xml" "$dtxt"
  t_has  "estop 복사"    "COPY pc/estop pc/estop" "$dtxt"
  t_has  "estop 빌드"    "colcon build --packages-select estop" "$dtxt"
  # compose 정적 검사 (비상정지, TT-185)
  local ctxt; ctxt=$(cat "$C" 2>/dev/null)
  t_has  "compose IPONIC_ESTOP_PORT" 'IPONIC_ESTOP_PORT: ${IPONIC_ESTOP_PORT:-8100}' "$ctxt"
  t_has  "compose IPONIC_ESTOP_URL"  'IPONIC_ESTOP_URL: ${IPONIC_ESTOP_URL:-}' "$ctxt"
  t_has  "compose 상태 파일 마운트"  '${HOME}/.ros:/run/iponic_ros' "$ctxt"
  t_lacks "compose /tmp/home/.ros 안 붙임" "/tmp/home/.ros" "$ctxt"
  t_has  "python3-venv"  "python3-venv" "$dtxt"
  t_has  "venv 위치"     "--system-site-packages /opt/venv" "$dtxt"
  t_has  "시험 의존 뺌"  "grep -vE '^(pytest|httpx)" "$dtxt"
  t_lacks "symlink 없음" "--symlink-install" "$dtxt"
  t_lacks "USER 없음"    "USER " "$dtxt"
  t_has  "IPONIC_REPO"   "IPONIC_REPO=/opt/iponic" "$dtxt"
  t_rc   "ARG가 빌드 뒤" 0 test "$(grep -n '^ARG IPONIC_GIT_REV' "$D" | cut -d: -f1)" -gt "$(grep -n 'colcon build' "$D" | tail -1 | cut -d: -f1)"

  # compose config (진짜 docker CLI, 데몬 필요 없음)
  if [ -z "$REAL_DOCKER" ] || ! "$REAL_DOCKER" compose version > /dev/null 2>&1; then
    t_skip "compose config" "docker CLI 또는 compose 플러그인 없음"
    return 0
  fi
  local cfg rc
  cfg_run() {   # cfg_run [env…] : 깨끗한 환경에서 compose config
    env -i PATH="$PATH" HOME="$T/home" "$@" \
      "$REAL_DOCKER" compose -p iponic-bridge -f "$C" config 2> "$T/cfg.err"
  }
  cfg=$(cfg_run IPONIC_UID=1000 IPONIC_GID=1000 IPONIC_PG_DIR="$T/pg" ROS_DOMAIN_ID=99); rc=$?
  t_eq  "compose config 종료" 0 "$rc"
  t_has "network_mode host"   "network_mode: host" "$cfg"
  t_has "ipc host"            "ipc: host" "$cfg"
  t_has "init"                "init: true" "$cfg"
  t_has "user"                "user: 1000:1000" "$cfg"
  t_has "stop_grace_period"   "stop_grace_period: 15s" "$cfg"
  t_has "image"               "image: iponic/bridge:dev" "$cfg"
  t_has "build arg"           "IPONIC_GIT_REV: unknown" "$cfg"
  t_has "PGSERVICEFILE"       "PGSERVICEFILE: /run/pg/pg_service.conf" "$cfg"
  t_has "PGPASSFILE"          "PGPASSFILE: /run/pg/pgpass" "$cfg"
  t_has "HOME"                "HOME: /tmp/home" "$cfg"
  t_has "ROS_LOG_DIR"         "ROS_LOG_DIR: /tmp/ros_log" "$cfg"
  t_has "IPONIC_MODE 기본"    "IPONIC_MODE: NORMAL" "$cfg"
  t_has "IPONIC_WEB_HOST 기본" "IPONIC_WEB_HOST: 0.0.0.0" "$cfg"
  t_rc  "IPONIC_WEB_PORT 기본" 0 grep -qE 'IPONIC_WEB_PORT: "?8000"?$' <<< "$cfg"
  t_has "접속 폴더 마운트"    "target: /run/pg" "$cfg"
  t_has "접속 폴더 읽기 전용" "read_only: true" "$cfg"
  t_has "comm 마운트"         "target: /run/iponic_logs/comm" "$cfg"
  t_has "비상정지 상태 마운트" "target: /run/iponic_ros" "$cfg"
  t_rc  "IPONIC_ESTOP_PORT 기본" 0 grep -qE 'IPONIC_ESTOP_PORT: "?8100"?$' <<< "$cfg"
  t_lacks "restart 없음"      "restart:" "$cfg"
  t_lacks "depends_on 없음"   "depends_on" "$cfg"
  t_lacks "ROS_DOMAIN_ID 안 넘김" "ROS_DOMAIN_ID" "$cfg"
  cfg_run IPONIC_GID=1000 IPONIC_PG_DIR="$T/pg" > /dev/null; rc=$?
  t_rc  "IPONIC_UID 없으면 실패(종료 ≠ 0)" 0 test "$rc" -ne 0
  cfg_run IPONIC_UID=1000 IPONIC_GID=1000 > /dev/null; rc=$?
  t_rc  "IPONIC_PG_DIR 없으면 실패(종료 ≠ 0)" 0 test "$rc" -ne 0
  # DSN 없이도 config가 됨(down · logs)
  cfg_run IPONIC_UID=1000 IPONIC_GID=1000 IPONIC_PG_DIR=/nonexistent > /dev/null; rc=$?
  t_eq  "DSN 없이 종료 0" 0 "$rc"
}

# ---- 새 묶음(sec_bridge_docker · sec_image_files)은 이 줄 위에 더함 ----

# ======================================================================
# 실행
make_fakes
for _sec in sec_entrypoint sec_bridge_docker sec_image_files; do
  if declare -F "$_sec" > /dev/null; then "$_sec"; fi
done

_pass=$(grep -c '^PASS ' "$T/results")
_fail=$(grep -c '^FAIL ' "$T/results")
_skip=$(grep -c '^SKIP ' "$T/results")
grep '^SKIP ' "$T/results"
echo "통과 $_pass · 실패 $_fail · 건너뜀 $_skip"
[ "$_fail" -eq 0 ]
