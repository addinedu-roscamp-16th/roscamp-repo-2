#!/usr/bin/env bash
# tools/ops/pode_connect.sh의 셸 시험 (로봇 · ssh 접속 없이 돎, bats 쓰지 않음).
#   bash tools/ops/test/test_pode_connect.sh
# 마지막 줄 "통과 N · 실패 M". M > 0이면 종료 1.
#
# 시험 틀은 docker/fleet/test_fleet_docker.sh와 같은 꼴이다.
#   ssh   가짜. 받은 인자를 $T/ssh.log에 "ARGS: …" 한 줄로 덧붙이고(줄바꿈은 빈칸), $T/ssh.rules
#         (줄마다 "grep -E 패턴<TAB>종료 코드<TAB>표준 출력")의 첫 맞는 줄로 답함. 없으면 0과 빈 출력.
#         원격 문자열은 bash -n으로 문법을 보고(bash -lc 안쪽까지) 틀리면 $T/syntax.fail에 남김.
#         종료 코드 칸이 sleep이면 답하지 않고 5초 잠(제한 시간 시험). "124x2"는 처음 두 번만 맞고 그 뒤는 다음 줄.
#   docker · pgrep  가짜(주행 관제 켜짐 확인). $T/fleet.docker가 있으면 docker가 true,
#         $T/fleet.pgrep이 있으면 pgrep이 찾음. 없으면 꺼짐.
# 결과 돕기: t_eq · t_has · t_lacks · t_rc · t_case
# shellcheck disable=SC2016

set -u

T=$(mktemp -d)
trap 'rm -rf -- "$T"' EXIT
SCRIPT=$(dirname "$(readlink -f "$0")")/../pode_connect.sh

mkdir -p "$T/bin" "$T/home"
export HOME="$T/home"
export PATH="$T/bin:$PATH"
export T SCRIPT
: > "$T/results"

t_pass() { echo "PASS $CASE: $1" >> "$T/results"; }
t_fail() { echo "FAIL $CASE: $1" >> "$T/results"; echo "FAIL $CASE: $1"; }
t_case() { CASE=$1; reset; }
t_eq() { if [ "$1" = "$2" ]; then t_pass "$3"; else t_fail "$3 (기대 [$1], 실제 [$2])"; fi; }
t_has() { case $2 in *"$1"*) t_pass "$3" ;; *) t_fail "$3 (없음 [$1] ← [$2])" ;; esac; }
t_lacks() { case $2 in *"$1"*) t_fail "$3 (있으면 안 됨 [$1])" ;; *) t_pass "$3" ;; esac; }
t_rc() { t_eq "$1" "$RC" "$2"; }

make_fakes() {
  cat > "$T/bin/ssh" <<'FAKE'
#!/bin/bash
all="$*"
printf 'ARGS: %s\n' "${all//$'\n'/ }" >> "$T/ssh.log"
remote=${!#}
bash -n -c "$remote" 2>/dev/null || printf '%s\n' "$remote" >> "$T/syntax.fail"
case $remote in
  "bash -lc "*)
    eval "set -- $remote"
    bash -n -c "$3" 2>/dev/null || printf '%s\n' "$3" >> "$T/syntax.fail" ;;
esac
n=0
while IFS=$'\t' read -r pat rc out; do
  n=$((n + 1))
  if printf '%s\n' "${all//$'\n'/ }" | grep -qE -- "$pat"; then
    if [[ $rc == *x* ]]; then
      hit=$(($(cat "$T/hit.$n" 2>/dev/null || echo 0) + 1))
      echo "$hit" > "$T/hit.$n"
      [ "$hit" -le "${rc#*x}" ] || continue
      rc=${rc%x*}
    fi
    [ "$rc" != sleep ] || exec sleep 5
    [ -z "$out" ] || printf '%b\n' "$out"
    exit "$rc"
  fi
done < "$T/ssh.rules"
exit 0
FAKE
  cat > "$T/bin/docker" <<'FAKE'
#!/bin/bash
printf '%s\n' "$*" >> "$T/docker.log"
[ -f "$T/fleet.docker" ] && echo true || echo false
FAKE
  cat > "$T/bin/pgrep" <<'FAKE'
#!/bin/bash
[ -f "$T/fleet.pgrep" ] && echo 777 && exit 0
exit 1
FAKE
  chmod +x "$T/bin/ssh" "$T/bin/docker" "$T/bin/pgrep"
  : > "$T/syntax.fail"
}

reset() {
  : > "$T/ssh.log"
  : > "$T/ssh.rules"
  rm -f "$T/fleet.docker" "$T/fleet.pgrep" "$T/docker.log" "$T"/hit.*
  S="$T/s/$CASE"
  rm -rf -- "$S"
  mkdir -p "$S"
}

rule() { printf '%s\t%s\t%s\n' "$1" "$2" "${3:-}" >> "$T/ssh.rules"; }

# session N [카메라]: Pode N대의 session.env를 씀
session() {
  local n=$1 cam=${2:-1} i pods=
  {
    echo "SESSION=s20261224-120000_test"
    echo "SERVER=192.168.2.252:11811"
    echo "PC_IP=192.168.2.20"
    for ((i = 1; i <= n; i++)); do
      pods+=${pods:+,}pode$i
      echo "PODE${i}_HOST=pinky@10.0.0.$i"
      echo "PODE${i}_HOME="
      echo "PODE${i}_X=0.38"
      echo "PODE${i}_Y=0.10"
      echo "PODE${i}_YAW=1.5708"
      echo "PODE${i}_BAG=1"
      echo "PODE${i}_CAMERA=$cam"
      echo "PODE${i}_PORT=400$((i - 1))"
    done
    echo "PODES=$pods"
  } > "$S/session.env"
}

