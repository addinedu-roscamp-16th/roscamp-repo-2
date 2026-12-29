#!/usr/bin/env bash
# 관제 PC에서 실물 Pode에 SSH로 붙어 로봇에 깔린 <HOME>/nav2fleet_real/ 스크립트를 부른다.
#   pode_connect.sh check <세션 폴더>   띄우지 않고 확인만(SSH · 배포판 · 겹침)
#   pode_connect.sh start <세션 폴더>   한 대씩 띄우고(1 ~ 8단계), 준비된 Pode를 지켜봄(끝나지 않음)
#   pode_connect.sh stop <세션 폴더>    연결 스크립트를 끝내고, 1단계를 시작한 Pode를 함께 내림
#   pode_connect.sh restart <세션 폴더> <podeN>
#       연결 스크립트를 끝내고 이어받아, 그 Pode를 내리고 1단계부터 다시. 멈춘 순서를 이어 띄우고 지켜봄
# 종료 0 = 모든 Pode 통과, 1 = 실패, 2 = 쓰는 법 · 입력 오류, 3 = 다른 연결 · 정지가 진행 중.
# 시간(초): PC_READY_TIMEOUT(600) PC_POLL_S(5) PC_LOCALIZE_S(90) PC_WATCH_S(15)
#   PC_CAMERA_WAIT_S(3) PC_SSH_TIMEOUT(60) PC_STOP_WAIT_S(25, stop.sh 뒤)
#   PC_START_WAIT_S(60, 원격 start.sh가 끝나기를). PC_WATCH_ONCE=1이면 지켜보기를 한 번 돌고 끝(시험용).
# 입력은 <세션 폴더>/session.env, 진행은 session.state · <podeN>.state에 쓴다.
# 설계: docs/superpowers/specs/2026-12-24-pode-connect-design.md 4장
# 시험: bash tools/ops/test/test_pode_connect.sh

# load_session이 채운다
declare -gA SESS=()
declare -ga PODE_LIST=()
SESSION_DIR=
# 상태 파일에 같이 쓰는 값(키는 "podeN.HOME" 꼴)
declare -gA POD_INFO=()
# 준비되어 지켜보는 Pode와 마지막으로 지켜본 때($SECONDS), 마지막 결과가 ok가 아닌 Pode
declare -ga READY_LIST=()
declare -gA WATCH_BAD=()
# 지켜보기에서 연달아 답이 없던 횟수. 읽기만 하는 확인은 UNKNOWN_LIMIT번까지 기다린다
declare -gA WATCH_MISS=()
UNKNOWN_LIMIT=3
WATCH_AT=0
# 원격 명령이 답 없이 끊겼을 때의 설명
UNKNOWN_MSG='결과 확인 못함'
# 주행 스택 프로세스(겹침 · 지켜보기 · 남은 것 확인). Nav2는 component_container_isolated 한 프로세스로 뜨고,
# pode_fsm은 실행 파일 경로로 찾는다(인자에 pode_fsm만 있는 cpu_log.py 같은 도구는 빼려고). [x]는 pgrep 자신을 빼려고
STACK_PAT='[l]ib/pode_fsm/|[c]omponent_container_isolated'
# stop.sh 뒤에 남는 제조사 · 보조 프로세스. plan_keep은 실행 파일 경로로 좁힌다
# (녹화기 명령줄의 토픽 이름 plan_kept · plan_keep/decision에 걸리지 않게)
EXTRA_PAT='[j]oint_state_publisher|[l]ib/pode_plan_keep/plan_keep'
# 끈 뒤 남은 것 확인
LEFT_PAT="$STACK_PAT|$EXTRA_PAT"
# 다시 시작 중인 Pode(이 세션의 bag · 송출이 살아 있으면 4 · 8단계를 건너뜀)
KEEP_POD=
# camera_owner가 채운다
CAM_PID=

usage() {
  echo "usage: pode_connect.sh check|start|stop <세션 폴더> | restart <세션 폴더> <podeN>" >&2
  return 2
}

