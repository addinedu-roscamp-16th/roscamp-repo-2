#!/usr/bin/env bash
# robots.sh · md5_check.sh 시험: 가짜 ssh가 로봇마다 임시 HOME에서 원격 명령을 돌린다(로봇 · 네트워크 안 씀)
#   [BASE_REV=<커밋>] test_robots.sh [검사할 robots.sh]   # BASE_REV를 주면 그 커밋의 robots.sh와 원격 명령을 앞뒤 비교한다
set -uo pipefail
here=$(dirname "$(readlink -f "$0")")
target=$(readlink -f "${1:-$here/robots.sh}")
root=$(mktemp -d)
# 정리: 작업 폴더가 이 시험의 임시 폴더 안인 프로세스만 죽인다
cleanup() {
  local d p
  for d in /proc/[0-9]*; do
    p=${d#/proc/}
    [ "$p" -gt 1 ] && [[ $(readlink "$d/cwd" 2>/dev/null) == "$root"/* ]] && kill -KILL "$p" 2>/dev/null
  done
  chmod -R u+w "$root" 2>/dev/null; rm -rf -- "$root"
}
trap cleanup EXIT
mkdir -p "$root/bin"
cat > "$root/bin/ssh" <<'EOF'
#!/usr/bin/env bash
host=${*: -2:1}; cmd=${*: -1}; h=${host#pinky@}
[ "$h" = "${FAKE_DOWN:-}" ] && { echo "ssh: connect to host $h: No route to host" >&2; exit 255; }
[[ $cmd == *"bag_record.sh start"* ]] && sleep "${FAKE_START_ARRIVE:-0}"   # 시작 명령만 늦게 닿게 한다
# FAKE_LOG가 있으면 로봇마다 받은 원격 명령을 남긴다(앞뒤 비교용)
[ -n "${FAKE_LOG:-}" ] && printf '%s\n---\n' "$cmd" >> "$FAKE_LOG.$h"
# 실제 ssh처럼 PC의 LOC_TRUST · 주행 스위치 · PLAN_KEEP는 로봇에 따라가지 않는다(명령 안에 적어야 닿는다)
HOME="$FAKE_ROOT/$h" exec env -u DISCOVERY_SERVER -u NET_DOMAIN -u LOC_TRUST -u NAV_CTL -u NAV_PLANNER -u LOCAL_INFLATION -u PLAN_KEEP -u CLEANER_PLAN_KEEP -u KEEP_TIMED -u BAG_COSTMAP -u AISLE_FIRST -u PLAN_FAIL_RETRY -u KEEPOUT_ESCAPE -u RPP_CENTER -u NO_JSP -u NO_JOINT_STATES -u POSE_RELAY -u FSM_LEAN -u WATCHDOG_CPP -u NAV_LEAN -u BAG_LEAN -u IMU_REC -u BAG_IMU -u POSE_HOLD -u EARLY_YIELD -u AMCL_REFRESH -u AMCL_ALPHA -u NAV_PROGRESS_S -u MPPI_REGEN -u EKF -u SCAN_DESKEW -u VISION_LINK -u VISION_OFF -u FSM_WATCH bash -c "$cmd"
EOF
# 가짜 ros2: /<ns>/state를 $FAKE_ROOT/state_<ns> 파일에서 읽는다(없으면 IDLE). 값이 IDLE이면 order에 "idle <ns>"를 남긴다
cat > "$root/bin/ros2" <<'EOF'
#!/usr/bin/env bash
ns=${3#/}; ns=${ns%%/*}; st=$(cat "$FAKE_ROOT/state_$ns" 2>/dev/null || echo IDLE)
if [ "$st" = IDLE ]; then echo "idle $ns" >> "$FAKE_ROOT/order"; fi
printf 'state: %s\nreason: x\n---\n' "$st"
EOF
chmod +x "$root/bin/ssh" "$root/bin/ros2"
H=(robot-a robot-b robot-c)
setup() {  # 로봇 셋의 가짜 실행 묶음을 새로 만든다
  local h k
  rm -f "$root/order" "$root"/state_*
  chmod -R u+w "$root"/robot-* 2>/dev/null
  for h in "${H[@]}"; do
    k="$root/$h/nav2fleet_real"
    rm -rf "${k:?}"; mkdir -p "$k/logs"
    printf '#!/usr/bin/env bash\ncd "$(dirname "$0")"; date +%%s.%%N >> logs/stop_called; [ -e fail_stop ] && exit 1; rm -f logs/started; echo stopped\n' > "$k/stop.sh"
    printf '#!/usr/bin/env bash\ncd "$(dirname "$0")"; [ -e fail_start ] && { touch logs/started; exit 1; }; sleep "${FAKE_START_DELAY:-0}"; date +%%s.%%N >> logs/start_count; touch logs/started logs/start_ran; echo "${FSM_WATCH-unset}" > logs/fsmwatch; echo "$* ${PEER_ROBOTS:-} ${DOCK_STUB:-}" > logs/start_args; echo "${LOC_TRUST-unset}" > logs/loc_trust; echo "${NAV_CTL-unset} ${NAV_PLANNER-unset} ${LOCAL_INFLATION-unset}" > logs/nav; echo "${PLAN_KEEP-unset}" > logs/plan_keep; echo "${KEEP_TIMED-unset}" > logs/keep_timed; echo "${AISLE_FIRST-unset}" > logs/aisle; echo "${RPP_CENTER-unset}" > logs/center; echo "${PLAN_FAIL_RETRY-unset}" > logs/planfail; echo "${KEEPOUT_ESCAPE-unset}" > logs/escape; echo "${NO_JSP-unset}" > logs/nojsp; echo "${NO_JOINT_STATES-unset} ${POSE_RELAY-unset} ${FSM_LEAN-unset} ${WATCHDOG_CPP-unset} ${NAV_LEAN-unset}" > logs/lean; echo "${IMU_REC-unset}" > logs/imu; echo "${POSE_HOLD-unset}" > logs/posehold; echo "${EARLY_YIELD-unset}" > logs/earlyyield; echo "${AMCL_REFRESH-unset}" > logs/amclrefresh; echo "${VISION_LINK-unset}" > logs/vision; echo "${AMCL_ALPHA-unset} ${EKF-unset}" > logs/loc; echo "${SCAN_DESKEW-unset}" > logs/deskew; echo "${TRAY_FILTER-unset}" > logs/tray; echo "${NAV_PROGRESS_S-unset} ${MPPI_REGEN-unset}" > logs/mppistuck; echo "start $1" >> "$FAKE_ROOT/order"; echo started\n' > "$k/start.sh"
    printf '#!/usr/bin/env bash\ncd "$(dirname "$0")"; [ "$1" = stop ] && touch logs/bag_stop_called; [ "$1" = start ] && { echo "${BAG_COSTMAP-unset}" > logs/bag_costmap; echo "${BAG_LEAN-unset}" > logs/bag_lean; echo "${BAG_IMU-unset}" > logs/bag_imu; touch logs/bag_waiting; sleep "${FAKE_BAG_DELAY:-0}"; }; exit 0\n' > "$k/bag_record.sh"
    # 실물에서 본 것처럼 SIGINT를 무시하는 로거
    printf 'import signal, time\nsignal.signal(signal.SIGINT, signal.SIG_IGN)\nwhile True:\n    time.sleep(0.2)\n' > "$k/cpu_log.py"
    printf '#!/usr/bin/env bash\nexit 0\n' > "$k/lidar_free.sh"
    chmod +x "$k"/*.sh
  done
}
ALL="pode1=pinky@robot-a pode2=pinky@robot-b pode3=pinky@robot-c"
run() { PATH="$root/bin:$PATH" FAKE_ROOT="$root" CONF=/dev/null HOSTS="${FAKE_HOSTS-$ALL}" IDLE_POLL=0.2 bash "$target" "$@"; }
fails=0
check() {  # 이름 조건(0이면 통과)
  if [ "$2" = 0 ]; then echo "통과: $1"; else echo "실패: $1"; fails=$((fails + 1)); fi
}
none_started() { local h; for h in "${H[@]}"; do [ -e "$root/$h/nav2fleet_real/logs/started" ] && return 1; done; return 0; }
k1=$root/robot-a/nav2fleet_real k2=$root/robot-b/nav2fleet_real

# 1. 한 대의 stop.sh가 실패하면 stop 전체가 실패한다
setup; touch "$k2/fail_stop"
run stop > "$root/out" 2>&1; rc=$?
check "stop.sh 실패를 알린다(rc $rc)" "$([ $rc != 0 ] && echo 0 || echo 1)"

# 2. 한 대에 ssh가 닿지 않으면 stop 전체가 실패한다
setup
FAKE_DOWN=robot-b run stop > "$root/out" 2>&1; rc=$?
check "ssh 실패를 알린다(rc $rc)" "$([ $rc != 0 ] && echo 0 || echo 1)"

# 3. 한 대의 start.sh가 실패하면 start 전체가 실패한다
setup; touch "$k2/fail_start"
run start t3 > "$root/out" 2>&1; rc=$?
check "start 실패를 알린다(rc $rc)" "$([ $rc != 0 ] && echo 0 || echo 1)"
run stop > /dev/null 2>&1

# 4. bag 준비를 기다리는 동안 stop하면 세 대 모두 출발하지 않는다
setup
PARALLEL=1 FAKE_BAG_DELAY=2 run start t4 > "$root/out4" 2>&1 & sp=$!
sleep 0.7; w=$(ls "$root"/robot-*/nav2fleet_real/logs/bag_waiting 2>/dev/null | wc -l)
run stop > /dev/null 2>&1; src=$?; wait $sp; rc=$?
check "bag 대기 중 비상 정지 뒤 출발 안 함(대기 $w대, start rc $rc, stop rc $src)" \
  "$([ "$w" = 3 ] && [ $rc != 0 ] && [ $src = 0 ] && none_started && [ "$(grep -c '출발하지 않음' "$root/out4")" = 3 ] && echo 0 || echo 1)"

# 5. start.sh가 도는 동안 stop하면 stop이 돌아왔을 때 세 대 모두 내려가 있다
setup
FAKE_START_DELAY=2 run start t5 > "$root/out5" 2>&1 & sp=$!
sleep 0.7; run stop > /dev/null 2>&1; src=$?
before=$(ls "$root"/robot-*/nav2fleet_real/logs/start_ran 2>/dev/null | wc -l); down=$(none_started && echo 0 || echo 1)
wait $sp; after=$(ls "$root"/robot-*/nav2fleet_real/logs/start_ran 2>/dev/null | wc -l)
# stop이 돌아온 뒤에 start.sh가 끝난 로봇이 없어야 한다(before = after)
check "start.sh 중 비상 정지가 돌아오면 다 내려가 있고 그 뒤 출발 없음(stop rc $src, start.sh 끝 $before → $after)" \
  "$([ $src = 0 ] && [ "$down" = 0 ] && [ "$before" = "$after" ] && none_started && echo 0 || echo 1)"

# 6. 정지 표시를 못 만들면 stop이 실패한다
setup; chmod a-w "$k2/logs"
run stop > "$root/out" 2>&1; rc=$?
chmod u+w "$k2/logs"
check "정지 표시 실패를 알린다(rc $rc)" "$([ $rc != 0 ] && echo 0 || echo 1)"

# 7. SIGINT를 무시하는 cpu_log도 stop이 멈춘다
setup
run start t7 > /dev/null 2>&1
p=$(cat "$k1/logs/cpu.pid" 2>/dev/null)
run stop > "$root/out" 2>&1; rc=$?
sleep 0.3
check "cpu_log를 멈춘다(pid ${p:-없음}, rc $rc)" "$([[ $p =~ ^[1-9][0-9]*$ ]] && ! kill -0 "$p" 2>/dev/null && [ $rc = 0 ] && echo 0 || echo 1)"

# 8. cpu.pid가 남의 프로세스를 가리키면(명령줄에 cpu_log.py가 끼어 있어도) 신호를 보내지 않는다
setup
for a in plain other_cpu_log.py; do
  # 백그라운드에서도 SIGINT · SIGTERM에 죽도록 기본 처리로 되돌린 남의 프로세스
  (cd "$root" && exec python3 -c 'import signal, time; signal.signal(signal.SIGINT, signal.SIG_DFL); time.sleep(30)' "$a") & other=$!
  sleep 0.3; echo $other > "$k1/logs/cpu.pid"
  run stop > /dev/null 2>&1
  check "남의 PID에 신호 안 보냄($a)" "$(kill -0 $other 2>/dev/null && echo 0 || echo 1)"
  kill $other 2>/dev/null
done

# 9. 우리 녹화기가 없으면 status가 세 대 모두 '없음'이라 한다(자기 명령줄이나 PC의 다른 녹화기에 걸리지 않음)
setup
run status > "$root/out" 2>&1; rc=$?
check "status bag 판정이 남의 명령줄에 걸리지 않음(rc $rc)" "$([ $rc = 0 ] && [ "$(grep -c 'bag 없음' "$root/out")" = 3 ] && echo 0 || echo 1)"

# 10. 우리 녹화기(작업 폴더 · bag 인자가 맞음)가 돌면 '돎'이라 한다
setup
(cd "$k1" && exec python3 -c 'import time; time.sleep(30)' -o bags/t10) & rec=$!
echo "$rec t10" > "$k1/logs/bag.pid"; sleep 0.3
run status > "$root/out" 2>&1
check "status가 우리 녹화기를 찾는다" "$(grep -q '\[pode1\].*bag 돎' "$root/out" && echo 0 || echo 1)"
kill $rec 2>/dev/null

# 11. 시작 자리: 청소 로봇은 P-1, 나머지는 적은 순서대로 P-2 · P-3. 로봇마다 DOCK_STUB=1과 세 대 이름을 받는다
args() { cat "$root/$1/nav2fleet_real/logs/start_args" 2>/dev/null; }
setup
run start t11 > /dev/null 2>&1; run stop > /dev/null 2>&1
check "기본(청소 pode2) 시작 자리" "$([ "$(args robot-a)" = "pode1 0.38 0.10 1.5708 pode1,pode2,pode3 1" ] \
  && [ "$(args robot-b)" = "pode2 0.12 0.10 1.5708 pode1,pode2,pode3 1" ] \
  && [ "$(args robot-c)" = "pode3 0.64 0.10 1.5708 pode1,pode2,pode3 1" ] && echo 0 || echo 1)"
setup
CLEANER=pode3 run start t11b > /dev/null 2>&1; CLEANER=pode3 run stop > /dev/null 2>&1
check "CLEANER=pode3 시작 자리" "$([ "$(args robot-a)" = "pode1 0.38 0.10 1.5708 pode1,pode2,pode3 1" ] \
  && [ "$(args robot-b)" = "pode2 0.64 0.10 1.5708 pode1,pode2,pode3 1" ] \
  && [ "$(args robot-c)" = "pode3 0.12 0.10 1.5708 pode1,pode2,pode3 1" ] && echo 0 || echo 1)"

# 12. HOSTS가 없거나 틀리면 아무 로봇에도 닿지 않고 2로 끝난다
setup
for bad in "" "pode1=pinky@robot-a" "pode1=pinky@robot-a pode2=pinky@robot-b pode3=pinky@robot-c pode4=pinky@robot-d" \
    "pode1=pinky@robot-a pode1=pinky@robot-b pode3=pinky@robot-c" \
    "pode1=robot-a pode2=pinky@robot-b pode3=pinky@robot-c" \
    "pode1=pinky@robot-a pode2=pinky@robot-a pode3=pinky@robot-c" \
    "pode1=pinky@robot-a pode2=other@robot-a pode3=pinky@robot-c"; do
  FAKE_HOSTS=$bad run start t12 > "$root/out" 2>&1; rc=$?
  check "틀린 HOSTS를 거절한다(rc $rc: ${bad:-빈 값})" "$([ $rc = 2 ] && none_started && echo 0 || echo 1)"
done
CLEANER=pode4 run start t12 > "$root/out" 2>&1; rc=$?
check "HOSTS에 없는 CLEANER를 거절한다(rc $rc)" "$([ $rc = 2 ] && none_started && echo 0 || echo 1)"

# 13. 시작이 잠금을 쥐고 오래 걸려도 정지는 바로 로봇에 닿는다(stop.sh가 시작이 끝나기 전에 돈다)
called() { ls "$root"/robot-*/nav2fleet_real/logs/stop_called 2>/dev/null | wc -l; }
setup
FAKE_START_DELAY=4 run start t13 > /dev/null 2>&1 & sp=$!
sleep 0.7; run stop > /dev/null 2>&1 & tp=$!
sleep 1.3; c=$(called); ran=$(ls "$root"/robot-*/nav2fleet_real/logs/start_ran 2>/dev/null | wc -l)
wait $sp; wait $tp; src=$?
check "시작 중 정지가 바로 닿는다(stop.sh $c대, 그때 끝난 start.sh $ran대, stop rc $src)" \
  "$([ "$c" = 3 ] && [ "$ran" = 0 ] && [ $src = 0 ] && none_started && echo 0 || echo 1)"

# 14. 잠금을 기다리던 다른 시작은 그 사이의 정지 뒤에 출발하지 않는다
setup
PARALLEL=1 FAKE_START_DELAY=2 run start t14a > /dev/null 2>&1 & sa=$!
sleep 0.5; PARALLEL=1 run start t14b > "$root/out14" 2>&1 & sb=$!
sleep 0.5; run stop > /dev/null 2>&1; src=$?
wait $sa; wait $sb; rcb=$?
n=$(cat "$root"/robot-*/nav2fleet_real/logs/start_count 2>/dev/null | wc -l)
check "기다리던 시작이 정지 뒤 출발 안 함(start.sh $n번, 둘째 start rc $rcb, stop rc $src)" \
  "$([ "$n" = 3 ] && [ $rcb != 0 ] && [ $src = 0 ] && none_started && [ "$(grep -c '출발하지 않음' "$root/out14")" = 3 ] && echo 0 || echo 1)"

# 15. CLEANER가 틀려도 stop · status는 세 대에 모두 닿는다(자리 배정은 start만 쓴다)
setup
CLEANER=pode4 run stop > "$root/out" 2>&1; rc=$?
check "CLEANER가 틀려도 정지한다(rc $rc, stop.sh $(called)대)" "$([ $rc = 0 ] && [ "$(called)" = 3 ] && echo 0 || echo 1)"
CLEANER=pode4 run status > "$root/out" 2>&1; rc=$?
check "CLEANER가 틀려도 status를 본다(rc $rc)" "$([ $rc = 0 ] && [ "$(grep -c 'launch 없음' "$root/out")" = 3 ] && echo 0 || echo 1)"

# 16. 한 대의 시작이 실패하면 무엇을 할지 알린다
setup; touch "$k2/fail_start"
run start t16 > "$root/out" 2>&1
check "시작 실패 뒤 stop을 안내한다" "$(grep -q 'robots.sh stop' "$root/out" && echo 0 || echo 1)"
run stop > /dev/null 2>&1

# 17. 이 시작보다 옛 정지 기록은 무시하고 출발한다. 같거나 새 정지 기록이 있으면 출발하지 않는다. 어느 쪽도 기록을 지우지 않는다
setup
for h in "${H[@]}"; do echo 1 > "$root/$h/nav2fleet_real/logs/estop.log"; done
run start t17a > /dev/null 2>&1; rc=$?
left=$(cat "$root"/robot-*/nav2fleet_real/logs/estop.log 2>/dev/null | wc -l)
check "옛 정지 기록은 무시하고 출발하며 기록을 지우지 않는다(rc $rc, 기록 $left줄)" "$([ $rc = 0 ] && ! none_started && [ "$left" = 3 ] && echo 0 || echo 1)"
run stop > /dev/null 2>&1
setup
for h in "${H[@]}"; do echo 4000000000000000000 > "$root/$h/nav2fleet_real/logs/estop.log"; done
PARALLEL=1 run start t17b > "$root/out" 2>&1; rc=$?
left=$(cat "$root"/robot-*/nav2fleet_real/logs/estop.log 2>/dev/null | wc -l)
check "더 새 정지 기록이 있으면 출발하지 않고 기록을 남긴다(rc $rc, 기록 $left줄)"   "$([ $rc != 0 ] && none_started && [ "$left" = 3 ] && [ "$(grep -c '출발하지 않음' "$root/out")" = 3 ] && echo 0 || echo 1)"

# 20. 결함 1: 정지보다 먼저 내렸지만 로봇에 늦게 닿은 시작은 정지 뒤에 출발하지 않는다
#     (시작을 먼저 부르고 0.3 s 뒤 정지를 부르는데, 시작 명령만 1.5 s 늦게 닿게 한다)
late() { awk -v t="$1" '$1 > t' "$root"/robot-*/nav2fleet_real/logs/start_count 2>/dev/null | wc -l; }
setup
PARALLEL=1 FAKE_START_ARRIVE=1.5 run start t20 > "$root/out20" 2>&1 & sp=$!
sleep 0.3; st=$(date +%s.%N); run stop > /dev/null 2>&1; src=$?
wait $sp; rc=$?; l=$(late "$st")
check "먼저 부른 시작이 정지 뒤에 닿아도 출발 안 함(정지 뒤 출발 $l대, start rc $rc, stop rc $src)" \
  "$([ "$l" = 0 ] && [ $rc != 0 ] && [ $src = 0 ] && none_started && [ "$(grep -c '출발하지 않음' "$root/out20")" = 3 ] && echo 0 || echo 1)"
# 정지를 부른 뒤에 부른 시작은 새 시작이라 출발한다
run start t20b > /dev/null 2>&1; rc=$?
check "정지 뒤에 부른 시작은 출발한다(rc $rc)" "$([ $rc = 0 ] && ! none_started && echo 0 || echo 1)"
run stop > /dev/null 2>&1

# 가짜 flock · date: FAKE_FLOCK_SYNC가 있으면 시작의 잠금 기다리기("flock 8")만 시험이 풀어 줄 때까지 붙잡는다(정지의 "flock -w"는 그대로).
# FAKE_DATE_BAD가 있으면 date가 숫자가 아닌 것을 낸다
cat > "$root/bin/flock" <<'EOF'
#!/usr/bin/env bash
[ -n "${FAKE_FLOCK_FAIL:-}" ] && [ "$1" = -w ] && exit 1   # 정지의 잠금 기다리기 시간 초과를 흉내
if [ -n "${FAKE_FLOCK_SYNC:-}" ] && [ "$1" = 8 ]; then
  touch logs/flock_waiting; for _ in $(seq 400); do [ -e logs/flock_go ] && break; sleep 0.05; done
  [ -e logs/flock_go ] || touch logs/flock_timeout
fi
exec /usr/bin/flock "$@"
EOF
cat > "$root/bin/date" <<'EOF'
#!/usr/bin/env bash
[ -n "${FAKE_DATE_BAD:-}" ] && { echo oops; exit 0; }
exec /bin/date "$@"
EOF
chmod +x "$root/bin/flock" "$root/bin/date"
all_have() { local h; for h in "${H[@]}"; do [ -e "$root/$h/nav2fleet_real/logs/$1" ] || return 1; done; }
wait_all() { local i; for i in $(seq 100); do all_have "$1" && return 0; sleep 0.1; done; return 1; }
trun() { PATH="$root/bin:$PATH" FAKE_ROOT="$root" CONF=/dev/null HOSTS="$ALL" timeout "$1" bash "$target" "${@:2}"; }
logs_of() { local h; for h in "${H[@]}"; do echo "$root/$h/nav2fleet_real/logs"; done; }

# 21. start가 잠금을 기다리는 동안 stop이 기록을 남기고 끝나면, 그 start는 기록을 보고 출발하지 않는다
#     (가짜 flock이 start를 잠금 앞에서 붙잡고, 시험이 "붙잡힘"을 확인한 뒤에만 stop을 부르고 start를 푼다. sleep에 기대지 않음)
setup
export FAKE_FLOCK_SYNC=1
PARALLEL=1 run start t21 > "$root/out21" 2>&1 & s=$!
wait_all flock_waiting; w=$?
run stop > /dev/null 2>&1; src=$?
recs=$(cat "$root"/robot-*/nav2fleet_real/logs/estop.log 2>/dev/null | grep -c .)   # 빈 줄 말고 기록 줄
for h in "${H[@]}"; do touch "$root/$h/nav2fleet_real/logs/flock_go"; done
wait $s; rc=$?; unset FAKE_FLOCK_SYNC
tmo=$(ls "$root"/robot-*/nav2fleet_real/logs/flock_timeout 2>/dev/null | wc -l)
n=$(cat "$root"/robot-*/nav2fleet_real/logs/start_count 2>/dev/null | wc -l)
check "잠금 대기 중 stop이 기록을 남기면 start가 출발 안 함(붙잡힘 $w, 기록 $recs줄, stop rc $src, start rc $rc, 대기 시간 초과 $tmo대, start.sh $n번)" \
  "$([ $w = 0 ] && [ "$tmo" = 0 ] && [ "$recs" = 3 ] && [ $src = 0 ] && [ $rc != 0 ] && [ "$n" = 0 ] && none_started \
     && [ "$(grep -c '이 시작보다 새 정지 기록' "$root/out21")" = 3 ] && echo 0 || echo 1)"

# 22. date가 숫자를 못 내면 start · stop 모두 로봇에 닿지 않고 2로 끝난다
setup
FAKE_DATE_BAD=1 run start t22 > "$root/out" 2>&1; rc=$?
check "date 실패에 start가 2로 끝난다(rc $rc)" "$([ $rc = 2 ] && none_started && echo 0 || echo 1)"
FAKE_DATE_BAD=1 run stop > "$root/out" 2>&1; rc=$?
check "date 실패에 stop이 2로 끝난다(rc $rc, stop.sh $(called)대)" "$([ $rc = 2 ] && [ "$(called)" = 0 ] && echo 0 || echo 1)"

# 23. 정지 기록 경로가 보통 파일이 아니거나(디렉터리 · FIFO) 열리지 않으면 정지가 있는 것으로 보고 출발하지 않는다(막히지도 않는다)
for kind in dir fifo noperm; do
  [ $kind = noperm ] && [ "$(id -u)" = 0 ] && continue
  setup
  for d in $(logs_of); do
    case $kind in dir) mkdir "$d/estop.log" ;; fifo) mkfifo "$d/estop.log" ;; noperm) : > "$d/estop.log"; chmod 000 "$d/estop.log" ;; esac
  done
  PARALLEL=1 trun 15 start t23 > "$root/out" 2>&1; rc=$?
  n=$(cat "$root"/robot-*/nav2fleet_real/logs/start_count 2>/dev/null | wc -l)
  check "정지 기록이 $kind면 start.sh를 한 번도 부르지 않고 정지 기록 때문이라고 알린다(rc $rc, 124면 막힘, start.sh $n번)"     "$([ $rc != 0 ] && [ $rc != 124 ] && none_started && [ "$n" = 0 ] && ! all_have start_ran        && [ "$(grep -c '이 시작보다 새 정지 기록이 있어 출발하지 않음' "$root/out")" = 3 ] && echo 0 || echo 1)"
