# pode_vision — Pode 카메라 받기와 검출

로봇(핑키) 카메라 영상을 PC에서 받아 그 로봇 이름 공간의 ROS 토픽으로 냅니다. 도킹(`pode_dock`) · 회피 노드는 이 토픽을 받습니다. 검출 노드 `detector`(기본 끔, 5.1절)는 그 영상과 라이다로 앞에 있는 것의 종류와 자리를 냅니다.

```
핑키 podeN: libcamerasrc → v4l2h264enc → RTP ──UDP(robots.yaml의 udp_port)──▶ PC: camera_rx
                                                                          → /podeN/camera/image_raw
                                                                          → /podeN/camera/camera_info
```

- 기준 문서: `비전_문제정의_2026-12-07.md`(4절 작업 지시, S1 ~ S6)
- 진행 기록: 이 폴더의 `작업현황.md`

| 파일 | 역할 |
|---|---|
| `pode_vision/camera_rx.py` | 받는 노드(실행 파일 `camera_rx`). GStreamer로 받아 `image_raw`(bgr8) · `camera_info`를 냄 |
| `pode_vision/detector.py` | 검출 노드(실행 파일 `detector`). `vision/detections` · `vision/boxes`를 냄 |
| `pode_vision/matching.py` | ROS 없는 계산: 라이다 덩어리, YOLO 상자와 짝짓기, 끊김 표시 |
| `pode_vision/yolo.py` | YOLO 모델 감싸기 |
| `config/camera_shm.xml` | 검출을 켤 때 `camera_rx`가 쓰는 Fast DDS 설정(공유 메모리 16 MB) |
| `pode_vision/calib.py` | ROS 없는 계산: npz → CameraInfo 값, 로봇 표 읽기 · 검사, 받는 파이프라인 문자열 |
| `launch/vision.launch.py` | `robot:=podeN` 하나로 그 로봇의 `camera_rx`(+ 검출, + 도킹, + 회피)를 띄움 |
| `scripts/camera_tx.sh` | 로봇 쪽 송출(사람이 로봇에서 실행) |
| `calib/` | 로봇별 캘리브레이션 파일. 넣는 법은 `calib/README.md` |
| `test/` | 단위 시험(ROS 없이 돎) |

---

## 1. PC 설치 (영상을 받을 PC)

```bash
sudo apt install ros-jazzy-cv-bridge ros-jazzy-vision-msgs python3-opencv \
    gstreamer1.0-plugins-good gstreamer1.0-plugins-bad gstreamer1.0-libav
```

확인: OpenCV가 GStreamer를 쓸 수 있어야 합니다. `YES`가 나와야 합니다.

```bash
python3 -c "import cv2; print(cv2.getBuildInformation())" | grep -i gstreamer
```

- **pip판 OpenCV(`opencv-python`)를 깔지 않습니다.** GStreamer가 빠져 있어 `camera_rx`가 영상을 못 받습니다. 깔려 있으면 지웁니다(`pip uninstall opencv-python opencv-python-headless`).
- 검출(YOLO)을 띄울 PC만 가상환경이 필요합니다. 시스템 OpenCV · numpy를 그대로 쓰고, `detector`만 이 파이썬으로 돕니다(빌드와 `camera_rx`는 시스템 파이썬 그대로).
  ```bash
  python3 -m venv --system-site-packages ~/vision_venv && touch ~/vision_venv/COLCON_IGNORE
  ~/vision_venv/bin/pip install ultralytics "numpy<2" "typing_extensions>=4.14"
  ~/vision_venv/bin/pip uninstall -y opencv-python opencv-python-headless setuptools
  ~/vision_venv/bin/python3 -c "import torch, ultralytics, cv2; print(torch.cuda.is_available(), cv2.__file__)"
  # True(GPU가 있을 때)와 /usr/lib/python3/dist-packages/cv2… 가 나와야 함
  ```
  - `typing_extensions`를 빼면 시스템의 옛 판이 잡혀 `torch`를 import하지 못합니다.

## 2. 빌드

```bash
cd "$IPONIC_WS" && source /opt/ros/jazzy/setup.bash
colcon build --packages-up-to pode_vision        # 검출 모델이 든 podeamr도 함께 빌드됨. 도킹도 같이 쓰면: pode_vision pode_dock
source install/setup.bash
```

