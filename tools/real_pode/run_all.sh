#!/usr/bin/env bash
# PC 한 곳에서 실물 Pode 한 대 시험을 다 띄운다(12-18). gnome-terminal 창 하나에 탭 8개로 연다:
#   tools/real_pode/run_all.sh pode1            # 로봇 start.sh부터 전부
#   ROBOT=0 tools/real_pode/run_all.sh pode1    # 로봇은 이미 떠 있음: 나머지만
#   tools/real_pode/run_all.sh pode1 stop       # 전부 내림(디스커버리 서버는 남김)
# 탭: ds(디스커버리 서버, 이미 있으면 건너뜀) · robot(ssh start.sh) · camera(ssh ~/cam_tx.sh)
#     · fleet(pc.launch.py) · avoid · person · dock · rviz
# fleet 탭은 READY 뒤 Enter를 눌러야 뜬다(뜨자마자 주문이 나가 로봇이 출발). robot 말고는 모두 로봇이 READY(Nav2 active + start pose trusted)일 때까지 기다렸다가 뜬다.
#   (관제가 먼저 뜨면 로봇 위치를 10 s 안에 못 받아 "바구니 확인 대기"에 걸린다)
# 바꿀 값: ROBOT_HOST(pinky@192.168.0.11) DS(192.168.0.15:11811) START_POSE("0.12 0.103 1.5708")
#          SCENARIO(real_one_orders). 로봇에 비밀번호 없이 ssh가 되어야 한다.
set -u
cd "$(dirname "$(readlink -f "$0")")" || exit 1
ns=${1:-}
[[ $ns =~ ^pode[1-3]$ ]] || { echo "usage: run_all.sh pode1|pode2|pode3 [stop]"; exit 2; }
host=${ROBOT_HOST:-pinky@192.168.0.11}
ds=${DS:-192.168.0.15:11811}
pose=${START_POSE:-0.12 0.103 1.5708}
scenario=${SCENARIO:-real_one_orders}
repo=$(readlink -f ../..)
ssh_robot() { ssh -o BatchMode=yes -o ConnectTimeout=5 "$host" "$@"; }

if [ "${2:-}" = stop ]; then
  echo "robot: camera, start.sh"
  ssh_robot 'pkill -f "cam_tx.sh|gst-launch-1.0 libcamerasrc"; cd ~/nav2fleet_real && ./stop.sh'
  echo "PC: fleet, avoid, person, dock, rviz"
  pkill -INT -f "iponic_bringup pc.launch.py|avoid_pc.launch.py|person_pc.sh $ns|dock_pc.sh $ns" 2>/dev/null
  sleep 3
  pkill -f "pode_vision camera_rx|person_detector --ros-args -r __ns:=/$ns|dock_server --ros-args -r __ns:=/$ns|dock_relay.py $ns|rviz2 -d /tmp" 2>/dev/null
  echo "done (discovery server left running)"
  exit 0
fi

ssh_robot true || { echo "cannot ssh to $host without a password"; exit 1; }
robot=${ROBOT:-1}
old_log=$(ssh_robot 'ls -t ~/nav2fleet_real/logs/launch_*.log 2>/dev/null | head -1')
if [ "$robot" = 1 ] && ssh_robot 'cd ~/nav2fleet_real && p=$(cat logs/launch.pid 2>/dev/null) && [ -n "$p" ] && pgrep -g "$p" >/dev/null'; then
  echo "robot is already running: use ROBOT=0 run_all.sh $ns, or run_all.sh $ns stop first"; exit 1
fi
[ "$robot" = 1 ] || old_log=  # 이미 떠 있으면 지금 기록에서 READY를 찾는다

# 각 탭은 스크립트 파일로 만든다(gnome-terminal의 "--"는 명령 하나만 받는다)
dir=$HOME/.cache/pode_run_all/$ns
mkdir -p "$dir" || exit 1
{
  printf "repo='%s'; host='%s'; ns='%s'; ds='%s'; old_log='%s'\n" "$repo" "$host" "$ns" "$ds" "$old_log"
  cat <<'COMMON'
env_pc() { cd "$repo" && export DISCOVERY_SERVER=$ds NAV2FLEET_WS_SETUP="$repo/install/setup.bash"; }
wait_ready() {
  echo "waiting for $ns READY (Nav2 active + start pose trusted)..."
  while :; do
    f=$(ssh -o BatchMode=yes "$host" 'ls -t ~/nav2fleet_real/logs/launch_*.log | head -1')
    if [ -n "$f" ] && [ "$f" != "$old_log" ] &&
       ssh -o BatchMode=yes "$host" "grep -q 'Nav2 is active' $f && grep -q 'start pose trusted' $f"; then
      echo "READY ($f)"; return
    fi
    sleep 5
  done
}
hold() { echo; echo '--- ended (this tab stays open) ---'; exec bash; }
COMMON
} > "$dir/common.sh"

mk() { printf 'source "%s/common.sh"\n%s\n' "$dir" "$2" > "$dir/$1.sh"; }
if ss -ulpn 2>/dev/null | grep -q ":${ds##*:}\b"; then
  mk ds "echo 'discovery server already running on ${ds##*:}'; exec bash"
else
  mk ds 'cd "$repo/tools/real_pode" && ./discovery_server.sh; hold'
fi
if [ "$robot" = 1 ]; then
  mk robot "ssh -t \"\$host\" \"bash -lic 'cd ~/nav2fleet_real && AVOID=drive AVOID_HOST=pc DOCK_STUB=1 READY_TIMEOUT=600 DISCOVERY_SERVER=$ds ./start.sh $ns $pose; exec bash'\""
else
  mk robot "echo 'ROBOT=0: robot already running'; exec bash"
fi
mk camera 'wait_ready; ssh -t "$host" "bash -lic ~/cam_tx.sh"; hold'
# 관제는 뜨자마자 주문을 내므로(로봇이 바로 출발) Enter를 누를 때 띄운다
mk fleet "env_pc; wait_ready; read -rp 'Enter = start fleet (robot starts the order right away) ' _; source tools/real_pode/pc_env.sh
ros2 launch iponic_bringup pc.launch.py use_fake:=true use_sim_clock:=false fake_robots:=none robots:=$ns \\
  map_file:=v7 scenario:=$scenario monitor:=false 2>&1 | tee ~/fleet_real_\$(date +%m%d_%H%M%S).log; hold"
mk avoid 'env_pc; wait_ready; tools/real_pode/avoid_pc.sh "$ns" drive; hold'
mk person 'env_pc; wait_ready; tools/real_pode/person_pc.sh "$ns"; hold'
mk dock 'env_pc; wait_ready; sleep 8; tools/real_pode/dock_pc.sh "$ns"; hold'   # camera_rx(person)가 먼저
mk rviz 'env_pc; wait_ready; RVIZ_MODE=robots tools/real_pode/rviz_pc.sh "$ns"; hold'

args=()
for t in ds robot camera fleet avoid person dock rviz; do
  args+=(--tab --title="$t" --command="bash $dir/$t.sh")
done
gnome-terminal --window "${args[@]}" 2>/dev/null
echo "opened 8 tabs for $ns (robot $host, discovery $ds, scripts $dir). stop: tools/real_pode/run_all.sh $ns stop"
