# podeamr — 회피 노드 avoid_node (그리고 기존 도킹 · 회피 원본)

이 패키지에는 두 가지가 함께 있습니다.

| 부분 | 파일 | 비고 |
|---|---|---|
| **회피 노드(정리판)** | `podeamr/avoid_node.py` · `fusion.py` · `detector.py`, `launch/avoid.launch.py`, `config/avoid.yaml` | 이 README의 대상. 회피 문제정의 4절 |
| 회피 원본 | `podeamr/sensor_fusion_avoid_learn_fleet.py`, `launch/avoidance.launch.py`, `config/pinky1.yaml` | 그대로 둠(판단 로직의 원본, 비교용) |
| 도킹 원본(#38) | `podeamr/aruco_parking_integrated.py`, `launch/parking.launch.py`, `calibration/` | 도킹 담당. 정리판 도킹은 `pode_dock` |

진행 기록: 이 폴더의 `작업현황.md`. 기준 문서: `회피_문제정의_2026-12-07.md`, `비전_문제정의_2026-12-07.md`.

```
핑키 카메라 ──UDP──▶ camera_rx(pode_vision) ──/<robot>/camera/image_raw──┐
핑키 LiDAR ───────────────────────────────── /<robot>/scan ───────────────┼─▶ avoid_node ──▶ cmd_vel_avoid (받는 쪽 없음)
관제 · 주행 ───────────────────────────── /<robot>/avoidance/enable ──────┘              ├─▶ avoidance/state · obstacle_detected · target_*
                                                                                          └─▶ vision/detections (판단 결과)
```

- 판단(LiDAR 덩어리 · YOLO 짝짓기 · EMA · 타깃 유지 · 사람 정지 · 회피 상태 기계)은 원본 값 · 순서 그대로입니다(`fusion.py`).
- **바퀴 명령은 `cmd_vel_avoid`로만 내고, 받는 쪽은 없습니다.** 회피를 주행에 붙이는 방식(BT · Nav2 플러그인 · mux)은 아직 정하지 않았습니다(문서 2.1). 그래서 이 노드를 켜도 로봇은 움직이지 않습니다.

---

## 1. 설치 (회피를 띄울 PC)

1. 비전 패키지 설치(`pode/pode_vision/README.md` 1절): ROS 2 Jazzy, `ros-jazzy-cv-bridge`, `ros-jazzy-vision-msgs`, `python3-opencv`(시스템, GStreamer 포함), GStreamer 플러그인
2. YOLO 가상환경(비전 문서 4.5-3). 시스템 OpenCV · numpy를 그대로 씁니다.
   ```bash
   python3 -m venv --system-site-packages ~/vision_venv
   touch ~/vision_venv/COLCON_IGNORE
   source ~/vision_venv/bin/activate
   pip install ultralytics "numpy<2"
   pip uninstall -y opencv-python opencv-python-headless setuptools
   python3 -c "import ultralytics, numpy, cv2; print(numpy.__version__, cv2.__file__)"
   # numpy 1.x, /usr/lib/python3/dist-packages/cv2… 가 나와야 함
   ```
   - pip판 OpenCV에는 GStreamer가 없으므로 지웁니다.
   - 가상환경 안 setuptools는 지워 시스템 것(colcon과 맞는 판)을 씁니다. `pip check`에 남는 `ultralytics requires opencv-python` · `torch … setuptools>=77` 경고는 의도한 것입니다.
3. GPU가 있으면 YOLO가 GPU(`cuda:0`)로 돌고, 없으면 CPU로 돕니다.

## 2. 빌드

**가상환경을 켠 터미널에서** 빌드합니다. 그래야 실행 파일이 가상환경 파이썬으로 뜹니다.

```bash
source ~/vision_venv/bin/activate
cd "$IPONIC_WS" && source /opt/ros/jazzy/setup.bash
colcon build --packages-up-to podeamr pode_vision
source install/setup.bash
head -1 install/podeamr/lib/podeamr/avoid_node     # #!/usr/bin/env python3
```

## 3. 실행

```bash
source ~/vision_venv/bin/activate && source "$IPONIC_WS/install/setup.bash"
# 카메라 받기 + 회피를 한 번에(비전 S6)
ros2 launch pode_vision vision.launch.py robot:=pode1 with_avoid:=true
# 또는 회피만(카메라 받기는 따로 떠 있어야 함)
ros2 launch podeamr avoid.launch.py robot:=pode1
```

| 인자 | 기본값 | 뜻 |
|---|---|---|
| `robot` | (필수) | 로봇 이름 공간(`pode1` 등). 토픽이 `/<robot>/…`가 됨 |
| `debug_image` | `false` | `true`면 `avoidance/debug_image`(YOLO 상자 그린 영상) 발행. 영상 창은 띄우지 않음 |
| `params_file` | `config/avoid.yaml` | 파라미터 파일 |

- 통신: `docs/개발_규칙.md`의 `iponic_local` / `iponic_real`
- 한 PC 안에서 큰 영상을 주고받으므로, 영상이 자주 끊기면 도킹 · 비전 시험 때와 같은 Fast DDS 공유 메모리 설정을 확인합니다(`pode/pode_dock/README.md` 2.4).
- 켜기 · 끄기(관제 · 주행 쪽이 보낼 토픽, 시험 때는 손으로):
  ```bash
  ros2 topic pub --once /pode1/avoidance/enable std_msgs/Bool "{data: true}"
  ```

## 4. 토픽 (모두 로봇 이름 공간 안의 상대 이름)

| 종류 | 이름 | 형 | 비고 |
|---|---|---|---|
| 구독 | `scan` | `sensor_msgs/LaserScan` | sensor data QoS |
| 구독 | `camera/image_raw` | `sensor_msgs/Image`(bgr8) | 비전 `camera_rx`가 냄. sensor data QoS |
| 구독 | `avoidance/enable` | `std_msgs/Bool` | true일 때만 바퀴 명령을 냄 |
| 발행 | `cmd_vel_avoid` | `geometry_msgs/Twist` | 원본과 같은 값(직진 0.05 / 회전 ±0.35 / 정지 0). **받는 쪽 없음** |
| 발행 | `avoidance/state` | `std_msgs/String` | 바뀔 때와 1 Hz. `DISABLED` · `FORWARD` · `AVOID` · `PERSON_STOP` · `NO_SCAN` · `NO_CAMERA` · `ERROR` |
| 발행 | `avoidance/obstacle_detected` | `std_msgs/Bool` | 주기마다. 시야 안에서 회피 대상 덩어리가 선택되면 true(사람 정지 때는 false) |
| 발행 | `avoidance/target_angle` | `std_msgs/Float32` | 라디안, **정면 0 · 왼쪽 +**(원본 `/yolo/target_angle`은 도 · 오른쪽 +) |
| 발행 | `avoidance/target_distance` | `std_msgs/Float32` | m. 타깃을 잃으면 0.0을 한 번 |
| 발행 | `avoidance/target_point` | `geometry_msgs/PointStamped` | LiDAR 프레임(원본과 같은 값) |
| 발행 | `vision/detections` | `vision_msgs/Detection3DArray` | enable과 상관없이 `control_hz`마다(빈 목록이라도). `base_footprint`, x 앞 + · y 왼쪽 + |
| 발행(선택) | `avoidance/debug_image` | `sensor_msgs/Image` | `debug_image:=true`일 때만 |

**`vision/detections` 분류(`results[0].hypothesis.class_id`)**

| 모델 클래스(`models/best.pt`) | class_id |
|---|---|
| `person` | `person` |
| `amr_pode` | `robot` |
| `cart`(및 그 밖) | `object` |
| (YOLO 상자와 짝 없음) | `unknown` |
| (영상 끊김 / LiDAR 끊김) | `camera_lost` / `scan_lost` 하나만 |

## 5. 판단 · 안전 (원본 값 그대로)

- 회피 시작 0.15 m, 풀림 0.20 m, 사람 정지 0.20 m, 직진 0.05 m/s, 회전 0.35 rad/s(왼쪽 장애물이면 오른쪽 회전)
- LiDAR가 1.0 s 넘게 안 오면 `NO_SCAN` · 정지
- **영상이 0.5 s(`image_timeout`) 넘게 안 오면 `NO_CAMERA` · 정지**(원본에는 없던 규칙. 원본은 영상이 끊기면 판단 자체가 멈췄음)
- YOLO 결과는 그 영상 stamp와 LiDAR stamp의 차이가 1.0 s 안일 때만 씁니다.
- 판단 · 출력은 10 Hz 타이머(`control_hz`), YOLO는 별도 스레드(최신 영상만)
- 오류가 나면 로그와 `ERROR`를 남기고 종료 코드 1로 끝납니다.
- 파라미터는 `config/avoid.yaml`(원본 값 + `lidar_yaw_deg` 180 · `image_rotate_180` true · `image_timeout` 0.5 · `control_hz` 10 · `detect_range_m` 1.0 · `model_path` · `device`). 안전 값은 느슨하게 바꾸지 않습니다.

## 6. 확인 (회피 문제정의 S1 · S4)

1. S1(파이썬 환경): 1절 마지막 명령이 numpy 1.x와 시스템 `cv2` 경로를 출력해야 합니다.
2. S4(노드): 카메라 받기와 LiDAR가 떠 있는 상태에서 `ros2 launch podeamr avoid.launch.py robot:=pode1`을 띄웁니다.
   - 시작 로그: `python=…/vision_venv/bin/python3 cv2=/usr/lib/python3/dist-packages/…`
   - `ros2 topic echo /pode1/avoidance/state` → `DISABLED`
   - enable을 보내지 않은 동안 `ros2 topic echo /pode1/cmd_vel_avoid`가 조용함
   - 로그에 `YOLO fps=`가 10 s마다
   - `ros2 topic hz /pode1/vision/detections` → 약 10 Hz(꺼진 동안에도)
3. 끊김 대응: enable을 보낸 뒤 카메라 송출을 끄면 0.5 s 안에 `NO_CAMERA`, `cmd_vel_avoid` (0, 0), `vision/detections`에 `camera_lost`

## 7. 시험

```bash
python3 -m pytest pode/podeamr/test -q
```

- `test_fusion.py`: 판단(회피 문제정의 4.7의 13개 + 영상 복구 3개). ROS 없이 돕니다.
- `test_avoid_node.py`: 노드(가짜 검출기 · 가짜 scan · 가짜 영상, YOLO · GPU 필요 없음). ROS 2 Jazzy가 필요합니다.

## 8. 아직 확인하지 않은 것

- 사람 앞 정지 · `person` 분류(사람 필요), 다른 Pode(`robot`) · 카트(`object`) 분류, 상자 회피 방향 실물 확인
- 이 모델은 로봇 카메라 시점 데이터로 다시 학습한 3클래스 모델이라, 일반 사진(눈높이)의 사람은 잘 잡지 못합니다. 확인은 로봇 카메라 영상으로 합니다.
- 한 PC에서 로봇 3대분을 띄울 때의 YOLO fps(비전 문제정의 5절 배치 판단)
