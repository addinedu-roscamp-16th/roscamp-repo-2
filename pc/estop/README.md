# estop (비상정지 노드)

PC에서 도는 비상정지 발행기. 정지는 HTTP(`POST /estop`)로 받고, 해제는 ROS 서비스(`/safety/release`)로만 받는다.
상태(정지 중인지, 언제부터인지)는 파일에 먼저 저장한 뒤 `/safety/estop`으로 낸다. 설계는 `docs/superpowers/specs/2026-12-15-sprint7-estop-design.md`.
이름 · QoS는 코드에 적지 않고 `contract.yaml`에서 읽는다(IR-01).

## 실행 파일

| 실행 파일 | 하는 일 |
|---|---|
| `estop_node` | 실제 비상정지 노드. 정지 HTTP, `/safety/release` 서비스, 상태 파일 저장, `/safety/estop` 발행. SIGTERM이면 정상 종료 |
| `estop_stub` | 대역. estop 노드가 없는 실행에서 `active=false`를 한 번 내고 그대로 둔다. 진짜 estop 노드의 흔적(다른 발행자 또는 `/safety/release` 서비스)이 보이면 내지 않고, 낸 뒤에도 1초마다 보다가 늦게라도 보이면 발행기를 없애고 종료 코드 1로 끝난다. launch(`fakes.launch.py` · `gz.launch.py`)는 대역이 끝나면 실행 전체를 멈춘다 |

대역 `estop_stub`의 "진짜 발행자가 있으면 뜨지 않음" 확인은 `discover_wait_s`(5초) 대기가 끝나면 발행기를 만들기 직전에 확인하고, 낸 뒤에는 1초마다 확인한다. 그래도 디스커버리 서버 환경처럼 발견이 아주 늦을 수 있는 곳에서는 안전망일 뿐 보증이 아니다. 진짜 노드와 겹친 짧은 동안(발견 시간 + 1초 이하)에 새로 붙은 구독자는 대역의 `active=false`를 마지막 값으로 들고 있을 수 있으니, 그런 노드는 다시 띄우거나 estop 노드를 다시 띄워야 한다. 실제 실행에는 비상정지 발행기를 하나만 띄운다.

## 파라미터

| 노드 | 파라미터 | 기본값 | 뜻 |
|---|---|---|---|
| `estop_node` | `state_file` | `~/.ros/estop_state.json` | 상태 파일 경로. 시험 · 예행은 임시 경로를 명시 |
| `estop_node` | `http_host` | `0.0.0.0` | 정지 HTTP를 받는 주소. 화면이 다른 PC에서도 부르므로 모든 주소 |
| `estop_node` | `http_port` | `8100` | 정지 HTTP 포트. 0이면 빈 포트(시작 로그에 실제 포트가 찍힘) |
| `estop_stub` | `discover_wait_s` | `5.0` | 진짜 estop 노드가 있는지 보려고 처음 기다리는 시간(초) |

estop 노드는 실제 시계(`time.time_ns`)를 쓴다. 시뮬 시계를 따르지 않는다.

## 상태 파일

JSON 한 덩어리: `{"version": 1, "active": true, "source": "ADMIN", "stamp_ns": 1797468020329803493}`.

- 저장 순서: 임시 파일 쓰기 + `fsync` -> `os.replace` -> 부모 폴더 `fsync`. 셋이 모두 끝나야 "저장됨"이다.
- **저장이 어디서든 실패하면 상태 파일을 지운다.** 다음 켬은 파일이 없으니 `source=BOOT` 정지로 시작한다. 그래서 오래된 `active=false`나 반쯤 바뀐 파일이 남아 재시작만으로 정지가 풀리는 일이 없다.
- 켤 때 파일이 없거나 깨졌거나 값이 틀리면(`stamp_ns`가 ROS 시각 범위 밖 포함) `active=true` `source=BOOT`로 시작한다.
- `stamp`는 값이 바뀔 때마다 앞 값보다 크다. 해제는 지금 값이 정지 중이고 `stamp`가 같을 때만 받는다.

## 정지 HTTP

정지만 받는다. 해제 · 락 길은 HTTP로 열지 않는다. 모든 답에 CORS 머리가 붙는다.

```bash
# 정지 (source는 ADMIN | TABLET, 없거나 모르는 값이면 ADMIN)
curl -s -X POST http://localhost:8100/estop -H 'Content-Type: application/json' -d '{"source":"ADMIN"}'
# -> {"active": true, "source": "ADMIN", "stamp": {"sec": ..., "nanosec": ...}, "already_active": false}
```

`/estop` 이외 경로는 모든 메서드에 404, `/estop`의 `POST` · `OPTIONS` 이외 메서드는 405다.

## 해제 (ROS 서비스)

