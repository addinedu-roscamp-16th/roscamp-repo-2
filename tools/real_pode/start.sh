#!/usr/bin/env bash
# bringup + Nav2 + pode_fsm을 뒤에서 띄운다:  start.sh pode1 0.12 0.10 1.5708 [0.12]
# (namespace, 지도 위 로봇 자리 x y yaw, 속도 m/s 기본 0.12). 기록: logs/launch_*.log
# 두 대 이상이면 PEER_ROBOTS=pode1,pode2 start.sh ...  (peer 층을 켠다. 안 주면 꺼짐)
# 도킹 대역을 PC에서 돌리면 DOCK_STUB=1 start.sh ...  (pode_fsm Dock 서버를 /<ns>/dock_fsm으로 비킨다)
# 고정 경로 충돌 검사는 기본 꺼짐(시뮬과 같다). 켜 두려면 FIXED_LINE_CHECK=1 start.sh ...
# Nav2 goal 길 유지 노드(해결안 A)는 기본 켬. 끄려면 PLAN_KEEP=0 start.sh ...
# 길 유지 시간 조건(D24 안 ①, 막힘 hold_s · 되돌아감 return_s · 막힌 자리 memory_s)은 기본 꺼짐.
#   켜려면 KEEP_TIMED=1 start.sh ...  (PLAN_KEEP=0과 함께 주면 거절. docs/keeper_timed_1214/)
# 시작 자리 확인(loc_trust)은 기본 켬. 끄려면 LOC_TRUST=0 start.sh ...
# 비상정지(/safety/estop)를 따르게 하려면 ESTOP_REQUIRED=1 start.sh ... (estop 노드가 있어야 움직인다)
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
#   통로 먼저는 AISLE_FIRST=1 start.sh ...  (운반 로봇만. 전역 장애물 층을 끈 채 통로로 가 보고 막히면 켠다.
#   pode_aisle_first가 깔려 있어야. CLEANER=1 · NO_MOTION=1과는 함께 받지 않는다)
#   통로 가운데 맞추기는 RPP_CENTER=1 start.sh ...  (운반 로봇만, 기본 끔. 좁은 통로에서 고정 경로 RPP가
#   라이다로 잰 양쪽 벽 가운데로 달린다. pode_rpp_center가 깔려 있어야. CLEANER=1 · NO_MOTION=1과는 함께 받지 않는다)
# joint_state_publisher 끄기는 NO_JSP=1 start.sh ...  (joint_state_publisher:=false. 바퀴 · 캐스터 프레임 4개만 빠진다.
#   청소 로봇도 받는다. NO_MOTION=1과는 함께 받지 않는다)
# bringup 관절 상태 돌리기는 NO_JSP=1 NO_JOINT_STATES=1 start.sh ...  (bringup_joint_states:=false. 빈 tf가 사라진다.
#   NO_JSP=1일 때만 받는다)
# CPU 줄이기(모두 기본 끔): POSE_RELAY=1(자세 중계, pode_pose_relay), FSM_LEAN=1(pode_fsm 타이머 하나로),
#   WATCHDOG_CPP=1(cmd_vel 감시 C++ 판, pode_cmd_watchdog), NAV_LEAN=1(Nav2 bond 배달 줄이기). 청소 로봇도 받는다. NO_MOTION=1과는 함께 받지 않는다
# 길 만들기 실패 재시도는 PLAN_FAIL_RETRY=1 start.sh ...  (기본 끔, 운반 로봇만. Nav2가 길을 못 만들면 선 칸이 막혔을 때
#   0.10 m 물러나고, 아니면 3 s 기다렸다 다시 짠다(최대 3번). CLEANER=1 · NO_MOTION=1과는 함께 받지 않는다)
# 마지막 자세 보내기는 POSE_HOLD=1 start.sh ...  (hold_last_pose:=true, 기본 끔. 자세가 낡으면 빈 자세 대신 마지막 자세를
#   그때 시각으로 알린다. 청소 로봇도 받는다. NO_MOTION=1과는 함께 받지 않는다)
# stop.sh로 내린 지 40 s가 안 됐으면 남은 만큼 기다렸다 띄운다(내린 직후 다시 띄우면 Nav2가 안 실리는 일). START_REST_S=0이면 안 기다린다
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
  for v in DOCK_STUB FIXED_LINE_CHECK PLAN_KEEP KEEP_TIMED CLEANER MPPI AISLE_FIRST RPP_CENTER NO_JSP NO_JOINT_STATES \
      POSE_RELAY FSM_LEAN WATCHDOG_CPP NAV_LEAN PLAN_FAIL_RETRY POSE_HOLD; do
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
# KEEP_TIMED는 1이면 켜고, 비었거나 0이면 끈다. 그 밖의 값은 거절한다
ktimed=${KEEP_TIMED:-0}
case $ktimed in
  0) ktimed= ;;
  1) ktimed=true ;;
  *) echo "bad KEEP_TIMED: use 1 (or unset/0)"; exit 2 ;;