run_check() { OUT=$(bash "$SCRIPT" check "$S" 2>&1); RC=$?; }
state() { grep "^$2=" "$S/$1.state" 2>/dev/null | head -1 | cut -d= -f2-; }
sshlog() { cat "$T/ssh.log"; }

# ----------------------------------------------------------------------
t_session_env_rejects_unknown_key() {
  t_case t_session_env_rejects_unknown_key
  session 1; echo "FOO=1" >> "$S/session.env"
  run_check
  t_rc 2 "종료 2"
  t_eq "" "$(sshlog)" "ssh를 부르지 않음"
  session 1; echo "아무말" >> "$S/session.env"
  run_check
  t_rc 2 "= 없는 줄도 종료 2"
  rm -f "$S/session.env"
  run_check
  t_rc 2 "session.env가 없으면 종료 2"
}

t_session_env_rejects_shell_chars() {
  t_case t_session_env_rejects_shell_chars
  local bad
  for bad in 'PODE1_HOME=/home/a;rm -rf /' 'PODE1_HOME=$(id)' 'PODE1_HOST=pinky@1.2.3.4 x' \
      "PODE1_HOME=/home/a'b" 'PODE1_HOME=/home/a=' 'PODE1_HOST=-F/tmp/x' 'PODE1_HOME=ifp' 'PODES=pode9' 'PODES='; do
    reset; session 1; printf '%s\n' "$bad" >> "$S/session.env"
    run_check
    t_rc 2 "$bad → 종료 2"
    t_eq "" "$(sshlog)" "$bad → ssh 없음"
  done
}

t_session_env_host_home_shape() {
  t_case t_session_env_host_home_shape
  local bad good
  for bad in 'PODE1_HOST=localhost' 'PODE1_HOST=pinky@host' 'PODE1_HOST=root@evil.example.com' \
      'PODE1_HOME=/' 'PODE1_HOME=/a:b' 'PODE1_HOME=/a:b,c@d'; do
    reset; session 1; printf '%s\n' "$bad" >> "$S/session.env"
    run_check
    t_rc 2 "$bad → 종료 2"
    t_eq "" "$(sshlog)" "$bad → ssh 없음"
  done
  for good in 'PODE1_HOME=/home/pinky/ifp_it1218' 'PODE1_HOME='; do
    reset; session 1; printf '%s\n' "$good" >> "$S/session.env"
    OUT=$(bash -c 'source "$SCRIPT" && load_session "$1"' _ "$S" 2>&1); RC=$?
    t_rc 0 "$good → load_session 0"
  done
}

t_usage() {
  t_case t_usage
  OUT=$(bash "$SCRIPT" 2>&1); RC=$?
  t_rc 2 "인자 없으면 종료 2"
  OUT=$(bash "$SCRIPT" nope "$S" 2>&1); RC=$?
  t_rc 2 "모르는 명령은 종료 2"
}

