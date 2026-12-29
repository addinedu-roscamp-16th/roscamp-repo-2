#!/usr/bin/env bash
# PC에서 로봇마다 카메라 받기 + 검출 노드(pode_vision detector) + 사람 속도 계산(track_node)을 띄운다. VISION_LINK=1이면 fleet.sh가 부른다
#   vision.sh check pode1 pode2 pode3   # 띄우지 않고 확인만(가상환경 · 패키지 · 모델). 안 되면 1
#   vision.sh run pode1 pode2 pode3     # 띄운다. Ctrl+C로 끝낸다
# 환경: WATCH_PID(있으면 그 프로세스가 끝날 때 같이 끝낸다), VISION_PYTHON(ultralytics가 깔린 파이썬, 기본 ~/vision_venv/bin/python3),
#       VISION_TRACKS(비움 · 1 = 속도 계산도 띄움, 0 = 검출만)
# 속도 계산은 검출과 다른 launch로 띄운다: 못 뜨거나 죽어도 검출과 로봇의 사람 앞 정지는 그대로 돈다(되살리지는 않는다)
# 로봇의 영상 송출(camera_tx.sh)은 여기서 켜지 않는다. ROS 환경(pc_env.sh)은 부르는 쪽이 읽어 둔다
set -uo pipefail
here=$(dirname "$(readlink -f "$0")")
REPO=$(git -C "$here" rev-parse --show-toplevel)
python=${VISION_PYTHON:-$HOME/vision_venv/bin/python3}
mode=${1:-}; shift || true
[[ $mode == check || $mode == run ]] && [ $# -gt 0 ] || { echo "usage: vision.sh check|run NS..."; exit 2; }
robots_file=$REPO/config/robots.yaml
tracks=${VISION_TRACKS:-1}
case $tracks in 0|1) ;; *) echo "vision.sh: bad VISION_TRACKS: $tracks (0|1)"; exit 2 ;; esac

[ -x "$python" ] || { echo "vision.sh: YOLO 파이썬이 없다: $python (VISION_PYTHON, 만드는 법은 pode/pode_vision/README.md)"; exit 1; }
"$python" - "$robots_file" "$@" <<'PY' || { echo "vision.sh: 검출을 띄울 수 없다(위 이유)"; exit 1; }
import os
import sys

try:
    import torch
    import ultralytics  # noqa: F401
    import vision_msgs.msg  # noqa: F401
    from pode_vision.calib import load_robot_table, pode_camera_table, robot_port
    from pode_vision.yolo import default_model_path
except ImportError as exc:
    sys.exit(f"import 실패: {exc}")
if not torch.cuda.is_available():
    print("vision.sh: GPU를 못 쓴다. YOLO가 CPU로 돈다")

table = pode_camera_table(load_robot_table(sys.argv[1]))
for name in sys.argv[2:]:
    robot_port(table, name)
if not os.path.isfile(default_model_path()):
    sys.exit(f"모델이 없다: {default_model_path()}")
PY
if [ "$tracks" = 1 ] && ! why=$(python3 -c 'import pode_vision.track_node' 2>&1); then
  tracks=0; echo "vision.sh: 속도 계산(track_node)은 빼고 검출만 띄운다: ${why##*$'\n'}"
fi
[ "$mode" = check ] && exit 0

pids=()
finish() {
  trap - EXIT; trap '' INT TERM HUP
  [ ${#pids[@]} -gt 0 ] && kill -INT "${pids[@]}" 2>/dev/null
  # 10 s 안에 안 끝나면 launch가 띄운 노드까지 묶음째 끝낸다(launch마다 setsid로 제 묶음이다)
  local p late
  for p in "${pids[@]}"; do ( sleep 10; kill -KILL -- "-$p" ) 2>/dev/null & late+=" $!"; done
  [ ${#pids[@]} -gt 0 ] && wait "${pids[@]}"
  [ -n "${late:-}" ] && kill $late 2>/dev/null
  exit "${1:-0}"
}
trap 'finish 0' INT TERM HUP
trap 'finish $?' EXIT
for ns in "$@"; do
  port=$("$python" -c 'import sys; from pode_vision.calib import *; print(robot_port(pode_camera_table(load_robot_table(sys.argv[1])), sys.argv[2]))' "$robots_file" "$ns") || exit 1
  camera=true
  # 포트 하나에 받는 프로그램은 하나다. 도킹용으로 이미 받고 있으면 검출만 띄운다
  [ -n "$(ss -uln "sport = :$port" | tail -n +2)" ] && { camera=false; echo "$ns: 포트 $port는 이미 받는 중이라 검출만 띄운다. 따로 띄운 camera_rx면 영상이 절반쯤 빠질 수 있다(끄고 다시 시작하면 여기서 띄운다)"; }
  # 뒤에서 도는 명령은 SIGINT를 무시한 채 시작하므로 되돌려 준다(안 그러면 launch가 INT로 안 끝난다)
  env --default-signal=INT setsid ros2 launch pode_vision vision.launch.py robot:="$ns" robots_file:="$robots_file" \
    camera:=$camera detector:=true detector_python:="$python" &
  pids+=($!)
  [ "$tracks" = 1 ] || continue
  env --default-signal=INT setsid ros2 launch pode_vision vision.launch.py robot:="$ns" robots_file:="$robots_file" \
    camera:=false tracks:=true &
  pids+=($!)
done
echo "검출 시작: $* (python $python, 속도 계산 $tracks)"
if [ -n "${WATCH_PID:-}" ]; then
  while kill -0 "$WATCH_PID" 2>/dev/null; do sleep 1; done
else
  wait
fi