done

# 24. 정지 기록 경로가 읽는 쪽 없는 FIFO여도 stop은 막히지 않고 바로 stop.sh에 닿는다(기록은 못 남기므로 실패로 알린다)
setup
for d in $(logs_of); do mkfifo "$d/estop.log"; done
trun 8 stop > "$root/out" 2>&1; rc=$?
check "FIFO 정지 기록에도 stop이 제때 끝나고 세 대에 stop.sh가 닿는다(rc $rc, 124면 막힘, stop.sh $(called)대)" \
  "$([ $rc = 1 ] && [ "$(called)" = 3 ] && echo 0 || echo 1)"

# 26. 정지 기록 자리가 심볼릭 링크면(보통 파일을 가리켜도) 덧붙이지 않고 실패로 알리며 바로 내린다
setup
for d in $(logs_of); do : > "$d/real_target"; ln -s real_target "$d/estop.log"; done
trun 8 stop > "$root/out" 2>&1; rc=$?
grown=$(cat "$root"/robot-*/nav2fleet_real/logs/real_target 2>/dev/null | wc -c)   # 줄바꿈 없이 덧붙어도 잡게 바이트로 센다
check "심볼릭 링크 정지 기록에는 덧붙이지 않고 알린다(rc $rc, 대상 $grown바이트, stop.sh $(called)대)"   "$([ $rc = 1 ] && [ "$grown" = 0 ] && [ "$(called)" = 3 ] && echo 0 || echo 1)"

# 27. 정지의 잠금 기다리기가 시간 초과로 실패하면 stop은 0이 아닌 값으로 돌아오지만 첫 stop.sh는 이미 닿았다
setup
FAKE_FLOCK_FAIL=1 run stop > "$root/out" 2>&1; rc=$?
check "잠금 시간 초과면 stop이 실패로 돌아온다(rc $rc, stop.sh $(called)대)" "$([ $rc != 0 ] && [ "$(called)" -ge 3 ] && echo 0 || echo 1)"

# 28. 정지 기록 끝에 줄바꿈 없는 줄(쓰다 끊긴 줄)이 있어도 새 정지 시각이 그 줄에 붙지 않는다:
#     정지보다 먼저 불렀지만 늦게 닿은 시작은 출발하지 않고, 끊긴 줄은 그대로 남는다
for part in x 17; do
  setup
  for d in $(logs_of); do printf %s "$part" > "$d/estop.log"; done
  PARALLEL=1 FAKE_START_ARRIVE=1.5 run start t28 > "$root/out28" 2>&1 & sp=$!
  sleep 0.3; st=$(date +%s.%N); run stop > /dev/null 2>&1; src=$?
  wait $sp; rc=$?; l=$(late "$st")
  kept=$(for d in $(logs_of); do head -n 1 "$d/estop.log"; done | grep -cxF "$part")
  check "끊긴 줄($part) 뒤 정지에도 늦게 닿은 시작이 출발 안 함(정지 뒤 출발 $l대, start rc $rc, stop rc $src, 끊긴 줄 그대로 $kept대)" \
    "$([ "$l" = 0 ] && [ $rc != 0 ] && [ $src = 0 ] && none_started && [ "$kept" = 3 ] \
       && [ "$(grep -c '출발하지 않음' "$root/out28")" = 3 ] && echo 0 || echo 1)"
done

# 29. 읽는 쪽은 빈 줄을 견딘다: 빈 줄 사이에 새 정지 기록이 있으면 출발하지 않고, 옛 기록뿐이면 출발한다
setup
for d in $(logs_of); do printf '\n\n4000000000000000000\n\n' > "$d/estop.log"; done
PARALLEL=1 run start t29a > "$root/out" 2>&1; rc=$?
check "빈 줄 사이의 새 정지 기록에 출발 안 함(rc $rc)" \
  "$([ $rc != 0 ] && none_started && [ "$(grep -c '출발하지 않음' "$root/out")" = 3 ] && echo 0 || echo 1)"
setup
for d in $(logs_of); do printf '\n1\n\n' > "$d/estop.log"; done
run start t29b > /dev/null 2>&1; rc=$?
check "빈 줄과 옛 정지 기록뿐이면 출발한다(rc $rc)" "$([ $rc = 0 ] && ! none_started && echo 0 || echo 1)"
run stop > /dev/null 2>&1

# 30. 정지 기록의 마지막 줄이 이 시작 이후 시각이고 줄바꿈이 없어도 읽어서 출발하지 않는다
setup
for d in $(logs_of); do printf '1\n4000000000000000000' > "$d/estop.log"; done
PARALLEL=1 run start t30 > "$root/out" 2>&1; rc=$?
check "줄바꿈 없는 마지막 줄의 새 정지 기록에 출발 안 함(rc $rc)" \
  "$([ $rc != 0 ] && none_started && [ "$(grep -c '출발하지 않음' "$root/out")" = 3 ] && echo 0 || echo 1)"
run stop > /dev/null 2>&1

# 25. start.sh가 실패하면 올라온 것을 내리고(stop.sh) 실패로 끝난다
setup; touch "$k2/fail_start"
run start t25 > "$root/out" 2>&1; rc=$?
check "start.sh 실패 뒤 그 로봇의 stop.sh · bag 정지가 불리고 띄운 것이 정리된다(rc $rc)"   "$([ $rc != 0 ] && [ -e "$k2/logs/stop_called" ] && [ -e "$k2/logs/bag_stop_called" ] && [ ! -e "$k2/logs/started" ] && echo 0 || echo 1)"
run stop > /dev/null 2>&1

# 31. 기본 start는 한 대씩: 청소 pode2(P-1) → pode1 → pode3, 앞 로봇이 IDLE이 된 뒤에 다음을 켠다(pode2는 처음에 STARTING)
setup; echo STARTING > "$root/state_pode2"
( sleep 1; echo IDLE > "$root/state_pode2" ) > /dev/null 2>&1 &
run start t31 > "$root/out" 2>&1; rc=$?
got=$(grep -E '^(start|idle) ' "$root/order" | uniq | tr '\n' ',')
check "start가 한 대씩 IDLE을 기다려 순서대로 켠다(rc $rc, $got)" \
  "$([ $rc = 0 ] && [ "$got" = 'start pode2,idle pode2,start pode1,idle pode1,start pode3,idle pode3,' ] && echo 0 || echo 1)"
run stop > /dev/null 2>&1

# 32. 앞 로봇이 시간 안에 IDLE이 안 되면 뒤 로봇은 켜지 않고 0이 아닌 값으로 끝나며, 켠 로봇은 그대로 둔다
setup; echo STARTING > "$root/state_pode2"
IDLE_TIMEOUT=2 run start t32 > "$root/out" 2>&1; rc=$?
check "IDLE 시간 초과면 뒤 로봇을 안 켜고 실패하며 앞 로봇은 그대로(rc $rc)" \
  "$([ $rc != 0 ] && [ -e "$k2/logs/started" ] && [ ! -e "$k1/logs/started" ] && [ ! -e "$root/robot-c/nav2fleet_real/logs/started" ] \
     && grep -q '그대로' "$root/out" && echo 0 || echo 1)"
run stop > /dev/null 2>&1

# 33. 순서 대기 중 stop하면 남은 로봇은 켜지지 않는다(앞 로봇이 나중에 IDLE이 되어도)
setup; echo STARTING > "$root/state_pode2"
IDLE_TIMEOUT=20 run start t33 > "$root/out33" 2>&1 & sp=$!
sleep 1.5; run stop > /dev/null 2>&1; src=$?
echo IDLE > "$root/state_pode2"; wait $sp; rc=$?
check "순서 대기 중 비상 정지 뒤 남은 로봇은 안 켬(start rc $rc, stop rc $src)" \
  "$([ $rc != 0 ] && [ $src = 0 ] && none_started && ! grep -q 'start pode1' "$root/order" && echo 0 || echo 1)"