t_remote_cmd_home_after_login() {
  t_case t_remote_cmd_home_after_login
  OUT=$(bash -c 'source "$SCRIPT" && remote_cmd /home/pinky/ifp_it1218 true'); RC=$?
  t_rc 0 "종료 0"
  t_eq "bash -lc " "${OUT:0:9}" "bash -lc로 시작"
  t_has 'export HOME=/home/pinky/ifp_it1218' "${OUT%%cd \"\$HOME/nav2fleet_real\"*}" "HOME이 cd보다 앞"
  t_has 'cd "$HOME/nav2fleet_real" &&' "$OUT" "cd가 있음"
  # 원격 셸이 읽었을 때 따옴표가 든 명령도 그대로인지
  mkdir -p "$T/robot/nav2fleet_real"
  OUT=$(bash -c 'source "$SCRIPT" && remote_cmd "$T/robot" "echo '\''a  b'\''; pwd"')
  OUT=$(bash -c "$OUT" 2>&1)
  t_eq "a  b"$'\n'"$T/robot/nav2fleet_real" "$OUT" "원격에서 그대로 실행됨"
}

t_remote_cmd_empty_home() {
  t_case t_remote_cmd_empty_home
  OUT=$(bash -c 'source "$SCRIPT" && remote_cmd "" true')
  t_eq "bash -lc " "${OUT:0:9}" "bash -lc로 시작"
  t_lacks 'export HOME' "$OUT" "export HOME 없음"
}

t_write_state() {
  t_case t_write_state
  local long
  long=$(printf '가%.0s' {1..200})
  LC_ALL=C bash -c 'source "$SCRIPT" && write_state "$1" STEP=ssh "MSG=$2"' _ "$S/x.state" "첫 줄"$'\n'"$long"
  t_eq 2 "$(wc -l < "$S/x.state")" "값에 줄바꿈 없음"
  t_eq 160 "$(state x MSG | tr -d '\n' | LC_ALL=C.UTF-8 wc -m)" "MSG 160자"
  t_eq x.state "$(ls "$S")" "임시 파일이 남지 않음"
}

t_check_ssh_fail_message() {
  t_case t_check_ssh_fail_message
  session 1; rule 'true$' 255
  run_check
  t_rc 1 "종료 1"
  t_eq ssh "$(state pode1 STEP)" "STEP=ssh"
  t_eq fail "$(state pode1 RESULT)" "RESULT=fail"
  t_has 'ssh-copy-id pinky@10.0.0.1' "$(state pode1 MSG)" "ssh-copy-id 안내"
  t_has 'ARGS: -o BatchMode=yes -o ConnectTimeout=5 pinky@10.0.0.1 true' "$(sshlog)" "ssh 옵션"
  t_eq 1 "$(wc -l < "$T/ssh.log")" "뒤 단계를 부르지 않음"
  t_eq failed "$(state session PHASE)" "PHASE=failed"
  t_eq pode1 "$(state session WAITING)" "WAITING=pode1"
}

t_check_missing_deploy() {
  t_case t_check_missing_deploy
  session 1
  rule 'local_setup' 1 'HOME=/home/pinky\n없음 nav2fleet_ws/install/local_setup.bash'
  run_check
  t_rc 1 "종료 1"
  t_eq deploy "$(state pode1 STEP)" "STEP=deploy"
  t_eq fail "$(state pode1 RESULT)" "RESULT=fail"
  t_has 'nav2fleet_ws/install/local_setup.bash' "$(state pode1 MSG)" "없는 파일 이름"
  t_eq /home/pinky "$(state pode1 HOME)" "풀린 HOME"
  t_lacks 'pgrep' "$(sshlog)" "겹침을 묻지 않음"
}

t_check_missing_deploy_folder() {
  t_case t_check_missing_deploy_folder
  session 1
  rule 'local_setup' 1 'bash: line 1: cd: /home/pinky/nav2fleet_real: No such file or directory'
  run_check
  t_eq fail "$(state pode1 RESULT)" "RESULT=fail"
  t_has 'nav2fleet_real 폴더' "$(state pode1 MSG)" "폴더가 없다고 알림"
}

# 가짜 ssh는 원격 명령을 실행하지 않으므로, 배포판 확인 명령은 가짜 로봇 HOME에서 직접 돌려 본다
t_deploy_probe_runs() {
  t_case t_deploy_probe_runs
  local r="$T/robot2" f
  rm -rf -- "$r"
  mkdir -p "$r/nav2fleet_real" "$r/nav2fleet_ws/install" "$r/pinky_pro/install"
  for f in start.sh stop.sh bag_record.sh env.sh; do : > "$r/nav2fleet_real/$f"; done
  : > "$r/nav2fleet_ws/install/local_setup.bash"
  : > "$r/pinky_pro/install/local_setup.bash"
  OUT=$(bash -c 'source "$SCRIPT" && bash -c "$(remote_cmd "$1" "$(deploy_probe 0)")"' _ "$r" 2>&1); RC=$?
  t_rc 0 "다 있으면 종료 0"
  t_has "HOME=$r" "$OUT" "HOME을 찍음"
  t_lacks '없음' "$OUT" "없는 것 없음"
  OUT=$(bash -c 'source "$SCRIPT" && bash -c "$(remote_cmd "$1" "$(deploy_probe 1)")"' _ "$r" 2>&1); RC=$?
  t_rc 1 "카메라를 켜면 camera_tx.sh가 필요"
  t_has '없음 nav2fleet_real/camera_tx.sh' "$OUT" "이름을 찍음"
}

t_check_overlap_running() {
  t_case t_check_overlap_running
  session 1
  rule 'ode_fsm' 0 '4321 /home/pinky/nav2fleet_ws/install/pode_fsm/lib/pode_fsm/pode_fsm'
  run_check
  t_rc 1 "종료 1"
  t_eq overlap "$(state pode1 STEP)" "STEP=overlap"
  t_eq fail "$(state pode1 RESULT)" "RESULT=fail"
  t_has '이미 떠 있습니다: 4321' "$(state pode1 MSG)" "프로세스를 보임"
  t_lacks './start.sh pode1' "$(sshlog)" "시작 명령을 보내지 않음"
}

t_check_overlap_camera() {
  t_case t_check_overlap_camera
  session 1
  rule 'amera_tx\|' 0 '99 gst-launch-1.0 libcamerasrc'
  run_check
  t_rc 1 "종료 1"
  t_has '카메라 송출이 이미 돌고 있습니다: 99' "$(state pode1 MSG)" "카메라 겹침"
}

t_check_overlap_unreadable() {
  t_case t_check_overlap_unreadable
  session 1; rule 'ode_fsm' 255
  run_check
  t_rc 1 "종료 1"
  t_eq fail "$(state pode1 RESULT)" "확인 못 하면 통과가 아님"
}

t_check_camera_busy_only_when_camera_on() {
  t_case t_check_camera_busy_only_when_camera_on
  session 1 0
  run_check
  t_rc 0 "종료 0"
  t_lacks '[c]amera_tx' "$(sshlog)" "카메라 겹침을 묻지 않음"
  t_lacks 'camera_tx.sh' "$(sshlog)" "camera_tx.sh를 요구하지 않음"
  reset; session 1 1
  run_check
  t_has '[c]amera_tx|[c]am_tx|[g]st-launch' "$(sshlog)" "켜면 물음"
  t_has 'camera_tx.sh' "$(sshlog)" "켜면 camera_tx.sh를 봄"
}

t_check_all_ok() {
  t_case t_check_all_ok
  session 3
  run_check
  t_rc 0 "종료 0"
  local p
  for p in pode1 pode2 pode3; do
    t_eq overlap "$(state "$p" STEP)" "$p STEP=overlap"
    t_eq ok "$(state "$p" RESULT)" "$p RESULT=ok"
  done
  t_eq checking "$(state session PHASE)" "PHASE=checking"
  t_eq "WAITING=" "$(grep '^WAITING=' "$S/session.state")" "빈 WAITING"
  t_lacks './start.sh pode' "$(sshlog)" "check는 시작 명령을 보내지 않음"
  t_lacks './bag_record.sh start' "$(sshlog)" "check는 bag을 켜지 않음"
}

t_check_continues_after_fail() {
  t_case t_check_continues_after_fail
  session 2; rule '10\.0\.0\.1 true$' 255
  run_check
  t_rc 1 "종료 1"
  t_eq ok "$(state pode2 RESULT)" "다음 Pode도 확인함"
  t_eq pode1 "$(state session WAITING)" "WAITING은 실패한 Pode"
}

# ----------------------------------------------------------------------
# start. 시험은 지켜보기를 한 번만 돌고(PC_WATCH_ONCE=1) 기다리는 시간을 줄인다. 바깥 timeout은 멈춤 방지
run_start() {
  OUT=$(env PC_POLL_S="${PC_POLL_S:-0}" PC_CAMERA_WAIT_S=0 PC_WATCH_ONCE=1 PC_WATCH_S="${PC_WATCH_S:-15}" \
    PC_READY_TIMEOUT="${PC_READY_TIMEOUT:-5}" PC_LOCALIZE_S="${PC_LOCALIZE_S:-5}" \
    PC_SSH_TIMEOUT="${PC_SSH_TIMEOUT:-10}" timeout 60 bash "$SCRIPT" start "$S" 2>&1); RC=$?
}
# 모든 단계가 잘 되는 로봇의 답. 시험마다 다른 답은 이보다 먼저 rule로 넣는다
happy() {
  rule 'start pose trusted' 0 'LOG=logs/launch_b.log\nNAV2\nPOSE\nTAIL=ok'
  rule 'ls -t logs/launch_' 0 'logs/launch_a.log'
  rule 'estop_required' 0 'STATE=ESTOP\nBoolean value is: True'
  rule 'local_setup' 0 'HOME=/home/pinky'
}
# 첫 번째로 맞는 ssh.log 줄 번호
lineno() { grep -nE -- "$1" "$T/ssh.log" | head -n 1 | cut -d: -f1; }

t_start_all_ok() {
  t_case t_start_all_ok
  session 3; happy
  run_start
  t_rc 0 "종료 0"
  t_eq ready "$(state session PHASE)" "PHASE=ready"
  t_eq "WAITING=" "$(grep '^WAITING=' "$S/session.state")" "빈 WAITING"
  t_eq camera "$(state pode3 STEP)" "STEP=camera"
  t_eq ok "$(state pode3 RESULT)" "RESULT=ok"
  t_eq ESTOP "$(state pode3 ROBOT_STATE)" "ROBOT_STATE"
  t_eq /home/pinky/nav2fleet_real/bags/s20261224-120000_test "$(state pode1 BAG_PATH)" "BAG_PATH"
  t_eq 1 "$(grep -cE '^[0-9]+$' "$S/runner.pid")" "runner.pid"
}

t_start_output_logged() {
  t_case t_start_output_logged
  session 1; rule '\./start\.sh pode' 0 'started (speed 0.12 m/s)'; happy
  run_start
  t_has 'started (speed 0.12 m/s)' "$OUT" "start.sh 출력이 표준 출력(run.log)에 남음"
}

t_start_env_values() {
  t_case t_start_env_values
  session 3; happy
  run_start
  t_has 'DISCOVERY_SERVER=192.168.2.252:11811 CLEANER=0 MPPI=0 DOCK_STUB=1 ESTOP_REQUIRED=1 PEER_ROBOTS=pode1,pode2,pode3 ./start.sh pode1 0.38 0.10 1.5708' "$(sshlog)" "start.sh 명령"
}

t_start_single_pode_no_peer() {
  t_case t_start_single_pode_no_peer
  session 1; happy
  run_start
  t_rc 0 "종료 0"
  t_has 'ESTOP_REQUIRED=1 ./start.sh pode1 0.38' "$(sshlog)" "start.sh 명령"
  t_lacks 'PEER_ROBOTS' "$(sshlog)" "PEER_ROBOTS 없음"
}

t_bag_before_start() {
  t_case t_bag_before_start
  session 1; happy
  run_start
  t_has 'DISCOVERY_SERVER=192.168.2.252:11811 SUPER=1 ./bag_record.sh start pode1 s20261224-120000_test' "$(sshlog)" "bag 명령"
  local b s
  b=$(lineno 'bag_record\.sh start'); s=$(lineno '\./start\.sh pode1')
  t_eq 1 "$(( ${b:-999} < ${s:-0} ))" "bag이 start.sh보다 앞"
  reset; session 1; happy; sed -i 's/_BAG=1/_BAG=0/' "$S/session.env"
  run_start
  t_rc 0 "끄면 종료 0"
  t_lacks 'bag_record.sh start' "$(sshlog)" "끄면 bag 없음"
  t_has 'pode1 STEP=bag RESULT=skip' "$OUT" "bag은 skip으로 남김"
}

t_bag_fail_stops() {
  t_case t_bag_fail_stops
  session 1; rule 'bag_record\.sh start' 1 'recorder did not start\nbags full'; happy
  run_start
  t_rc 1 "종료 1"
  t_eq bag "$(state pode1 STEP)" "STEP=bag"
  t_has 'bags full' "$(state pode1 MSG)" "출력 끝 줄"
  t_lacks './start.sh pode1' "$(sshlog)" "start.sh를 부르지 않음"
}

t_start_sh_fail_stops() {
  t_case t_start_sh_fail_stops
  session 2; rule '\./start\.sh pode' 1 'already running (group 5); run stop.sh first'; happy
  run_start
  t_rc 1 "종료 1"
  t_eq start "$(state pode1 STEP)" "STEP=start"
  t_eq fail "$(state pode1 RESULT)" "RESULT=fail"
  t_has 'already running' "$(state pode1 MSG)" "출력 끝 줄"
  t_eq failed "$(state session PHASE)" "PHASE=failed"
  t_lacks '10.0.0.2' "$(sshlog)" "다음 Pode로 가지 않음"
}

t_ready_waits_new_log() {
  t_case t_ready_waits_new_log
  session 1; happy
  run_start
  t_eq ready "$(state session PHASE)" "새 로그의 두 줄이면 준비됨"
  t_has 'STEP=ready RESULT=ok' "$OUT" "STEP=ready ok"
  reset; session 1
  rule 'start pose trusted' 0 'LOG=logs/launch_a.log\nNAV2\nPOSE'; happy
  PC_READY_TIMEOUT=0 run_start
  t_eq ready "$(state pode1 STEP)" "옛 로그는 STEP=ready에 머묾"
  t_eq fail "$(state pode1 RESULT)" "옛 로그의 두 줄은 READY가 아님"
  reset; session 1
  rule 'start pose trusted' 0 'LOG=logs/launch_b.log\nNAV2'; happy
  PC_READY_TIMEOUT=0 run_start
  t_eq fail "$(state pode1 RESULT)" "한 줄만 있으면 READY가 아님"
}

t_ready_timeout() {
  t_case t_ready_timeout
  session 2
  rule 'start pose trusted' 0 'LOG=logs/launch_b.log\nTAIL=waiting for amcl'; happy
  PC_READY_TIMEOUT=0 run_start
  t_rc 1 "종료 1"
  t_eq ready "$(state pode1 STEP)" "STEP=ready"
  t_eq fail "$(state pode1 RESULT)" "RESULT=fail"
  t_has '0초 안에 준비되지 않았습니다' "$(state pode1 MSG)" "안내"
  t_has 'waiting for amcl' "$(state pode1 MSG)" "로그 끝 줄"
  t_lacks '10.0.0.2' "$(sshlog)" "다음 Pode의 ssh 없음"
  t_eq failed "$(state session PHASE)" "PHASE=failed"
  t_eq pode1 "$(state session WAITING)" "WAITING=pode1"
}

t_status_estop_is_ready() {
  t_case t_status_estop_is_ready
  local st
  for st in ESTOP IDLE; do
    reset; session 1 0
    rule 'estop_required' 0 "STATE=$st\\nBoolean value is: True"; happy
    run_start
    t_rc 0 "$st 종료 0"
    t_has 'pode1 STEP=status RESULT=ok' "$OUT" "$st STEP=status RESULT=ok"
    t_eq camera "$(state pode1 STEP)" "$st 끈 카메라는 skip으로 남김"
    t_eq skip "$(state pode1 RESULT)" "$st RESULT=skip"
    t_eq "$st" "$(state pode1 ROBOT_STATE)" "$st ROBOT_STATE"
  done
  t_has 'timeout 10 ros2 topic echo --once --field state /pode1/state' "$(sshlog)" "상태 명령"
  t_has 'timeout 10 ros2 param get /pode1/pode_fsm estop_required' "$(sshlog)" "param 명령"
}

t_status_estop_required_false_fails() {
  t_case t_status_estop_required_false_fails
  session 2
  rule 'estop_required' 0 'STATE=IDLE\nBoolean value is: False'; happy
  run_start
  t_rc 1 "종료 1"
  t_eq status "$(state pode1 STEP)" "STEP=status"
  t_eq fail "$(state pode1 RESULT)" "RESULT=fail"
  t_has 'estop_required' "$(state pode1 MSG)" "까닭"
  t_lacks '10.0.0.2' "$(sshlog)" "다음 Pode로 가지 않음"
}

t_status_unreadable_fails() {
  t_case t_status_unreadable_fails
  session 1 0
  rule 'estop_required' 0 'STATE='; happy
  run_start
  t_eq fail "$(state pode1 RESULT)" "RESULT=fail"
  t_has '읽지 못' "$(state pode1 MSG)" "까닭"
}

t_status_localizing_hint() {
  t_case t_status_localizing_hint
  session 1
  rule 'estop_required' 0 'STATE=LOCALIZING\nBoolean value is: True'; happy
  PC_LOCALIZE_S=0 run_start
  t_rc 1 "종료 1"
  t_eq status "$(state pode1 STEP)" "STEP=status"
  t_eq fail "$(state pode1 RESULT)" "RESULT=fail"
  t_has '이 Pode만 다시 시작' "$(state pode1 MSG)" "안내"
}

t_camera_cmd_and_pid() {
  t_case t_camera_cmd_and_pid
  session 1; happy
  run_start
  t_has 'setsid nohup ./camera_tx.sh 192.168.2.20 4000' "$(sshlog)" "송출 명령"
  t_has 'echo $! > logs/camera_tx.pid' "$(sshlog)" "PID 저장"
  reset; session 1 0; happy
  run_start
  t_lacks 'camera_tx' "$(sshlog)" "끄면 카메라 명령 없음"
}

t_camera_dead_continues() {
  t_case t_camera_dead_continues
  session 2
  rule '10\.0\.0\.1 .*kill -0' 1 'camera_tx: hardware encoder v4l2h264enc not found'; happy
  run_start
  t_rc 0 "종료 0"
  t_eq camera "$(state pode1 STEP)" "STEP=camera"
  t_eq fail "$(state pode1 RESULT)" "RESULT=fail"
  t_has 'v4l2h264enc not found' "$(state pode1 MSG)" "로그 끝 줄"
  t_eq ok "$(state pode2 RESULT)" "다음 Pode로 넘어감"
  t_eq ready "$(state session PHASE)" "PHASE=ready"
}

t_sequential_order() {
  t_case t_sequential_order
  session 2; happy
  run_start
  local a b
  a=$(lineno '10\.0\.0\.1 .*kill -0'); b=$(lineno '10\.0\.0\.2 ')
  t_eq 1 "$(( ${a:-999} < ${b:-0} ))" "pode2는 pode1 카메라 확인 뒤"
  reset; session 2 0; happy
  run_start
  a=$(lineno '10\.0\.0\.1 .*estop_required'); b=$(lineno '10\.0\.0\.2 ')
  t_eq 1 "$(( ${a:-999} < ${b:-0} ))" "카메라를 끄면 status 뒤"
}

t_stops_when_fleet_on() {
  t_case t_stops_when_fleet_on
  local how
  for how in docker pgrep; do
    reset; session 2; happy; : > "$T/fleet.$how"
    run_start
    t_rc 1 "$how: 종료 1"
    t_has '10.0.0.1' "$(sshlog)" "$how: pode1은 시작"
    t_lacks '10.0.0.2' "$(sshlog)" "$how: pode2에 SSH 없음"
    t_eq failed "$(state session PHASE)" "$how: PHASE=failed"
    t_eq pode2 "$(state session WAITING)" "$how: WAITING=pode2"
    t_has '주행 관제가 켜져 있어 연결을 멈춤' "$(state pode2 MSG)" "$how: 안내"
  done
  reset; session 2; happy
  run_start
  t_has "inspect -f {{.State.Running}} iponic-fleet-fleet-1" "$(cat "$T/docker.log")" "컨테이너 확인 명령"
}

t_lock_busy() {
  t_case t_lock_busy
  session 1; happy
  exec 8> "$S/lock"; flock -n 8
  run_start
  exec 8>&-
  t_rc 3 "종료 3"
  t_has '다른 연결 · 정지가 진행 중' "$OUT" "안내"
  t_eq "" "$(sshlog)" "ssh 없음"
  t_eq "" "$(cat "$S/runner.pid" 2>/dev/null)" "runner.pid를 건드리지 않음"
}

# 지켜보는 중에 스크립트를 죽이면(정지), 남은 자식이 잠금을 쥐고 있지 않아야 한다
t_lock_free_after_kill() {
  t_case t_lock_free_after_kill
  session 1; happy
  local pid child i
  env PC_POLL_S=0 PC_CAMERA_WAIT_S=0 PC_WATCH_S=20 bash "$SCRIPT" start "$S" > /dev/null 2>&1 &
  pid=$!
  for i in $(seq 100); do grep -q '^PHASE=ready' "$S/session.state" 2>/dev/null && break; sleep 0.1; done
  sleep 0.3
  child=$(ps -o pid= --ppid "$pid" | tr -d ' ')
  flock -n "$S/lock" true; RC=$?
  t_rc 1 "지켜보는 동안 잠금을 쥠"
  kill "$pid"; wait "$pid" 2>/dev/null
  flock -n "$S/lock" true; RC=$?
  t_rc 0 "스크립트를 죽이면 잠금이 풀림"
  [ -z "$child" ] || kill $child 2>/dev/null
}

# ssh가 답을 기다리는 중에 죽여도 잠금이 바로 풀려야 한다($(…) 서브셸도 잠금을 물려받는다)
t_lock_free_after_kill_in_ssh() {
  t_case t_lock_free_after_kill_in_ssh
  local pat pid i
  for pat in 'local_setup' 'ode_fsm' '\./start\.sh pode'; do
    reset; session 1; rule "$pat" sleep; happy
    env PC_POLL_S=0 PC_CAMERA_WAIT_S=0 bash "$SCRIPT" start "$S" > /dev/null 2>&1 &
    pid=$!
    for i in $(seq 100); do grep -qE -- "$pat" "$T/ssh.log" && break; sleep 0.1; done
    sleep 0.3
    flock -n "$S/lock" true; RC=$?
    t_rc 1 "$pat: ssh 중에는 잠금을 쥠"
    kill "$pid"; wait "$pid" 2>/dev/null
    flock -w 1 "$S/lock" true; RC=$?
    t_rc 0 "$pat: 죽이면 ssh가 끝나기 전에 잠금이 풀림"
  done
}

t_start_partial_output_logged() {
  t_case t_start_partial_output_logged
  local rc
  for rc in 124 255; do
    reset; session 1; rule '\./start\.sh pode' "$rc" 'last stop was 5s ago: waiting 35s'; happy
    run_start
    t_has 'waiting 35s' "$OUT" "$rc: start.sh가 남긴 출력이 로그에 남음"
  done
}

# 읽기만 하는 확인은 답 없음이 연달아 세 번일 때만 unknown
t_poll_tolerates_unknown() {
  t_case t_poll_tolerates_unknown
  local pat step rc
  for pat in 'start pose trusted:ready' 'estop_required:status'; do
    step=${pat##*:}; pat=${pat%:*}
    for rc in 124 255; do
      reset; session 1; rule "$pat" "${rc}x2"; happy
      run_start
      t_rc 0 "$step $rc 두 번 뒤 답: 종료 0"
      t_eq ready "$(state session PHASE)" "$step $rc 두 번 뒤 답: PHASE=ready"
      reset; session 1; rule "$pat" "${rc}x3"; happy
      run_start
      t_eq "$step" "$(state pode1 STEP)" "$step $rc 세 번: STEP"
      t_eq unknown "$(state pode1 RESULT)" "$step $rc 세 번: unknown"
      t_eq 3 "$(grep -cE -- "$pat" "$T/ssh.log")" "$step $rc 세 번: 세 번 읽음"
    done
  done
  # 답을 읽으면 다시 센다: 답 없음 2 → 아직 준비 안 됨 → 답 없음 2 → 준비됨
  reset; session 1
  rule 'start pose trusted' 124x2
  rule 'start pose trusted' 0x1 'LOG=logs/launch_b.log'
  rule 'start pose trusted' 124x2
  happy
  run_start
  t_rc 0 "띄엄띄엄 네 번은 종료 0"
}

t_watch_tolerates_unknown() {
  t_case t_watch_tolerates_unknown
  session 1
  rule 'ode_fsm' 124x2
  rule 'ode_fsm' 0x1
  rule 'ode_fsm' 255x3
  OUT=$(bash -c 'source "$SCRIPT" && set -u && load_session "$1" || exit 9
    watch_one pode1; watch_one pode1; watch_one pode1; watch_one pode1; watch_one pode1
    echo "--세 번째 전--"; watch_one pode1' _ "$S" 2>&1)
  t_lacks 'RESULT=unknown' "${OUT%%--세 번째 전--*}" "두 번까지는(답을 읽으면 다시 셈) 그대로"
  t_eq unknown "$(state pode1 RESULT)" "연달아 세 번이면 unknown"
  t_eq watch "$(state pode1 STEP)" "STEP=watch"
}

t_start_needs_values() {
  t_case t_start_needs_values
  local key
  for key in SESSION SERVER PC_IP PODE1_X PODE1_Y PODE1_YAW PODE1_PORT; do
    reset; session 1; sed -i "/^$key=/d" "$S/session.env"
    run_start
    t_rc 2 "$key 없으면 종료 2"
    t_eq "" "$(sshlog)" "$key 없으면 ssh 없음"
  done
}

t_duplicate_pode() {
  t_case t_duplicate_pode
  session 1; echo "PODES=pode1,pode1" >> "$S/session.env"
  run_check
  t_rc 2 "check 종료 2"
  run_start
  t_rc 2 "start 종료 2"
  t_eq "" "$(sshlog)" "ssh 없음"
}

t_ssh_timeout_unknown() {
  t_case t_ssh_timeout_unknown
  local pat step
  for pat in 'true$:ssh' 'local_setup:deploy' 'ode_fsm:overlap' 'bag_record\.sh start:bag' '\./start\.sh pode:start' \
      'start pose trusted:ready' 'estop_required:status'; do
    step=${pat##*:}; pat=${pat%:*}
    reset; session 2; rule "$pat" 124; happy
    run_start
    t_rc 1 "$step: 종료 1"
    t_eq "$step" "$(state pode1 STEP)" "$step: STEP"
    t_eq unknown "$(state pode1 RESULT)" "$step: RESULT=unknown"
    t_has '결과 확인 못함' "$(state pode1 MSG)" "$step: MSG"
    t_lacks '10.0.0.2' "$(sshlog)" "$step: 다음 Pode로 가지 않음"
  done
  reset; session 1; rule '\./start\.sh pode' 255; happy
  run_start
  t_eq unknown "$(state pode1 RESULT)" "시작 중 연결이 끊기면(255) unknown"
  reset; session 1; rule 'true$' 124
  run_check
  t_eq unknown "$(state pode1 RESULT)" "check도 unknown"
  reset; session 1; rule 'true$' sleep
  SECONDS=0
  PC_SSH_TIMEOUT=1 run_start
  t_eq unknown "$(state pode1 RESULT)" "답이 없으면 제한 시간 뒤 unknown"
  t_eq 1 "$((SECONDS < 4))" "제한 시간에 끊음"
}

t_watch_marks_dead() {
  t_case t_watch_marks_dead
  session 1
  rule 'ode_fsm.*> /dev/null' 1; happy
  run_start
  t_eq watch "$(state pode1 STEP)" "STEP=watch"
  t_eq fail "$(state pode1 RESULT)" "RESULT=fail"
  t_has '주행 스택이 내려감' "$(state pode1 MSG)" "안내"
  t_eq /home/pinky "$(state pode1 HOME)" "HOME은 남음"
  # 카메라가 시작 때는 살아 있고 지켜볼 때 죽음
  reset; session 1
  rule 'ode_fsm.*> /dev/null' 3; happy
  run_start
  t_eq watch "$(state pode1 STEP)" "카메라: STEP=watch"
  t_has '카메라 송출이 내려감' "$(state pode1 MSG)" "카메라 안내"
}

t_watch_starts_per_pode() {
  t_case t_watch_starts_per_pode
  session 2
  rule '10\.0\.0\.2 .*start pose trusted' 0 'LOG=logs/launch_b.log'; happy
  PC_WATCH_S=0 PC_READY_TIMEOUT=1 PC_POLL_S=1 run_start
  t_rc 1 "pode2는 준비 못 함"
  local w r
  w=$(lineno '10\.0\.0\.1 .*ode_fsm.*> /dev/null'); r=$(grep -nE '10\.0\.0\.2 .*start pose trusted' "$T/ssh.log" | tail -n 1 | cut -d: -f1)
  t_eq 1 "$(( ${w:-999} < ${r:-0} ))" "pode2가 기다리는 중에 pode1을 지켜봄"
}

# 원격에서 도는 본문을 가짜 로봇 HOME에서 직접 돌려 본다
t_remote_bodies_run() {
  t_case t_remote_bodies_run
  local r="$T/robot3/nav2fleet_real"
  rm -rf -- "$T/robot3"; mkdir -p "$r/logs"
  printf 'x Nav2 is active\ny start pose trusted\nlast line\n' > "$r/logs/launch_1.log"
  OUT=$(bash -c 'source "$SCRIPT" && bash -c "$(remote_cmd "$1" "$(ready_probe)")"' _ "$T/robot3" 2>&1); RC=$?
  t_rc 0 "READY 확인 종료 0"
  t_eq "LOG=logs/launch_1.log"$'\n'"NAV2"$'\n'"POSE"$'\n'"TAIL=last line" "$OUT" "READY 확인 출력"
  printf '#!/bin/bash\necho "args $*"\nexec sleep 3\n' > "$r/camera_tx.sh"; chmod +x "$r/camera_tx.sh"
  OUT=$(bash -c 'source "$SCRIPT" && bash -c "$(remote_cmd "$1" "$(camera_start_cmd 1.2.3.4 4000)")" && bash -c "$(remote_cmd "$1" "$(camera_alive_cmd)")"' _ "$T/robot3" 2>&1); RC=$?
  t_rc 0 "송출 시작 · 살아 있음 확인"
  kill "$(cat "$r/logs/camera_tx.pid")" 2>/dev/null
  sleep 0.2
  OUT=$(bash -c 'source "$SCRIPT" && bash -c "$(remote_cmd "$1" "$(camera_alive_cmd)")"' _ "$T/robot3" 2>&1); RC=$?
  t_rc 1 "죽으면 1"
  t_has 'args 1.2.3.4 4000' "$OUT" "로그 끝 줄"
}

t_remote_cmd_syntax() {
  t_case t_remote_cmd_syntax
  t_eq "" "$(cat "$T/syntax.fail")" "앞 시험들의 원격 문자열 문법"
}

make_fakes
t_session_env_rejects_unknown_key
t_session_env_rejects_shell_chars
t_session_env_host_home_shape
t_usage
t_remote_cmd_home_after_login
t_remote_cmd_empty_home
t_write_state
t_check_ssh_fail_message
t_check_missing_deploy
t_check_missing_deploy_folder
t_deploy_probe_runs
t_check_overlap_running
t_check_overlap_camera
t_check_overlap_unreadable
t_check_camera_busy_only_when_camera_on
t_check_all_ok
t_check_continues_after_fail
t_start_all_ok
t_start_output_logged
t_start_env_values
t_start_single_pode_no_peer
t_bag_before_start
t_bag_fail_stops
t_start_sh_fail_stops
t_ready_waits_new_log
t_ready_timeout
t_status_estop_is_ready
t_status_estop_required_false_fails
t_status_unreadable_fails
t_status_localizing_hint
t_camera_cmd_and_pid
t_camera_dead_continues
t_sequential_order
t_stops_when_fleet_on
t_lock_busy
t_lock_free_after_kill
t_lock_free_after_kill_in_ssh
t_start_partial_output_logged
t_poll_tolerates_unknown
t_watch_tolerates_unknown
t_start_needs_values
t_duplicate_pode
t_ssh_timeout_unknown
t_watch_marks_dead
t_watch_starts_per_pode
t_remote_bodies_run
t_remote_cmd_syntax

_pass=$(grep -c '^PASS ' "$T/results")
_fail=$(grep -c '^FAIL ' "$T/results")
echo "통과 $_pass · 실패 $_fail"
[ "$_fail" -eq 0 ]