# session.env는 source하지 않고 줄 단위로 읽어 허용한 키와 글자만 받는다
load_session() {
  local LC_ALL=C file="$1/session.env" line k v pode p
  SESS=()
  PODE_LIST=()
  [ -f "$file" ] || { echo "없음 $file" >&2; return 2; }
  while IFS= read -r line || [ -n "$line" ]; do
    [[ $line == *=* ]] || { echo "session.env: '=' 없는 줄" >&2; return 2; }
    k=${line%%=*}
    v=${line#*=}
    [[ $k =~ ^(SESSION|SERVER|PC_IP|PODES|PODE[123]_(HOST|HOME|X|Y|YAW|BAG|CAMERA|PORT))$ ]] ||
      { echo "session.env: 모르는 키 $k" >&2; return 2; }
    [[ $v =~ ^[A-Za-z0-9@._/:,-]*$ ]] || { echo "session.env: $k 값에 쓸 수 없는 글자" >&2; return 2; }
    SESS[$k]=$v
  done < "$file"
  IFS=, read -ra PODE_LIST <<< "${SESS[PODES]:-}"
  [ "${#PODE_LIST[@]}" -gt 0 ] || { echo "session.env: PODES가 비었음" >&2; return 2; }
  local seen=' '
  for pode in "${PODE_LIST[@]}"; do
    [[ $pode =~ ^pode[123]$ ]] || { echo "session.env: PODES에 모르는 이름 $pode" >&2; return 2; }
    [[ $seen != *" $pode "* ]] || { echo "session.env: PODES에 $pode가 두 번" >&2; return 2; }
    seen+="$pode "
    p=${pode^^}
    # 설계 4-3의 모양만 받는다('-'로 시작하는 주소는 ssh가 옵션으로 읽는다)
    [[ ${SESS[${p}_HOST]:-} =~ ^[a-z_][a-z0-9_-]*@[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] ||
      { echo "session.env: ${p}_HOST는 사용자@IPv4 꼴이어야 함" >&2; return 2; }
    [[ ${SESS[${p}_HOME]:-} =~ ^(/[A-Za-z0-9._/-]+)?$ ]] ||
      { echo "session.env: ${p}_HOME은 비우거나 /로 시작하는 경로(영문 · 숫자 · ._/-)" >&2; return 2; }
  done
  SESSION_DIR=$1
}

pode_val() { local k="${1^^}_$2"; printf '%s' "${SESS[$k]:-}"; }

# 원격에 넘길 값 하나. load_session이 받는 글자만 있으면 그대로, 아니면 %q
q() {
  if [[ $1 =~ ^[A-Za-z0-9@._/:,-]+$ ]]; then printf '%s' "$1"; else printf '%q' "$1"; fi
}

# SSH에 넘길 문자열 하나. 로그인 셸이 뜬 뒤에 HOME을 바꾼다(.bashrc는 원래 HOME에서 읽어야 한다)
remote_cmd() {
  local inner='' q="'" esc="'\\''"
  [ -z "$1" ] || inner="export HOME=$(printf '%q' "$1"); "
  inner+="cd \"\$HOME/nav2fleet_real\" && {"$'\n'"$2"$'\n'"}"
  printf 'bash -lc %s%s%s' "$q" "${inner//$q/$esc}" "$q"
}

# ssh_pode PODE 문자열: 그대로 보냄
# 제한 시간 안에 끝나지 않으면 124. 9>&-: ssh가 잠금을 물려받지 않게
# (start에서 $(…)로 부를 때는 서브셸도 $(exec 9>&-; …)로 닫아야 한다)
ssh_pode() {
  timeout "${PC_SSH_TIMEOUT:-60}" ssh -o BatchMode=yes -o ConnectTimeout=5 "$(pode_val "$1" HOST)" "$2" < /dev/null 9>&-
}

# rssh PODE INNER: <HOME>/nav2fleet_real에서 INNER를 실행
rssh() {
  ssh_pode "$1" "$(remote_cmd "$(pode_val "$1" HOME)" "$2")"
}

# write_state FILE KEY=VAL…: 파일 전체를 바꿔 씀. 값은 한 줄, MSG는 160자
write_state() {
  local LC_ALL=C.UTF-8 file=$1 kv k v tmp
  shift
  tmp=$(mktemp "$file.XXXXXX") || return 1
  for kv in "$@"; do
    k=${kv%%=*}
    v=${kv#*=}
    v=${v//[$'\r\n\t']/ }
    [ "$k" != MSG ] || v=${v:0:160}
    printf '%s=%s\n' "$k" "$v"
  done > "$tmp"
  mv -f -- "$tmp" "$file"
}

session_state() {
  write_state "$SESSION_DIR/session.state" "PHASE=$1" "WAITING=$2" "AT=$(date +%s)"
}

# pode_state PODE STEP RESULT [MSG]: 상태 파일을 쓰고 run.log(표준 출력)에도 한 줄
pode_state() {
  echo "$1 STEP=$2 RESULT=$3${4:+ $4}"
  # 4단계부터는 로봇에 무언가를 띄운다. 다시 시작이 앞 단계에서 멈춰도 남도록 따로 적어 둔다
  [[ ! $2 =~ ^(bag|start|ready|status|camera|watch)$ ]] || POD_INFO[$1.STARTED]=1
  write_state "$SESSION_DIR/$1.state" "STEP=$2" "RESULT=$3" "AT=$(date +%s)" "MSG=${4:-}" \
    "HOME=${POD_INFO[$1.HOME]:-}" "BAG_PATH=${POD_INFO[$1.BAG_PATH]:-}" \
    "BAG_SIZE=${POD_INFO[$1.BAG_SIZE]:-}" "ROBOT_STATE=${POD_INFO[$1.ROBOT_STATE]:-}" \
    "STARTED=${POD_INFO[$1.STARTED]:-}"
}

last_line() { printf '%s\n' "$1" | sed '/^[[:space:]]*$/d' | tail -n 1; }

# 배포판 확인 명령(설계 4-2의 2단계). 인자는 카메라 켬(0/1)
deploy_probe() {
  local files='nav2fleet_real/start.sh nav2fleet_real/stop.sh nav2fleet_real/bag_record.sh nav2fleet_real/env.sh'
  [ "$1" != 1 ] || files+=' nav2fleet_real/camera_tx.sh'
  files+=' nav2fleet_ws/install/local_setup.bash pinky_pro/install/local_setup.bash'
  printf '%s' "echo \"HOME=\$HOME\"; m=0; for f in $files; do [ -e \"\$HOME/\$f\" ] || { echo \"없음 \$f\"; m=1; }; done; [ \$m = 0 ]"
}

# 1단계: 비밀번호 없는 SSH
check_ssh() {
  local pode=$1
  local rc
  pode_state "$pode" ssh run
  ssh_pode "$pode" true > /dev/null 2>&1
  rc=$?
  if [ "$rc" -eq 124 ]; then
    pode_state "$pode" ssh unknown "$UNKNOWN_MSG"
    return 1
  fi
  if [ "$rc" -ne 0 ]; then
    pode_state "$pode" ssh fail \
      "비밀번호 없는 SSH가 안 됩니다. 관제 PC에서 \`ssh-copy-id $(pode_val "$pode" HOST)\`를 한 번 하세요"
    return 1
  fi
  pode_state "$pode" ssh ok
}

# 없는 파일 이름들을 화면에 보일 말로(파일 이름은 run.log에 남는다)
missing_words() {
  local f out=
  for f in $1; do
    case $f in
      */start.sh) f='주행 프로그램 시작' ;;
      */stop.sh) f='주행 프로그램 내리기' ;;
      */bag_record.sh) f='녹화 도구' ;;
      */env.sh) f='환경 설정' ;;
      */camera_tx.sh) f='카메라 송출 도구' ;;
      nav2fleet_ws/*) f='주행 프로그램 빌드' ;;
      pinky_pro/*) f='로봇 기본 프로그램 빌드' ;;
      *) f='알 수 없는 항목' ;;
    esac
    out+=${out:+, }$f
  done
  printf '%s' "$out"
}

# 2단계: 배포판 파일
check_deploy() {
  local pode=$1 out rc missing msg
  pode_state "$pode" deploy run
  out=$(exec 9>&-; rssh "$pode" "$(deploy_probe "$(pode_val "$pode" CAMERA)")" 2>&1)
  rc=$?
  POD_INFO[$pode.HOME]=$(printf '%s\n' "$out" | sed -n 's/^HOME=//p' | tail -n 1)
  if [ "$rc" -eq 124 ]; then
    pode_state "$pode" deploy unknown "$UNKNOWN_MSG"
    return 1
  fi
  if [ "$rc" -ne 0 ]; then
    missing=$(printf '%s\n' "$out" | sed -n 's/^없음 //p' | paste -sd ' ' -)
    if [ -n "$missing" ]; then
      echo "$pode 없는 파일: $missing"
      msg="배포판에 없는 것: $(missing_words "$missing")"
    elif [[ $out == *cd:*nav2fleet_real* ]]; then
      msg="배포판에 없는 것: 배포 폴더"
    else
      msg="배포판을 확인 못함: $(last_line "$out")"
    fi
    pode_state "$pode" deploy fail "$msg"
    return 1
  fi
  pode_state "$pode" deploy ok
}

# find_running PODE 패턴: 맞는 프로세스의 첫 줄을 찍음(없으면 빈 출력), 확인 못 하면 그 종료 코드.
# 패턴의 [x]는 pgrep이 이 명령 자신을 찾지 않게 한다. 셋째 인자는 빼고 볼 PID
find_running() {
  local out
  local rc
  out=$(exec 9>&-; rssh "$1" "pgrep -af '$2'; [ \$? -le 1 ]" 2>&1)
  rc=$?
  [ "$rc" -eq 0 ] || { last_line "$out"; return "$rc"; }
  printf '%s\n' "$out" | grep -E '^[0-9]+ ' | grep -v "^${3:--} " | head -n 1
}

# 3단계: 이미 도는 것이 없는지(끄지 않고 멈춤)
check_overlap() {
  local pode=$1 line rc keep= OUT RC
  pode_state "$pode" overlap run
  line=$(exec 9>&-; find_running "$pode" "$STACK_PAT")
  rc=$?
  if [ "$rc" -eq 124 ]; then
    pode_state "$pode" overlap unknown "$UNKNOWN_MSG"
    return 1
  fi
  if [ "$rc" -ne 0 ]; then
    pode_state "$pode" overlap fail "주행 프로그램 겹침을 확인 못함: $line"
    return 1
  fi
  if [ -n "$line" ]; then
    pode_state "$pode" overlap fail "이미 떠 있습니다: ${line:0:160}"
    return 1
  fi
  if [ "$(pode_val "$pode" CAMERA)" = 1 ]; then
    # 다시 시작: 이 세션이 띄운 송출은 그대로 두므로 겹침이 아니다
    if [ "$pode" = "$KEEP_POD" ] && camera_owner "$pode"; then keep=$CAM_PID; fi
    line=$(exec 9>&-; find_running "$pode" '[c]amera_tx|[c]am_tx|[g]st-launch' "$keep")
    rc=$?
    if [ "$rc" -eq 124 ]; then
      pode_state "$pode" overlap unknown "$UNKNOWN_MSG"
      return 1
    fi
    if [ "$rc" -ne 0 ]; then
      pode_state "$pode" overlap fail "카메라 겹침을 확인 못함: $line"
      return 1
    fi
    if [ -n "$line" ]; then
      pode_state "$pode" overlap fail "카메라 송출이 이미 돌고 있습니다: ${line:0:160}"
      return 1
    fi
  fi
  pode_state "$pode" overlap ok
}

# 1 ~ 3단계
check_one() {
  check_ssh "$1" && check_deploy "$1" && check_overlap "$1"
}

# 모든 Pode를 끝까지 확인한다
cmd_check() {
  local pode failed=
  for pode in "${PODE_LIST[@]}"; do
    session_state checking "$pode"
    check_one "$pode" || failed=${failed:-$pode}
  done
  if [ -n "$failed" ]; then
    session_state failed "$failed"
    return 1
  fi
  session_state checking ''
}

# ---- start (설계 4-2의 4 ~ 8단계, 4-4) ----

# 주행 관제가 켜졌는지(컨테이너 또는 컨테이너 밖 실행)
fleet_on() {
  [ "$(exec 9>&-; timeout 10 docker inspect -f '{{.State.Running}}' iponic-fleet-fleet-1 2> /dev/null)" = true ] ||
    pgrep -f '[f]leet_manager_node' > /dev/null
}

# run_ssh PODE INNER: 결과는 OUT · RC. 답이 없거나(124) 연결이 끊기면(255) 1
run_ssh() {
  OUT=$(exec 9>&-; rssh "$1" "$2" 2>&1)
  RC=$?
  [ "$RC" -ne 124 ] && [ "$RC" -ne 255 ]
}

# step_ssh PODE STEP INNER: 로봇을 바꾸는 명령. 답이 없으면 실행됐을 수 있으므로 unknown으로 남기고 1
step_ssh() {
  run_ssh "$1" "$3" || { pode_state "$1" "$2" unknown "$UNKNOWN_MSG"; return 1; }
}

# poll_ssh PODE STEP INNER: 읽기만 하는 확인. 답 없음이 연달아 UNKNOWN_LIMIT번이면 unknown
poll_ssh() {
  local miss=0
  until run_ssh "$1" "$3"; do
    miss=$((miss + 1))
    if [ "$miss" -ge "$UNKNOWN_LIMIT" ]; then
      pode_state "$1" "$2" unknown "$UNKNOWN_MSG"
      return 1
    fi
    sleep "${PC_POLL_S:-5}" 9>&-
    watch_due
  done
}

# stack_env PODE: 주행 스택(5단계)에 주는 환경(설계 4-3의 고정 값)
stack_env() {
  local IFS=,
  printf 'DISCOVERY_SERVER=%s CLEANER=0 MPPI=0 DOCK_STUB=1 ESTOP_REQUIRED=1' "$(q "${SESS[SERVER]}")"
  [ "${#PODE_LIST[@]}" -lt 2 ] || printf ' PEER_ROBOTS=%s' "$(q "${PODE_LIST[*]}")"
}

# 4단계: bag(고르면)
start_bag() {
  local pode=$1
  if [ "$(pode_val "$pode" BAG)" != 1 ]; then
    pode_state "$pode" bag skip
    return 0
  fi
  POD_INFO[$pode.BAG_PATH]="${POD_INFO[$pode.HOME]:-}/nav2fleet_real/bags/${SESS[SESSION]}"
  pode_state "$pode" bag run
  if [ "$pode" = "$KEEP_POD" ]; then
    step_ssh "$pode" bag "$(bag_probe)" || return 1
    if [ "$(printf '%s\n' "$OUT" | sed -n 's/^BAG=//p')" = "${SESS[SESSION]}" ]; then
      if printf '%s\n' "$OUT" | grep -qx ALIVE; then
        pode_state "$pode" bag skip "이 세션의 녹화가 돌고 있어 그대로 둠"
      else
        pode_state "$pode" bag skip "이 세션의 녹화가 멈춰 있음(같은 이름으로는 다시 켤 수 없음)"
      fi
      return 0
    fi
  fi
  step_ssh "$pode" bag \
    "DISCOVERY_SERVER=$(q "${SESS[SERVER]}") SUPER=1 ./bag_record.sh start $pode $(q "${SESS[SESSION]}")" || return 1
  if [ "$RC" -ne 0 ]; then
    pode_state "$pode" bag fail "bag 녹화를 시작하지 못했습니다: $(last_line "$OUT")"
    return 1
  fi
  pode_state "$pode" bag ok
}

# 로봇의 가장 새 launch 로그 이름
NEWEST_LOG='ls -t logs/launch_*.log 2>/dev/null | head -n 1'

# 5단계: 주행 스택. 시작 전 가장 새 로그 이름을 PREV_LOG에 둔다
start_stack() {
  local pode=$1 cmd
  pode_state "$pode" start run
  step_ssh "$pode" start "$NEWEST_LOG" || return 1
  PREV_LOG=$(last_line "$OUT")
  cmd="$(stack_env "$pode") ./start.sh $pode $(q "$(pode_val "$pode" X)") $(q "$(pode_val "$pode" Y)") $(q "$(pode_val "$pode" YAW)")"
  step_ssh "$pode" start "$cmd" || { printf '%s\n' "$OUT"; return 1; }
  printf '%s\n' "$OUT"
  if [ "$RC" -ne 0 ]; then
    pode_state "$pode" start fail "주행 프로그램 시작 실패: $(last_line "$OUT")"
    return 1
  fi
  pode_state "$pode" start ok
}

# 6단계 원격 본문: 가장 새 로그의 이름 · 두 줄이 있는지 · 끝 줄, start.sh가 적은 launch 묶음이 살아 있으면 ALIVE
ready_probe() {
  printf '%s\n' "l=\$($NEWEST_LOG); echo \"LOG=\$l\"" \
    "[ -s logs/launch.pid ] && pgrep -g \"\$(cat logs/launch.pid)\" > /dev/null && echo ALIVE" \
    "[ -z \"\$l\" ] || { grep -q 'Nav2 is active' \"\$l\" && echo NAV2; grep -q 'start pose trusted' \"\$l\" && echo POSE; echo \"TAIL=\$(tail -n 1 \"\$l\")\"; }; true"
}

# 6단계: 이번에 새로 생긴 로그에 두 줄이 다 있을 때까지
wait_ready() {
  local pode=$1 limit=${PC_READY_TIMEOUT:-600} began=$SECONDS log tail
  pode_state "$pode" ready run
  while :; do
    watch_due
    poll_ssh "$pode" ready "$(ready_probe)" || return 1
    log=$(printf '%s\n' "$OUT" | sed -n 's/^LOG=//p' | tail -n 1)
    tail=
    if [ -n "$log" ] && [ "$log" != "$PREV_LOG" ]; then
      if printf '%s\n' "$OUT" | grep -qx NAV2 && printf '%s\n' "$OUT" | grep -qx POSE; then
        break
      fi
      tail=$(printf '%s\n' "$OUT" | sed -n 's/^TAIL=//p' | tail -n 1)
    fi
    if ! printf '%s\n' "$OUT" | grep -qx ALIVE; then
      pode_state "$pode" ready fail "주행 프로그램이 준비 전에 내려갔습니다${tail:+: $tail}"
      return 1
    fi
    if [ $((SECONDS - began)) -ge "$limit" ]; then
      pode_state "$pode" ready fail "${limit}초 안에 준비되지 않았습니다${tail:+: $tail}"
      return 1
    fi
    sleep "${PC_POLL_S:-5}" 9>&-
  done
  pode_state "$pode" ready ok
}

# 7단계 원격 본문. 원격 timeout의 124가 ssh의 124로 보이지 않게 true로 끝낸다
status_probe() {
  printf '%s\n' "DISCOVERY_SERVER=$(q "${SESS[SERVER]}") SUPER=1; source env.sh || exit 1" \
    "m=\$(timeout 10 ros2 topic echo --once /$1/state 2> /dev/null)" \
    "echo \"STATE=\$(printf '%s\n' \"\$m\" | sed -n 's/^state: *//p' | grep -Eo '[A-Z_]+' | head -n 1)\"" \
    "echo \"DETAIL=\$(printf '%s\n' \"\$m\" | sed -n 's/^detail: *//p' | grep -Eo '[A-Z_]+' | head -n 1)\"" \
    "timeout 10 ros2 param get /$1/pode_fsm estop_required; true"
}

