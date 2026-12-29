#!/usr/bin/env bash
# 로봇에 깔린 9개 패키지(커밋에 있으면 pode_delay_comp · pode_turn_band · pode_aisle_first · pode_pose_relay · pode_cmd_watchdog · pode_rpp_center · pode_gyro_fix · pode_scan_deskew · pode_tray_filter까지 18개) 소스와 실행 묶음(~/nav2fleet_real)이 커밋 REV와 같은지 md5로 본다
#   md5_check.sh HEAD pinky@<pode1 주소> pinky@<pode2 주소> pinky@<pode3 주소>   # 따로 깔린 로봇은 주소:폴더
# 패키지는 파일 목록까지 같아야 한다(deploy.sh가 --delete로 보냄). 목록은 종류 · 경로 · 링크 대상이고, 내용은 일반 파일만 md5로 본다. 실행 묶음은 커밋에 있는 파일만 본다
set -euo pipefail
[ $# -ge 2 ] || { echo "usage: md5_check.sh REV HOST..."; exit 2; }
rev=$1; shift
repo=$(git -C "$(dirname "$(readlink -f "$0")")" rev-parse --show-toplevel)
pkgs=(interfaces/fleet_interfaces pode/pode_fsm pode/pode_nav_config pode/pode_avoidance
  pode/pode_peer_obstacles pode/pode_scan_filter pode/pode_dock pode/pode_plan_keep pode/pode_timing_shim)
# deploy.sh가 보내는 A3g용 패키지(pode_delay_comp)는 커밋에 있을 때만 본다(옛 커밋과도 쓸 수 있게)
git -C "$repo" cat-file -e "$rev:pode/pode_delay_comp" 2>/dev/null && pkgs+=(pode/pode_delay_comp)
# NAV_CTL=tb용 pode_turn_band도 커밋에 있을 때만 본다(deploy.sh가 보낸다, 사용자 12-13 15:40)
git -C "$repo" cat-file -e "$rev:pode/pode_turn_band" 2>/dev/null && pkgs+=(pode/pode_turn_band)
# AISLE_FIRST=1용 pode_aisle_first도 커밋에 있을 때만 본다(deploy.sh가 보낸다, 12-15 판)
git -C "$repo" cat-file -e "$rev:pode/pode_aisle_first" 2>/dev/null && pkgs+=(pode/pode_aisle_first)
# CPU 줄이기용 두 패키지, RPP_CENTER=1용 pode_rpp_center, EKF=1용 pode_gyro_fix, SCAN_DESKEW=1용 pode_scan_deskew, 트레이 기둥을 지우는 pode_tray_filter도 커밋에 있을 때만 본다(deploy.sh가 보낸다)
for p in pode/pode_pose_relay pode/pode_cmd_watchdog pode/pode_rpp_center pode/pode_gyro_fix pode/pode_scan_deskew pode/pode_tray_filter; do
  git -C "$repo" cat-file -e "$rev:$p" 2>/dev/null && pkgs+=("$p")
done
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
git -C "$repo" archive "$rev" "${pkgs[@]}" tools/real_pode | tar -x -C "$tmp"
(cd "$tmp" && find "${pkgs[@]}" \( -type f -o -type l \) -printf '%y %p %l\n' | LC_ALL=C sort) > "$tmp/want_list"
(cd "$tmp" && find "${pkgs[@]}" -type f -print0 | LC_ALL=C sort -z | xargs -0 md5sum) > "$tmp/want_pkg"
(cd "$tmp/tools/real_pode" && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 md5sum) > "$tmp/want_kit"
echo "$rev: 패키지 $(wc -l < "$tmp/want_list")개 항목(목록 md5 $(md5sum < "$tmp/want_pkg" | cut -c1-12)), 실행 묶음 $(wc -l < "$tmp/want_kit")개"
bad=0
for a; do
  h=${a%%:*} b="~"
  if [[ $a == *:* ]]; then
    [[ ${a#*:} =~ ^[A-Za-z0-9_][A-Za-z0-9_.-]*$ ]] || { echo "bad folder: $a"; exit 2; }
    b="~/${a#*:}"
  fi
  ssh -o BatchMode=yes "$h" "cd $b/nav2fleet_ws/src && find ${pkgs[*]} \\( -type f -o -type l \\) -printf '%y %p %l\\n' | LC_ALL=C sort" \
    > "$tmp/got_list"
  ssh -o BatchMode=yes "$h" "cd $b/nav2fleet_ws/src && find ${pkgs[*]} -type f -print0 | LC_ALL=C sort -z | xargs -0 md5sum" \
    > "$tmp/got_pkg"
  # 커밋에 있는 실행 묶음 파일만(로봇에는 logs, bags, params 같은 것이 더 있다)
  ssh -o BatchMode=yes "$h" "cd $b/nav2fleet_real && md5sum $(cut -c35- "$tmp/want_kit" | tr '\n' ' ')" \
    > "$tmp/got_kit" 2>&1 || true
  commit=$(ssh -o BatchMode=yes "$h" "cat $b/nav2fleet_ws/src/SOURCE_COMMIT 2>/dev/null" || true)
  if diff -q "$tmp/want_list" "$tmp/got_list" > /dev/null && diff -q "$tmp/want_pkg" "$tmp/got_pkg" > /dev/null \
      && diff -q "$tmp/want_kit" "$tmp/got_kit" > /dev/null; then
    echo "$a 같음: 패키지 $(wc -l < "$tmp/got_list")개 항목(목록 md5 $(md5sum < "$tmp/got_pkg" | cut -c1-12)), 실행 묶음 $(wc -l < "$tmp/got_kit")개, SOURCE_COMMIT $commit"
  else
    bad=1
    echo "$a 다름 (SOURCE_COMMIT $commit):"
    diff "$tmp/want_list" "$tmp/got_list" | head -10 || true
    diff "$tmp/want_pkg" "$tmp/got_pkg" | head -10 || true
    diff "$tmp/want_kit" "$tmp/got_kit" | head -10 || true
  fi
done
exit $bad
