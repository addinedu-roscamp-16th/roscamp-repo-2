# 관제 통합 시험대 (가짜 로봇)

실물 없이 관제(fleet_manager)와 진짜 세우기 노드를 함께 돌려 봅니다. 보완 요청 H-5(2026-12-24)용입니다.

- 노드는 진짜입니다(`StandBox` 액션 · `stand_state` · `set_lock` · `/system/mode`).
- Pi 쪽은 가짜입니다. 가짜 ssh(`test/fake_pi/bin/ssh`)가 이 PC에서 중계를 돌리고, 중계는 가짜 팔(`test/fake_pi/pymycobot`)에 붙습니다.
- 세우기 프로세스는 대역(`stand_in_worker.py`)입니다. 정책 · 카메라를 돌리지 않고, 정한 시나리오대로 단계와 결과를 냅니다. 팔 움직임 · HOME 확인 · `.hold`는 진짜 중계를 거칩니다.

## 실물과 나누는 방법

- 설정은 시험 폴더 안에 새로 만듭니다(`stand_sim.toml`). `config/stand_box.toml`은 읽지도 고치지도 않습니다.
- 집기 설정은 가짜 팔 전용 영점(0 여섯 개)과 예시 자세(`pick_poses_example.json`, 실물 녹화 아님)입니다.
- 가짜 ssh가 잡히지 않거나, `ROS_DOMAIN_ID`가 없거나 6(실물 망)이거나, `ROS_DISCOVERY_SERVER`가 잡혀 있으면 켜지 않습니다.
- 로봇 주소는 없는 이름(`nobody@fake-pi`)입니다.
- 노드 로그에 "실물"이라고 나오는 것은 설정의 `allow_real` 때문입니다. ssh와 팔이 모두 가짜라 실물로 가지 않습니다.

## 켜기

```bash
source /opt/ros/jazzy/setup.bash && source <작업공간>/install/setup.bash   # arm_stand_box · fleet_interfaces 빌드
export ROS_DOMAIN_ID=<시험 번호> ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
cd arm/arm_stand_box
python3 test/fleet_sim/run_sim.py start ~/stand_sim            # 브리지를 함께 켤 때
python3 test/fleet_sim/run_sim.py start ~/stand_sim --mode TEST   # 브리지 없이: /system/mode를 대신 냄
```

관제는 같은 도메인에서 `stand_enabled`가 켜진 설정(`params_file:=`)과 `fake_stand_box:=false`로 켭니다.

선택:
- `--no-pick`: `[pick]`을 비웁니다. `stand_state`가 `ERROR` / `PICK_LOAD_NOT_READY`가 되고, 목표는 모두 `NOT_READY`입니다.
- `--timeout-s 60`: 노드의 회차 시간 한도(실물 기본 280 s)를 줄입니다. `deaf` 시나리오와 함께 씁니다.
- `--default <시나리오>`: 줄에 남은 시나리오가 없을 때 쓸 것(기본 `success`).

## 시나리오 고르기

```bash
python3 test/fleet_sim/run_sim.py queue ~/stand_sim success pick_failed_plate hang:phase_s=5
python3 test/fleet_sim/run_sim.py status ~/stand_sim
python3 test/fleet_sim/run_sim.py home ~/stand_sim     # 사람이 팔을 HOME에 두고 .hold를 지운 셈
```

목표 하나마다 줄의 맨 앞 시나리오를 하나 씁니다. `:phase_s=초`는 단계마다 기다리는 시간입니다(기본 2 s).

| 시나리오 | 지나는 단계 | 노드 결과(success · reason · box_at · home_pending) |
|---|---|---|
| `success` | 세우기 → `PICKING` → `LOADING` → `RETURNING` | 참 · "" · `BASKET` · 거짓 |
| `home_fail` | 위와 같고 HOME에 못 감 | 참 · "" · `BASKET` · **참** |
| `not_ready` | 없음(움직이기 전) | 거짓 · `NOT_READY` · `PLATE` · 거짓 |
| `recognition_error` | `DETECTING` | 거짓 · `RECOGNITION_ERROR` · `PLATE` · 거짓 |
| `stand_failed` | 세우기 | 거짓 · `STAND_FAILED` · `PLATE` · 참 |
| `pick_failed_plate` | `PICKING` | 거짓 · `PICK_FAILED` · `PLATE` · 참 |
| `path_not_clear` | `PICKING`(움직이지 않고 멈춤) | 거짓 · `PICK_FAILED` · `PLATE` · 참 |
| `pick_failed_gripper` | `LOADING` | 거짓 · `PICK_FAILED` · `GRIPPER` · 참 |
| `pick_failed_unknown` | `LOADING` | 거짓 · `PICK_FAILED` · `UNKNOWN` · 참 |
| `arm_fault` | `STANDING` | 거짓 · `ARM_FAULT` · `UNKNOWN` · 참 |
| `hang` | `STANDING`에서 멈춤 요청까지 기다림 | 취소면 `CANCELED`, 락 해제면 `LOCK_RELEASED` · `UNKNOWN` · 참 |
| `deaf` | `STANDING`에서 멈춤 요청도 무시 | 노드 시간 한도에서 `ARM_FAULT` · `UNKNOWN` · 참 |

- 대역은 실물과 같이, 팔을 HOME 밖에 둔 채 끝나면 `.hold`가 남습니다. 그 뒤 `stand_state`는 `ERROR` / `HOLD_FILE`이고 목표는 `NOT_READY`입니다. `home`으로 풀면 `IDLE`로 돌아옵니다.
- `stand_only`로 띄우면(`--stand-only`) 집기 단계는 건너뜁니다. 관제와 함께 쓰는 구성이 아닙니다.

## 시험

`test/test_fleet_sim.py`가 이 시험대를 따로 띄워 성공 · 집기 실패 → `.hold` → 거절 → HOME 확인 → 취소, 집기 설정 없음, 실물 도메인 거절을 확인합니다.
