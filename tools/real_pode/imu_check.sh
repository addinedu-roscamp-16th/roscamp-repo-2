#!/usr/bin/env bash
# 판 전 IMU 점검(로봇 안에서, 로봇마다 한 번):  imu_check.sh NAMESPACE [초, 기본 10]
# IMU 노드(pinky_imu_bno055)를 혼자 띄워 imu_raw가 나오는지와 주기를 보고 다시 내린다. 바퀴 · Nav2는 켜지 않는다.
# 결과 한 줄을 logs/imu_check.txt에 남긴다: "ok <주기> Hz ..." 또는 "no <까닭>".
# "no"면 start.sh가 IMU_REC=1을 받아도 IMU 없이 띄운다. 판을 막지 않으므로 IMU가 없어도 0으로 끝난다
# (점검을 못 하면 1: 스택이나 다른 IMU 노드가 돌고 있음. 쓰는 법이 틀리면 2)
cd "$(dirname "$(readlink -f "$0")")" || exit 1
[ $# -eq 1 ] || [ $# -eq 2 ] || { echo "usage: imu_check.sh NAMESPACE [SECONDS]"; exit 2; }
ns=$1 secs=${2:-10}
[[ $ns =~ ^[a-z_][a-z0-9_]*$ ]] || { echo "bad NAMESPACE: $ns"; exit 2; }
[[ $secs =~ ^[1-9][0-9]*$ ]] || { echo "bad SECONDS: $secs"; exit 2; }
mkdir -p logs || exit 1
exec 9> logs/start.lock || exit 1
flock -n 9 || { echo "start.sh나 다른 점검이 돌고 있다. 점검하지 않음"; exit 1; }
if [ -s logs/launch.pid ] && pgrep -g "$(cat logs/launch.pid)" > /dev/null; then
  echo "스택이 돌고 있다. stop.sh로 내린 뒤 점검한다"; exit 1
fi
# 같은 센서를 두 노드가 잡지 않게 한다(다른 폴더의 것도 본다)
if pgrep -f '^[^ ]*lib/pinky_imu_bno055/main_node' > /dev/null; then
  echo "IMU 노드가 이미 돌고 있다. 점검하지 않음"; exit 1
fi
done_with() { echo "$1" > logs/imu_check.txt; echo "IMU 점검: $1 ($(date '+%F %T'))"; exit 0; }

# 관제 · 디스커버리 서버 없이 이 로봇 안에서만 본다
DISCOVERY_SERVER=off source env.sh || exit 1
export ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
exe=
IFS=: read -ra prefixes <<< "${AMENT_PREFIX_PATH:-}"
# launch와 같이 앞선 설치 폴더(덧씌운 작업공간)의 노드를 쓴다
for p in "${prefixes[@]}"; do
  [ -x "$p/lib/pinky_imu_bno055/main_node" ] && { exe=$p/lib/pinky_imu_bno055/main_node; break; }
done
[ -n "$exe" ] || done_with "no 노드가 없음(pinky_imu_bno055가 깔려 있지 않다)"

echo "노드: $exe"
"$exe" --ros-args -r "__ns:=/$ns" > logs/imu_check.log 2>&1 < /dev/null 9>&- &
pid=$!
stop_node() {
  kill -TERM "$pid" 2> /dev/null
  for _ in $(seq 20); do kill -0 "$pid" 2> /dev/null || break; sleep 0.1; done
  kill -KILL "$pid" 2> /dev/null
  wait "$pid" 2> /dev/null
}
trap stop_node EXIT
# 노드 초기화(약 1 s)와 토픽 찾기에 5 s를 더 준다. hz는 1 s마다 평균 주기를 찍는다
rate=$(PYTHONUNBUFFERED=1 timeout -s INT -k 3 $((secs + 5)) ros2 topic hz "/$ns/imu_raw" 2> /dev/null 9>&- \
  | sed -n 's/^average rate: *//p' | tail -1)
died=
kill -0 "$pid" 2> /dev/null || died=1
if [ -n "$rate" ] && [ -z "$died" ]; then done_with "ok $rate Hz (/$ns/imu_raw)"; fi
if [ -n "$died" ]; then done_with "no 노드가 점검 중에 끝남($(tail -1 logs/imu_check.log | cut -c1-160))"; fi
done_with "no 노드는 돌지만 imu_raw가 $((secs + 5)) s 동안 안 나옴($(tail -1 logs/imu_check.log | cut -c1-160))"
