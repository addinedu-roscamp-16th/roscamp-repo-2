#!/usr/bin/env bash
# tools/ops/pode_connect.sh의 셸 시험 (로봇 · ssh 접속 없이 돎, bats 쓰지 않음).
#   bash tools/ops/test/test_pode_connect.sh
# 마지막 줄 "통과 N · 실패 M". M > 0이면 종료 1.
#
# 시험 틀은 docker/fleet/test_fleet_docker.sh와 같은 꼴이다.
#   ssh   가짜. 받은 인자를 $T/ssh.log에 "ARGS: …" 한 줄로 덧붙이고(줄바꿈은 빈칸), $T/ssh.rules
#         (줄마다 "grep -E 패턴<TAB>종료 코드<TAB>표준 출력")의 첫 맞는 줄로 답함. 없으면 0과 빈 출력.
#         원격 문자열은 bash -n으로 문법을 보고(bash -lc 안쪽까지) 틀리면 $T/syntax.fail에 남김.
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
while IFS=$'\t' read -r pat rc out; do
  if printf '%s\n' "${all//$'\n'/ }" | grep -qE -- "$pat"; then
    [ -z "$out" ] || printf '%b\n' "$out"
    exit "$rc"
  fi
done < "$T/ssh.rules"
exit 0
FAKE
  chmod +x "$T/bin/ssh"
  : > "$T/syntax.fail"
}

reset() {
  : > "$T/ssh.log"
  : > "$T/ssh.rules"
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
  t_lacks 'start.sh pode' "$(sshlog)" "시작 명령을 보내지 않음"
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
}

t_check_continues_after_fail() {
  t_case t_check_continues_after_fail
  session 2; rule '10\.0\.0\.1 true$' 255
  run_check
  t_rc 1 "종료 1"
  t_eq ok "$(state pode2 RESULT)" "다음 Pode도 확인함"
  t_eq pode1 "$(state session WAITING)" "WAITING은 실패한 Pode"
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
t_remote_cmd_syntax

_pass=$(grep -c '^PASS ' "$T/results")
_fail=$(grep -c '^FAIL ' "$T/results")
echo "통과 $_pass · 실패 $_fail"
[ "$_fail" -eq 0 ]