# 7단계: 상태 · 비상정지. 주행 관제가 꺼져 있어 ESTOP이 보이는 것이 정상
check_status() {
  local pode=$1 limit=${PC_LOCALIZE_S:-90} began=$SECONDS state detail required why
  pode_state "$pode" status run
  while :; do
    watch_due
    poll_ssh "$pode" status "$(status_probe "$pode")" || return 1
    state=$(printf '%s\n' "$OUT" | sed -n 's/^STATE=//p' | tail -n 1)
    detail=$(printf '%s\n' "$OUT" | sed -n 's/^DETAIL=//p' | tail -n 1)
    required=$(printf '%s\n' "$OUT" | sed -n 's/^Boolean value is: //p' | tail -n 1)
    POD_INFO[$pode.ROBOT_STATE]=$state
    case $state in
      '' | ESTOP | IDLE | LOCALIZING) ;;
      *)
        # 상태가 읽혔고 준비 상태가 아니면 비상정지 설정을 못 읽었어도 기다리지 않는다
        pode_state "$pode" status fail "로봇이 준비 상태가 아닙니다: $state"
        return 1
        ;;
    esac
    if [ "$RC" -ne 0 ] || [ -z "$state" ] || [ -z "$required" ]; then
      # 로봇이 바쁘면 한 번에 못 읽을 수 있어 제한 안에서는 다시 읽는다
      why="상태를 읽지 못했습니다: $(last_line "$OUT")"
    elif [ "$required" != True ]; then
      pode_state "$pode" status fail "비상정지를 따르지 않게 설정되어 있습니다"
      return 1
    else
      case $state in
        ESTOP | IDLE)
          # ESTOP이어도 detail이 LOCALIZING이면 아직 위치를 믿지 못하는 상태
          [ "$detail" = LOCALIZING ] || break
          ;;
        LOCALIZING) ;;
      esac
      why="위치 잡기가 ${limit}초를 넘었습니다. 이 Pode만 다시 시작하세요"
    fi
    if [ $((SECONDS - began)) -ge "$limit" ]; then
      pode_state "$pode" status fail "$why"
      return 1
    fi
    sleep "${PC_POLL_S:-5}" 9>&-
  done
  pode_state "$pode" status ok
}

