#!/usr/bin/env bash
# bringup + Nav2 + pode_fsm을 뒤에서 띄운다:  start.sh pode1 0.12 0.10 1.5708 [0.12]
# (namespace, 지도 위 로봇 자리 x y yaw, 속도 m/s 기본 0.12). 기록: logs/launch_*.log
# 두 대 이상이면 PEER_ROBOTS=pode1,pode2 start.sh ...  (peer 층을 켠다. 안 주면 꺼짐)
# 도킹 대역을 PC에서 돌리면 DOCK_STUB=1 start.sh ...  (pode_fsm Dock 서버를 /<ns>/dock_fsm으로 비킨다)
# 고정 경로 충돌 검사는 기본 꺼짐(시뮬과 같다). 켜 두려면 FIXED_LINE_CHECK=1 start.sh ...
# Nav2 goal 길 유지 노드(해결안 A)는 기본 켬. 끄려면 PLAN_KEEP=0 start.sh ...
# 시작 자리 확인(loc_trust)은 기본 켬. 끄려면 LOC_TRUST=0 start.sh ...
# 청소 로봇은 CLEANER=1 start.sh ...  (FollowWall controller, pode_follow_wall이 깔려 있어야)
# MPPI 측정은 MPPI=1 start.sh ...  (Nav2 goal을 FollowPathMPPI L1 + TimingShim으로.
#   nav2_mppi_controller와 pode_timing_shim이 깔려 있어야. docs/mppi_real_measure_2026-12-01.md)
# 시연 묶음(12-14, 모두 기본 꺼짐. 비우면 지금과 같다. docs/demo_nav_1214.md):
#   Nav2 goal controller는 NAV_CTL=rpp|a3g|a3h1|tb start.sh ...  (a3h1은 A3g · A3h1을 다 넣고 A3g로 시작.
#   tb는 A3g · TB(감속 회전 20° 2제곱)를 다 넣고 TB로 시작, A3g로는 controller 선택 토픽으로 되돌린다.
#   a3g · a3h1 · tb는 nav2_mppi_controller · pode_timing_shim · pode_delay_comp이, tb는 pode_turn_band도 깔려 있어야.
#   tb인데 pode_turn_band가 없으면 띄우지 않고 1로 끝낸다)
#   12-10 도구가 넘기는 MPPI_A3=g는 NAV_CTL=a3g와 같다(둘을 함께 주면 거절)
#   전역 계획기는 NAV_PLANNER=navfn|smac2d start.sh ...  (smac2d는 운반 로봇만, nav2_smac_planner가 깔려 있어야)
#   local costmap 팽창은 LOCAL_INFLATION=<cost_scaling_factor>,<inflation_radius> start.sh ...  (예: 100,0.0875)
# 로봇에서 도는 회피 노드는 3번 코어에만 돌린다(다른 코어는 AVOID_CORE=0~3, 묶지 않기는 AVOID_CORE=off. AVOID_HOST=pc면 쓰지 않는다)
# LiDAR 회피(12-16, 기본 꺼짐)는 AVOID=observe|drive start.sh ...  (observe는 판단 로그만, 바퀴는 Nav2.
#   drive는 회피 노드가 바퀴를 잡는다: 사람을 비운 시험장에서만. 청소 로봇 · NO_MOTION과는 함께 받지 않는다)
#   AVOID_HOST=pc면 볼트 거르기와 회피 노드는 PC에서 avoid_pc.sh NAMESPACE observe|drive로 띄운다
#   (로봇에는 선택기만. Pi 4에서는 길 찾기가 십수 초 걸려서, 12-17). 비었거나 robot이면 로봇에서 띄운다
# joint_state_publisher는 기본으로 끈다(NO_JSP=0이면 다시 띄운다)  (joint_state_publisher:=false. 바퀴 · 캐스터 프레임 4개만 빠진다.
#   청소 로봇도 받는다. NO_MOTION=1과는 함께 받지 않는다)
# bringup 관절 상태도 기본으로 돌린다(NO_JOINT_STATES=0이면 그대로)  (bringup_joint_states:=false. 빈 tf가 사라진다.
#   NO_JSP=1일 때만 받는다)
# CPU 줄이기(FSM_LEAN만 빼고 기본 켬, 0을 주면 끈다): POSE_RELAY=1(자세 중계, pode_pose_relay), FSM_LEAN=1(pode_fsm 타이머 하나로),
#   WATCHDOG_CPP=1(cmd_vel 감시 C++ 판, pode_cmd_watchdog), NAV_LEAN=1(Nav2 bond 배달 줄이기). 청소 로봇도 받는다. NO_MOTION=1과는 함께 받지 않는다
# 동작 없음(설계 4.5)은 NO_MOTION=1 start.sh pode2 [X Y YAW]: pode_fsm만 띄우고 주행하지 않는다.
#   자세를 안 주면 로봇별 주차 자리(v7 P-1~P-3)를 쓴다. stop.sh로 내린다.
cd "$(dirname "$(readlink -f "$0")")" || exit 1
# NO_MOTION은 1이면 켜고, 비었거나 0이면 끈다. 그 밖의 값은 거절한다
# TODO(no-motion): 실주행으로 돌아가면 이 분기와 아래 기본 자리 표를 지운다
nomo=${NO_MOTION:-0}
case $nomo in
  0) nomo= ;;
  1) ;;
  *) echo "bad NO_MOTION: use 1 (or unset/0)"; exit 2 ;;
