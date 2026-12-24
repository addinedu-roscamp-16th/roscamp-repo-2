# arm_stand_box — 상자 세우기 (강화학습 정책)

누워 있는 상자를 출고 팔(`arm_ship`)로 밀어 세우는 기능입니다. 실물에서 따로 개발한 코드를 팀 프로젝트로 옮겼습니다.
계획, 실물 성공률, 시험 결과는 [개발 요청](../../reports/스프린트_7회차/개발요청.md)에 있습니다.

> **지금은 가짜 로봇으로만 씁니다.** 실물 로봇에는 아직 연결해 보지 않았습니다. 기본 설정(`allow_real = false`)에서는 실물 중계를 켜지 않고, 상대가 실물이면 명령을 보내기 전에 끝납니다.

## 1. 구성

| 위치 | 내용 |
|---|---|
| `arm_stand_box/node.py` | 노드 `stand_box`. fleet이 부르는 `/arm_ship/stand_box` 액션 서버 |
| `arm_stand_box/relay.py` | Pi 중계를 켜고, 쓸 수 있는지 확인하고, 끔 |
| `launch/stand_box.launch.py` · `config/stand_box_node.yaml` | 노드 실행과 설정(Pi 주소, 팔 포트, 잠금 파일) |
| `arm_stand_box/client.py` | 세우기 프로세스를 띄우고 결과를 받음. torch가 필요 없음 |
| `arm_stand_box/worker.py` | 세우기 프로세스. 전용 가상환경에서 한 회차를 돌리고 끝남 |
| `arm_stand_box/episode.py` | 한 회차의 순서와 정지 조건 |
| `arm_stand_box/robot.py` · `pi/jetcobot_relay.py` | PC 쪽 연결과 Pi 쪽 중계. 중계의 `--dry-run`이 가짜 로봇. 노드가 세우기마다 중계를 켜고 끔 |
| `arm_stand_box/profiles/` | 정책 · 보상 · 실행 옵션 묶음 |
| `arm_stand_box/config/stand_box.toml` | 장치 설정(로봇 주소, 카메라, 쓸 프로필) |
| `arm_stand_box/policy/` | 관측 44개 만들기, 정책 실행, 행동 해석 |
| `arm_stand_box/motion/kinematics.py` | 순기구학, IK |
| `arm_stand_box/motion/servo_comp.py` · `compensation.py` | 관절 오차 보상 B1, 프로필에서 보상 고르기 |
| `arm_stand_box/motion/step_plan.py` | 한 걸음 계산과 보내기 전 안전 검사. 바깥에서는 `plan_step()`을 부름 |
| `arm_stand_box/vision/markers.py` | 스테레오 영상 한 짝에서 마커 자세 계산 |
| `arm_stand_box/vision/box_tracker.py` | 마커 자세에서 상자 자세 계산 |
| `arm_stand_box/vision/camera.py` · `replay.py` | USB 카메라 두 대, 시험용 상자 자세 재생 |
| `arm_stand_box/assets/` | 정책 가중치, 기구학 값, 보정 파일 |
| `scripts/` | 개발용: 정책 더하기, 보정 파일 다시 뽑기, 실물 로그와 대조 |

`plan_step()`의 결과 `status`가 `ok`일 때만 `q_command`를 로봇에 보낼 수 있습니다. 나머지는 보내지 않습니다.

| `status` | 뜻 |
|---|---|
| `ok` | 검사를 모두 통과 |
| `ik_failed` | 목표에 닿는 관절각을 못 찾음. 이번 걸음은 움직이지 않음 |
| `outside_firmware_limits` | 펌웨어 관절 한계 밖. 회차를 끝냄 |
| `step_too_large` | 한 걸음 관절 이동이 한도보다 큼. 회차를 끝냄 |
| `floor_risk` | 작업판에 너무 가까움. 회차를 끝냄 |

## 2. 설치

ROS 시스템 파이썬과 numpy 버전이 달라 **전용 가상환경**을 씁니다. 위치는 자유입니다.

```bash
cd "$IPONIC_REPO/arm/arm_stand_box"
python3 -m venv ~/venv/stand_box
~/venv/stand_box/bin/pip install -r requirements-runtime.txt
```

학습용 패키지(Isaac Sim, rsl_rl)는 필요 없습니다.

### 노드 켜기

```bash
ros2 launch arm_stand_box stand_box.launch.py dry_run:=true stand_only:=true   # 중계를 가짜 로봇으로, 세우기만
```