# 8단계 원격 본문
camera_start_cmd() {
  printf 'mkdir -p logs; setsid nohup ./camera_tx.sh %s %s > logs/camera_tx.log 2>&1 < /dev/null & echo $! > logs/camera_tx.pid' \
    "$(q "$1")" "$(q "$2")"
}

camera_alive_cmd() {
  printf '%s' 'kill -0 "$(cat logs/camera_tx.pid)" 2>/dev/null || { tail -n 3 logs/camera_tx.log; exit 1; }'
}

# 8단계: 카메라(고르면). 실패해도 주행에는 영향이 없어 다음 Pode로 넘어간다
start_camera() {
  local pode=$1
  if [ "$(pode_val "$pode" CAMERA)" != 1 ]; then
    pode_state "$pode" camera skip
    return 0
  fi
  pode_state "$pode" camera run
  if [ "$pode" = "$KEEP_POD" ]; then
    camera_owner "$pode"
    case $? in
      0)
        POD_INFO[$pode.CAMERA_ON]=1
        pode_state "$pode" camera skip "이 세션의 송출이 돌고 있어 그대로 둠"
        return 0
        ;;
      2)
        pode_state "$pode" camera unknown "$UNKNOWN_MSG"
        return 0
        ;;
    esac
  fi
  step_ssh "$pode" camera "$(camera_start_cmd "${SESS[PC_IP]}" "$(pode_val "$pode" PORT)")" || return 0
  if [ "$RC" -ne 0 ]; then
    pode_state "$pode" camera fail "카메라 송출을 시작하지 못했습니다: $(last_line "$OUT")"
    return 0
  fi
  sleep "${PC_CAMERA_WAIT_S:-3}" 9>&-
  step_ssh "$pode" camera "$(camera_alive_cmd)" || return 0
  if [ "$RC" -ne 0 ]; then
    pode_state "$pode" camera fail "$(printf '%s\n' "$OUT" | paste -sd ' ' -)"
    return 0
  fi
  POD_INFO[$pode.CAMERA_ON]=1
  pode_state "$pode" camera ok
}

