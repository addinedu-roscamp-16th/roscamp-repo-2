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
  t_has '배포판에 없는 것: 주행 프로그램 빌드' "$(state pode1 MSG)" "없는 것을 화면 말로"
  t_has 'nav2fleet_ws/install/local_setup.bash' "$OUT" "파일 이름은 로그에"
  t_eq /home/pinky "$(state pode1 HOME)" "풀린 HOME"
  t_lacks 'pgrep' "$(sshlog)" "겹침을 묻지 않음"
}

t_check_missing_deploy_folder() {
  t_case t_check_missing_deploy_folder
  session 1
  rule 'local_setup' 1 'bash: line 1: cd: /home/pinky/nav2fleet_real: No such file or directory'
  run_check
  t_eq fail "$(state pode1 RESULT)" "RESULT=fail"
  t_has '배포 폴더' "$(state pode1 MSG)" "폴더가 없다고 알림"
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
SNAME=s20261224-120000_test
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
  rule 'start pose trusted' 0 'LOG=logs/launch_a.log\nNAV2\nPOSE\nALIVE'; happy
  PC_READY_TIMEOUT=0 run_start
  t_eq ready "$(state pode1 STEP)" "옛 로그는 STEP=ready에 머묾"
  t_eq fail "$(state pode1 RESULT)" "옛 로그의 두 줄은 READY가 아님"
  reset; session 1
  rule 'start pose trusted' 0 'LOG=logs/launch_b.log\nNAV2\nALIVE'; happy
  PC_READY_TIMEOUT=0 run_start
  t_eq fail "$(state pode1 RESULT)" "한 줄만 있으면 READY가 아님"
}