esac
if [ -n "$nomo" ]; then
  [ $# -eq 1 ] || [ $# -eq 4 ] || { echo "usage: NO_MOTION=1 start.sh NAMESPACE [X Y YAW]"; exit 2; }
  # 실주행 선택은 함께 받지 않는다(PEER_ROBOTS는 비어야, 나머지는 비었거나 0이어야 한다)
  [ -z "${PEER_ROBOTS:-}" ] || { echo "NO_MOTION=1 does not take PEER_ROBOTS (no Nav2, no wheels)"; exit 2; }
  [ -z "${NAV_CTL:-}${MPPI_A3:-}${NAV_PLANNER:-}${LOCAL_INFLATION:-}" ] ||
    { echo "NO_MOTION=1 does not take NAV_CTL/MPPI_A3/NAV_PLANNER/LOCAL_INFLATION (no Nav2, no wheels)"; exit 2; }
  [ -z "${AVOID:-}" ] || [ "$AVOID" = off ] || { echo "NO_MOTION=1 does not take AVOID (no Nav2, no wheels)"; exit 2; }
  for v in DOCK_STUB FIXED_LINE_CHECK PLAN_KEEP CLEANER MPPI NO_JSP NO_JOINT_STATES \
      POSE_RELAY FSM_LEAN WATCHDOG_CPP NAV_LEAN; do
    case ${!v:-} in ''|0) ;; *) echo "NO_MOTION=1 does not take $v (no Nav2, no wheels)"; exit 2 ;; esac
  done
  if [ $# -eq 1 ]; then
    # 로봇별 기본 시작 자리: fleet_map_v7 주차 P-1~P-3 (x y yaw, dock_markers가 만든 자리)
    case $1 in
      pode1) set -- pode1 0.12 0.103 1.5708 ;;
      pode2) set -- pode2 0.38 0.103 1.5708 ;;
      pode3) set -- pode3 0.64 0.103 1.5708 ;;
      *) echo "no default start pose for $1; give X Y YAW"; exit 2 ;;
    esac
  fi
  # 자세는 숫자만 받는다(launch가 뜬 뒤에 실패하지 않게)
  num='^[-+]?([0-9]+\.?[0-9]*|\.[0-9]+)$'
  for v in "$2" "$3" "$4"; do
    [[ $v =~ $num ]] || { echo "bad pose value '$v': use numbers like 0.12"; exit 2; }
  done