`phony` 패키지 없이 빌드하고 켤 수 있습니다. **실물 Phony 노드와 함께 켜지 않습니다**(설계 6판 4-3, RL 운영에서만 켬).

- **액션(contract 1.11):** `/arm_ship/stand_box`(`StandBox`). goal `kind`는 `stand_kinds`(기본 `box_blue`)에 있어야 하고, 아니면 `UNKNOWN_TARGET`입니다. 결과에 `box_at` · `home_pending`이 있습니다.
- **기본(`stand_only:=false`)은 세우기 → 집기 → Pode 바구니에 싣기 → HOME**입니다(아래 "집기 · 적재 · HOME 복귀"). 설정 `[pick]`의 영점 오프셋 · 녹화 자세 파일이 없으면 모든 목표를 팔을 움직이지 않고 `NOT_READY`로 끝냅니다(지금 패키지 기본 설정이 그렇습니다). `stand_only:=true`는 세우기만 하는 시험용이고 관제와 함께 쓰지 않습니다(성공 = 섰음, `box_at = PLATE`).
- **Phony 상태(`/arm_ship/state`)는 보지 않습니다.** 대신 아래를 직접 봅니다.

| 보는 것 | 방법 |
|---|---|
| 운영 모드 | `/system/mode`(LATCHED)를 받음. 받기 전 목표는 `MODE_MISMATCH`(IR-72) |
| 사람이 팔을 만지는 중 | `/arm_ship/set_lock`을 이 노드가 받음(`serve_set_lock`, 켜질 때 잠김). 풀려 있으면 `LOCK_RELEASED`, 도중에 풀리면 팔을 세우고 `LOCK_RELEASED` |
| 교환과 세우기가 동시에 | Pi의 잠금 파일. Phony와 `arm_lock_file`이 같아야 함 |
| 팔이 HOME 밖에 남음 | Pi에 `<잠금 파일>.hold`가 남으면 교환도 세우기도 `NOT_READY`. 팔을 HOME으로 옮긴 뒤 `ros2 run phony arm_home`으로 확인하면 풀림(`phony`가 없으면 `ssh <Pi> rm /tmp/jetcobot_serial.lock.hold`) |
| 실제 팔이 준비됐는지 | `probe_period_s`(기본 5 s)마다 Pi 중계를 잠깐 켜서 잠금 · `.hold` · HOME · 멈춤을 보고(팔은 움직이지 않음), 카메라 장치가 있는지 봄. 결과를 `/arm_ship/stand_state`(`ArmState`)로 0.2 s마다 냄 |

- **`/arm_ship/stand_state`:** `IDLE` = 시작할 수 있음, `PICKING` = 도는 중, `ERROR` = 준비 안 됨(`detail`에 까닭: `NOT_CHECKED` · `CHECK_STALE` · `REAL_NOT_ALLOWED` · `CAMERA_DOWN` · `RELAY_DOWN` · `ARM_IN_USE` · `HOLD_FILE` · `ARM_MOVING` · `HOME_PENDING` · `MODE_UNKNOWN` · `LOCK_RELEASED` · `PICK_LOAD_NOT_READY`). 온도는 준비 판정에 넣지 않고, 회차 안의 온도 검사(시작 때 `NOT_READY`, 도중 `ARM_FAULT`)는 그대로입니다.
- **비상정지(`/safety/estop`)는 받지 않습니다.** 세우는 중에 멈추려면 관제가 액션을 취소하거나 락을 풉니다.
- `dry_run`도 아니고 설정의 `allow_real`도 `false`이면 중계를 켜지 않고 `NOT_READY`로 끝납니다(`stand_state`는 `REAL_NOT_ALLOWED`).
- 실물 Phony 노드와 함께 켜는 시험에서는 `serve_set_lock:=false`로 켭니다(`set_lock`은 Phony가 받음).

### 집기 · 적재 · HOME 복귀 (설계 N-3 ~ N-5, `pick_load.py`)

**실물에서 검증하기 전입니다.** 가짜 팔 시험(`test/test_pick_load.py`)과 원본 실행 기록 대조(`test/test_pick_geom.py`)까지만 했습니다.

