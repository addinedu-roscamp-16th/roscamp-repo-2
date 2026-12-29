#!/usr/bin/env bash
# start.sh가 띄운 것을 내린다(프로세스 그룹에 SIGTERM. 뒤에서 도는 launch는 SIGINT를 무시한다).
cd "$(dirname "$(readlink -f "$0")")" || exit 1
pid=$(cat logs/launch.pid 2>/dev/null)
[ -n "$pid" ] && pgrep -g "$pid" > /dev/null || { echo "not running"; exit 0; }
# pid 파일이 오래되어 번호가 다시 쓰였을 수 있다: 우리 launch를 돌리는 그룹만 내린다
# NO_MOTION=1 start.sh는 pode_fsm.launch.py를 start.sh의 인자 순서 그대로 띄운다
pgrep -g "$pid" -f 'real_pode\.launch\.py|pode_fsm\.launch\.py namespace:=[^ ]+ no_motion:=true initial_x:=' \
  > /dev/null || {
  echo "group $pid is not real_pode.launch.py or pode_fsm.launch.py (old pid file?); nothing stopped"
  exit 1; }
kill -TERM -- "-$pid"
for i in $(seq 40); do
  pgrep -g "$pid" > /dev/null || break
  # 녹화만 하는 IMU 노드가 버티면 2 s 뒤 그것만 강제로 끝낸다(정지를 늦추지 않게)
  [ "$i" -lt 5 ] || pkill -KILL -g "$pid" -f 'lib/pinky_imu_bno055/main_node'
  sleep 0.5
done
# launch가 끝난 뒤에는 이 그룹을 다시 찾지 못하므로 남은 것은 여기서 마저 끝낸다.
# 바퀴를 모는 제조사 bringup이 남았으면 아무것도 강제로 끝내지 않고 아래에서 실패로 알린다
if pgrep -g "$pid" > /dev/null && ! pgrep -g "$pid" -f 'pinky_bringup' > /dev/null; then
  echo "killed after 20 s: $(pgrep -g "$pid" -a | cut -c1-200 | tr '\n' ';')"
  kill -KILL -- "-$pid"
  for _ in 1 2 3 4; do pgrep -g "$pid" > /dev/null || break; sleep 0.5; done
fi
if pgrep -g "$pid" > /dev/null; then
  echo "still alive after 20 s: $(pgrep -g "$pid" -l | tr '\n' ' ')"; exit 1
fi
# 내린 시각: start.sh가 바로 다시 띄우지 않고 START_REST_S만큼 쉬는 데 쓴다
date +%s > logs/stopped_at
echo "stopped"