run stop > /dev/null 2>&1

# 34. 한 대씩 켤 때 ros2가 없으면(pc_env.sh를 안 한 터미널) 아무 로봇도 켜지 않고 바로 2로 끝난다
setup; mkdir -p "$root/bin_noros"; ln -sf "$root/bin/ssh" "$root/bin_noros/ssh"
PATH="$root/bin_noros:/usr/bin:/bin" FAKE_ROOT="$root" CONF=/dev/null HOSTS="$ALL" IDLE_POLL=0.2 IDLE_TIMEOUT=2 bash "$target" start t34 > "$root/out" 2>&1; rc=$?
check "ros2가 없으면 켜기 전에 멈춘다(rc $rc)" \
  "$([ $rc = 2 ] && none_started && [ ! -e "$root/order" ] && grep -q 'pc_env.sh' "$root/out" && echo 0 || echo 1)"
run stop > /dev/null 2>&1

# 35. 앞 로봇의 정지 기록을 확인하는 ssh가 실패하면(기록이 있는지 모름) 다음 로봇을 켜지 않는다
setup
mkdir -p "$root/bin35"; ln -sf "$root/bin/ros2" "$root/bin35/ros2"
cat > "$root/bin35/ssh" <<'EOS'
#!/usr/bin/env bash
host=${*: -2:1}; cmd=${*: -1}; h=${host#pinky@}
# pode2(robot-b)가 IDLE이 된 뒤의 정지 기록 확인만 실패시킨다(시작 · 정지 명령은 start.gate를 쓴다)
if [ "$h" = robot-b ] && [[ $cmd == *estop.log* ]] && [[ $cmd != *start.gate* ]] && grep -q 'idle pode2' "$FAKE_ROOT/order" 2>/dev/null; then
  echo "estop_check_failed $h" >> "$FAKE_ROOT/order"; echo "ssh: connect to host $h: Connection timed out" >&2; exit 255; fi
HOME="$FAKE_ROOT/$h" exec env -u DISCOVERY_SERVER -u NET_DOMAIN -u LOC_TRUST bash -c "$cmd"
EOS
chmod +x "$root/bin35/ssh"
PATH="$root/bin35:$PATH" FAKE_ROOT="$root" CONF=/dev/null HOSTS="$ALL" IDLE_POLL=0.2 IDLE_TIMEOUT=5 bash "$target" start t35 > "$root/out" 2>&1; rc=$?
check "정지 기록 확인 ssh가 실패하면 다음 로봇을 안 켬(rc $rc)" \
  "$([ $rc != 0 ] && [ -e "$k2/logs/started" ] && [ ! -e "$k1/logs/started" ] && ! grep -q 'start pode1' "$root/order" \
     && grep -q '^idle pode2' "$root/order" && grep -q '^estop_check_failed robot-b' "$root/order" && echo 0 || echo 1)"
run stop > /dev/null 2>&1

# 36. 앞 로봇의 logs 폴더를 읽을 수 없으면(정지 기록이 있는지 모름) 다음 로봇을 켜지 않는다
setup; echo STARTING > "$root/state_pode2"
( sleep 1; chmod 000 "$k2/logs"; echo IDLE > "$root/state_pode2" ) > /dev/null 2>&1 &
IDLE_TIMEOUT=8 run start t36 > "$root/out" 2>&1; rc=$?
chmod 755 "$k2/logs"
check "앞 로봇 logs를 읽지 못하면 다음 로봇을 안 켬(rc $rc)" \
  "$([ $rc != 0 ] && grep -q '^idle pode2' "$root/order" && ! grep -q 'start pode1' "$root/order" && echo 0 || echo 1)"
run stop > /dev/null 2>&1

# 37. 앞 로봇에 이 시작 뒤의 정지 기록이 있으면(다음 로봇에는 정지가 닿지 않았어도) 다음 로봇을 켜지 않는다
setup; echo STARTING > "$root/state_pode2"
( sleep 1; printf '\n%s\n' "$(date +%s%N)" >> "$k2/logs/estop.log"; echo IDLE > "$root/state_pode2" ) > /dev/null 2>&1 &
IDLE_TIMEOUT=8 run start t37 > "$root/out" 2>&1; rc=$?
check "앞 로봇의 새 정지 기록을 보면 다음 로봇을 안 켬(rc $rc)" \
  "$([ $rc != 0 ] && grep -q '^idle pode2' "$root/order" && ! grep -q 'start pode1' "$root/order" && grep -q '정지 기록이 있거나' "$root/out" && echo 0 || echo 1)"
run stop > /dev/null 2>&1

# 38. PARALLEL=1이면 예전처럼 동시에 켜고 상태를 보지 않는다(start.sh 1.5 s 셋이 겹쳐 3 s 안에 끝남)
setup
s0=$(date +%s%N); PARALLEL=1 FAKE_START_DELAY=1.5 run start t38 > "$root/out" 2>&1; rc=$?; ms=$(( ($(date +%s%N) - s0) / 1000000 ))
check "PARALLEL=1은 세 대를 상태 확인 없이 동시에 켠다(rc $rc, ${ms} ms)" \
  "$([ $rc = 0 ] && [ "$(grep -c '^start ' "$root/order")" = 3 ] && ! grep -q '^idle ' "$root/order" && [ "$ms" -lt 3000 ] && echo 0 || echo 1)"
run stop > /dev/null 2>&1

# 39. 앞 로봇의 정지 기록이 보통 파일이 아니거나 열리지 않으면(디렉터리 · FIFO · 권한 없음) 다음 로봇을 켜지 않는다(막히지도 않는다)
for kind in dir fifo noperm; do
  [ $kind = noperm ] && [ "$(id -u)" = 0 ] && continue
  setup; echo STARTING > "$root/state_pode2"
  ( sleep 1; case $kind in dir) mkdir "$k2/logs/estop.log" ;; fifo) mkfifo "$k2/logs/estop.log" ;; noperm) : > "$k2/logs/estop.log"; chmod 000 "$k2/logs/estop.log" ;; esac
    echo IDLE > "$root/state_pode2" ) > /dev/null 2>&1 &
  IDLE_TIMEOUT=8 trun 20 start t39 > "$root/out" 2>&1; rc=$?
  check "앞 로봇 정지 기록이 $kind면 다음 로봇을 안 켬(rc $rc, 124면 막힘)" \
    "$([ $rc != 0 ] && [ $rc != 124 ] && grep -q '^idle pode2' "$root/order" && ! grep -q 'start pode1' "$root/order" && grep -q '정지 기록이 있거나' "$root/out" && echo 0 || echo 1)"
  chmod -R u+rwx "$k2/logs" 2>/dev/null; rm -rf "$k2/logs/estop.log"
  run stop > /dev/null 2>&1
done

# 40. 정지가 첫 로봇에만 닿아도(둘째 로봇이 켜진 뒤) 셋째 로봇은 켜지 않는다: 켠 로봇을 모두 본다
setup; echo STARTING > "$root/state_pode1"
( for _ in $(seq 50); do grep -q 'start pode1' "$root/order" 2>/dev/null && break; sleep 0.1; done
  printf '\n%s' "$(date +%s%N)" >> "$k2/logs/estop.log"; echo IDLE > "$root/state_pode1" ) > /dev/null 2>&1 &
IDLE_TIMEOUT=8 run start t40 > "$root/out" 2>&1; rc=$?
check "첫 로봇에만 남은 새 정지 기록(줄바꿈 없음)에도 셋째 로봇을 안 켬(rc $rc)" \
  "$([ $rc != 0 ] && grep -q '^idle pode1' "$root/order" && ! grep -q 'start pode3' "$root/order" && grep -q 'pode2에 이 시작 뒤의 정지 기록' "$root/out" && echo 0 || echo 1)"
run stop > /dev/null 2>&1

# 41~43. LOC_TRUST: 0이면 로봇 start.sh 명령에 LOC_TRUST=0을 붙이고, 없으면 붙이지 않는다. 그 밖의 값은 아무 로봇도 켜지 않는다
lt() { local h out=; for h in "${H[@]}"; do out+="$(cat "$root/$h/nav2fleet_real/logs/loc_trust" 2>/dev/null || echo none) "; done; echo "${out% }"; }
setup; run start t41 > "$root/out" 2>&1; rc=$?
check "LOC_TRUST가 없으면 로봇에 넘기지 않는다(rc $rc, $(lt))" "$([ $rc = 0 ] && [ "$(lt)" = "unset unset unset" ] && echo 0 || echo 1)"
run stop > /dev/null 2>&1
setup; LOC_TRUST=0 run start t42 > "$root/out" 2>&1; rc=$?
check "LOC_TRUST=0을 세 로봇 start.sh에 넘긴다(한 대씩, rc $rc, $(lt))" "$([ $rc = 0 ] && [ "$(lt)" = "0 0 0" ] && echo 0 || echo 1)"
run stop > /dev/null 2>&1
setup; PARALLEL=1 LOC_TRUST=0 run start t42b > "$root/out" 2>&1; rc=$?
check "LOC_TRUST=0을 세 로봇 start.sh에 넘긴다(PARALLEL=1, rc $rc, $(lt))" "$([ $rc = 0 ] && [ "$(lt)" = "0 0 0" ] && echo 0 || echo 1)"
run stop > /dev/null 2>&1
for bad in yes 2 false " 0"; do
  setup; LOC_TRUST=$bad run start t43 > "$root/out" 2>&1; rc=$?
  check "잘못된 LOC_TRUST('$bad')는 아무 로봇도 켜지 않는다(rc $rc)" "$([ $rc = 2 ] && none_started && echo 0 || echo 1)"
done
# 설정 파일의 LOC_TRUST보다 명령행이 앞선다(conf.sh: 환경에 준 값이 이긴다)
printf 'LOC_TRUST=1\n' > "$root/lt.conf"
setup; LOC_TRUST=0 PATH="$root/bin:$PATH" FAKE_ROOT="$root" CONF="$root/lt.conf" HOSTS="$ALL" IDLE_POLL=0.2 bash "$target" start t43c > "$root/out" 2>&1; rc=$?
check "설정 파일 LOC_TRUST=1보다 명령행 LOC_TRUST=0이 앞선다(rc $rc, $(lt))" "$([ $rc = 0 ] && [ "$(lt)" = "0 0 0" ] && echo 0 || echo 1)"
run stop > /dev/null 2>&1
setup; LOC_TRUST=yes run stop > /dev/null 2>&1; rc=$?
check "LOC_TRUST가 틀려도 stop은 세 대에 닿는다(rc $rc, stop.sh $(called)대)" "$([ $rc = 0 ] && [ "$(called)" = 3 ] && echo 0 || echo 1)"

repo_yaml=$(readlink -f "$here/../../..")/pc/fleet_core/fleet_core/data/fleet_params.yaml
# 44~51. 주행 스위치(NAV_CTL · NAV_PLANNER · LOCAL_INFLATION): 운반 로봇 start.sh에만 붙고, 청소 로봇은 CLEANER_NAV=1일 때만(NAV_PLANNER는 그때도 안 붙음)
nav() { local h out=; for h in "${H[@]}"; do out+="$(cat "$root/$h/nav2fleet_real/logs/nav" 2>/dev/null || echo none)|"; done; echo "$out"; }
setup; run start t44 > "$root/out" 2>&1; rc=$?
check "주행 스위치가 없으면 로봇에 넘기지 않는다(rc $rc, $(nav))" \
  "$([ $rc = 0 ] && [ "$(nav)" = "unset unset unset|unset unset unset|unset unset unset|" ] && echo 0 || echo 1)"
run stop > /dev/null 2>&1
setup; NAV_CTL=a3g NAV_PLANNER=smac2d LOCAL_INFLATION=100,0.0875 run start t45 > "$root/out" 2>&1; rc=$?
check "주행 스위치는 운반 로봇(pode1 · pode3)에만 넘긴다(rc $rc, $(nav))" \
  "$([ $rc = 0 ] && [ "$(nav)" = "a3g smac2d 100,0.0875|unset unset unset|a3g smac2d 100,0.0875|" ] \
     && grep -q 'pode1 시작 (NAV_CTL=a3g NAV_PLANNER=smac2d LOCAL_INFLATION=100,0.0875)' "$root/out" \
     && grep -q '주행 스위치: NAV_CTL=a3g NAV_PLANNER=smac2d LOCAL_INFLATION=100,0.0875, 청소 로봇 pode2 안 받음' "$root/out" && echo 0 || echo 1)"
run stop > /dev/null 2>&1
setup; PARALLEL=1 CLEANER_NAV=1 NAV_CTL=rpp run start t46 > "$root/out" 2>&1; rc=$?
check "CLEANER_NAV=1이면 청소 로봇도 받는다(PARALLEL=1, rc $rc, $(nav))" \
  "$([ $rc = 0 ] && [ "$(nav)" = "rpp unset unset|rpp unset unset|rpp unset unset|" ] && echo 0 || echo 1)"
run stop > /dev/null 2>&1
setup; CLEANER_NAV=1 NAV_CTL=a3g NAV_PLANNER=smac2d run start t46b > "$root/out" 2>&1; rc=$?
check "CLEANER_NAV=1이어도 계획기(NAV_PLANNER)는 운반 로봇에만 넘긴다(rc $rc, $(nav))" \
  "$([ $rc = 0 ] && [ "$(nav)" = "a3g smac2d unset|a3g unset unset|a3g smac2d unset|" ] \
     && grep -q '청소 로봇 pode2 같이 받음(CLEANER_NAV=1, NAV_PLANNER는 빼고)' "$root/out" \
     && ! grep -q 'pode2 시작 (.*NAV_PLANNER' "$root/out" && echo 0 || echo 1)"
run stop > /dev/null 2>&1
# 청소 로봇이 pode3이고 세 대를 동시에 켜도 같다. 청소 로봇의 start.sh가 NAV_PLANNER를 몰라도 사전 확인에 걸리지 않는다
setup; sed -i 's/NAV_PLANNER/NAV_X/g' "$root/robot-c/nav2fleet_real/start.sh"
PARALLEL=1 CLEANER=pode3 CLEANER_NAV=1 NAV_CTL=a3g NAV_PLANNER=smac2d run start t46c > "$root/out" 2>&1; rc=$?
check "청소 로봇 pode3 · PARALLEL=1: 계획기는 운반 로봇에만 넘긴다(rc $rc, $(nav))" \
  "$([ $rc = 0 ] && [ "$(nav)" = "a3g smac2d unset|a3g smac2d unset|a3g unset unset|" ] && echo 0 || echo 1)"
CLEANER=pode3 run stop > /dev/null 2>&1
setup; CLEANER=pode3 NAV_CTL=a3h1 run start t47 > "$root/out" 2>&1; rc=$?
check "CLEANER=pode3이면 pode3이 빠진다(rc $rc, $(nav))" \
  "$([ $rc = 0 ] && [ "$(nav)" = "a3h1 unset unset|a3h1 unset unset|unset unset unset|" ] && echo 0 || echo 1)"
CLEANER=pode3 run stop > /dev/null 2>&1
# NAV_CTL=tb(감속 회전 20° 2제곱, 사용자 12-13 15:40)도 운반 로봇에 그대로 넘긴다
setup; NAV_CTL=tb run start t47b > "$root/out" 2>&1; rc=$?
check "NAV_CTL=tb도 운반 로봇에만 넘긴다(rc $rc, $(nav))" \
  "$([ $rc = 0 ] && [ "$(nav)" = "tb unset unset|unset unset unset|tb unset unset|" ] && echo 0 || echo 1)"
run stop > /dev/null 2>&1
for bad in "NAV_CTL=dwb" "NAV_CTL=A3G" "NAV_CTL=TB" "NAV_PLANNER=astar" "LOCAL_INFLATION=100" "LOCAL_INFLATION=a,b" \
    "LOCAL_INFLATION=100,0.1;touch_x" "LOCAL_INFLATION=100,0.1 " "CLEANER_NAV=yes" "KEEP_TIMED=yes"; do
  setup; rm -f "$root"/ssh_log.*
  env "$bad" FAKE_LOG="$root/ssh_log" PATH="$root/bin:$PATH" FAKE_ROOT="$root" CONF=/dev/null HOSTS="$ALL" IDLE_POLL=0.2 \
    bash "$target" start t48 > "$root/out" 2>&1; rc=$?
  check "잘못된 값($bad)은 ssh 없이 2로 끝난다(rc $rc)" \
    "$([ $rc = 2 ] && none_started && ! ls "$root"/ssh_log.* > /dev/null 2>&1 && echo 0 || echo 1)"