`IPONIC_WS` · `IPONIC_REPO`는 `docs/개발_규칙.md` "작업 공간"대로 `~/.bashrc`에 둡니다. `vision.launch.py`와 `camera_tx.sh`가 `IPONIC_REPO`로 `config/robots.yaml`을 찾습니다.

## 3. 로봇별 값: `config/robots.yaml`

로봇마다 다른 값은 저장소 루트 `config/robots.yaml`의 그 로봇 항목에 둡니다(개발 규칙).

```yaml
pode1: {type: pode, udp_port: 4000, calibration: pode1.npz}
pode2: {type: pode, udp_port: 4001, calibration: pode2.npz}
pode3: {type: pode, udp_port: 4002, calibration: pode3.npz}
```

- `udp_port`: 그 로봇이 PC로 보내는 영상 포트입니다. Pode는 4000 ~ 4002를 씁니다.
  - **팔 카메라 포트 5001 ~ 5003은 쓰지 않습니다**(쓰면 오류).
  - 포트가 겹쳐도 오류입니다.
- `calibration`: `calib/` 안의 파일 이름입니다(`calib/README.md`).
- **로봇 ↔ 핑키 IP 대응은 아직 확정하지 않았습니다.** 각 핑키가 지금 어느 포트로 보내는지와 함께 비전 S4에서 확인합니다.

## 4. 통신 설정

`docs/개발_규칙.md`의 `tools/net/net_ds.sh` 함수를 씁니다.
- 혼자 하는 시험(내 도메인, 이 PC 안, 서버 없음): `iponic_local`
- 실물 망(도메인 6, 디스커버리 서버): `iponic_real`

## 5. 실행 (PC)

```bash
ros2 launch pode_vision vision.launch.py robot:=pode1
```

| 인자 | 기본값 | 뜻 |
|---|---|---|
| `robot` | (필수) | `config/robots.yaml`의 Pode 이름. 없으면 오류 |
| `robots_file` | `""` | robots.yaml 위치. 비면 `$IPONIC_REPO/config/robots.yaml` |
| `camera` | `true` | `false`면 `camera_rx`를 띄우지 않음(다른 곳에서 이미 받고 있을 때) |
| `detector` | `false` | 검출 노드도 띄움(5.1절). `with_avoid`와 함께 켜면 오류 |
| `detector_python` | `python3` | 검출 노드를 돌릴 파이썬. 보통 `$HOME/vision_venv/bin/python3` |
| `model_path` | `""` | YOLO 모델. 비면 `share/podeamr/models/best.pt` |
| `device` | `""` | 비면 GPU가 있으면 `cuda:0`, 없으면 `cpu` |
| `tracks` | `false` | 추적 노드도 띄움(5.2절). 바퀴 명령은 내지 않음 |
| `with_dock` | `false` | `pode_dock`의 `dock.launch.py`를 같은 이름 공간으로 같이 띄움 |
| `with_avoid` | `false` | 회피 노드 launch(`podeamr` `avoid.launch.py`)를 같이 띄움. 아직 없어서 켜면 이유를 말하고 멈춤(비전 S6) |
| `debug_image` | `false` | 도킹 · 회피 노드에 넘김 |

- **`with_dock:=true`는 관제가 그 로봇의 도킹 노드를 띄우지 않을 때만 씁니다.** 관제 `pc.launch.py`의 `dock_node_robots`도 같은 도킹 노드를 띄우므로, 둘 다 켜면 `/podeN/dock` 서버가 둘이 됩니다.
  - 확인: `ros2 action info /podeN/dock` → `Action servers: 1`
- 로봇 3대분을 한 PC에서 같이 띄워도 됩니다(포트가 서로 다름). 영상이 아직 안 오는 로봇은 1 s마다 `no image yet` 경고만 내고 기다립니다.
- launch 없이 노드만 띄우려면 다음과 같습니다.
  ```bash
  ros2 run pode_vision camera_rx --ros-args -r __ns:=/pode1 -p robot:=pode1 -p udp_port:=4000
  ```
  - `calibration_file`이 비면 `share/pode_vision/calib/<robot>.npz`를 씁니다.

