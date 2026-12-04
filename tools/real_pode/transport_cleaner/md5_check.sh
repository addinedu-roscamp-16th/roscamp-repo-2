#!/usr/bin/env bash
# 로봇에 깔린 9개 패키지 소스와 실행 묶음(~/nav2fleet_real)이 커밋 REV와 같은지 md5로 본다
#   md5_check.sh HEAD pinky@<pode1 주소> pinky@<pode2 주소> pinky@<pode3 주소>
# 패키지는 파일 목록까지 같아야 한다(deploy.sh가 --delete로 보냄). 목록은 종류 · 경로 · 링크 대상이고, 내용은 일반 파일만 md5로 본다. 실행 묶음은 커밋에 있는 파일만 본다
set -euo pipefail
[ $# -ge 2 ] || { echo "usage: md5_check.sh REV HOST..."; exit 2; }
rev=$1; shift
repo=$(git -C "$(dirname "$(readlink -f "$0")")" rev-parse --show-toplevel)
pkgs=(interfaces/fleet_interfaces pode/pode_fsm pode/pode_nav_config pode/pode_avoidance
  pode/pode_peer_obstacles pode/pode_scan_filter pode/pode_dock pode/pode_plan_keep pode/pode_timing_shim)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
git -C "$repo" archive "$rev" "${pkgs[@]}" tools/real_pode | tar -x -C "$tmp"
(cd "$tmp" && find "${pkgs[@]}" \( -type f -o -type l \) -printf '%y %p %l\n' | LC_ALL=C sort) > "$tmp/want_list"
(cd "$tmp" && find "${pkgs[@]}" -type f -print0 | LC_ALL=C sort -z | xargs -0 md5sum) > "$tmp/want_pkg"
(cd "$tmp/tools/real_pode" && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 md5sum) > "$tmp/want_kit"
echo "$rev: 패키지 $(wc -l < "$tmp/want_list")개 항목(목록 md5 $(md5sum < "$tmp/want_pkg" | cut -c1-12)), 실행 묶음 $(wc -l < "$tmp/want_kit")개"
bad=0
for h; do
  ssh -o BatchMode=yes "$h" "cd ~/nav2fleet_ws/src && find ${pkgs[*]} \\( -type f -o -type l \\) -printf '%y %p %l\\n' | LC_ALL=C sort" \
    > "$tmp/got_list"
  ssh -o BatchMode=yes "$h" "cd ~/nav2fleet_ws/src && find ${pkgs[*]} -type f -print0 | LC_ALL=C sort -z | xargs -0 md5sum" \
    > "$tmp/got_pkg"
  # 커밋에 있는 실행 묶음 파일만(로봇에는 logs, bags, params 같은 것이 더 있다)
  ssh -o BatchMode=yes "$h" "cd ~/nav2fleet_real && md5sum $(cut -c35- "$tmp/want_kit" | tr '\n' ' ')" \
    > "$tmp/got_kit" 2>&1 || true
  commit=$(ssh -o BatchMode=yes "$h" 'cat ~/nav2fleet_ws/src/SOURCE_COMMIT 2>/dev/null' || true)
  if diff -q "$tmp/want_list" "$tmp/got_list" > /dev/null && diff -q "$tmp/want_pkg" "$tmp/got_pkg" > /dev/null \
      && diff -q "$tmp/want_kit" "$tmp/got_kit" > /dev/null; then
    echo "$h 같음: 패키지 $(wc -l < "$tmp/got_list")개 항목(목록 md5 $(md5sum < "$tmp/got_pkg" | cut -c1-12)), 실행 묶음 $(wc -l < "$tmp/got_kit")개, SOURCE_COMMIT $commit"
  else
    bad=1
    echo "$h 다름 (SOURCE_COMMIT $commit):"
    diff "$tmp/want_list" "$tmp/got_list" | head -10 || true
    diff "$tmp/want_pkg" "$tmp/got_pkg" | head -10 || true
    diff "$tmp/want_kit" "$tmp/got_kit" | head -10 || true
  fi
done
exit $bad
