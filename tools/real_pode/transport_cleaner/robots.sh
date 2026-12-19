#!/usr/bin/env bash
# 운반 2 + 청소 1 실물 판의 로봇 셋(또는 운반 1 + 청소 1의 둘)을 PC에서 ssh로 띄우고 내린다(안내: README.md)
#   robots.sh start TAG   # 로봇마다 bag → start.sh(DOCK_STUB=1, PEER_ROBOTS 셋) → cpu_log
#                         # 한 대씩: 시작 자리 순서(P-1 청소 → P-2 → P-3). 앞 로봇의 /<ns>/state가 IDLE이 된 뒤에 다음을 켠다
#                         # (IDLE_TIMEOUT 기본 90 s 안에 IDLE이 안 되면 거기서 멈추고 0이 아닌 값으로 끝난다. 켠 로봇은 그대로 둔다)
#                         # PARALLEL=1 robots.sh start TAG 는 예전처럼 세 대를 동시에 켠다
#                         # LOC_TRUST=0 robots.sh start TAG 는 세 대 모두 시작 자리 확인(loc_trust, 기본 켬)을 끈다
#                         # NAV_CTL · NAV_PLANNER · LOCAL_INFLATION을 주면 운반 로봇 start.sh 명령 앞에 붙인다(청소 로봇은 CLEANER_NAV=1일 때만)
#                         # 청소 로봇(CLEANER)은 길 유지(PLAN_KEEP)를 끈 채 켠다. CLEANER_PLAN_KEEP=1이면 켠 채(운반 로봇과 같게)
#                         # KEEP_TIMED=1이면 길 유지 시간 조건을 켠다(NAV_CTL과 같은 로봇에 붙고, 길 유지를 끈 청소 로봇에는 붙이지 않는다)
#                         # PLAN_FAIL_RETRY=1(길 만들기 실패 재시도, 기본 끔)도 운반 로봇 start.sh에만 붙인다
#                         # AISLE_FIRST=1이면 운반 로봇 start.sh 명령 앞에 AISLE_FIRST=1을 붙인다(청소 로봇은 안 받음, 로봇 start.sh의 스위치)
#                         # RPP_CENTER=1(통로 가운데 맞추기)도 AISLE_FIRST처럼 운반 로봇에만 붙인다
#                         # NO_JSP=1이면 운반 · 청소 로봇 모두의 start.sh 명령 앞에 NO_JSP=1을 붙인다(joint_state_publisher 끔)
#                         # NO_JOINT_STATES · POSE_RELAY · FSM_LEAN · WATCHDOG_CPP · NAV_LEAN=1도 같다(CPU 줄이기). BAG_LEAN=1은 bag_record.sh 앞에 붙인다
#                         # POSE_HOLD=1(마지막 자세 보내기, 기본 끔)도 모든 로봇 start.sh에 붙인다
#                         # BAG_COSTMAP=1이면 로봇마다 bag에 전역 · 지역 costmap을 더한다(로봇 bag_record.sh의 스위치)
#   robots.sh stop        # 세 대를 동시에 내린다(정지 기록 → start.sh가 띄운 것 → bag → cpu_log). 비상 정지에도 쓴다
#   robots.sh status      # 로봇마다 launch · bag · cpu_log가 도는지
# HOSTS="pode1=pinky@<주소> pode2=pinky@<주소> pode3=pinky@<주소>"가 필요하다(conf.sh가 설정 파일에서도 읽는다). 두 대면 둘만 적는다
# 시작 자리(v7, 북쪽): 청소 로봇 CLEANER(기본 pode2)는 집 P-1, 나머지 둘은 HOSTS에 적은 순서대로 P-2 · P-3
# 한 대라도 실패하면(ssh 포함) 0이 아닌 값으로 끝난다. 시험: test_robots.sh
set -uo pipefail
T0=$(date +%s%N)   # 부른 때(PC 시계, ns). start · stop의 순서는 이것으로 정한다
[[ $T0 =~ ^[0-9]{18,19}$ ]] || { echo "date가 숫자(ns)를 내지 않음: '$T0'"; exit 2; }
here=$(dirname "$(readlink -f "$0")")
# 프로필은 시작 스위치만 담으므로 start만 읽는다. stop · status(비상 정지)는 프로필을 읽지 않아 깨진 프로필이
# 닿는 로봇을 바꾸지 못한다(주소는 설정 파일 · 환경). 설정을 다 읽지 못하면 start만 멈추고 stop · status는 계속한다
[ "${1:-}" = start ] || unset PROFILE
if ! source "$here/conf.sh"; then
  [ "${1:-}" = start ] && exit 2
  echo "경고: 설정을 다 읽지 못했지만 ${1:-} 는 계속한다"
