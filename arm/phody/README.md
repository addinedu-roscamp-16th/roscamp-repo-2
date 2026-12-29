# Phody: 양팔 협동 피킹 로봇

<p align="center">
  <b>JetCobot 두 대가 카메라로 상품을 찾아 동시에 집고, 바구니에 담습니다</b><br>
  <sub>팀 프로젝트 <a href="../../README.md">IFP</a>의 상품 담기 담당 &nbsp;|&nbsp; 작업대 <code>WORK</code> · <code>arm_left</code> · <code>arm_right</code></sub>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/ROS_2_Jazzy-22314E?logo=ros&logoColor=white" alt="ROS 2 Jazzy">
  <img src="https://img.shields.io/badge/MoveIt_2-2F6DB5" alt="MoveIt 2">
  <img src="https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white" alt="Python">
  <img src="https://img.shields.io/badge/PyTorch-EE4C2C?logo=pytorch&logoColor=white" alt="PyTorch">
  <img src="https://img.shields.io/badge/YOLO26s_Seg-111F68" alt="YOLO26s Seg">
  <img src="https://img.shields.io/badge/LightGlue-6A5ACD" alt="LightGlue">
  <img src="https://img.shields.io/badge/OpenCV-5C3EE8?logo=opencv&logoColor=white" alt="OpenCV">
  <img src="https://img.shields.io/badge/Raspberry_Pi-A22846?logo=raspberrypi&logoColor=white" alt="Raspberry Pi">
</p>

<p align="center">
  <img src="../../docs/images/readme/phody.gif" width="640" alt="Phody 양팔 협동 동작">
</p>
<p align="center"><sub>🎬 실물 양팔 협동 동작 (4배속)</sub></p>

---

## 📑 Overview