else
  [ $# -eq 4 ] || [ $# -eq 5 ] || { echo "usage: start.sh NAMESPACE X Y YAW [SPEED]"; exit 2; }
fi
speed=${5:-0.12}
# 시작 전에 이름 목록을 검사한다
peers=${PEER_ROBOTS:-}
if [ -n "$peers" ] && ! [[ $peers =~ ^[a-z_][a-z0-9_]*(,[a-z_][a-z0-9_]*)*$ ]]; then
  echo "bad PEER_ROBOTS: use names like pode1,pode2"; exit 2
fi
# DOCK_STUB는 1이면 켜고, 비었거나 0이면 끈다. 그 밖의 값은 거절한다
dock=${DOCK_STUB:-0}
case $dock in
  0) dock= ;;
  1) ;;
  *) echo "bad DOCK_STUB: use 1 (or unset/0)"; exit 2 ;;
esac
# FIXED_LINE_CHECK는 1이면 검사를 켜 두고, 비었거나 0이면 끈다. 그 밖의 값은 거절한다
fixed=${FIXED_LINE_CHECK:-0}
case $fixed in
  0) fixed= ;;
  1) fixed=--fixed-line-check ;;
  *) echo "bad FIXED_LINE_CHECK: use 1 (or unset/0)"; exit 2 ;;
esac
# PLAN_KEEP는 0이면 끄고, 비었거나 1이면 켠다. 그 밖의 값은 거절한다
keep=${PLAN_KEEP:-1}
case $keep in
  0) keep=false ;;
  1) keep=true ;;
  *) echo "bad PLAN_KEEP: use 0 (or unset/1)"; exit 2 ;;
esac
# LOC_TRUST는 0이면 끄고(loc_trust:=false), 비었거나 1이면 launch 기본(켬). 그 밖의 값은 거절한다
loc=${LOC_TRUST:-1}
case $loc in
  0) loc=false ;;
  1) loc= ;;
  *) echo "bad LOC_TRUST: use 0 (or unset/1)"; exit 2 ;;
esac
# CLEANER는 1이면 청소 로봇(follow_wall:=true), 비었거나 0이면 운반 로봇. 그 밖의 값은 거절한다
wall=${CLEANER:-0}
case $wall in
  0) wall= ;;
  1) wall=true ;;
  *) echo "bad CLEANER: use 1 (or unset/0)"; exit 2 ;;
esac
# MPPI는 1이면 MPPI 측정(mppi_timed:=true), 비었거나 0이면 끈다. 그 밖의 값은 거절한다
mppi=${MPPI:-0}
case $mppi in
  0) mppi= ;;
  1) mppi=true ;;
  *) echo "bad MPPI: use 1 (or unset/0)"; exit 2 ;;
esac
# NO_JSP는 비었거나 1이면 joint_state_publisher를 빼고(joint_state_publisher:=false), 0이면 그대로. 그 밖의 값은 거절한다
nojsp=${NO_JSP:-1}
case $nojsp in
  0) nojsp= ;;
  1) nojsp=false ;;
  *) echo "bad NO_JSP: use 0 or 1"; exit 2 ;;
esac
# NO_JOINT_STATES는 1이면 bringup의 joint_states를 안 듣는 이름으로(bringup_joint_states:=false), 0이면 그대로. 비었으면 NO_JSP를 따른다
nojs=${NO_JOINT_STATES:-${NO_JSP:-1}}
case $nojs in
  0) nojs= ;;
  1) nojs=false ;;
  *) echo "bad NO_JOINT_STATES: use 0 or 1"; exit 2 ;;
esac
if [ -n "$nojs" ] && [ -z "$nojsp" ]; then
  echo "NO_JOINT_STATES=1 needs NO_JSP=1 (the maker launch cannot be remapped alone)"; exit 2