# start_one PODE: 1 ~ 8단계. 1 ~ 7단계에서 멈추면 1
start_one() {
  local pode=$1 step
  for step in check_ssh check_deploy check_overlap start_bag start_stack wait_ready check_status start_camera; do
    watch_due
    "$step" "$pode" || return 1
  done
}

# 지켜보기: 주행 스택이 없으면 1, 카메라 송출이 없으면 3. 정상이면 상태 파일을 그대로 둔다
watch_one() {
  local pode=$1 cmd rc msg
  cmd="pgrep -f '$STACK_PAT' > /dev/null || exit 1"
  [ -z "${POD_INFO[$pode.CAMERA_ON]:-}" ] ||
    cmd+=$'\n''kill -0 "$(cat logs/camera_tx.pid)" 2>/dev/null || exit 3'
  rssh "$pode" "$cmd" > /dev/null 2>&1
  rc=$?
  case $rc in
    0 | 1 | 3) unset "WATCH_MISS[$pode]" ;;
    *)
      WATCH_MISS[$pode]=$((${WATCH_MISS[$pode]:-0} + 1))
      [ "${WATCH_MISS[$pode]}" -ge "$UNKNOWN_LIMIT" ] || return 0
      ;;
  esac
  case $rc in
    0)
      [ -z "${WATCH_BAD[$pode]:-}" ] || pode_state "$pode" watch ok
      unset "WATCH_BAD[$pode]"
      return 0
      ;;
    1) msg='주행 프로그램이 내려감' ;;
    3) msg='카메라 송출이 내려감' ;;
    *) msg=$UNKNOWN_MSG ;;
  esac
  WATCH_BAD[$pode]=1
  if [ "$rc" -eq 1 ] || [ "$rc" -eq 3 ]; then
    pode_state "$pode" watch fail "$msg"
  else
    pode_state "$pode" watch unknown "$msg"
  fi
}

watch_round() {
  local pode
  for pode in "${READY_LIST[@]}"; do watch_one "$pode"; done
  WATCH_AT=$SECONDS
}

# 때가 됐으면 준비된 Pode를 지켜본다(다음 Pode를 기다리는 사이에도)
watch_due() {
  [ "${#READY_LIST[@]}" -gt 0 ] && [ $((SECONDS - WATCH_AT)) -ge "${PC_WATCH_S:-15}" ] || return 0
  # 부른 쪽의 OUT · RC를 건드리지 않는다
  local OUT RC
  watch_round
}

state_val() { sed -n "s/^$2=//p" "$SESSION_DIR/$1.state" 2> /dev/null | head -n 1; }

# start · restart · stop에 필요한 값
need_session_name() {
  [[ ${SESS[SESSION]:-} =~ ^[A-Za-z0-9_.-]+$ ]] || { echo "session.env: SESSION은 영문 · 숫자 · _.-" >&2; return 2; }
}

need_start_values() {
  local pode p key
  need_session_name || return 2
  [ -n "${SESS[SERVER]:-}" ] || { echo "session.env: SERVER가 비었음" >&2; return 2; }
  for pode in "${PODE_LIST[@]}"; do
    for key in X Y YAW; do
      [ -n "$(pode_val "$pode" "$key")" ] || { echo "session.env: ${pode^^}_$key가 비었음" >&2; return 2; }
    done
    if [ "$(pode_val "$pode" CAMERA)" = 1 ]; then
      p=$(pode_val "$pode" PORT)
      [ -n "${SESS[PC_IP]:-}" ] && [ -n "$p" ] ||
        { echo "session.env: 카메라를 켜면 PC_IP와 ${pode^^}_PORT가 있어야 함" >&2; return 2; }
    fi
  done
}

