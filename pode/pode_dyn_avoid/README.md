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

동적(v4.24)을 고르는 때, 둘 중 하나:

1. v4.24 충돌 예측이 **2 s 안 충돌**(`dyn/human_tracking/collision_risk`가 `COLLISION`). 단독 v4.24가 옆으로 비키기 시작하던 기준과 같다. 사람 자리(지도 좌표)를 후보로 낸다.
2. 지금 회피가 낸 후보(경로 위 새 물체, 몸 틈 0.25 m 이하 등 기존 기준)가 **사람 상자와 맞음**: 상자 좌우 ±3° 안, 라이다 거리 차 0.15 m 안, 0.5 s 안의 인식.

그 밖에는 정적. PREPARE에서 고르고 STOP까지 바꾸지 않는다. 로그: `[AVOID MUX] PERSON -> dyn`, `OBJECT -> static`, `COLLISION ttc=… -> dyn`.

동적 회피 한 번: PREPARE(받음) → START(v4.24 READY를 5 s까지 기다려 Enter) → AVOIDING →
`[V424 STOP] COMPLETED`(마지막 10 cm 직진 끝)이면 DONE, 다른 끝이면 FAILED → STOP(남아 있으면 v4.24를 내림) → 2 s 뒤 v4.24를 다시 띄움.

## v4.24 사본에서 바꾼 곳

- 토픽 이름: `V424_TOPICS`로 `/pode1/...` 아래로(발행자 수 검사가 remap을 따라가지 않아 이름 자체를 바꿈). TF는 `V424_ROS_ARGS`의 remap.
  - 바퀴 `/cmd_vel` → `/pode1/avoid_dyn/cmd_vel`(전환 노드가 `cmd_vel_avoid`로 넘김)
  - 사람 상자 `/amr/vision_detections` → `/pode1/person_detections`(PC `person_detector`가 냄)
  - 내부 `/human_tracking/*`, `/scan_filtered` → `/pode1/dyn/...`
- 인식 역할: 카메라(UDP) · YOLO를 빼고 `person_detections`를 받는다. 사람 추적 · 라이다 맞추기는 원본 그대로.
- 감독: 도메인 41 · 터미널 검사 제거, 시작 대기 90 s 한도 제거(Enter는 전환 노드가 stdin으로 줌).
- 나머지(시험 한도 15 s / 35 cm / 90°, 마지막 직진 0.100 m, 0.12 m 사람 정지 등)는 그대로.

## 실행

```bash
AVOID_IMPL=dyn ROBOT=0 tools/real_pode/run_all.sh pode1
```

avoid 탭이 `dyn_pc.launch.py`를, person 탭이 멈춤을 끈 `person_detector`(상자만 냄)를 띄운다.
v4.24 전체 출력은 `tools/real_pode/logs/v424_<ns>_*.log`.

알아 둘 점: 사람 정지(0.23 m)가 꺼지므로 진짜 사람도 인형처럼 피한다(v4.24 자체의 0.12 m 정지만 남음).