`camera_rx` 파라미터: `robot`(필수), `udp_port`(필수), `width` 640, `height` 480, `calibration_file` `""`, `frame_id` `camera_optical_frame`, `stale_warn_s` 1.0

### 5.1 검출 노드 `detector`

YOLO는 이 노드에서만 돕니다. 로봇마다 하나씩 PC에 띄우고, 검출이 필요한 쪽(`pode_fsm`의 비전 연결, 회피 등)은 토픽을 받습니다.

```bash
ros2 launch pode_vision vision.launch.py robot:=pode1 detector:=true detector_python:=$HOME/vision_venv/bin/python3
```

실물 키트에서는 `VISION_LINK=1`이면 `fleet.sh`가 로봇마다 띄웁니다(`tools/real_pode/transport_cleaner/README.md`).

| 토픽(로봇 이름 공간) | 형 | 내용 |
|---|---|---|
| 받음 `camera/image_raw` · `scan` | `Image`(bgr8 · rgb8) · `LaserScan` | sensor data QoS |
| 냄 `vision/detections` | `vision_msgs/Detection3DArray` | 10 Hz(빈 목록이라도), reliable 5. 앞 1.0 m, ±31° 안의 라이다 덩어리마다 하나. `frame_id`는 `base_footprint`, x 앞 · y 왼쪽, 가장 가까운 점. 묶음 `header.stamp`는 YOLO가 본 영상의 시각, 검출마다의 `header.stamp`는 자리를 잰 스캔 시각(2026-12-21부터. 자리를 다른 틀로 옮길 때는 이 시각으로 TF를 찾음) |
| 냄 `vision/boxes` | `vision_msgs/Detection2DArray` | 영상 한 장을 볼 때마다(빈 목록이라도), reliable 5. YOLO 상자 그대로, header는 그 영상의 것 |

- `vision/detections`의 `class_id`: `person` · `robot`(모델의 `amr_pode`) · `object`(`cart` 등) · `unknown`(짝지은 상자 없음, 점수 0). 스캔이 1.0 s 끊기면 `scan_lost`, 영상이 0.5 s 끊기면 `camera_lost`가 (0, 0)에 하나 나옵니다.
- `vision/boxes`의 `class_id`는 모델의 이름 그대로입니다(`person` · `amr_pode` · `cart`).
- **`vision/boxes`의 좌표는 YOLO가 본 바로 선 영상의 픽셀입니다.** 카메라가 거꾸로 달려 있어 `camera/image_raw`를 180° 돌려 봅니다(`image_rotate_180`). `image_raw` 위에 그리려면 `(폭 − x, 높이 − y)`로 바꿉니다. 폭 · 높이는 `camera/camera_info`에 있습니다.
- 바퀴 명령과 회피 상태는 내지 않습니다. YOLO가 실패하면 이유를 남기고 종료 코드 1로 끝납니다.
- 팀 `avoid_node`도 YOLO를 돌리고 같은 `vision/detections`를 내므로 **같은 로봇에 함께 띄우지 않습니다.** 다른 발행자가 보이면 경고합니다.
- 영상 한 장(921 KB)이 Fast DDS 공유 메모리 기본 크기보다 커서, 그대로면 같은 PC의 받는 노드가 영상을 절반쯤 놓칩니다. `detector:=true`면 launch가 `camera_rx`에 `config/camera_shm.xml`을 줍니다. `camera:=false`로 쓸 때는 먼저 떠 있는 `camera_rx`를 `FASTRTPS_DEFAULT_PROFILES_FILE=<그 파일>`로 띄워야 합니다.

출처: 덩어리 나누기, 짝짓기, 끊김 규칙과 값, 인식 설정은 팀 저장소 `feat/pode-avoid-vision`(`015fd440e`)의 `pode/podeamr/podeamr/fusion.py` · `detector.py`를 참고해 새로 썼습니다. 그 파일은 들여오지 않았습니다. 모델은 `podeamr`가 설치하는 `best.pt`를 그대로 씁니다.

### 5.2 추적 노드 `track_node` (기본 꺼짐)

