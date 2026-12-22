#!/usr/bin/env bash
# PC 한 곳에서 실물 Pode 한 대 시험을 다 띄운다(12-18). gnome-terminal 창 하나에 탭 7개로 연다:
#   tools/real_pode/run_all.sh pode1            # 로봇 start.sh부터 전부
#   ROBOT=0 tools/real_pode/run_all.sh pode1    # 로봇은 이미 떠 있음: 나머지만
#   tools/real_pode/run_all.sh pode1 stop       # 전부 내림(디스커버리 서버는 남김)
# 탭: ds(디스커버리 서버, 이미 있으면 건너뜀) · robot(ssh start.sh) · fleet(pc.launch.py) · avoid · person · dock · rviz
# 로봇 카메라 송출(~/cam_tx.sh)은 사람이 로봇에서 직접 켜고 끈다(이 스크립트는 건드리지 않음).
# fleet 탭은 READY 뒤 Enter를 눌러야 뜬다(뜨자마자 주문이 나가 로봇이 출발). robot 말고는 모두 로봇이 READY(Nav2 active + start pose trusted)일 때까지 기다렸다가 뜬다.
#   (관제가 먼저 뜨면 로봇 위치를 10 s 안에 못 받아 "바구니 확인 대기"에 걸린다)
# 바꿀 값: ROBOT_HOST(pinky@192.168.2.11) DS(192.168.2.20:11811, PC 유선) START_POSE("0.12 0.103 1.5708")
#          SCENARIO(real_one_orders). 로봇에 비밀번호 없이 ssh가 되어야 한다.
# 관제(fleet 탭)의 가짜/진짜(12-21). 기본은 둘 다 가짜(시나리오 주문 + 브리지 대역 + 가짜 팔):
#   REAL_UI=1    주문 · 운영 모드를 다른 PC의 진짜 웹 · 브리지 · central에서 받음(fake_central:=false bridge_stub:=false)
#   REAL_ARMS=1  팔은 따로 띄운 진짜 Phody · Phony(fake_arms:=none)
#   둘 다 1이면 가짜가 없으니 use_fake:=false. 다른 PC · 팔은 이 PC의 디스커버리 서버(DS)에 도메인 6으로 붙어야 한다
#   예: REAL_UI=1 REAL_ARMS=1 ROBOT=0 tools/real_pode/run_all.sh pode1
# 회피(12-21 사본 시험): AVOID_IMPL=dyn이면 사람 인형은 v4.24 동적 회피, 그 밖은 지금 회피(avoid · person 탭).
#   person 탭의 사람 정지(0.23 m)는 꺼진다. 기본(static)은 지금과 같다
# PERSON_SHOW=1이면 person 탭이 확인용 카메라 창(YOLO 상자)을 띄운다(12-22)
set -u
cd "$(dirname "$(readlink -f "$0")")" || exit 1
ns=${1:-}
[[ $ns =~ ^pode[1-3]$ ]] || { echo "usage: run_all.sh pode1|pode2|pode3 [stop]"; exit 2; }
host=${ROBOT_HOST:-pinky@192.168.2.11}
ds=${DS:-192.168.2.20:11811}
pose=${START_POSE:-0.12 0.103 1.5708}
scenario=${SCENARIO:-real_one_orders}
real_ui=${REAL_UI:-0}
real_arms=${REAL_ARMS:-0}
avoid_impl=${AVOID_IMPL:-static}
[[ $avoid_impl =~ ^(static|dyn)$ ]] || { echo "AVOID_IMPL takes static or dyn"; exit 2; }
[[ $real_ui =~ ^[01]$ && $real_arms =~ ^[01]$ ]] || { echo "REAL_UI and REAL_ARMS take 0 or 1"; exit 2; }
repo=$(readlink -f ../..)
ssh_robot() { ssh -o BatchMode=yes -o ConnectTimeout=5 "$host" "$@"; }

if [ "${2:-}" = stop ]; then
  echo "robot: start.sh (camera is yours to stop)"
  ssh_robot 'cd ~/nav2fleet_real && ./stop.sh'
  echo "PC: fleet, avoid, person, dock, rviz"
  pkill -INT -f "iponic_bringup pc.launch.py|avoid_pc.launch.py|dyn_pc.launch.py|person_pc.sh $ns|dock_pc.sh $ns" 2>/dev/null
  sleep 3
  pkill -f "pode_vision camera_rx|person_detector --ros-args -r __ns:=/$ns|dock_server --ros-args -r __ns:=/$ns|dock_relay.py $ns|dyn_switch --ros-args -r __ns:=/$ns|pode_dyn_avoid/v424.py|drive_source_marker.py $ns|odom_vs_amcl.py $ns|rviz2 -d /tmp" 2>/dev/null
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
  printf "repo='%s'; host='%s'; ns='%s'; ds='%s'; old_log='%s'; export AVOID_IMPL='%s' PERSON_SHOW='%s'\n" "$repo" "$host" "$ns" "$ds" "$old_log" "$avoid_impl" "${PERSON_SHOW:-0}"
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
# 관제는 뜨자마자 주문을 내므로(로봇이 바로 출발) Enter를 누를 때 띄운다
# 12-21: REAL_UI · REAL_ARMS에 따라 관제 인자를 고른다(머리 주석)
if [ "$real_ui" = 1 ] && [ "$real_arms" = 1 ]; then
  fleet_args="use_fake:=false robots:=$ns map_file:=v7"
else
  fleet_args="use_fake:=true use_sim_clock:=false fake_robots:=none robots:=$ns map_file:=v7 scenario:=$scenario monitor:=false"
  [ "$real_ui" = 1 ] && fleet_args+=" fake_central:=false bridge_stub:=false"
  [ "$real_arms" = 1 ] && fleet_args+=" fake_arms:=none"
fi
fleet_note="echo 'fleet: UI=$([ "$real_ui" = 1 ] && echo real || echo fake) arms=$([ "$real_arms" = 1 ] && echo real || echo fake) -> pc.launch.py $fleet_args'"
[ "$real_ui" = 1 ] && fleet_note+="; echo '  UI PC (web · bridge · central) must join FLEET_DS=$ds, domain 6'"
[ "$real_arms" = 1 ] && fleet_note+="; echo '  arms (Phody PC + 2 Pis, Phony) must join FLEET_DS=$ds, domain 6'"
mk fleet "env_pc; $fleet_note; wait_ready; read -rp 'Enter = start fleet (robot starts the order right away) ' _; source tools/real_pode/pc_env.sh
ros2 launch iponic_bringup pc.launch.py $fleet_args 2>&1 | tee ~/fleet_real_\$(date +%m%d_%H%M%S).log; hold"
mk avoid 'env_pc; wait_ready; tools/real_pode/avoid_pc.sh "$ns" drive; hold'
mk person 'env_pc; wait_ready; tools/real_pode/person_pc.sh "$ns"; hold'
mk dock 'env_pc; wait_ready; sleep 8; tools/real_pode/dock_pc.sh "$ns"; hold'   # camera_rx(person)가 먼저
mk rviz 'env_pc; wait_ready; RVIZ_MODE=robots tools/real_pode/rviz_pc.sh "$ns"; hold'

args=()
for t in ds robot fleet avoid person dock rviz; do
  args+=(--tab --title="$t" --command="bash $dir/$t.sh")
done
gnome-terminal --window "${args[@]}" 2>/dev/null
echo "opened 7 tabs for $ns (robot $host, discovery $ds, avoidance $avoid_impl, scripts $dir). stop: tools/real_pode/run_all.sh $ns stop"
