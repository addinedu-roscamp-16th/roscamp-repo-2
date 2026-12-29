# IFP: Intelligent Flying Pod

<p align="center">
  <b>주문하면 로봇이 담고, 나르고, 내어 주는 체험형 팝업스토어 자동화 시스템</b><br>
  <sub>Team 2 · Iphonic &nbsp;|&nbsp; 이동 로봇 3대 + 로봇팔 3대 + 통합 관제</sub>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/ROS_2_Jazzy-22314E?style=for-the-badge&logo=ros&logoColor=white" alt="ROS 2 Jazzy">
  <img src="https://img.shields.io/badge/Ubuntu_24.04-E95420?style=for-the-badge&logo=ubuntu&logoColor=white" alt="Ubuntu 24.04">
  <img src="https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python">
  <img src="https://img.shields.io/badge/PyTorch-EE4C2C?style=for-the-badge&logo=pytorch&logoColor=white" alt="PyTorch">
  <img src="https://img.shields.io/badge/OpenCV-5C3EE8?style=for-the-badge&logo=opencv&logoColor=white" alt="OpenCV">
  <img src="https://img.shields.io/badge/YOLO_Seg-111F68?style=for-the-badge" alt="YOLO Seg">
  <br>
  <img src="https://img.shields.io/badge/Nav2-0A7BBB?style=for-the-badge" alt="Nav2">
  <img src="https://img.shields.io/badge/MoveIt_2-2F6DB5?style=for-the-badge" alt="MoveIt 2">
  <img src="https://img.shields.io/badge/Isaac_Sim-76B900?style=for-the-badge&logo=nvidia&logoColor=white" alt="Isaac Sim">
  <img src="https://img.shields.io/badge/Raspberry_Pi-A22846?style=for-the-badge&logo=raspberrypi&logoColor=white" alt="Raspberry Pi">
  <img src="https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/PostgreSQL-4169E1?style=for-the-badge&logo=postgresql&logoColor=white" alt="PostgreSQL">
  <img src="https://img.shields.io/badge/Docker-2496ED?style=for-the-badge&logo=docker&logoColor=white" alt="Docker">
</p>

<p align="center">
  <img src="docs/images/readme/demo.gif" width="800" alt="IFP 통합 데모: 주문 접수부터 담기, 운반, 출고, 복귀까지">
</p>
<p align="center"><sub>🎬 실물 로봇 6대 통합 데모. 웹에서 주문 2건을 넣으면 담기 → 운반 → 출고 → 복귀까지 이어집니다. (배속 편집)</sub></p>

---

## 📑 Overview

