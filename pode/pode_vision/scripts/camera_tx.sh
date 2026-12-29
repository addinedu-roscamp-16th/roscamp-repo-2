#!/usr/bin/env bash
# 로봇(핑키) 쪽 카메라 송출 (비전 문제정의 4.5, 비전 S3).
#
#   camera_tx.sh <PC_IP> [PORT]          # 송출 시작(포그라운드, Ctrl+C로 끝)
#   camera_tx.sh --print <PC_IP> [PORT]  # 실행하지 않고 파이프라인만 찍음(확인 · 시험용)
#
# - PC_IP: 영상을 받을 PC 주소(camera_rx를 띄우는 PC). 기본값을 두지 않는다.
# - PORT를 생략하면 config/robots.yaml에서 이 로봇(ROBOT_NS)의 udp_port를 읽는다(개발 규칙).
#   ROBOT_NS는 ~/.iponic_env에 둔다(예: export ROBOT_NS=pode1). robots.yaml 위치는
#   ROBOTS_FILE, 없으면 $IPONIC_REPO/config/robots.yaml.
# - 송출 값은 실물에서 확인한 그대로다(처리기록 3절, 도킹 S4 ~ S6, 비전 S2):
#   libcamerasrc 640x480 15 fps → 하드웨어 인코더 v4l2h264enc 1 Mbps(I 프레임 15) → RTP H.264 pt 96.
#   받는 쪽(pode_vision calib.pipeline)은 RTP H.264 pt 96, 640x480이다.
# - v4l2h264enc가 없으면 소프트웨어 인코더로 대신하지 않고 멈춘다(문서 4.5).
# - 팔 카메라 포트 5001 ~ 5003으로는 보내지 않는다.
set -euo pipefail

WIDTH=640
HEIGHT=480
FPS=15
BITRATE=1000000
I_FRAME_PERIOD=15
ARM_PORTS="5001 5002 5003"
# libcamerasrc가 이 경로에 있다(핑키 기본). 다른 곳이면 GST_PLUGIN_PATH를 주고 실행한다
export GST_PLUGIN_PATH="${GST_PLUGIN_PATH:-/usr/local/lib/aarch64-linux-gnu/gstreamer-1.0}"

die() { echo "camera_tx: $*" >&2; exit 2; }

usage() {
  sed -n '2,6p' "$0" >&2
  exit 2
}

print_only=0
if [ "${1:-}" = "--print" ]; then
  print_only=1
  shift
fi
[ $# -ge 1 ] && [ $# -le 2 ] || usage
pc_ip=$1
port=${2:-}
[ -n "$pc_ip" ] || usage
case "$pc_ip" in *[[:space:]]*) die "PC_IP has spaces: '$pc_ip'" ;; esac

# ---- 포트: 인자 또는 robots.yaml의 이 로봇 항목 ----
if [ -z "$port" ]; then
  if [ -z "${ROBOT_NS:-}" ] && [ -f "$HOME/.iponic_env" ]; then
    # shellcheck disable=SC1091
    . "$HOME/.iponic_env"
  fi
  [ -n "${ROBOT_NS:-}" ] || die "PORT not given and ROBOT_NS is not set (put 'export ROBOT_NS=podeN' in ~/.iponic_env)"
  robots_file=${ROBOTS_FILE:-}
  if [ -z "$robots_file" ]; then
    [ -n "${IPONIC_REPO:-}" ] || die "PORT not given and neither ROBOTS_FILE nor IPONIC_REPO is set"
    robots_file="$IPONIC_REPO/config/robots.yaml"
  fi
  [ -f "$robots_file" ] || die "robots file not found: $robots_file"
  port=$(python3 - "$robots_file" "$ROBOT_NS" <<'PY'
import sys

import yaml

path, robot = sys.argv[1], sys.argv[2]
with open(path, encoding="utf-8") as f:
    robots = yaml.safe_load(f) or {}
row = robots.get(robot)
if not isinstance(row, dict) or row.get("type") != "pode" or "udp_port" not in row:
    sys.exit(f"camera_tx: {robot!r} has no pode udp_port in {path}")
print(row["udp_port"])
PY
) || exit 2
fi

case "$port" in ''|*[!0-9]*) die "PORT must be a number: '$port'" ;; esac
[ "$port" -ge 1 ] && [ "$port" -le 65535 ] || die "PORT out of range: $port"
for arm in $ARM_PORTS; do
  [ "$port" -ne "$arm" ] || die "PORT $port is an arm camera port ($ARM_PORTS); Pode must not use it"
done

pipeline=(
  libcamerasrc
  ! "video/x-raw,width=$WIDTH,height=$HEIGHT,framerate=$FPS/1"
  ! videoconvert
  ! "video/x-raw,format=I420"
  ! v4l2h264enc "extra-controls=controls,video_bitrate=$BITRATE,h264_i_frame_period=$I_FRAME_PERIOD"
  ! "video/x-h264,profile=(string)baseline,level=(string)3.1"
  ! h264parse
  ! rtph264pay config-interval=1 pt=96
  ! udpsink "host=$pc_ip" "port=$port" sync=false
)

if [ "$print_only" -eq 1 ]; then
  echo "${pipeline[*]}"
  exit 0
fi

# ---- 하드웨어 인코더 · 카메라 소스 확인 (없으면 멈춤, x264로 대신하지 않음) ----
command -v gst-launch-1.0 >/dev/null || die "gst-launch-1.0 not found (install gstreamer1.0-tools)"
gst-inspect-1.0 v4l2h264enc >/dev/null 2>&1 \
  || die "hardware encoder v4l2h264enc not found; not falling back to a software encoder (vision doc 4.5)"
gst-inspect-1.0 libcamerasrc >/dev/null 2>&1 \
  || die "libcamerasrc not found (GST_PLUGIN_PATH=$GST_PLUGIN_PATH)"

echo "camera_tx: ${ROBOT_NS:-robot} -> $pc_ip:$port (${WIDTH}x${HEIGHT} ${FPS} fps, v4l2h264enc $BITRATE bps)" >&2
exec gst-launch-1.0 -v "${pipeline[@]}"