- 세우기가 성공했을 때만 이어서 합니다. 세운 끝 자세에서 **HOME을 거치지 않고** 뒤로 빼기 → 세운 팔 → J2 든 자세 → 상자 위로 갑니다.
- 집기 계산은 2026-12-20 새 팔에서 집어 든 실험 코드(`~/jetcobot_rl_real/box_lay5.py`)를 그대로 옮긴 것입니다(`motion/pick_geom.py`): 카메라로 잰 상자 위치 · 회전 → IK → 6걸음 내려가기 → 잡기 → 8 mm 들기, 손가락 · 몸체와 상자 · 작업판 간격 검사.
- 운반 · 놓기 · 수직 이탈 · HOME 길은 **새 팔에서 녹화한 서보 각**(`[pick] poses_file`)을 따릅니다. 옛 팔 녹화(12-16 · 12-17)는 쓰지 않습니다.
- **모든 구간을 움직이기 전에 검사**합니다. 하나라도 바닥 · 관절 한계 · 상자 간격에 걸리면 팔을 움직이지 않고 `PICK_FAILED`(`path_not_clear`)입니다.
- 멈출 때 그리퍼는 열지 않습니다. 상자를 든 구간은 저속(`carry_speed`)입니다. 놓은 뒤 열림 값을 확인하고(안 열리면 다시 보냄), HOME 복귀가 실패해도 적재 성공은 그대로이고 `home_pending`만 남습니다.
- 적재 판정: 열림 + 팔이 빠진 뒤 작업판 위 상자가 사라짐. 카메라 오류 · 장면 부족(가림)이면 사라짐으로 보지 않고 `UNKNOWN`입니다.
- **각도 틀:** 세우기는 옛 팔 틀 그대로이고, 집기만 새 팔 K2F 틀(모델 각 = 서보 각 + `zero_offset_deg`)로 계산합니다. 변환은 `pick_geom.Frame` 한 곳뿐입니다.

| 끝 | `success` | `reason` | `box_at` |
|---|---|---|---|
| 실었음 | true | | `BASKET` |
| 집기 전 검사(자리 · 계획 · 경로) · 빈손 · 내려가며 상자를 건드림 | false | `PICK_FAILED` | `PLATE` |
| 잡은 채 안 들림 · 놓는 자리에서 안 열림 | false | `PICK_FAILED` | `GRIPPER` |
| 들다 · 옮기다 놓침, 놓았는데 판정 못 함 | false | `PICK_FAILED` | `UNKNOWN` |
| 놓았는데 작업판에 보임 | false | `PICK_FAILED` | `PLATE` |
| 취소 · 락 해제 · 고장 · 온도 | false | `CANCELED` · `LOCK_RELEASED` · `ARM_FAULT` | 그때 자리(쥐었으면 `GRIPPER`) |

`[pick] poses_file`(서보 각 JSON, 새 팔에서 녹화)의 칸:
- `carry`: 들기 뒤 → Pode 위까지 자세 목록. **첫 자세가 상자를 들어 올립니다**(손 기울임을 둔 채로는 25 mm쯤 넘게 수직으로 들 수 없음)
- `place`: 바구니 위 놓는 자세 하나
- `exit`: 놓은 뒤 위로 빼는 자세 목록(하나 이상)
- `home_path`: 이탈 끝에서 HOME(서보 0) 전까지 거칠 자세(비어도 됨)

현장 시험 · 녹화 도구(실물 지시 뒤에만):
- 녹화: `ros2 run arm_stand_box record_pick_poses capture --host <중계> --port <포트> --out pick_poses.json`. **읽기만**(`ping` · `get_angles` · `get_gripper`) 하고 팔을 움직이지 않습니다. 서보 각을 그대로 적습니다(노트북 `relay_client`를 거친 J6 − 39.19 값을 넣지 않음).
- 녹화 검사: `record_pick_poses check pick_poses.json --config <설정> --box 314,-44,0`. 집기 실행과 같은 구간 검사이고, 걸리면 종료 코드 1입니다.
- 세우기 없이 집기만: `python -m arm_stand_box.worker --config <설정> --relay … --pick-only [--from-current]`. 이미 선 상자를 HOME(또는 지금 자세)에서 집습니다. 노드 · 관제는 이 길을 쓰지 않습니다.
- 순서 · 기준: 저장소 밖 문서 `실물시험준비_집기적재_2026-12-24.md`.

### HOME 복귀 (`return_home`, 기본 꺼짐)

**복귀 경로를 실물에서 검증하기 전에는 켜지 않습니다.** 켤 때는 Phony의 `return_home`도 함께 켭니다. 한쪽만 켜면 다른 작업이 HOME이 아닌 곳에서 끝나 다음 작업이 거절됩니다.

