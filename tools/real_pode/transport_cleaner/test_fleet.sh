#!/usr/bin/env bash
# fleet.sh · fleet_params.sh 시험: 임시 git 저장소에 키트를 복사하고 가짜 ros2(인자만 남김) · 가짜 fleet_core로 돌린다(ROS · 로봇 안 씀)
#   [BASE_REV=<커밋>] test_fleet.sh   # BASE_REV를 주면 그 커밋의 fleet.sh와 앞뒤 비교도 한다. PyYAML과 저장소 fleet_core가 있으면 진짜 load_params 확인도 한다
set -uo pipefail
here=$(dirname "$(readlink -f "$0")")
repo0=$(git -C "$here" rev-parse --show-toplevel)
BASE_REV=${BASE_REV:-}   # 앞뒤 비교는 줄 때만(예: BASE_REV=a3b81e005, 시연 프로필을 넣기 전 main)
root=$(mktemp -d)
trap 'rm -rf -- "$root"' EXIT
mkdir -p "$root/newkit" "$root/oldkit" "$root/bin" "$root/py/fleet_core/common"
cp "$here/conf.sh" "$here/fleet.sh" "$here/fleet_params.sh" "$here/vision.sh" "$root/newkit/"
have_old=0
if [ -n "$BASE_REV" ] && git -C "$repo0" cat-file -e "$BASE_REV:tools/real_pode/transport_cleaner/fleet.sh" 2>/dev/null; then
  for f in fleet.sh conf.sh; do git -C "$repo0" show "$BASE_REV:tools/real_pode/transport_cleaner/$f" > "$root/oldkit/$f"; done
  have_old=1
fi
real_yaml=$repo0/pc/fleet_core/fleet_core/data/fleet_params.yaml
unset GIT_DIR GIT_WORK_TREE   # 아래 임시 저장소는 따로 쓴다

# 가짜 ros2: 받은 인자를 한 줄에 하나씩 남긴다. 검출 launch면 따로 적고 끝내라고 할 때까지 돈다
cat > "$root/bin/ros2" <<'EOF'
#!/usr/bin/env bash
if [ "$2" = pode_vision ]; then
  trap 'echo "end $$" >> "$FAKE_ARGV.vision"; exit 0' INT   # 진짜 launch처럼 INT로 끝난다(무시한 채 시작했으면 안 끝난다)
  echo "$*" >> "$FAKE_ARGV.vision"
  [ -n "${FAKE_TRACKS_DIE:-}" ] && [[ $* == *tracks:=true* ]] && exit 1
  while :; do sleep 0.1; done
fi
printf "%s\n" "$@" > "$FAKE_ARGV"
sleep "${FAKE_FLEET_S:-0}"
[ -z "${FAKE_TRACKS_DIE:-}" ] || grep -c '^end' "$FAKE_ARGV.vision" > "$FAKE_ARGV.ends"   # 관제가 끝나는 순간 이미 끝난 검출 수
exit 0
EOF
# 가짜 YOLO 파이썬: 확인(-)은 FAKE_VPY_RC로 끝나고, 포트 물음(-c)에는 4000을 답한다
cat > "$root/bin/vpy" <<'EOF'
#!/usr/bin/env bash
[ "$1" = - ] && { cat > /dev/null; exit "${FAKE_VPY_RC:-0}"; }
echo 4000
EOF
chmod +x "$root/bin/ros2" "$root/bin/vpy"
# 가짜 추적 노드: vision.sh가 import로 있는지 본다. FAKE_NO_TRACKS면 새로 빌드하지 않은 PC처럼 없다
mkdir -p "$root/py/pode_vision"; : > "$root/py/pode_vision/__init__.py"
printf 'import os\nif os.environ.get("FAKE_NO_TRACKS"):\n    raise ImportError("no track_node")\n' > "$root/py/pode_vision/track_node.py"
# 가짜 fleet_core: "키: 값" 줄만 읽는다(기본 파일은 FAKE_PARAMS_DEFAULT)
: > "$root/py/fleet_core/__init__.py"; : > "$root/py/fleet_core/common/__init__.py"
cat > "$root/py/fleet_core/common/params.py" <<'EOF'
import dataclasses, os, re
from pathlib import Path


def _v(s):
    if s in ("true", "false"):
        return s == "true"
    for t in (int, float):
        try:
            return t(s)
        except ValueError:
            pass
    return s


def load_params(path=None):
    if path and os.environ.get("FAKE_LOAD_FAIL"):
        raise ValueError("FAKE_LOAD_FAIL")
    d = {}
    for line in Path(path or os.environ["FAKE_PARAMS_DEFAULT"]).read_text(encoding="utf-8").splitlines():
        m = re.match(r"^([a-z_0-9]+):\s*([^#\s]+)", line)
        if m:
            d[m[1]] = _v(m[2])
    return dataclasses.make_dataclass("P", list(d))(**d)
EOF

# 원본 params 셋: plain(dock_front · 원호 키 없음 = main a3b81e005 모양), dock(+dock_front: true), full(+원호 키), edge1(full에 가장자리 1)
grep -vE '^(dock_front|clean_edge_corner_radius_m):' "$real_yaml" > "$root/plain.yaml"
sed '1a dock_front: true              # 시험용' "$root/plain.yaml" > "$root/dock.yaml"
sed '/^clean_edge_every:/a clean_edge_corner_radius_m: 0  # 시험용' "$root/dock.yaml" > "$root/full.yaml"
sed -E 's/^clean_edge_every: *[0-9]+/clean_edge_every: 1/' "$root/full.yaml" > "$root/edge1.yaml"
grep -vE '^clean_edge_(gap_m|end_in_m):' "$root/edge1.yaml" > "$root/noedgekey.yaml"
grep -vE '^dock_exit_replan:' "$root/plain.yaml" > "$root/nokey.yaml"
grep -vE '^clean_avoid:' "$root/plain.yaml" > "$root/noca.yaml"
grep -vE '^clean_home_dock:' "$root/dock.yaml" > "$root/nochd.yaml"
grep -vE '^(clean_route_legs|clean_wait_near_m|clean_skip_parked|clean_nav2_avoid|clean_trim_parked|clean_avoid_remember|clean_avoid_near_shelf|clean_avoid_edge|clean_avoid_hold|clean_avoid_sweep|clean_hold_eta|clean_no_prewait|clean_yield_fast|clean_close_on_pose|clean_close_margin_m|clean_close_skip_dock|start_settle_s|clean_home_meet|clean_conflict_skip_start|clean_rejoin_check|clean_yield_band_ahead|clean_yield_margin_zero|clean_private_leave|clean_private_goal_m|clean_share|eta_profile):' "$root/plain.yaml" > "$root/nonew.yaml"
sed -E 's/^clean_avoid: *false/clean_avoid: true/' "$root/plain.yaml" > "$root/caon.yaml"
sed -E 's/^clean_max_laps: /clean_max_laps:  /' "$root/plain.yaml" > "$root/badspace.yaml"
grep -q '^clean_edge_every: 0' "$root/plain.yaml" || { echo "준비 실패: 원본에 clean_edge_every: 0이 없다"; exit 1; }

