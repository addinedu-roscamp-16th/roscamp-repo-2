#!/usr/bin/env bash
# PC에서 로봇 한 대의 정밀 도킹(pode_dock dock_server + dock_relay)을 띄운다(Ctrl+C로 내린다):
#   DISCOVERY_SERVER=192.168.0.15:11811 tools/real_pode/dock_pc.sh pode1
# - 영상은 person_pc.sh의 camera_rx를 같이 쓴다(같은 UDP 포트를 둘이 받을 수 없음). person_pc.sh를 먼저 띄운다.
# - 로봇은 AVOID=drive AVOID_HOST=pc DOCK_STUB=1 start.sh ... (pode_fsm Dock이 비켜 나고 선택기가 돈다).
# - 관제 pc.launch.py에는 이 로봇을 dock_wait_robots · dock_node_robots에 넣지 않는다(Dock 서버가 둘이 됨).
# - dock_server: /<ns>/dock_exec 액션, 출력 cmd_vel_dock(선택기 DOCK 입력). dock_relay가 /<ns>/dock을 받는다.
# - dock.yaml 위에 실물 값 dock_pc.yaml(image_timeout_s 0.7, 12-19)을 덮어쓴다.
# 기록은 tools/real_pode/logs/dock_pc_<ns>_*.log
cd "$(dirname "$(readlink -f "$0")")" || exit 1
[ $# -eq 1 ] || { echo "usage: dock_pc.sh NAMESPACE"; exit 2; }
[[ $1 =~ ^pode[1-3]$ ]] || { echo "bad namespace '$1': pode1|pode2|pode3"; exit 2; }
export NAV2FLEET_WS_SETUP=${NAV2FLEET_WS_SETUP:-$(readlink -f ../..)/install/setup.bash}
source ./pc_env.sh || exit 1
ros2 pkg prefix pode_dock > /dev/null 2>&1 || { echo "pode_dock is not built in $NAV2FLEET_WS_SETUP"; exit 1; }
params=$(ros2 pkg prefix pode_dock)/share/pode_dock/config/dock.yaml
real_params=$PWD/dock_pc.yaml
# 12-18: 앞서 띄운 것이 남아 있으면 서버가 둘이 된다(도킹 목표를 둘이 받음). 남은 것부터 내린다
if pgrep -f "dock_server --ros-args -r __ns:=/$1|dock_relay.py $1" > /dev/null; then
  echo "already running for $1 (run_all.sh $1 stop, or close the old terminal):"; pgrep -af "dock_server --ros-args -r __ns:=/$1|dock_relay.py $1" | cut -c1-120; exit 1
fi
mkdir -p logs || exit 1
log=logs/dock_pc_$1_$(date +%H%M%S).log
echo "dock_pc: $1, params $params + $real_params, log $PWD/$log"
trap 'kill 0' INT TERM EXIT
ros2 run pode_dock dock_server --ros-args -r __ns:=/"$1" --params-file "$params" --params-file "$real_params" \
  -r cmd_vel:=cmd_vel_dock -r /"$1"/dock:=/"$1"/dock_exec 2>&1 | tee -a "$log" &
python3 ./dock_relay.py "$1" 2>&1 | tee -a "$log" &
wait