t_ready_timeout() {
  t_case t_ready_timeout
  session 2
  rule 'start pose trusted' 0 'LOG=logs/launch_b.log\nALIVE\nTAIL=waiting for amcl'; happy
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
  t_has 'timeout 10 ros2 topic echo --once /pode1/state' "$(sshlog)" "상태 명령"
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
  t_has '비상정지를 따르지 않게' "$(state pode1 MSG)" "까닭"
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
  rule 'start pose trusted' 0x1 'LOG=logs/launch_b.log\nALIVE'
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
  t_has '주행 프로그램이 내려감' "$(state pode1 MSG)" "안내"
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

# 주행 스택을 찾는 패턴: Nav2는 component_container_isolated 한 프로세스, pode_fsm은 실행 파일 경로로 찾는다
t_stack_pattern() {
  t_case t_stack_pattern
  local pat line
  pat=$(bash -c 'source "$SCRIPT" && printf "%s" "$STACK_PAT"')
  t_eq '[l]ib/pode_fsm/|[c]omponent_container_isolated' "$pat" "STACK_PAT"
  for line in "/home/pinky/nav2fleet_ws/install/pode_fsm/lib/pode_fsm/pode_fsm --ros-args" \
      "/opt/ros/jazzy/lib/rclcpp_components/component_container_isolated --ros-args -r __node:=nav2_container"; do
    t_eq 0 "$(printf '%s\n' "$line" | grep -qE "$pat"; echo $?)" "찾음: ${line:0:50}"
  done
  for line in "python3 /home/pinky/kit/cpu_log.py --watch pode_fsm" "/opt/ros/jazzy/lib/nav2_controller/controller_server"; do
    t_eq 1 "$(printf '%s\n' "$line" | grep -qE "$pat"; echo $?)" "찾지 않음: ${line:0:50}"
  done
  session 1
  run_check
  t_has "pgrep -af " "$(grep -F '[l]ib/pode_fsm/|[c]omponent_container_isolated' "$T/ssh.log")" "겹침 확인"
  reset; session 1; started pode1; stoppable
  run_stop
  t_has '[l]ib/pode_fsm/|[c]omponent_container_isolated|[j]oint_state_publisher|[l]ib/pode_plan_keep/plan_keep' "$(sshlog)" "남은 것 확인"
  # 정리 · 남은 것 패턴은 녹화기(토픽 이름에 plan_kept · plan_keep/decision)를 잡지 않는다
  pat=$(bash -c 'source "$SCRIPT" && printf "%s" "$LEFT_PAT"')
  line='ros2 bag record -o bags/s1 -s mcap -e ^/pode1/(scan|odom|plan|plan_kept|tf|state|plan_keep/decision)$'
  t_eq 1 "$(printf '%s\n' "$line" | grep -qE "$pat"; echo $?)" "녹화기는 남은 것이 아님"
  line='/usr/bin/python3 /home/pinky/nav2fleet_ws/install/pode_plan_keep/lib/pode_plan_keep/plan_keep --ros-args'
  t_eq 0 "$(printf '%s\n' "$line" | grep -qE "$pat"; echo $?)" "plan_keep 실행 파일은 남은 것"
  t_has "pkill -f '[j]oint_state_publisher|[l]ib/pode_plan_keep/plan_keep'" "$(bash -c 'source "$SCRIPT" && printf "%s" "$CLEANUP_CMD"')" "정리 명령"
  OUT=$(bash -c 'source "$SCRIPT"; declare -gA POD_INFO WATCH_MISS WATCH_BAD
    rssh() { printf "%s\n" "$2" > "$T/watch.cmd"; return 0; }; pode_state() { :; }; watch_one pode1' 2>&1)
  t_has "pgrep -f '[l]ib/pode_fsm/|[c]omponent_container_isolated'" "$(cat "$T/watch.cmd" 2>/dev/null)" "지켜보기"
  t_lacks 'controller_server' "$(sshlog)$OUT" "controller_server로 찾지 않음"
}

# READY를 기다리는 중에 launch 묶음이 내려가면 600초를 기다리지 않고 바로 실패
t_ready_launch_gone_fails() {
  t_case t_ready_launch_gone_fails
  session 1
  rule 'start pose trusted' 0 'LOG=logs/launch_b.log\nNAV2\nTAIL=Traceback'; happy
  PC_READY_TIMEOUT=600 run_start
  t_rc 1 "종료 1"
  t_eq "ready fail" "$(state pode1 STEP) $(state pode1 RESULT)" "STEP=ready fail"
  t_has '주행 프로그램이 준비 전에 내려갔습니다' "$(state pode1 MSG)" "까닭"
  t_has 'Traceback' "$(state pode1 MSG)" "로그 끝 줄"
  t_eq 1 "$(grep -c 'start pose trusted' "$T/ssh.log")" "한 번 보고 끝냄"
  reset; session 1
  rule 'start pose trusted' 0x2 'LOG=logs/launch_b.log\nNAV2\nALIVE'; happy
  run_start
  t_eq ready "$(state session PHASE)" "살아 있으면 계속 기다려 준비됨"
}

# 상태를 한 번 못 읽어도 제한 시간 안에서는 다시 읽는다
t_status_retries_unreadable() {
  t_case t_status_retries_unreadable
  session 1 0
  rule 'estop_required' 0x2 'STATE='; happy
  run_start
  t_rc 0 "종료 0"
  t_has 'pode1 STEP=status RESULT=ok' "$OUT" "세 번째에 읽음"
  t_eq 3 "$(grep -c 'estop_required' "$T/ssh.log")" "세 번 읽음"
  reset; session 1 0
  rule 'estop_required' 1 'Error: timeout'; happy
  PC_LOCALIZE_S=0 run_start
  t_eq "status fail" "$(state pode1 STEP) $(state pode1 RESULT)" "제한을 넘으면 실패"
  t_has '상태를 읽지 못했습니다' "$(state pode1 MSG)" "까닭"
}

# ESTOP이어도 detail이 LOCALIZING이면 아직 위치를 못 믿는 상태
t_status_estop_localizing_detail() {
  t_case t_status_estop_localizing_detail
  session 1 0
  rule 'estop_required' 0 'STATE=ESTOP\nDETAIL=LOCALIZING\nBoolean value is: True'; happy
  PC_LOCALIZE_S=0 run_start
  t_eq "status fail" "$(state pode1 STEP) $(state pode1 RESULT)" "STEP=status fail"
  t_has '이 Pode만 다시 시작' "$(state pode1 MSG)" "위치 잡기 안내"
  reset; session 1 0
  rule 'estop_required' 0x1 'STATE=ESTOP\nDETAIL=LOCALIZING\nBoolean value is: True'; happy
  run_start
  t_rc 0 "위치를 잡으면 종료 0"
  t_has 'pode1 STEP=status RESULT=ok' "$OUT" "STEP=status ok"
}

# 상태는 읽혔는데 비상정지 설정만 못 읽은 경우: 준비 상태가 아니면 기다리지 않고 바로 실패
t_status_bad_state_without_param() {
  t_case t_status_bad_state_without_param
  session 1 0
  rule 'estop_required' 0 'STATE=ERROR'; happy
  PC_LOCALIZE_S=600 run_start
  t_eq "status fail" "$(state pode1 STEP) $(state pode1 RESULT)" "STEP=status fail"
  t_has '준비 상태가 아닙니다: ERROR' "$(state pode1 MSG)" "까닭"
  t_eq 1 "$(grep -c 'estop_required' "$T/ssh.log")" "한 번 보고 끝냄"
}

# 원격에서 도는 본문을 가짜 로봇 HOME에서 직접 돌려 본다
t_remote_bodies_run() {
  t_case t_remote_bodies_run
  local r="$T/robot3/nav2fleet_real"
  rm -rf -- "$T/robot3"; mkdir -p "$r/logs"
  printf 'x Nav2 is active\ny start pose trusted\nlast line\n' > "$r/logs/launch_1.log"
  OUT=$(bash -c 'source "$SCRIPT" && bash -c "$(remote_cmd "$1" "$(ready_probe)")"' _ "$T/robot3" 2>&1); RC=$?
  t_rc 0 "READY 확인 종료 0"
  t_eq "LOG=logs/launch_1.log"$'\n'"NAV2"$'\n'"POSE"$'\n'"TAIL=last line" "$OUT" "READY 확인 출력(launch.pid 없음)"
  echo 4242 > "$r/logs/launch.pid"; : > "$T/fleet.pgrep"
  OUT=$(bash -c 'source "$SCRIPT" && bash -c "$(remote_cmd "$1" "$(ready_probe)")"' _ "$T/robot3" 2>&1)
  t_has ALIVE "$OUT" "launch.pid 묶음이 살아 있으면 ALIVE"
  rm -f "$T/fleet.pgrep"
  OUT=$(bash -c 'source "$SCRIPT" && bash -c "$(remote_cmd "$1" "$(ready_probe)")"' _ "$T/robot3" 2>&1)
  t_lacks ALIVE "$OUT" "묶음이 없으면 ALIVE 없음"
  printf '#!/bin/bash\necho "args $*"\nexec sleep 3\n' > "$r/camera_tx.sh"; chmod +x "$r/camera_tx.sh"
  OUT=$(bash -c 'source "$SCRIPT" && bash -c "$(remote_cmd "$1" "$(camera_start_cmd 1.2.3.4 4000)")" && bash -c "$(remote_cmd "$1" "$(camera_alive_cmd)")"' _ "$T/robot3" 2>&1); RC=$?
  t_rc 0 "송출 시작 · 살아 있음 확인"
  kill "$(cat "$r/logs/camera_tx.pid")" 2>/dev/null
  sleep 0.2
  OUT=$(bash -c 'source "$SCRIPT" && bash -c "$(remote_cmd "$1" "$(camera_alive_cmd)")"' _ "$T/robot3" 2>&1); RC=$?
  t_rc 1 "죽으면 1"
  t_has 'args 1.2.3.4 4000' "$OUT" "로그 끝 줄"
  # 정지 쪽 본문
  sleep 30 & local pid=$!
  echo "$pid" > "$r/logs/camera_tx.pid"
  OUT=$(bash -c 'source "$SCRIPT" && bash -c "$(remote_cmd "$1" "$(camera_probe)")"' _ "$T/robot3" 2>&1); RC=$?
  t_eq "PID=$pid"$'\n'"sleep 30 " "$OUT" "카메라 PID · 명령줄"
  OUT=$(bash -c 'source "$SCRIPT" && bash -c "$(remote_cmd "$1" "$(camera_kill_cmd "$2")")"' _ "$T/robot3" "$pid" 2>&1)
  wait "$pid" 2>/dev/null
  kill -0 "$pid" 2>/dev/null; RC=$?
  t_rc 1 "송출을 끔"
  echo "$$ $SNAME" > "$r/logs/bag.pid"
  OUT=$(bash -c 'source "$SCRIPT" && bash -c "$(remote_cmd "$1" "$(bag_probe)")"' _ "$T/robot3" 2>&1)
  t_eq "BAG=$SNAME"$'\n'"ALIVE" "$OUT" "녹화 이름 · 살아 있음"
  rm -f "$r/logs/bag.pid"
  OUT=$(bash -c 'source "$SCRIPT" && bash -c "$(remote_cmd "$1" "$(bag_probe)")"' _ "$T/robot3" 2>&1); RC=$?
  t_rc 0 "pid 파일이 없어도 0"
  t_eq "BAG=" "$OUT" "빈 이름"
}

# ----------------------------------------------------------------------
# stop · restart
run_pc() {
  OUT=$(env PC_POLL_S=0 PC_CAMERA_WAIT_S=0 PC_WATCH_ONCE=1 PC_STOP_WAIT_S=0 PC_START_WAIT_S="${PC_START_WAIT_S:-1}" \
    PC_READY_TIMEOUT=5 PC_LOCALIZE_S=5 PC_SSH_TIMEOUT=10 timeout 60 bash "$SCRIPT" "$@" 2>&1); RC=$?
}
run_stop() { run_pc stop "$S"; }
run_restart() { run_pc restart "$S" "$1"; }
SNAME=s20261224-120000_test
# started PODE [STEP] [RESULT]: 연결을 시작한 Pode의 상태 파일
started() {
  printf '%s\n' "STEP=${2:-camera}" "RESULT=${3:-ok}" "AT=1" "MSG=" "HOME=/home/pinky" \
    "BAG_PATH=/home/pinky/nav2fleet_real/bags/$SNAME" "BAG_SIZE=" "ROBOT_STATE=ESTOP" > "$S/$1.state"
}
phase() { printf '%s\n' "PHASE=$1" "WAITING=$2" "AT=1" > "$S/session.state"; }
# 정지가 잘 되는 로봇의 답. 시험마다 다른 답은 이보다 먼저 rule로 넣는다
stoppable() {
  rule '\[s\]tart\.sh' 1
  rule 'cmdline' 0 'PID=555\ngst-launch-1.0 -v libcamerasrc ! udpsink host=192.168.2.20 port=4000 sync=false '
  rule 'logs/bag\.pid' 0 "BAG=$SNAME\\nALIVE"
  rule 'du -sh' 0 '12M'
}
LEFT='pgrep -af .*\[j\]oint_state_publisher'
# 차례로 적은 패턴이 ssh.log에 그 순서로 나오는지
in_order() {
  local pat n last=0
  for pat in "$@"; do
    n=$(lineno "$pat")
    [ -n "$n" ] && [ "$n" -gt "$last" ] || { t_fail "순서 [$pat] (줄 ${n:-없음}, 앞 $last)"; return; }
    last=$n
  done
  t_pass "원격 명령 순서"
}

t_stop_order() {
  t_case t_stop_order
  session 1; started pode1; stoppable
  run_stop
  t_rc 0 "종료 0"
  in_order '\[s\]tart\.sh' 'cmdline' 'kill 555' '\./stop\.sh' \
    'pkill -f .*\[j\]oint_state_publisher\|\[l\]ib/pode_plan_keep/plan_keep' "$LEFT" 'logs/bag\.pid' 'bag_record\.sh stop' "du -sh bags/$SNAME"
  t_eq stopped "$(state session PHASE)" "PHASE=stopped"
  t_eq "WAITING=" "$(grep '^WAITING=' "$S/session.state")" "빈 WAITING"
  t_eq stop "$(state pode1 STEP)" "STEP=stop"
  t_eq ok "$(state pode1 RESULT)" "RESULT=ok"
  t_eq 12M "$(state pode1 BAG_SIZE)" "BAG_SIZE"
  t_eq "/home/pinky/nav2fleet_real/bags/$SNAME" "$(state pode1 BAG_PATH)" "BAG_PATH"
  t_eq /home/pinky "$(state pode1 HOME)" "HOME은 남음"
}

t_stop_kills_runner_first() {
  t_case t_stop_kills_runner_first
  session 1; started pode1; stoppable
  bash -c 'exec -a "bash pode_connect.sh" sleep 30' & local pid=$!
  sleep 0.2
  echo "$pid" > "$S/runner.pid"
  SECONDS=0
  run_stop
  t_rc 0 "종료 0"
  t_eq 1 "$((SECONDS < 8))" "끝난 프로세스를 오래 기다리지 않음"
  kill -0 "$pid" 2>/dev/null && [[ $(ps -o stat= -p "$pid") != Z* ]]; RC=$?
  t_rc 1 "runner가 없음"
  wait "$pid" 2>/dev/null
  t_eq "" "$(cat "$S/runner.pid" 2>/dev/null)" "낡은 runner.pid를 지움"
}

t_stop_leaves_foreign_pid() {
  t_case t_stop_leaves_foreign_pid
  session 1; started pode1; stoppable
  sleep 30 & local pid=$!
  echo "$pid" > "$S/runner.pid"
  run_stop
  t_rc 0 "종료 0"
  [[ $(ps -o stat= -p "$pid") == [^Z]* ]]; RC=$?
  t_rc 0 "연결 스크립트가 아닌 프로세스는 그대로"
  kill "$pid"; wait "$pid" 2>/dev/null
}

# 1 ~ 3단계에서 멈춘 Pode에는 아무것도 보내지 않는다(겹침은 남의 스택, 접속 실패는 띄운 것 없음)
t_stop_nothing_started_skips() {
  t_case t_stop_nothing_started_skips
  local step
  for step in ssh deploy overlap; do
    reset; session 2; started pode1; started pode2 "$step" fail; rule '10\.0\.0\.2 ' 255; stoppable
    run_stop
    t_rc 0 "$step: 종료 0"
    t_lacks '10.0.0.2' "$(sshlog)" "$step: ssh 없음"
    t_eq "stop skip 내릴 것 없음" "$(state pode2 STEP) $(state pode2 RESULT) $(state pode2 MSG)" "$step: skip"
    t_eq stopped "$(state session PHASE)" "$step: PHASE=stopped"
    : > "$T/ssh.log"
    run_stop
    t_lacks '10.0.0.2' "$(sshlog)" "$step: 다시 눌러도 ssh 없음"
  done
  # 정지가 실패했던 Pode는 다시 누르면 다시 내린다
  reset; session 1; started pode1 stop unknown; stoppable
  run_stop
  t_has './stop.sh' "$(sshlog)" "STEP=stop unknown은 다시 내림"
}

# 다시 시작이 1 ~ 3단계에서 멈춰도, 남겨 둔 bag · 송출은 정지가 끈다(주행 스택은 건드리지 않음).
# 내린 뒤의 남은 것 확인은 통과하고, 그 뒤 겹침 확인에서 남의 스택이 보이는 경우
t_stop_after_failed_restart() {
  t_case t_stop_after_failed_restart
  session 1; started pode1 watch fail; phase ready ''
  rule "$LEFT" 0
  rule 'pode_fsm/\|' 0 '4321 /opt/pode_fsm'; stoppable; happy
  run_restart pode1
  t_eq overlap "$(state pode1 STEP)" "겹침에서 멈춤"
  t_eq 1 "$(state pode1 STARTED)" "띄운 적이 있음"
  : > "$T/ssh.log"
  run_stop
  t_rc 0 "종료 0"
  t_has 'kill 555' "$(sshlog)" "송출을 끔"
  t_has 'bag_record.sh stop' "$(sshlog)" "녹화를 끔"
  t_lacks './stop.sh' "$(sshlog)" "남의 스택은 내리지 않음"
  t_lacks 'pkill' "$(sshlog)" "pkill 없음"
}

# 우리 stop.sh 뒤에도 스택이 남으면 1단계로 가지 않고, 정지 · 다시 시작이 다시 내린다
t_restart_leftover_stays_ours() {
  t_case t_restart_leftover_stays_ours
  local spec pat rc res msg
  for spec in "$LEFT|0|fail|남은 프로세스 4321" "$LEFT|124|unknown|결과 확인 못함" "$LEFT|255|unknown|결과 확인 못함" \
      'pkill -f .*\[j\]oint|1|fail|남은 것 정리 실패' 'pkill -f .*\[j\]oint|255|unknown|결과 확인 못함'; do
    msg=${spec##*|}; spec=${spec%|*}; res=${spec##*|}; spec=${spec%|*}; rc=${spec##*|}; pat=${spec%|*}
    reset; session 1; started pode1 watch fail; phase ready ''
    rule "$pat" "$rc" '4321 /opt/pode_fsm'; stoppable; happy
    run_restart pode1
    t_rc 1 "$pat $rc: 종료 1"
    t_eq "stop $res" "$(state pode1 STEP) $(state pode1 RESULT)" "$pat $rc: STEP=stop"
    t_has "$msg" "$(state pode1 MSG)" "$pat $rc: MSG"
    t_lacks '10.0.0.1 true' "$(sshlog)" "$pat $rc: 1단계로 가지 않음"
    : > "$T/ssh.log"
    run_stop
    t_has './stop.sh' "$(sshlog)" "$pat $rc: 정지가 다시 내림"
  done
}

# 잘 내린 Pode에는 다시 보내지 않는다(그 사이 남이 띄웠을 수 있다)
t_stop_twice_no_second_stop() {
  t_case t_stop_twice_no_second_stop
  session 1; started pode1; stoppable; happy
  run_stop
  t_rc 0 "첫 정지"
  : > "$T/ssh.log"
  run_stop
  t_rc 0 "두 번째 종료 0"
  t_eq "" "$(sshlog)" "원격 명령 없음"
  t_eq 12M "$(state pode1 BAG_SIZE)" "BAG_SIZE는 남음"
  run_restart pode1
  t_rc 0 "정지 뒤 다시 시작"
  t_lacks './stop.sh' "$(sshlog)" "stop.sh 없이 1단계부터"
  t_has '10.0.0.1 true' "$(sshlog)" "1단계"
}

# 띄운 것이 없는 Pode의 다시 시작은 stop.sh 없이 1단계부터
t_restart_unstarted_no_stop() {
  t_case t_restart_unstarted_no_stop
  session 1; started pode1 overlap fail; phase failed pode1; stoppable; happy
  run_restart pode1
  t_rc 0 "종료 0"
  t_lacks './stop.sh' "$(sshlog)" "stop.sh 없음"
  t_lacks 'pkill' "$(sshlog)" "pkill 없음"
  reset; session 1; started pode1 watch fail; phase ready ''
  rule '10\.0\.0\.1 ' 255
  run_restart pode1
  t_eq "stop unknown" "$(state pode1 STEP) $(state pode1 RESULT)" "띄운 Pode에 접속이 안 되면 STEP=stop으로 남음"
}

# 지켜보느라 잠금을 쥔 진짜 연결 스크립트를 끝내고 잠금을 잡는다
t_stop_takes_over_running_start() {
  t_case t_stop_takes_over_running_start
  session 1; stoppable; happy
  env PC_POLL_S=0 PC_CAMERA_WAIT_S=0 PC_WATCH_S=20 bash "$SCRIPT" start "$S" > /dev/null 2>&1 &
  local pid=$! i child
  for i in $(seq 100); do grep -q '^PHASE=ready' "$S/session.state" 2>/dev/null && break; sleep 0.1; done
  sleep 0.3
  child=$(ps -o pid= --ppid "$pid" | tr -d ' ')
  run_stop
  t_rc 0 "종료 0"
  [[ $(ps -o stat= -p "$pid") == [^Z]* ]]; RC=$?
  t_rc 1 "앞 runner가 없음"
  kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null
  t_eq stopped "$(state session PHASE)" "PHASE=stopped"
  [ -z "$child" ] || kill $child 2>/dev/null
}

t_stop_lock_busy() {
  t_case t_stop_lock_busy
  session 1; started pode1; stoppable
  exec 8> "$S/lock"; flock -n 8
  SECONDS=0
  run_stop
  exec 8>&-
  t_rc 3 "종료 3"
  t_has '다른 연결 · 정지가 진행 중' "$OUT" "안내"
  t_eq 1 "$((SECONDS >= 14))" "15초 기다림"
  t_eq "" "$(sshlog)" "ssh 없음"
}

t_stop_waits_remote_start() {
  t_case t_stop_waits_remote_start
  session 1; started pode1
  rule '\[s\]tart\.sh' 0x2; stoppable
  PC_START_WAIT_S=30 run_stop
  t_rc 0 "종료 0"
  t_eq 3 "$(grep -c 'pgrep -f .*\[s\]tart\.sh' "$T/ssh.log")" "두 번 돌고 세 번째에 없음"
  t_lacks 'pkill -f .*[s]tart' "$(grep 'pkill' "$T/ssh.log" | grep -F '[s]tart.sh')" "끝났으면 pkill 없음"
  local last s
  last=$(grep -n 'pgrep -f .*\[s\]tart\.sh' "$T/ssh.log" | tail -n 1 | cut -d: -f1); s=$(lineno '\./stop\.sh')
  t_eq 1 "$(( ${last:-999} < ${s:-0} ))" "stop.sh는 그 뒤"
  reset; session 1; started pode1
  rule 'pkill -f .*\[s\]tart\.sh' 0
  rule '\[s\]tart\.sh' 0; stoppable
  run_stop
  in_order 'pgrep -f .*\[s\]tart\.sh' 'pkill -f .*\[s\]tart\.sh' '\./stop\.sh'
  t_rc 0 "끝내고 진행"
}

t_stop_skips_unstarted() {
  t_case t_stop_skips_unstarted
  session 3; started pode1; stoppable
  printf 'STEP=\n' > "$S/pode2.state"
  run_stop
  t_rc 0 "종료 0"
  t_has '10.0.0.1' "$(sshlog)" "pode1은 내림"
  t_lacks '10.0.0.2' "$(sshlog)" "STEP이 빈 pode2에 SSH 없음"
  t_lacks '10.0.0.3' "$(sshlog)" "상태 파일 없는 pode3에 SSH 없음"
  reset; session 2; stoppable
  run_stop
  t_rc 0 "아무도 시작 안 했으면 종료 0"
  t_eq stopped "$(state session PHASE)" "PHASE=stopped"
  t_eq "" "$(sshlog)" "ssh 없음"
}

t_stop_bag_only_this_session() {
  t_case t_stop_bag_only_this_session
  session 1; started pode1
  rule 'logs/bag\.pid' 0 'BAG=s20261223-090000\nALIVE'; stoppable
  run_stop
  t_rc 0 "종료 0"
  t_lacks 'bag_record.sh stop' "$(sshlog)" "남의 녹화를 끄지 않음"
  t_has '이 세션의 녹화가 아니라' "$(state pode1 MSG)" "안내"
  reset; session 1; sed -i 's/_BAG=1/_BAG=0/' "$S/session.env"; started pode1; stoppable
  run_stop
  t_lacks 'bag' "$(sshlog)" "bag을 안 켰으면 bag 명령 없음"
}

t_stop_camera_pid_not_gst_untouched() {
  t_case t_stop_camera_pid_not_gst_untouched
  local line
  for line in 'vim notes.txt' 'gst-launch-1.0 ! udpsink host=192.168.2.99 port=4000' \
      'gst-launch-1.0 ! udpsink host=192.168.2.20 port=40001' ''; do
    reset; session 1; started pode1
    rule 'cmdline' 0 "PID=555\\n$line"; stoppable
    run_stop
    t_rc 0 "[$line] 종료 0"
    t_lacks 'kill 555' "$(sshlog)" "[$line] kill 없음"
    t_has '이 세션이 띄운 것이 아니라' "$(state pode1 MSG)" "[$line] 안내"
  done
}

t_stop_failure_phase_failed() {
  t_case t_stop_failure_phase_failed
  local rc
  for rc in 124 255; do
    reset; session 2; started pode1; started pode2; rule '10\.0\.0\.1 .*\./stop\.sh' "$rc"; stoppable
    run_stop
    t_rc 1 "$rc: 종료 1"
    t_eq failed "$(state session PHASE)" "$rc: PHASE=failed"
    t_eq "WAITING=" "$(grep '^WAITING=' "$S/session.state")" "$rc: 다시 시작이 이어 가지 않게 빈 WAITING"
    t_eq unknown "$(state pode1 RESULT)" "$rc: unknown"
    t_has '결과 확인 못함' "$(state pode1 MSG)" "$rc: MSG"
    t_eq ok "$(state pode2 RESULT)" "$rc: 다른 Pode는 내림"
  done
  local pat
  for pat in 'bag_record\.sh stop' '\./stop\.sh' 'kill 555'; do
    reset; session 1; started pode1; rule "$pat" 1 'boom'; stoppable
    run_stop
    t_rc 1 "$pat 실패: 종료 1"
    t_eq fail "$(state pode1 RESULT)" "$pat 실패: fail"
  done
  local p
  for p in 'cmdline' 'logs/bag\.pid' 'pkill -f .*\[j\]oint' "$LEFT" 'du -sh' '\[s\]tart\.sh'; do
    reset; session 1; started pode1; rule "$p" 255; stoppable
    run_stop
    t_rc 1 "$p 답 없음: 종료 1"
    t_eq unknown "$(state pode1 RESULT)" "$p 답 없음: unknown"
    t_has './stop.sh' "$(sshlog)" "$p 답 없음: stop.sh는 보냄"
  done
}

t_stop_leftover_reports() {
  t_case t_stop_leftover_reports
  session 2; started pode1; started pode2
  rule "10\\.0\\.0\\.1 .*$LEFT" 0 '4321 /opt/pode_fsm/lib/pode_fsm/pode_fsm'; stoppable
  run_stop
  t_rc 1 "종료 1"
  t_eq fail "$(state pode1 RESULT)" "RESULT=fail"
  t_has '남은 프로세스 4321' "$(state pode1 MSG)" "프로세스를 보임"
  t_eq ok "$(state pode2 RESULT)" "다른 Pode는 계속"
  t_has '10.0.0.2 ' "$(grep '\./stop\.sh' "$T/ssh.log")" "pode2에도 stop.sh"
  t_eq failed "$(state session PHASE)" "PHASE=failed"
}

t_stop_uses_session_home() {
  t_case t_stop_uses_session_home
  session 1; sed -i 's|^PODE1_HOME=$|PODE1_HOME=/home/pinky/ifp_it1218|' "$S/session.env"
  started pode1; stoppable
  run_stop
  t_rc 0 "종료 0"
  t_eq "$(wc -l < "$T/ssh.log")" "$(grep -c 'export HOME=/home/pinky/ifp_it1218' "$T/ssh.log")" "모든 원격 명령에 HOME"
  t_eq 1 "$(( $(wc -l < "$T/ssh.log") > 5 ))" "명령이 있었음"
}

t_restart_keeps_bag_camera() {
  t_case t_restart_keeps_bag_camera
  session 1; started pode1 watch fail; phase ready ''
  rule 'amera_tx\|' 0 '555 gst-launch-1.0 -v libcamerasrc'; stoppable; happy
  run_restart pode1
  t_rc 0 "종료 0"
  t_lacks './bag_record.sh st' "$(sshlog)" "bag_record.sh stop · start 없음"
  t_lacks 'kill 555' "$(sshlog)" "카메라를 끄지 않음"
  t_lacks './camera_tx.sh 192' "$(sshlog)" "카메라를 다시 켜지 않음"
  t_has 'pode1 STEP=bag RESULT=skip' "$OUT" "bag skip"
  t_has 'pode1 STEP=camera RESULT=skip' "$OUT" "camera skip"
  in_order '\./stop\.sh' 'pkill -f .*\[j\]oint' '10\.0\.0\.1 true' '\./start\.sh pode1'
  t_eq "/home/pinky/nav2fleet_real/bags/$SNAME" "$(state pode1 BAG_PATH)" "BAG_PATH"
  t_eq ready "$(state session PHASE)" "PHASE=ready"
  t_eq 1 "$(grep -cE '^[0-9]+$' "$S/runner.pid")" "runner.pid"
  # 이 세션 것이 아닌 송출이 함께 돌면 겹침
  reset; session 1; started pode1; phase ready ''
  rule 'amera_tx\|' 0 '555 gst-launch-1.0 a\n556 gst-launch-1.0 b'; stoppable; happy
  run_restart pode1
  t_rc 1 "다른 송출이 있으면 종료 1"
  t_eq overlap "$(state pode1 STEP)" "STEP=overlap"
  t_has '556' "$(state pode1 MSG)" "남의 프로세스를 보임"
  # 녹화 · 송출이 없으면 다시 켠다
  reset; session 1; started pode1; phase ready ''
  rule 'cmdline' 0 'PID='
  rule 'logs/bag\.pid' 0 'BAG='; stoppable; happy
  run_restart pode1
  t_rc 0 "없으면 종료 0"
  t_has "bag_record.sh start pode1 $SNAME" "$(sshlog)" "bag을 켬"
  t_has './camera_tx.sh 192.168.2.20 4000' "$(sshlog)" "카메라를 켬"
}

t_restart_from_step1() {
  t_case t_restart_from_step1
  session 1; started pode1 deploy fail; phase failed pode1; stoppable; happy
  run_restart pode1
  t_rc 0 "종료 0"
  in_order '10\.0\.0\.1 true' 'local_setup' '\./start\.sh pode1'
  t_eq ready "$(state session PHASE)" "PHASE=ready"
}

t_restart_resumes_next() {
  t_case t_restart_resumes_next
  session 3; started pode1 ready fail; phase failed pode1; stoppable; happy
  run_restart pode1
  t_rc 0 "종료 0"
  t_has '10.0.0.2 true' "$(sshlog)" "pode2의 ssh"
  t_has '10.0.0.3 true' "$(sshlog)" "pode3의 ssh"
  t_lacks '10.0.0.2 '"bash -lc 'cd \"\$HOME/nav2fleet_real\" && { ./stop.sh" "$(sshlog)" "pode2는 내리지 않음"
  t_eq ready "$(state session PHASE)" "PHASE=ready"
  # 앞의 Pode를 다시 시작하면 멈춘 자리 다음이 아니라 그대로 둔다
  reset; session 3; started pode1 watch fail; started pode2 ready fail; phase failed pode2; stoppable; happy
  run_restart pode1
  t_rc 0 "종료 0"
  t_lacks '10.0.0.3' "$(sshlog)" "이어 가지 않음"
  t_lacks '10.0.0.2' "$(sshlog)" "pode2를 건드리지 않음"
  t_eq failed "$(state session PHASE)" "PHASE=failed 그대로"
  t_eq pode2 "$(state session WAITING)" "WAITING=pode2 그대로"
  # 이미 준비된 뒤의 Pode는 이어 갈 때 다시 띄우지 않는다
  reset; session 2; started pode1 watch fail; started pode2; phase failed pode1; stoppable; happy
  run_restart pode1
  t_rc 0 "종료 0"
  t_lacks '10.0.0.2 true' "$(sshlog)" "돌고 있는 pode2를 다시 띄우지 않음"
  t_eq ready "$(state session PHASE)" "PHASE=ready"
  # 앞서 준비된 Pode는 이어 갈 때 주행 관제 확인 · 지켜보기에 든다
  reset; session 2; started pode1; started pode2 ready fail; phase failed pode2; stoppable; happy
  run_restart pode2
  t_rc 0 "종료 0"
  t_has '10.0.0.1 ' "$(grep '> /dev/null || exit 1' "$T/ssh.log")" "pode1도 지켜봄"
}

t_restart_stop_failure_stays() {
  t_case t_restart_stop_failure_stays
  local rc res
  for rc in 1:fail 124:unknown; do
    res=${rc#*:}; rc=${rc%:*}
    reset; session 2; started pode1 watch fail; phase failed pode1
    rule '\./stop\.sh' "$rc" 'still alive after 20 s'; stoppable; happy
    run_restart pode1
    t_rc 1 "$rc: 종료 1"
    t_eq stop "$(state pode1 STEP)" "$rc: STEP=stop"
    t_eq "$res" "$(state pode1 RESULT)" "$rc: RESULT"
    t_lacks './start.sh pode1' "$(sshlog)" "$rc: 띄우지 않음"
    t_eq pode1 "$(state session WAITING)" "$rc: WAITING=pode1"
  done
  reset; session 1; started pode1 ssh fail; phase failed pode1
  rule '\./stop\.sh' 255; rule '10\.0\.0\.1 true$' 255; stoppable; happy
  run_restart pode1
  t_has 'ssh-copy-id' "$(state pode1 MSG)" "접속이 안 되면 1단계가 알림"
}

# 지켜보느라 잠금을 쥔 연결 스크립트가 있어도 다시 시작은 그것을 끝내고 이어받는다
t_restart_takes_over_watching_runner() {
  t_case t_restart_takes_over_watching_runner
  session 2; stoppable; happy
  env PC_POLL_S=0 PC_CAMERA_WAIT_S=0 PC_WATCH_S=20 bash "$SCRIPT" start "$S" > /dev/null 2>&1 &
  local pid=$! i child
  for i in $(seq 100); do grep -q '^PHASE=ready' "$S/session.state" 2>/dev/null && break; sleep 0.1; done
  sleep 0.3
  child=$(ps -o pid= --ppid "$pid" | tr -d ' ')
  : > "$T/ssh.log"
  run_restart pode1
  t_rc 0 "종료 0"
  [[ $(ps -o stat= -p "$pid") == [^Z]* ]]; RC=$?
  t_rc 1 "앞 runner가 없음"
  kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null
  t_eq ready "$(state session PHASE)" "PHASE=ready"
  t_has '10.0.0.2 ' "$(grep '> /dev/null || exit 1' "$T/ssh.log")" "pode2도 이어서 지켜봄"
  t_lacks '10.0.0.2 true' "$(sshlog)" "pode2를 다시 띄우지 않음"
  [ -z "$child" ] || kill $child 2>/dev/null
}

# 다른 Pode를 띄우는 중에 끊었으면, 그 Pode를 실패로 남겨 다시 시작할 수 있게 한다
t_restart_interrupts_connecting() {
  t_case t_restart_interrupts_connecting
  session 2; started pode1 watch fail; started pode2 ready run; phase connecting pode2; stoppable; happy
  run_restart pode1
  t_rc 0 "종료 0"
  t_eq failed "$(state session PHASE)" "PHASE=failed"
  t_eq pode2 "$(state session WAITING)" "WAITING=pode2"
  t_eq fail "$(state pode2 RESULT)" "pode2 RESULT=fail"
  t_has '연결을 멈췄습니다' "$(state pode2 MSG)" "까닭"
  # 띄우던 Pode 자신을 다시 시작하면 이어 감
  reset; session 2; started pode1 ready run; phase connecting pode1; stoppable; happy
  run_restart pode1
  t_has '10.0.0.2 true' "$(sshlog)" "다음 Pode로 이어 감"
  t_eq ready "$(state session PHASE)" "PHASE=ready"
}

t_restart_refused() {
  t_case t_restart_refused
  session 1; stoppable; happy
  run_restart pode2
  t_rc 2 "세션에 없는 Pode는 종료 2"
  run_pc restart "$S"
  t_rc 2 "Pode 이름이 없으면 종료 2"
  run_pc stop "$S" pode1
  t_rc 2 "stop에 인자가 더 있으면 종료 2"
  # runner가 아닌 것(정지 따위)이 잠금을 쥐면 15초 기다린 뒤 물러난다
  exec 8> "$S/lock"; flock -n 8
  run_restart pode1
  exec 8>&-
  t_rc 3 "잠금이 있으면 종료 3"
  t_eq "" "$(sshlog)" "ssh 없음"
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
t_stop_order
t_stop_kills_runner_first
t_stop_takes_over_running_start
t_stop_leaves_foreign_pid
t_stop_nothing_started_skips
t_stop_after_failed_restart
t_restart_leftover_stays_ours
t_stop_twice_no_second_stop
t_restart_unstarted_no_stop
t_stop_lock_busy
t_stop_waits_remote_start
t_stop_skips_unstarted
t_stop_bag_only_this_session
t_stop_camera_pid_not_gst_untouched
t_stop_failure_phase_failed
t_stop_leftover_reports
t_stop_uses_session_home
t_restart_keeps_bag_camera
t_restart_from_step1
t_restart_resumes_next
t_restart_stop_failure_stays
t_restart_takes_over_watching_runner
t_restart_interrupts_connecting
t_restart_refused
t_remote_cmd_syntax
t_stack_pattern
t_ready_launch_gone_fails
t_status_retries_unreadable
t_status_estop_localizing_detail
t_status_bad_state_without_param

_pass=$(grep -c '^PASS ' "$T/results")
_fail=$(grep -c '^FAIL ' "$T/results")
echo "통과 $_pass · 실패 $_fail"
[ "$_fail" -eq 0 ]