done
# 길 유지 시간 조건(KEEP_TIMED, 기본 꺼짐): 운반 로봇에 붙고, 길 유지를 끈 청소 로봇에는 붙지 않는다
kt() { local h out=; for h in "${H[@]}"; do out+="$(cat "$root/$h/nav2fleet_real/logs/keep_timed" 2>/dev/null || echo none) "; done; echo "${out% }"; }
for case in "|unset unset unset" "KEEP_TIMED=0|unset unset unset" "KEEP_TIMED=1|1 unset 1" \
    "KEEP_TIMED=1 CLEANER_NAV=1|1 unset 1" "KEEP_TIMED=1 CLEANER_NAV=1 CLEANER_PLAN_KEEP=1|1 1 1"; do
  setup; env ${case%%|*} PATH="$root/bin:$PATH" FAKE_ROOT="$root" CONF=/dev/null HOSTS="$ALL" IDLE_POLL=0.2 \
    bash "$target" start t48k > "$root/out" 2>&1; rc=$?
  lab=${case%%|*}
  said=0; [[ $lab == *KEEP_TIMED=1* ]] && { grep -q '^길 유지 시간 조건: KEEP_TIMED=1' "$root/out" || said=1; }
  check "${lab:-스위치 없음}: 시간 조건은 ${case#*|}(rc $rc, $(kt))" \
    "$([ $rc = 0 ] && [ "$(kt)" = "${case#*|}" ] && [ $said = 0 ] && echo 0 || echo 1)"
  run stop > /dev/null 2>&1
done
# 로봇의 start.sh가 그 스위치를 모르면(스위치 없는 묶음) 사전 확인에서 멈춰 어느 로봇도 켜지 않는다(먼저 켜는 청소 로봇도)
setup; sed -i 's/NAV_CTL/NAV_X/g' "$k1/start.sh"
NAV_CTL=a3g run start t49 > "$root/out" 2>&1; rc=$?
check "start.sh가 NAV_CTL을 모르면 아무 로봇도 켜지 않는다(rc $rc)" \
  "$([ $rc != 0 ] && none_started && ! ls "$root"/robot-*/nav2fleet_real/logs/bag_waiting > /dev/null 2>&1 \
     && grep -q '\[pode1\] 이 로봇의 start.sh는 NAV_CTL를 쓰지 않는다' "$root/out" && echo 0 || echo 1)"
run stop > /dev/null 2>&1
# PROFILE: 설정 파일 다음에 읽고(프로필이 앞섬), 명령행 환경 값이 둘보다 앞선다. 빈 값도 명령행 값이다
printf 'NAV_CTL=rpp\nNAV_PLANNER=smac2d\n' > "$root/p.conf"
printf 'NAV_CTL=a3g\nLOCAL_INFLATION=100,0.0875\n' > "$root/p.prof"
prun() { PATH="$root/bin:$PATH" FAKE_ROOT="$root" CONF="$root/p.conf" HOSTS="$ALL" IDLE_POLL=0.2 "$@"; }
setup; PROFILE="$root/p.prof" prun bash "$target" start t50 > "$root/out" 2>&1; rc=$?
check "프로필 값이 설정 파일 값보다 앞선다(rc $rc, $(nav))" \
  "$([ $rc = 0 ] && [ "$(nav)" = "a3g smac2d 100,0.0875|unset unset unset|a3g smac2d 100,0.0875|" ] && echo 0 || echo 1)"
run stop > /dev/null 2>&1
setup; NAV_CTL=rpp NAV_PLANNER= PROFILE="$root/p.prof" prun bash "$target" start t50b > "$root/out" 2>&1; rc=$?
check "명령행 값(빈 값 포함)이 프로필 · 설정 파일보다 앞선다(rc $rc, $(nav))" \
  "$([ $rc = 0 ] && [ "$(nav)" = "rpp unset 100,0.0875|unset unset unset|rpp unset 100,0.0875|" ] && echo 0 || echo 1)"
run stop > /dev/null 2>&1
setup; PROFILE="$root/no_such.conf" prun bash "$target" start t50c > "$root/out" 2>&1; rc=$?
check "없는 프로필 파일이면 2로 끝난다(rc $rc)" "$([ $rc = 2 ] && none_started && grep -q '프로필 파일이 없다' "$root/out" && echo 0 || echo 1)"
# 원호 키가 없는 트리(지금 main)에서는 프로필 그대로면 관제 params 확인이 거절하므로 아무 로봇도 켜지 않는다
if ! grep -q '^clean_edge_corner_radius_m:' "$repo_yaml"; then
  setup; rm -f "$root"/ssh_log.*; PROFILE="$here/demo_1214.conf" FAKE_LOG="$root/ssh_log" run start t50e > "$root/out" 2>&1; rc=$?
  check "원호 코드 없는 트리에서 demo_1214.conf는 로봇을 켜기 전에 거절(rc $rc)" \
    "$([ $rc = 2 ] && none_started && ! ls "$root"/ssh_log.* > /dev/null 2>&1 && grep -q '모서리 원호 코드가 없다' "$root/out" && echo 0 || echo 1)"
fi
setup; CLEAN_EDGE_EVERY= CLEAN_CORNER_R= CLEAN_DOCK= PROFILE="$here/demo_1214.conf" run start t50d > "$root/out" 2>&1; rc=$?
check "demo_1214.conf(원호 끔): 운반 로봇만 NAV_CTL=a3g(rc $rc, $(nav))" \
  "$([ $rc = 0 ] && [ "$(nav)" = "a3g unset unset|unset unset unset|a3g unset unset|" ] && echo 0 || echo 1)"
run stop > /dev/null 2>&1

# 52. 프로필 파일이 없어도 stop · status는 세 대에 닿는다(비상 정지). start만 거절한다
setup; PROFILE=/nonexistent/p.conf run stop > "$root/out" 2>&1; rc=$?
check "없는 프로필에도 stop이 세 대에 닿는다(rc $rc, stop.sh $(called)대)" "$([ $rc = 0 ] && [ "$(called)" = 3 ] && echo 0 || echo 1)"
printf 'NAV_CTL=a3g\nthis is not shell (\n' > "$root/bad.prof"
setup; PROFILE="$root/bad.prof" run stop > "$root/out" 2>&1; rc=$?
check "틀린 프로필에도 stop이 세 대에 닿는다(rc $rc, stop.sh $(called)대)" "$([ $rc = 0 ] && [ "$(called)" = 3 ] && echo 0 || echo 1)"
PROFILE=/nonexistent/p.conf run status > "$root/out" 2>&1; rc=$?
check "없는 프로필에도 status를 본다(rc $rc)" "$([ $rc = 0 ] && [ "$(grep -c 'launch 없음' "$root/out")" = 3 ] && echo 0 || echo 1)"
setup; PROFILE="$root/bad.prof" run start t52 > "$root/out" 2>&1; rc=$?
check "틀린 프로필이면 start는 2(rc $rc)" "$([ $rc = 2 ] && none_started && echo 0 || echo 1)"

# 53. 주행 스위치 사전 확인: 한 대라도 start.sh에 그 스위치가 없으면 아무 로봇도 켜지 않는다(청소 로봇이 먼저 켜지지 않음)
for pv in "" 1; do
  setup; sed -i 's/NAV_CTL/NAV_X/g' "$root/robot-c/nav2fleet_real/start.sh"
  PARALLEL=$pv NAV_CTL=a3g run start t53 > "$root/out" 2>&1; rc=$?
  check "셋째 로봇 start.sh에 NAV_CTL이 없으면 아무 로봇도 안 켬(PARALLEL='$pv', rc $rc)" \
    "$([ $rc != 0 ] && none_started && ! ls "$root"/robot-*/nav2fleet_real/logs/bag_waiting > /dev/null 2>&1 \
       && grep -q 'start.sh는 NAV_CTL를 쓰지 않는다' "$root/out" && echo 0 || echo 1)"
  run stop > /dev/null 2>&1
done
# 54. 주석에만 이름이 있으면(변수로 쓰지 않으면) 스위치가 없는 것으로 본다
setup; sed -i 's/NAV_CTL/NAV_X/g' "$k1/start.sh"; echo '# NAV_CTL=a3g 이면 a3g controller' >> "$k1/start.sh"
NAV_CTL=a3g run start t54 > "$root/out" 2>&1; rc=$?
check "주석에만 NAV_CTL이 있으면 거절하고 아무 로봇도 안 켬(rc $rc)" "$([ $rc != 0 ] && none_started && echo 0 || echo 1)"
run stop > /dev/null 2>&1
# 55. 관제 params 사전 확인: fleet.sh가 거절할 키면 ssh 없이 아무 로봇도 켜지 않는다
for bad in "FAKE_ARMS=arm_left" "DOCK_FRONT=true" "CLEAN_EDGE_EVERY=01" "CLEAN_CORNER_R=0.2"; do
  setup; rm -f "$root"/ssh_log.*
  env "$bad" FAKE_LOG="$root/ssh_log" PATH="$root/bin:$PATH" FAKE_ROOT="$root" CONF=/dev/null HOSTS="$ALL" IDLE_POLL=0.2 \
    bash "$target" start t55 > "$root/out" 2>&1; rc=$?
  check "관제 params가 거절할 값($bad)이면 ssh 없이 2(rc $rc)" \
    "$([ $rc = 2 ] && none_started && ! ls "$root"/ssh_log.* > /dev/null 2>&1 && echo 0 || echo 1)"
done
# 56. 명령행 값은 설정 · 프로필에 적힌 어떤 키보다 앞선다(PARALLEL · IDLE_TIMEOUT 등)
printf 'PARALLEL=1\n' > "$root/par.prof"
setup; PARALLEL=0 PROFILE="$root/par.prof" run start t56 > "$root/out" 2>&1; rc=$?
check "명령행 PARALLEL=0이 프로필 PARALLEL=1보다 앞선다(한 대씩, rc $rc)" \
  "$([ $rc = 0 ] && grep -q '^idle pode2' "$root/order" && echo 0 || echo 1)"
run stop > /dev/null 2>&1

# 57. 한 줄에 여러 대입이 있어도(export OTHER=x PARALLEL=1) 명령행 값이 앞선다
printf 'export OTHER_X=x PARALLEL=1\n' > "$root/par2.prof"
setup; PARALLEL=0 PROFILE="$root/par2.prof" run start t57 > "$root/out" 2>&1; rc=$?
check "한 줄 여러 대입 프로필에도 명령행 PARALLEL=0이 앞선다(한 대씩, rc $rc)" \
  "$([ $rc = 0 ] && grep -q '^idle pode2' "$root/order" && echo 0 || echo 1)"
run stop > /dev/null 2>&1
# 58. stop · status는 프로필을 읽지 않는다: 주소는 설정 파일(환경 HOSTS 없음)에서 오고, 프로필이 HOSTS를 바꾼 뒤 깨져도
#     (문법 오류 · set -u에서 없는 변수) stop은 세 대에 닿는다
printf 'HOSTS="%s"\n' "$ALL" > "$root/h.conf"
printf 'HOSTS=bad\nthis is not shell (\n' > "$root/hbad1.prof"
printf 'HOSTS=bad\nNAV_CTL=$NO_SUCH_VAR_58\n' > "$root/hbad2.prof"
for pf in hbad1 hbad2; do
  setup
  env -u HOSTS PATH="$root/bin:$PATH" FAKE_ROOT="$root" CONF="$root/h.conf" PROFILE="$root/$pf.prof" bash "$target" stop > "$root/out" 2>&1; rc=$?
  check "프로필($pf)이 HOSTS를 바꾸고 깨져도 stop은 세 대에 닿는다(rc $rc, stop.sh $(called)대)" \
    "$([ $rc = 0 ] && [ "$(called)" = 3 ] && echo 0 || echo 1)"
  env -u HOSTS PATH="$root/bin:$PATH" FAKE_ROOT="$root" CONF="$root/h.conf" PROFILE="$root/$pf.prof" bash "$target" status > "$root/out" 2>&1; rc=$?
  check "프로필($pf)이 깨져도 status는 세 대를 본다(rc $rc)" "$([ $rc = 0 ] && [ "$(grep -c 'launch 없음' "$root/out")" = 3 ] && echo 0 || echo 1)"
  setup
  env -u HOSTS PATH="$root/bin:$PATH" FAKE_ROOT="$root" CONF="$root/h.conf" PROFILE="$root/$pf.prof" IDLE_POLL=0.2 bash "$target" start t58 > "$root/out" 2>&1; rc=$?
  check "프로필($pf)이 깨지면 start는 아무 로봇도 켜지 않는다(rc $rc)" "$([ $rc != 0 ] && none_started && echo 0 || echo 1)"
done
# 59. 설정 파일의 줄 끝 주석에 읽기 전용 셸 변수 이름이 "NAME=" 꼴로 있어도(BASHOPTS · UID) stop은 세 대에 닿는다
printf 'HOSTS="%s"   # BASHOPTS=x UID=0\n' "$ALL" > "$root/ro.conf"
setup
env -u HOSTS PATH="$root/bin:$PATH" FAKE_ROOT="$root" CONF="$root/ro.conf" bash "$target" stop > "$root/out" 2>&1; rc=$?
check "설정 파일 주석의 읽기 전용 이름(BASHOPTS=)에도 stop은 세 대에 닿는다(rc $rc, stop.sh $(called)대)" \
  "$([ $rc = 0 ] && [ "$(called)" = 3 ] && echo 0 || echo 1)"

# 60~63. 청소 로봇은 길 유지(PLAN_KEEP)를 끈다(12-12 사용자 결정): 그 로봇 start.sh 명령에만 PLAN_KEEP=0.
# CLEANER_PLAN_KEEP=1이면 붙이지 않는다. 그 밖의 값은 아무 로봇도 켜지 않는다
pk() { local h out=; for h in "${H[@]}"; do out+="$(cat "$root/$h/nav2fleet_real/logs/plan_keep" 2>/dev/null || echo none) "; done; echo "${out% }"; }
setup; PLAN_KEEP=1 run start t60 > "$root/out" 2>&1; rc=$?
check "기본(청소 pode2)은 청소 로봇에만 PLAN_KEEP=0, PC의 PLAN_KEEP는 안 넘어감(rc $rc, $(pk))" "$([ $rc = 0 ] && [ "$(pk)" = "unset 0 unset" ] && echo 0 || echo 1)"
run stop > /dev/null 2>&1
setup; CLEANER=pode3 run start t60b > "$root/out" 2>&1; rc=$?
check "CLEANER=pode3이면 pode3에만 PLAN_KEEP=0(rc $rc, $(pk))" "$([ $rc = 0 ] && [ "$(pk)" = "unset unset 0" ] && echo 0 || echo 1)"
CLEANER=pode3 run stop > /dev/null 2>&1
setup; PARALLEL=1 CLEANER_PLAN_KEEP=0 run start t61 > "$root/out" 2>&1; rc=$?
check "PARALLEL=1 · CLEANER_PLAN_KEEP=0도 청소 로봇에만 PLAN_KEEP=0(rc $rc, $(pk))" "$([ $rc = 0 ] && [ "$(pk)" = "unset 0 unset" ] && echo 0 || echo 1)"
run stop > /dev/null 2>&1
setup; CLEANER_PLAN_KEEP=1 run start t62 > "$root/out" 2>&1; rc=$?
check "CLEANER_PLAN_KEEP=1이면 어느 로봇에도 PLAN_KEEP를 넘기지 않는다(rc $rc, $(pk))" "$([ $rc = 0 ] && [ "$(pk)" = "unset unset unset" ] && echo 0 || echo 1)"
run stop > /dev/null 2>&1
for bad in yes 2 false " 0"; do
  setup; CLEANER_PLAN_KEEP=$bad run start t63 > "$root/out" 2>&1; rc=$?
  check "잘못된 CLEANER_PLAN_KEEP('$bad')는 아무 로봇도 켜지 않는다(rc $rc)" "$([ $rc = 2 ] && none_started && echo 0 || echo 1)"
done

# 51. 앞뒤 비교: 새 키를 주지 않으면 로봇에 보내는 원격 명령이 BASE_REV의 robots.sh와 같다(시각 T0만 지움).
#     단 청소 로봇(기본 pode2 = robot-b)의 start.sh 명령에는 기본으로 "PLAN_KEEP=0 "이 붙는다(60~63, 12-12 사용자 결정).
#     그 한 토막만 지운 뒤 같아야 하고, 그 토막은 청소 로봇 명령에만 있어야 한다
BASE_REV=${BASE_REV:-}   # 앞뒤 비교는 줄 때만(예: BASE_REV=a3b81e005, 시연 프로필을 넣기 전 main)
repo0=$(git -C "$here" rev-parse --show-toplevel)
if [ -n "$BASE_REV" ] && git -C "$repo0" cat-file -e "$BASE_REV:tools/real_pode/transport_cleaner/robots.sh" 2>/dev/null; then
  mkdir -p "$root/old"
  for f in robots.sh conf.sh; do git -C "$repo0" show "$BASE_REV:tools/real_pode/transport_cleaner/$f" > "$root/old/$f"; done
  for m in seq par; do
    for side in old new; do
      t=$target; [ $side = old ] && t=$root/old/robots.sh
      setup; rm -f "$root"/cmd_$side.*
      if [ $m = par ]; then pv=1; else pv=; fi
      PARALLEL=$pv FAKE_LOG="$root/cmd_$side" PATH="$root/bin:$PATH" FAKE_ROOT="$root" CONF=/dev/null HOSTS="$ALL" IDLE_POLL=0.2 \
        bash "$t" start t51 > /dev/null 2>&1
      FAKE_LOG="$root/cmd_$side" PATH="$root/bin:$PATH" FAKE_ROOT="$root" CONF=/dev/null HOSTS="$ALL" bash "$t" stop > /dev/null 2>&1
    done
    same=0
    for h in "${H[@]}"; do
      cmp -s <(sed -E 's/[0-9]{18,19}/T0/g' "$root/cmd_old.$h") \
        <(sed -E 's/[0-9]{18,19}/T0/g; s/PLAN_KEEP=0 DOCK_STUB=1 /DOCK_STUB=1 /' "$root/cmd_new.$h") || same=1
      n=$(grep -c 'PLAN_KEEP=0 DOCK_STUB=1 ' "$root/cmd_new.$h")
      if [ "$h" = robot-b ]; then [ "$n" = 1 ] || same=1; else [ "$n" = 0 ] || same=1; fi
      ! grep -q 'PLAN_KEEP' "$root/cmd_old.$h" || same=1
      [ -s "$root/cmd_new.$h" ] || same=1
    done
    check "새 키 없이는 원격 명령이 $BASE_REV와 같다(청소 로봇의 PLAN_KEEP=0 한 토막만 다름, $m, start · stop, ssh $(cat "$root"/cmd_new.* | grep -c '^---$')번)" "$same"
  done
else
  echo "건너뜀: 앞뒤 비교(BASE_REV가 없거나 이 저장소에 없음: '$BASE_REV'. BASE_REV=<커밋>을 주면 그 커밋의 robots.sh와 비교)"
fi

# 60. 로봇 둘(운반 1 + 청소 1, 12-14): 청소 로봇은 P-1, 다른 하나는 P-2. 두 대 이름만 받고 셋째 로봇에는 닿지 않는다
TWO="pode2=pinky@robot-b pode3=pinky@robot-c"
setup
FAKE_HOSTS=$TWO run start t60 > "$root/out" 2>&1; rc=$?
FAKE_HOSTS=$TWO run status > "$root/out_s" 2>&1; src=$?
FAKE_HOSTS=$TWO run stop > /dev/null 2>&1; trc=$?
check "로봇 둘 시작 자리 · 이름 · 순서(rc $rc/$src/$trc)" "$([ $rc = 0 ] && [ $src = 0 ] && [ $trc = 0 ] \
  && [ "$(args robot-b)" = "pode2 0.12 0.10 1.5708 pode2,pode3 1" ] \
  && [ "$(args robot-c)" = "pode3 0.38 0.10 1.5708 pode2,pode3 1" ] \
  && [ ! -e "$root/robot-a/nav2fleet_real/logs/start_args" ] && [ ! -e "$root/robot-a/nav2fleet_real/logs/stop_called" ] \
  && [ "$(grep -c 'launch' "$root/out_s")" = 2 ] \
  && [ "$(cat "$root/order")" = "$(printf 'start pode2\nidle pode2\nstart pode3\nidle pode3')" ] && echo 0 || echo 1)"
setup
CLEANER=pode1 FAKE_HOSTS=$TWO run start t60b > "$root/out" 2>&1; rc=$?
check "로봇 둘에 없는 CLEANER를 거절한다(rc $rc)" "$([ $rc = 2 ] && none_started && echo 0 || echo 1)"

# 61. BAG_COSTMAP: 기본은 로봇 bag_record.sh에 넘기지 않고, 1이면 모든 로봇 bag 명령 앞에 붙인다. 틀린 값은 아무 로봇도 안 켬
bc() { cat "$root/$1/nav2fleet_real/logs/bag_costmap" 2>/dev/null; }
setup
run start t61 > /dev/null 2>&1; rc=$?; run stop > /dev/null 2>&1
check "BAG_COSTMAP 없으면 bag에 안 넘김(rc $rc)" "$([ $rc = 0 ] && [ "$(bc robot-a)$(bc robot-b)$(bc robot-c)" = unsetunsetunset ] && echo 0 || echo 1)"
setup
BAG_COSTMAP=1 run start t61b > "$root/out" 2>&1; rc=$?; run stop > /dev/null 2>&1
check "BAG_COSTMAP=1이면 세 대 bag에 넘김(rc $rc)" "$([ $rc = 0 ] && [ "$(bc robot-a)$(bc robot-b)$(bc robot-c)" = 111 ] \
  && grep -q 'bag costmap 켬' "$root/out" && echo 0 || echo 1)"
setup
BAG_COSTMAP=0 run start t61c > /dev/null 2>&1; rc=$?; run stop > /dev/null 2>&1
check "BAG_COSTMAP=0이면 안 넘김(rc $rc)" "$([ $rc = 0 ] && [ "$(bc robot-b)" = unset ] && echo 0 || echo 1)"
for bad in 2 yes; do
  setup
  BAG_COSTMAP=$bad run start t61d > /dev/null 2>&1; rc=$?
  check "틀린 BAG_COSTMAP($bad)은 아무 로봇도 안 켬(rc $rc)" "$([ $rc = 2 ] && none_started && echo 0 || echo 1)"
done
setup
printf '#!/usr/bin/env bash\n# BAG_COSTMAP 없는 옛 묶음\nexit 0\n' > "$root/robot-c/nav2fleet_real/bag_record.sh"
BAG_COSTMAP=1 run start t61e > "$root/out" 2>&1; rc=$?
check "bag_record.sh가 BAG_COSTMAP을 안 쓰는 로봇이 있으면 아무 로봇도 안 켬(rc $rc)" \
  "$([ $rc = 1 ] && none_started && grep -q 'BAG_COSTMAP을 쓰지 않는다' "$root/out" && echo 0 || echo 1)"
setup
printf '#!/usr/bin/env bash\necho "old kit: BAG_COSTMAP not supported"\nexit 0\n' > "$root/robot-c/nav2fleet_real/bag_record.sh"
BAG_COSTMAP=1 run start t61h > "$root/out" 2>&1; rc=$?
check "BAG_COSTMAP을 글자로만 적고 펼치지 않는 bag_record.sh도 거절한다(rc $rc)" \
  "$([ $rc = 1 ] && none_started && grep -q 'BAG_COSTMAP을 쓰지 않는다' "$root/out" && echo 0 || echo 1)"
setup
printf 'BAG_COSTMAP=1\n' > "$root/bc.prof"
PROFILE="$root/bc.prof" run start t61f > /dev/null 2>&1; rc=$?; run stop > /dev/null 2>&1
check "프로필의 BAG_COSTMAP=1을 따른다(rc $rc)" "$([ $rc = 0 ] && [ "$(bc robot-b)" = 1 ] && echo 0 || echo 1)"
setup
BAG_COSTMAP=0 PROFILE="$root/bc.prof" run start t61g > /dev/null 2>&1; rc=$?; run stop > /dev/null 2>&1
check "명령행 BAG_COSTMAP=0이 프로필보다 앞선다(rc $rc)" "$([ $rc = 0 ] && [ "$(bc robot-b)" = unset ] && echo 0 || echo 1)"

# 62. AISLE_FIRST(12-15): 1이면 운반 로봇 start.sh에만 붙는다(청소 로봇은 CLEANER_NAV=1이어도 안 받음). 0 · 빈 값은 안 붙임. 틀린 값은 아무 로봇도 안 켬
aisle() { local h out=; for h in "${H[@]}"; do out+="$(cat "$root/$h/nav2fleet_real/logs/aisle" 2>/dev/null || echo none)|"; done; echo "$out"; }
setup; run start t62 > /dev/null 2>&1; rc=$?; run stop > /dev/null 2>&1
check "AISLE_FIRST가 없으면 로봇에 넘기지 않는다(rc $rc, $(aisle))" "$([ $rc = 0 ] && [ "$(aisle)" = "unset|unset|unset|" ] && echo 0 || echo 1)"
setup; AISLE_FIRST=0 run start t62a > /dev/null 2>&1; rc=$?; run stop > /dev/null 2>&1
check "AISLE_FIRST=0도 넘기지 않는다(rc $rc, $(aisle))" "$([ $rc = 0 ] && [ "$(aisle)" = "unset|unset|unset|" ] && echo 0 || echo 1)"
setup; AISLE_FIRST=1 run start t62b > "$root/out" 2>&1; rc=$?; run stop > /dev/null 2>&1
check "AISLE_FIRST=1은 운반 로봇(pode1 · pode3)에만 넘긴다(rc $rc, $(aisle))" \
  "$([ $rc = 0 ] && [ "$(aisle)" = "1|unset|1|" ] && grep -q 'pode1 시작 (AISLE_FIRST=1)' "$root/out" && grep -q '통로 먼저 1(운반 로봇만)' "$root/out" && echo 0 || echo 1)"
setup; PARALLEL=1 CLEANER_NAV=1 AISLE_FIRST=1 NAV_CTL=rpp run start t62c > /dev/null 2>&1; rc=$?; run stop > /dev/null 2>&1
check "CLEANER_NAV=1이어도 청소 로봇은 AISLE_FIRST를 안 받는다(rc $rc, $(aisle), $(nav))" \
  "$([ $rc = 0 ] && [ "$(aisle)" = "1|unset|1|" ] && [ "$(nav)" = "rpp unset unset|rpp unset unset|rpp unset unset|" ] && echo 0 || echo 1)"
setup; CLEANER=pode3 AISLE_FIRST=1 run start t62d > /dev/null 2>&1; rc=$?; run stop > /dev/null 2>&1
check "CLEANER=pode3이면 pode1 · pode2에 넘긴다(rc $rc, $(aisle))" "$([ $rc = 0 ] && [ "$(aisle)" = "1|1|unset|" ] && echo 0 || echo 1)"
for bad in 2 yes true -1 01; do
  setup; rm -f "$root"/ssh_log.*; AISLE_FIRST=$bad FAKE_LOG="$root/ssh_log" run start t62e > "$root/out" 2>&1; rc=$?
  check "틀린 AISLE_FIRST($bad)는 아무 로봇도 안 켜고 ssh도 안 부른다(rc $rc)" \
    "$([ $rc = 2 ] && none_started && ! ls "$root"/ssh_log.* > /dev/null 2>&1 && grep -q 'bad AISLE_FIRST' "$root/out" && echo 0 || echo 1)"
done
setup; sed -i 's/AISLE_FIRST/AISLE_X/g' "$k1/start.sh"
AISLE_FIRST=1 run start t62f > "$root/out" 2>&1; rc=$?
check "start.sh가 AISLE_FIRST를 모르는 묶음이면 아무 로봇도 안 켠다(rc $rc)" \
  "$([ $rc = 1 ] && none_started && grep -q 'start.sh는 AISLE_FIRST를 쓰지 않는다' "$root/out" && echo 0 || echo 1)"
run stop > /dev/null 2>&1
setup; sed -i 's/AISLE_FIRST/AISLE_X/g' "$k2/start.sh"
AISLE_FIRST=1 run start t62g > /dev/null 2>&1; rc=$?
check "청소 로봇 start.sh에만 스위치가 없으면 AISLE_FIRST=1도 켠다(rc $rc, $(aisle))" "$([ $rc = 0 ] && [ "$(aisle)" = "1|unset|1|" ] && echo 0 || echo 1)"
run stop > /dev/null 2>&1
printf 'AISLE_FIRST=1\n' > "$root/af.prof"
setup; PROFILE="$root/af.prof" run start t62h > /dev/null 2>&1; rc=$?; run stop > /dev/null 2>&1
check "프로필의 AISLE_FIRST=1을 따른다(rc $rc, $(aisle))" "$([ $rc = 0 ] && [ "$(aisle)" = "1|unset|1|" ] && echo 0 || echo 1)"
setup; AISLE_FIRST=0 PROFILE="$root/af.prof" run start t62i > /dev/null 2>&1; rc=$?; run stop > /dev/null 2>&1
check "명령행 AISLE_FIRST=0이 프로필보다 앞선다(rc $rc, $(aisle))" "$([ $rc = 0 ] && [ "$(aisle)" = "unset|unset|unset|" ] && echo 0 || echo 1)"

# 64. NO_JSP(12-15): 1이면 운반 · 청소 로봇 모두의 start.sh에 붙는다. 0 · 빈 값은 안 붙임. 틀린 값은 아무 로봇도 안 켬
nojsp() { local h out=; for h in "${H[@]}"; do out+="$(cat "$root/$h/nav2fleet_real/logs/nojsp" 2>/dev/null || echo none)|"; done; echo "$out"; }
setup; run start t64 > /dev/null 2>&1; rc=$?; run stop > /dev/null 2>&1
check "NO_JSP가 없으면 로봇에 넘기지 않는다(rc $rc, $(nojsp))" "$([ $rc = 0 ] && [ "$(nojsp)" = "unset|unset|unset|" ] && echo 0 || echo 1)"
setup; NO_JSP=0 run start t64a > /dev/null 2>&1; rc=$?; run stop > /dev/null 2>&1
check "NO_JSP=0도 넘기지 않는다(rc $rc, $(nojsp))" "$([ $rc = 0 ] && [ "$(nojsp)" = "unset|unset|unset|" ] && echo 0 || echo 1)"
setup; NO_JSP=1 run start t64b > "$root/out" 2>&1; rc=$?; run stop > /dev/null 2>&1
check "NO_JSP=1은 청소 로봇까지 세 대 모두에 넘긴다(rc $rc, $(nojsp))" \
  "$([ $rc = 0 ] && [ "$(nojsp)" = "1|1|1|" ] && grep -q 'pode2 시작 (NO_JSP=1)' "$root/out" && grep -q 'joint_state_publisher 끔' "$root/out" && echo 0 || echo 1)"
setup; PARALLEL=1 NO_JSP=1 AISLE_FIRST=1 NAV_CTL=rpp run start t64c > /dev/null 2>&1; rc=$?; run stop > /dev/null 2>&1
check "NO_JSP=1은 다른 스위치와 함께도 세 대 모두(rc $rc, $(nojsp), $(aisle), $(nav))" \
  "$([ $rc = 0 ] && [ "$(nojsp)" = "1|1|1|" ] && [ "$(aisle)" = "1|unset|1|" ] && [ "$(nav)" = "rpp unset unset|unset unset unset|rpp unset unset|" ] && echo 0 || echo 1)"
for bad in 2 yes true -1 01; do
  setup; rm -f "$root"/ssh_log.*; NO_JSP=$bad FAKE_LOG="$root/ssh_log" run start t64d > "$root/out" 2>&1; rc=$?
  check "틀린 NO_JSP($bad)는 아무 로봇도 안 켜고 ssh도 안 부른다(rc $rc)" \
    "$([ $rc = 2 ] && none_started && ! ls "$root"/ssh_log.* > /dev/null 2>&1 && grep -q 'bad NO_JSP' "$root/out" && echo 0 || echo 1)"
done
for k in "$k1" "$k2"; do
  setup; sed -i 's/NO_JSP/NO_X/g' "$k/start.sh"
  NO_JSP=1 run start t64e > "$root/out" 2>&1; rc=$?
  check "start.sh가 NO_JSP를 모르는 로봇($(basename "$(dirname "$k")"))이 하나라도 있으면 아무 로봇도 안 켠다(rc $rc)" \
    "$([ $rc = 1 ] && none_started && grep -q 'start.sh는 NO_JSP를 쓰지 않는다' "$root/out" && echo 0 || echo 1)"
  run stop > /dev/null 2>&1
done
# RPP_CENTER(12-16): AISLE_FIRST처럼 운반 로봇에만 붙고, 없으면 안 붙고, 틀린 값은 아무 로봇도 안 켠다
center() { local h out=; for h in "${H[@]}"; do out+="$(cat "$root/$h/nav2fleet_real/logs/center" 2>/dev/null || echo none)|"; done; echo "$out"; }
setup; run start t66a > /dev/null 2>&1; rc=$?; run stop > /dev/null 2>&1
check "RPP_CENTER가 없으면 로봇에 넘기지 않는다(rc $rc, $(center))" "$([ $rc = 0 ] && [ "$(center)" = "unset|unset|unset|" ] && echo 0 || echo 1)"
setup; CLEANER_NAV=1 RPP_CENTER=1 run start t66b > "$root/out" 2>&1; rc=$?; run stop > /dev/null 2>&1
check "RPP_CENTER=1은 운반 로봇에만 넘긴다(rc $rc, $(center))" \
  "$([ $rc = 0 ] && [ "$(center)" = "1|unset|1|" ] && grep -q '통로 가운데 맞추기 1(운반 로봇만)' "$root/out" && echo 0 || echo 1)"
setup; RPP_CENTER=yes run start t66c > "$root/out" 2>&1; rc=$?
check "틀린 RPP_CENTER는 아무 로봇도 안 켠다(rc $rc)" "$([ $rc = 2 ] && none_started && grep -q 'bad RPP_CENTER' "$root/out" && echo 0 || echo 1)"
printf 'NO_JSP=1\n' > "$root/nj.prof"
setup; PROFILE="$root/nj.prof" run start t64f > /dev/null 2>&1; rc=$?; run stop > /dev/null 2>&1
check "프로필의 NO_JSP=1을 따른다(rc $rc, $(nojsp))" "$([ $rc = 0 ] && [ "$(nojsp)" = "1|1|1|" ] && echo 0 || echo 1)"
setup; NO_JSP=0 PROFILE="$root/nj.prof" run start t64g > /dev/null 2>&1; rc=$?; run stop > /dev/null 2>&1
check "명령행 NO_JSP=0이 프로필보다 앞선다(rc $rc, $(nojsp))" "$([ $rc = 0 ] && [ "$(nojsp)" = "unset|unset|unset|" ] && echo 0 || echo 1)"

# 66. PLAN_FAIL_RETRY: 1이면 운반 로봇 start.sh에만 붙는다. 기본은 안 붙임. 틀린 값과 모르는 묶음은 아무 로봇도 안 켬
planfail() { local h out=; for h in "${H[@]}"; do out+="$(cat "$root/$h/nav2fleet_real/logs/planfail" 2>/dev/null || echo none)|"; done; echo "$out"; }
setup; run start t66 > /dev/null 2>&1; rc=$?; run stop > /dev/null 2>&1
check "PLAN_FAIL_RETRY가 없으면 로봇에 넘기지 않는다(rc $rc, $(planfail))" "$([ $rc = 0 ] && [ "$(planfail)" = "unset|unset|unset|" ] && echo 0 || echo 1)"
setup; CLEANER_NAV=1 PLAN_FAIL_RETRY=1 run start t66a > "$root/out" 2>&1; rc=$?; run stop > /dev/null 2>&1
check "PLAN_FAIL_RETRY=1은 운반 로봇에만 넘긴다(rc $rc, $(planfail))" \
  "$([ $rc = 0 ] && [ "$(planfail)" = "1|unset|1|" ] && grep -q '길 만들기 재시도 1(운반 로봇만)' "$root/out" && echo 0 || echo 1)"
setup; PLAN_FAIL_RETRY=yes run start t66b > "$root/out" 2>&1; rc=$?
check "틀린 PLAN_FAIL_RETRY는 아무 로봇도 안 켠다(rc $rc)" "$([ $rc = 2 ] && none_started && grep -q 'bad PLAN_FAIL_RETRY' "$root/out" && echo 0 || echo 1)"
setup; sed -i 's/PLAN_FAIL_RETRY/PLAN_X/g' "$k1/start.sh"
PLAN_FAIL_RETRY=1 run start t66c > "$root/out" 2>&1; rc=$?
check "start.sh가 PLAN_FAIL_RETRY를 모르는 묶음이면 아무 로봇도 안 켠다(rc $rc)" "$([ $rc = 1 ] && none_started && grep -q 'start.sh는 PLAN_FAIL_RETRY를 쓰지 않는다' "$root/out" && echo 0 || echo 1)"
run stop > /dev/null 2>&1

# 66-2. KEEPOUT_ESCAPE: 1이면 운반 로봇 start.sh에만 붙는다. 기본은 안 붙임
escape() { local h out=; for h in "${H[@]}"; do out+="$(cat "$root/$h/nav2fleet_real/logs/escape" 2>/dev/null || echo none)|"; done; echo "$out"; }
setup; run start t67e > /dev/null 2>&1; rc=$?; run stop > /dev/null 2>&1
check "KEEPOUT_ESCAPE가 없으면 로봇에 넘기지 않는다(rc $rc, $(escape))" "$([ $rc = 0 ] && [ "$(escape)" = "unset|unset|unset|" ] && echo 0 || echo 1)"
setup; CLEANER_NAV=1 KEEPOUT_ESCAPE=1 run start t67f > "$root/out" 2>&1; rc=$?; run stop > /dev/null 2>&1
check "KEEPOUT_ESCAPE=1은 운반 로봇에만 넘긴다(rc $rc, $(escape))" \
  "$([ $rc = 0 ] && [ "$(escape)" = "1|unset|1|" ] && grep -q '금지 구역 탈출 1(운반 로봇만)' "$root/out" && echo 0 || echo 1)"
setup; KEEPOUT_ESCAPE=yes run start t67g > "$root/out" 2>&1; rc=$?
check "틀린 KEEPOUT_ESCAPE는 아무 로봇도 안 켠다(rc $rc)" "$([ $rc = 2 ] && none_started && grep -q 'bad KEEPOUT_ESCAPE' "$root/out" && echo 0 || echo 1)"

# 65. CPU 줄이기 스위치: 1이면 세 대 모두의 start.sh에, BAG_LEAN은 bag_record.sh에 붙는다. 기본은 안 붙임
lean() { local h out=; for h in "${H[@]}"; do out+="$(cat "$root/$h/nav2fleet_real/logs/$1" 2>/dev/null || echo none)|"; done; echo "$out"; }
setup; run start t65 > /dev/null 2>&1; rc=$?; run stop > /dev/null 2>&1
u="unset unset unset unset unset"
check "CPU 줄이기 스위치가 없으면 넘기지 않는다(rc $rc, $(lean lean), $(lean bag_lean))" \
  "$([ $rc = 0 ] && [ "$(lean lean)" = "$u|$u|$u|" ] && [ "$(lean bag_lean)" = "unset|unset|unset|" ] && echo 0 || echo 1)"
setup; NO_JSP=1 NO_JOINT_STATES=1 POSE_RELAY=1 FSM_LEAN=1 WATCHDOG_CPP=1 NAV_LEAN=1 BAG_LEAN=1 run start t65a > "$root/out" 2>&1; rc=$?; run stop > /dev/null 2>&1
check "CPU 줄이기 스위치는 세 대 모두에 넘긴다(rc $rc, $(lean lean), $(lean bag_lean))" \
  "$([ $rc = 0 ] && [ "$(lean lean)" = "1 1 1 1 1|1 1 1 1 1|1 1 1 1 1|" ] && [ "$(lean bag_lean)" = "1|1|1|" ] && grep -q 'bag costmap 끔' "$root/out" && echo 0 || echo 1)"
setup; BAG_LEAN=1 BAG_COSTMAP=1 run start t65b > "$root/out" 2>&1; rc=$?; run stop > /dev/null 2>&1
check "BAG_LEAN과 BAG_COSTMAP을 함께 넘긴다(rc $rc, $(lean bag_lean), $(lean bag_costmap))" \
  "$([ $rc = 0 ] && [ "$(lean bag_lean)" = "1|1|1|" ] && [ "$(lean bag_costmap)" = "1|1|1|" ] && grep -q 'bag costmap 켬' "$root/out" && echo 0 || echo 1)"
for sw in NO_JOINT_STATES POSE_RELAY FSM_LEAN WATCHDOG_CPP NAV_LEAN BAG_LEAN; do
  setup; rm -f "$root"/ssh_log.*
  env NO_JSP=1 "$sw=yes" FAKE_LOG="$root/ssh_log" PATH="$root/bin:$PATH" FAKE_ROOT="$root" CONF=/dev/null HOSTS="$ALL" IDLE_POLL=0.2 bash "$target" start t65c > "$root/out" 2>&1; rc=$?
  check "틀린 $sw는 아무 로봇도 안 켜고 ssh도 안 부른다(rc $rc)" \
    "$([ $rc = 2 ] && none_started && ! ls "$root"/ssh_log.* > /dev/null 2>&1 && grep -q "bad $sw" "$root/out" && echo 0 || echo 1)"
done
setup; NO_JOINT_STATES=1 run start t65d > "$root/out" 2>&1; rc=$?
check "NO_JSP 없이 NO_JOINT_STATES=1이면 아무 로봇도 안 켠다(rc $rc)" "$([ $rc = 2 ] && none_started && grep -q 'needs NO_JSP=1' "$root/out" && echo 0 || echo 1)"
setup; sed -i 's/POSE_RELAY/POSE_X/g' "$k1/start.sh"
POSE_RELAY=1 run start t65e > "$root/out" 2>&1; rc=$?
check "start.sh가 POSE_RELAY를 모르는 로봇이 있으면 아무 로봇도 안 켠다(rc $rc)" "$([ $rc = 1 ] && none_started && grep -q 'start.sh는 POSE_RELAY를 쓰지 않는다' "$root/out" && echo 0 || echo 1)"
setup; sed -i 's/BAG_LEAN/BAG_X/g' "$k1/bag_record.sh"
BAG_LEAN=1 run start t65f > "$root/out" 2>&1; rc=$?
check "bag_record.sh가 BAG_LEAN을 모르는 로봇이 있으면 아무 로봇도 안 켠다(rc $rc)" "$([ $rc = 1 ] && none_started && grep -q 'bag_record.sh는 BAG_LEAN' "$root/out" && echo 0 || echo 1)"
run stop > /dev/null 2>&1

# 67. IMU_REC: 1이면 세 대 모두의 start.sh에 IMU_REC=1, bag_record.sh에 BAG_IMU=1, cpu_log에 IMU 노드를 더한다. 기본은 안 붙임
cpuargs() { local h; for h in "${H[@]}"; do grep -c 'match pinky_imu_bno055' "$root/ssh_log.$h"; done | tr '\n' '|'; }
setup; rm -f "$root"/ssh_log.*; FAKE_LOG="$root/ssh_log" run start t67 > "$root/out" 2>&1; rc=$?; run stop > /dev/null 2>&1
check "IMU_REC가 없으면 넘기지 않는다(rc $rc, $(lean imu), $(lean bag_imu))" \
  "$([ $rc = 0 ] && [ "$(lean imu)$(lean bag_imu)" = "unset|unset|unset|unset|unset|unset|" ] && [ "$(cpuargs)" = "0|0|0|" ] && ! grep -q 'IMU 녹화' "$root/out" && echo 0 || echo 1)"
setup; rm -f "$root"/ssh_log.*; IMU_REC=1 BAG_LEAN=1 FAKE_LOG="$root/ssh_log" run start t67a > "$root/out" 2>&1; rc=$?; run stop > /dev/null 2>&1
check "IMU_REC=1은 세 대 모두의 start.sh · bag · cpu_log에 붙는다(rc $rc, $(lean imu), $(lean bag_imu))" \
  "$([ $rc = 0 ] && [ "$(lean imu)$(lean bag_imu)$(lean bag_lean)" = "1|1|1|1|1|1|1|1|1|" ] && [ "$(cpuargs)" = "1|1|1|" ] && grep -q 'IMU 녹화: IMU_REC=1' "$root/out" && echo 0 || echo 1)"
setup; IMU_REC=yes run start t67b > "$root/out" 2>&1; rc=$?
check "틀린 IMU_REC는 아무 로봇도 안 켠다(rc $rc)" "$([ $rc = 2 ] && none_started && grep -q 'bad IMU_REC' "$root/out" && echo 0 || echo 1)"
for f in start bag_record; do
  setup; sed -i 's/IMU_REC/IMU_X/g; s/BAG_IMU/BAG_X/g' "$k1/$f.sh"
  IMU_REC=1 run start t67c > "$root/out" 2>&1; rc=$?
  check "$f.sh가 IMU 스위치를 모르는 옛 묶음이 있으면 아무 로봇도 안 켠다(rc $rc)" "$([ $rc = 1 ] && none_started && grep -q "$f.sh는 .*쓰지 않는다" "$root/out" && echo 0 || echo 1)"
done
printf 'IMU_REC=1\n' > "$root/imu.prof"
setup; IMU_REC=0 PROFILE="$root/imu.prof" run start t67d > /dev/null 2>&1; rc=$?; run stop > /dev/null 2>&1
check "명령행 IMU_REC=0이 프로필보다 앞선다(rc $rc, $(lean imu))" "$([ $rc = 0 ] && [ "$(lean imu)" = "unset|unset|unset|" ] && echo 0 || echo 1)"
setup; for h in "${H[@]}"; do printf '#!/usr/bin/env bash\necho "IMU 점검: ok $1"\n' > "$root/$h/nav2fleet_real/imu_check.sh"; chmod +x "$root/$h/nav2fleet_real/imu_check.sh"; done
run imu-check > "$root/out" 2>&1; rc=$?
check "imu-check는 세 대에서 점검만 하고 아무것도 켜지 않는다(rc $rc)" "$([ $rc = 0 ] && none_started && [ "$(grep -c 'ok pode[123]$' "$root/out")" = 3 ] && echo 0 || echo 1)"
rm "$k2/imu_check.sh"; run imu-check > "$root/out" 2>&1; rc=$?
check "점검 도구가 없는 로봇이 있으면 imu-check가 알린다(rc $rc)" "$([ $rc = 1 ] && grep -q 'IMU 점검을 못 한 로봇' "$root/out" && echo 0 || echo 1)"
# 68. POSE_HOLD: 1이면 세 대 모두의 start.sh에 붙는다. 기본은 안 붙임. 틀린 값과 모르는 묶음은 아무 로봇도 안 켬
setup; run start t68 > /dev/null 2>&1; rc=$?; run stop > /dev/null 2>&1
check "POSE_HOLD가 없으면 로봇에 넘기지 않는다(rc $rc, $(lean posehold))" "$([ $rc = 0 ] && [ "$(lean posehold)" = "unset|unset|unset|" ] && echo 0 || echo 1)"
setup; POSE_HOLD=1 run start t68a > "$root/out" 2>&1; rc=$?; run stop > /dev/null 2>&1
check "POSE_HOLD=1은 세 대 모두에 넘긴다(rc $rc, $(lean posehold))" \
  "$([ $rc = 0 ] && [ "$(lean posehold)" = "1|1|1|" ] && grep -q '마지막 자세 보내기 1(모든 로봇)' "$root/out" && echo 0 || echo 1)"
setup; POSE_HOLD=yes run start t68b > "$root/out" 2>&1; rc=$?
check "틀린 POSE_HOLD는 아무 로봇도 안 켠다(rc $rc)" "$([ $rc = 2 ] && none_started && grep -q 'bad POSE_HOLD' "$root/out" && echo 0 || echo 1)"
setup; sed -i 's/POSE_HOLD/POSE_X/g' "$k1/start.sh"
POSE_HOLD=1 run start t68c > "$root/out" 2>&1; rc=$?
check "start.sh가 POSE_HOLD를 모르는 묶음이면 아무 로봇도 안 켠다(rc $rc)" "$([ $rc = 1 ] && none_started && grep -q 'start.sh는 POSE_HOLD를 쓰지 않는다' "$root/out" && echo 0 || echo 1)"
# 69. AMCL_ALPHA · EKF: 청소 로봇까지 세 대 모두에 붙는다. 기본은 안 붙임. 틀린 값은 ssh도 안 부른다
setup; run start t69 > "$root/out" 2>&1; rc=$?; run stop > /dev/null 2>&1; u="unset unset"
check "AMCL_ALPHA · EKF가 없으면 넘기지 않는다(rc $rc, $(lean loc))" "$([ $rc = 0 ] && [ "$(lean loc)" = "$u|$u|$u|" ] && echo 0 || echo 1)"
setup; AMCL_ALPHA=0.05 run start t69a > "$root/out" 2>&1; rc=$?; run stop > /dev/null 2>&1; u="0.05 unset"
check "AMCL_ALPHA=0.05는 세 대 모두에 넘긴다(rc $rc, $(lean loc))" \
  "$([ $rc = 0 ] && [ "$(lean loc)" = "$u|$u|$u|" ] && grep -q 'AMCL_ALPHA=0.05 EKF=0 SCAN_DESKEW=0' "$root/out" && echo 0 || echo 1)"
for bad in 0 0.04 0.5 5 0.0.5 -0.1 x '0.05;id'; do
  setup; rm -f "$root"/ssh_log.*; AMCL_ALPHA=$bad FAKE_LOG="$root/ssh_log" run start t69b > "$root/out" 2>&1; rc=$?
  check "틀린 AMCL_ALPHA($bad)는 아무 로봇도 안 켜고 ssh도 안 부른다(rc $rc)" \
    "$([ $rc = 2 ] && none_started && ! ls "$root"/ssh_log.* > /dev/null 2>&1 && grep -q 'bad AMCL_ALPHA' "$root/out" && echo 0 || echo 1)"
done
setup; NO_JSP=1 EKF=1 run start t69c > "$root/out" 2>&1; rc=$?; run stop > /dev/null 2>&1; u="unset 1"
check "EKF=1은 세 대 모두에 넘기고 bag에 IMU를 더한다(rc $rc, $(lean loc), $(lean bag_imu))" \
  "$([ $rc = 0 ] && [ "$(lean loc)" = "$u|$u|$u|" ] && [ "$(lean bag_imu)" = "1|1|1|" ] && echo 0 || echo 1)"
setup; EKF=1 run start t69d > "$root/out" 2>&1; rc=$?
check "NO_JSP 없이 EKF=1이면 아무 로봇도 안 켠다(rc $rc)" "$([ $rc = 2 ] && none_started && grep -q 'EKF=1 needs NO_JSP=1' "$root/out" && echo 0 || echo 1)"
setup; NO_JSP=1 EKF=1 IMU_REC=1 run start t69i > "$root/out" 2>&1; rc=$?
check "EKF=1과 IMU_REC=1을 함께 주면 아무 로봇도 안 켠다(rc $rc)" "$([ $rc = 2 ] && none_started && grep -q 'EKF=1 already runs the IMU node' "$root/out" && echo 0 || echo 1)"
setup; run start t69f > "$root/out" 2>&1; rc=$?; run stop > /dev/null 2>&1
check "SCAN_DESKEW가 없으면 넘기지 않는다(rc $rc, $(lean deskew))" "$([ $rc = 0 ] && [ "$(lean deskew)" = "unset|unset|unset|" ] && echo 0 || echo 1)"
setup; SCAN_DESKEW=1 run start t69g > "$root/out" 2>&1; rc=$?; run stop > /dev/null 2>&1
check "SCAN_DESKEW=1은 세 대 모두에 넘긴다(rc $rc, $(lean deskew))" "$([ $rc = 0 ] && [ "$(lean deskew)" = "1|1|1|" ] && echo 0 || echo 1)"
setup; SCAN_DESKEW=yes run start t69h > "$root/out" 2>&1; rc=$?
check "틀린 SCAN_DESKEW는 아무 로봇도 안 켠다(rc $rc)" "$([ $rc = 2 ] && none_started && grep -q 'bad SCAN_DESKEW' "$root/out" && echo 0 || echo 1)"
setup; run start t69j > "$root/out" 2>&1; rc=$?; run stop > /dev/null 2>&1
check "TRAY_FILTER가 없으면 넘기지 않는다(로봇 기본이 켬, rc $rc, $(lean tray))" "$([ $rc = 0 ] && [ "$(lean tray)" = "unset|unset|unset|" ] && grep -q '트레이 기둥 지우기 1' "$root/out" && echo 0 || echo 1)"
setup; TRAY_FILTER=0 run start t69k > "$root/out" 2>&1; rc=$?; run stop > /dev/null 2>&1
check "TRAY_FILTER=0은 세 대 모두에 넘긴다(rc $rc, $(lean tray))" "$([ $rc = 0 ] && [ "$(lean tray)" = "0|0|0|" ] && echo 0 || echo 1)"
setup; TRAY_FILTER=no run start t69l > "$root/out" 2>&1; rc=$?
check "틀린 TRAY_FILTER는 아무 로봇도 안 켠다(rc $rc)" "$([ $rc = 2 ] && none_started && grep -q 'bad TRAY_FILTER' "$root/out" && echo 0 || echo 1)"
for sw in AMCL_ALPHA=0.05 EKF=1 SCAN_DESKEW=1 TRAY_FILTER=0 TRAY_FILTER=; do
  setup; sed -i "s/${sw%=*}/LOC_X/g" "$k1/start.sh"; env NO_JSP=1 "$sw" PATH="$root/bin:$PATH" FAKE_ROOT="$root" CONF=/dev/null HOSTS="$ALL" IDLE_POLL=0.2 bash "$target" start t69e > "$root/out" 2>&1; rc=$?
  check "start.sh가 ${sw%=*}를 모르는 로봇이 있으면 아무 로봇도 안 켠다(rc $rc)" "$([ $rc = 1 ] && none_started && grep -q "start.sh는 ${sw%=*}를 쓰지 않는다" "$root/out" && echo 0 || echo 1)"
done
check "시연 프로필에는 AMCL_ALPHA · EKF · SCAN_DESKEW가 없다" "$(grep -v '^ *#' "$here/demo_1214.conf" | grep -qE 'AMCL_ALPHA|EKF|SCAN_DESKEW' && echo 1 || echo 0)"
run stop > /dev/null 2>&1

# 68. VISION_LINK: POSE_HOLD와 같다. 1이면 세 대 모두의 start.sh에 붙는다
setup; run start t68 > /dev/null 2>&1; rc=$?; run stop > /dev/null 2>&1
check "VISION_LINK가 없으면 로봇에 넘기지 않는다(rc $rc, $(lean vision))" "$([ $rc = 0 ] && [ "$(lean vision)" = "unset|unset|unset|" ] && echo 0 || echo 1)"
setup; VISION_LINK=1 run start t68a > "$root/out" 2>&1; rc=$?; run stop > /dev/null 2>&1
check "VISION_LINK=1은 세 대 모두에 넘긴다(rc $rc, $(lean vision))" \
  "$([ $rc = 0 ] && [ "$(lean vision)" = "1|1|1|" ] && grep -q '비전 연결 1(모든 로봇)' "$root/out" && echo 0 || echo 1)"
setup; VISION_LINK=1 VISION_OFF="pode3" run start t68d > "$root/out" 2>&1; rc=$?; run stop > /dev/null 2>&1
check "VISION_OFF에 적은 로봇에는 VISION_LINK를 넘기지 않는다(rc $rc, $(lean vision))" \
  "$([ $rc = 0 ] && [ "$(lean vision)" = "1|1|unset|" ] && grep -q '비전 연결 1(pode3 빼고 모든 로봇)' "$root/out" && echo 0 || echo 1)"
setup; VISION_LINK=1 VISION_OFF="pode9" run start t68e > "$root/out" 2>&1; rc=$?
check "모르는 이름의 VISION_OFF는 아무 로봇도 안 켠다(rc $rc)" "$([ $rc = 2 ] && none_started && grep -q 'bad VISION_OFF' "$root/out" && echo 0 || echo 1)"
setup; VISION_LINK=yes run start t68b > "$root/out" 2>&1; rc=$?
check "틀린 VISION_LINK는 아무 로봇도 안 켠다(rc $rc)" "$([ $rc = 2 ] && none_started && grep -q 'bad VISION_LINK' "$root/out" && echo 0 || echo 1)"
setup; sed -i 's/VISION_LINK/VISION_X/g' "$k1/start.sh"
VISION_LINK=1 run start t68c > "$root/out" 2>&1; rc=$?
check "start.sh가 VISION_LINK를 모르는 묶음이면 아무 로봇도 안 켠다(rc $rc)" "$([ $rc = 1 ] && none_started && grep -q 'start.sh는 VISION_LINK를 쓰지 않는다' "$root/out" && echo 0 || echo 1)"
run stop > /dev/null 2>&1

# 73. AMCL_REFRESH: POSE_HOLD와 같다. 1이면 청소 로봇까지 세 대 모두의 start.sh에 붙는다. 기본은 안 붙임
setup; run start t73 > "$root/out" 2>&1; rc=$?; run stop > /dev/null 2>&1
check "AMCL_REFRESH가 없으면 로봇에 넘기지 않는다(rc $rc, $(lean amclrefresh))" \
  "$([ $rc = 0 ] && [ "$(lean amclrefresh)" = "unset|unset|unset|" ] && grep -q 'AMCL_REFRESH=0' "$root/out" && echo 0 || echo 1)"
setup; AMCL_REFRESH=1 run start t73a > "$root/out" 2>&1; rc=$?; run stop > /dev/null 2>&1
check "AMCL_REFRESH=1은 세 대 모두에 넘긴다(rc $rc, $(lean amclrefresh))" \
  "$([ $rc = 0 ] && [ "$(lean amclrefresh)" = "1|1|1|" ] && grep -q 'AMCL_REFRESH=1' "$root/out" && echo 0 || echo 1)"
setup; AMCL_REFRESH=yes run start t73b > "$root/out" 2>&1; rc=$?
check "틀린 AMCL_REFRESH는 아무 로봇도 안 켠다(rc $rc)" "$([ $rc = 2 ] && none_started && grep -q 'bad AMCL_REFRESH' "$root/out" && echo 0 || echo 1)"
setup; sed -i 's/AMCL_REFRESH/AMCL_X/g' "$k1/start.sh"
AMCL_REFRESH=1 run start t73c > "$root/out" 2>&1; rc=$?
check "start.sh가 AMCL_REFRESH를 모르는 묶음이면 아무 로봇도 안 켠다(rc $rc)" "$([ $rc = 1 ] && none_started && grep -q 'start.sh는 AMCL_REFRESH를 쓰지 않는다' "$root/out" && echo 0 || echo 1)"
run stop > /dev/null 2>&1
printf 'AMCL_REFRESH=1\n' > "$root/refresh.prof"
setup; AMCL_REFRESH=0 PROFILE="$root/refresh.prof" run start t73d > /dev/null 2>&1; rc=$?; run stop > /dev/null 2>&1
check "명령행 AMCL_REFRESH=0이 프로필보다 앞선다(rc $rc, $(lean amclrefresh))" "$([ $rc = 0 ] && [ "$(lean amclrefresh)" = "unset|unset|unset|" ] && echo 0 || echo 1)"

# 76. FSM_WATCH: 1이면 세 대 모두의 start.sh에 붙는다. 기본은 안 붙임. 틀린 값과 모르는 묶음은 아무 로봇도 안 켬
setup; run start t76 > /dev/null 2>&1; rc=$?; run stop > /dev/null 2>&1
check "FSM_WATCH가 없으면 로봇에 넘기지 않는다(rc $rc, $(lean fsmwatch))" "$([ $rc = 0 ] && [ "$(lean fsmwatch)" = "unset|unset|unset|" ] && echo 0 || echo 1)"
setup; FSM_WATCH=1 run start t76a > "$root/out" 2>&1; rc=$?; run stop > /dev/null 2>&1
check "FSM_WATCH=1은 세 대 모두에 넘긴다(rc $rc, $(lean fsmwatch))" \
  "$([ $rc = 0 ] && [ "$(lean fsmwatch)" = "1|1|1|" ] && grep -q '교착 감시 1(모든 로봇)' "$root/out" && echo 0 || echo 1)"
setup; FSM_WATCH=yes run start t76b > "$root/out" 2>&1; rc=$?
check "틀린 FSM_WATCH는 아무 로봇도 안 켠다(rc $rc)" "$([ $rc = 2 ] && none_started && grep -q 'bad FSM_WATCH' "$root/out" && echo 0 || echo 1)"
setup; sed -i 's/FSM_WATCH/FSM_X/g' "$k1/start.sh"
FSM_WATCH=1 run start t76c > "$root/out" 2>&1; rc=$?
check "start.sh가 FSM_WATCH를 모르는 묶음이면 아무 로봇도 안 켠다(rc $rc)" "$([ $rc = 1 ] && none_started && grep -q 'start.sh는 FSM_WATCH를 쓰지 않는다' "$root/out" && echo 0 || echo 1)"
run stop > /dev/null 2>&1

# 63. 관제 스위치가 사전 확인(make_params + 진짜 load_params)에서 거절되면 아무 로봇도 안 켠다(ssh도 안 부름)
for sw in ETA_PROFILE=mppi ETA_PROFILE=x CLEAN_ROUTE_LEGS=1 CLEAN_SKIP_PARKED=yes CLEAN_WAIT_NEAR_M=-1 CLEAN_DOCK=true; do
  setup; rm -f "$root"/ssh_log.*; env "$sw" FAKE_LOG="$root/ssh_log" PATH="$root/bin:$PATH" FAKE_ROOT="$root" CONF=/dev/null HOSTS="$ALL" IDLE_POLL=0.2 bash "$target" start t63 > "$root/out" 2>&1; rc=$?
  check "$sw는 로봇을 켜기 전에 거절(rc $rc)" "$([ $rc = 2 ] && none_started && ! ls "$root"/ssh_log.* > /dev/null 2>&1 && grep -q '관제 params 확인이 거절함' "$root/out" && echo 0 || echo 1)"
done
if grep -q '^eta_profile:' "$repo_yaml"; then
  setup
  ETA_PROFILE=mppi run start t63b > "$root/out" 2>&1
  check "ETA_PROFILE=mppi는 load_params 거절 이유를 찍는다" "$(grep -q 'load_params 거절' "$root/out" && echo 0 || echo 1)"
fi
setup; ETA_PROFILE=rpp CLEAN_ROUTE_LEGS=true CLEAN_SKIP_PARKED=true CLEAN_WAIT_NEAR_M=0 run start t63c > "$root/out" 2>&1; rc=$?; run stop > /dev/null 2>&1
check "ETA rpp · 새 관제 스위치를 줘도 시작한다(rc $rc)" "$([ $rc = 0 ] && grep -q 'eta_profile=rpp' "$root/out" && grep -q 'clean_route_legs=true' "$root/out" && echo 0 || echo 1)"
# 프로필 demo_1214.conf: 12-16 na6 값
setup; PROFILE="$here/demo_1214.conf" run start t63d > "$root/out" 2>&1; rc=$?; run stop > /dev/null 2>&1
check "demo_1214.conf 그대로 시작한다: 관제 스위치 · a3g · 통로 먼저 끔, 길 유지 시간 조건 · 길 다시 짜기 · 가운데 맞추기는 운반 로봇만 1, jsp 끔은 세 대 모두(rc $rc, $(nav), $(aisle), $(kt), $(planfail), $(center), $(nojsp))" \
  "$([ $rc = 0 ] && [ "$(nav)" = "a3g unset unset|unset unset unset|a3g unset unset|" ] && [ "$(aisle)" = "unset|unset|unset|" ] && [ "$(nojsp)" = "1|1|1|" ] \
     && [ "$(kt)" = "1 unset 1" ] && [ "$(planfail)" = "1|unset|1|" ] && [ "$(center)" = "1|unset|1|" ] \
     && grep -q 'clean_nav2_avoid=true' "$root/out" && grep -q 'clean_trim_parked=true' "$root/out" && grep -q 'clean_avoid_remember=true' "$root/out" \
     && grep -q 'dock_node_robots' "$root/out" && grep -q 'clean_home_dock=true' "$root/out" && grep -q 'clean_route_legs=true' "$root/out" \
     && grep -q 'clean_skip_parked=true' "$root/out" && grep -q 'clean_wait_near_m=0' "$root/out" && grep -q 'eta_profile=rpp' "$root/out" \
     && echo 0 || echo 1)"

# 70. HOSTS의 폴더(계정@주소:폴더): 그 로봇의 모든 명령이 그 폴더의 묶음으로 가고, 홈의 묶음(다른 사람 것)은 그대로다
used() { ls "$root/$1/logs" 2>/dev/null | grep -cE '^(started|start_ran|start_count|stop_called|bag_waiting|cpu_.*|last_tag.*)$'; }
F="pode1=pinky@robot-a pode2=pinky@robot-b pode3=pinky@robot-c:ifp_x"
setup; mkdir -p "$root/robot-c/ifp_x"; cp -a "$root/robot-c/nav2fleet_real" "$root/robot-c/ifp_x/"
FAKE_HOSTS="$F" run start t70 > "$root/out" 2>&1; rc=$?
check "폴더를 적은 로봇은 그 폴더의 묶음을 켠다(rc $rc)" \
  "$([ $rc = 0 ] && [ -e "$root/robot-c/ifp_x/nav2fleet_real/logs/started" ] && [ "$(used robot-c/nav2fleet_real)" = 0 ] && [ -e "$k1/logs/started" ] && [ -e "$k2/logs/started" ] && echo 0 || echo 1)"
FAKE_HOSTS="$F" run status > "$root/out" 2>&1
check "status도 그 폴더를 본다" "$([ "$(used robot-c/nav2fleet_real)" = 0 ] && echo 0 || echo 1)"
PROFILE=/no/such/profile FAKE_HOSTS="$F" run stop > "$root/out" 2>&1; rc=$?
check "stop은 프로필이 없어도 그 폴더의 묶음을 멈추고 홈의 묶음은 건드리지 않는다(rc $rc)" \
  "$([ $rc = 0 ] && [ -e "$root/robot-c/ifp_x/nav2fleet_real/logs/stop_called" ] && [ "$(used robot-c/nav2fleet_real)" = 0 ] && [ -e "$k1/logs/stop_called" ] && echo 0 || echo 1)"
# 폴더가 로봇에 없으면 홈으로 가지 않고 실패한다
setup; rm -rf "$root/robot-c/ifp_x"
FAKE_HOSTS="$F" run start t70b > "$root/out" 2>&1; rc=$?
check "폴더가 로봇에 없으면 아무 로봇도 켜지 않는다(rc $rc)" "$([ $rc = 1 ] && none_started && grep -q 'ifp_x/nav2fleet_real이 없다' "$root/out" && echo 0 || echo 1)"
FAKE_HOSTS="$F" run stop > "$root/out" 2>&1; rc=$?
check "폴더가 로봇에 없으면 stop은 실패를 알리고 홈의 묶음을 멈추지 않는다(rc $rc)" "$([ $rc = 1 ] && [ "$(used robot-c/nav2fleet_real)" = 0 ] && echo 0 || echo 1)"
for bad in : :a/b :.. ":/home/pinky" ':$(id)' :a:b; do
  FAKE_HOSTS="pode1=pinky@robot-a$bad pode2=pinky@robot-b" run stop > "$root/out" 2>&1; rc=$?
  check "틀린 폴더('$bad')를 거절(rc $rc)" "$([ $rc = 2 ] && grep -q 'bad HOSTS entry' "$root/out" && echo 0 || echo 1)"
done
# 71. 한 대의 라이다를 다른 묶음이 쓰고 있으면 아무 로봇도 켜지 않는다(빈 로봇은 통과)
setup; for k in "$k1" "$k2" "$root/robot-c/nav2fleet_real"; do cp "$here/../lidar_free.sh" "$k/"; done
touch "$root/lidar"; export LIDAR_DEV=$root/lidar
run start t71 > "$root/out" 2>&1; rc=$?
check "라이다가 비어 있으면 켠다(rc $rc)" "$([ $rc = 0 ] && echo 0 || echo 1)"
run stop > /dev/null 2>&1
setup; printf '#!/usr/bin/env bash\necho "lidar is already in use on this robot"; exit 1\n' > "$k2/lidar_free.sh"; chmod +x "$k2/lidar_free.sh"
run start t71b > "$root/out" 2>&1; rc=$?
check "한 대라도 라이다를 쓰는 묶음이 있으면 아무 로봇도 켜지 않는다(rc $rc)" \
  "$([ $rc = 1 ] && none_started && grep -q '\[pode2\] lidar is already in use' "$root/out" && echo 0 || echo 1)"
setup; rm "$root/robot-c/nav2fleet_real/lidar_free.sh"
run start t71c > "$root/out" 2>&1; rc=$?
check "라이다 검사가 없는 옛 묶음이 있으면 아무 로봇도 켜지 않는다(rc $rc)" \
  "$([ $rc = 1 ] && none_started && grep -q '\[pode3\] .*lidar_free.sh)가 없다' "$root/out" && echo 0 || echo 1)"
unset LIDAR_DEV
# 72. real_1217.conf(3대 실물 판): 청소 로봇까지 A3g · AMCL_ALPHA=0.05, Smac 2D는 운반 로봇만, EKF · 스캔 펴기는 끔
setup; PROFILE="$here/real_1217.conf" run start t72 > "$root/out" 2>&1; rc=$?
check "real_1217.conf: 세 대 모두 A3g와 AMCL_ALPHA=0.05, Smac 2D는 운반 로봇만(rc $rc, $(nav) $(lean loc))" \
  "$([ $rc = 0 ] && [ "$(nav)" = "a3g smac2d unset|a3g unset unset|a3g smac2d unset|" ] && [ "$(lean loc)" = "0.05 unset|0.05 unset|0.05 unset|" ] \
     && grep -q 'EKF=0 SCAN_DESKEW=0' "$root/out" && echo 0 || echo 1)"
check "real_1217.conf: IMU 녹화는 끄고 bag · cpu_log는 세 대 모두 남긴다($(lean imu) $(lean bag_imu))" \
  "$([ "$(lean imu)$(lean bag_imu)" = "unset|unset|unset|unset|unset|unset|" ] && ! grep -q 'IMU 녹화' "$root/out" \
     && [[ "$(lean cpu.pid)" =~ ^([1-9][0-9]*\|){3}$ ]] && echo 0 || echo 1)"
check "real_1217.conf: 비전 연결은 세 대, 금지 구역 탈출은 운반 로봇만($(lean vision) $(lean escape))" \
  "$([ "$(lean vision)" = "1|1|1|" ] && [ "$(lean escape)" = "1|unset|1|" ] && echo 0 || echo 1)"
check "real_1217.conf: 서 있는 동안 AMCL 다시 맞추기는 청소 로봇까지 세 대($(lean amclrefresh))" \
  "$([ "$(lean amclrefresh)" = "1|1|1|" ] && grep -q 'AMCL_REFRESH=1' "$root/out" && echo 0 || echo 1)"
check "real_1217.conf: 닿기 전 양보는 세 대 모두(청소 로봇 포함)($(lean earlyyield))" \
  "$([ "$(lean earlyyield)" = "1|1|1|" ] && grep -q '닿기 전 양보 1(모든 로봇)' "$root/out" && echo 0 || echo 1)"
run stop > /dev/null 2>&1
setup; BAG_COSTMAP=1 PROFILE="$here/real_1217.conf" run start t72b > "$root/out" 2>&1; rc=$?
check "real_1217.conf가 부르는 시연 프로필의 값보다도 명령행이 앞선다(rc $rc)" "$([ $rc = 0 ] && [ "$(cat "$k1/logs/bag_costmap")" = 1 ] && echo 0 || echo 1)"
run stop > /dev/null 2>&1
check "real_1217.conf: 진행 검사 3 s는 운반 로봇에만 넘기고 MPPI 잡음은 넘기지 않는다($(lean mppistuck))" \
  "$(setup; PROFILE="$here/real_1217.conf" run start t72c > "$root/out" 2>&1; r=$(lean mppistuck); run stop > /dev/null 2>&1
     [ "$r" = "3.0 unset|unset unset|3.0 unset|" ] && grep -q '진행 검사 3.0 s · MPPI 잡음 매 주기 0(운반 로봇만)' "$root/out" && echo 0 || echo 1)"