해제 요청의 `stamp`는 지금 정지의 `stamp`여야 한다. 새 정지가 들어왔거나 이미 풀렸으면 `accepted=false`, `reason="INVALID_REQUEST"`다. 같은 `request_id`는 처음 답을 그대로 돌려준다(저장 실패 답도 굳으므로, 고치려면 새 `request_id`).

```bash
ros2 topic echo --once /safety/estop      # 지금 stamp 확인 (QoS는 contract 기준, 맞지 않으면 --qos-durability transient_local --qos-reliability reliable)
ros2 service call /safety/release fleet_interfaces/srv/EStopRelease \
  "{request_id: 'manual-1', stamp: {sec: <sec>, nanosec: <nanosec>}}"
```

## 비상정지 주소 설정

화면 · 브리지가 이 노드의 정지 주소를 아는 설정은 ROS 파라미터 `estop_url`로 통일한다(예: `-p estop_url:=http://<PC>:8100/estop`). 받는 쪽은 `feat/e-stop-bridge-web`에서 붙는다.

## 이 패키지에서 열지 않는 것

- `/safety/set_lock`: 락 길은 별도 결정 묶음이라 이 패키지에서 열지 않는다. 서비스는 `/safety/release` 하나다.
- HTTP 해제 · 락: 열지 않는다.

## 한계

- 저장이 실패해 상태 파일을 지우려 했는데 지우기도 실패하면, 오래된 값이 남을 수 있다(로그만 남긴다).
- 대역 `estop_stub`의 발행자 확인은 보증이 아니다(위 실행 파일 절).
- 포트를 일부러 다르게 준 두 실제 노드는 막지 못한다. 실제 노드는 한 실행에 하나만 둔다.
- 해제를 저장 · 발행한 뒤 답하기 전에 노드가 죽으면, 같은 request_id 재요청은 "비상정지 중이 아님" 거절을 받는다(해제 답 캐시는 메모리에만 있다). 실제 상태는 /safety/estop을 따른다.
- 꺼지는 중(종료 신호 뒤)에 들어온 정지는 파일에는 저장되지만 발행되지 않고 클라이언트가 답을 못 받을 수 있다. 다음에 켜면 정지 상태로 시작한다.
- 판정 -> 저장 -> 메모리 -> 발행은 잠금 하나 안에서 이어서 한다. 저장이 느리면 그만큼 정지 HTTP가 기다린다.

## ES-10 통합 실행

실제 estop 노드를 먼저 띄운 뒤 가짜 Pode · 가짜 팔 · fleet을 띄운다(대역 · 가짜 central · 브리지 대역 · 실물 `pode_dock` 없음). estop 노드가 죽으면 실행 전체가 끝난다. `estop_required`는 `true`여야 하며(기본), 아니면 거절한다. 다만 가짜 로봇(fake-arm) · core-fleet PR 병합 전에는 로봇 쪽이 이 값을 아직 읽지 않는다(효과 없음).

실행 순서: DB -> 이 launch -> 준비 확인 -> 브리지 -> central. 프로세스 시작은 "준비 완료"가 아니므로 준비는 예행에서 직접 확인한다.

```bash
# 임시 상태 파일을 명시한다(실제 ~/.ros/estop_state.json을 건드리지 않음)
ros2 launch iponic_bringup estop_it.launch.py estop_state_file:=/tmp/it/estop_state.json
ros2 launch iponic_bringup estop_it.launch.py --show-args    # 받는 인자 목록
```

받는 인자: `estop_state_file`(`""`) · `estop_http_host`(`0.0.0.0`) · `estop_http_port`(`8100`) · `estop_required`(`true`) · `scenario`(`real_three_orders`) · `robots` · `fake_robots`(`pode1 pode2 pode3`) · `fake_arms`(`arm_left arm_right arm_ship`, `none`이면 가짜 팔 없음) · `params_file` · `contract_file`.

## 시험

```bash
# 순수 시험 (ROS 없음, CI pytest 작업과 같은 조건)
env -u AMENT_PREFIX_PATH -u PYTHONPATH bash -c 'source ~/venv/iponic/bin/activate; PYTHONPATH=pc/estop python -m pytest pc/estop/test -q'

# ROS 시험 (도메인 6은 쓰지 않는다)
source /opt/ros/jazzy/setup.bash && source ~/iponic_ws/install/setup.bash && source ~/venv/iponic/bin/activate
export ROS_DOMAIN_ID=77 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST; unset ROS_DISCOVERY_SERVER
PYTHONPATH=pc/estop:$PYTHONPATH python -m pytest pc/estop/test -q
```

`test_launch_estop_it.py`는 설치본(`iponic_bringup`)을 읽으므로 `cd ~/iponic_ws && colcon build --packages-select iponic_bringup estop`(`--symlink-install` 없이) 뒤에 돈다. 설치본이 없으면 건너뛴다.
