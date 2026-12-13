# pode_vision — Pode 카메라 받는 노드

로봇(핑키) 카메라 영상을 PC에서 받아 그 로봇 이름 공간의 ROS 토픽으로 냅니다. 도킹(`pode_dock`) · 회피 노드는 이 토픽을 받습니다.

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
| `pode_vision/calib.py` | ROS 없는 계산: npz → CameraInfo 값, 로봇 표 읽기 · 검사, 받는 파이프라인 문자열 |
| `launch/vision.launch.py` | `robot:=podeN` 하나로 그 로봇의 `camera_rx`(+ 도킹, + 회피)를 띄움 |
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
- 회피(YOLO)를 띄울 PC만 따로 가상환경이 필요합니다. 비전 문제정의 4.5의 3 ~ 5를 따르며, 비전 S6에서 씁니다.

## 2. 빌드

```bash
cd "$IPONIC_WS" && source /opt/ros/jazzy/setup.bash
colcon build --packages-up-to pode_vision        # 도킹도 같이 쓰면: pode_vision pode_dock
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
python3 -m pytest pode/pode_vision/test -q       # 캘리브레이션 · 로봇 표 · 송출 스크립트(ROS 없이)
```