fi
# CPU 줄이기 스위치: 1이면 launch 인자를 더하고, 0이면 그대로. 그 밖의 값은 거절한다
lean= leanpkg=
lean_on() {  # NAME VALUE ARG [PACKAGE/실행 파일]
  case $2 in
    0) ;;
    1) lean+=" $3"; [ -z "${4:-}" ] || leanpkg+=" $1:$4" ;;
    *) echo "bad $1: use 0 or 1"; exit 2 ;;
  esac
}
lean_on POSE_RELAY "${POSE_RELAY:-1}" pose_relay:=true pode_pose_relay/pose_relay
lean_on FSM_LEAN "${FSM_LEAN:-0}" lean_timers:=true
lean_on WATCHDOG_CPP "${WATCHDOG_CPP:-1}" watchdog_cpp:=true pode_cmd_watchdog/cmd_watchdog
lean_on NAV_LEAN "${NAV_LEAN:-1}" nav_lean:=true
# 청소 로봇은 Nav2 goal로 달리지 않아 잴 것이 없다
if [ -n "$mppi" ] && [ -n "$wall" ]; then
  echo "MPPI=1 does not take CLEANER=1 (the cleaner drives no Nav2 goal)"; exit 2
fi
# MPPI_A3는 12-10 도구(run_a3.sh · run_a3g.sh)가 넘기는 이름이다. g만 받고 NAV_CTL=a3g와 같다.
# 없거나 비면 끈다. 그 밖의 값(f · e는 이 키트에 없다)과 NAV_CTL과 함께는 거절한다
navctl=${NAV_CTL:-}
if [ -n "${MPPI_A3:-}" ]; then
  [ "$MPPI_A3" = g ] || { echo "bad MPPI_A3: use g (or leave it unset/empty; f and e are not in this kit)"; exit 2; }
  [ -z "$navctl" ] || { echo "MPPI_A3=g does not take NAV_CTL (MPPI_A3=g means NAV_CTL=a3g)"; exit 2; }
  navctl=a3g
fi
# NAV_CTL은 Nav2 goal controller다. 비었거나 rpp면 지금과 같고(FollowPathGoal), a3g면 A3g 블록을,
# a3h1이면 A3g · A3h1 블록을 params에 더하고 Nav2 goal을 A3g로 시작한다. tb면 A3g · TB 블록을 더하고
# Nav2 goal을 TB로 시작한다. 그 밖의 값은 거절한다
case $navctl in
  ''|rpp) goal= ;;
  a3g|a3h1) goal=FollowPathMPPI_G_settle_A3_e_f_g ;;
  tb) goal=FollowPathMPPI_G_settle_A3_e_f_g_tb ;;
  *) echo "bad NAV_CTL: use rpp, a3g, a3h1 or tb (or unset)"; exit 2 ;;
esac
# 한 번에 시험 controller 하나: MPPI=1과는 NAV_CTL 값과 상관없이 함께 받지 않는다
if [ -n "$navctl" ] && [ -n "$mppi" ]; then
  echo "MPPI=1 does not take NAV_CTL or MPPI_A3 (one test controller at a time)"; exit 2
fi
if [ -n "$goal" ] && [ -n "$wall" ]; then
  echo "NAV_CTL=$navctl does not take CLEANER=1 (the cleaner drives no Nav2 goal)"; exit 2
fi
# AVOID는 observe면 회피 판단만, drive면 회피가 바퀴를 잡는다. 비었거나 off면 끈다. 그 밖의 값은 거절한다
avoid=${AVOID:-off}
case $avoid in
  off) avoid= ;;
  observe|drive) ;;
  *) echo "bad AVOID: use observe or drive (or unset/off)"; exit 2 ;;
esac
# 회피는 Nav2 goal 다리에서만 쓴다(청소 로봇은 Nav2 goal로 달리지 않는다)
if [ -n "$avoid" ] && [ -n "$wall" ]; then
  echo "AVOID=$avoid does not take CLEANER=1 (the cleaner drives no Nav2 goal)"; exit 2