fi
source "$here/fleet_params.sh" || exit 2
declare -A HOST POSE SEEN
NAMES=()
[ -n "${HOSTS:-}" ] || { echo "HOSTS가 필요하다: pode1=pinky@<주소> pode2=... pode3=..."; exit 2; }
for pair in $HOSTS; do
  ns=${pair%%=*}; h=${pair#*=}
  [[ $pair == *=* && $ns =~ ^pode[0-9]+$ && $h =~ ^[A-Za-z0-9_.-]+@[A-Za-z0-9_.-]+$ && -z ${HOST[$ns]:-} && -z ${SEEN[${h#*@}]:-} ]] \
    || { echo "bad HOSTS entry (이름 · 주소는 겹치지 않아야 한다): $pair"; exit 2; }
  HOST[$ns]=$h; SEEN[${h#*@}]=1; NAMES+=("$ns")
done
[[ ${#NAMES[@]} == [23] ]] || { echo "HOSTS는 로봇 둘 또는 셋이어야 한다"; exit 2; }
CLEANER=${CLEANER:-pode2}
# 시작 자리는 start만 쓴다. stop · status는 CLEANER가 틀려도 세 대에 닿아야 한다
place() {
  [[ $CLEANER =~ ^pode[0-9]+$ && -n ${HOST[$CLEANER]:-} ]] \
    || { echo "CLEANER($CLEANER)가 HOSTS 안에 있어야 한다"; exit 2; }
  local spots=("0.38 0.10 1.5708" "0.64 0.10 1.5708") i=0 ns
  for ns in "${NAMES[@]}"; do
    if [ "$ns" = "$CLEANER" ]; then POSE[$ns]="0.12 0.10 1.5708"; else POSE[$ns]=${spots[$i]}; i=$((i + 1)); fi
  done
}
PEERS=$(IFS=,; echo "${NAMES[*]}")
SSH=(ssh -o BatchMode=yes -o ConnectTimeout=5)
IDLE_TIMEOUT=${IDLE_TIMEOUT:-90}
IDLE_POLL=${IDLE_POLL:-2}

# 로봇 셋에 같은 일을 동시에 시키고, 한 대라도 실패하면 1
each() {
  local ns p pids=() bad=0
  for ns in "${NAMES[@]}"; do
    ( "$@" "$ns" 2>&1 | sed "s/^/[$ns] /" ) &
    pids+=($!)
  done
  for p in "${pids[@]}"; do wait "$p" || bad=1; done
  return $bad
}

# 순서는 PC 시계의 "부른 때"로 정한다. start는 부른 때 T0(ns)를 들고 가고, stop은 부른 때를 로봇의 logs/estop.log에 한 줄 덧붙인다.
# start는 T0 이상인 정지 기록이 있으면(정지를 먼저 불렀거나 같은 때) 출발하지 않는다. 로봇에 닿은 순서는 상관없다.
# 그래서 정지보다 먼저 불렀지만 늦게 닿은 start도, 기다리는 사이에 온 정지도 막히고, 정지 뒤에 부른 start는 새 시작으로 출발한다.
# start는 정지 기록을 지우거나 옮기지 않는다(덧붙이기만 하므로 엇갈려도 정지가 사라지지 않는다). 같은 PC의 시계만 비교한다.
# 시작은 로봇의 시작 잠금(logs/start.gate)을 쥔 채 하고, 잠금을 잡은 뒤 · bag 뒤 · start.sh 뒤에 기록을 본다.
# 정지는 기록을 먼저 남기고 바로 내린 뒤 이 잠금을 기다려 한 번 더 내린다. 그래서 stop이 돌아오면 그때 닿아 있던 시작은 모두 내려가 있다
# 청소 로봇까지 모든 로봇의 start.sh에 1일 때만 붙이는 스위치
ALL_SW="NO_JSP NO_JOINT_STATES POSE_RELAY FSM_LEAN WATCHDOG_CPP NAV_LEAN POSE_HOLD"
# 로봇 start.sh 앞에 붙일 주행 스위치(NV)와 그 이름(NVK). 운반 로봇만 받고, 청소 로봇은 CLEANER_NAV=1일 때만 받는다.
# 값은 start에서 [a-z0-9,.]만 남게 확인했으므로 ssh 명령줄에 그대로 넣어도 된다
nav_env() {
  local v
  NV= NVK=
  # AISLE_FIRST · PLAN_FAIL_RETRY는 운반 로봇만 받는다(CLEANER_NAV와 상관없음). 1일 때만 붙인다
  [ "$1" != "$CLEANER" ] && [ "${AISLE_FIRST:-}" = 1 ] && { NV+="AISLE_FIRST=1 "; NVK+=" AISLE_FIRST"; }
  [ "$1" != "$CLEANER" ] && [ "${PLAN_FAIL_RETRY:-}" = 1 ] && { NV+="PLAN_FAIL_RETRY=1 "; NVK+=" PLAN_FAIL_RETRY"; }
  [ "$1" != "$CLEANER" ] && [ "${RPP_CENTER:-}" = 1 ] && { NV+="RPP_CENTER=1 "; NVK+=" RPP_CENTER"; }
  for v in $ALL_SW; do
    [ "${!v:-}" = 1 ] && { NV+="$v=1 "; NVK+=" $v"; }
  done
  [ "$1" = "$CLEANER" ] && [ "${CLEANER_NAV:-}" != 1 ] && return 0
  for v in NAV_CTL NAV_PLANNER LOCAL_INFLATION KEEP_TIMED; do
    # 길 유지를 끈 청소 로봇에 시간 조건을 붙이면 start.sh가 거절한다
    [ "$v" = KEEP_TIMED ] && [ "$1" = "$CLEANER" ] && [ -n "${CK:-}" ] && continue
    [ -n "${!v:-}" ] && { NV+="$v=${!v} "; NVK+=" $v"; }
  done
  return 0
}

# 원격 확인 조각: NVK의 이름마다 로봇 start.sh의 주석 아닌 줄이 그 변수를 펼치는지($NAME · ${NAME...}) 본다.
# 쓰지 않으면 넘긴 값이 조용히 무시되므로(스위치가 없는 묶음) 그 자리에서 1로 끝낸다
nav_chk() {
  local v q out=
  for v in $NVK; do
    q='\$\{?'"$v"'([^A-Za-z0-9_]|$)'
    out+="; grep -v '^[[:space:]]*#' start.sh | grep -qE '$q' || { echo '이 로봇의 start.sh는 $v를 쓰지 않는다(스위치가 없는 묶음): 출발하지 않음'; exit 1; }"
  done
  printf %s "$out"
}

# 원격 확인 조각: BAG_COSTMAP · BAG_LEAN을 넘길 때 로봇 bag_record.sh의 주석 아닌 줄이 그 변수를 펼치는지($이름 · ${이름...}) 본다
# (옛 묶음은 조용히 무시한다)
bag_chk() {
  local v q
  for v in BAG_COSTMAP BAG_LEAN; do
    [[ $BC == *"$v=1 "* ]] || continue
    q='\$\{?'"$v"'([^A-Za-z0-9_]|$)'
    printf %s "; grep -v '^[[:space:]]*#' bag_record.sh | grep -qE '$q' || { echo '이 로봇의 bag_record.sh는 ${v}을 쓰지 않는다: 출발하지 않음'; exit 1; }"
  done
}

# 사전 확인(아무것도 켜지 않음): 이 로봇에 넘길 스위치가 있으면 start.sh · bag_record.sh가 쓰는지 본다
nav_pre_one() {
  nav_env "$1"
  [ -n "$NVK$BC" ] || return 0
  "${SSH[@]}" "${HOST[$1]}" "cd ~/nav2fleet_real || exit 1$(nav_chk)$(bag_chk)"
}

start_one() {
  local ns=$1 chk= pk=
  nav_env "$ns"
  # 스위치를 넘길 때만 사전 확인을 한 번 더 한다(사전 확인과 시작 사이에 묶음이 바뀌어도)
  [ -n "$NVK" ] && chk=$(nav_chk)
  chk+=$(bag_chk)
  [ "$ns" = "$CLEANER" ] && pk=$CK
  "${SSH[@]}" "${HOST[$ns]}" "cd ~/nav2fleet_real && mkdir -p logs || exit 1
    stopped() { local s r=1; [ -e logs/estop.log ] || [ -L logs/estop.log ] || return 1
      [ -f logs/estop.log ] || return 0; exec 7< logs/estop.log || return 0
      while read -r s <&7 || [ -n \"\$s\" ]; do [[ \$s =~ ^[0-9]+\$ ]] && [ \"\$s\" -ge $T0 ] && { r=0; break; }; done; exec 7<&-; return \$r; }
    exec 8> logs/start.gate && flock 8 || exit 1
    if stopped; then echo '이 시작보다 새 정지 기록이 있어 출발하지 않음'; exit 3; fi$chk
    ${BC}./bag_record.sh start $ns $TAG 8>&- || exit 1
    if stopped; then echo '정지 기록이 있어 출발하지 않음'; ./bag_record.sh stop 8>&-; exit 3; fi
    ${LT}${NV}${pk}DOCK_STUB=1 PEER_ROBOTS=$PEERS ./start.sh $ns ${POSE[$ns]} 8>&- \
      || { ./stop.sh 8>&-; ./bag_record.sh stop 8>&-; exit 1; }
    if stopped; then echo '정지 기록이 있어 내림'; ./stop.sh 8>&-; ./bag_record.sh stop 8>&-; exit 3; fi
    nohup python3 cpu_log.py --out logs/cpu_$TAG.csv --match component_container --match pode_fsm \
      > logs/cpu_$TAG.log 2>&1 < /dev/null 8>&- &
    echo \$! > logs/cpu.pid
    echo '$ns 시작${NV:+ (${NV% })}'"
}

# cpu_log는 비대화형 셸에서 SIGINT 무시를 물려받으므로 TERM으로 멈춘다.
# pid가 이 폴더에서 도는 "python3 cpu_log.py --out logs/cpu_..."일 때만 보낸다
stop_one() {
  "${SSH[@]}" "${HOST[$1]}" "t=$T0;"'cd ~/nav2fleet_real || exit 1
    bad=0
    # 부른 때를 덧붙인다(O_APPEND 한 번의 쓰기라 다른 정지 · 시작과 엇갈려도 사라지지 않는다)
    # 앞에 줄바꿈을 넣는다: 파일 끝에 쓰다 끊긴 줄이 있어도 새 시각이 그 줄에 붙어 숫자가 아니게 되지 않는다(읽는 쪽은 빈 줄을 건너뛴다)
    # 경로가 심볼릭 링크이거나 있는데 보통 파일이 아니면(FIFO면 열기에서 막힌다) 덧붙이지 않고 바로 내린다
    { mkdir -p logs && [ ! -L logs/estop.log ] && { [ ! -e logs/estop.log ] || [ -f logs/estop.log ]; } \
      && printf "\n%s\n" "$t" >> logs/estop.log; } || { echo "정지 기록을 못 남김"; bad=1; }
    # 먼저 바로 내린다(시작이 잠금을 쥐고 오래 걸려도 정지가 늦지 않게)
    ./stop.sh || echo "첫 내리기 실패(잠금 뒤에 다시 내린다)"
    # 도는 시작이 있으면 끝나기를 기다린다(시작은 기록을 보고 스스로 그만둔다). 못 잡아도 내리기는 한다
    { exec 8> logs/start.gate && flock -w 120 8; } || { echo "시작 잠금을 못 잡음"; bad=1; }
    ./stop.sh 8>&- || bad=1
    ./bag_record.sh stop 8>&- || bad=1
    p=$(cat logs/cpu.pid 2>/dev/null)
    if [[ $p =~ ^[1-9][0-9]*$ ]] && [[ $(ps -o args= -p "$p") == "python3 cpu_log.py --out logs/cpu_"* ]] \
        && [ "$(readlink "/proc/$p/cwd")" = "$(pwd -P)" ]; then
      kill -TERM "$p"
      for _ in 1 2 3 4 5 6 7 8 9 10; do kill -0 "$p" 2>/dev/null || break; sleep 0.5; done
      if kill -0 "$p" 2>/dev/null; then echo "cpu_log $p 안 멈춤"; bad=1; else rm -f logs/cpu.pid; fi
    else
      rm -f logs/cpu.pid
    fi
    if [ $bad = 0 ]; then echo 내림; else echo "내리기 실패"; exit 1; fi'
}

# 로봇의 /<ns>/state 문자열을 출력한다(못 읽으면 빈 문자열). 시험은 가짜 ros2로 바꾼다
get_state() {
  timeout 15 ros2 topic echo "/$1/state" --qos-reliability best_effort --once --timeout 10 2> /dev/null \
    | sed -n 's/^state: *//p' | head -1 | tr -d "\"' "
}

# 로봇에 이 시작(T0) 이후의 정지 기록이 없다고 확인되면 1, 그 밖(기록 있음, ssh 실패, 읽지 못함)은 0.
# 기록이 있는지 모를 때도 0이라 다음 로봇을 켜지 않는다: 비상 정지 뒤에 켜는 길을 막는다.
# 읽는 법은 start_one의 stopped와 같고(열기 실패는 정지), logs 폴더를 읽고 들어갈 수 있을 때만 '기록 없음'을 믿는다
stop_seen() {
  local r
  r=$("${SSH[@]}" "${HOST[$1]}" "L=~/nav2fleet_real/logs; f=\$L/estop.log
    if [ -e \$f ] || [ -L \$f ]; then
      [ -f \$f ] && exec 7< \$f || { echo UNKNOWN; exit 0; }
      while read -r s <&7 || [ -n \"\$s\" ]; do [[ \$s =~ ^[0-9]+\$ ]] && [ \"\$s\" -ge $T0 ] && { echo SET; exit 0; }; done
      echo CLEAR
    elif [ -d \$L ] && [ -r \$L ] && [ -x \$L ]; then echo CLEAR; else echo UNKNOWN; fi" 2> /dev/null) || return 0
  [ "$r" != CLEAR ]
}

# 한 대씩 켠다. 앞 로봇이 IDLE이 된 뒤에 다음을 켜고, 시간 안에 IDLE이 안 되거나 그 사이 stop이 다녀가면 거기서 멈춘다.
# 다음 로봇 전에는 이미 켠 로봇을 모두 본다(정지가 일부 로봇에만 닿았어도 남은 로봇을 켜지 않게)
start_seq() {
  local ns st t0 done_ns started=() order=("$CLEANER")
  for ns in "${NAMES[@]}"; do [ "$ns" = "$CLEANER" ] || order+=("$ns"); done
  for ns in "${order[@]}"; do
    for done_ns in "${started[@]}"; do
      if stop_seen "$done_ns"; then
        echo "[$ns] $done_ns에 이 시작 뒤의 정지 기록이 있거나 확인하지 못해(stop이 다녀갔거나 ssh 실패) 남은 로봇을 켜지 않음. 켠 로봇은 그대로 두었으니 운영자가 정한다(내리려면 robots.sh stop)"; return 1
      fi
    done
    ( start_one "$ns" 2>&1 | sed "s/^/[$ns] /" ) || { echo "[$ns] 시작 실패: 남은 로봇을 켜지 않음. 켠 로봇은 그대로 두었으니 운영자가 정한다(내리려면 robots.sh stop)"; return 1; }
    t0=$SECONDS
    while :; do
      st=$(get_state "$ns")
      [ "$st" = IDLE ] && break
      if [ $((SECONDS - t0)) -ge "$IDLE_TIMEOUT" ]; then
        echo "[$ns] ${IDLE_TIMEOUT}s 안에 IDLE이 안 됨(마지막 state: ${st:-읽지 못함}). 남은 로봇을 켜지 않음. 이미 켠 로봇은 그대로 두었으니 운영자가 정한다(내리려면 robots.sh stop)"
        [ -z "$st" ] && echo "[$ns] state를 한 번도 읽지 못했다면 이 터미널이 SUPER=1 source tools/real_pode/pc_env.sh를 했는지, ROS_DOMAIN_ID가 로봇과 같은지 본다"
        return 1
      fi
      sleep "$IDLE_POLL"
    done
    echo "[$ns] IDLE"
    started+=("$ns")
  done
}

# bag은 bag_record.sh처럼 logs/bag.pid로 본다(작업 폴더와 bag 인자가 같아야 우리 녹화기)
status_one() {
  "${SSH[@]}" "${HOST[$1]}" 'cd ~/nav2fleet_real || exit 1; p=$(cat logs/launch.pid 2>/dev/null)
    c=$(cat logs/cpu.pid 2>/dev/null)
    echo "launch $([ -n "$p" ] && pgrep -g "$p" > /dev/null && echo 돎 || echo 없음)," \
      "bag $(read -r b n < logs/bag.pid 2>/dev/null && [[ $b =~ ^[1-9][0-9]*$ ]] \
        && [ "$(readlink /proc/$b/cwd)" = "$(pwd -P)" ] && tr "\0" "\n" < /proc/$b/cmdline | grep -qxF "bags/$n" \
        && echo 돎 || echo 없음)," \
      "cpu_log $([[ $c =~ ^[1-9][0-9]*$ ]] && [[ $(ps -o args= -p "$c") == "python3 cpu_log.py --out logs/cpu_"* ]] && echo 돎 || echo 없음)"'
}

case ${1:-} in
  start)
    TAG=${2:?usage: robots.sh start TAG}
    [[ $TAG =~ ^[A-Za-z0-9_.-]+$ ]] || { echo "bad TAG: $TAG"; exit 2; }
    # LOC_TRUST=0이면 로봇 start.sh 명령에 붙여 시작 자리 확인을 끈다(ssh는 PC 환경 변수를 넘기지 않는다)
    case ${LOC_TRUST-} in
      ''|1) LT= ;;
      0) LT='LOC_TRUST=0 ' ;;
      *) echo "bad LOC_TRUST: use 0 (or unset/1)"; exit 2 ;;
    esac
    # 주행 스위치(로봇 start.sh의 환경 변수): 아무 로봇도 켜기 전에 PC에서 값을 확인한다
    case ${NAV_CTL-} in ''|rpp|a3g|a3h1|tb) ;; *) echo "bad NAV_CTL: use rpp, a3g, a3h1 or tb (or unset)"; exit 2 ;; esac
    case ${NAV_PLANNER-} in ''|navfn|smac2d) ;; *) echo "bad NAV_PLANNER: use navfn or smac2d (or unset)"; exit 2 ;; esac
    [[ -z ${LOCAL_INFLATION-} || ${LOCAL_INFLATION} =~ ^[0-9]+(\.[0-9]+)?,[0-9]+(\.[0-9]+)?$ ]] \
      || { echo "bad LOCAL_INFLATION: use <cost_scaling_factor>,<inflation_radius> e.g. 100,0.0875 (or unset)"; exit 2; }
    case ${CLEANER_NAV-} in ''|0|1) ;; *) echo "bad CLEANER_NAV: use 1 (or unset/0)"; exit 2 ;; esac
    # 길 유지 시간 조건: 1이면 로봇 start.sh에 KEEP_TIMED=1을 붙이고, 비었거나 0이면 붙이지 않는다
    case ${KEEP_TIMED-} in ''|0) KEEP_TIMED= ;; 1) ;; *) echo "bad KEEP_TIMED: use 1 (or unset/0)"; exit 2 ;; esac
    # AISLE_FIRST: 운반 로봇 start.sh의 통로 먼저 스위치(로봇 start.sh가 AISLE_FIRST=1|0을 받는다)
    case ${AISLE_FIRST-} in ''|0|1) ;; *) echo "bad AISLE_FIRST: use 0 or 1 (or unset)"; exit 2 ;; esac
    # PLAN_FAIL_RETRY: 운반 로봇 start.sh의 길 만들기 실패 재시도 스위치
    case ${PLAN_FAIL_RETRY-} in ''|0|1) ;; *) echo "bad PLAN_FAIL_RETRY: use 0 or 1 (or unset)"; exit 2 ;; esac
    case ${RPP_CENTER-} in ''|0|1) ;; *) echo "bad RPP_CENTER: use 0 or 1 (or unset)"; exit 2 ;; esac
    # 모든 로봇의 start.sh에 붙이는 스위치(joint_state_publisher 끄기 · CPU 줄이기 · 마지막 자세 보내기)
    for v in $ALL_SW; do
      case ${!v-} in ''|0|1) ;; *) echo "bad $v: use 0 or 1 (or unset)"; exit 2 ;; esac
    done
    [ "${NO_JOINT_STATES:-}" != 1 ] || [ "${NO_JSP:-}" = 1 ] \
      || { echo "NO_JOINT_STATES=1 needs NO_JSP=1"; exit 2; }
    # BAG_COSTMAP=1이면 로봇 bag_record.sh 명령 앞에 붙인다(ssh는 PC 환경 변수를 넘기지 않는다)
    case ${BAG_COSTMAP-} in
      ''|0) BC= ;;
      1) BC='BAG_COSTMAP=1 ' ;;
      *) echo "bad BAG_COSTMAP: use 1 (or unset/0)"; exit 2 ;;
    esac
    # BAG_LEAN=1이면 로봇 bag에서 particle_cloud를 뺀다
    case ${BAG_LEAN-} in
      ''|0) ;;
      1) BC+='BAG_LEAN=1 ' ;;
      *) echo "bad BAG_LEAN: use 1 (or unset/0)"; exit 2 ;;
    esac
    # 청소 로봇 start.sh 명령에만 PLAN_KEEP=0을 붙여 Nav2 goal 길 유지를 끈다(12-12 사용자 결정: 다시 보낸
    # goal에 오래된 지킨 길이 와 진열대 모서리에 닿음). CLEANER_PLAN_KEEP=1이면 붙이지 않는다
    case ${CLEANER_PLAN_KEEP-} in
      ''|0) CK='PLAN_KEEP=0 ' ;;
      1) CK= ;;
      *) echo "bad CLEANER_PLAN_KEEP: use 1 (or unset/0)"; exit 2 ;;
    esac
    place
    # 관제 params 사전 확인: fleet.sh가 같은 키로 거절할 판이면 로봇을 켜지 않는다(임시 파일에 만들어 보고 지운다)
    ptmp=$(mktemp) || exit 2
    make_params "$(readlink -f "$here/../../..")/pc/fleet_core/fleet_core/data/fleet_params.yaml" "$ptmp"; prc=$?
    # 값이 관제의 진짜 load_params를 지나는지도 본다(예: 값이 빈 ETA 프로필 mppi는 거절). fleet_core를 못 읽으면 ETA_PROFILE를 줬을 때만 멈춘다
    if [ $prc = 0 ]; then
      PYTHONPATH="$(readlink -f "$here/../../..")/pc/fleet_core${PYTHONPATH:+:$PYTHONPATH}" python3 - "$ptmp" <<'PY'