mkrepo() {  # 이름 원본yaml 키트폴더
  local r=$root/$1
  mkdir -p "$r/tools/real_pode/transport_cleaner" "$r/pc/fleet_core/fleet_core/data"
  cp "$3"/*.sh "$r/tools/real_pode/transport_cleaner/"
  cp "$2" "$r/pc/fleet_core/fleet_core/data/fleet_params.yaml"
  printf 'export ROS_DOMAIN_ID=${ROS_DOMAIN_ID:-0}\n' > "$r/tools/real_pode/pc_env.sh"
  git -C "$r" init -q && git -C "$r" add -A && git -C "$r" -c user.name=t -c user.email=t@t commit -qm t
}
for y in plain dock full edge1 badspace nokey noca caon nochd nonew noedgekey; do mkrepo "$y" "$root/$y.yaml" "$root/newkit"; done
[ $have_old = 1 ] && mkrepo old_plain "$root/plain.yaml" "$root/oldkit"
mkrepo real "$real_yaml" "$root/newkit"

n=0 rc=0 A= P= O=
# go 저장소 [VAR=값 ...]: fleet.sh를 돌린다. rc, A(ros2 인자, 안 불렸으면 빈 값), P(params 사본 경로), O(출력)
# TAG는 GO_TAG(기본 t<번호>), GO_TAG=-면 TAG를 주지 않는다(프로필이 정하게)
go() {
  local r=$1 tag=${GO_TAG:-t$((n + 1))} targ=(); shift; n=$((n + 1))
  [ "$tag" = - ] || targ=(TAG="$tag")
  rm -f "$root/argv"
  O=$(env -u PROFILE -u TAG -u CONF -u DOCK_FRONT -u DOCK_MODE -u ALLOW_DOCK_NODE -u CLEAN_EDGE_EVERY -u CLEAN_CORNER_R -u CLEAN_EDGE_GAP_M -u CLEAN_EDGE_END_IN_M -u DOCK_EXIT_REPLAN -u KEEPOUT_BACKOUT -u CLEAN_AVOID -u CLEAN_DOCK -u CLEAN_ROUTE_LEGS -u CLEAN_WAIT_NEAR_M -u CLEAN_SKIP_PARKED -u CLEAN_NAV2_AVOID -u CLEAN_TRIM_PARKED -u CLEAN_AVOID_REMEMBER -u CLEAN_AVOID_NEAR_SHELF -u CLEAN_AVOID_EDGE -u CLEAN_AVOID_HOLD -u CLEAN_AVOID_SWEEP -u CLEAN_HOLD_ETA -u CLEAN_NO_PREWAIT -u CLEAN_YIELD_FAST -u CLEAN_CLOSE_ON_POSE -u CLEAN_CLOSE_MARGIN_M -u CLEAN_CLOSE_SKIP_DOCK -u START_SETTLE_S -u CLEAN_HOME_MEET -u CLEAN_CONFLICT_SKIP_START -u CLEAN_REJOIN_CHECK -u CLEAN_YIELD_BAND_AHEAD -u CLEAN_YIELD_MARGIN_ZERO -u CLEAN_PRIVATE_LEAVE -u CLEAN_PRIVATE_GOAL_M -u CLEAN_SHARE -u ETA_PROFILE -u FAKE_ARMS -u VISION_LINK -u VISION_PYTHON -u VISION_TRACKS \
    -u CLEAN_MAX_LAPS -u HOSTS -u CLEANER PATH="$root/bin:$PATH" PYTHONPATH="${PYP:-$root/py}" \
    FAKE_PARAMS_DEFAULT="$root/$r/pc/fleet_core/fleet_core/data/fleet_params.yaml" FAKE_ARGV="$root/argv" \
    CONF=/dev/null ROBOTS="pode1 pode2 pode3" OUT="$root/out_$r" "${targ[@]}" "$@" \
    bash "$root/$r/tools/real_pode/transport_cleaner/fleet.sh" 2>&1); rc=$?
  A=$(cat "$root/argv" 2>/dev/null)
  P=$root/out_$r/fleet_params_$tag.yaml
  T=$root/out_$r/fleet_$tag.jsonl
}
fails=0
check() { if [ "$2" = 0 ]; then echo "통과: $1"; else echo "실패: $1"; fails=$((fails + 1)); [ -n "${O:-}" ] && echo "$O" | sed 's/^/    /'; fi; }
has() { grep -qxF -- "$1" <<< "$A"; }
key() { grep -E "^$1:" "$P" | sed -E "s/^$1: *([^ ]*).*/\\1/"; }
ndiff() { diff "$1" "$P" | grep -c '^>'; }   # 원본과 다른 줄 수
refused() {  # 거절: 0이 아니고, ros2를 부르지 않고, 기록 · params · 임시 파일을 남기지 않는다
  [ $rc != 0 ] && [ -z "$A" ] && [ ! -e "$T" ] && [ ! -e "$P" ] && ! ls "$root/out_$1"/.fleet_params_* > /dev/null 2>&1
}
started() { [ $rc = 0 ] && [ -n "$A" ]; }

# 1. 앞뒤 비교: 새 키 없이는 ros2 launch 인자와 params 사본이 BASE_REV의 fleet.sh와 같다(기록 폴더 경로 · TAG만 맞춤)
if [ $have_old = 1 ]; then
  go old_plain; a_old=$(sed "s#$root/out_old_plain#OUT#g; s#t$n#TAG#g" <<< "$A"); p_old=$P; rc_old=$rc
  go plain; a_new=$(sed "s#$root/out_plain#OUT#g; s#t$n#TAG#g" <<< "$A")
  check "새 키 없이는 launch 인자 · params가 $BASE_REV와 같다(rc $rc_old/$rc, 인자 $(wc -l <<< "$a_new")개)" \
    "$([ $rc_old = 0 ] && [ $rc = 0 ] && [ -n "$a_old" ] && [ "$a_old" = "$a_new" ] && cmp -s "$p_old" "$P" && echo 0 || echo 1)"
  go old_plain CLEAN_MAX_LAPS=3; a_old=$(sed "s#$root/out_old_plain#OUT#g; s#t$n#TAG#g" <<< "$A"); p_old=$P
  go plain CLEAN_MAX_LAPS=3; a_new=$(sed "s#$root/out_plain#OUT#g; s#t$n#TAG#g" <<< "$A")
  check "CLEAN_MAX_LAPS=3도 $BASE_REV와 같다" "$([ "$a_old" = "$a_new" ] && cmp -s "$p_old" "$P" && [ "$(key clean_max_laps)" = 3 ] && echo 0 || echo 1)"
else
  echo "건너뜀: 앞뒤 비교(BASE_REV가 없거나 이 저장소에 없음: '$BASE_REV'. BASE_REV=<커밋>을 주면 그 커밋의 fleet.sh와 비교)"
fi
go plain
check "기본: dock_wait_robots, fake_arms 없음, 바뀐 줄은 clean_max_laps 하나(rc $rc)" \
  "$(started && has 'dock_wait_robots:=pode1 pode2 pode3' && ! grep -q '^fake_arms' <<< "$A" && [ "$(ndiff "$root/plain.yaml")" = 1 ] \
     && grep -q 'params clean_max_laps=1, 도킹 dock_wait_robots, 가짜 팔 기본' <<< "$O" && echo 0 || echo 1)"

# 2. DOCK_FRONT · DOCK_MODE
for v in "" false; do
  go dock ${v:+DOCK_FRONT=$v}
  check "원본에 dock_front가 있으면 DOCK_FRONT='${v}'는 false로 쓴다(rc $rc)" \
    "$(started && [ "$(key dock_front)" = false ] && [ "$(ndiff "$root/dock.yaml")" = 2 ] && has 'dock_wait_robots:=pode1 pode2 pode3' \
       && grep -q 'dock_front=false' <<< "$O" && echo 0 || echo 1)"
done
go plain DOCK_FRONT=false
check "원본에 dock_front가 없으면 DOCK_FRONT=false여도 그대로 둔다(rc $rc)" \
  "$(started && ! grep -q '^dock_front' "$P" && [ "$(ndiff "$root/plain.yaml")" = 1 ] && echo 0 || echo 1)"
go dock DOCK_FRONT=true
check "DOCK_FRONT=true(DOCK_MODE wait)는 거절" "$(refused dock && grep -q '주차 Dock' <<< "$O" && echo 0 || echo 1)"
go plain DOCK_FRONT=true DOCK_MODE=node ALLOW_DOCK_NODE=1
check "원본에 dock_front가 없으면 DOCK_FRONT=true 거절" "$(refused plain && echo 0 || echo 1)"
go dock DOCK_FRONT=true DOCK_MODE=node
check "DOCK_MODE=node는 ALLOW_DOCK_NODE=1 없이 거절" "$(refused dock && grep -q 'ALLOW_DOCK_NODE=1로 켠다' <<< "$O" && echo 0 || echo 1)"
go dock DOCK_FRONT=true DOCK_MODE=node ALLOW_DOCK_NODE=1
check "DOCK_MODE=node + DOCK_FRONT=true + ALLOW_DOCK_NODE=1은 dock_node_robots와 경고(rc $rc)" \
  "$(started && has 'dock_node_robots:=pode1 pode2 pode3' && ! grep -q '^dock_wait_robots' <<< "$A" && [ "$(key dock_front)" = true ] \
     && grep -q '경고: DOCK_MODE=node' <<< "$O" && echo 0 || echo 1)"
for bad in "DOCK_MODE=node ALLOW_DOCK_NODE=1" "DOCK_MODE=node DOCK_FRONT=false ALLOW_DOCK_NODE=1" "DOCK_MODE=x" "DOCK_FRONT=yes"; do
  # shellcheck disable=SC2086
  go dock $bad
  check "거절: $bad" "$(refused dock && echo 0 || echo 1)"
done

# 3. CLEAN_EDGE_EVERY · CLEAN_CORNER_R
go plain CLEAN_EDGE_EVERY=1 CLEAN_CORNER_R=0.12
check "원호 키가 없는 트리는 CLEAN_CORNER_R 거절" "$(refused plain && grep -q '모서리 원호 코드가 없다' <<< "$O" && echo 0 || echo 1)"
go full CLEAN_CORNER_R=0.12
check "가장자리 바퀴 0(원본)에서 CLEAN_CORNER_R=0.12 거절" "$(refused full && grep -q '효과가 없다' <<< "$O" && echo 0 || echo 1)"
go edge1 CLEAN_EDGE_EVERY=0 CLEAN_CORNER_R=0.12
check "CLEAN_EDGE_EVERY=0이면 원본이 1이어도 CLEAN_CORNER_R=0.12 거절" "$(refused edge1 && echo 0 || echo 1)"
go edge1 CLEAN_CORNER_R=0.12
check "원본 가장자리 1이면 CLEAN_CORNER_R=0.12만 줘도 쓴다(rc $rc)" \
  "$(started && [ "$(key clean_edge_corner_radius_m)" = 0.12 ] && echo 0 || echo 1)"
go full CLEAN_EDGE_EVERY=1 CLEAN_CORNER_R=0.12
check "CLEAN_EDGE_EVERY=1 + CLEAN_CORNER_R=0.12를 쓰고 바뀐 줄은 넷(rc $rc)" \
  "$(started && [ "$(key clean_edge_every)" = 1 ] && [ "$(key clean_edge_corner_radius_m)" = 0.12 ] && [ "$(ndiff "$root/full.yaml")" = 4 ] \
     && grep -q 'clean_edge_every=1 clean_edge_corner_radius_m=0.12' <<< "$O" && echo 0 || echo 1)"
go full CLEAN_CORNER_R=0
check "CLEAN_CORNER_R=0은 가장자리 바퀴 없이도 받는다(rc $rc)" "$(started && [ "$(key clean_edge_corner_radius_m)" = 0 ] && echo 0 || echo 1)"
for r in 0.10 0.15; do
  go full CLEAN_EDGE_EVERY=1 CLEAN_CORNER_R=$r
  check "CLEAN_CORNER_R=$r 받음(rc $rc)" "$(started && [ "$(key clean_edge_corner_radius_m)" = $r ] && echo 0 || echo 1)"
done
for r in 0.09 0.16 0.155 abc -0.1 .12; do
  go full CLEAN_EDGE_EVERY=1 CLEAN_CORNER_R=$r
  check "CLEAN_CORNER_R=$r 거절" "$(refused full && echo 0 || echo 1)"
done
go full CLEAN_EDGE_EVERY=1 CLEAN_CORNER_R=0.12 CLEAN_EDGE_GAP_M=0.045 CLEAN_EDGE_END_IN_M=0.075
check "가장자리 틈 · 끝점까지 쓰고 바뀐 줄은 여섯(rc $rc)" \
  "$(started && [ "$(key clean_edge_gap_m)" = 0.045 ] && [ "$(key clean_edge_end_in_m)" = 0.075 ] && [ "$(ndiff "$root/full.yaml")" = 6 ] \
     && grep -q 'clean_edge_gap_m=0.045 clean_edge_end_in_m=0.075' <<< "$O" && echo 0 || echo 1)"
for kv in CLEAN_EDGE_GAP_M=0.045 CLEAN_EDGE_END_IN_M=0.075; do
  go full "$kv"
  check "가장자리 바퀴 0에서 $kv 거절" "$(refused full && grep -q '효과가 없다' <<< "$O" && echo 0 || echo 1)"
  go noedgekey "$kv"
  check "원본에 키가 없으면 $kv 거절" "$(refused noedgekey && grep -q '키가 없다' <<< "$O" && echo 0 || echo 1)"
  go full "${kv%%=*}=0"
  check "${kv%%=*}=0은 가장자리 바퀴 없이도 받는다(rc $rc)" "$(started && echo 0 || echo 1)"
done
for kv in CLEAN_EDGE_GAP_M=0.02 CLEAN_EDGE_GAP_M=0.07 CLEAN_EDGE_GAP_M=x CLEAN_EDGE_END_IN_M=0.02 CLEAN_EDGE_END_IN_M=0.11 CLEAN_EDGE_END_IN_M=-1; do
  go edge1 "$kv"
  check "$kv 거절" "$(refused edge1 && echo 0 || echo 1)"
done
go plain CLEAN_EDGE_EVERY=2
check "CLEAN_EDGE_EVERY=2를 쓴다(rc $rc)" "$(started && [ "$(key clean_edge_every)" = 2 ] && [ "$(ndiff "$root/plain.yaml")" = 2 ] && echo 0 || echo 1)"
for e in x -1 1.5; do
  go plain CLEAN_EDGE_EVERY=$e
  check "CLEAN_EDGE_EVERY=$e 거절" "$(refused plain && echo 0 || echo 1)"
done

# 3b. DOCK_EXIT_REPLAN
grep -q '^dock_exit_replan: false' "$root/plain.yaml" || { echo "준비 실패: 원본에 dock_exit_replan: false가 없다"; exit 1; }
go plain
check "DOCK_EXIT_REPLAN이 비면 그대로 두고 PARAM_KEYS에 없다(rc $rc)" \
  "$(started && [ "$(key dock_exit_replan)" = false ] && [ "$(ndiff "$root/plain.yaml")" = 1 ] && ! grep -q 'dock_exit_replan' <<< "$O" && echo 0 || echo 1)"
go plain DOCK_EXIT_REPLAN=true
check "DOCK_EXIT_REPLAN=true를 쓰고 바뀐 줄은 둘(rc $rc)" \
  "$(started && [ "$(key dock_exit_replan)" = true ] && [ "$(ndiff "$root/plain.yaml")" = 2 ] && grep -q 'dock_exit_replan=true' <<< "$O" && echo 0 || echo 1)"
go plain DOCK_EXIT_REPLAN=false
check "DOCK_EXIT_REPLAN=false를 쓴다(rc $rc)" \
  "$(started && [ "$(key dock_exit_replan)" = false ] && [ "$(ndiff "$root/plain.yaml")" = 1 ] && grep -q 'dock_exit_replan=false' <<< "$O" && echo 0 || echo 1)"
for v in 1 yes True TRUE 0; do
  go plain DOCK_EXIT_REPLAN=$v
  check "DOCK_EXIT_REPLAN=$v 거절" "$(refused plain && echo 0 || echo 1)"
done
go nokey DOCK_EXIT_REPLAN=true
check "원본에 dock_exit_replan 키가 없으면 DOCK_EXIT_REPLAN=true 거절" "$(refused nokey && grep -q 'dock_exit_replan 키가 없다' <<< "$O" && echo 0 || echo 1)"
go nokey
check "키가 없는 원본도 DOCK_EXIT_REPLAN이 비면 그대로 돈다(rc $rc)" "$(started && ! grep -q '^dock_exit_replan' "$P" && echo 0 || echo 1)"

# 3b-2. KEEPOUT_BACKOUT
go plain
check "KEEPOUT_BACKOUT이 비면 그대로 두고 PARAM_KEYS에 없다(rc $rc)" \
  "$(started && [ "$(key keepout_backout)" = false ] && [ "$(ndiff "$root/plain.yaml")" = 1 ] && ! grep -q 'keepout_backout' <<< "$O" && echo 0 || echo 1)"
go plain KEEPOUT_BACKOUT=true
check "KEEPOUT_BACKOUT=true를 쓰고 바뀐 줄은 둘(rc $rc)" \
  "$(started && [ "$(key keepout_backout)" = true ] && [ "$(ndiff "$root/plain.yaml")" = 2 ] && grep -q 'keepout_backout=true' <<< "$O" && echo 0 || echo 1)"
go plain KEEPOUT_BACKOUT=1
check "KEEPOUT_BACKOUT=1 거절" "$(refused plain && echo 0 || echo 1)"

# 3c. CLEAN_AVOID(청소 줄 위 물건 돌아가기, 사용자 12-13 23:45 월요일 켬)
grep -q '^clean_avoid: false' "$root/plain.yaml" || { echo "준비 실패: 원본에 clean_avoid: false가 없다"; exit 1; }
go plain
check "CLEAN_AVOID가 비면 그대로 두고 PARAM_KEYS에 없다(rc $rc)" \
  "$(started && [ "$(key clean_avoid)" = false ] && [ "$(ndiff "$root/plain.yaml")" = 1 ] && ! grep -q 'clean_avoid' <<< "$O" && echo 0 || echo 1)"
go plain CLEAN_AVOID=true
check "CLEAN_AVOID=true를 쓰고 바뀐 줄은 둘(rc $rc)" \
  "$(started && [ "$(key clean_avoid)" = true ] && [ "$(ndiff "$root/plain.yaml")" = 2 ] && grep -q 'clean_avoid=true' <<< "$O" && echo 0 || echo 1)"
# 값 뒤(주석)는 원본 줄 그대로
tail_of() { grep -E '^clean_avoid:' "$1" | sed -E 's/^clean_avoid: *[a-z]+//'; }
check "CLEAN_AVOID=true가 clean_avoid 줄의 주석을 그대로 둔다" \
  "$([ -n "$(tail_of "$root/plain.yaml")" ] && [ "$(tail_of "$P")" = "$(tail_of "$root/plain.yaml")" ] && echo 0 || echo 1)"
# 원본이 켜져 있으면 false가 실제로 끈다(빈 값은 원본 그대로 켜진 채)
grep -q '^clean_avoid: true' "$root/caon.yaml" || { echo "준비 실패: caon.yaml에 clean_avoid: true가 없다"; exit 1; }
go caon CLEAN_AVOID=false
check "원본이 true면 CLEAN_AVOID=false가 끈다(바뀐 줄 둘, rc $rc)" \
  "$(started && [ "$(key clean_avoid)" = false ] && [ "$(ndiff "$root/caon.yaml")" = 2 ] && grep -q 'clean_avoid=false' <<< "$O" \
     && [ "$(tail_of "$P")" = "$(tail_of "$root/caon.yaml")" ] && echo 0 || echo 1)"
go caon
check "원본이 true면 빈 CLEAN_AVOID는 켜진 채 둔다(rc $rc)" "$(started && [ "$(key clean_avoid)" = true ] && echo 0 || echo 1)"
go plain CLEAN_AVOID=false
check "CLEAN_AVOID=false를 쓴다(rc $rc)" \
  "$(started && [ "$(key clean_avoid)" = false ] && [ "$(ndiff "$root/plain.yaml")" = 1 ] && grep -q 'clean_avoid=false' <<< "$O" && echo 0 || echo 1)"
for v in yes 1 True; do
  go plain CLEAN_AVOID=$v
  check "CLEAN_AVOID=$v 거절" "$(refused plain && echo 0 || echo 1)"
done
go noca CLEAN_AVOID=true
check "원본에 clean_avoid 키가 없으면 CLEAN_AVOID=true 거절" "$(refused noca && grep -q 'clean_avoid 키가 없다' <<< "$O" && echo 0 || echo 1)"
go noca
check "키가 없는 원본도 CLEAN_AVOID가 비면 그대로 돈다(rc $rc)" "$(started && ! grep -q '^clean_avoid:' "$P" && echo 0 || echo 1)"

# 3d. CLEAN_DOCK(청소 집 칸 마커 도킹, 사용자 12-14). true는 DOCK_MODE=node일 때만
grep -q '^clean_home_dock: false' "$root/dock.yaml" || { echo "준비 실패: 원본에 clean_home_dock: false가 없다"; exit 1; }
go dock DOCK_FRONT=true DOCK_MODE=node ALLOW_DOCK_NODE=1
check "CLEAN_DOCK가 비면 그대로 두고 PARAM_KEYS에 없다(rc $rc)" \
  "$(started && [ "$(key clean_home_dock)" = false ] && ! grep -q 'clean_home_dock' <<< "$O" && echo 0 || echo 1)"
go dock DOCK_FRONT=true DOCK_MODE=node ALLOW_DOCK_NODE=1 CLEAN_DOCK=true
check "DOCK_MODE=node에서 CLEAN_DOCK=true를 쓴다(rc $rc)" \
  "$(started && [ "$(key clean_home_dock)" = true ] && grep -q 'clean_home_dock=true' <<< "$O" && echo 0 || echo 1)"
go dock CLEAN_DOCK=true
check "DOCK_MODE=node가 아니면 CLEAN_DOCK=true 거절" "$(refused dock && grep -q 'DOCK_MODE=node' <<< "$O" && echo 0 || echo 1)"
go dock CLEAN_DOCK=false
check "CLEAN_DOCK=false는 대역 모드에서도 쓴다(rc $rc)" \
  "$(started && [ "$(key clean_home_dock)" = false ] && grep -q 'clean_home_dock=false' <<< "$O" && echo 0 || echo 1)"
for v in yes 1 True; do
  go dock DOCK_FRONT=true DOCK_MODE=node ALLOW_DOCK_NODE=1 CLEAN_DOCK=$v
  check "CLEAN_DOCK=$v 거절" "$(refused dock && echo 0 || echo 1)"
done
go nochd DOCK_FRONT=true DOCK_MODE=node ALLOW_DOCK_NODE=1 CLEAN_DOCK=true
check "원본에 clean_home_dock 키가 없으면 CLEAN_DOCK=true 거절" "$(refused nochd && grep -q 'clean_home_dock 키가 없다' <<< "$O" && echo 0 || echo 1)"

# 3e. 12-14 새 관제 스위치: CLEAN_ROUTE_LEGS · CLEAN_SKIP_PARKED(true|false), CLEAN_WAIT_NEAR_M(0 이상 실수), ETA_PROFILE(rpp|mppi)
for kk in clean_route_legs:CLEAN_ROUTE_LEGS clean_skip_parked:CLEAN_SKIP_PARKED clean_nav2_avoid:CLEAN_NAV2_AVOID clean_trim_parked:CLEAN_TRIM_PARKED clean_avoid_remember:CLEAN_AVOID_REMEMBER \
  clean_avoid_near_shelf:CLEAN_AVOID_NEAR_SHELF clean_avoid_edge:CLEAN_AVOID_EDGE clean_avoid_hold:CLEAN_AVOID_HOLD clean_avoid_sweep:CLEAN_AVOID_SWEEP clean_hold_eta:CLEAN_HOLD_ETA clean_no_prewait:CLEAN_NO_PREWAIT clean_yield_fast:CLEAN_YIELD_FAST clean_close_on_pose:CLEAN_CLOSE_ON_POSE \
  clean_close_skip_dock:CLEAN_CLOSE_SKIP_DOCK clean_home_meet:CLEAN_HOME_MEET clean_conflict_skip_start:CLEAN_CONFLICT_SKIP_START clean_rejoin_check:CLEAN_REJOIN_CHECK \
  clean_yield_band_ahead:CLEAN_YIELD_BAND_AHEAD clean_yield_margin_zero:CLEAN_YIELD_MARGIN_ZERO \
  clean_private_leave:CLEAN_PRIVATE_LEAVE \
  clean_share:CLEAN_SHARE; do
  k=${kk%%:*}; E=${kk#*:}
  grep -q "^$k: false" "$root/plain.yaml" || { echo "준비 실패: 원본에 $k: false가 없다"; exit 1; }
  go plain
  check "$E가 비면 그대로 두고 PARAM_KEYS에 없다(rc $rc)" "$(started && [ "$(key $k)" = false ] && [ "$(ndiff "$root/plain.yaml")" = 1 ] && ! grep -q "$k" <<< "$O" && echo 0 || echo 1)"
  go plain "$E=true"
  check "$E=true를 쓰고 바뀐 줄은 둘(rc $rc)" "$(started && [ "$(key $k)" = true ] && [ "$(ndiff "$root/plain.yaml")" = 2 ] && grep -q "$k=true" <<< "$O" && echo 0 || echo 1)"
  go plain "$E=false"
  check "$E=false를 쓴다(rc $rc)" "$(started && [ "$(key $k)" = false ] && grep -q "$k=false" <<< "$O" && echo 0 || echo 1)"
  for v in 1 yes True; do
    go plain "$E=$v"
    check "$E=$v 거절" "$(refused plain && echo 0 || echo 1)"
  done
  go nonew "$E=true"
  check "원본에 $k 키가 없으면 $E=true 거절" "$(refused nonew && grep -q "$k 키가 없다" <<< "$O" && echo 0 || echo 1)"
done
grep -q '^clean_wait_near_m: 0' "$root/plain.yaml" || { echo "준비 실패: 원본에 clean_wait_near_m: 0이 없다"; exit 1; }
go plain CLEAN_WAIT_NEAR_M=0.8
check "CLEAN_WAIT_NEAR_M=0.8을 쓰고 바뀐 줄은 둘(rc $rc)" "$(started && [ "$(key clean_wait_near_m)" = 0.8 ] && [ "$(ndiff "$root/plain.yaml")" = 2 ] && grep -q 'clean_wait_near_m=0.8' <<< "$O" && echo 0 || echo 1)"
go plain CLEAN_WAIT_NEAR_M=0
check "CLEAN_WAIT_NEAR_M=0(끔)을 쓴다(rc $rc)" "$(started && [ "$(key clean_wait_near_m)" = 0 ] && echo 0 || echo 1)"
go plain
check "CLEAN_WAIT_NEAR_M가 비면 그대로(rc $rc)" "$(started && ! grep -q 'clean_wait_near_m' <<< "$O" && [ "$(ndiff "$root/plain.yaml")" = 1 ] && echo 0 || echo 1)"
for v in x -1 .5 1.2.3 true; do
  go plain CLEAN_WAIT_NEAR_M=$v
  check "CLEAN_WAIT_NEAR_M=$v 거절" "$(refused plain && echo 0 || echo 1)"
done
go nonew CLEAN_WAIT_NEAR_M=0.5
check "원본에 clean_wait_near_m 키가 없으면 거절" "$(refused nonew && grep -q 'clean_wait_near_m 키가 없다' <<< "$O" && echo 0 || echo 1)"
grep -q '^clean_private_goal_m: 0' "$root/plain.yaml" || { echo "준비 실패: 원본에 clean_private_goal_m: 0이 없다"; exit 1; }
go plain CLEAN_PRIVATE_GOAL_M=0.25
check "CLEAN_PRIVATE_GOAL_M=0.25를 쓰고 바뀐 줄은 둘(rc $rc)" "$(started && [ "$(key clean_private_goal_m)" = 0.25 ] && [ "$(ndiff "$root/plain.yaml")" = 2 ] && grep -q 'clean_private_goal_m=0.25' <<< "$O" && echo 0 || echo 1)"
go plain
check "CLEAN_PRIVATE_GOAL_M가 비면 그대로(rc $rc)" "$(started && ! grep -q 'clean_private_goal_m' <<< "$O" && [ "$(ndiff "$root/plain.yaml")" = 1 ] && echo 0 || echo 1)"
for v in x -1 .5 true; do
  go plain CLEAN_PRIVATE_GOAL_M=$v
  check "CLEAN_PRIVATE_GOAL_M=$v 거절" "$(refused plain && echo 0 || echo 1)"
done
go nonew CLEAN_PRIVATE_GOAL_M=0.25
check "원본에 clean_private_goal_m 키가 없으면 거절" "$(refused nonew && grep -q 'clean_private_goal_m 키가 없다' <<< "$O" && echo 0 || echo 1)"
grep -q '^clean_close_margin_m: 0' "$root/plain.yaml" || { echo "준비 실패: 원본에 clean_close_margin_m: 0이 없다"; exit 1; }
go plain CLEAN_CLOSE_MARGIN_M=0.03
check "CLEAN_CLOSE_MARGIN_M=0.03을 쓰고 바뀐 줄은 둘(rc $rc)" "$(started && [ "$(key clean_close_margin_m)" = 0.03 ] && [ "$(ndiff "$root/plain.yaml")" = 2 ] && grep -q 'clean_close_margin_m=0.03' <<< "$O" && echo 0 || echo 1)"
go plain
check "CLEAN_CLOSE_MARGIN_M가 비면 그대로(rc $rc)" "$(started && ! grep -q 'clean_close_margin_m' <<< "$O" && [ "$(ndiff "$root/plain.yaml")" = 1 ] && echo 0 || echo 1)"
for v in x -1 .5 true; do
  go plain CLEAN_CLOSE_MARGIN_M=$v
  check "CLEAN_CLOSE_MARGIN_M=$v 거절" "$(refused plain && echo 0 || echo 1)"
done
go plain START_SETTLE_S=5
check "START_SETTLE_S=5를 쓴다(rc $rc)" "$(started && [ "$(key start_settle_s)" = 5 ] && echo 0 || echo 1)"
for v in -1 x 5s; do
  go plain START_SETTLE_S=$v
  check "START_SETTLE_S=$v 거절" "$(refused plain && echo 0 || echo 1)"
done
go nonew START_SETTLE_S=5
check "원본에 start_settle_s 키가 없으면 거절" "$(refused nonew && grep -q 'start_settle_s 키가 없다' <<< "$O" && echo 0 || echo 1)"
go plain
check "ESTOP_STUB가 없으면 비상정지 대역을 넘기지 않고 estop 노드가 필요하다고 알린다(rc $rc)" "$(started && ! grep -q estop_stub <<< "$A" && grep -q 'estop_node' <<< "$O" && echo 0 || echo 1)"
go plain ESTOP_STUB=1
check "ESTOP_STUB=1이면 비상정지 대역을 함께 띄운다(rc $rc)" "$(started && has estop_stub:=true && echo 0 || echo 1)"
go plain ESTOP_STUB=yes
check "ESTOP_STUB=yes 거절" "$(refused plain && echo 0 || echo 1)"
go plain JOIN_GAP_S=1.5
check "JOIN_GAP_S=1.5 거절" "$(refused plain && echo 0 || echo 1)"
go nonew CLEAN_CLOSE_MARGIN_M=0.03
check "원본에 clean_close_margin_m 키가 없으면 거절" "$(refused nonew && grep -q 'clean_close_margin_m 키가 없다' <<< "$O" && echo 0 || echo 1)"
go plain
check "ETA_PROFILE가 비면 그대로(rc $rc)" "$(started && [ "$(key eta_profile)" = rpp ] && ! grep -q 'eta_profile' <<< "$O" && echo 0 || echo 1)"
go plain ETA_PROFILE=rpp
check "ETA_PROFILE=rpp를 쓴다(rc $rc)" "$(started && [ "$(key eta_profile)" = rpp ] && grep -q 'eta_profile=rpp' <<< "$O" && echo 0 || echo 1)"
go plain ETA_PROFILE=mppi
check "ETA_PROFILE=mppi는 키트가 값을 넘긴다(가짜 load_params는 안 막음, rc $rc)" "$(started && [ "$(key eta_profile)" = mppi ] && grep -q 'eta_profile=mppi' <<< "$O" && echo 0 || echo 1)"
for v in RPP a3g 1; do
  go plain ETA_PROFILE=$v
  check "ETA_PROFILE=$v 거절" "$(refused plain && echo 0 || echo 1)"
done
go nonew ETA_PROFILE=rpp
check "원본에 eta_profile 키가 없으면 거절" "$(refused nonew && grep -q 'eta_profile 키가 없다' <<< "$O" && echo 0 || echo 1)"

# 4. FAKE_ARMS
for a in none arm_ship "arm_left arm_right" "arm_right arm_left arm_ship"; do
  go plain FAKE_ARMS="$a"
  check "FAKE_ARMS='$a'를 fake_arms로 넘긴다(rc $rc)" "$(started && has "fake_arms:=$a" && grep -q "가짜 팔 $a" <<< "$O" && echo 0 || echo 1)"
done
go plain FAKE_ARMS=
check "빈 FAKE_ARMS는 fake_arms를 넘기지 않는다(rc $rc)" "$(started && ! grep -q '^fake_arms' <<< "$A" && echo 0 || echo 1)"
for a in arm_left "arm_left arm_ship" "none arm_ship" arm_x "arm_ship arm_ship"; do
  go plain FAKE_ARMS="$a"
  check "FAKE_ARMS='$a' 거절" "$(refused plain && echo 0 || echo 1)"
done

# 5. PROFILE(demo_1214.conf)
go full PROFILE="$here/demo_1214.conf"
check "demo_1214.conf(12-16 값): 청소 Nav2 우회 · 줄 끝 남기기 · 구간 기억 켬, dock_front true, 노드 도킹, 청소 도킹 · 길 다리 · 주차 건너뜀 켬, 기다림 근처 0, ETA rpp, 가장자리 0, 원호 0, 도크 출구 고침 · clean_avoid 켬, 가짜 팔 기본(rc $rc)" \
  "$(started && [ "$(key dock_front)" = true ] && [ "$(key clean_edge_every)" = 0 ] && [ "$(key clean_edge_corner_radius_m)" = 0 ] \
     && [ "$(key dock_exit_replan)" = true ] && [ "$(key clean_avoid)" = true ] && [ "$(key clean_home_dock)" = true ] \
     && [ "$(key clean_nav2_avoid)" = true ] && [ "$(key clean_trim_parked)" = true ] && [ "$(key clean_avoid_remember)" = true ] \
     && [ "$(key clean_route_legs)" = true ] && [ "$(key clean_skip_parked)" = true ] && [ "$(key clean_wait_near_m)" = 0 ] && [ "$(key eta_profile)" = rpp ] \
     && has 'dock_node_robots:=pode1 pode2 pode3' && ! grep -q '^fake_arms' <<< "$A" && echo 0 || echo 1)"
go full PROFILE="$here/demo_1214.conf" CLEAN_EDGE_EVERY=1 CLEAN_CORNER_R=0.12 CLEAN_AVOID=false CLEAN_NAV2_AVOID=false CLEAN_AVOID_REMEMBER=false FAKE_ARMS=none
check "명령행 값이 프로필보다 앞선다(가장자리 1, 원호 0.12, clean_avoid 끔, 실물 팔, rc $rc)" \
  "$(started && [ "$(key clean_edge_every)" = 1 ] && [ "$(key clean_edge_corner_radius_m)" = 0.12 ] && [ "$(key clean_avoid)" = false ] \
     && has 'fake_arms:=none' && echo 0 || echo 1)"
go plain PROFILE="$here/demo_1214.conf"
check "원호 코드가 없는 트리에서 demo_1214.conf는 거절" "$(refused plain && echo 0 || echo 1)"
go plain PROFILE="$root/no_such.conf"
check "없는 프로필 파일이면 2" "$([ $rc = 2 ] && [ -z "$A" ] && echo 0 || echo 1)"

# 5b. IMU_REC(로봇 녹화 스위치): conf.sh가 환경 값을 지키고, 관제 params · 인자는 그대로다
printf 'IMU_REC=1\n' > "$root/imu.prof"
kept() { env CONF=/dev/null "$@" bash -c 'source "$0" && echo "${IMU_REC-unset}"' "$here/conf.sh"; }
check "conf.sh: 프로필의 IMU_REC=1을 읽고 환경 값이 앞선다" \
  "$([ "$(kept PROFILE="$root/imu.prof")" = 1 ] && [ "$(kept PROFILE="$root/imu.prof" IMU_REC=0)" = 0 ] && [ "$(kept PROFILE=)" = unset ] && echo 0 || echo 1)"
go full PROFILE="$here/demo_1214.conf"; a0=$(sed "s#t$n#TAG#g" <<< "$A"); p0=$(cat "$P")
go full PROFILE="$here/demo_1214.conf" IMU_REC=1
check "IMU_REC=1이어도 관제 params · 인자가 그대로다(rc $rc)" \
  "$(started && [ -n "$a0" ] && [ "$(sed "s#t$n#TAG#g" <<< "$A")" = "$a0" ] && [ "$(cat "$P")" = "$p0" ] && echo 0 || echo 1)"

# 6. 줄 확인: sed가 줄을 못 바꾸면(키 뒤 공백 둘) 거절한다
go badspace CLEAN_MAX_LAPS=2
check "바꿀 줄을 못 찾으면 줄 확인에서 거절" "$(refused badspace && grep -q '줄 확인 실패' <<< "$O" && echo 0 || echo 1)"

# 8. 어떤 확인이 거절해도(load_params 확인 포함) 기록 · params 사본이 남지 않고, 같은 TAG로 다시 띄울 수 있다
GO_TAG=again FAKE_LOAD_FAIL=1 go plain FAKE_LOAD_FAIL=1
check "load_params 확인이 거절하면 기록 · params를 남기지 않는다(rc $rc)" "$(refused plain && echo 0 || echo 1)"
GO_TAG=again go plain
check "거절 뒤 같은 TAG로 다시 띄운다(rc $rc)" "$(started && [ -e "$T" ] && [ -e "$P" ] && echo 0 || echo 1)"
# 9. 정수 키는 앞자리 0을 받지 않는다
for kv in CLEAN_EDGE_EVERY=01 CLEAN_MAX_LAPS=01 CLEAN_MAX_LAPS=007; do
  go plain "$kv"
  check "거절: $kv(앞자리 0)" "$(refused plain && echo 0 || echo 1)"
done
# 10. TAG는 설정 · 프로필을 읽은 뒤 확인한다: 프로필의 틀린 TAG는 거절, 명령행 TAG가 프로필보다 앞선다
printf 'TAG="a b"\n' > "$root/tag.prof"
GO_TAG=- go plain PROFILE="$root/tag.prof"
check "프로필의 틀린 TAG를 거절(rc $rc)" "$([ $rc = 2 ] && [ -z "$A" ] && echo 0 || echo 1)"
printf 'TAG=fromprof\n' > "$root/tag2.prof"
GO_TAG=- go plain PROFILE="$root/tag2.prof"
check "프로필의 TAG를 쓴다(rc $rc)" "$(started && [ -e "$root/out_plain/fleet_fromprof.jsonl" ] && echo 0 || echo 1)"
GO_TAG=fromenv go plain PROFILE="$root/tag2.prof"
check "명령행 TAG가 프로필 TAG보다 앞선다(rc $rc)" "$(started && [ -e "$T" ] && echo 0 || echo 1)"

# 11. 로봇 둘(운반 1 + 청소 1, 12-14): 두 이름으로 띄우고, 하나나 넷이면 거절한다
go plain ROBOTS="pode2 pode3" CLEANER=pode2
check "로봇 둘(rc $rc)" "$(started && has 'robots:=pode2 pode3' && has 'cleaners:=pode2' && has 'dock_wait_robots:=pode2 pode3' && echo 0 || echo 1)"
go plain ROBOTS="pode3 pode2" CLEANER=pode1
check "거절: 로봇 둘에 없는 CLEANER" "$(refused plain && echo 0 || echo 1)"
for r in "pode2" "pode1 pode2 pode3 pode4" "pode2 pode2" "pode1 pode1 pode2"; do
  go plain ROBOTS="$r"
  check "거절: 로봇 '$r'" "$(refused plain && echo 0 || echo 1)"
done

# 12. VISION_LINK: 없거나 0이면 검출을 띄우지 않고, 1이면 로봇마다 하나 띄웠다가 관제가 끝나면 끝낸다
V=$root/argv.vision
for kv in VISION_LINK= VISION_LINK=0; do
  rm -f "$V"; go plain "$kv" VISION_TRACKS=yes VISION_PYTHON="$root/bin/vpy"; sleep 0.3   # 꺼져 있으면 VISION_TRACKS는 보지 않는다
  check "$kv 이면 검출을 안 띄운다(rc $rc)" "$(started && [ ! -e "$V" ] && echo 0 || echo 1)"
done
rm -f "$V"; go plain VISION_LINK=1 VISION_PYTHON="$root/bin/vpy" FAKE_FLEET_S=2
check "VISION_LINK=1이면 로봇마다 검출 하나(rc $rc)" "$(started && [ "$(grep -c 'vision.launch.py robot:=pode[123] .*detector:=true' "$V")" = 3 ] && echo 0 || echo 1)"
nv() { grep -c "$1" "$V" 2>/dev/null; }   # 검출 기록에서 맞는 줄 수
ended() { for _ in $(seq 150); do [ "$(nv '^end')" = "$1" ] && return 0; sleep 0.1; done; return 1; }
check "속도 계산은 로봇마다 검출과 다른 launch로 하나" "$([ "$(nv 'robot:=pode[123] .*camera:=false tracks:=true')" = 3 ] && [ "$(nv 'detector:=true.*tracks:=true')" = 0 ] && echo 0 || echo 1)"
check "관제가 끝나면 검출 · 속도 계산이 모두 끝난다" "$(ended 6 && echo 0 || echo 1)"
rm -f "$V"; go plain VISION_LINK=1 VISION_TRACKS=0 VISION_PYTHON="$root/bin/vpy" FAKE_FLEET_S=1
check "VISION_TRACKS=0이면 검출만(rc $rc)" "$(started && [ "$(nv 'detector:=true')" = 3 ] && [ "$(nv 'tracks:=true')" = 0 ] && ended 3 && echo 0 || echo 1)"
rm -f "$V"; go plain VISION_LINK=1 VISION_PYTHON="$root/bin/vpy" FAKE_NO_TRACKS=1 FAKE_FLEET_S=1
check "track_node가 없으면 알리고 검출만(rc $rc)" "$(started && grep -q '속도 계산(track_node)은 빼고' <<< "$O" && [ "$(nv 'detector:=true')" = 3 ] && [ "$(nv 'tracks:=true')" = 0 ] && ended 3 && echo 0 || echo 1)"
rm -f "$V"; go plain VISION_LINK=1 VISION_PYTHON="$root/bin/vpy" FAKE_TRACKS_DIE=1 FAKE_FLEET_S=3
check "속도 계산이 바로 죽어도 검출 셋은 관제가 끝날 때까지 돈다(rc $rc)" "$(started && [ "$(nv 'tracks:=true')" = 3 ] && [ "$(cat "$root/argv.ends")" = 0 ] && ended 3 && echo 0 || echo 1)"
printf 'VISION_LINK=1\nVISION_TRACKS=0\n' > "$root/vision0.conf"
rm -f "$V"; go plain CONF="$root/vision0.conf" VISION_PYTHON="$root/bin/vpy" FAKE_FLEET_S=1
check "설정 파일의 VISION_TRACKS=0도 쓴다(rc $rc)" "$(started && [ "$(nv 'detector:=true')" = 3 ] && [ "$(nv 'tracks:=true')" = 0 ] && ended 3 && echo 0 || echo 1)"
go plain VISION_LINK=1 VISION_TRACKS=yes VISION_PYTHON="$root/bin/vpy"
check "거절: VISION_TRACKS=yes" "$(refused plain && echo 0 || echo 1)"
rm -f "$V"; go plain VISION_LINK=1 VISION_PYTHON="$root/bin/vpy" FAKE_VPY_RC=1
check "검출을 띄울 수 없으면 거절" "$(refused plain && [ ! -e "$V" ] && echo 0 || echo 1)"
printf 'VISION_LINK=1\nVISION_PYTHON=%s\n' "$root/bin/vpy" > "$root/vision.conf"
rm -f "$V"; go plain CONF="$root/vision.conf" HOME="$root" FAKE_FLEET_S=1
check "설정 파일의 VISION_LINK · VISION_PYTHON을 쓴다(rc $rc)" "$(started && [ "$(grep -c "detector_python:=$root/bin/vpy" "$V")" = 3 ] && echo 0 || echo 1)"
go plain VISION_LINK=1 VISION_PYTHON="$root/없음"
check "YOLO 파이썬이 없으면 거절" "$(refused plain && grep -q 'YOLO 파이썬이 없다' <<< "$O" && echo 0 || echo 1)"
go plain VISION_LINK=yes
check "거절: VISION_LINK=yes" "$(refused plain && echo 0 || echo 1)"

# 7. 진짜 load_params(저장소 fleet_core, PyYAML): 기본과 가장자리 1이 확인을 지난다
if PYTHONPATH="$repo0/pc/fleet_core" python3 -c 'from fleet_core.common.params import load_params; load_params()' 2>/dev/null; then
  PYP="$repo0/pc/fleet_core" go real
  check "진짜 load_params: 기본(rc $rc)" "$(started && echo 0 || echo 1)"
  PYP="$repo0/pc/fleet_core" go real CLEAN_EDGE_EVERY=1 CLEAN_MAX_LAPS=2
  check "진짜 load_params: 가장자리 1 · 바퀴 2(rc $rc)" "$(started && echo 0 || echo 1)"
  PYP="$repo0/pc/fleet_core" go real ETA_PROFILE=mppi
  check "진짜 load_params: ETA_PROFILE=mppi(값이 빈 프로필)는 거절, 기록 · params 안 남김" "$(refused real && grep -q 'params 확인 실패' <<< "$O" && echo 0 || echo 1)"
  PYP="$repo0/pc/fleet_core" go real ETA_PROFILE=rpp CLEAN_ROUTE_LEGS=true CLEAN_SKIP_PARKED=true CLEAN_WAIT_NEAR_M=0
  check "진짜 load_params: ETA rpp + 새 스위치(rc $rc)" "$(started && echo 0 || echo 1)"
  PYP="$repo0/pc/fleet_core" go real CLEAN_AVOID=false CLEAN_NAV2_AVOID=true
  check "진짜 load_params: clean_avoid 없이 CLEAN_NAV2_AVOID=true는 거절" "$(refused real && echo 0 || echo 1)"
  PYP="$repo0/pc/fleet_core" go real CLEAN_AVOID=true CLEAN_NAV2_AVOID=true
  check "진짜 load_params: CLEAN_AVOID와 함께면 받는다(rc $rc)" "$(started && [ "$(key clean_nav2_avoid)" = true ] && echo 0 || echo 1)"
  PYP="$repo0/pc/fleet_core" go real CLEAN_SKIP_PARKED=false CLEAN_TRIM_PARKED=true
  check "진짜 load_params: clean_skip_parked 없이 CLEAN_TRIM_PARKED=true는 거절" "$(refused real && echo 0 || echo 1)"
  PYP="$repo0/pc/fleet_core" go real CLEAN_SKIP_PARKED=true CLEAN_TRIM_PARKED=true
  check "진짜 load_params: CLEAN_SKIP_PARKED와 함께면 받는다(rc $rc)" "$(started && [ "$(key clean_trim_parked)" = true ] && echo 0 || echo 1)"
  P0=$here/demo_1214.conf
  PYP="$repo0/pc/fleet_core" go real PROFILE="$P0"
  check "진짜 load_params: 시연 프로필 그대로 받는다(rc $rc)" "$(started && [ "$(key clean_avoid_remember)" = true ] && echo 0 || echo 1)"
  PYP="$repo0/pc/fleet_core" go real PROFILE="$P0" CLEAN_AVOID=false CLEAN_NAV2_AVOID=false CLEAN_AVOID_REMEMBER=false
  check "진짜 load_params: 시연 프로필에서 피하기 셋을 함께 끄면 받는다(rc $rc)" "$(started && [ "$(key clean_avoid)" = false ] && echo 0 || echo 1)"
  PYP="$repo0/pc/fleet_core" go real PROFILE="$P0" CLEAN_SKIP_PARKED=false CLEAN_TRIM_PARKED=false
  check "진짜 load_params: 시연 프로필에서 주차 건너뛰기 둘을 함께 끄면 받는다(rc $rc)" "$(started && [ "$(key clean_skip_parked)" = false ] && echo 0 || echo 1)"
  PYP="$repo0/pc/fleet_core" go real PROFILE="$P0" CLEAN_AVOID=false
  check "진짜 load_params: 시연 프로필에서 CLEAN_AVOID만 끄면 거절" "$(refused real && echo 0 || echo 1)"
  PYP="$repo0/pc/fleet_core" go real CLEAN_AVOID=false CLEAN_AVOID_REMEMBER=true
  check "진짜 load_params: clean_avoid 없이 CLEAN_AVOID_REMEMBER=true는 거절" "$(refused real && echo 0 || echo 1)"
  PYP="$repo0/pc/fleet_core" go real CLEAN_AVOID=true CLEAN_AVOID_REMEMBER=true
  check "진짜 load_params: CLEAN_AVOID와 함께면 CLEAN_AVOID_REMEMBER를 받는다(rc $rc)" "$(started && [ "$(key clean_avoid_remember)" = true ] && echo 0 || echo 1)"
  for E in CLEAN_AVOID_NEAR_SHELF CLEAN_AVOID_EDGE CLEAN_AVOID_HOLD CLEAN_AVOID_SWEEP; do
    PYP="$repo0/pc/fleet_core" go real CLEAN_AVOID=false $E=true
    check "진짜 load_params: clean_avoid 없이 $E=true는 거절" "$(refused real && echo 0 || echo 1)"
    PYP="$repo0/pc/fleet_core" go real CLEAN_AVOID=true $E=true
    check "진짜 load_params: CLEAN_AVOID와 함께면 $E를 받는다(rc $rc)" "$(started && [ "$(key ${E,,})" = true ] && echo 0 || echo 1)"
  done
  # real_1217.conf: 시연 프로필에 청소 쪽 새 동작만 더한다(아래 줄이 전부)
  PYP="$repo0/pc/fleet_core" go real PROFILE="$P0"; cp "$P" "$root/demo.yaml" 2> /dev/null
  rm -f "$V"; PYP="$repo0/pc/fleet_core" go real PROFILE="$here/real_1217.conf" VISION_PYTHON="$root/bin/vpy" FAKE_FLEET_S=1
  d=$(diff "$root/demo.yaml" "$P" | sed -nE 's/^> ([a-z_]+: *[a-z0-9.]+).*/\1/p' | sort | tr '\n' ',')
  check "진짜 load_params: real_1217.conf를 받고 시연과 다른 줄은 정한 것뿐(rc $rc, $d)" \
    "$(started && [ "$d" = "clean_avoid_edge: true,clean_avoid_hold: true,clean_avoid_near_shelf: true,clean_avoid_sweep: true,clean_close_margin_m: 0.03,clean_close_on_pose: true,clean_close_skip_dock: true,clean_conflict_skip_start: true,clean_hold_eta: true,clean_home_meet: true,clean_no_prewait: true,clean_private_leave: true,clean_rejoin_check: true,clean_share: true,clean_yield_fast: true,start_settle_s: 5," ] && echo 0 || echo 1)"
  check "real_1217.conf: 검출은 세 대, 사람 속도 계산은 끔" "$([ "$(nv 'detector:=true')" = 3 ] && [ "$(nv 'tracks:=true')" = 0 ] && ended 3 && echo 0 || echo 1)"
else
  echo "건너뜀: 진짜 load_params(fleet_core를 import하지 못함)"
fi

echo "실패 $fails"
exit $((fails > 0))
