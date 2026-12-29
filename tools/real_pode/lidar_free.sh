#!/usr/bin/env bash
# 이 로봇의 라이다를 이미 누가 쓰고 있으면 누구인지 찍고 1로 끝난다(다른 폴더에서 띄운 묶음도 본다). 비어 있으면 0
# start.sh가 띄우기 전에, robots.sh start가 아무 로봇도 켜기 전에 부른다
#   LIDAR_DEV   라이다 장치(기본 /dev/ttyS0)
dev=$(readlink -f "${LIDAR_DEV:-/dev/ttyS0}")
pids=$( { find /proc/[0-9]*/fd -maxdepth 1 -lname "$dev" 2> /dev/null | cut -d/ -f3
  # 장치를 아직 열지 않은(막 뜨는) 라이다 노드
  pgrep -f '(^|/)sllidar_node( |$)'; } | sort -un)
[ -n "$pids" ] || exit 0
echo "lidar is already in use on this robot ($dev):"
for p in $pids; do
  echo "  pid $p, folder $(readlink "/proc/$p/cwd" 2> /dev/null || echo '?'), $(tr '\0' ' ' < "/proc/$p/cmdline" 2> /dev/null | cut -c1-110)"
done
exit 1