fi
# AVOID_HOST는 회피 노드를 띄울 곳이다. 비었거나 robot이면 로봇, pc면 PC(avoid_pc.sh). 그 밖의 값은 거절한다
avoidhost=${AVOID_HOST:-robot}
case $avoidhost in
  robot) avoidhost= ;;
  pc) [ -n "$avoid" ] || { echo "AVOID_HOST=pc needs AVOID=observe or drive"; exit 2; } ;;
  *) echo "bad AVOID_HOST: use pc or robot (or unset)"; exit 2 ;;
esac
# AVOID_CORE는 로봇에서 도는 회피 노드를 묶을 코어다(비었으면 3, off면 묶지 않는다). AVOID_HOST=pc면 쓰지 않는다
if [ -n "$avoid" ] && [ -z "$avoidhost" ]; then
  case ${AVOID_CORE:-3} in
    off) ;;
    0|1|2|3) lean+=" avoid_core:=${AVOID_CORE:-3}" ;;
    *) echo "bad AVOID_CORE: use 0~3 or off"; exit 2 ;;
  esac
fi
nav=()
[ -z "$goal" ] || nav=(--nav-ctl "$navctl")
# NAV_PLANNER는 전역 계획기다. 비었거나 navfn이면 지금과 같고, smac2d면 GridBased를 Smac 2D로. 그 밖의 값은 거절한다
planner=${NAV_PLANNER:-}
case $planner in
  ''|navfn) ;;
  smac2d) nav+=(--planner smac2d) ;;
  *) echo "bad NAV_PLANNER: use navfn or smac2d (or unset)"; exit 2 ;;
esac
# 청소 로봇은 Nav2 goal 경로를 쓰지 않는다(운반 로봇만)
if [ "$planner" = smac2d ] && [ -n "$wall" ]; then
  echo "NAV_PLANNER=smac2d does not take CLEANER=1 (transport robots only)"; exit 2
fi
# LOCAL_INFLATION은 local costmap 팽창 "기울기,반지름"이다. 비면 파일 값 그대로.
# 모양(부호 없는 숫자 둘)은 여기서, 범위(기울기 > 0, 반지름 >= 몸 외접 반지름)는 make_params.py가 본다
infl=${LOCAL_INFLATION:-}
unum='([0-9]+\.?[0-9]*|\.[0-9]+)'
if [ -n "$infl" ]; then
  [[ $infl =~ ^$unum,$unum$ ]] ||
    { echo "bad LOCAL_INFLATION: use <cost_scaling_factor>,<inflation_radius> like 100,0.0875 (or unset)"; exit 2; }
  nav+=(--local-inflation "$infl")
fi
mkdir -p logs || exit 1
# 동시에 두 번 시작하지 않게 잠근다(pid 파일이 써질 때까지 쥔다)
exec 9> logs/start.lock || exit 1
flock -n 9 || { echo "another start.sh is running; try again"; exit 1; }
# 이 로봇에는 키트가 여러 폴더에 있다: 다른 폴더의 것이 돌고 있으면 띄우지 않는다
if pgrep -f "([r]eal_pode|[p]ode_fsm)[.]launch[.]py namespace" > /dev/null; then
  echo "real_pode is already running on this robot; stop it with the stop.sh of the folder it was started from"; exit 1
fi
if [ -s logs/launch.pid ] && pgrep -g "$(cat logs/launch.pid)" > /dev/null; then
  echo "already running (group $(cat logs/launch.pid)); run stop.sh first"; exit 1
fi
# 속도 사본을 먼저 만든다(틀린 속도면 아무것도 띄우지 않는다). 동작 없음은 Nav2가 없어 건너뛴다
# make_params.py가 값을 거절하면(2) 그대로 2로 끝낸다(LOCAL_INFLATION 범위 등). 그 밖의 실패는 1
if [ -z "$nomo" ]; then
  python3 make_params.py --speed "$speed" --out params $fixed "${nav[@]}"
  rc=$?
  [ $rc -eq 0 ] || { [ $rc -eq 2 ] && exit 2; exit 1; }