`vision/detections`를 물체마다 이어 자리 · 속도 · 2초 뒤 자리를 냅니다. 관제의 복구 에이전트가 "지나가는 사람(기다림)"과 "서 있는 사람(돌아감)"을 가르는 데 쓸 값이고, 그 에이전트는 `feat/agent-recovery`에만 있어 이 가지에는 아직 읽는 곳이 없습니다. 실물 키트에서는 `VISION_LINK=1`이면 `vision.sh`가 검출과 함께 띄웁니다(`VISION_TRACKS=0`이면 뺌). 바퀴 명령은 내지 않습니다. 로봇마다 하나씩, 그 로봇 이름 공간에서 띄웁니다.

```bash
ros2 launch pode_vision vision.launch.py robot:=pode1 detector:=true tracks:=true detector_python:=$HOME/vision_venv/bin/python3
# 검출 노드가 이미 떠 있으면 추적 노드만:
ros2 run pode_vision track_node --ros-args -r __ns:=/pode1 -r /tf:=tf -r /tf_static:=tf_static
```

| 토픽(로봇 이름 공간) | 형 | 내용 |
|---|---|---|
| 받음 `vision/detections` | `Detection3DArray` | 검출마다의 `header`(스캔 시각 · 틀)로 TF를 찾아 `odom` 틀에 옮긴다. 검출 `header` 시각이 비었으면 묶음 `header`를 씀(팀 `avoid_node` · 예전 검출 노드) |
| 받음 `tf` · `tf_static` | TF | `odom`←검출 틀(스캔 시각), `map`←`odom`(최신) |
| 냄 `vision/tracks` | `std_msgs/String`(JSON) | 10 Hz, best effort 5(기록용, 읽는 노드 없음. contract에는 아직 없다) |

`vision/tracks` 형식:

```json
{"stamp": 1797497406.95, "frame": "map", "valid": true,
 "tracks": [{"id": 3, "kind": "person", "x": 1.234, "y": 0.512, "vx": 0.41, "vy": -0.02, "speed": 0.41,
             "x2": 2.07, "y2": 0.47, "valid": true, "age_s": 0.08, "samples": 17}]}
```

- `stamp`: 추적에 넣은 가장 늦은 스캔 시각(s, 로봇 시계). 아직 없으면 `null`. `age_s`는 "마지막 프레임의 스캔 시각 + 스캔에서 받기까지 늦음 + 받은 뒤 지난 시간"을 지금으로 보고 셉니다. PC와 로봇 시계는 chrony로 맞춘다는 통신 규칙 IR-42를 따릅니다. 늦음(받은 때 노드 시계 − 스캔 시각)이 −0.05 ~ `latency_max_s`(2 s) 밖이면 늦게 온 프레임이거나 시계가 어긋난 것이므로, 그 프레임은 추적에 넣지 않고 셈만 하며(로그 `clock_off`) 그 뒤의 `valid`는 모두 `false`입니다. 범위 안의 프레임이 다시 오면 돌아옵니다. 앞날 시각이 찍힌 프레임 하나가 뒤에 오는 정상 프레임을 묵은 것으로 만들지 않습니다.
- `frame`: `map`. 최신 map←odom TF가 없으면 `odom`이고 그때 `valid`는 `false`.
- 위 `valid`: map TF가 있고, 마지막 검출 메시지가 `max_age_s`(0.5 s) 안에 왔고, 그것이 `camera_lost` · `scan_lost`가 아님. 이것이 `false`면 추적마다의 `valid`도 모두 `false`.
- 추적마다: `id`(같은 물체는 같은 번호), `kind`(지난 1 s(`label_hold_s`) 동안 2번(`label_min`) 이상 붙은 이름표 가운데 가장 많은 것: `person` · `robot` · `object`, 없으면 `unknown`), `x` · `y`(마지막 측정 시각의 추정 자리, m), `vx` · `vy` · `speed`(m/s, 로봇이 움직인 만큼은 빠짐), `x2` · `y2`(지금부터 2 s 뒤 등속 자리 = 자리 + 속도 × (2 + `age_s`)), `valid`(측정 5개 이상 · 0.3 s 이상 이어짐 · 마지막 측정이 0.5 s 안), `age_s`(마지막 측정에서 지난 시간), `samples`(받은 측정 수).
- 0.5 s(`reset_gap_s`) 넘게 못 본 추적은 버립니다. 다시 보이면 새 번호입니다.
- 짝짓기: 종류가 어긋나지 않고 게이트 안인 짝 가운데 가장 많이 잇고, 그다음 비용 합이 가장 작게 정합니다(헝가리안). `unknown`(YOLO 이름표가 빠진 라이다 덩어리)은 어느 추적과도 짝지을 수 있어, YOLO가 사람을 몇 장 놓쳐도 번호와 속도가 이어집니다. `person`과 `robot`처럼 다른 이름표끼리는 짝짓지 않습니다. 게이트(9.21) 밖으로 튄 검출은 그 추적을 바꾸지 않고 새 추적이 됩니다.
- 그 스캔 시각의 odom TF가 아직 없으면 기다렸다가(`tf_timeout_s` 0.2 s) 다시 보고, 그래도 없으면 그 프레임을 버리고 셉니다. 10 s마다 `tracks: frames=… no_tf=… old=… clock_off=… now=…`를 남깁니다.

