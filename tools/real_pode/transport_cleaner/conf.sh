# source 전용. 운반 2 + 청소 1 판의 설정 파일을 읽는다(없으면 환경 값만 쓴다)
#   CONF=<파일> 또는 ~/.config/iponic/transport_cleaner.conf. 틀은 run.conf.example
#   PROFILE=<파일>이면 설정 파일 다음에 이 파일도 읽는다(시연 프로필, 예: demo_1214.conf). 프로필 값이 설정 파일 값보다 앞선다
# 이미 환경에 준 값이 두 파일 값보다 앞선다: 아래 목록의 키와, 두 파일의 주석 아닌 줄에 "대문자_이름=" 꼴로 적힌 모든 키
# (한 줄에 여럿이어도: export A=1 B=2)
# 프로필이 없거나 못 읽으면 설정 파일까지는 읽은 채 2를 돌려준다(부르는 쪽이 정한다: robots.sh stop · status는 계속)
_tc_conf=${CONF:-$HOME/.config/iponic/transport_cleaner.conf}
_tc_prof=${PROFILE:-}
if [ -n "${CONF:-}" ] && [ ! -e "$_tc_conf" ]; then
  echo "conf.sh: 설정 파일이 없다: $_tc_conf"; return 2
fi
_tc_names=$(for _f in "$_tc_conf" "$_tc_prof"; do
  [ -f "$_f" ] && grep -v '^[[:space:]]*#' "$_f" | grep -oE '(^|[^A-Za-z0-9_])[A-Z_][A-Z0-9_]*=' | sed -E 's/^[^A-Z_]//; s/=$//'
  done)
_tc_keep=$(for _v in HOSTS CLEANER ROBOTS OUT NAV2FLEET_WS_SETUP CLEAN_MAX_LAPS LOC_TRUST \
    DOCK_FRONT DOCK_MODE ALLOW_DOCK_NODE CLEAN_EDGE_EVERY CLEAN_CORNER_R CLEAN_EDGE_GAP_M CLEAN_EDGE_END_IN_M DOCK_EXIT_REPLAN KEEPOUT_BACKOUT CLEAN_AVOID CLEAN_DOCK CLEAN_ROUTE_LEGS CLEAN_WAIT_NEAR_M CLEAN_SKIP_PARKED CLEAN_NAV2_AVOID CLEAN_TRIM_PARKED CLEAN_AVOID_REMEMBER CLEAN_AVOID_NEAR_SHELF CLEAN_AVOID_EDGE CLEAN_AVOID_HOLD CLEAN_AVOID_SWEEP CLEAN_HOLD_ETA CLEAN_NO_PREWAIT CLEAN_YIELD_FAST CLEAN_CLOSE_ON_POSE CLEAN_CLOSE_MARGIN_M CLEAN_CLOSE_SKIP_DOCK START_SETTLE_S JOIN_GAP_S ESTOP_STUB CLEAN_HOME_MEET CLEAN_CONFLICT_SKIP_START CLEAN_REJOIN_CHECK CLEAN_YIELD_BAND_AHEAD CLEAN_YIELD_MARGIN_ZERO CLEAN_PRIVATE_LEAVE CLEAN_PRIVATE_GOAL_M CLEAN_SHARE ETA_PROFILE AISLE_FIRST PLAN_FAIL_RETRY KEEPOUT_ESCAPE RPP_CENTER FAKE_ARMS NAV_CTL NAV_PLANNER LOCAL_INFLATION CLEANER_NAV CLEANER_PLAN_KEEP KEEP_TIMED NO_JSP NO_JOINT_STATES POSE_RELAY FSM_LEAN WATCHDOG_CPP NAV_LEAN BAG_LEAN BAG_COSTMAP IMU_REC POSE_HOLD EARLY_YIELD AMCL_ALPHA AMCL_REFRESH NAV_PROGRESS_S MPPI_REGEN EKF SCAN_DESKEW TRAY_FILTER VISION_LINK VISION_OFF VISION_PYTHON VISION_TRACKS FSM_WATCH \
    $_tc_names; do
  [ -n "${!_v+x}" ] && printf '%s=%q\n' "$_v" "${!_v}"; done)
_tc_rc=0
if [ -f "$_tc_conf" ]; then
  # shellcheck disable=SC1090
  source "$_tc_conf" || { echo "conf.sh: 설정 파일을 못 읽음: $_tc_conf"; _tc_rc=2; }
fi
if [ $_tc_rc = 0 ] && [ -n "$_tc_prof" ]; then
  if [ ! -f "$_tc_prof" ]; then
    echo "conf.sh: 프로필 파일이 없다: $_tc_prof"; _tc_rc=2
  else
    # shellcheck disable=SC1090
    source "$_tc_prof" || { echo "conf.sh: 프로필 파일을 못 읽음: $_tc_prof"; _tc_rc=2; }
  fi
fi
eval "$_tc_keep"
unset _tc_keep _tc_names _v _f _tc_conf _tc_prof
return $_tc_rc
