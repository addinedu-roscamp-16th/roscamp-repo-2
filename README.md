# GG (Give Gift)

심화 16기 2팀 GG 프로젝트 저장소입니다. 관제 PC, Pode 3대(pode1~3), 로봇팔 3대(작업대 arm_left · arm_right, 출고 arm_ship)의 ROS 2 Jazzy 패키지를 둡니다. Pode의 바탕인 핑키 제조사 패키지(`pinky_pro`)는 `iponic.repos`로 따로 받습니다.

## 폴더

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

## 개요 문서

`docs/개요/`에 세 주제의 개요가 있습니다. 주제마다 사람이 읽는 슬라이드(HTML, 브라우저로 열기)와 AI 작업용 문서(md)가 짝을 이룹니다.

| 주제 | 사람용 슬라이드 | AI용 문서 | 다루는 내용 |
|---|---|---|---|
| 주문 · 운영 시스템 | [주문_운영_시스템_개요.html](docs/개요/주문_운영_시스템_개요.html) | [주문_운영_시스템_개요_AI.md](docs/개요/주문_운영_시스템_개요_AI.md) | 주문부터 출고까지의 흐름, 장애 알림, 비상정지, 마감 |
| 서비스 브리지 (웹 ↔ ROS 2) | [서비스_브리지_개요.html](docs/개요/서비스_브리지_개요.html) | [서비스_브리지_개요_AI.md](docs/개요/서비스_브리지_개요_AI.md) | 요청 · 보고 처리, 재시도와 재시작, 통신 규칙(토픽 · 서비스 · 액션 · QoS)과 정한 이유 · 한계 |
| 시험 모드 | [시험_모드_개요.html](docs/개요/시험_모드_개요.html) | [시험_모드_개요_AI.md](docs/개요/시험_모드_개요_AI.md) | 시험 장부와 모드 전환, 장애 넣어 보기, 발전 방향 |

개요는 요약입니다. 규칙과 결정의 원본은 각 문서가 가리키는 설계 문서(`docs/설계/`)이고, 둘이 다르면 원본을 따릅니다.

## 연결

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

## 인터페이스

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