# 74. NAV_PROGRESS_S · MPPI_REGEN: 운반 로봇에만 붙는다(CLEANER_NAV=1이어도 청소 로봇에는 안 붙음). 틀린 값은 ssh도 안 부른다
setup; run start t74 > "$root/out" 2>&1; rc=$?; run stop > /dev/null 2>&1; u="unset unset"
check "NAV_PROGRESS_S · MPPI_REGEN이 없으면 넘기지 않는다(rc $rc, $(lean mppistuck))" \
  "$([ $rc = 0 ] && [ "$(lean mppistuck)" = "$u|$u|$u|" ] && echo 0 || echo 1)"
setup; NAV_PROGRESS_S=3 MPPI_REGEN=1 CLEANER_NAV=1 run start t74a > "$root/out" 2>&1; rc=$?; run stop > /dev/null 2>&1
check "NAV_PROGRESS_S=3 · MPPI_REGEN=1은 운반 로봇에만 넘긴다(rc $rc, $(lean mppistuck))" \
  "$([ $rc = 0 ] && [ "$(lean mppistuck)" = "3 1|unset unset|3 1|" ] && grep -q '진행 검사 3 s · MPPI 잡음 매 주기 1(운반 로봇만)' "$root/out" && echo 0 || echo 1)"
setup; MPPI_REGEN=0 run start t74b > "$root/out" 2>&1; rc=$?; run stop > /dev/null 2>&1
check "MPPI_REGEN=0은 넘기지 않는다(rc $rc, $(lean mppistuck))" \
  "$([ $rc = 0 ] && [ "$(lean mppistuck)" = "unset unset|unset unset|unset unset|" ] && echo 0 || echo 1)"
