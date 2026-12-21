#!/usr/bin/env bash
# PC에서 실물 시험 RViz를 띄운다. 로봇마다 TF가 /<ns>/tf라서 전체 창 + 로봇별 창을 연다.
#   rviz_pc.sh pode1 pode2                            # 전체 창 1개 + 로봇별 창 2개
#   RVIZ_MODE=overview rviz_pc.sh pode1 pode2 pode3   # 전체 창만
#   RVIZ_MODE=robots rviz_pc.sh pode1 pode2           # 로봇별 창만
#   DISCOVERY_SERVER=off rviz_pc.sh pode1 pode2       # 서버 없이 예전처럼
# 환경은 PC 관제와 같다(pc_env.sh). 전체 그래프를 봐야 해서 슈퍼 클라이언트로 붙는다
set -eu
[ $# -ge 1 ] || { echo "사용: $0 pode1 [pode2 ...]" >&2; exit 2; }
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SUPER=1 source "$HERE/pc_env.sh" || exit 1
MODE="${RVIZ_MODE:-all}"
TMP="$(mktemp -d)"
views=()
trap 'kill $(jobs -p) 2>/dev/null || true; rm -rf "$TMP"' EXIT INT TERM
if [ "$MODE" != robots ]; then
  python3 "$HERE/rviz_config.py" overview "$@" > "$TMP/overview.rviz"
  # map 틀이 있어야 해서 첫 로봇의 TF를 읽는다
  rviz2 -d "$TMP/overview.rviz" --ros-args -r "/tf:=/$1/tf" -r "/tf_static:=/$1/tf_static" &
  views+=($!)
fi
for ns in "$@"; do   # 12-21: 로봇 위 바퀴 소스 글자(NAV · AVOID · DOCK · PERSON STOP)
  python3 "$HERE/drive_source_marker.py" "$ns" &
  # 12-21: 회피 중 odom과 AMCL 비교(RViz 선 + logs/odom_vs_amcl_<ns>_*.log)
  python3 "$HERE/odom_vs_amcl.py" "$ns" --ros-args -r "/tf:=/$ns/tf" -r "/tf_static:=/$ns/tf_static" &
done
if [ "$MODE" != overview ]; then
  for ns in "$@"; do
    python3 "$HERE/rviz_config.py" per "$ns" > "$TMP/$ns.rviz"
    rviz2 -d "$TMP/$ns.rviz" --ros-args -r "/tf:=/$ns/tf" -r "/tf_static:=/$ns/tf_static" &
    views+=($!)
  done
fi
wait "${views[@]}"   # RViz 창이 다 닫히면 끝낸다(글자 노드는 trap이 내림)