- 상자가 선 것을 확인한 뒤에만 HOME(모든 관절 0°)으로 돌아갑니다. 실패 · 취소 · 끊김 때는 그 자리에 멈춥니다.
- 길은 "J2 +15° · J4 −10°로 위 · 뒤로 뺀 뒤 HOME" 하나입니다. 움직이기 전에 계산해서 상자까지 10 mm, 작업판까지 10 mm보다 가까우면 돌아가지 않습니다(`motion/retreat.py`).
- 돌아가는 동안 상자가 5 mm나 5° 넘게 움직이면 멈추고 실패로 끝냅니다.
- HOME에 멈춘 것을 중계가 확인하면 `.hold`를 지웁니다. 닿지 못했으면 세우기는 성공으로 알리고 `.hold`를 남겨 다음 작업을 막습니다.

## 3. 시험

```bash
cd "$IPONIC_REPO/arm/arm_stand_box"
~/venv/stand_box/bin/pip install pytest==9.2.0      # 처음 한 번
PYTHONPATH=. ~/venv/stand_box/bin/python -m pytest test -q
```

- 2분쯤 걸립니다. 가짜 로봇 중계를 실제 프로세스로 띄워 취소 · 통신 단절 · 강제 종료까지 봅니다.
- 노드 시험은 ROS 환경에서 돕니다. `test_with_phony.py`는 실제 Phony 노드를 함께 켜서 보므로 `phony`가 있을 때만 돕니다.
  ```bash
  source <작업공간>/install/setup.bash      # fleet_interfaces(1.10)가 있는 곳
  PYTHONPATH=.:../phony:$PYTHONPATH STAND_BOX_PYTHON=~/venv/stand_box/bin/python python3 -m pytest test/test_node.py test/test_with_phony.py -q
  ```
- torch가 없는 환경(`colcon test`, CI)에서는 정책과 전체 실행 시험을 건너뜁니다. **코드를 고쳤으면 위 명령으로 꼭 돌립니다.**
- `test/data/real_steps.json`은 2026-12-14 실물 두 회차(성공 1 · 실패 1)의 기록입니다. 같은 입력에서 같은 명령이 나오는지 봅니다.

실물 로그 전체와 대조하기(로그가 있는 PC에서만, 로봇과 통신하지 않음):

```bash
PYTHONPATH=. ~/venv/stand_box/bin/python scripts/check_against_logs.py ~/jetcobot_rl_real/logs
```

## 4. 가중치와 보정 파일

| 파일 | 내용 | 다시 만들어야 할 때 |
|---|---|---|
| `models/ep20s_actor.pt` | 정책 ep20s의 실행용 부분(약 0.6 MB). 원본에서 학습용 값만 뺌 | 정책을 바꿀 때 |
| `models/manifest.json` | 가중치의 SHA-256과 원본 정보. 값이 다르면 실행을 거부함 | 위와 같음 |
| `kinematics/jetcobot_arm.json` | 관절 프레임과 한계 | 팔 모델이 바뀔 때 |
| `calibration/servo_comp_v2.json` · `servo_comp_j3.json` | 관절 보상 계수. **이 팔 한 대에서 잰 값** | 팔이나 서보를 바꿀 때 |
| `calibration/stereo_1280.npz` | 스테레오 카메라 보정(1280 × 720) | 카메라를 바꾸거나 두 카메라 사이가 움직였을 때 |
| `calibration/registration.json` | 작업판과 로봇 베이스의 위치 관계, 상자 마커 위치 | 카메라가 아니라 **바닥 마커 · 작업판 · 로봇 베이스**가 움직였을 때, 상자 마커를 다시 붙였을 때 |

파일을 다시 뽑는 방법은 `scripts/export_assets.py` 머리말에 있습니다.

## 5. 정책과 보상 바꾸기

재학습한 정책을 쓰는 순서입니다. 관측 44개 · 행동 6개 · 신경망 모양이 지금과 같아야 합니다.

1. 정책을 더합니다. 원본 체크포인트에서 실행용 부분만 뽑고 SHA-256을 적습니다.
   ```bash
   PYTHONPATH=. ~/venv/stand_box/bin/python scripts/add_policy.py --name <이름> --source <원본.pt>
   ```
2. `profiles/ep20s_b1.toml`을 복사해 새 프로필을 만들고 `policy`, `steps`, `target_scale` 등을 고칩니다.
3. 보상을 바꾸려면 새 계수 파일을 `assets/calibration/`에 넣고 프로필의 `[compensation]`에 파일 이름을 적습니다. 방식은 `none`, `b1`, `b2`(J2 상승을 두 번에 나눔) 가운데 고릅니다.
4. 설정 파일의 `profile`을 새 이름으로 바꿉니다. 코드는 고치지 않습니다.