- 🚀 [Introduction](#-introduction)
- 🔑 [Key Features](#-key-features)
- 🤖 [Robots](#-robots)
- 📐 [System Architecture](#-system-architecture)
- 🛠 [Pipeline](#-pipeline)<br>
  &nbsp;&nbsp;&nbsp;◦ [1. 통합 관제 · 주문 서비스](#1-통합-관제--주문-서비스)<br>
  &nbsp;&nbsp;&nbsp;◦ [2. Phody: 양팔 협동 담기](#2-phody-양팔-협동-담기)<br>
  &nbsp;&nbsp;&nbsp;◦ [3. Pode: 주행 관제](#3-pode-주행-관제)<br>
  &nbsp;&nbsp;&nbsp;◦ [4. Pode: 정밀 도킹과 회피](#4-pode-정밀-도킹과-회피)<br>
  &nbsp;&nbsp;&nbsp;◦ [5. Phony: 바구니 입출고](#5-phony-바구니-입출고)<br>
  &nbsp;&nbsp;&nbsp;◦ [6. 강화학습: 누운 상자 세우기](#6-강화학습-누운-상자-세우기)
- 📊 [Results](#-results)
- 🔧 [Getting Started](#-getting-started)
- 📡 [Interfaces](#-interfaces)
- 👥 [Team](#-team)
- 📕 [Documents & References](#-documents--references)

---

## 🚀 Introduction

<p align="center">
  <img src="docs/images/readme/map.jpg" width="380" alt="IFP 팝업스토어 모형 전경">
</p>

**IFP**는 상품이 준비되는 과정 자체를 고객이 볼 수 있게 만든 로봇 팝업스토어입니다.
고객이 웹에서 상품을 고르면 관제가 주문을 로봇 작업으로 나누고, 로봇 6대가 차례를 이어받아 상품을 내어 줍니다.

```mermaid
flowchart LR
  A["🛒 주문<br/>웹 화면"] --> B["🧭 배차<br/>중앙 관제"] --> C["🦾 담기<br/>Phody"] --> D["🚗 운반<br/>Pode"] --> E["📦 출고<br/>Phony"] --> F["🔋 복귀<br/>Pode"]
```

---

## 🔑 Key Features

- **주문부터 출고까지 하나로 연결**<br>
  &nbsp;&nbsp;&nbsp;◦ 웹 주문, 재고, 배차, 로봇 상태, 장애 조치를 한 관제에서 처리
- **양팔 협동 피킹**<br>
  &nbsp;&nbsp;&nbsp;◦ 집기는 두 팔이 동시에, 바구니에 담을 때만 한 팔씩<br>
  &nbsp;&nbsp;&nbsp;◦ 멈추면 안전을 확인한 뒤 최대 2회 자동 재개
- **멈추지 않는 다중 로봇 주행**<br>
  &nbsp;&nbsp;&nbsp;◦ 도착 전에 다음 구역을 예약해 경로를 이어 붙임
- **좁은 통로 회피와 정밀 도킹**<br>
  &nbsp;&nbsp;&nbsp;◦ LiDAR 기반 자체 로컬 플래너로 약 19 cm 틈 통과<br>
  &nbsp;&nbsp;&nbsp;◦ ArUco 마커로 작업대와 출고대에 도킹
- **Sim-to-Real 강화학습**<br>
  &nbsp;&nbsp;&nbsp;◦ 시뮬레이션에서 학습한 정책으로 누운 상자를 밀어 세움

---

## 🤖 Robots

<table align="center">
  <tr>
    <th align="center">Phody</th>
    <th align="center">Pode</th>
    <th align="center">Phony</th>
  </tr>
  <tr>
    <td align="center"><img src="docs/images/readme/robot_phody.jpg" height="190" alt="Phody"></td>
    <td align="center"><img src="docs/images/readme/robot_pode.jpg" width="340" alt="Pode"></td>
    <td align="center"><img src="docs/images/readme/robot_phony.jpg" height="190" alt="Phony"></td>
  </tr>
  <tr>
    <td align="center"><b>JetCobot × 2</b><br>양팔 협동 집기 · 담기</td>
    <td align="center"><b>Pinky AMR × 3</b><br>운반 2대 · 청소 1대</td>
    <td align="center"><b>JetCobot × 1</b><br>바구니 출고 · 빈 바구니 입고</td>
  </tr>
</table>

---

## 📐 System Architecture

```mermaid
flowchart TB
  subgraph WEB["🖥 웹"]
    U["고객 주문 화면"]
    M["관리자 관제 화면"]
  end
  subgraph PC["🧠 관제 PC"]
    SB["service_bridge<br/>주문 · 재고 · DB"]
    CE["central<br/>주문 처리"]
    FM["fleet_manager<br/>배차 · 구역 예약"]
  end
  subgraph RB["🤖 로봇 (ROS 2)"]
    PD["Phody<br/>양팔 담기"]
    PO["Pode ×3<br/>운반 · 도킹 · 청소"]
    PN["Phony<br/>바구니 교환"]
  end
  U & M <-->|"HTTP · WebSocket"| SB
  SB <--> CE
  CE <--> FM
  FM ==>|"fill_basket"| PD
  FM ==>|"move_to · dock"| PO
  FM ==>|"swap_basket"| PN
```

<details>
<summary><b>📂 폴더 구조</b></summary>

```text
interfaces/fleet_interfaces/  msg·srv·action, contract.yaml(인터페이스 원본)
config/                       로봇 목록(robots.yaml)
pc/                           관제 PC: central, fleet_core, fleet_manager, service_bridge(주문 웹 + 서비스 브리지)
pode/                         Pode Pi: pode_fsm, pode_dock, pode_nav_config, pode_avoidance, pode_scan_filter, pode_peer_obstacles, podeamr
arm/                          팔 PC: arm_control, arm_vision (아직 README와 빈 패키지만)
sim/                          시험: fake_robots(가짜 로봇 · 가짜 central)
bringup/iponic_bringup/       장치별 launch
tools/, scripts/              시험 · 실행 도구(망 설정 tools/net 포함), 계약 검사
tests/                        여러 패키지에 걸친 시험
docs/                         설계 · 빌드 · 실행 규칙
design/, reports/             화면 · 다이어그램 · 스토리보드, 스프린트 보고서
```

</details>

<details>
<summary><b>🔌 노드 연결도 자세히 보기</b></summary>

```mermaid
flowchart TB
  web["화면 (브라우저)"]
  subgraph pcbox["관제 PC (유선)"]
    sb["service_bridge<br/>주문 웹 + 브리지 + DB"]
    central["central"]
    fm["fleet_manager<br/>orders + traffic"]
  end
  subgraph pode["Pode Pi ×3 (Wi-Fi, /pode1~3)"]
    fsm["pode_fsm"]
    nav["Nav2 + AMCL"]
    bring["pinky_bringup"]
  end
  subgraph armw["팔 PC: 작업대 (유선)"]
    wc["workcell / arm_planner"]
    ac["arm_control ×2"]
    av["arm_vision ×2"]
  end
  subgraph armo["팔 PC: 출고 (유선)"]
    a3["arm_control (arm_ship)"]
  end
  web -. "HTTP · WS" .- sb
  sb -. "srv /central/submit_trip" .-> central
  sb -- "/system/mode" --> central
  sb -- "/system/mode" --> fm
  central -- "/central/state" --> sb
  central -. "srv /bridge/list_board_trips" .-> sb
  central -- "/central/orders" --> fm
  fm -. "srv /central/report_order" .-> central
  fm -. "srv /bridge/hello, report_trip, report_command" .-> sb
  sb -. "srv /fleet/confirm_clear 등 관리 명령" .-> fm
  fm -- "/fleet/robots" --> sb
  fm == "/podeN/move_to, dock, retreat" ==> fsm
  fm -- "/fleet/heartbeat" --> fsm
  fsm -- "/podeN/state" --> fm
  fsm == "navigate_to_pose, follow_path" ==> nav
  nav -- "/cmd_vel" --> bring
  bring -- "/scan, /odom" --> nav
  fm == "/workcell/fill_basket" ==> wc
  fm == "/arm_ship/swap_basket" ==> a3
  wc == "follow_joint_trajectory" ==> ac
  ac -- "/arm_left/state, /arm_right/state" --> fm
  a3 -- "/arm_ship/state" --> fm
```

실선은 토픽, 점선은 서비스(화면과 service_bridge 사이는 ROS 밖의 HTTP · WS), 굵은 선은 액션. 주요 흐름만 그렸습니다. 전체는 아래 표와 인터페이스 명세를 봅니다.

</details>

---

## 🛠 Pipeline

### 1. 통합 관제 · 주문 서비스

<p align="center">
  <img src="docs/images/readme/ui_order.jpg" width="42%" alt="고객 주문 화면">
  <img src="docs/images/readme/ui_admin.jpg" width="54%" alt="관리자 관제 화면">
</p>

- **고객 화면**: 상품 선택(한 주문 최대 8개), 접수부터 출고 완료까지 진행 확인
- **관리자 화면**: 로봇 6대의 상태와 위치, 이상 알림, 비상정지
- **시험 모드**: 실제 주문 · 재고와 분리된 환경에서 고장을 넣어 보고 복구 절차를 연습

### 2. Phody: 양팔 협동 담기

<p align="center">
  <img src="docs/images/readme/phody.gif" width="600" alt="Phody 양팔 협동 동작">
</p>

- **인식**: YOLO로 상품 윤곽을 찾고, 두 카메라의 같은 점을 LightGlue로 이어 위치와 방향을 계산
- **보정**: 팔이 복귀할 때마다 1~2° 달라지는 카메라 자세를 촬영마다 다시 계산
- **제어**: MoveIt 2로 15 mm 여유를 두고 계획하고, 안전 조건을 검사한 뒤 실행

<p align="center">
  <img src="docs/images/readme/scan.gif" width="720" alt="세 구역 스캔과 좌우 매칭">
</p>
<p align="center"><sub>세 구역 스캔과 좌우 카메라 매칭</sub></p>

<p align="center">
  <img src="docs/images/readme/phody_calib.jpg" width="560" alt="카메라 자세 보정 전후">
</p>
<p align="center"><sub>카메라 자세 보정 전(왼쪽, 23 px 벗어남)과 후(오른쪽, 3 px 벗어남)</sub></p>

### 3. Pode: 주행 관제

```mermaid
flowchart LR
  O["① order 전송<br/>주행 허용 + 예정 구간"] --> R["② 다음 구역 예약<br/>도착 2초 이하로 남으면"] --> P["③ update 전송<br/>경로 이어 붙이기"] --> V["④ 로봇 검증<br/>이음 지점 · 번호"]
  V -.->|"다음 구간"| R
```

- **경로 연장**: VDA 5050의 경로 전송 개념을 참고해 ROS 2 액션으로 자체 구현 (규격 호환 구현은 아님)
- **도착 시간 추정**: 로봇이 보낸 실제 경로 길이로 계산해 구역 예약과 청소 순서에 사용
- **교착 처리**: 기다림이 고리를 이루면 물러날 로봇을 골라 풀어 줌

### 4. Pode: 정밀 도킹과 회피

<table align="center">
  <tr>
    <td align="center"><img src="docs/images/readme/docking.gif" width="380" alt="ArUco 정밀 도킹"><br><sub><b>ArUco 정밀 도킹</b></sub></td>
    <td align="center"><img src="docs/images/readme/avoid.gif" width="380" alt="좁은 통로 회피"><br><sub><b>LiDAR 좁은 통로 회피</b></sub></td>
  </tr>
</table>

- **정밀 회피**: 차체 모서리까지 포함한 영역으로 충돌을 검사하고, 다음 이동까지 내다보며 경로 선택
- **동적 객체 회피**: 카메라 방향과 LiDAR 거리를 합쳐 추적하고, 2초 뒤까지의 위치를 예측해 회피
- **제어권 전환**: Nav2, 회피, 도킹 가운데 한 노드의 속도 명령만 로봇에 전달

<p align="center">
  <img src="docs/images/readme/switching.gif" width="720" alt="Nav2, 회피, 도킹 제어권 전환 통합 주행">
</p>
<p align="center"><sub>장애물 회피 → 작업대 도킹 → 적재 → 사람 앞 정지 → 출고 라인 도킹</sub></p>

<p align="center">
  <img src="docs/images/readme/avoid_person.gif" width="420" alt="동적 객체 회피">
</p>
<p align="center"><sub>앞을 가로지르는 인형을 예측해 회피</sub></p>

### 5. Phony: 바구니 입출고

<p align="center">
  <img src="docs/images/readme/phony.gif" width="600" alt="Phony 바구니 입출고">
</p>

- **인식**: 윤곽을 검출해 맨 위 빈 바구니의 위치와 층수를 판별하고, 9프레임 연속 같을 때만 확정
- **교환**: 찬 바구니를 내리고 빈 바구니를 올리는 동작을 ROS 2 액션 하나로 연속 실행

### 6. 강화학습: 누운 상자 세우기

<p align="center">
  <img src="docs/images/readme/rl_stand.gif" width="600" alt="강화학습으로 누운 상자 세우기">
</p>

- **학습**: 실물에 맞춘 Isaac Sim 환경에서 PPO로 학습하고, 난도를 단계별로 높임
- **실행**: 카메라로 상자 자세를 추정해 밀어 세운 뒤, 집어서 Pode 위 바구니에 담음

---

## 📊 Results

<table align="center">
  <tr>
    <td align="center"><img src="docs/images/readme/narrow_nav2.gif" width="360" alt="Nav2 단독 주행"><br><sub>Nav2 단독: 경로를 찾지 못함</sub></td>
    <td align="center"><img src="docs/images/readme/narrow_ours.gif" width="360" alt="자체 로컬 플래너"><br><sub><b>자체 로컬 플래너: 약 19 cm 틈 통과</b></sub></td>
  </tr>
</table>

<div align="center">

| 분야 | 항목 | 개선 전 | 개선 후 |
|:---:|:---|:---:|:---:|
| **Phody** | 상품 2개 작업 시간 (평균) | 159초 | **78.5초** (최단 70.1초) |
| **Phody** | 카메라 에피폴라 오차 (101회 중간값) | 10.7 px | **0.5 px** |
| **Pode** | 구간 평균 주행 시간 | 22.1초 | **16.4초** |
| **Pode** | 주행 중 평균 로봇 CPU | 76 % | **57 %** |

</div>

<div align="center">

| 강화학습 검증 | 성공 |
|:---|:---:|
| 시뮬레이션 | **382 / 384** |
| 실물 반복 (같은 위치, 재학습 없음) | **15 / 15** |

</div>

<p align="center"><sub>실물 반복은 정책과 무관한 정지 4회를 뺀 결과입니다.</sub></p>

<p align="center">
  <img src="docs/images/readme/rl_repeat.jpg" width="760" alt="강화학습 실물 반복 11~15회 끝 장면">
</p>

---

## 🔧 Getting Started

### Installation

```bash
export IPONIC_WS=~/gg_ws
mkdir -p $IPONIC_WS/src && cd $IPONIC_WS/src
git clone -b dev https://github.com/addinedu-roscamp-16th/roscamp-repo-2.git

cd $IPONIC_WS && source /opt/ros/jazzy/setup.bash
colcon build
source install/setup.bash
```

장치별로 빌드할 패키지와 가상환경 준비는 [개발 규칙](docs/개발_규칙.md)에 있습니다. Pode에는 제조사 패키지 `pinky_pro`도 필요합니다([`iponic.repos`](iponic.repos)).

### How to run

관제 PC에서 운영 화면을 띄우면 주문 DB, 서비스 브리지, 주문 처리, 주행 관제를 버튼으로 켜고 끌 수 있습니다. Docker가 필요하며, [처음 한 번 준비](docs/운영_화면_사용_안내.md#1-처음-한-번-준비)를 먼저 끝냅니다.

```bash
cd $IPONIC_WS/src/roscamp-repo-2
~/venv/iponic/bin/python tools/ops/ops_web.py   # http://127.0.0.1:50001
```

| 대상 | 안내 |
|:---|:---|
| 🖥 운영 화면 | [운영 화면 사용 안내](docs/운영_화면_사용_안내.md) |
| 🧪 시험 모드 | [시험 모드 실행 안내](docs/시험_모드_실행_안내.md) |
| 🦾 Phody | [arm/phody](arm/phody/README.md) |
| 📦 Phony | [arm/phony](arm/phony/README.md) |
| 🚗 Pode | [pode_fsm](pode/pode_fsm/README.md) · [pode_dock](pode/pode_dock/README.md) · [pode_nav_config](pode/pode_nav_config/README.md) |
| 🎯 강화학습 | [arm/arm_stand_box](arm/arm_stand_box/README.md) · [RL 운영 실행 안내](docs/RL_운영_실행_안내.md) |

---

## 📡 Interfaces

<details>
<summary><b>토픽 · 액션 · 서비스 · QoS 표 펼치기</b></summary>

원본은 [`interfaces/fleet_interfaces/contract.yaml`](interfaces/fleet_interfaces/contract.yaml)이고, 구간 · 방향 · 뜻은 [인터페이스 명세](docs/설계/인터페이스_명세.md) 3장에 있습니다. 이 표는 contract 1.1(`v0.4.0-rc.1`) 기준입니다. `{pode}`는 pode1~3, `{arm}`은 arm_left · arm_right · arm_ship, `{robot}`은 둘을 합친 여섯 대입니다. 브리지 = `pc/service_bridge`, fleet = `pc/fleet_manager`.

토픽

| 이름 | 타입 | QoS | 방향 |
|---|---|---|---|
| `/system/mode` | `SystemMode` | LATCHED | 브리지 → central · fleet |
| `/bridge/close_state` | `CloseState` | LATCHED | 브리지 → central |
| `/central/state` | `CentralState` | LATCHED | central → 브리지 (운영 단계 · `boot_id`, 1초마다) |
| `/central/orders` | `OrderBoard` | LATCHED | central → fleet |
| `/central/events` | `FleetEvent` | EVENT | fleet · central → (기록용) |
| `/fleet/robots` | `RobotStatusArray` | LATCHED | fleet → 브리지 · central |
| `/fleet/assignments` | `AssignmentArray` | LATCHED | fleet → (구독하는 노드 없음, 기록 · 확인용) |
| `/fleet/zones` | `ZoneStateArray` | LATCHED | fleet → (구독하는 노드 없음, 기록 · 확인용) |
| `/fleet/heartbeat` | `std_msgs/Header` | HEARTBEAT | fleet → 로봇 |
| `/{pode}/state` | `RobotState` | STATE | Pode → fleet |
| `/{arm}/state` | `ArmState` | STATE | 팔 → fleet |

액션

| 이름 | 타입 | 방향 |
|---|---|---|
| `/{pode}/move_to` | `MoveTo` | fleet → Pode |
| `/{pode}/dock` | `Dock` | fleet → Pode |
| `/{pode}/retreat` | `Retreat` | fleet → Pode |
| `/workcell/fill_basket` | `FillBasket` | fleet → 작업대 서버(arm_left · arm_right) |
| `/arm_ship/swap_basket` | `SwapBasket` | fleet → arm_ship |
| `/{pode}/navigate_to_pose` | `nav2_msgs/NavigateToPose` | Pode 안(`pode_fsm` → Nav2, 실물만) |
| `/{pode}/follow_path` | `nav2_msgs/FollowPath` | Pode 안(`pode_fsm` → Nav2, 실물만) |

서비스 (구간별 대표만. 전체 목록은 [인터페이스 명세](docs/설계/인터페이스_명세.md) 3장 · [`contract.yaml`](interfaces/fleet_interfaces/contract.yaml))

| 이름 | 타입 | 방향 (부르는 쪽 → 서버) |
|---|---|---|
| `/central/submit_trip` | `SubmitTrip` | 브리지 → central |
| `/central/set_run_mode` | `SetRunMode` | 브리지 → central |
| `/central/cancel_order` · `/central/set_assign_hold` | `CancelOrder` · `SetAssignHold` | 브리지 → central |
| `/bridge/list_board_trips` | `ListOpenTrips` | central → 브리지 (central이 켜질 때 주문판 복구) |
| `/bridge/hello` · `/bridge/report_trip` · `/bridge/report_command` | `Hello` · `ReportTrip` · `ReportCommand` | fleet → 브리지 |
| `/bridge/list_open_trips` | `ListOpenTrips` | fleet → 브리지 (fleet이 켜질 때) |
| `/fleet/confirm_clear` | `ConfirmClear` | 브리지 → fleet (관리 명령. `/fleet/set_lock` · `/fleet/resume_arm` 등도 같은 구간) |
| `/central/report_order` | `ReportOrder` | fleet → central |
| `/{robot}/set_lock` | `SetLock` | fleet → 로봇 |
| `/{arm}/set_pause` (arm_left · arm_right) | `SetPause` | fleet → 팔 |
| `/{pode}/check_clear` | `CheckClear` | fleet → Pode |

QoS

| 이름 | 신뢰성 | 지속성 | 깊이 |
|---|---|---|---|
| STATE | best_effort | volatile | 5 |
| LATCHED | reliable | transient_local | 1 |
| EVENT | reliable | volatile | 50 |
| HEARTBEAT | reliable | volatile | 1 |

영상은 ROS로 보내지 않습니다. 집기용 사진은 HTTP 스냅샷 한 장, 화면용은 MJPEG over HTTP입니다.

</details>

---

## 👥 Team

<div align="center">

| 이름 | 담당 | 주요 업무 |
|:---:|:---|:---|
| **신초희** (팀장) | 양팔 협동 로봇 Phody | 상품 비전 인식, 양팔 협동 제어 및 적재 |
| **박정욱** | Pode 주행 관제 | 다중 로봇 배정, 경로 연장 및 구역 예약 |
| **양만철** | 통합 관제 | 주문 · 재고 관리, 통합 운영 서비스 개발 |
| **채정민** | 입출고 로봇 Phony | 빈 바구니 인식, 바구니 출고 및 입고 제어 |
| **채희주** | 로봇팔 강화학습 | 상자 자세 변경 정책 학습, Sim-to-Real 검증 |
| **한준규** | Pode 회피 · 도킹 | 장애물 회피, ArUco 기반 정밀 도킹 |

</div>

---

## 📕 Documents & References

<details>
<summary><b>개요 문서 펼치기</b></summary>

`docs/개요/`에 세 주제의 개요가 있습니다. 주제마다 사람이 읽는 슬라이드(HTML, 브라우저로 열기)와 AI 작업용 문서(md)가 짝을 이룹니다.

| 주제 | 사람용 슬라이드 | AI용 문서 | 다루는 내용 |
|---|---|---|---|
| 주문 · 운영 시스템 | [주문_운영_시스템_개요.html](docs/개요/주문_운영_시스템_개요.html) | [주문_운영_시스템_개요_AI.md](docs/개요/주문_운영_시스템_개요_AI.md) | 주문부터 출고까지의 흐름, 장애 알림, 비상정지, 마감 |
| 서비스 브리지 (웹 ↔ ROS 2) | [서비스_브리지_개요.html](docs/개요/서비스_브리지_개요.html) | [서비스_브리지_개요_AI.md](docs/개요/서비스_브리지_개요_AI.md) | 요청 · 보고 처리, 재시도와 재시작, 통신 규칙(토픽 · 서비스 · 액션 · QoS)과 정한 이유 · 한계 |
| 시험 모드 | [시험_모드_개요.html](docs/개요/시험_모드_개요.html) | [시험_모드_개요_AI.md](docs/개요/시험_모드_개요_AI.md) | 시험 장부와 모드 전환, 장애 넣어 보기, 발전 방향 |

개요는 요약입니다. 규칙과 결정의 원본은 각 문서가 가리키는 설계 문서(`docs/설계/`)이고, 둘이 다르면 원본을 따릅니다.

</details>

- [ROS 2 Jazzy](https://docs.ros.org/en/jazzy/) · [Nav2](https://docs.nav2.org/) · [MoveIt 2](https://moveit.ai/)
- [Ultralytics YOLO](https://github.com/ultralytics/ultralytics) · [LightGlue](https://github.com/cvg/LightGlue)
- [VDA 5050](https://github.com/VDA5050/VDA5050) · [Isaac Sim](https://developer.nvidia.com/isaac/sim)
- [pinky_pro](https://github.com/pinklab-art/pinky_pro)