# 준비된 Pode를 지켜보는 목록에 더함
add_ready() {
  [ "${#READY_LIST[@]}" -gt 0 ] || WATCH_AT=$SECONDS
  READY_LIST+=("$1")
}

# connect_pods PODE…: 한 대씩 1 ~ 8단계. 멈추면 PHASE=failed로 남기고 1
connect_pods() {
  local pode
  for pode in "$@"; do
    session_state connecting "$pode"
    # 로봇이 주행 관제보다 늦게 뜨지 않게, 다음 Pode를 시작하기 전에 본다
    if [ "${#READY_LIST[@]}" -gt 0 ] && fleet_on; then
      pode_state "$pode" ssh fail "주행 관제가 켜져 있어 연결을 멈춤"
      session_state failed "$pode"
      return 1
    fi
    if ! start_one "$pode"; then
      session_state failed "$pode"
      return 1
    fi
    add_ready "$pode"
  done
}

# 준비된 Pode를 지켜봄(끝나지 않음)
watch_forever() {
  if [ "${PC_WATCH_ONCE:-}" = 1 ]; then
    watch_round
    return 0
  fi
  while :; do
    sleep "${PC_WATCH_S:-15}" 9>&-
    watch_round
  done
}

cmd_start() {
  local OUT RC PREV_LOG=
  need_start_values || return 2
  exec 9> "$SESSION_DIR/lock" || return 1
  flock -n 9 || { echo "다른 연결 · 정지가 진행 중" >&2; return 3; }
  printf '%s\n' "$$" > "$SESSION_DIR/runner.pid"
  connect_pods "${PODE_LIST[@]}" || return 1
  session_state ready ''
  watch_forever
}

# ---- stop · restart (설계 4-5, 4-6) ----

# 좀비가 아닌 살아 있는 프로세스
alive() { [[ $(ps -o stat= -p "$1" 2> /dev/null) == [^Z]* ]]; }

# runner.pid의 번호가 다른 프로그램에 다시 쓰였을 수 있다
is_runner() { [[ $(tr '\0' ' ' 2> /dev/null < "/proc/$1/cmdline") == *pode_connect.sh* ]]; }

# 뒤에서 도는 연결 스크립트를 끝냄(TERM, 10초 뒤 KILL). 0 · 1은 프로세스 그룹 · init이라 받지 않는다
end_runner() {
  local pid i
  pid=$(cat "$SESSION_DIR/runner.pid" 2> /dev/null)
  if [[ $pid =~ ^[1-9][0-9]*$ ]] && [ "$pid" != 1 ] && [ "$pid" != "$$" ] && alive "$pid" && is_runner "$pid"; then
    kill -TERM "$pid" 2> /dev/null
    for ((i = 0; i < 100; i++)); do
      alive "$pid" || break
      sleep 0.1
    done
    ! { alive "$pid" && is_runner "$pid"; } || kill -KILL "$pid" 2> /dev/null
  fi
  rm -f -- "$SESSION_DIR/runner.pid"
}

# 연결 스크립트를 끝내고 잠금을 잡음. 그래도 잠겨 있으면 3
take_over() {
  end_runner
  exec 9> "$SESSION_DIR/lock" || return 1
  flock -w 15 9 || { echo "다른 연결 · 정지가 진행 중" >&2; return 3; }
}

# 앞서 쓴 상태 값을 이어 씀
load_info() {
  local key
  for key in HOME BAG_PATH STARTED; do POD_INFO[$1.$key]=$(state_val "$1" "$key"); done
  # STEP만 남은 상태에서 이어 쓸 때도 띄운 적이 있음을 잃지 않게
  ! started_something "$1" || POD_INFO[$1.STARTED]=1
}

# 이 세션이 그 Pode에 띄우고 아직 내리지 않은 것이 있는가(정지가 실패 · 중단되어 STEP=stop으로 남은 것도)
started_something() {
  case $(state_val "$1" STEP) in
    bag | start | ready | status | camera | watch) return 0 ;;
    # 내렸거나 내릴 것이 없던 Pode에 다시 보내면 그 사이 남이 띄운 것을 내릴 수 있다
    stop) [[ ! $(state_val "$1" RESULT) =~ ^(ok|skip)$ ]] ;;
    *) [ "$(state_val "$1" STARTED)" = 1 ] ;;
  esac
}

# 마지막 단계가 1 ~ 3이면 그 Pode의 주행 스택은 이 세션 것이 아니다(띄우기 전이거나 다시 시작이 이미 내림)
stack_is_ours() { [[ ! $(state_val "$1" STEP) =~ ^(ssh|deploy|overlap)$ ]]; }

# 원격 본문: 카메라 PID와 그 명령줄
camera_probe() {
  printf '%s\n' 'p=$(cat logs/camera_tx.pid 2>/dev/null); echo "PID=$p"' \
    "[ -z \"\$p\" ] || tr '\\0' ' ' < \"/proc/\$p/cmdline\" 2>/dev/null; echo"
}

camera_kill_cmd() {
  printf 'kill %s 2>/dev/null; for i in 1 2 3 4 5 6 7 8 9 10; do kill -0 %s 2>/dev/null || exit 0; sleep 0.5; done; exit 1' "$1" "$1"
}

# 원격 본문: 녹화 중인 판 이름과 녹화기가 살아 있는지
bag_probe() {
  printf '%s\n' 'p=; n=; [ ! -f logs/bag.pid ] || read -r p n < logs/bag.pid; echo "BAG=$n"' \
    '[ -z "$p" ] || ! kill -0 "$p" 2>/dev/null || echo ALIVE'
}