esac
[ -z "$ktimed" ] || [ "$keep" = true ] ||
  { echo "KEEP_TIMED=1 needs PLAN_KEEP on (unset or 1)"; exit 2; }
# LOC_TRUST는 0이면 끄고(loc_trust:=false), 비었거나 1이면 launch 기본(켬). 그 밖의 값은 거절한다
loc=${LOC_TRUST:-1}
case $loc in
  0) loc=false ;;
  1) loc= ;;
  *) echo "bad LOC_TRUST: use 0 (or unset/1)"; exit 2 ;;
esac
# ESTOP_REQUIRED는 1이면 비상정지를 따르고(estop_required:=true), 비었거나 0이면 끈다. 그 밖의 값은 거절한다
estop=${ESTOP_REQUIRED:-0}
case $estop in
  0) estop= ;;
  1) estop=true ;;
  *) echo "bad ESTOP_REQUIRED: use 1 (or unset/0)"; exit 2 ;;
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
# AISLE_FIRST는 1이면 통로 먼저(aisle_first:=true), 비었거나 0이면 끈다. 그 밖의 값은 거절한다
aisle=${AISLE_FIRST:-0}
case $aisle in
  0) aisle= ;;
  1) aisle=true ;;
  *) echo "bad AISLE_FIRST: use 1 (or unset/0)"; exit 2 ;;
esac
# RPP_CENTER는 1이면 통로 가운데 맞추기(rpp_center:=true), 비었거나 0이면 끈다. 그 밖의 값은 거절한다
center=${RPP_CENTER:-0}
case $center in
  0) center= ;;
  1) center=true ;;
  *) echo "bad RPP_CENTER: use 1 (or unset/0)"; exit 2 ;;
esac
# NO_JSP는 1이면 joint_state_publisher를 빼고(joint_state_publisher:=false), 비었거나 0이면 그대로. 그 밖의 값은 거절한다
nojsp=${NO_JSP:-0}
case $nojsp in
  0) nojsp= ;;
  1) nojsp=false ;;
  *) echo "bad NO_JSP: use 1 (or unset/0)"; exit 2 ;;
esac
# NO_JOINT_STATES는 1이면 bringup의 joint_states를 안 듣는 이름으로(bringup_joint_states:=false), 비었거나 0이면 그대로
nojs=${NO_JOINT_STATES:-0}
case $nojs in
  0) nojs= ;;
  1) nojs=false ;;
  *) echo "bad NO_JOINT_STATES: use 1 (or unset/0)"; exit 2 ;;
esac
if [ -n "$nojs" ] && [ -z "$nojsp" ]; then
  echo "NO_JOINT_STATES=1 needs NO_JSP=1 (the maker launch cannot be remapped alone)"; exit 2