for bad in 1.9 10.5 0 x -3 '3;id' 3.0.0 $'3\n'; do  # $'3\n': 끝 줄바꿈이 원격 명령을 가르지 않게 ssh 전에 거절
  setup; rm -f "$root"/ssh_log.*; NAV_PROGRESS_S=$bad FAKE_LOG="$root/ssh_log" run start t74c > "$root/out" 2>&1; rc=$?
  check "틀린 NAV_PROGRESS_S($bad)는 아무 로봇도 안 켜고 ssh도 안 부른다(rc $rc)" \
    "$([ $rc = 2 ] && none_started && ! ls "$root"/ssh_log.* > /dev/null 2>&1 && grep -q 'bad NAV_PROGRESS_S' "$root/out" && echo 0 || echo 1)"
done
setup; MPPI_REGEN=yes run start t74d > "$root/out" 2>&1; rc=$?
check "틀린 MPPI_REGEN은 아무 로봇도 안 켠다(rc $rc)" "$([ $rc = 2 ] && none_started && grep -q 'bad MPPI_REGEN' "$root/out" && echo 0 || echo 1)"
setup; sed -i 's/NAV_PROGRESS_S/NAV_PROGRESS_X/g' "$k1/start.sh"
NAV_PROGRESS_S=3 run start t74e > "$root/out" 2>&1; rc=$?
check "start.sh가 NAV_PROGRESS_S를 모르는 묶음이면 아무 로봇도 안 켠다(rc $rc)" \
  "$([ $rc = 1 ] && none_started && grep -q 'start.sh는 NAV_PROGRESS_S를 쓰지 않는다' "$root/out" && echo 0 || echo 1)"