파라미터: `odom_frame` `odom`, `map_frame` `map`, `rate_hz` 10.0, `tf_timeout_s` 0.2, `latency_max_s` 2.0, 그리고 계산 값(`tracks.py` `TrackParams`) `measurement_std` 0.05, `accel_std` 0.15, `initial_velocity_std` 0.20, `max_age_s` 0.5, `reset_gap_s` 0.5, `min_samples` 5, `min_duration_s` 0.3, `gate` 9.21, `horizon_s` 2.0, `step_s` 0.1, `label_hold_s` 1.0, `label_min` 2, `label_cost` 1.0.

출처: 계산(`pode_vision/tracks.py`)은 작업 폴더의 `pinky_dynamic_v424.py`에서 `_kalman_tracker`의 `CVKalman`과 상수, `_trajectory_predictor_v416`의 등속 `predict`만 가져왔습니다. 바퀴 명령 · 길 계획 · 절대 토픽 이름(`/human_tracking/...`)은 가져오지 않았습니다. 바꾼 것(여러 물체, 측정 표준편차 0.01 → 0.05 m)은 그 파일 머리에 적었습니다.

Gazebo에는 카메라가 없으므로 `tools/vision_stand_in/person_detections.py`가 사람 모형의 참 자리로 같은 꼴의 `vision/detections`를 냅니다(그 폴더 README. 이 도구는 `feat/agent-recovery`에만 있습니다).

#### 5.2.1 실물 확인 (로봇 1대, 한 단계씩)

추적 노드는 바퀴를 움직이지 않습니다. 로봇은 서 있는 채로 합니다(주행 · 관제 명령을 주지 않음). 아래는 `pode1` 예이고, 각 단계의 결과를 보고 다음으로 넘어갑니다.

모든 창에서 먼저 통신 설정을 합니다. 실물 키트로 띄운 로봇은 키트의 `net.sh`(서버 `192.168.2.252:11811`)를 씁니다. 4절의 `iponic_real`(`tools/net/net_ds.sh`)은 옛 서버 주소 `192.168.0.252`라서 이 로봇들이 보이지 않습니다.

```bash
source "$IPONIC_WS/install/setup.bash"
SUPER=1 source "$IPONIC_REPO/tools/real_pode/net.sh"
ip route get 192.168.2.252     # src가 192.168.2.로 시작해야(관제 PC 자신이면 local …) 로봇 망에 붙은 PC다
```

WSL이 NAT 방식(`wslinfo --networking-mode`가 `nat`)이면 로봇 토픽을 받지 못합니다. 디스커버리 서버와 로봇이 WSL 안 주소로 답을 보낼 수 없고, WSL 망(`192.168.0.0/20` 같은 것)이 로봇 망을 덮으면 패킷이 랜으로 나가지도 않습니다. 관제 PC에서 하십시오.

1. **PC에 빌드**: `cd "$IPONIC_WS" && colcon build --packages-up-to pode_vision && source install/setup.bash`
   - 기대: `Finished <<< pode_vision`. 새로 받은 폴더에서는 `--packages-select`로 하면 `podeamr`이 없어 실패합니다.