# camera_owner PODE: 0 = 이 세션의 송출(CAM_PID), 1 = 아님 · 없음, 2 = 확인 못함. OUT · RC를 바꾼다
camera_owner() {
  local pid line
  CAM_PID=
  run_ssh "$1" "$(camera_probe)" || return 2
  pid=$(printf '%s\n' "$OUT" | sed -n 's/^PID=//p' | tail -n 1)
  [[ $pid =~ ^[1-9][0-9]*$ ]] || return 1
  line=" $(printf '%s\n' "$OUT" | grep -v '^PID=' | paste -sd ' ' -) "
  [[ $line == *gst-launch-1.0* && $line == *" host=${SESS[PC_IP]:-} "* && $line == *" port=$(pode_val "$1" PORT) "* ]] || return 1
  CAM_PID=$pid
}

# 원격 start.sh가 끝나기를 기다림(쉬는 중에 stop.sh를 부르면 그 뒤에 로봇이 뜬다). 안 끝나면 끝냄.
# 확인 못 하면 1
wait_start_gone() {
  local pode=$1 limit=${PC_START_WAIT_S:-60} began=$SECONDS
  while :; do
    poll_ssh "$pode" stop "pgrep -f '[s]tart.sh' > /dev/null" || return 1
    case $RC in
      0) ;;
      1) return 0 ;;
      *) return 1 ;;
    esac
    [ $((SECONDS - began)) -lt "$limit" ] || break
    sleep "${PC_POLL_S:-5}" 9>&-
  done
  run_ssh "$pode" "pkill -f '[s]tart.sh'; [ \$? -le 1 ]" && [ "$RC" -eq 0 ]
}

# stop.sh 뒤의 남은 것 정리(제조사 launch가 남기는 것)
CLEANUP_CMD="pkill -f '$EXTRA_PAT'; [ \$? -le 1 ] && sleep 2"

# stop_ssh PODE 이름 INNER: 답이 없으면 unknowns에 더하고 1 (bad · unknowns · OUT · RC는 stop_pode의 것)
stop_ssh() {
  run_ssh "$1" "$3" || { unknowns+=("$2 $UNKNOWN_MSG"); return 1; }
}

# stop_pode PODE: 4-5의 순서(카메라 → 주행 프로그램 → bag). 하나가 안 돼도 끝까지 하고, 남은 것 · 확인 못 한 것이 있으면 1
stop_pode() {
  local pode=$1 OUT RC line rc msg result=ok stack=1
  local -a bad=() unknowns=() notes=()
  load_info "$pode"
  if ! started_something "$pode"; then
    POD_INFO[$pode.BAG_SIZE]=$(state_val "$pode" BAG_SIZE)
    pode_state "$pode" stop skip "내릴 것 없음"
    return 0
  fi
  # 다시 시작이 1 ~ 3단계에서 멈췄으면 남겨 둔 bag · 송출만 끈다
  stack_is_ours "$pode" || stack=
  pode_state "$pode" stop run

  [ -z "$stack" ] || wait_start_gone "$pode" || unknowns+=("시작 중인 주행 프로그램 $UNKNOWN_MSG")

  if [ "$(pode_val "$pode" CAMERA)" = 1 ]; then
    camera_owner "$pode"
    case $? in
      0)
        if stop_ssh "$pode" "카메라 끄기" "$(camera_kill_cmd "$CAM_PID")" && [ "$RC" -ne 0 ]; then
          bad+=("카메라 송출이 꺼지지 않음")
        fi
        ;;
      1) notes+=("카메라 송출은 이 세션이 띄운 것이 아니라 끄지 않았습니다") ;;
      *) unknowns+=("카메라 $UNKNOWN_MSG") ;;
    esac
  fi

  # 주행 프로그램을 먼저 내리고 bag은 그 뒤에 닫는다(bag을 닫는 최대 20초 동안 주행이 살아 있지 않게)
  if [ -n "$stack" ]; then stop_stack "$pode"; fi

  if [ "$(pode_val "$pode" BAG)" = 1 ] && stop_ssh "$pode" "bag 확인" "$(bag_probe)"; then
    if [ "$(printf '%s\n' "$OUT" | sed -n 's/^BAG=//p')" != "${SESS[SESSION]}" ]; then
      notes+=("이 세션의 녹화가 아니라 끄지 않았습니다")
    elif stop_ssh "$pode" "bag 정지" './bag_record.sh stop'; then
      printf '%s\n' "$OUT"
      [ "$RC" -eq 0 ] || bad+=("bag 정지 실패: $(last_line "$OUT")")
    fi
  fi

  if [ "$(pode_val "$pode" BAG)" = 1 ] &&
    stop_ssh "$pode" "bag 크기" "du -sh bags/$(q "${SESS[SESSION]}") 2>/dev/null | cut -f1"; then
    POD_INFO[$pode.BAG_SIZE]=$(last_line "$OUT")
  fi

  [ "${#unknowns[@]}" -eq 0 ] || result=unknown
  [ "${#bad[@]}" -eq 0 ] || result=fail
  msg=$(printf '%s; ' "${bad[@]}" "${unknowns[@]}" "${notes[@]}")
  msg=${msg%; }
  [ "$result" != ok ] || unset "POD_INFO[$pode.STARTED]"
  pode_state "$pode" stop "$result" "$msg"
  [ "$result" = ok ]
}

# check_left PODE: 주행 스택이 남았는지. 0 = 없음, 1 = 남음 · 확인 못함, 2 = 답 없음. 설명은 LEFT_MSG
check_left() {
  local line rc
  LEFT_MSG=
  line=$(exec 9>&-; find_running "$1" "$LEFT_PAT")
  rc=$?
  if [ "$rc" -eq 124 ] || [ "$rc" -eq 255 ]; then
    LEFT_MSG="남은 것 $UNKNOWN_MSG"
    return 2
  elif [ "$rc" -ne 0 ]; then
    LEFT_MSG="남은 것을 확인 못함: $line"
    return 1
  elif [ -n "$line" ]; then
    LEFT_MSG="남은 프로세스 ${line:0:80}"
    return 1
  fi
}

# stop_pode의 주행 스택 부분: stop.sh → 대기 → 정리 → 남은 것 확인
stop_stack() {
  local pode=$1
  if stop_ssh "$pode" "주행 프로그램 내리기" './stop.sh'; then
    printf '%s\n' "$OUT"
    [ "$RC" -eq 0 ] || bad+=("주행 프로그램 내리기 실패: $(last_line "$OUT")")
  fi
  sleep "${PC_STOP_WAIT_S:-25}" 9>&-
  if stop_ssh "$pode" "남은 것 정리" "$CLEANUP_CMD" && [ "$RC" -ne 0 ]; then
    bad+=("남은 것 정리 실패: $(last_line "$OUT")")
  fi

  check_left "$pode"
  case $? in
    1) bad+=("$LEFT_MSG") ;;
    2) unknowns+=("$LEFT_MSG") ;;
  esac
}

