#!/usr/bin/env bash
# robots.sh · md5_check.sh 시험: 가짜 ssh가 로봇마다 임시 HOME에서 원격 명령을 돌린다(로봇 · 네트워크 안 씀)
#   test_robots.sh [검사할 robots.sh]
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
HOME="$FAKE_ROOT/$h" exec bash -c "$cmd"
EOF
chmod +x "$root/bin/ssh"
H=(robot-a robot-b robot-c)
setup() {  # 로봇 셋의 가짜 실행 묶음을 새로 만든다
  local h k
  chmod -R u+w "$root"/robot-* 2>/dev/null
  for h in "${H[@]}"; do
    k="$root/$h/nav2fleet_real"
    rm -rf "${k:?}"; mkdir -p "$k/logs"
    printf '#!/usr/bin/env bash\ncd "$(dirname "$0")"; date +%%s.%%N >> logs/stop_called; [ -e fail_stop ] && exit 1; rm -f logs/started; echo stopped\n' > "$k/stop.sh"
    printf '#!/usr/bin/env bash\ncd "$(dirname "$0")"; [ -e fail_start ] && exit 1; sleep "${FAKE_START_DELAY:-0}"; echo x >> logs/start_count; touch logs/started logs/start_ran; echo "$* ${PEER_ROBOTS:-} ${DOCK_STUB:-}" > logs/start_args; echo started\n' > "$k/start.sh"
    printf '#!/usr/bin/env bash\ncd "$(dirname "$0")"; [ "$1" = start ] && { touch logs/bag_waiting; sleep "${FAKE_BAG_DELAY:-0}"; }; exit 0\n' > "$k/bag_record.sh"
    # 실물에서 본 것처럼 SIGINT를 무시하는 로거
    printf 'import signal, time\nsignal.signal(signal.SIGINT, signal.SIG_IGN)\nwhile True:\n    time.sleep(0.2)\n' > "$k/cpu_log.py"
    chmod +x "$k"/*.sh
  done
}
ALL="pode1=pinky@robot-a pode2=pinky@robot-b pode3=pinky@robot-c"
run() { PATH="$root/bin:$PATH" FAKE_ROOT="$root" CONF=/dev/null HOSTS="${FAKE_HOSTS-$ALL}" bash "$target" "$@"; }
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
FAKE_BAG_DELAY=2 run start t4 > "$root/out4" 2>&1 & sp=$!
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
for bad in "" "pode1=pinky@robot-a pode2=pinky@robot-b" "pode1=pinky@robot-a pode1=pinky@robot-b pode3=pinky@robot-c" \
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
FAKE_START_DELAY=2 run start t14a > /dev/null 2>&1 & sa=$!
sleep 0.5; run start t14b > "$root/out14" 2>&1 & sb=$!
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

# 17. 정지 표시가 이 시작보다 옛것일 때만 지우고 출발한다. 시각이 같거나 새것이면 출발하지 않고 표시를 남긴다
setup
for h in "${H[@]}"; do touch -d '1 hour ago' "$root/$h/nav2fleet_real/logs/estop.flag"; done
run start t17a > /dev/null 2>&1; rc=$?
check "옛 정지 표시는 지우고 출발한다(rc $rc)" "$([ $rc = 0 ] && ! none_started && echo 0 || echo 1)"
run stop > /dev/null 2>&1
setup
for h in "${H[@]}"; do touch -d '1 hour' "$root/$h/nav2fleet_real/logs/estop.flag"; done
run start t17b > "$root/out" 2>&1; rc=$?
left=$(ls "$root"/robot-*/nav2fleet_real/logs/estop.flag 2>/dev/null | wc -l)
junk=$(ls "$root"/robot-*/nav2fleet_real/logs/ 2>/dev/null | grep -c 'start_req')
check "옛것이 아닌 정지 표시면 출발하지 않고 표시를 남긴다(rc $rc, 표시 $left대, 남은 요청 파일 $junk)" \
  "$([ $rc != 0 ] && none_started && [ "$left" = 3 ] && [ "$junk" = 0 ] && echo 0 || echo 1)"

# 18~19. md5_check.sh: 커밋과 같으면 통과, 일반 파일을 같은 내용의 바깥 파일 링크로 바꾸면 다름
md5=$here/md5_check.sh
repo=$(git -C "$here" rev-parse --show-toplevel)
rev=$(git -C "$repo" rev-parse HEAD)
h=$root/robot-a
rm -rf "$h/nav2fleet_ws" "$h/nav2fleet_real"; mkdir -p "$h/nav2fleet_ws/src" "$h/nav2fleet_real" "$root/x"
git -C "$repo" archive "$rev" interfaces/fleet_interfaces pode/pode_fsm pode/pode_nav_config pode/pode_avoidance \
  pode/pode_peer_obstacles pode/pode_scan_filter pode/pode_dock pode/pode_plan_keep pode/pode_timing_shim | tar -x -C "$h/nav2fleet_ws/src"
git -C "$repo" archive "$rev" tools/real_pode | tar -x -C "$root/x" && cp -a "$root/x/tools/real_pode/." "$h/nav2fleet_real/"
PATH="$root/bin:$PATH" FAKE_ROOT="$root" bash "$md5" "$rev" pinky@robot-a > "$root/out" 2>&1; rc=$?
check "md5_check 같음(rc $rc)" "$([ $rc = 0 ] && echo 0 || echo 1)"
f=$h/nav2fleet_ws/src/pode/pode_fsm/package.xml
cp "$f" "$root/x/outside.xml" && rm "$f" && ln -s "$root/x/outside.xml" "$f"
PATH="$root/bin:$PATH" FAKE_ROOT="$root" bash "$md5" "$rev" pinky@robot-a > "$root/out" 2>&1; rc=$?
check "md5_check가 파일 → 링크 바꿈을 잡는다(rc $rc)" "$([ $rc != 0 ] && echo 0 || echo 1)"

echo "실패 $fails"
exit $((fails > 0))
