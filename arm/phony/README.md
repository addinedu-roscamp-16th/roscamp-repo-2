# phony — 출고 팔(`arm_ship`) ROS 2 패키지

포니 담당 코드 두 개를 팀 인터페이스(`SwapBasket`)에 맞춰 한 노드로 묶었다.

| 단계 | 원본 | 동작 |
|---|---|---|
| `take_full` | `test_ros_pick_place.py` (출고) | 찬 바구니: Pode 위 → 출고대, 위로 빠짐 |
| `put_empty` | `vision_exc.py` (입고, 시험 중) | 카메라로 빈 바구니 더미(LEFT/RIGHT) 고름 → 맨 위 바구니를 Pode 위에 놓음 |

PC 노드가 Pi(`jetcobot@192.168.0.80`)에 ssh로 `phony/pi_scripts/*.py`를 보내 실행한다. Pi에는 ROS가 없어도 된다.

## 기준

- 비상정지: **contract 1.10**(`fleet_interfaces`를 1.10으로 빌드해야 노드가 켜진다), 통신 규칙 v1.16 IR-72, 7회차 개발 요청 RQ-S5.
- 교환: 팀 `dev` `59e063b`: contract 1.4, 통신 규칙 v1.11. 관제 개발 안내 2026-12-03(`SH-F` · `SH-S` · `SH-T`).
- 이름 · QoS는 `fleet_interfaces` 설치본의 `contract.yaml`에서 읽는다(IR-01).
- `phony/contract.py` · `phony/admin.py`는 팀 코드 사본(파일 머리에 원본 위치). 팀 원본이 바뀌면 다시 복사.

## 동작 규칙

| 상황 | 결과 |
|---|---|
| 비상정지 중, 또는 `/safety/estop` 값을 받기 전 | 움직이지 않고 `ESTOP`(모드 검사보다 먼저). 강제 입력도 거절. 모드 · 락은 받음 |
| 작업 중 비상정지 | Pi에서 `mc.stop()`, 결과 `ESTOP` + 끝낸 단계 플래그, 상태 `ESTOP`. 쥔 것은 놓지 않음 |
| 비상정지 해제 | 하던 일을 잇지 않고 움직이지 않음. 정리할 것이 없으면 `IDLE`, 있으면 `ERROR` |
| `set_mode` 받기 전 | 움직이지 않고 `success=false, reason=MODE_MISMATCH` (IR-72) |
| 락 해제 중 | `LOCK_RELEASED` |
| 다른 교환 중 · `ERROR` 중 | `NOT_READY` |
| 다른 프로그램이 팔을 쓰는 중(상자 세우기용 Pi 중계 등) | 움직이지 않고 `NOT_READY`, 상태는 `IDLE` |
| 움직이는 중에 끝났는데 Pi가 멈췄다고 답하지 않음(취소 · ssh 끊김) | 상태 `ERROR`. 사람이 확인하고 락 해제 → 잠금으로 풀 때까지 다음 교환은 `NOT_READY` |
| `take_full` · `put_empty` 둘 다 false | `INVALID_REQUEST` |
| 집기 · 놓기 · 이동 실패 | `PICK_FAILED`, 상태 `ERROR` (팔이 HOME 밖에 남음). 팔이 움직이기 전의 실패면 `IDLE` |
| 빈 바구니 인식 실패(10 s) | `RECOGNITION_ERROR`, 팔 안 움직임 |
| 취소 | Pi에 Ctrl-C → `mc.stop()`, `CANCELED` + 끝낸 단계 플래그 |
| `success` | 요청한 단계를 모두 끝냈을 때만 true |
| `ERROR` 복귀 | 관리자 락 해제(쥐고 있으면 `confirm_drop=true` 필요) → 손으로 정리 → **`ros2 run phony arm_home`으로 HOME 확인**(Pi의 `.hold`를 지움) → 락 잠금 → `IDLE` (SH-F10) |
| `/fleet/heartbeat` | 구독해서 1.5 s 끊김을 로그로만 남김 (동작은 SH-T4 결정 뒤) |

## 아직 안 정해진 것 (코드에 `TODO`)