모르는 이름이나 잘못된 값이 있으면 실행하지 않고 오류를 냅니다. **새 정책이나 보상은 실물에서 다시 확인해야 합니다.**

## 6. 가짜 로봇으로 돌려 보기

```bash
# 터미널 1: 가짜 로봇. 켜질 때 나오는 포트 번호를 적어 둠
python3 pi/jetcobot_relay.py --dry-run --port 0 --max-step-deg 30
```

`config/stand_box.toml`을 다른 곳에 복사해 세 군데를 고칩니다: `[robot]`의 `host = "127.0.0.1"`과 `port`, `[box]`의 `source = "replay"`와 `replay_file`.
상자 자세 파일은 `[{"pos_m": [0.2732, -0.05, 0.03], "quat_wxyz": [1, 0, 0, 0]}]` 꼴의 목록이고, 걸음마다 다음 자세로 넘어갑니다.

```bash
# 터미널 2: 프로세스만
PYTHONPATH=. ~/venv/stand_box/bin/python -m arm_stand_box.worker --config <복사한 설정>
```

노드와 액션으로 돌리려면 중계를 따로 켜지 않습니다. `[box]`만 고친 설정으로 노드를 켜면 노드가 가짜 로봇 중계를 켭니다(Pi에 ssh로 접속합니다).

```bash
ros2 launch arm_stand_box stand_box.launch.py dry_run:=true arm_state_required:=false config_file:=<복사한 설정>
ros2 action send_goal -f /arm_ship/stand_box fleet_interfaces/action/StandBox "{request_id: a1, order_id: T1}"
```

- 포트 5098 · 5099를 짐작해 쓰지 않습니다. 개발 PC에 실물 로봇으로 이어지는 프로그램이 떠 있을 수 있습니다.
- 프로세스를 터미널에서 직접 돌릴 때 입력을 닫으면(Ctrl-D) 취소로 봅니다.
- 상자가 누운 자세 하나만 주면 `STAND_FAILED`로 끝나는 것이 정상입니다.

관제와 함께 실물 없이 돌려 보려면 `test/fleet_sim/README.md`(관제 통합 시험대: 진짜 노드 + 가짜 Pi · 팔 + 시나리오 대역)를 봅니다.

## 7. 결과 읽기

마지막 줄 `result`의 `reason`은 액션 결과 사유이고, `code`는 자세한 원인입니다.

| `reason` | 뜻 | 팔 |
|---|---|---|
| (빈 값) | 섰음 | 마지막 자세 그대로 |
| `STOPPED` | 중단 요청을 받음. 노드가 이유에 따라 `CANCELED` · `LOCK_RELEASED`로 알림 | 그 자리에 멈춤 |
| `NOT_READY` | 시작할 수 없음(설정, 팔이 홈이 아님, 온도) | 움직이지 않음. 온도만 시작 자세에서 걸릴 수 있음 |
| `RECOGNITION_ERROR` | 상자를 못 찾음, 시작 자리가 아님, 도중에 놓침 | 움직이기 전이거나 멈춤 |
| `STAND_FAILED` | 끝까지 했지만 서지 않음, 또는 다음 걸음이 안전 검사에 걸림 | 마지막 자세 그대로 |
| `ARM_FAULT` | 통신 · 추종 · 온도 등 사람이 봐야 하는 정지 | `stop_confirmed`가 `false`면 **멈췄는지 확인되지 않음** |

`STAND_FAILED`는 contract 1.11의 `StandBox` 사유 상수입니다. 운반 건 사유 표에는 없으므로 관제가 운반 건 보고에서 `PICK_FAILED`로 바꿉니다.

## 8. 지켜야 할 것

- 정책, IK, 보상, 비전 계산과 안전 검사 값은 실물에서 확인한 그대로입니다. 바꾸면 실물 시험을 다시 해야 합니다.
- 프로필 `ep20s_b1`은 실물에서 가장 많이 시험한 조건(이동 1.5배, B1 보상)입니다.
- 세우기 프로세스는 서보 힘을 풀지 않고, 끝난 뒤 팔을 스스로 치우지 않습니다. 다음 회차는 팔이 홈에 있어야 시작합니다.
- 60 × 80 × 35 mm 상자와 등록된 ArUco 마커(4×4, 22 mm)를 전제로 합니다.
