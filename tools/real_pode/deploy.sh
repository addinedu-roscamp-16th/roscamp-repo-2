#!/usr/bin/env bash
# PC에서 저장소의 커밋된 HEAD를 로봇에 복사한다:  tools/real_pode/deploy.sh pinky@192.168.0.201
# 패키지 -> ROBOT:~/nav2fleet_ws/src/<저장소 경로>/, 실행 묶음(지도 포함) -> ROBOT:~/nav2fleet_real/
# 빌드와 실행은 하지 않는다. 지우기는 각 패키지 폴더 안에서만 한다(logs, params는 남는다).
set -euo pipefail
[ $# -eq 1 ] || { echo "usage: deploy.sh ROBOT_HOST"; exit 2; }
host=$1
repo=$(git -C "$(dirname "$(readlink -f "$0")")" rev-parse --show-toplevel)
packages=(interfaces/fleet_interfaces pode/pode_fsm pode/pode_nav_config
  pode/pode_avoidance pode/pode_peer_obstacles pode/pode_scan_filter pode/pode_dock
  pode/pode_plan_keep pode/pode_timing_shim pode/pode_delay_comp pode/pode_turn_band
  pode/pode_pose_relay pode/pode_cmd_watchdog)
kit=tools/real_pode

# ---- 커밋된 내용만 꺼낸다 ----
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
git -C "$repo" archive HEAD "${packages[@]}" "$kit" | tar -x -C "$tmp"
if [ -n "$(git -C "$repo" status --porcelain -- "${packages[@]}" "$kit")" ]; then
  echo "주의: 커밋하지 않은 변경은 복사하지 않는다(HEAD만 간다)"
fi
echo "HEAD $(git -C "$repo" rev-parse --short HEAD) -> $host"

# ---- 복사 ----
ssh "$host" 'mkdir -p ~/nav2fleet_ws/src/interfaces ~/nav2fleet_ws/src/pode ~/nav2fleet_real'
# 시각은 옮기지 않고 내용으로 비교한다: 바뀐 파일만 지금 시각이 돼 옛 커밋으로 되돌려도 다시 빌드된다
for pkg in "${packages[@]}"; do
  rsync -a --no-times --checksum --delete "$tmp/$pkg/" "$host:~/nav2fleet_ws/src/$pkg/"
done
rsync -a "$tmp/$kit/" "$host:~/nav2fleet_real/"
# 볼트 거르기(AVOID=observe|drive)는 팀원 podeamr의 파일 하나만 실행 묶음 옆에 둔다(podeamr 전체는 YOLO 모델이라 뺀다)
git -C "$repo" show "HEAD:pode/podeamr/lidar_filtered_pub.py" | ssh "$host" 'cat > ~/nav2fleet_real/lidar_filtered_pub.py'

# pode_turn_band(NAV_CTL=tb)는 따로 빌드한다: 그것이 실패해도 나머지 패키지와 NAV_CTL=a3g는 그대로다(사용자 12-13 15:40)
echo "복사 끝. 로봇에서 두 번 나눠 빌드한다(1이 나머지 전부, 2가 NAV_CTL=tb용. 2가 실패해도 1과 NAV_CTL=a3g는 그대로):"
echo "  1) cd ~/nav2fleet_ws && colcon build --packages-skip pode_turn_band"
echo "  2) cd ~/nav2fleet_ws && MAKEFLAGS=-j1 colcon build --packages-select pode_turn_band --parallel-workers 1 --cmake-args -DBUILD_TESTING=OFF"
