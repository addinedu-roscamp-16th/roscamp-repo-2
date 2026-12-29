# pode_aisle_first

"통로 먼저" 노드 `aisle_first`가 있습니다. 전역 costmap의 장애물 층을 끈 채 출발해 전역 경로가 통로 안의 장애물을 모르고 통로로 나게 하고, 로봇이 통로 안에서 못 지나가면 층을 켜서 넓은 곳으로 돌아가게 합니다. 시뮬과 실물이 같은 코드를 씁니다. 처음에는 `sim/fleet_gz_sim`의 시뮬 시제품이었습니다.

| 파일 | 내용 |
|---|---|
| `pode_aisle_first/rules.py` | 모드 규칙(순수 함수). ROS 없이 시험합니다 |
| `pode_aisle_first/node.py` | 위치(TF), 주행 상태, 사람 기다림 신호를 받아 0.2 s마다 규칙을 돌리고 costmap 서비스를 부릅니다 |

## 켜는 법

- `nav2.launch.py`(`pode_nav_config`)의 `aisle_first:=true`. 기본은 `false`이고, 끄면 노드를 띄우지 않고 설정도 바꾸지 않습니다.
- 켜면 Nav2 설정 사본에서 `global_costmap.obstacle_layer.enabled`만 `false`로 바꾸고, 로봇 namespace 안에 이 노드를 띄웁니다. 지역 costmap의 장애물 층은 그대로 켜져 있어 controller의 충돌 검사는 그대로입니다.
- 실물: `AISLE_FIRST=1 tools/real_pode/start.sh ...`(launch에 `aisle_first:=true`). `tools/real_pode/deploy.sh`가 이 패키지를 보냅니다.
- 시뮬: `ros2 launch fleet_gz_sim one_pode.launch.py aisle_first:=true`.

## 규칙

- AISLE(시작): 장애물 층 끔. 주행 중에 `stall_s`(5.0 s) 동안 `progress_m`(0.05 m) 넘게 못 움직이면 DETOUR로 갑니다.
- DETOUR: 장애물 층을 켭니다. 멈춘 곳에서 `resume_m`(0.40 m) 넘게 벗어나거나, 주행이 끝나거나, 새 goal이 오면 AISLE로 돌아가며 층을 끄고 전역 costmap을 지웁니다.
- 주행 중인지는 `navigate_to_pose/_action/status`에 끝나지 않은 goal이 있는지로 봅니다. 그 상태를 받은 적이 없으면 `plan`을 `plan_timeout_s`(2.5 s) 안에 받았는지로 봅니다. 새 goal은 끝나지 않은 goal의 id가 바뀐 때입니다(상태가 없으면 경로 끝점이 `goal_change_m` 0.20 m 넘게 옮겨진 때).
- 사람 기다림: `people_wait`(`std_msgs/Bool`, 로봇 namespace 안, 임시 이름)가 `true`인 동안은 진척 시간을 세지 않습니다. `false`가 되면 기다린 만큼 기준 시각을 미뤄, 기다리기 전까지 센 시간부터 이어서 셉니다. 신호를 받은 적이 없거나 마지막 메시지가 `people_wait_timeout_s`(2.0 s)보다 오래되면 기다림이 없는 것과 같습니다. 사람 멈춤 노드(TT-73)는 켜져 있는 동안 5 Hz로 계속 냅니다(RELIABLE · VOLATILE). 파라미터 `people_wait_topic`을 비우면 구독하지 않습니다. DETOUR에는 영향이 없습니다.
- 모드가 바뀔 때만 INFO 한 줄을 남깁니다(`aisle_first: detour on at (x, y) after 5.0 s without progress`, `aisle_first: back to aisle mode (...)`). 그래서 launch의 `log_level`을 이 노드에 넘기지 않습니다.

| 파라미터 | 기본값 | 뜻 |
|---|---|---|
| `plan_timeout_s` | 2.5 | action 상태를 받은 적이 없을 때: 이 시간 안에 `plan`을 받았으면 주행 중 |
| `progress_m` | 0.05 | 이보다 멀리 가면 진척(기준 위치를 옮긴다) |
| `stall_s` | 5.0 | 이 시간 동안 진척이 없으면 돌아가기를 켠다. controller 진척 검사(10 s)보다 짧아야 한다 |
| `resume_m` | 0.40 | 멈춘 곳에서 이보다 멀어지면 통로 모드로 돌아간다 |
| `goal_change_m` | 0.20 | action 상태를 받은 적이 없을 때: `plan`의 끝점이 이보다 멀리 옮겨지면 새 goal로 본다 |
| `people_wait_topic` | `people_wait` | 사람 기다림 신호(`std_msgs/Bool`). 비우면 구독하지 않는다 |
| `people_wait_timeout_s` | 2.0 | 마지막 `people_wait`가 이보다 오래되면 거짓으로 본다. 0 이하는 거절한다 |
| `pose_relay_topic` | (빈 값) | 비면 `/tf`에서 위치를 받는다. 주면 그 토픽(`pode_pose_relay/PoseRelay`)에서 받는다(launch `pose_relay:=true`면 `pose_relay_slow`) |
| `tick_s` | 0.2 | 규칙을 돌리는 주기(s) |
| `request_timeout_s` | 2.0 | 층 켜기 · 끄기 · 지우기 요청의 응답이 이보다 늦으면 버리고 다시 낸다(WARN `timed out, retrying`). 0 이하는 거절한다 |

## 한계

- 진척을 위치로만 셉니다. 제자리에서 돌거나 첫 경로를 기다리는 시간도 5 s를 넘으면 DETOUR가 됩니다.
- `people_wait`를 내는 노드가 `true`인 채 죽어도 2.0 s 뒤에는 기다림이 아닌 것으로 봅니다. 그 2.0 s 동안은 진척 시간을 세지 않습니다. 구독은 RELIABLE · VOLATILE(depth 10)이라, 내는 쪽이 BEST_EFFORT면 받지 못합니다.
