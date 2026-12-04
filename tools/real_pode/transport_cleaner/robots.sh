#!/usr/bin/env bash
# 운반 2 + 청소 1 실물 판의 로봇 셋을 PC에서 ssh로 띄우고 내린다(안내: README.md)
#   robots.sh start TAG   # 로봇마다 bag → start.sh(DOCK_STUB=1, PEER_ROBOTS 셋) → cpu_log
#   robots.sh stop        # 세 대를 동시에 내린다(정지 표시 → start.sh가 띄운 것 → bag → cpu_log). 비상 정지에도 쓴다
#   robots.sh status      # 로봇마다 launch · bag · cpu_log가 도는지
# HOSTS="pode1=pinky@<주소> pode2=pinky@<주소> pode3=pinky@<주소>"가 필요하다(conf.sh가 설정 파일에서도 읽는다)
# 시작 자리(v7, 북쪽): 청소 로봇 CLEANER(기본 pode2)는 집 P-1, 나머지 둘은 HOSTS에 적은 순서대로 P-2 · P-3
# 한 대라도 실패하면(ssh 포함) 0이 아닌 값으로 끝난다. 시험: test_robots.sh
set -uo pipefail
source "$(dirname "$(readlink -f "$0")")/conf.sh" || exit 2
declare -A HOST POSE SEEN
NAMES=()
[ -n "${HOSTS:-}" ] || { echo "HOSTS가 필요하다: pode1=pinky@<주소> pode2=... pode3=..."; exit 2; }
for pair in $HOSTS; do
  ns=${pair%%=*}; h=${pair#*=}
  [[ $pair == *=* && $ns =~ ^pode[0-9]+$ && $h =~ ^[A-Za-z0-9_.-]+@[A-Za-z0-9_.-]+$ && -z ${HOST[$ns]:-} && -z ${SEEN[${h#*@}]:-} ]] \
    || { echo "bad HOSTS entry (이름 · 주소는 겹치지 않아야 한다): $pair"; exit 2; }
  HOST[$ns]=$h; SEEN[${h#*@}]=1; NAMES+=("$ns")
done
[ ${#NAMES[@]} = 3 ] || { echo "HOSTS는 로봇 셋이어야 한다"; exit 2; }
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

# 시작은 로봇의 시작 잠금(logs/start.gate)을 쥔 채 한다. 정지는 정지 표시(logs/estop.flag)를 먼저 남기고 이 잠금을 기다린 뒤 내린다.
# 시작은 bag 뒤 · start.sh 뒤에 표시를 보고 스스로 그만둔다. 그래서 stop이 돌아오면 그때 로봇에 닿아 있던 시작은 모두 내려가 있다.
# stop보다 늦게 로봇에 닿은 start는 새 시작으로 본다(표시를 지우고 출발한다).
# 잠금을 잡으면 정지 표시를 옮겨 놓고 본다(mv라 그 사이의 정지와 엇갈리지 않는다). 닿은 때를 적은 logs/start_req.*가
# 표시보다 새것일 때만 지우고 출발하고, 표시가 같거나 새것이면(기다리는 사이의 비상 정지) 되돌려 놓고 출발하지 않는다
start_one() {
  local ns=$1
  "${SSH[@]}" "${HOST[$ns]}" "cd ~/nav2fleet_real && mkdir -p logs || exit 1
    req=\$(mktemp logs/start_req.XXXXXX) || exit 1
    exec 8> logs/start.gate && flock 8 || { rm -f \$req; exit 1; }
    if mv logs/estop.flag \$req.flag 2> /dev/null && ! [ \$req -nt \$req.flag ]; then
      mv \$req.flag logs/estop.flag; rm -f \$req; echo '정지 표시가 있어 출발하지 않음'; exit 3
    fi
    rm -f \$req \$req.flag
    ./bag_record.sh start $ns $TAG 8>&- || exit 1
    if [ -e logs/estop.flag ]; then echo '정지 표시가 있어 출발하지 않음'; ./bag_record.sh stop 8>&-; exit 3; fi
    DOCK_STUB=1 PEER_ROBOTS=$PEERS ./start.sh $ns ${POSE[$ns]} 8>&- || exit 1
    if [ -e logs/estop.flag ]; then echo '정지 표시가 있어 내림'; ./stop.sh 8>&-; ./bag_record.sh stop 8>&-; exit 3; fi
    nohup python3 cpu_log.py --out logs/cpu_$TAG.csv --match component_container --match pode_fsm \
      > logs/cpu_$TAG.log 2>&1 < /dev/null 8>&- &
    echo \$! > logs/cpu.pid
    echo '$ns 시작'"
}

# cpu_log는 비대화형 셸에서 SIGINT 무시를 물려받으므로 TERM으로 멈춘다.
# pid가 이 폴더에서 도는 "python3 cpu_log.py --out logs/cpu_..."일 때만 보낸다
stop_one() {
  "${SSH[@]}" "${HOST[$1]}" 'cd ~/nav2fleet_real || exit 1
    bad=0
    # 표시는 새 파일을 만들어 옮긴다(시작이 표시를 옮기는 것과 엇갈려도 새 표시가 남는다)
    { mkdir -p logs && f=$(mktemp logs/estop.XXXXXX) && mv "$f" logs/estop.flag; } || { echo "정지 표시를 못 만듦"; bad=1; }
    # 먼저 바로 내린다(시작이 잠금을 쥐고 오래 걸려도 정지가 늦지 않게)
    ./stop.sh || echo "첫 내리기 실패(잠금 뒤에 다시 내린다)"
    # 도는 시작이 있으면 끝나기를 기다린다(시작은 표시를 보고 스스로 그만둔다). 못 잡아도 내리기는 한다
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
    place
    each start_one || { echo "시작 실패: 뜬 로봇이 남아 있을 수 있다. robots.sh stop으로 세 대를 내린 뒤 status로 확인한다"; exit 1; } ;;
  stop) each stop_one ;;
  status) each status_one ;;
  *) echo "usage: robots.sh start TAG | stop | status"; exit 2 ;;
esac
