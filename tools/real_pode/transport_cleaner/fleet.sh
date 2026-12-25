#!/usr/bin/env bash
# 운반 2 + 청소 1 실물 판의 PC 관제(안내: README.md): v7, 가짜 central · 팔(real_three_orders 주문 4건),
# 도킹은 PC 대역이 세 대 모두 받는다(로봇은 모두 DOCK_STUB=1. 청소 로봇도 도킹 서버가 보여야 관제가 보고를 받는다)
#   TAG=1204_tc_1 fleet.sh      # robots.sh start로 로봇 셋이 뜬 뒤. Ctrl+C로 끝낸다
# 설정(conf.sh가 읽는다): HOSTS 또는 ROBOTS(로봇 셋 또는 둘), CLEANER(기본 pode2), CLEAN_MAX_LAPS(기본 1), OUT, NAV2FLEET_WS_SETUP
#   VISION_LINK=1이면 로봇마다 카메라 받기 + 검출 노드 + 사람 속도 계산도 띄운다(vision.sh, 기록 vision_<TAG>.log). 관제가 끝나면 같이 끝난다. VISION_TRACKS=0이면 속도 계산만 뺀다
#   시연 스위치(비면 지금 동작, 뜻은 fleet_params.sh): DOCK_FRONT, DOCK_MODE, ALLOW_DOCK_NODE, CLEAN_CORNER_R, FAKE_ARMS
set -o pipefail
here=$(dirname "$(readlink -f "$0")")
source "$here/conf.sh" || exit 2
# TAG는 설정 · 프로필을 읽은 뒤에 확인한다(명령행 TAG가 앞선다)
TAG=${TAG:?TAG가 필요하다}
[[ $TAG =~ ^[A-Za-z0-9_.-]+$ ]] || { echo "bad TAG: $TAG"; exit 2; }
source "$here/fleet_params.sh" || exit 2
REPO=$(git -C "$here" rev-parse --show-toplevel)
runs=${OUT:-$HOME/iponic_runs/transport_cleaner}
mkdir -p "$runs" || { echo "기록 폴더를 못 만듦: $runs"; exit 1; }
say() { echo "$(date +%T) $*" | tee -a "$runs/run_$TAG.log"; }
die() { say "멈춤: $*"; exit 1; }
# 로봇 이름: ROBOTS가 없으면 HOSTS에 적은 이름
names=${ROBOTS:-$(for pair in ${HOSTS:-}; do printf '%s ' "${pair%%=*}"; done)}
names=$(echo $names)
cleaner=${CLEANER:-pode2}
[[ $names =~ ^pode[0-9]+\ pode[0-9]+(\ pode[0-9]+)?$ ]] || die "로봇 둘 또는 셋이 필요하다(HOSTS 또는 ROBOTS): '$names'"
[ "$(tr ' ' '\n' <<< "$names" | sort -u | wc -l)" = "$(wc -w <<< "$names")" ] || die "같은 로봇 이름이 두 번 있다: '$names'"
[[ " $names " == *" $cleaner "* ]] || die "CLEANER($cleaner)가 로봇 목록($names)에 없다"
[[ ${JOIN_GAP_S:-0} =~ ^[0-9]+$ ]] || die "bad JOIN_GAP_S: $JOIN_GAP_S (0 이상의 정수, 초)"
case ${VISION_LINK:-} in ''|0|1) ;; *) die "bad VISION_LINK: $VISION_LINK (0|1)" ;; esac
case ${ESTOP_STUB:-} in ''|0|1) ;; *) die "bad ESTOP_STUB: $ESTOP_STUB (0|1)" ;; esac
[ "${VISION_LINK:-}" != 1 ] || [[ ${VISION_TRACKS:-} =~ ^[01]?$ ]] || die "bad VISION_TRACKS: $VISION_TRACKS (0|1)"
src="$REPO/pc/fleet_core/fleet_core/data/fleet_params.yaml"
params="$runs/fleet_params_$TAG.yaml"
# 기본 파일에서 정한 키의 줄만 바꾼 사본을 임시로 만들고 모든 확인을 지난 뒤에만 기록 파일 · params를 만든다
# (어느 확인이 거절해도 기록 · params가 남지 않아 같은 TAG로 다시 띄울 수 있다)
tmp=$(mktemp "$runs/.fleet_params_$TAG.XXXXXX") || die "임시 파일을 못 만듦"
make_params "$src" "$tmp" || { rm -f "$tmp"; die "params 거절 또는 만들기 실패(위 이유)"; }
source "$REPO/tools/real_pode/pc_env.sh" || { rm -f "$tmp"; die "pc_env.sh"; }
if [ "${VISION_LINK:-}" = 1 ]; then
  export VISION_PYTHON VISION_TRACKS   # 설정 파일에서 읽은 값도 vision.sh에 넘긴다
  "$here/vision.sh" check $names || { rm -f "$tmp"; die "VISION_LINK=1인데 검출을 띄울 수 없다(위 이유)"; }
