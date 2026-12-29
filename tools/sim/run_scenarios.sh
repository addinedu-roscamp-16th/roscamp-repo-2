#!/bin/bash
# 가짜 시나리오(sim/fake_robots/scenarios/*.yaml, real_* 제외)를 DB 없는 브리지 대역과 함께 돌려
# 판정 줄(scenario PASS|FAIL ...)을 모아 찍는다.
# 사용: tools/sim/run_scenarios.sh [-j 동시수=3] [-d 시작도메인=81] <결과 폴더> [--] [시나리오 이름...]
#   (시나리오를 안 주면 real_* 뺀 전부. 시나리오마다 도메인을 하나씩 씀: 시작 도메인부터 순서대로)
# 사전: colcon build --packages-up-to fleet_manager fake_robots iponic_bringup service_bridge
# 주의: 시작 도메인 범위가 브리지 pytest 도메인(93 · 94)이나 진짜 브리지가 쓰는 도메인과 겹치면 안 된다.
#       진짜 브리지와 같은 도메인에 대역을 띄우지 않는다.
# 제한 시간: yaml의 timeout_s는 시뮬 시간(/clock이 실제 시간의 speed_factor배)이고, 판정 줄의 "in N s"도
#   시뮬 시간이다. 그래서 launch 제한 = timeout_s / speed_factor + 180 s(기동 · 부하 여유),
#   대역 제한 = launch 제한 + 30 s. 끝나면(또는 INT/TERM) launch와 대역의 프로세스 그룹을 모두 끈다.
REPO=$(cd "$(dirname "$0")/../.." && pwd)
JOBS=3; BASE=81
while getopts "j:d:" o; do
  case $o in j) JOBS=$OPTARG ;; d) BASE=$OPTARG ;; *) exit 2 ;; esac
done
shift $((OPTIND - 1))
OUT=${1:?"사용: $0 [-j 동시수] [-d 시작도메인] <결과 폴더> [--] [시나리오...]"}
shift
[ "${1:-}" = "--" ] && shift
OUT=$(mkdir -p "$OUT" && cd "$OUT" && pwd)
if [ $# -gt 0 ]; then
  SCS=("$@")
else
  SCS=()
  for f in "$REPO"/sim/fake_robots/scenarios/*.yaml; do
    n=$(basename "$f" .yaml); [[ $n == real_* ]] || SCS+=("$n")
  done
fi
# 93 · 94는 브리지 대역 시험이 쓴다. 시나리오마다 도메인 하나씩 [BASE, BASE+N-1]을 쓴다.
if [ "$BASE" -le 94 ] && [ $((BASE + ${#SCS[@]} - 1)) -ge 93 ]; then
  echo "도메인 범위 $BASE..$((BASE + ${#SCS[@]} - 1))이 93 또는 94와 겹칩니다. -d로 시작 도메인을 옮기세요." >&2
  exit 2
fi
rm -f "$OUT"/*/pgids.txt

cleanup() {  # 기록된 모든 프로세스 그룹을 끈다
  local f g
  for f in "$OUT"/*/pgids.txt; do
    [ -f "$f" ] || continue
    for g in $(cat "$f"); do kill -TERM -- -"$g" 2>/dev/null; done
  done
  sleep 2
  for f in "$OUT"/*/pgids.txt; do
    [ -f "$f" ] || continue
    for g in $(cat "$f"); do kill -KILL -- -"$g" 2>/dev/null; done
  done
}
trap 'cleanup; exit 130' INT TERM

yaml_num() { sed -n "s/^$2:[[:space:]]*\([0-9.]*\).*/\1/p" "$REPO/sim/fake_robots/scenarios/$1.yaml" | head -1; }

run_one() {  # <시나리오> <도메인>
  local sc=$1 dom=$2 d=$OUT/$1
  mkdir -p "$d"; rm -rf "$d/result" "$d/verdict.txt"
  cd "$REPO" || exit 9
  local tmo spd cap
  tmo=$(yaml_num "$sc" timeout_s); spd=$(yaml_num "$sc" speed_factor)
  cap=$(awk -v t="${tmo:-900}" -v s="${spd:-1}" 'BEGIN{printf "%d", t/s + 180}')
  FLEET_DOMAIN_ID=$dom FLEET_LOCAL=1 source tools/net/net_ds.sh >/dev/null 2>&1 || exit 9
  source install/setup.bash
  setsid timeout -k 5 $((cap + 30)) python3 -m service_bridge.tools.board_trips_stub > "$d/stub.log" 2>&1 &
  local stub=$!
  setsid timeout -k 10 "$cap" ros2 launch iponic_bringup pc.launch.py use_fake:=true bridge_stub:=false \
    estop_stub:=true estop_required:=true \
    scenario:="$sc" result_dir:="$d/result" > "$d/launch.log" 2>&1 &
  local launch=$!
  echo "$stub $launch" > "$d/pgids.txt"
  sleep 2
  local note=""
  kill -0 "$stub" 2>/dev/null || note="대역이 안 떴음: $(tail -3 "$d/stub.log" | tr '\n' ' ')"
  wait "$launch"
  kill -TERM -- -"$launch" 2>/dev/null; kill -TERM -- -"$stub" 2>/dev/null
  sleep 1; kill -KILL -- -"$launch" 2>/dev/null; kill -KILL -- -"$stub" 2>/dev/null
  local v; v=$(grep -ho "scenario \(PASS\|FAIL\)[^\"]*" "$d/launch.log" | tail -1)
  echo "$sc: ${v:-NO VERDICT ${note:-(launch.log 확인)}}" > "$d/verdict.txt"
}

i=0
for sc in "${SCS[@]}"; do
  run_one "$sc" $((BASE + i)) &
  i=$((i + 1))
  while [ "$(jobs -rp | wc -l)" -ge "$JOBS" ]; do sleep 2; done
done
wait
for sc in "${SCS[@]}"; do cat "$OUT/$sc/verdict.txt" 2>/dev/null || echo "$sc: NO VERDICT"; done | tee "$OUT/summary.txt"
! grep -qv ": scenario PASS" "$OUT/summary.txt"