cmd_stop() {
  local pode pid failed=
  local -a pids=()
  need_session_name || return 2
  take_over || return $?
  session_state stopping ''
  for pode in "${PODE_LIST[@]}"; do
    # 1단계를 시작한 Pode만 본다(띄운 것이 없으면 명령 없이 skip)
    [ -n "$(state_val "$pode" STEP)" ] || continue
    stop_pode "$pode" &
    pids+=($!)
  done
  for pid in "${pids[@]}"; do wait "$pid" || failed=1; done
  if [ -n "$failed" ]; then
    # WAITING을 비워 두어, 정지 뒤의 다시 시작이 다른 Pode를 이어 띄우지 않게
    session_state failed ''
    return 1
  fi
  session_state stopped ''
}

# 다시 시작의 앞부분: stop.sh → 대기 → 정리 → 남은 것 확인. bag · 카메라는 건드리지 않는다.
# 이 세션이 띄운 주행 스택이 없으면 명령 없이 1단계로. 있는데 내린 것을 확인 못 하면 STEP=stop으로 남긴다
# (1 ~ 3단계로 넘어가면 정지가 그 스택을 남의 것으로 보고 다시 내리지 않는다)
restart_down() {
  local pode=$1
  load_info "$pode"
  started_something "$pode" && stack_is_ours "$pode" || return 0
  pode_state "$pode" stop run
  if ! wait_start_gone "$pode"; then
    pode_state "$pode" stop unknown "시작 중인 주행 프로그램 $UNKNOWN_MSG"
    return 1
  fi
  run_ssh "$pode" './stop.sh'
  printf '%s\n' "$OUT"
  case $RC in
    0 | 127) ;; # 127: stop.sh가 없음. 아래의 남은 것 확인이 판단한다
    124 | 255)
      pode_state "$pode" stop unknown "주행 프로그램 내리기 $UNKNOWN_MSG"
      return 1
      ;;
    *)
      pode_state "$pode" stop fail "주행 프로그램 내리기 실패: $(last_line "$OUT")"
      return 1
      ;;
  esac
  sleep "${PC_STOP_WAIT_S:-25}" 9>&-
  step_ssh "$pode" stop "$CLEANUP_CMD" || return 1
  if [ "$RC" -ne 0 ]; then
    pode_state "$pode" stop fail "남은 것 정리 실패: $(last_line "$OUT")"
    return 1
  fi
  check_left "$pode"
  case $? in
    1) pode_state "$pode" stop fail "$LEFT_MSG" ;;
    2) pode_state "$pode" stop unknown "$LEFT_MSG" ;;
    *) return 0 ;;
  esac
  return 1
}

cmd_restart() {
  local pode=$1 p step phase waiting ok i OUT RC PREV_LOG=
  local -a rest=() todo=()
  [[ " ${PODE_LIST[*]} " == *" $pode "* ]] || { echo "세션에 없는 Pode: $pode" >&2; return 2; }
  need_start_values || return 2
  take_over || return $?
  printf '%s\n' "$$" > "$SESSION_DIR/runner.pid"
  phase=$(state_val session PHASE)
  waiting=$(state_val session WAITING)

  # 준비되어 있던 다른 Pode는 이어서 지켜본다
  for ((i = 0; i < ${#PODE_LIST[@]}; i++)); do
    p=${PODE_LIST[i]}
    [ "$p" != "$pode" ] || { rest=("${PODE_LIST[@]:i+1}"); continue; }
    step=$(state_val "$p" STEP)
    [ "$step" = camera ] || [ "$step" = watch ] || continue
    load_info "$p"
    POD_INFO[$p.ROBOT_STATE]=$(state_val "$p" ROBOT_STATE)
    if [ "$(pode_val "$p" CAMERA)" = 1 ] && [ "$step $(state_val "$p" RESULT)" != "camera fail" ]; then
      POD_INFO[$p.CAMERA_ON]=1
    fi
    add_ready "$p"
  done

  # 다른 Pode를 띄우던 중에 끊었으면 그 Pode에 [다시 시작]을 누를 수 있게 남긴다
  if [ "$phase" = connecting ] && [ -n "$waiting" ] && [ "$waiting" != "$pode" ]; then
    load_info "$waiting"
    step=$(state_val "$waiting" STEP)
    pode_state "$waiting" "${step:-ssh}" fail "다른 Pode를 다시 시작하느라 연결을 멈췄습니다. 다시 시작하세요"
    phase=failed
  fi

  session_state connecting "$pode"
  ok=
  KEEP_POD=$pode
  restart_down "$pode" && start_one "$pode" && ok=1
  KEEP_POD=
  if [ -z "$ok" ]; then
    # 멈춰 있던 다른 Pode가 있으면 그 자리를 남긴다
    [ "$phase" = failed ] && [ -n "$waiting" ] || waiting=$pode
    session_state failed "$waiting"
    return 1
  fi
  add_ready "$pode"

  if { [ "$phase" = failed ] || [ "$phase" = connecting ]; } && [ "$waiting" = "$pode" ]; then
    # 멈춰 있던 자리의 다음 Pode부터. 이미 준비되어 지켜보는 Pode는 다시 띄우지 않는다
    todo=()
    for p in "${rest[@]}"; do [[ " ${READY_LIST[*]} " == *" $p "* ]] || todo+=("$p"); done
    connect_pods "${todo[@]}" || return 1
    session_state ready ''
  elif [ "${#READY_LIST[@]}" -eq "${#PODE_LIST[@]}" ]; then
    session_state ready ''
  elif [ "$phase" = failed ]; then
    session_state failed "$waiting"
  else
    session_state failed ''
  fi
  watch_forever
}

main() {
  set -u
  case "${1:-} $#" in
    'check 2' | 'start 2' | 'stop 2' | 'restart 3') ;;
    *) usage; return 2 ;;
  esac
  load_session "$2" || return 2
  "cmd_$1" "${@:3}"
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  main "$@"
  exit $?
fi
