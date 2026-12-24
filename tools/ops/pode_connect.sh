#!/usr/bin/env bash
# 관제 PC에서 실물 Pode에 SSH로 붙어 로봇에 깔린 <HOME>/nav2fleet_real/ 스크립트를 부른다.
#   pode_connect.sh check <세션 폴더>   띄우지 않고 확인만(SSH · 배포판 · 겹침)
# 종료 0 = 모든 Pode 통과, 1 = 실패, 2 = 쓰는 법 · 입력 오류.
# 입력은 <세션 폴더>/session.env, 진행은 session.state · <podeN>.state에 쓴다.
# 설계: docs/superpowers/specs/2026-12-24-pode-connect-design.md 4장
# 시험: bash tools/ops/test/test_pode_connect.sh

# load_session이 채운다
declare -gA SESS=()
declare -ga PODE_LIST=()
SESSION_DIR=
# 상태 파일에 같이 쓰는 값(키는 "podeN.HOME" 꼴)
declare -gA POD_INFO=()

usage() {
  echo "usage: pode_connect.sh check <세션 폴더>" >&2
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
  for pode in "${PODE_LIST[@]}"; do
    [[ $pode =~ ^pode[123]$ ]] || { echo "session.env: PODES에 모르는 이름 $pode" >&2; return 2; }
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

# SSH에 넘길 문자열 하나. 로그인 셸이 뜬 뒤에 HOME을 바꾼다(.bashrc는 원래 HOME에서 읽어야 한다)
remote_cmd() {
  local inner='' q="'" esc="'\\''"
  [ -z "$1" ] || inner="export HOME=$(printf '%q' "$1"); "
  inner+="cd \"\$HOME/nav2fleet_real\" && {"$'\n'"$2"$'\n'"}"
  printf 'bash -lc %s%s%s' "$q" "${inner//$q/$esc}" "$q"
}

# ssh_pode PODE 문자열: 그대로 보냄
ssh_pode() {
  ssh -o BatchMode=yes -o ConnectTimeout=5 "$(pode_val "$1" HOST)" "$2" < /dev/null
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

# pode_state PODE STEP RESULT [MSG]
pode_state() {
  write_state "$SESSION_DIR/$1.state" "STEP=$2" "RESULT=$3" "AT=$(date +%s)" "MSG=${4:-}" \
    "HOME=${POD_INFO[$1.HOME]:-}" "BAG_PATH=${POD_INFO[$1.BAG_PATH]:-}" \
    "BAG_SIZE=${POD_INFO[$1.BAG_SIZE]:-}" "ROBOT_STATE=${POD_INFO[$1.ROBOT_STATE]:-}"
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
  pode_state "$pode" ssh run
  if ! ssh_pode "$pode" true > /dev/null 2>&1; then
    pode_state "$pode" ssh fail \
      "비밀번호 없는 SSH가 안 됩니다. 관제 PC에서 \`ssh-copy-id $(pode_val "$pode" HOST)\`를 한 번 하세요"
    return 1
  fi
  pode_state "$pode" ssh ok
}

# 2단계: 배포판 파일
check_deploy() {
  local pode=$1 out rc missing msg
  pode_state "$pode" deploy run
  out=$(rssh "$pode" "$(deploy_probe "$(pode_val "$pode" CAMERA)")" 2>&1)
  rc=$?
  POD_INFO[$pode.HOME]=$(printf '%s\n' "$out" | sed -n 's/^HOME=//p' | tail -n 1)
  if [ "$rc" -ne 0 ]; then
    missing=$(printf '%s\n' "$out" | sed -n 's/^없음 //p' | paste -sd ' ' -)
    if [ -n "$missing" ]; then
      msg="배포판에 없는 것: $missing"
    elif [[ $out == *cd:*nav2fleet_real* ]]; then
      msg="배포판에 없는 것: nav2fleet_real 폴더"
    else
      msg="배포판을 확인 못함: $(last_line "$out")"
    fi
    pode_state "$pode" deploy fail "$msg"
    return 1
  fi
  pode_state "$pode" deploy ok
}

# find_running PODE 패턴: 맞는 프로세스의 첫 줄을 찍음(없으면 빈 출력), 확인 못 하면 1.
# 패턴의 [x]는 pgrep이 이 명령 자신을 찾지 않게 한다
find_running() {
  local out
  out=$(rssh "$1" "pgrep -af '$2'; [ \$? -le 1 ]" 2>&1) || { last_line "$out"; return 1; }
  printf '%s\n' "$out" | grep -E '^[0-9]+ ' | head -n 1
}

# 3단계: 이미 도는 것이 없는지(끄지 않고 멈춤)
check_overlap() {
  local pode=$1 line
  pode_state "$pode" overlap run
  if ! line=$(find_running "$pode" '[p]ode_fsm|[c]ontroller_server'); then
    pode_state "$pode" overlap fail "주행 스택 겹침을 확인 못함: $line"
    return 1
  fi
  if [ -n "$line" ]; then
    pode_state "$pode" overlap fail "이미 떠 있습니다: ${line:0:160}"
    return 1
  fi
  if [ "$(pode_val "$pode" CAMERA)" = 1 ]; then
    if ! line=$(find_running "$pode" '[c]amera_tx|[c]am_tx|[g]st-launch'); then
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

main() {
  set -u
  [ $# -eq 2 ] && [ "$1" = check ] || { usage; return 2; }
  load_session "$2" || return 2
  cmd_check
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  main "$@"
  exit $?
fi
