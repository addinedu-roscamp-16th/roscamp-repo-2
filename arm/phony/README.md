# phony — 출고 팔(`arm_ship`) ROS 2 패키지

포니 담당 코드 두 개를 팀 인터페이스(`SwapBasket`)에 맞춰 한 노드로 묶었다.

| 단계 | 원본 | 동작 |
|---|---|---|
| `take_full` | `test_ros_pick_place.py` (출고) | 찬 바구니: Pode 위 → 출고대, 위로 빠짐 |
| `put_empty` | `vision_exc.py` (입고, 시험 중) | 카메라로 빈 바구니 더미(LEFT/RIGHT) 고름 → 맨 위 바구니를 Pode 위에 놓음 |

PC 노드가 Pi(`jetcobot@192.168.0.80`)에 ssh로 `phony/pi_scripts/*.py`를 보내 실행한다. Pi에는 ROS가 없어도 된다.

## 기준

- 팀 `dev` `59e063b`: contract 1.4, 통신 규칙 v1.11. 관제 개발 안내 2026-12-03(`SH-F` · `SH-S` · `SH-T`).
- 이름 · QoS는 `fleet_interfaces` 설치본의 `contract.yaml`에서 읽는다(IR-01).
- `phony/contract.py` · `phony/admin.py`는 팀 코드 사본(파일 머리에 원본 위치). 팀 원본이 바뀌면 다시 복사.

## 동작 규칙

| 상황 | 결과 |
|---|---|
| `set_mode` 받기 전 | 움직이지 않고 `success=false, reason=MODE_MISMATCH` (IR-72) |
| 락 해제 중 | `LOCK_RELEASED` |
| 다른 교환 중 · `ERROR` 중 | `NOT_READY` |
| `take_full` · `put_empty` 둘 다 false | `INVALID_REQUEST` |
| 집기 · 놓기 · 이동 실패 | `PICK_FAILED`, 상태 `IDLE` (바구니를 쥐고 멈췄으면 `ERROR` + `ARM_FAULT`) |
| 빈 바구니 인식 실패(10 s) | `RECOGNITION_ERROR`, 팔 안 움직임 |
| 취소 | Pi에 Ctrl-C → `mc.stop()`, `CANCELED` + 끝낸 단계 플래그 |
| `success` | 요청한 단계를 모두 끝냈을 때만 true |
| `ERROR` 복귀 | 관리자 락 해제(쥐고 있으면 `confirm_drop=true` 필요) → 손으로 정리 → 락 잠금 → `IDLE` (SH-F10) |
| `/fleet/heartbeat` | 구독해서 1.5 s 끊김을 로그로만 남김 (동작은 SH-T4 결정 뒤) |

## 아직 안 정해진 것 (코드에 `TODO`)

- `TODO(SH-T3)`: 모드 전 목표를 결과 사유로 알릴지, 접수 거절로 할지.
- `TODO(SH-T4)`: heartbeat 끊김 시 동작.
- `TODO(SH-T7)`: `put_empty`는 Pode 위에서 그리퍼를 연 순간을 완료로 본다. 원본에 빠지는 동작이 없어 팔이 Pode 위에 남는다.
- SH-T1: 한 번에 두 단계를 하면 관제 `swap_timeout_s` 60 s를 넘을 수 있다(입고 이동 속도 15, 이동마다 최대 45 s).
- 1단 바구니 관절각은 아직 측정 전이다(`swap_node.py` `STACK_POSES`).
- `/arm_ship/stand_box`는 열지 않는다(SH-S6).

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