fi
source env.sh || exit 1
# tb는 pode_turn_band가 이 로봇에 빌드돼 있어야 한다(따로 빌드한다, deploy.sh). 없으면 configure에서 죽기 전에 멈춘다
if [ "$navctl" = tb ]; then
  tbpkg=
  IFS=: read -ra prefixes <<< "${AMENT_PREFIX_PATH:-}"
  for p in "${prefixes[@]}"; do [ -f "$p/share/pode_turn_band/package.xml" ] && tbpkg=$p; done
  [ -n "$tbpkg" ] || { echo "NAV_CTL=tb needs pode_turn_band built on this robot (cd ~/nav2fleet_ws &&" \
    "colcon build --packages-select pode_turn_band); not started. Use NAV_CTL=a3g instead"; exit 1; }
fi
# CPU 줄이기용 패키지도 빌드돼 있어야 한다. 없으면 launch 전에 멈춘다(동작 없음은 그 노드를 띄우지 않아 보지 않는다)
[ -z "$nomo" ] || leanpkg=
IFS=: read -ra prefixes <<< "${AMENT_PREFIX_PATH:-}"
for need in $leanpkg; do
  found= exe=${need#*:} pkg=${need#*:}; pkg=${pkg%/*}
  for p in "${prefixes[@]}"; do [ -x "$p/lib/$exe" ] && found=1; done
  [ -n "$found" ] || { echo "${need%%:*}=1 needs $pkg built on this robot (cd ~/nav2fleet_ws &&" \
    "colcon build --packages-select $pkg); not started"; exit 1; }
done
log=logs/launch_$(date +%H%M%S).log
rm -f logs/launch.pid
# launch에는 잠금 fd를 넘기지 않는다
setsid bash -c 'echo $$ > logs/launch.pid
  if [ -n "$7" ]; then
    exec ros2 launch pode_fsm pode_fsm.launch.py namespace:="$1" no_motion:=true \
      initial_x:="$2" initial_y:="$3" initial_yaw:="$4"
  fi
  extra=(); [ -z "$5" ] || extra=(peer_obstacles:=true peer_robots:="$5")
  [ -z "$6" ] || extra+=(dock_aside:=true)
  [ -z "$8" ] || extra+=(plan_keep:="$8")
  [ -z "$9" ] || extra+=(follow_wall:=true)
  [ -z "${10}" ] || extra+=(mppi_timed:=true)
  [ -z "${11}" ] || extra+=(loc_trust:="${11}")
  [ -z "${12}" ] || extra+=(goal_controller:="${12}")
  [ -z "${13}" ] || extra+=(avoidance:="${13}")
  [ -z "${14}" ] || extra+=(joint_state_publisher:="${14}")
  [ -z "${15}" ] || extra+=(bringup_joint_states:="${15}")
  extra+=(${16})
  [ -z "${17}" ] || extra+=(avoidance_host:="${17}")
  exec ros2 launch ./real_pode.launch.py \
  namespace:="$1" initial_x:="$2" initial_y:="$3" initial_yaw:="$4" "${extra[@]}"' \
  _ "$1" "$2" "$3" "$4" "$peers" "$dock" "$nomo" "$keep" "$wall" "$mppi" "$loc" "$goal" "$avoid" "$nojsp" "$nojs" "$lean" "$avoidhost" \
  > "$log" 2>&1 < /dev/null 9>&- &
child=$!
for _ in $(seq 50); do [ -s logs/launch.pid ] && break; sleep 0.1; done
if [ ! -s logs/launch.pid ]; then
  # 늦게 뜨는 launch가 다음 start와 겹치지 않게 잠금을 풀기 전에 내린다
  kill -TERM -- "-$child" 2> /dev/null || kill -TERM "$child" 2> /dev/null
  # 약 2 s 동안 사라지기를 기다린다(KILL로 올리지 않는다). 좀비는 죽은 것으로 본다
  alive() { ps -A -o pgid=,pid=,stat= | awk -v g="$child" \
    '($1 == g || $2 == g) && $3 !~ /^Z/ { f = 1 } END { exit !f }'; }
  for _ in $(seq 20); do alive || break; sleep 0.1; done
  if alive; then
    echo "launch did not start and is still running after TERM (group/pid $child);" \
      "stop it by hand; see $PWD/$log"; exit 1
  fi
  echo "launch did not start, stopped it; see $PWD/$log"; exit 1
fi
if [ -n "$nomo" ]; then
  echo "started NO MOTION at ($2, $3, $4) (group $(cat logs/launch.pid)), log $PWD/$log"
else
  echo "started (speed $speed m/s, group $(cat logs/launch.pid)), log $PWD/$log"
  [ -z "$goal" ] || echo "nav ctl $navctl: Nav2 goals start with $goal (FollowPathGoal stays selectable)"
  [ -z "$nojsp" ] || echo "no joint_state_publisher: bringup without it (wheel and caster frames are not published)"
  [ -z "$nojs" ] || echo "bringup joint_states moved to an unused name (no empty tf)"
  [ -z "$lean" ] || echo "cpu lean on:$lean"
  [ "$navctl" != tb ] || echo "nav ctl tb: FollowPathMPPI_G_settle_A3_e_f_g is loaded too; switch back with the controller selector topic"
fi
# 다 올라올 때까지 기다리며 알린다(Nav2 active, 시작 자리 확인). 최대 READY_TIMEOUT초(기본 240)
# 기본은 터미널에서 직접 칠 때만 기다린다(robots.sh 등 ssh로 부르면 예전처럼 바로 끝남). WAIT_READY=1 · 0으로 강제
# 기다리는 것만 하고 launch는 건드리지 않는다: 시간을 넘겨도 launch는 계속 돈다
wait_ready=${WAIT_READY:-}
[ -n "$wait_ready" ] || { [ -t 1 ] && wait_ready=1 || wait_ready=0; }
if [ "$wait_ready" != 0 ] && [ -z "$nomo" ]; then
  group=$(cat logs/launch.pid)
  want_trust=1; [ "$loc" = false ] && want_trust=
  nav_ok=; trust_ok=; started_at=$SECONDS; limit=${READY_TIMEOUT:-240}
  echo "waiting for Nav2 (up to ${limit} s; Ctrl+C only stops this wait, not the robot)..."
  while :; do
    if [ -z "$nav_ok" ] && grep -q "Nav2 is active" "$log"; then
      nav_ok=1; echo "  [$((SECONDS - started_at)) s] Nav2 is active"
    fi
    if [ -n "$want_trust" ] && [ -z "$trust_ok" ] && grep -q "start pose trusted" "$log"; then
      trust_ok=1; echo "  [$((SECONDS - started_at)) s] $(grep -m1 -o 'start pose trusted.*' "$log")"
    fi
    if [ -n "$nav_ok" ] && { [ -z "$want_trust" ] || [ -n "$trust_ok" ]; }; then
      echo "READY: pode is up ($((SECONDS - started_at)) s). Start the PC fleet now."
      [ -z "$avoidhost" ] || echo "  and on the PC: tools/real_pode/avoid_pc.sh $1 $avoid"
      break
    fi
    if grep -qE "Caught exception in launch|process has died" "$log"; then
      echo "NOT READY: launch error, see $PWD/$log"
      grep -m3 -E "Caught exception in launch|process has died" "$log" | cut -c1-200; exit 1
    fi
    if ! pgrep -g "$group" > /dev/null; then
      echo "NOT READY: launch exited, see $PWD/$log"; exit 1
    fi
    if [ $((SECONDS - started_at)) -ge "$limit" ]; then
      echo "NOT READY after ${limit} s (Nav2 ${nav_ok:-no}, start pose ${trust_ok:-no}); still running, see $PWD/$log"
      exit 1
    fi
    sleep 1
  done
fi