- `TODO(SH-T3)`: 모드 전 목표를 결과 사유로 알릴지, 접수 거절로 할지.
- `TODO(SH-T4)`: heartbeat 끊김 시 동작.
- `TODO(SH-T7)`: `put_empty`는 팔이 HOME에 온 뒤 완료로 본다(`return_home: true`). 이 기준을 관제와 확정할 것.
- SH-T1: 한 번에 두 단계를 하면 관제 `swap_timeout_s` 60 s를 넘는다(2026-12-19 실측 65 ~ 82 s). 관제 기본 설정도 arm_ship 120 s로 늘리기를 제안함. 실물 설정 `fleet_params_real.yaml`은 이미 120 s다.
- `/arm_ship/stand_box`는 열지 않는다(SH-S6). 강화학습 상자 세우기는 별도 노드(`arm/arm_stand_box`)가 열고 fleet이 직접 부른다. 이 패키지와는 아래 잠금 파일로만 이어진다.

입고 관절각은 `phony/inbound_poses.py` 한 곳에 있다(노드와 `vision_test` 공용, Pode 쪽 두 자세는 2026-12-19에 다시 정함). 집는 자세의 근거인 2026-12-08 녹화는 `recordings/*.jsonl`에 있다. 실행에는 쓰지 않는다.

## 빌드 · 실행

팀 저장소에서는 `arm/phony`에 있다(브랜치 `phony_fleet`). 저장소를 `<작업공간>/src/` 아래에 받았으면 `colcon build --packages-select fleet_interfaces phony`. 아래와 docs의 경로(`~/phony_ws`, `~/phody_fleet_ws`, `~/iponic_net`)는 Phody PC 기준이다. 다른 PC는 `~/iponic_net/net_ds.sh` 대신 저장소의 `tools/net/net_ds.sh`를 쓴다.

```
cd ~/phony_ws && source ~/phody_fleet_ws/install/setup.bash && colcon build --symlink-install
```

코드 설명 · 어디를 고치나 (원래 두 파일과의 대응): [docs/코드_안내.md](docs/코드_안내.md)

다른 PC에 처음 깔 때: [docs/설치_다른PC.md](docs/설치_다른PC.md)

실행 방법 전체:
- 혼자 시험(도메인 84, LOCALHOST, 서버 없음, 손으로 목표): [docs/실행_혼자.md](docs/실행_혼자.md)
- 관제 · 디스커버리 서버와 함께(도메인 6): [docs/실행_관제연동.md](docs/실행_관제연동.md)

필요한 것: PC → Pi 비밀번호 없는 ssh(`ssh-copy-id jetcobot@192.168.0.80`), Pi가 PC UDP 5003으로 카메라를 보내고 있을 것, PC에 `python3-gi` · `gstreamer1.0-plugins-good` · `python3-opencv`.

## 비상정지

비상정지는 노드(`swap_node.py`)만 안다. 값과 판단은 `phony/estop.py` 한 곳에 있다. 팔을 움직이는 모듈은 왜 멈추는지 모르고, 아래 공통 중단 인터페이스만 지킨다. 자세한 동작과 시험 결과: `reports/스프린트_7회차/구현기록_출고팔_비상정지_2026-12-16.md`.

| 방향 | 이름 | 뜻 |
|---|---|---|
| 노드 → 모듈 | `should_stop()` | `True`가 되면 팔을 세우고 끝낸다. 취소 · 비상정지 · 노드 종료를 구분하지 않는다 |
| 모듈 → 노드 | `stopped` | 중단 요청 때문에 끝났다 |
| 모듈 → 노드 | `stop_confirmed` | 팔을 세웠다는 답을 받았다 |
| 모듈 → 노드 | `moved` | 팔이 움직였을 수 있다 |

교환의 모듈은 `phony/remote.py`이고 결과는 `PiResult`다. 새 작업을 붙일 때는 노드의 `_begin` → `_should_stop` → `_end`를 그대로 쓴다.