2. **검출이 오는지**: `ros2 topic hz /pode1/vision/detections`
   - 기대: 약 10 Hz. 안 오면 5.1절 명령으로 검출 노드를 먼저 띄웁니다(`VISION_LINK=1` 키트면 이미 떠 있음).
   - 10 Hz만으로는 정상인지 알 수 없습니다. 카메라나 라이다가 끊겨도 같은 주기로 나옵니다. `timeout 15 ros2 topic echo /pode1/vision/detections | grep -E "class_id: (camera_lost|scan_lost|person)"`으로 `camera_lost`와 `scan_lost`가 계속 나오지 않는지 함께 봅니다.
3. **TF가 오는지**: `ros2 run tf2_ros tf2_echo odom base_footprint --ros-args -r /tf:=/pode1/tf -r /tf_static:=/pode1/tf_static` 몇 줄 본 뒤 Ctrl+C, 같은 명령을 `map odom`으로 한 번 더.
   - 기대: 둘 다 `Translation: [...]`이 나옴. `map odom`이 안 나오면 위치 추정(AMCL)이 아직 안 된 것이고, 추적은 `"frame": "odom"`, `"valid": false`로 나옵니다.
4. **추적 노드 띄우기**(새 창): `ros2 run pode_vision track_node --ros-args -r __ns:=/pode1 -r /tf:=tf -r /tf_static:=tf_static`
   - 기대: 10 s 뒤 `tracks: frames=… no_tf=0 old=0 clock_off=… now=…`(`frames`는 검출이 있던 프레임 수라 앞에 아무것도 없으면 0일 수 있음). `no_tf`가 계속 0보다 크거나 `clock_off`가 0보다 크면(PC와 로봇 시계가 어긋났거나 프레임이 2 s 넘게 늦음: 이때 추적은 `valid: false`) 그 줄을 알려 주세요.
5. **보기**(새 창): `ros2 topic echo /pode1/vision/tracks --field data`
   - 기대: 초당 10줄, `"frame":"map","valid":true`. 앞 1 m · ±31° 안에 아무도 없으면 벽 · 진열대만 `unknown` 등으로 보일 수 있습니다.
6. **서 있는 사람**: 로봇 정면 0.6 ~ 0.8 m에 사람이 10 s 가만히 섭니다. 기록: `timeout 12 ros2 topic echo /pode1/vision/tracks --field data > ~/tracks_stand.txt`
   - 기대: `kind`가 `person`인 추적 하나가 10 s 내내 같은 `id`, `valid` `true`, `speed` 0.1 아래, `(x2, y2)`가 `(x, y)`에서 0.15 m 안.
7. **지나가는 사람**: 로봇 정면 약 0.7 m 앞을 사람이 왼쪽에서 오른쪽으로 천천히(약 0.4 m/s, 시야 폭 약 0.8 m를 2초쯤에) 걸어 지나갑니다. 기록: `timeout 15 ros2 topic echo /pode1/vision/tracks --field data > ~/tracks_walk.txt` 을 먼저 띄우고 걷습니다.
   - 기대: 지나는 동안 `person` 추적 하나가 같은 `id`, 보이기 시작하고 약 0.5 s 뒤 `valid` `true`, `speed` 0.25 ~ 0.6, 속도 방향이 걸은 방향(map 틀), `(x2, y2)`가 걸은 방향으로 약 0.8 m 앞. 검출 자리는 다리의 가장 가까운 점이라 몇 cm씩 흔들립니다.
   - 같은 걸음을 오른쪽에서 왼쪽으로 한 번 더 합니다(`~/tracks_walk2.txt`).
8. **멈추기**: 추적 노드 창과 보기 창에서 Ctrl+C. 검출 노드는 따로 띄웠으면 그 창도 Ctrl+C.
   - 알려 줄 것: 4번의 로그 줄, 6 · 7번 파일(또는 그 안의 `person` 줄 몇 개).

## 6. 로봇 쪽 송출 (핑키에서 사람이 실행)

```bash
# 핑키: ~/.iponic_env에 export ROBOT_NS=podeN 이 있고, IPONIC_REPO가 저장소를 가리킬 때
bash "$IPONIC_REPO/pode/pode_vision/scripts/camera_tx.sh" <PC_IP>          # 포트는 robots.yaml에서
bash "$IPONIC_REPO/pode/pode_vision/scripts/camera_tx.sh" <PC_IP> 4000     # 포트를 직접 줌
bash "$IPONIC_REPO/pode/pode_vision/scripts/camera_tx.sh" --print <PC_IP>  # 실행하지 않고 명령만 확인
```