fi
# CPU 줄이기 스위치: 1이면 launch 인자를 더하고, 비었거나 0이면 그대로. 그 밖의 값은 거절한다
lean= leanpkg=
lean_on() {  # NAME VALUE ARG [PACKAGE/실행 파일]
  case $2 in
    0) ;;
    1) lean+=" $3"; [ -z "${4:-}" ] || leanpkg+=" $1:$4" ;;
    *) echo "bad $1: use 1 (or unset/0)"; exit 2 ;;
  esac
}
lean_on POSE_RELAY "${POSE_RELAY:-0}" pose_relay:=true pode_pose_relay/pose_relay
lean_on FSM_LEAN "${FSM_LEAN:-0}" lean_timers:=true
lean_on WATCHDOG_CPP "${WATCHDOG_CPP:-0}" watchdog_cpp:=true pode_cmd_watchdog/cmd_watchdog
lean_on NAV_LEAN "${NAV_LEAN:-0}" nav_lean:=true
[ -z "$ktimed" ] || lean+=" plan_keep_timed:=true"
# 길 만들기 실패 재시도도 launch 인자 하나만 더한다
lean_on PLAN_FAIL_RETRY "${PLAN_FAIL_RETRY:-0}" plan_fail_retry:=true
if [ "${PLAN_FAIL_RETRY:-}" = 1 ] && [ -n "$wall" ]; then
  echo "PLAN_FAIL_RETRY=1 does not take CLEANER=1 (transport robots only)"; exit 2
fi
# 마지막 자세 보내기도 launch 인자 하나만 더한다(청소 로봇도 받는다)
lean_on POSE_HOLD "${POSE_HOLD:-0}" hold_last_pose:=true
# 통로 먼저는 운반 로봇만(청소 로봇은 건드리지 않는다)
if [ -n "$aisle" ] && [ -n "$wall" ]; then
  echo "AISLE_FIRST=1 does not take CLEANER=1 (transport robots only)"; exit 2
fi
# 청소 로봇은 일부러 가운데가 아닌 줄을 달린다
if [ -n "$center" ] && [ -n "$wall" ]; then
  echo "RPP_CENTER=1 does not take CLEANER=1 (transport robots only)"; exit 2
fi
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
# 통로 먼저는 pode_aisle_first가 이 로봇에 빌드돼 있어야 한다(deploy.sh가 보냄). 없으면 launch 전에 멈춘다
if [ -n "$aisle" ]; then
  afpkg=
  IFS=: read -ra prefixes <<< "${AMENT_PREFIX_PATH:-}"
  for p in "${prefixes[@]}"; do [ -f "$p/share/pode_aisle_first/package.xml" ] && afpkg=$p; done
  [ -n "$afpkg" ] || { echo "AISLE_FIRST=1 needs pode_aisle_first built on this robot (cd ~/nav2fleet_ws &&" \
    "colcon build --packages-select pode_aisle_first); not started. Use AISLE_FIRST=0 instead"; exit 1; }
fi
# 통로 가운데 맞추기는 pode_rpp_center가 이 로봇에 빌드돼 있어야 한다(deploy.sh가 보냄). 없으면 launch 전에 멈춘다
if [ -n "$center" ]; then
  rcpkg=
  IFS=: read -ra prefixes <<< "${AMENT_PREFIX_PATH:-}"
  for p in "${prefixes[@]}"; do [ -f "$p/share/pode_rpp_center/package.xml" ] && rcpkg=$p; done
  [ -n "$rcpkg" ] || { echo "RPP_CENTER=1 needs pode_rpp_center built on this robot (cd ~/nav2fleet_ws &&" \
    "colcon build --packages-select pode_rpp_center); not started. Use RPP_CENTER=0 instead"; exit 1; }