- `estop_required`(기본 `true`): `/safety/estop`에서 해제 값을 받기 전에는 움직이지 않는다. 실물 · 연동 실행은 그대로 둔다.
- estop 노드가 없는 혼자 시험만 `estop_required:=false`.
- `vision_test`는 노드 없이 팔을 움직이는 시험 도구라 비상정지를 보지 않는다. 혼자 시험할 때만 쓴다.

## 노드가 작업 도중에 꺼졌을 때

작업 중이거나 `ERROR`인 동안 `unfinished_file`(기본 `~/.local/state/iponic/phony_unfinished`)이 있다. 노드가 강제 종료되거나 `ERROR`인 채로 꺼지면 이 파일이 남고, 다시 켜면 `ERROR`로 시작한다. 팔과 바구니를 확인한 뒤 락 해제 → 잠금으로 푼다. **노드를 껐다 켜는 것으로는 `ERROR`가 풀리지 않는다.**

## 팔을 쓰는 프로그램은 한 번에 하나

Pi 스크립트는 팔에 연결하기 전에 `phony/pi_scripts/guard.py`로 잠금 파일(`arm_lock_file`)을 잡고, 팔 포트를 연 다른 프로그램이 있는지도 본다. 있으면 움직이지 않고 끝나고 교환은 `NOT_READY`다. 상자 세우기가 도는 동안이 여기에 걸린다.
`<잠금 파일>.hold`가 있어도 같다. 상자 세우기가 팔을 상자 옆에 두고 끝났다는 표시다. **사람이 팔을 HOME으로 옮기고 `ros2 run phony arm_home`으로 확인해야 교환이 된다.** 다른 사용자 계정으로 켠 프로그램의 포트는 보이지 않으므로 Pi에서는 같은 계정을 쓴다.

## HOME에서 시작하고 HOME으로 돌아오기 (`return_home`, 기본 켜짐)

2026-12-19 실물 교환 3회(왼쪽 2단 · 왼쪽 1단 · 오른쪽 1단)로 확인한 경로라 기본으로 켠다. **끄지 않는다:** 끄면 입고가 출고대 위에서 바로 더미로 가는데, 실물로 확인하지 않은 길이다. 출고 · 입고 단계마다 아래대로 한다. HOME은 모든 관절 0도다.

| 때 | 동작 |
|---|---|
| 시작 | HOME(오차 `home_tolerance_deg`)이 아니면 움직이지 않고 `NOT_READY` |
| 정상 종료 | HOME에 돌아가 멈춘 것을 확인한 뒤 끝. 두 단계를 한 번에 하면 사이에도 HOME에 간다 |
| 실패 · 취소 · 비상정지 · 끊김 · 복귀 실패 | 돌아가지 않고 그 자리에 멈춤. `ERROR`와 Pi의 `.hold`가 남아 다음 작업을 막음 |

- `put_empty_done`은 팔이 HOME에 온 뒤에만 `true`다. 관제가 이 값을 보고 Pode를 출발시키기 때문이다(SH-T7). `took_full`은 내려놓았으면 복귀에 실패해도 `true`다.
- 거칠 자세는 `swap_node.py`의 `TAKE_FULL_HOME_VIA` · `PUT_EMPTY_HOME_VIA`다. 지금은 둘 다 비어 있다(바로 HOME). 입고 경로는 `PINKY_ABOVE`로 빠지며 끝난다.
- 상자 세우기 노드(`arm_stand_box`)의 `return_home`은 아직 기본이 꺼짐이다. 세우기 뒤에는 전과 같이 `.hold`가 남아, 사람이 `arm_home`으로 확인해야 교환이 된다.
- 막힌 것을 풀 때: 팔 주변을 확인하고 `ros2 run phony arm_home`(확인만) 또는 `arm_home --move`(HOME으로 바로 움직임, 사람이 보면서). 그 뒤 `ERROR`면 락 해제 → 잠금.

## 시험 (가짜 로봇)

실물 Pi에 접속하지 않는다. `test/fake_pi`의 가짜 ssh와 가짜 로봇팔을 쓴다.

```
source <작업공간>/install/setup.bash      # fleet_interfaces(1.10)가 있는 곳
cd arm/phony && PYTHONPATH=.:$PYTHONPATH python3 -m pytest test -q
```