- 🚀 [Introduction](#-introduction)
- 🔑 [Key Features](#-key-features)
- 📐 [System Architecture](#-system-architecture)
- 🛠 [Pipeline](#-pipeline)<br>
  &nbsp;&nbsp;&nbsp;◦ [1. 인식](#1-인식)<br>
  &nbsp;&nbsp;&nbsp;◦ [2. 카메라 자세 보정](#2-카메라-자세-보정)<br>
  &nbsp;&nbsp;&nbsp;◦ [3. 계획과 안전 검사](#3-계획과-안전-검사)<br>
  &nbsp;&nbsp;&nbsp;◦ [4. 양팔 협동](#4-양팔-협동)<br>
  &nbsp;&nbsp;&nbsp;◦ [5. 관제 연동과 복구](#5-관제-연동과-복구)
- 📊 [Results](#-results)
- 🔧 [Getting Started](#-getting-started)
- 📕 [Documents](#-documents)

---

## 🚀 Introduction

<p align="center">
  <img src="../../docs/images/readme/robot_phody.jpg" width="300" alt="Phody 로봇">
</p>

**Phody**는 JetCobot(myCobot 280) 두 대로 이루어진 양팔 로봇입니다.
팀 관제(fleet)의 담기 명령을 받으면 작업대의 상품을 찾아 집고, 운반 로봇 Pode 위의 바구니에 담은 뒤 결과를 알려 줍니다.

- **상품**: 초코바, 멘토스, M&M's
- **구성**: PC 1대 + 라즈베리파이 2대 (팔마다 1대)

---

## 🔑 Key Features

- **세 구역 자동 스캔**<br>
  &nbsp;&nbsp;&nbsp;◦ 다음 구역으로 움직이는 동안 앞 구역 사진을 인식
- **두 팔 동시 집기**<br>
  &nbsp;&nbsp;&nbsp;◦ 첫 두 상품은 두 팔이 동시에 집고, 바구니에 담을 때만 한 팔씩
- **충돌을 막는 실행 게이트**<br>
  &nbsp;&nbsp;&nbsp;◦ 경로를 상대 팔 위치와 함께 검사한 뒤 실물에 전달
- **멈춰도 이어서 하는 자동 복구**<br>
  &nbsp;&nbsp;&nbsp;◦ 안전을 확인하고 최대 2회 스스로 재개, 안 되면 관제에 알림

---

## 📐 System Architecture

```mermaid
flowchart LR
  F["🧭 팀 관제<br/>fleet"]
  subgraph PC["🖥 PC"]
    A["jetcobot_dual_app<br/>인식 · 팔 배정 · 순서"]
    M["MoveIt 2<br/>경로 계획"]
    G["execution_gate<br/>안전 검사"]
  end
  subgraph PI["🍓 Raspberry Pi × 2"]
    B["jetcobot_dual_bridge<br/>SDK 명령 변환"]
  end
  R["🦾 JetCobot × 2"]
  F <-->|"fill_basket · 상태"| A
  A <--> M
  A -->|"관절 목표"| G
  G --> B
  B <--> R
  B -->|"관절 상태"| G
  B -.->|"카메라 영상"| A
```

| 패키지 | 실행 위치 | 내용 |
| --- | --- | --- |
| [`jetcobot_dual_app`](jetcobot_dual_app/README.md) | PC | 픽 UI와 인식, 팔별 상태 머신, 접근 · 미세조정 · 잡기 · 담기, 팀 관제 연결 |
| [`jetcobot_dual_control`](jetcobot_dual_control) | PC | 12관절 모델, `state_aggregator`, MoveIt `move_group`, 안전 게이트 `execution_gate`, RViz |
| [`jetcobot_dual_bridge`](jetcobot_dual_bridge/README.md) | **Pi 2대** | pymycobot SDK 브리지. 관절 상태 발행, 경로 · 끝점 · 그리퍼 액션, 카메라 송신 |

---

## 🛠 Pipeline

```mermaid
flowchart LR
  S["📷 세 구역 스캔"] --> D["🔍 인식 · 좌우 매칭"] --> P["🧮 팔 배정 · 계획"] --> K["🎯 접근 · 미세조정"] --> H["🤏 집기"] --> C["🧺 바구니에 담기"]
```

### 1. 인식

<p align="center">
  <img src="../../docs/images/readme/scan.gif" width="720" alt="세 구역 스캔과 좌우 매칭">
</p>

- **검출**: YOLO26s-seg로 상품 종류와 윤곽을 찾음
- **좌우 매칭**: SuperPoint + LightGlue로 두 카메라의 같은 점을 이어 같은 상품인지, 높이가 맞는지 확인
- **위치와 방향**: 윤곽을 상품 윗면 높이에 투영해 실제 좌표로 계산

### 2. 카메라 자세 보정

<p align="center">
  <img src="../../docs/images/readme/phody_calib.jpg" width="600" alt="카메라 자세 보정 전후">
</p>
<p align="center"><sub>보정 전(왼쪽, 23 px 벗어남)과 후(오른쪽, 3 px 벗어남)</sub></p>

- 팔이 제자리로 돌아올 때마다 카메라 자세가 1~2° 달라져, 촬영마다 다시 계산
- 작업판의 ArUco 마커를 쓰고, 마커를 쓸 수 없으면 배경 특징점으로 보정

### 3. 계획과 안전 검사

- **계획**: 실물은 계획한 길과 조금 다르게 움직이므로 15 mm 여유를 두고 계획
- **검사**: 실행 게이트가 상대 팔과의 충돌을 확인한 뒤 Pi로 전달 (게이트를 거치지 않는 예외는 [INTERFACES.md](INTERFACES.md) 5절)
- **미세조정**: 상품 위에서 손목 카메라로 다시 보고 위치를 맞춘 뒤 하강

### 4. 양팔 협동

한 팔의 작업은 세 구간으로 나뉩니다. 자세한 규칙은 [구간 정의](docs/구간_정의.md)에 있습니다.

| 구간 | 동작 | 두 팔이 함께할 때 |
|:---:|:---|:---|
| **A** | 집으러 가서 집고 돌아오기 | 첫 두 상품은 **동시에** |
| **B** | 바구니 앞으로 들어가기 · 돌아오기 | 앞 팔이 나오면서 다음 팔이 들어감 |
| **C** | 바구니에 담기 | **한 팔씩** |

### 5. 관제 연동과 복구

- **담기 명령**: `/workcell/fill_basket` 액션으로 받고, 종류별로 담은 수와 못 담은 수를 돌려줌
- **비상정지**: `/safety/estop`을 받으면 두 팔을 멈추고 쥔 상품은 놓지 않음
- **복구**: 스스로 최대 2회 이어서 하고, 안 되면 `PAUSED`로 관리자의 [복구]를 기다림

---

## 📊 Results

<div align="center">

| 항목 | 개선 전 | 개선 후 |
|:---|:---:|:---:|
| 상품 2개 작업 시간 (평균) | 159초 | **78.5초** |
| 상품 2개 작업 시간 (최단) | - | **70.1초** |
| 카메라 에피폴라 오차 (101회 중간값) | 10.7 px | **0.5 px** |

</div>

<p align="center"><sub>78.5초는 12월 23일 실물에서 성공한 10건의 평균입니다. 날마다 차이가 있어 12월 24일 상품 2개 주문은 이보다 느렸습니다.</sub></p>

---

## 🔧 Getting Started

### YOLO 모델 받기

`dev`에는 모델 파일(`*.pt`)을 넣지 않습니다. 저장소 폴더에서 `phody-fleet` 브랜치의 v9 모델을 가져오면 앱이 자동으로 찾아 씁니다.

```bash
git fetch origin phody-fleet
git archive FETCH_HEAD models/bar_mentos_yolo26s_seg_v9 | tar x -C arm/phody
```

받은 `arm/phody/models/`는 `dev`에 커밋하지 않습니다.

### 한눈에 보는 실행 순서

| 순서 | 어디서 | 명령 |
|:---:|:---|:---|
| 1 | 각 Pi | `ros2 launch jetcobot_dual_bridge camera.launch.py side:=<left\|right> host:=<PC IP>` |
| 2 | 각 Pi | `ros2 launch jetcobot_dual_bridge bridge.launch.py side:=<left\|right>` |
| 3 | PC | `ros2 launch jetcobot_dual_control system.launch.py tin_case_enabled:=false` |
| 4 | PC | `ros2 launch jetcobot_dual_app pick.launch.py first_arm:=left concurrent_pick_place:=true fine_moveit_planning:=false` |

팀 관제와 연결할 때는 4번 끝에 `fleet:=true`를 붙입니다. 자세한 내용은 [앱 README](jetcobot_dual_app/README.md)에 있습니다.

<details>
<summary><b>📦 의존성</b></summary>

- PC
  - ROS 2 Jazzy, MoveIt 2
  - 같은 워크스페이스의 `jetcobot_gazebo`(로봇 모델, 이 저장소에는 없음). `jetcobot_dual_control`이 이 패키지의 URDF로 12관절 모델을 만든다.
  - 인식용 가상환경 `~/camera_code/.venv`: torch, ultralytics(YOLO), LightGlue(SuperPoint 포함), OpenCV, GStreamer(`gi`). 예전 인식(`--seg sam`)을 쓸 때만 SAM2
  - YOLO-seg 가중치: `models/bar_mentos_yolo26s_seg_v9/best.pt`. `dev`에는 없으므로 위 "YOLO 모델 받기"대로 받는다
  - SAM2 가중치(`--seg sam`일 때만) `~/sam2_src/checkpoints/sam2.1_hiera_small.pt`
  - 팀 관제 연결(`fleet:=true`)을 쓸 때: 팀 `fleet_interfaces`(Phody 복사본 `~/phody_fleet_ws`)를 따로 빌드
- Pi
  - ROS 2 Jazzy
  - `~/venv/mycobot`: pymycobot과 rclpy를 둘 다 쓸 수 있는 파이썬
  - `sdk_patch/`의 timed-angles 패치 적용
  - 카메라 송신: GStreamer(`gst-launch-1.0`, x264enc), 카메라 장치 `/dev/jetcocam0`
- 네트워크
  - 세 대(PC, Pi 2대) 모두 같은 통신 설정: `source ~/iponic_net/phody_net.sh dev`(개발: 도메인 83, 서버 없음) 또는 `real`(팀 실물 망: 도메인 6 + 디스커버리 서버, 팀 `tools/net/net_ds.sh` 그대로). `~/iponic_net/`은 PC와 두 Pi에 같은 내용으로 둔다(이 저장소에는 없음)
  - Pi WiFi 절전 끄기(`sudo iw dev wlan0 set power_save off`, 켜져 있으면 관절 상태가 1.5초 넘게 끊김, 11-27 확인)

</details>

<details>
<summary><b>🔨 빌드 (PC · Pi)</b></summary>

### PC
```bash
cd <워크스페이스>   # src/ 아래에 이 저장소와 jetcobot_gazebo가 있어야 함
colcon build --symlink-install --packages-select jetcobot_dual_bridge jetcobot_dual_control jetcobot_dual_app
source install/setup.bash
```
PC 게이트는 Pi와 같은 경로 축약 코드를 쓴다. 그래서 PC에서도 `jetcobot_dual_bridge`를 빌드한다.

### Pi (각 Pi에서)
```bash
mkdir -p ~/jetcobot_ws/src
# PC에서 패키지를 보낸 뒤 (PC 터미널):
#   scp -r <저장소>/arm/phody/jetcobot_dual_bridge jetcobot@<Pi IP>:~/jetcobot_ws/src/
source /opt/ros/jazzy/setup.bash
cd ~/jetcobot_ws && colcon build --packages-select jetcobot_dual_bridge
echo 'source ~/jetcobot_ws/install/setup.bash' >> ~/.bashrc
```

</details>

<details>
<summary><b>▶️ 실행 순서와 주의사항 자세히</b></summary>

모든 터미널(PC, 두 Pi)에서 먼저 `source ~/iponic_net/phody_net.sh dev`를 한다(팀 실물 망이면 `real`). 예전처럼 `export ROS_DOMAIN_ID=83`만 해도 개발 모드와 같다.

0. **Pi 카메라 송신**(각 Pi, 터미널 하나씩 따로)
   ```bash
   ros2 launch jetcobot_dual_bridge camera.launch.py side:=left  host:=192.168.0.15   # 왼팔 Pi → UDP 5000
   ros2 launch jetcobot_dual_bridge camera.launch.py side:=right host:=192.168.0.15   # 오른팔 Pi → UDP 5001
   ```
   - **`host:=`는 픽 UI를 실행하는 PC의 IP로 바꿔야 한다.** 위의 `192.168.0.15`는 현재 PC 값이다. PC에서 `hostname -I`로 확인한다. 빈 값이면 launch가 오류를 내고 멈춘다.
   - 포트는 `side`로 정해진다(왼쪽 5000, 오른쪽 5001). PC UI의 `--left-port`, `--right-port`와 같아야 하며, 바꾸려면 `port:=`를 쓴다.
   - 그 밖의 인자: `device:=/dev/jetcocam0`, `width:=640 height:=480 fps:=30 bitrate:=1500`
   - 직접 실행할 때와 같은 파이프라인이다.
     ```bash
     gst-launch-1.0 -v v4l2src device=/dev/jetcocam0 ! video/x-raw,format=YUY2,width=640,height=480,framerate=30/1 ! videoconvert ! x264enc tune=zerolatency speed-preset=ultrafast bitrate=1500 key-int-max=30 ! rtph264pay config-interval=1 pt=96 mtu=1200 ! udpsink host=<PC IP> port=<5000|5001> sync=false
     ```
1. **Pi 브리지**(각 Pi)
   ```bash
   ros2 launch jetcobot_dual_bridge bridge.launch.py side:=left    # 왼팔 Pi
   ros2 launch jetcobot_dual_bridge bridge.launch.py side:=right   # 오른팔 Pi
   ```
   - 파라미터는 `config/bridge.yaml`에 있다(11-19 최종 명령과 같은 값).
   - 지금 실물에서는 Pi의 `~/jetcobot_dual_bridge/`에서 직접 띄운다:
     ```bash
     source ~/iponic_net/phody_net.sh dev && ~/venv/mycobot/bin/python ~/jetcobot_dual_bridge/sdk_drag_hybrid_bridge.py left    # 왼팔 Pi
     source ~/iponic_net/phody_net.sh dev && ~/venv/mycobot/bin/python ~/jetcobot_dual_bridge/sdk_drag_hybrid_bridge.py right   # 오른팔 Pi
     ```
   - 다른 파일을 쓰려면 `params_file:=/경로.yaml`, 다른 파이썬을 쓰려면 `python:=/경로/python`.
2. **PC 제어**(MoveIt, 게이트, RViz)
   ```bash
   ros2 launch jetcobot_dual_control system.launch.py tin_case_enabled:=false
   ```
   - 11-19 표준 인자가 기본값으로 들어 있다. 개별 인자는 `rviz:=false`처럼 바꿀 수 있다.
   - 정상 기동 문구: `both SDK connections enabled; coordinated controller enabled`
   - **Ctrl+C로 끈다. Ctrl+Z 금지**(멈춘 프로세스가 남아 다음 실행이 막힌다).
3. **픽 UI**
   ```bash
   ros2 launch jetcobot_dual_app pick.launch.py first_arm:=left concurrent_pick_place:=true fine_moveit_planning:=false
   ```
   - **2026-12-07부터 `pick.launch.py` · `pick_mult.launch.py` · `pick_dual_a.launch.py`는 모두 같은 앱(`sam_multi_dual_a`, 두 팔 동시 A)을 띄운다.** 개발 · 관제 시험 모두 이것을 쓴다. 예전 앱은 `script:=multi_pick/sam_multi_lane`처럼 고른다.
   - PC 제어의 `lane_path_goals` 기본값이 12-07부터 `true`다(동시 A에 필요). 예전 `sam_multi_scan` / `sam_multi_real`을 쓸 때만 `lane_path_goals:=false`.
   - 팀 관제와 연결하려면 끝에 `fleet:=true`를 붙이고, 그 전에 `source ~/phody_fleet_ws/install/setup.bash`를 한다. 관제 없이 시험할 때는 가짜 관제 `fake_fleet.py`를 띄운다([jetcobot_dual_app/README.md](jetcobot_dual_app/README.md)).
   - 수동: 캡처 → `M` YOLO 인식 · 매칭 → 첫 접근 계획 확인 → `E` 실행. 멈춤 `P`, 이어서 하기 `U`, 멈춘 뒤 see_center 복귀 `C`, 처음 화면 `R`.
   - 추가 인자는 `args:='--stereo-fixed-see-center --no-self-correct'`처럼 문자열 하나로 넘긴다.
   - 다른 도구 실행 예:
     ```bash
     ros2 launch jetcobot_dual_app pick.launch.py script:=moveit_pick/compare_board_captures python:=python3 args:='-n 4'
     ```
   - 캡처와 로그는 `jetcobot_dual_app/scripts/sam_yaw_output/`에 쌓인다(git 제외).

게이트 잠금(fault latch) 해제:
```bash
ros2 service call /jetcobot_dual/reset_execution_fault std_srvs/srv/SetBool '{data: true}'
```

</details>

---

## 📕 Documents

- [INTERFACES.md](INTERFACES.md): 토픽, 액션, 서비스, 파일 인터페이스 (팀 관제는 6절)
- [구간 정의](docs/구간_정의.md): A · B · C 구간과 동시 진행 규칙
- [브리지 구조 해설](docs/bridge_study.md)
- [작업 기록](docs/worklog): 날짜별 작업 정리와 할 일. 마지막 기록은 [2026-12-24](docs/worklog/2026-12-24_할일.md)
- [이전 기록](docs/history): 이전 PC 패키지 README와 검증 기록

<details>
<summary><b>기존 경로에서 옮겨 온 것 (2026-11-20)</b></summary>

이 폴더는 아래 원본을 **복사**해 정리한 것이다. 원본은 그대로 두었다. 검증을 마치면 원본 실행을 이 저장소 실행으로 바꾼다.

| 원본 | 여기 |
| --- | --- |
| `~/pinky_ws/src/jetcobot_dual_real/robot_bridge/`, `sdk_patch/` | `jetcobot_dual_bridge/scripts/`, `sdk_patch/` |
| `~/pinky_ws/src/jetcobot_dual_real/` (패키지) | `jetcobot_dual_control/` (패키지·모듈 이름 변경) |
| `~/camera_code/state_pick/` + `left_detail.py`, `left_mentos_detail.py` | `jetcobot_dual_app/scripts/` |
| Pi `~/jetcobot_dual_bridge/*.py` 직접 실행 | `ros2 launch jetcobot_dual_bridge bridge.launch.py` |

주의할 점:

- **원본 `jetcobot_dual_real`과 이 패키지는 이름이 달라서 같은 워크스페이스에서 함께 빌드된다.** 그래도 **둘을 동시에 실행하면 안 된다.** ROS 노드와 토픽 이름(`/jetcobot_dual/...`)이 같다.
- 앱의 경로 고정(하드코딩)은 패키지 경로 조회로 바꿨다. 패키지가 빌드되어 있지 않으면 이 저장소의 원본 소스 경로를 대신 쓴다.
- `jetcobot_dual_app/test`는 상태 머신 변경(11-20) 이전 흐름을 가정한 테스트가 있어 갱신이 필요하다.

</details>
