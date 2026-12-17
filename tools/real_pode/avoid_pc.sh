#!/usr/bin/env bash
# PC에서 로봇 한 대의 볼트 거르기 + LiDAR 회피 노드를 띄운다(앞에서 돈다. Ctrl+C로 내린다):
#   DISCOVERY_SERVER=192.168.0.15:11811 tools/real_pode/avoid_pc.sh pode1 drive
# 로봇은 AVOID=drive AVOID_HOST=pc start.sh ... 로 띄운다(로봇에는 선택기만 돈다).
# observe면 판단 로그만 낸다. 기록은 tools/real_pode/logs/avoid_pc_<ns>_*.log에도 남는다.
# 작업공간은 저장소의 install(colcon build --packages-select fleet_interfaces pode_avoidance).
# 다른 곳이면 NAV2FLEET_WS_SETUP=.../install/setup.bash
cd "$(dirname "$(readlink -f "$0")")" || exit 1
[ $# -eq 2 ] || { echo "usage: avoid_pc.sh NAMESPACE observe|drive"; exit 2; }
case $2 in observe|drive) ;; *) echo "bad mode '$2': use observe or drive"; exit 2 ;; esac
[[ $1 =~ ^[A-Za-z][A-Za-z0-9_]*$ ]] || { echo "bad namespace '$1': use one robot name like pode1"; exit 2; }
export NAV2FLEET_WS_SETUP=${NAV2FLEET_WS_SETUP:-$(readlink -f ../..)/install/setup.bash}
source ./pc_env.sh || exit 1
ros2 pkg prefix pode_avoidance > /dev/null 2>&1 ||
  { echo "pode_avoidance is not built in $NAV2FLEET_WS_SETUP"; exit 1; }
mkdir -p logs || exit 1
log=logs/avoid_pc_$1_$(date +%H%M%S).log
echo "avoid_pc: $1 $2, discovery ${ROS_DISCOVERY_SERVER:-off}, log $PWD/$log"
ros2 launch ./avoid_pc.launch.py namespace:="$1" avoidance:="$2" 2>&1 | tee "$log"