# 18~19. md5_check.sh: 커밋과 같으면 통과, 일반 파일을 같은 내용의 바깥 파일 링크로 바꾸면 다름
md5=$here/md5_check.sh
repo=$(git -C "$here" rev-parse --show-toplevel)
rev=$(git -C "$repo" rev-parse HEAD)
h=$root/robot-a
rm -rf "$h/nav2fleet_ws" "$h/nav2fleet_real"; mkdir -p "$h/nav2fleet_ws/src" "$h/nav2fleet_real" "$root/x"
git -C "$repo" archive "$rev" interfaces/fleet_interfaces pode/pode_fsm pode/pode_nav_config pode/pode_avoidance \
  pode/pode_peer_obstacles pode/pode_scan_filter pode/pode_dock pode/pode_plan_keep pode/pode_timing_shim | tar -x -C "$h/nav2fleet_ws/src"
git -C "$repo" cat-file -e "$rev:pode/pode_delay_comp" 2>/dev/null \
  && git -C "$repo" archive "$rev" pode/pode_delay_comp | tar -x -C "$h/nav2fleet_ws/src"   # deploy.sh처럼
git -C "$repo" cat-file -e "$rev:pode/pode_turn_band" 2>/dev/null \
  && git -C "$repo" archive "$rev" pode/pode_turn_band | tar -x -C "$h/nav2fleet_ws/src"    # deploy.sh처럼(12-13 15:40)