fi
# CPU 줄이기용 패키지도 빌드돼 있어야 한다. 없으면 launch 전에 멈춘다
IFS=: read -ra prefixes <<< "${AMENT_PREFIX_PATH:-}"
for need in $leanpkg; do
  found= exe=${need#*:} pkg=${need#*:}; pkg=${pkg%/*}
  for p in "${prefixes[@]}"; do [ -x "$p/lib/$exe" ] && found=1; done
  [ -n "$found" ] || { echo "${need%%:*}=1 needs $pkg built on this robot (cd ~/nav2fleet_ws &&" \
    "colcon build --packages-select $pkg); not started"; exit 1; }
done
# 내린 바로 뒤에 다시 띄우면 launch가 Nav2 컨테이너를 못 찾아 노드가 하나도 안 실리는 일이 있다
# (12-15 pode2: 쉼 0 s 8번 중 4번, 40 s 쉼 6번 모두 뜸. results/2026-12-15/perf_step3/raw/ds_start_rest.csv).
# stop.sh가 실제로 내렸을 때 남긴 시각(logs/stopped_at)에서 START_REST_S(기본 40 s, 0이면 안 기다림)가 지나지 않았으면 남은 만큼 기다린다.
# 기다리는 동안 정지 기록(logs/estop.log)이 늘면 출발하지 않는다(robots.sh stop이 다녀간 것)
rest=${START_REST_S:-40}
[[ $rest =~ ^(0|[1-9][0-9]*)$ ]] || { echo "bad START_REST_S: use whole seconds (0 = no wait)"; exit 2; }
st=$(cat logs/stopped_at 2>/dev/null)
if [ "$rest" -gt 0 ] && [[ $st =~ ^[0-9]+$ ]]; then
  since=$(( $(date +%s) - st ))
  if [ "$since" -ge 0 ] && [ "$since" -lt "$rest" ]; then
    echo "last stop was ${since}s ago: waiting $((rest - since))s before launch (START_REST_S=$rest)"
    e0=$(stat -c %s logs/estop.log 2>/dev/null || echo 0)
    while [ $(( $(date +%s) - st )) -lt "$rest" ]; do
      sleep 1
      [ "$(stat -c %s logs/estop.log 2>/dev/null || echo 0)" = "$e0" ] \
        || { echo "a stop was recorded while waiting: not started"; exit 3; }
    done
  fi
fi
log=logs/launch_$(date +%H%M%S).log
rm -f logs/launch.pid
# launch에는 잠금 fd를 넘기지 않는다
setsid bash -c 'echo $$ > logs/launch.pid
  if [ -n "$7" ]; then
    exec ros2 launch pode_fsm pode_fsm.launch.py namespace:="$1" no_motion:=true \
      initial_x:="$2" initial_y:="$3" initial_yaw:="$4" estop_required:="${18:-false}"
  fi
  extra=(); [ -z "$5" ] || extra=(peer_obstacles:=true peer_robots:="$5")
  [ -z "$6" ] || extra+=(dock_aside:=true)
  [ -z "$8" ] || extra+=(plan_keep:="$8")
  [ -z "$9" ] || extra+=(follow_wall:=true)
  [ -z "${10}" ] || extra+=(mppi_timed:=true)
  [ -z "${11}" ] || extra+=(loc_trust:="${11}")
  [ -z "${12}" ] || extra+=(goal_controller:="${12}")
  [ -z "${13}" ] || extra+=(aisle_first:=true)
  [ -z "${14}" ] || extra+=(joint_state_publisher:="${14}")
  [ -z "${15}" ] || extra+=(bringup_joint_states:="${15}")
  extra+=(${16})
  [ -z "${17}" ] || extra+=(rpp_center:=true)
  [ -z "${18}" ] || extra+=(estop_required:="${18}")
  exec ros2 launch ./real_pode.launch.py \
  namespace:="$1" initial_x:="$2" initial_y:="$3" initial_yaw:="$4" "${extra[@]}"' \
  _ "$1" "$2" "$3" "$4" "$peers" "$dock" "$nomo" "$keep" "$wall" "$mppi" "$loc" "$goal" "$aisle" "$nojsp" "$nojs" "$lean" "$center" "$estop" \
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
  [ -z "$aisle" ] || echo "aisle first on: global obstacle layer off until the robot is stuck (pode_aisle_first)"
  [ -z "$center" ] || echo "rpp center on: fixed paths keep to the middle of narrow corridors (pode_rpp_center)"
  [ -z "$nojsp" ] || echo "no joint_state_publisher: bringup without it (wheel and caster frames are not published)"
  [ -z "$nojs" ] || echo "bringup joint_states moved to an unused name (no empty tf)"
  [ -z "$lean" ] || echo "cpu lean on:$lean"
  [ "$navctl" != tb ] || echo "nav ctl tb: FollowPathMPPI_G_settle_A3_e_f_g is loaded too; switch back with the controller selector topic"
fi