import sys
try:
    from fleet_core.common.params import load_params
except ImportError as e:
    print(f"fleet_core를 못 읽음: {e}", file=sys.stderr); sys.exit(3)
try:
    load_params(sys.argv[1])
except Exception as e:
    print(f"load_params 거절: {e}", file=sys.stderr); sys.exit(1)
PY
      prc=$?
      [ $prc = 3 ] && [ -z "${ETA_PROFILE:-}" ] && { echo "경고: fleet_core를 못 읽어 load_params 확인을 건너뜀"; prc=0; }
    fi
    rm -f "$ptmp"
    [ $prc = 0 ] || { echo "관제 params 확인이 거절함(fleet.sh도 같은 이유로 멈춘다): 아무 로봇도 켜지 않음"; exit 2; }
    echo "관제 params 확인: $PARAM_NOTE"
    echo "주행 스위치: NAV_CTL=${NAV_CTL:-기본} NAV_PLANNER=${NAV_PLANNER:-기본} LOCAL_INFLATION=${LOCAL_INFLATION:-기본}," \
      "청소 로봇 $CLEANER $([ "${CLEANER_NAV:-}" = 1 ] && echo '같이 받음(CLEANER_NAV=1)' || echo '안 받음(CLEANER_NAV=1이면 받음)')," \
      "통로 먼저 ${AISLE_FIRST:-0}(운반 로봇만), 길 만들기 재시도 ${PLAN_FAIL_RETRY:-0}(운반 로봇만), 통로 가운데 맞추기 ${RPP_CENTER:-0}(운반 로봇만), joint_state_publisher 끔 ${NO_JSP:-0}(모든 로봇), bag costmap $([[ $BC == *BAG_COSTMAP* ]] && echo 켬 || echo 끔)," \
      "CPU 줄이기(모든 로봇): NO_JOINT_STATES=${NO_JOINT_STATES:-0} POSE_RELAY=${POSE_RELAY:-0} FSM_LEAN=${FSM_LEAN:-0} WATCHDOG_CPP=${WATCHDOG_CPP:-0} NAV_LEAN=${NAV_LEAN:-0} BAG_LEAN=${BAG_LEAN:-0}, 마지막 자세 보내기 ${POSE_HOLD:-0}(모든 로봇)"
    [ -z "${KEEP_TIMED-}" ] || echo "길 유지 시간 조건: KEEP_TIMED=1(운반 로봇. 청소 로봇은 CLEANER_NAV=1 · CLEANER_PLAN_KEEP=1일 때만)"
    each nav_pre_one || { echo "주행 · bag 스위치 사전 확인 실패(스위치가 없는 묶음이거나 ssh 실패): 아무 로봇도 켜지 않음"; exit 1; }
    if [ "${PARALLEL:-}" = 1 ]; then
      each start_one || { echo "시작 실패: 뜬 로봇이 남아 있을 수 있다. robots.sh stop으로 세 대를 내린 뒤 status로 확인한다"; exit 1; }
    else
      # 한 대씩 켜려면 PC에서 /<ns>/state를 읽어야 한다. ros2가 없으면 첫 로봇만 켜고 IDLE_TIMEOUT을 기다리게 되므로 켜기 전에 멈춘다
      command -v ros2 > /dev/null || { echo "ros2 명령이 없음: IDLE을 볼 수 없어 아무 로봇도 켜지 않음. SUPER=1 source tools/real_pode/pc_env.sh 한 터미널에서 친다"; exit 2; }
      start_seq || exit 1
    fi ;;
  stop) each stop_one ;;
  status) each status_one ;;
  *) echo "usage: robots.sh start TAG (한 대씩, PARALLEL=1이면 동시에) | stop | status"; exit 2 ;;
esac