fi
# 읽어서 확인: 팀 기본값과 다른 키는 바꾼 키뿐이고, 바꾼 키는 요청한 값이다
python3 - "$tmp" $PARAM_KEYS <<'PY' || { rm -f "$tmp"; die "params 확인 실패(위 이유)"; }
import sys
from dataclasses import asdict
from fleet_core.common.params import load_params
base, mine = asdict(load_params()), asdict(load_params(sys.argv[1]))
want = dict(kv.split("=", 1) for kv in sys.argv[2:])
diff = {k for k in base if base[k] != mine[k]}
assert diff <= set(want), diff
for k, v in want.items():
    got = mine[k]
    exp = (v == "true") if isinstance(got, bool) else type(got)(v)
    assert got == exp, (k, got, v)
PY
# 같은 TAG로 동시에 띄워도 앞 판의 기록 · 파라미터를 덮지 않게, 기록 파일을 먼저 이 실행만 만든다(set -C)
( set -C; : > "$runs/fleet_$TAG.jsonl" ) 2>/dev/null || { rm -f "$tmp"; die "$runs/fleet_$TAG.jsonl이 이미 있다. TAG를 바꾼다"; }
mv -f "$tmp" "$params" || { rm -f "$tmp" "$runs/fleet_$TAG.jsonl"; die "params 옮기기 실패: $params"; }
arms=()
[ -n "$ARMS_ARG" ] && arms=(fake_arms:="$ARMS_ARG")
# 관제는 /safety/estop 값을 받기 전에는 로봇에 goal을 보내지 않는다. 진짜 estop 노드를 안 띄우는 판은 ESTOP_STUB=1로 대역을 함께 띄운다
estop=()
[ "${ESTOP_STUB:-}" = 1 ] && estop=(estop_stub:=true)
say "== $TAG 관제 시작 (commit $(git -C "$REPO" rev-parse --short HEAD), 로봇 $names, 청소 $cleaner, params $params, domain $ROS_DOMAIN_ID, $PARAM_NOTE)"
if [ "${ESTOP_STUB:-}" = 1 ]; then
  say "비상정지 대역을 띄운다(ESTOP_STUB=1): 관제 화면의 비상정지는 이 판에서 듣지 않는다. 멈출 때는 robots.sh stop"
else
  say "비상정지 노드(estop_node)가 떠 있어야 로봇이 출발한다. 안 띄우는 판이면 ESTOP_STUB=1"
fi
if [ "${VISION_LINK:-}" = 1 ]; then
  say "검출 노드도 띄운다: $runs/vision_$TAG.log (로봇마다 camera_tx.sh 송출이 켜져 있어야 한다)"
  WATCH_PID=$$ setsid "$here/vision.sh" run $names > "$runs/vision_$TAG.log" 2>&1 < /dev/null &
  sleep "${JOIN_GAP_S:-0}"   # 검출이 로봇에 붙는 동안 관제까지 한꺼번에 붙지 않게
fi
exec ros2 launch iponic_bringup pc.launch.py use_fake:=true use_sim_clock:=false fake_robots:=none \
  robots:="$names" cleaners:="$cleaner" map_file:=v7 scenario:=real_three_orders monitor:=false \
  "$DOCK_ARG":="$names" params_file:="$params" record:="$runs/fleet_$TAG.jsonl" \
  result_dir:="$runs/result_$TAG" "${arms[@]}" "${estop[@]}"