git -C "$repo" cat-file -e "$rev:pode/pode_aisle_first" 2>/dev/null \
  && git -C "$repo" archive "$rev" pode/pode_aisle_first | tar -x -C "$h/nav2fleet_ws/src"  # deploy.sh처럼(12-15 판)
for p in pode/pode_pose_relay pode/pode_cmd_watchdog pode/pode_rpp_center pode/pode_gyro_fix pode/pode_scan_deskew pode/pode_tray_filter; do  # deploy.sh처럼
  git -C "$repo" cat-file -e "$rev:$p" 2>/dev/null && git -C "$repo" archive "$rev" "$p" | tar -x -C "$h/nav2fleet_ws/src"
done
git -C "$repo" archive "$rev" tools/real_pode | tar -x -C "$root/x" && cp -a "$root/x/tools/real_pode/." "$h/nav2fleet_real/"
PATH="$root/bin:$PATH" FAKE_ROOT="$root" bash "$md5" "$rev" pinky@robot-a > "$root/out" 2>&1; rc=$?
check "md5_check 같음(rc $rc)" "$([ $rc = 0 ] && echo 0 || echo 1)"
mkdir -p "$h/ifp_x" && cp -a "$h/nav2fleet_ws" "$h/nav2fleet_real" "$h/ifp_x/" && mv "$h/nav2fleet_ws" "$h/hold_ws"
PATH="$root/bin:$PATH" FAKE_ROOT="$root" bash "$md5" "$rev" pinky@robot-a:ifp_x > "$root/out" 2>&1; rc=$?
check "md5_check 주소:폴더는 그 폴더를 본다(rc $rc)" "$([ $rc = 0 ] && grep -q 'robot-a:ifp_x 같음' "$root/out" && echo 0 || echo 1)"
mv "$h/hold_ws" "$h/nav2fleet_ws"
f=$h/nav2fleet_ws/src/pode/pode_fsm/package.xml
cp "$f" "$root/x/outside.xml" && rm "$f" && ln -s "$root/x/outside.xml" "$f"
PATH="$root/bin:$PATH" FAKE_ROOT="$root" bash "$md5" "$rev" pinky@robot-a > "$root/out" 2>&1; rc=$?
check "md5_check가 파일 → 링크 바꿈을 잡는다(rc $rc)" "$([ $rc != 0 ] && echo 0 || echo 1)"
# 20. 커밋에 pode_delay_comp(A3g용, deploy.sh가 보냄)가 있으면 md5_check도 본다: 로봇에 없으면 다름, 있으면 같음
if git -C "$repo" cat-file -e "$rev:pode/pode_delay_comp" 2>/dev/null; then
  rm -f "$f" && git -C "$repo" archive "$rev" pode/pode_fsm/package.xml | tar -x -C "$h/nav2fleet_ws/src"
  rm -rf "$h/nav2fleet_ws/src/pode/pode_delay_comp"
  PATH="$root/bin:$PATH" FAKE_ROOT="$root" bash "$md5" "$rev" pinky@robot-a > "$root/out" 2>&1; rc=$?
  check "md5_check가 로봇에 없는 pode_delay_comp를 잡는다(rc $rc)" "$([ $rc != 0 ] && echo 0 || echo 1)"
  git -C "$repo" archive "$rev" pode/pode_delay_comp | tar -x -C "$h/nav2fleet_ws/src"
  PATH="$root/bin:$PATH" FAKE_ROOT="$root" bash "$md5" "$rev" pinky@robot-a > "$root/out" 2>&1; rc=$?
  check "md5_check: pode_delay_comp까지 깔리면 같음(rc $rc)" "$([ $rc = 0 ] && echo 0 || echo 1)"
else
  echo "건너뜀: 커밋에 pode_delay_comp가 없다"
fi
# 21. 커밋에 pode_turn_band(NAV_CTL=tb용, deploy.sh가 보냄)가 있으면 md5_check도 본다: 로봇에 없으면 다름, 있으면 같음
if git -C "$repo" cat-file -e "$rev:pode/pode_turn_band" 2>/dev/null; then
  rm -rf "$h/nav2fleet_ws/src/pode/pode_turn_band"
  PATH="$root/bin:$PATH" FAKE_ROOT="$root" bash "$md5" "$rev" pinky@robot-a > "$root/out" 2>&1; rc=$?
  check "md5_check가 로봇에 없는 pode_turn_band를 잡는다(rc $rc)" "$([ $rc != 0 ] && echo 0 || echo 1)"
  git -C "$repo" archive "$rev" pode/pode_turn_band | tar -x -C "$h/nav2fleet_ws/src"
  PATH="$root/bin:$PATH" FAKE_ROOT="$root" bash "$md5" "$rev" pinky@robot-a > "$root/out" 2>&1; rc=$?
  check "md5_check: pode_turn_band까지 깔리면 같음(rc $rc)" "$([ $rc = 0 ] && echo 0 || echo 1)"
else
  echo "건너뜀: 커밋에 pode_turn_band가 없다"
fi

# 22. 커밋에 pode_aisle_first(AISLE_FIRST=1용, deploy.sh가 보냄)가 있으면 md5_check도 본다: 로봇에 없으면 다름, 있으면 같음
if git -C "$repo" cat-file -e "$rev:pode/pode_aisle_first" 2>/dev/null; then
  rm -rf "$h/nav2fleet_ws/src/pode/pode_aisle_first"
  PATH="$root/bin:$PATH" FAKE_ROOT="$root" bash "$md5" "$rev" pinky@robot-a > "$root/out" 2>&1; rc=$?
  check "md5_check가 로봇에 없는 pode_aisle_first를 잡는다(rc $rc)" "$([ $rc != 0 ] && echo 0 || echo 1)"
  git -C "$repo" archive "$rev" pode/pode_aisle_first | tar -x -C "$h/nav2fleet_ws/src"
  PATH="$root/bin:$PATH" FAKE_ROOT="$root" bash "$md5" "$rev" pinky@robot-a > "$root/out" 2>&1; rc=$?
  check "md5_check: pode_aisle_first까지 깔리면 같음(rc $rc)" "$([ $rc = 0 ] && echo 0 || echo 1)"
else
  echo "건너뜀: 커밋에 pode_aisle_first가 없다"
fi

# 77. EARLY_YIELD: POSE_HOLD와 같다. 1이면 세 대 모두(청소 로봇 포함)의 start.sh에 붙는다. 기본은 안 붙임
setup; run start t70 > /dev/null 2>&1; rc=$?; run stop > /dev/null 2>&1
check "EARLY_YIELD가 없으면 로봇에 넘기지 않는다(rc $rc, $(lean earlyyield))" "$([ $rc = 0 ] && [ "$(lean earlyyield)" = "unset|unset|unset|" ] && echo 0 || echo 1)"
setup; EARLY_YIELD=1 run start t70a > "$root/out" 2>&1; rc=$?; run stop > /dev/null 2>&1
check "EARLY_YIELD=1은 세 대 모두에 넘긴다(rc $rc, $(lean earlyyield))" \
  "$([ $rc = 0 ] && [ "$(lean earlyyield)" = "1|1|1|" ] && grep -q '닿기 전 양보 1(모든 로봇)' "$root/out" && echo 0 || echo 1)"
setup; EARLY_YIELD=yes run start t70b > "$root/out" 2>&1; rc=$?
check "틀린 EARLY_YIELD는 아무 로봇도 안 켠다(rc $rc)" "$([ $rc = 2 ] && none_started && grep -q 'bad EARLY_YIELD' "$root/out" && echo 0 || echo 1)"
setup; sed -i 's/EARLY_YIELD/EARLY_X/g' "$k1/start.sh"
EARLY_YIELD=1 run start t70c > "$root/out" 2>&1; rc=$?
check "start.sh가 EARLY_YIELD를 모르는 묶음이면 아무 로봇도 안 켠다(rc $rc)" "$([ $rc = 1 ] && none_started && grep -q 'start.sh는 EARLY_YIELD를 쓰지 않는다' "$root/out" && echo 0 || echo 1)"

# 78. DISCOVERY_SERVER · NET_DOMAIN: 따로 띄운 서버를 쓰면 start가 로봇 셋 모두에 같은 값을 준다. 없으면 명령에 없다
nets() { local h; for h in "${H[@]}"; do cat "$root/$h/nav2fleet_real/logs/net" 2>/dev/null || echo none; done | tr '\n' '|'; }
net_setup() { setup; local h; for h in "${H[@]}"; do sed -i '2i echo "${DISCOVERY_SERVER-unset},${NET_DOMAIN-unset}" > "$(dirname "$0")/logs/net"' "$root/$h/nav2fleet_real/start.sh"; done; }
net_setup; run start t71 > /dev/null 2>&1; rc=$?; run stop > /dev/null 2>&1; got=$(nets)
check "서버 · 도메인을 안 주면 로봇에 넘기지 않는다(rc $rc, $got)" "$([ $rc = 0 ] && [ "$got" = "unset,unset|unset,unset|unset,unset|" ] && echo 0 || echo 1)"
net_setup; DISCOVERY_SERVER=192.168.2.252:11812 NET_DOMAIN=16 run start t71a > /dev/null 2>&1; rc=$?; got=$(nets); w=192.168.2.252:11812,16
check "서버 · 도메인을 세 대 모두에 넘긴다(rc $rc, $got)" "$([ $rc = 0 ] && [ "$got" = "$w|$w|$w|" ] && echo 0 || echo 1)"
DISCOVERY_SERVER='x;y' NET_DOMAIN=z run stop > /dev/null 2>&1; rc=$?
check "틀린 서버 · 도메인이어도 정지는 된다(rc $rc)" "$([ $rc = 0 ] && none_started && echo 0 || echo 1)"
setup; DISCOVERY_SERVER='x;y' run start t71b > "$root/out" 2>&1; rc=$?
check "틀린 서버면 아무 로봇도 안 켠다(rc $rc)" "$([ $rc = 2 ] && none_started && grep -q 'bad DISCOVERY_SERVER' "$root/out" && echo 0 || echo 1)"

echo "실패 $fails"
exit $((fails > 0))
