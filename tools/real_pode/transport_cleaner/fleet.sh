#!/usr/bin/env bash
# 운반 2 + 청소 1 실물 판의 PC 관제(안내: README.md): v7, 가짜 central · 팔(real_three_orders 주문 4건),
# 도킹은 PC 대역이 세 대 모두 받는다(로봇은 모두 DOCK_STUB=1. 청소 로봇도 도킹 서버가 보여야 관제가 보고를 받는다)
#   TAG=1204_tc_1 fleet.sh      # robots.sh start로 로봇 셋이 뜬 뒤. Ctrl+C로 끝낸다
# 설정(conf.sh가 읽는다): HOSTS 또는 ROBOTS(로봇 셋), CLEANER(기본 pode2), CLEAN_MAX_LAPS(기본 1), OUT, NAV2FLEET_WS_SETUP
set -o pipefail
TAG=${TAG:?TAG가 필요하다}
[[ $TAG =~ ^[A-Za-z0-9_.-]+$ ]] || { echo "bad TAG: $TAG"; exit 2; }
here=$(dirname "$(readlink -f "$0")")
source "$here/conf.sh" || exit 2
REPO=$(git -C "$here" rev-parse --show-toplevel)
runs=${OUT:-$HOME/iponic_runs/transport_cleaner}
mkdir -p "$runs" || { echo "기록 폴더를 못 만듦: $runs"; exit 1; }
say() { echo "$(date +%T) $*" | tee -a "$runs/run_$TAG.log"; }
die() { say "멈춤: $*"; exit 1; }
# 로봇 이름: ROBOTS가 없으면 HOSTS에 적은 이름
names=${ROBOTS:-$(for pair in ${HOSTS:-}; do printf '%s ' "${pair%%=*}"; done)}
names=$(echo $names)
cleaner=${CLEANER:-pode2}
laps=${CLEAN_MAX_LAPS:-1}
[[ $names =~ ^pode[0-9]+\ pode[0-9]+\ pode[0-9]+$ ]] || die "로봇 셋이 필요하다(HOSTS 또는 ROBOTS): '$names'"
[[ " $names " == *" $cleaner "* ]] || die "CLEANER($cleaner)가 로봇 셋($names)에 없다"
[[ $laps =~ ^[0-9]+$ ]] || die "bad CLEAN_MAX_LAPS: $laps"
[ ! -e "$runs/fleet_$TAG.jsonl" ] || die "$runs/fleet_$TAG.jsonl이 이미 있다. TAG를 바꾼다"
src="$REPO/pc/fleet_core/fleet_core/data/fleet_params.yaml"
params="$runs/fleet_params_$TAG.yaml"
# 기본 파일에서 한 줄만 바꾼다: 청소 바퀴 수
sed -E -e "s/^clean_max_laps: [0-9]+( |\$)/clean_max_laps: $laps\\1/" "$src" > "$params"
grep -q "^clean_max_laps: $laps\( \|\$\)" "$params" || die "params 만들기 실패: $params"
source "$REPO/tools/real_pode/pc_env.sh" || die "pc_env.sh"
python3 - "$params" "$laps" <<'PY' || die "params 확인 실패: $params"
import sys
from dataclasses import asdict
from fleet_core.common.params import load_params
base, mine = asdict(load_params()), asdict(load_params(sys.argv[1]))
diff = {k for k in base if base[k] != mine[k]}
assert diff <= {"clean_max_laps"}, diff
assert mine["clean_max_laps"] == int(sys.argv[2]), mine["clean_max_laps"]
PY
# 같은 TAG로 동시에 띄워도 앞 기록을 덮지 않게 기록 파일을 여기서 하나만 만든다(set -C)
( set -C; : > "$runs/fleet_$TAG.jsonl" ) 2>/dev/null || die "$runs/fleet_$TAG.jsonl이 이미 있다. TAG를 바꾼다"
say "== $TAG 관제 시작 (commit $(git -C "$REPO" rev-parse --short HEAD), 로봇 $names, 청소 $cleaner, params $params, domain $ROS_DOMAIN_ID)"
exec ros2 launch iponic_bringup pc.launch.py use_fake:=true use_sim_clock:=false fake_robots:=none \
  robots:="$names" cleaners:="$cleaner" map_file:=v7 scenario:=real_three_orders monitor:=false \
  dock_wait_robots:="$names" params_file:="$params" record:="$runs/fleet_$TAG.jsonl" \
  result_dir:="$runs/result_$TAG"
