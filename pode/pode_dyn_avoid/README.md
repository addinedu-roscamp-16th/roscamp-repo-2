# pode_dyn_avoid (12-21, 사본 시험)

사람 인형이면 **v4.24 동적 회피**, 그 밖의 장애물은 **지금 회피(`lidar_avoidance`)** 가 피한다.
잘 되면 협동 시험에 쓰고, 안 되면 이 패키지와 `AVOID_IMPL=dyn` 몇 줄만 빼면 원래대로 돌아간다.
FSM · 선택기 · 로봇 코드는 고치지 않는다.

## 구성

| 파일 | 하는 일 |
|---|---|
| `pode_dyn_avoid/v424.py` | `pinky_dynamic_v424.py`(sha256 `da1b5df6…`) 사본. 바꾼 곳은 아래 |
| `pode_dyn_avoid/dyn_switch.py` | 전환 노드. FSM에는 `avoidance/control` · `avoidance/state` · `avoidance/candidate` · `cmd_vel_avoid`로 회피 노드 하나처럼 보인다 |
| `tools/real_pode/dyn_pc.launch.py` | 볼트 거르기 + `lidar_avoidance`(이름만 `avoid_static/*`) + `dyn_switch` |

## 전환 기준

동적(v4.24)을 고르는 때, 셋 중 하나:

1. v4.24 충돌 예측이 **2 s 안 충돌**(`dyn/human_tracking/collision_risk`가 `COLLISION`). 단독 v4.24가 옆으로 비키기 시작하던 기준과 같다. 사람 자리(지도 좌표)를 후보로 낸다.
2. 지금 회피가 낸 후보(경로 위 새 물체, 몸 틈 0.25 m 이하 등 기존 기준)가 **사람 상자와 맞음**: 상자 좌우 ±3° 안, 라이다 거리 차 0.15 m 안, 0.5 s 안의 인식.
3. (12-22) **앞쪽 사람(카메라 상자만)**: 사람 상자의 라이다 거리 **0.6 m** 안, 상자 안쪽 끝(정면에 가까운 쪽)의
   진행 방향 옆 거리 **0.3 m** 안이 최근 0.5 s의 상자 **3장 중 2장** 이상. v4.24 추적을 기다리지 않고 후보를 내
   FSM이 Nav부터 멈추게 하고, v4.24가 선 채로 사람을 잡아 회피한다. 지나갔는지는 따로 판정하지 않는다(사용자 결정).
   (실물 12-22: 정적 기준 0.15 ~ 0.25 m에서 넘기면 인형이 잘려 추적이 끊김. Nav가 빨라 추적을 잡기 전에 지나감.)

1 · 3으로 고른 선택이 살아 있는 동안(10 s) 정적 후보는 선택을 덮어쓰지 않고 FSM에도 넘기지 않는다
(`[AVOID MUX] static candidate held`).
그 밖에는 정적. PREPARE에서 고르고 STOP까지 바꾸지 않는다. 로그: `[AVOID MUX] PERSON -> dyn`, `OBJECT -> static`,
`COLLISION ttc=… -> dyn`, `EARLY -> dyn`(근거 `[AVOID MUX BASIS] EARLY …`).

동적 회피 한 번: PREPARE(받음) → START(v4.24 READY를 5 s까지 기다려 Enter) → AVOIDING →
`[V424 STOP] COMPLETED`(마지막 10 cm 직진 끝)이면 DONE, 다른 끝이면 FAILED → STOP(남아 있으면 v4.24를 내림) → 2 s 뒤 v4.24를 다시 띄움.

## v4.24 사본에서 바꾼 곳

- 토픽 이름: `V424_TOPICS`로 `/pode1/...` 아래로(발행자 수 검사가 remap을 따라가지 않아 이름 자체를 바꿈). TF는 `V424_ROS_ARGS`의 remap.
  - 바퀴 `/cmd_vel` → `/pode1/avoid_dyn/cmd_vel`(전환 노드가 `cmd_vel_avoid`로 넘김)
  - 사람 상자 `/amr/vision_detections` → `/pode1/person_detections`(PC `person_detector`가 냄)
  - 내부 `/human_tracking/*`, `/scan_filtered` → `/pode1/dyn/...`
