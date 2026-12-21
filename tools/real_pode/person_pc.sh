#!/usr/bin/env bash
# PC에서 로봇 한 대의 영상 받기(camera_rx) + 사람 정지 판단(person_detector)을 띄운다(Ctrl+C로 내린다):
#   DISCOVERY_SERVER=192.168.0.15:11811 tools/real_pode/person_pc.sh pode1
# 로봇 카메라 송출(UDP)은 따로 켜 둔다. 바퀴는 로봇의 drive_selector가 person_stop을 보고 막는다.
# YOLO는 ~/venv/yolo_world의 ultralytics/torch를 쓴다(YOLO_VENV로 바꿈). 모델은 PERSON_MODEL(기본 dev 학습 모델 pode/podeamr/models/best.pt: person · amr_pode · cart, 12-19. 전에는 ~/pode_models/yolo11n.pt).
# 멈춤 거리는 PERSON_STOP_M(기본 0.23, 라이다 중심 기준. 12-19 0.20에서 늘림). 기록은 tools/real_pode/logs/person_pc_<ns>_*.log
# AVOID_IMPL=dyn(12-21)이면 멈춤을 끄고 사람 상자(person_detections)만 낸다(동적 회피가 피함).
cd "$(dirname "$(readlink -f "$0")")" || exit 1
[ $# -eq 1 ] || { echo "usage: person_pc.sh NAMESPACE"; exit 2; }
case $1 in pode1) port=4000 ;; pode2) port=4001 ;; pode3) port=4002 ;; *) echo "bad namespace '$1': pode1|pode2|pode3"; exit 2 ;; esac
export NAV2FLEET_WS_SETUP=${NAV2FLEET_WS_SETUP:-$(readlink -f ../..)/install/setup.bash}
source ./pc_env.sh || exit 1
ros2 pkg prefix pode_vision > /dev/null 2>&1 || { echo "pode_vision is not built in $NAV2FLEET_WS_SETUP"; exit 1; }
venv=${YOLO_VENV:-$HOME/venv/yolo_world}
sp=$(ls -d "$venv"/lib/python3*/site-packages 2>/dev/null | head -1)
[ -n "$sp" ] || { echo "no site-packages in $venv (set YOLO_VENV)"; exit 1; }
model=${PERSON_MODEL:-$(readlink -f ../..)/pode/podeamr/models/best.pt}
# 12-18: 앞서 띄운 것이 남아 있으면 서버가 둘이 된다(도킹 목표를 둘이 받음). 남은 것부터 내린다
if pgrep -f "pode_vision camera_rx --ros-args -r __ns:=/$1|person_detector --ros-args -r __ns:=/$1" > /dev/null; then
  echo "already running for $1 (run_all.sh $1 stop, or close the old terminal):"; pgrep -af "pode_vision camera_rx --ros-args -r __ns:=/$1|person_detector --ros-args -r __ns:=/$1" | cut -c1-120; exit 1
fi
mkdir -p logs || exit 1
log=logs/person_pc_$1_$(date +%H%M%S).log
if [ "${AVOID_IMPL:-static}" = dyn ]; then stop_txt="off (AVOID_IMPL=dyn: person boxes only)"; else stop_txt="${PERSON_STOP_M:-0.23} m"; fi
echo "person_pc: $1 udp $port, model $model, stop $stop_txt, log $PWD/$log"
trap 'kill 0' INT TERM EXIT
# camera_rx는 GStreamer가 든 시스템 OpenCV(/usr/lib/python3)를 써야 한다. venv 경로를 붙이지 않고,
# ~/.local의 pip opencv(GStreamer 없음)가 먼저 읽히지 않게 PYTHONNOUSERSITE=1 (12-18 실물: 4000을 못 열었음)
PYTHONNOUSERSITE=1 ros2 run pode_vision camera_rx --ros-args -r __ns:=/"$1" -p robot:="$1" -p udp_port:=$port 2>&1 | tee -a "$log" &
# 12-21 AVOID_IMPL=dyn: 사람은 동적 회피가 피한다. 멈춤(person_stop)은 끄고(거리 0, 높이 기준 2.0) 상자만 낸다
stop_args=(-p stop_distance_m:="${PERSON_STOP_M:-0.23}")
[ "${AVOID_IMPL:-static}" = dyn ] && stop_args=(-p stop_distance_m:=0.0 -p near_height_frac:=2.0)
PYTHONPATH=$PYTHONPATH:$sp ros2 run pode_vision person_detector --ros-args -r __ns:=/"$1" \
  -p model:="$model" "${stop_args[@]}" 2>&1 | tee -a "$log" &
wait