- `<PC_IP>`는 `camera_rx`를 띄운 PC의 주소입니다. 핑키와 같은 공유기 쪽 주소(예: `ip route get <핑키 IP>`의 `src`)를 씁니다. 주소가 바뀌면 다시 실행합니다.
- 송출 값은 실물에서 확인한 그대로입니다. 640×480, 15 fps, 하드웨어 인코더 `v4l2h264enc` 1 Mbps(I 프레임 15), baseline 3.1, RTP pt 96.
- `v4l2h264enc`가 없으면 소프트웨어 인코더로 대신하지 않고 멈춥니다. 확인하는 법: `gst-inspect-1.0 v4l2h264enc`, `ls /dev/video1*`
- `libcamerasrc`가 기본 경로(`/usr/local/lib/aarch64-linux-gnu/gstreamer-1.0`)에 없으면 `GST_PLUGIN_PATH=<경로>`를 앞에 붙여 실행합니다.
- 포그라운드로 돌고, `Ctrl+C`로 끝납니다. 로봇에 넣고 켜는 일은 관제 · 주행 파트와 시간을 맞춰 사람이 합니다.

## 7. 확인 (비전 S1과 같은 확인)

1. **PC에서 그 포트를 받는 다른 프로그램이 없는지 봅니다.** 포트 하나에 받는 프로그램은 하나뿐입니다.
   ```bash
   ss -ulpn | grep -E ':400[0-2] '        # 비어 있어야 함
   ```
   - 예전 회피(4000) · 도킹 원본(4002)의 직접 받기와 `gst-launch udpsrc` 확인 창을 끕니다.
   - `camera_rx`는 `udpsrc reuse=false`라서, 이미 누가 받고 있으면 종료 코드 1과 이유를 내고 끝납니다.
2. PC에서 `ros2 launch pode_vision vision.launch.py robot:=pode1`을 띄우고, 핑키에서 `camera_tx.sh <PC_IP>`를 실행합니다. 로그에 `receiving on udp port 4000`이 나와야 합니다.
3. 영상 주기가 **10 Hz 이상**이어야 합니다(실물 pode3 측정 약 17 Hz).
   ```bash
   ros2 topic hz /pode1/camera/image_raw
   ```
   - `ros2 topic hz`가 아무것도 안 찍는 일이 있었습니다(2026-12-14). 그때는 `pode_dock`의 측정 도구로 잽니다.
     ```bash
     python3 "$IPONIC_REPO/pode/pode_dock/test/cam_timing_probe.py" --robot pode1 --duration 20   # fps · 간격
     ```
4. **`camera_info`:** `width` 640 · `height` 480, `k`가 그 로봇 npz의 `camera_matrix`와 같아야 합니다.
   ```bash
   ros2 topic echo /pode1/camera/camera_info --once
   python3 -c "import numpy as np; print(np.load('$IPONIC_REPO/pode/pode_vision/calib/pode1.npz')['camera_matrix'])"
   ```

## 8. 하지 말 것

- **영상 토픽을 다른 PC에서 구독하지 않습니다.** 다른 PC의 rviz로 영상을 열면 영상이 Wi-Fi로 다시 나갑니다. 영상은 받은 PC에서만 봅니다(rviz · `rqt_image_view`).
- pip판 OpenCV를 남겨 두지 않습니다(1절).
- 코드 · 설정에 개인 PC 경로(`/home/...`)를 쓰지 않습니다.
- 같은 포트를 같은 PC에서 두 프로그램이 받게 하지 않습니다(7절 1).

## 9. 시험

```bash
python3 -m pytest pode/pode_vision/test -q       # 가상환경 · GPU 없이 돈다(검출은 가짜 YOLO)
TEAM_REPO=<roscamp-repo-2 클론> python3 -m pytest pode/pode_vision/test/test_matches_avoid_node.py -q   # 팀 avoid_node와 같은 답인지
python3 -m pytest tools/vision_stand_in -q        # Gazebo 검출 대역(늦음 · 놓침 · 시야). feat/agent-recovery에만 있음
```