- 인식 역할: 카메라(UDP) · YOLO를 빼고 `person_detections`를 받는다. 사람 추적 · 라이다 맞추기는 원본 그대로.
- 감독: 도메인 41 · 터미널 검사 제거, 시작 대기 90 s 한도 제거(Enter는 전환 노드가 stdin으로 줌).
- 완료 문 각도(12-22): `_finish424().ANGLE` 60° → **45°**. 사람이 옆으로 60°까지 가면 카메라 시야(약 ±30°) 밖이라
  추적을 잃고 끝났다(실물 12-22 10:00:41, 55.4°에서 `TRACK FAILED`). 예측 틈 검사와 10 cm 직진 중 라이다 검사는 그대로.
- 추적을 잃은 뒤 마무리(12-22, `_planner_v424` `lost_finish_tick`): 사람이 완료 문 각도를 넘은 지 1.5 s 안에 추적을 잃으면
  (옆으로 비켜 사람이 카메라 시야 밖으로 나감) 라이다만으로 0.3 s 확인(직진 자리 `swept_body` · `front_gap` · footprint) 뒤
  10 cm 직진(`[V424 LOST FINISH]` → `[V424 FINAL_FORWARD] route=SIDE_LOST`). 직진 중 검사는 원본 `final_tick` 그대로.
  실물 12-22 10:27:33: 45°는 넘었지만 예측 틈이 1.3 cm 모자라 더 비키던 중 0.7 s 뒤 추적을 잃고 2 s 정지로 끝남.
  `V424_LOST_FINISH=0`이면 원본 동작.
- 사람 처음 잡기(12-22, v4.24 사본, A 보강): 처음 잡을 때는 상자 각도 **±10°**(원래 ±3°) 안이고 상자의 라이다 거리
  (`distance_m`) **±0.15 m** 안인 덩어리만 후보로 본다. 맞는 덩어리가 없으면 잡지 않고 기다린다(뒤쪽 물체를 사람으로 잡지 않게).
  로그 `[SEED BOX DIST]`(고른 것) · `[SEED BOX WAIT]`(없음). `V424_SEED_BOX_DIST=0`이면 원본.
  (실물 11:33: 인형 덩어리 +16.0°가 상자 +18.1 ~ +25.3° ±3° 밖이라 빠지고 1.03 m 물체를 잡음)
- 오래된 신원 기억 버리기(12-22, v4.24 사본): 처음 잡기 전에 사람 위치 기억이 2 s보다 오래됐으면 버린다
  (실물 11:50: 대기 중 170 s 전에 기억한 위치와 0.65 m 떨어졌다고 인형을 탈락시킴). 로그 `[V424 ID STALE RESET]`.
  `V424_ID_STALE_S=0`이면 원본.
- 계획기 주기 측정(12-22, v4.24 사본, 동작 안 바꿈): 2 s마다 `[V424 LOOP] … work_mean · work_max · gap_max · slow`,
  0.15 s 넘는 주기는 `[V424 LOOP SLOW]`. 명령 유효 시간이 0.18 s라 주기가 늦으면 `planner timeout`. `V424_LOOP_LOG=0`이면 끔.
- 사람 회피 실패 뒤(12-22, FSM): FSM 파라미터 `avoidance_person_fail_free`(기본 true)면 `avoid_impl=DYN` 회차가 실패해도
  "실패한 자리 0.3 m 안 회피 안 받음"을 걸지 않는다. 정적 회피 실패는 그대로. 로봇 배포 필요.
- 첫 움직임 허락 범위(12-22, `can_start`): 원본은 사람이 0.18 ~ 0.50 m, 정면 ±31.8°(cos 0.85) 안일 때만 첫 명령을 낸다.
  전환 기준 3(0.6 m · 옆 0.3 m)에서 멈춘 뒤에도 출발하도록 **0.60 m, cos 0.50(±60°)** 로 넓혔다.
  `V424_START_MAX_M=0.50 V424_START_COS=0.85`면 원본.
- 나머지(시험 한도 15 s / 35 cm / 90°, 마지막 직진 0.100 m, 0.12 m 사람 정지 등)는 그대로.

## 실행

```bash
AVOID_IMPL=dyn ROBOT=0 tools/real_pode/run_all.sh pode1
```

avoid 탭이 `dyn_pc.launch.py`를, person 탭이 멈춤을 끈 `person_detector`(상자만 냄)를 띄운다.
v4.24 전체 출력은 `tools/real_pode/logs/v424_<ns>_*.log`.

알아 둘 점: 사람 정지(0.23 m)가 꺼지므로 진짜 사람도 인형처럼 피한다(v4.24 자체의 0.12 m 정지만 남음).
