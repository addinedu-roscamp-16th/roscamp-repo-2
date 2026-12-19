# 설계: RL 상품(`box_blue`) StandBox 적재 통합 (5판, 2026-12-19 확정)

> **원칙:** 복잡한 기능을 더하지 않고 기존 시스템 변경을 최소로 합니다.
> - 이 문서는 설계 공유용입니다. 인터페이스(contract 1.11)와 코드는 다음 PR에서 바꿉니다.
> - 기준: `origin/dev` `ed0a406`(2026-12-18, contract 1.10, 명세 v0.26).
> - 작성: 출고 팔(Phony · 상자 세우기) 담당.
>
> **관련 문서(같은 폴더):**
> - R-6 회신(결정 과정): [회신_상자세우기_R6_2026-12-19_AI용.md](회신_상자세우기_R6_2026-12-19_AI용.md)
> - 관제 요청: [사람용](개발요청_fleet_RL상품_7회차_2026-12-19_사람용.md) · [AI용](개발요청_fleet_RL상품_7회차_2026-12-19_AI용.md)
> - 백엔드 요청: [사람용](개발요청_백엔드_RL상품_7회차_2026-12-19_사람용.md) · [AI용](개발요청_백엔드_RL상품_7회차_2026-12-19_AI용.md)
> - 세우기 노드 개발요청: [개발요청.md](개발요청.md)
>
> 1 ~ 4판은 같은 날 결정을 받아 가며 고친 초안이라 올리지 않았습니다. 바뀐 흐름은 R-6 회신 5장에 있습니다.

## 0. 정해진 것 (2026-12-19 사용자 결정)

| # | 결정 | 이 계획에서 |
|---|---|---|
| 1 | RL 상품은 일반 상품과 분리해 **독립 운반 건**으로 처리 | 접수가 RL 상품만 담은 운반 건을 따로 만듦 |
| 2 | **RL 전용 Pode는 관제에 등록하지 않고** 고정 위치에 둠 | 관제 · 교통 층은 그 Pode를 모름. 노드도 보지 않음 |
| 3 | 고정 위치는 일반 Pode의 도킹 · 입출고를 방해하지 않는 곳(사용자가 정함) | 놓을 자세는 그 자리에서 녹화해 노드 설정에 둠 |
| 4 | **일반 입출고가 RL 작업보다 우선** | 시작 조건 S-4. 완화 규칙은 두지 않음 |
| 5 | RL 바구니는 **사람이 비운 뒤 [RL 바구니 준비]**를 눌러 다음 주문. **카메라 · 센서를 더하지 않음** | 바구니 상태는 관제가 버튼으로만 앎 |
| 6 | `StandBox` = 상자 세우기 → 집기 → RL 바구니 적재 → HOME 복귀 | 주행 · 도킹 · 교환은 넣지 않음 |
| 7 | 실패 처리 · 관리 버튼은 **최대한 기존 시스템 재사용** | 운반 건 사유 · 알림 코드 · 버튼을 기존 것으로(3 · 5장) |
| 8 | 인터페이스는 **contract 1.11** 기준 | 5장 |
| 9 | RL 상품은 **`box_blue` 하나만** 등록(P-3) | 시드 한 줄, 관제 · 노드 `stand_kinds` = `[box_blue]` |
| 10 | **적재 성공 = 그리퍼가 정상적으로 열리고, 기존 스테레오 카메라에서 작업대 위 상자가 사라짐.** 카메라 · 센서 추가 없음(P-7) | 6장. 간접 확인의 한계는 6-1 |
| 11 | **주문당 `box_blue` 최대 1개**(P-9) | 접수 검사(8-4 B-2) |
| 12 | **`PLACE_FAILED`를 새로 두지 않음.** 적재 실패도 기존 `PICK_FAILED` | 3 · 5 · 6장 |
| 앞서 | 비상정지는 노드가 직접 받지 않음. 관제가 액션을 취소 | 그대로 |
| 앞서 | 기존 주행관제 · 맵 · 도킹 · 이동 시나리오는 바꾸지 않음 | 그대로 |

## 1. 최소 변경 요약

| 영역 | 바뀜 | 그대로 |
|---|---|---|
| 인터페이스(우리) | `StandBox.action` 다시 씀, contract 1.11: 관리 명령 `/fleet/rl_basket_ready` 하나 · `stand_box` `not_in_fake` 해제, 명세 v0.27 | 다른 액션 · 메시지 형, 사유 코드 표(`fill_pause` · `hold` · `event`), 주문판 · `SubmitTrip` · `ReportTrip` |
| 세우기 노드 | `kind` 받기, 집기 · 적재 · 복귀 단계, 결과 칸 | RL 정책 · 보상 · 비전, 중계, Phony와의 잠금 방식 |
| 가짜 서버 | 가짜 `arm_ship`이 `stand_box`를 엶 | 기존 시나리오 동작 |
| 관제 | RL 운반 건 거르기, `StandBox` 호출 · 결과 처리, 버튼 하나 받기 | 교통 층 · 맵 · 도킹 · Phody · 교환 흐름, 운반 건 사유 · 알림 코드 |
| 백엔드 | `product` 구분 칸 · 시드, 접수에서 RL 운반 건 나누기, [RL 바구니 준비] 버튼 | 상태 전이, 이력 사유 CHECK, 알림 코드 표, 재고 · 마감 |

## 2. 흐름

| 순서 | 누가 | 일 |
|---|---|---|
| 0 | 현장 | 고정 Pode를 정한 자리에 두고 빈 RL 바구니를 올림. 상자를 작업판 시작 위치에 둠. [RL 바구니 준비] |
| 1 | 백엔드 | 주문에 RL 상품이 있으면 RL 상품만 담은 운반 건을 따로 만듦(1개씩) |
| 2 | 관제 | 주문판에서 RL 운반 건을 가려 **배차 호출을 내지 않음**. `ASSIGNED`(robot `arm_ship`) |
| 3 | 관제 | 시작 조건(4장)이 맞으면 `StandBox(request_id, order_id = trip_id, kind)`, `FILLING` |
| 4 | 팔 | 세우기 → 집기 → RL 바구니 → HOME → 결과 |
| 5 | 관제 | 성공이면 `SHIPPED`(placed 1). RL 바구니 "참" → [RL 바구니 준비]까지 다음 RL 운반 건은 `ASSIGNED`로 기다림 |
| 6 | 현장 | 사람이 바구니를 비우고, 상자를 다시 놓고, [RL 바구니 준비] |

- 상태 전이 `ASSIGNED → FILLING → SHIPPED`와 실패 쪽 `FILLING_PAUSE` · `HELD`는 지금 브리지가 그대로 받습니다(`transitions.py` L23-L37).
- **보고의 `robot_id`는 `arm_ship`입니다.** 빈 값이면 `FILLING_PAUSE` 때 재배정 대기로 보입니다(`v_reassign_wait`).

## 3. 실패 처리 (기존 사유 · 버튼 재사용)

| 끝 | `box_at` | 운반 건(기존 사유) | 알림(기존 코드) | 사람이 할 일 → 기존 버튼 |
|---|---|---|---|---|
| 성공, HOME 확인 | `BASKET` | `SHIPPED` | 없음 | 바구니 비움 → [RL 바구니 준비] |
| 성공, HOME 못 감(`home_pending`) | `BASKET` | `SHIPPED` | `ARM_ERROR`(팔이 HOME 밖, 교환도 막힘) | **3-1 안전 복구** → 바구니 비움 → [RL 바구니 준비] (S-6도 풂) |
| `NOT_READY` · 시작 전 `MODE_MISMATCH` · `LOCK_RELEASED` | `PLATE` | 그대로 | 없음 | 없음. 관제가 조건이 맞을 때 다시 보냄 |
| `RECOGNITION_ERROR` | `PLATE` | `FILLING_PAUSE(RECOGNITION_ERROR)` | 기존 일시 중지 표시 | 상자를 다시 놓음 → [담기 재개] 또는 [보충 불가] |
| `STAND_FAILED` · `PICK_FAILED` | `PLATE` | `FILLING_PAUSE(PICK_FAILED)` | 기존 일시 중지 표시 | 상자를 다시 놓고 팔은 3-1대로 안전 복구 → [담기 재개] 또는 [보충 불가] |
| `PICK_FAILED`(적재 단계), 상자가 바구니 · 판 밖에 있음 · 모름 | `BASKET` · `UNKNOWN` | `FILLING_PAUSE(PICK_FAILED)` | 기존 일시 중지 표시 | 바구니에서 꺼내 판에 다시 놓고 팔은 3-1대로 안전 복구 → [담기 재개] 또는 [보충 불가] |
| 상자를 쥠 · 자리 모름 · `ARM_FAULT` · 도중 `LOCK_RELEASED` | `GRIPPER` · `UNKNOWN` · 아무 것 | `HELD(ARM_FAULT)` | `FILL_FAILED`(담기 실패로 보류) | 상자를 빼고 판에 놓고 팔은 3-1대로 안전 복구 → [보류 재개] (`resume_held`) |
| 비상정지로 취소 | 아무 것 | `HELD(ESTOP)`(1.10 규칙) | 비상정지 기존 흐름 | 해제 뒤 3-1대로 안전 복구 → [보류 재개] |
| 강제 종료로 취소 | 아무 것 | `abort_trip` 규칙(0개 → 취소) | 기존 | — |
| `UNKNOWN_TARGET` | `PLATE` | `HELD(ARM_FAULT)` | `FILL_FAILED` | 설정 확인 |
| 관제 시간 초과 · 결과 모름 | — | `HELD(ARM_FAULT)`(기존 결과 모름 규칙) | `FILL_FAILED` | 위와 같음 |

- **운반 건 사유로는 기존 `PICK_FAILED` · `RECOGNITION_ERROR` · `ARM_FAULT` · `ESTOP`만 씁니다.** 관제가 action 사유를 이 넷으로 바꿉니다.
  - 그래서 contract 사유 표 · 브리지 `TRIP_REASONS` · DB CHECK · 화면 글이 바뀌지 않습니다.
  - `STAND_FAILED`와 실패한 단계(마지막 feedback `phase`: `PICKING` · `LOADING` 등)는 관제 사건 로그 `detail`에 남깁니다.
- [보충 불가]로 0개가 되면 기존 규칙대로 취소입니다.
- [담기 재개] · [보류 재개] 뒤 관제가 같은 운반 건으로 `StandBox`를 다시 보냅니다(`request_id`의 시도 번호 +1). 버튼은 사람이 3-1의 안전 복구를 마친 뒤 누릅니다.
- **HOME 밖 팔(S-6)은 [RL 바구니 준비]나 그 RL 운반 건의 관리 버튼으로 풉니다.** 기존 [팔 고장 해결] (`/fleet/fault_resolved`)은 관제가 `arm_ship`을 거절하도록 되어 있어(`admin_commands.py` L42 주석) 쓰지 않습니다. 버튼 · 명령은 늘지 않습니다.

### 3-1. HOME 밖에 남은 팔의 안전 복구 (사람 → 관리 버튼 순서)

결과가 `home_pending = true`이면 관제는 RL 작업을 막고(S-6) 성공 끝에서는 `ARM_ERROR`를 냅니다. **제한은 사람이 팔을 안전하게 복구한 뒤 관리 버튼으로만 풉니다.**

1. **멈춤 확인과 주변 정리:** 팔이 멈춰 있는지 눈으로 확인하고, 팔 · 고정 Pode 주변을 비웁니다. 세우기 노드는 비상정지를 받지 않으므로 팔에 다가가기 전에 전원 차단 위치에 사람이 섭니다.
2. **상자 정리:** 그리퍼에 상자가 있으면 빼서 작업대 시작 위치에 둡니다. 바구니 안 · 밖이 애매하면 바구니를 확인합니다.
3. **HOME 복귀 확인:** 팔을 HOME으로 옮기고 `ros2 run phony arm_home`으로 HOME을 확인합니다. 확인되면 Pi의 `.hold`가 풀려 교환 · 세우기가 다시 됩니다. `arm_home --move`(팔을 움직임)는 사람이 보면서만 씁니다.
4. **제한 해제:** 그 RL 운반 건의 관리 버튼([담기 재개] · [보충 불가] · [보류 재개])이나, 성공 끝이면 바구니를 비운 뒤 [RL 바구니 준비]를 누릅니다.

- **관제는 버튼만 보고 제한을 풉니다. 버튼은 복구를 대신하지 않으므로 1 ~ 3을 마치기 전에는 누르지 않습니다.**
- 그래도 팔이 HOME이 아니거나 `.hold`가 남아 있으면 교환 · 세우기는 시작하지 않고 `NOT_READY`로 끝납니다(기존 안전장치). 이때 관제는 다시 보내기만 합니다.
- 화면 버튼 옆 안내 문구에 위 1 ~ 3을 짧게 넣습니다(백엔드).

## 4. 시작 조건 (관제)

| # | 조건 |
|---|---|
| S-1 | 기능이 켜져 있음(`stand_enabled`, 기본 꺼짐) |
| S-2 | 운행 `RUN`, 비상정지 아님, 서비스 정지 아님 |
| S-3 | `/arm_ship/state`가 새로움 · `IDLE` · 모드 맞음 · 락 잠김 |
| S-4 | **일반 입출고 우선:** `arm_ship` 교환 작업이 없고, OUTBOUND에 있거나 OUTBOUND로 가는 Pode가 없음 |
| S-5 | RL 바구니 준비됨([RL 바구니 준비]를 받은 뒤 아직 실은 적 없음) |
| S-6 | `arm_ship`이 막혀 있지 않음: 결과가 `home_pending = true`였으면, 사람이 팔을 안전하게 복구한 뒤(3-1의 1 ~ 3) 관리 버튼([담기 재개] · [보충 불가] · [보류 재개] · [RL 바구니 준비])을 누를 때까지 막음 |
| S-7 | 진행 중인 RL 작업 없음(한 번에 하나) |

- 관제 재시작 때 RL 바구니 상태는 모르는 것으로 봅니다. [RL 바구니 준비]를 다시 받아야 시작합니다. 새로 저장하는 곳을 두지 않으려는 것입니다.

## 5. 인터페이스 (contract 1.11)

### 5-1. `StandBox.action`

```
# ---- 출고 팔(arm_ship)이 누운 상자를 세우고, 집어서 고정 Pode의 RL 전용 바구니에 싣고, HOME으로 돌아오는 액션 (1.11) ----
# 서버는 arm_stand_box의 stand_box 노드(Phony 아님). 주행 · 도킹 · 바구니 교환은 하지 않음.
# 비상정지를 구독하지 않음: 비상정지 때 관제가 목표를 취소함

# ---- goal ----
string request_id          # 중복 요청 방지. 관제는 trip_id + 시도 번호. 끝난 번호는 처음 결과(노드 재시작 전까지),
                           # 도는 중인 번호는 NOT_READY, 시작하지 못한 번호는 다시 판단 (IR-20 · IR-21)
string order_id            # trip_id
string kind                # RL 상품 코드(1.11). 지금은 box_blue 하나. 노드가 모르는 값 · 빈 값이면 UNKNOWN_TARGET
---
# ---- result: reason에 넣는 값 ----
string REASON_CANCELED="CANCELED"                     # 관제가 취소함(비상정지 포함). 팔은 그 자리에 멈춤
string REASON_NOT_READY="NOT_READY"                   # 시작하지 않음. 팔은 움직이지 않음. 관제가 다시 보내는 사유는 이것뿐
string REASON_UNKNOWN_TARGET="UNKNOWN_TARGET"         # 모르는 kind
string REASON_MODE_MISMATCH="MODE_MISMATCH"
string REASON_LOCK_RELEASED="LOCK_RELEASED"           # 시작 때 락이 풀려 있음 · 도중에 사람이 락을 풂
string REASON_RECOGNITION_ERROR="RECOGNITION_ERROR"   # 상자를 못 찾음 · 시작 위치 밖
string REASON_STAND_FAILED="STAND_FAILED"             # 서지 않음
string REASON_PICK_FAILED="PICK_FAILED"               # 집지 못함 · 들다 놓침 · 바구니에 놓지 못함 · 놓았는지 모름(적재 실패도 이 값, box_at으로 구분)
string REASON_ARM_FAULT="ARM_FAULT"                   # 프로세스 · 중계 · 통신 고장, 온도 정지, 시간 한도
string REASON_ESTOP="ESTOP"                           # 1.10. 이 노드는 내지 않음
# STAND_FAILED만 사유 코드 표에 없는 이름: 운반 건 보고에서는 관제가 PICK_FAILED로 바꿔 씀(사유 코드 표 그대로)

# ---- result: box_at 값 ----
string BOX_PLATE="PLATE"           # 작업판 위
string BOX_GRIPPER="GRIPPER"       # 쥐고 있음
string BOX_BASKET="BASKET"         # RL 바구니에 놓았다고 판정함(간접 확인)
string BOX_UNKNOWN="UNKNOWN"       # 모름

# ---- result ----
bool success               # 적재 성공: 그리퍼가 정상적으로 열리고 스테레오 카메라에서 작업대 위 상자가 사라짐(간접 확인).
                           # box_at = BASKET. HOME 복귀와 무관
string reason              # 실패 사유(성공이면 빈 값)
string box_at              # 끝났을 때 상자 자리
bool home_pending          # true: 팔을 움직였고 HOME 확인 없이 끝남. 사람이 arm_home으로 풀 때까지 교환 · 세우기가 NOT_READY
---
# ---- feedback ----
string phase               # DETECTING · STANDING · VERIFYING · PICKING · LOADING · RETURNING
string PHASE_DETECTING="DETECTING"
string PHASE_STANDING="STANDING"
string PHASE_VERIFYING="VERIFYING"
string PHASE_PICKING="PICKING"
string PHASE_LOADING="LOADING"
string PHASE_RETURNING="RETURNING"
```

- **3판에서 뺀 것:** result `failed_phase`, feedback `box_at`. 관제는 마지막 feedback `phase`를 로그에 남기면 됩니다.
- `CANCELED`는 다른 액션처럼 action 상수로만 둡니다. HOME 복귀 실패는 `home_pending`으로만 알립니다.

### 5-2. `contract.yaml` 1.11

| 곳 | 변경 |
|---|---|
| `version` | `"1.11"`, 변경 이력: `StandBox` 다시 씀(goal `kind`, 사유 상수, `box_at` · `home_pending`, 단계 6개), `/fleet/rl_basket_ready`, `stand_box` 가짜 시스템에 엶. 세우기 노드는 비상정지를 받지 않음(관제가 취소) |
| 서비스(브리지 ↔ fleet 관리 명령) | `- {key: rl_basket_ready, name: "/fleet/rl_basket_ready", type: fleet_interfaces/srv/RobotCommand, not_in_fake: true}`. 형은 기존 `RobotCommand`(robot_id = `arm_ship`) |
| `stand_box` | `not_in_fake: true` 지움 |
| 사유 코드 표 | **바꾸지 않음** |

### 5-3. 명세 v0.27

- **4.6 `StandBox`:** 서버 = `arm_stand_box` 노드, 5-1 정의, 단계 · 성공 조건, 비상정지는 관제의 취소, 시간 한도.
- **2.1:** RL 운반 건(robot `arm_ship`, `TRANSPORTING` 없음)과 3장 사유 대응.
- **3.1:** 관리 명령 [RL 바구니 준비] 한 줄, 접수의 RL 운반 건 나누기 · 주문당 `box_blue` 1개(기존 422 `OVER_MAX_ITEMS` 재사용, 8-4 B-2).
- **5장:** 2장 흐름과 4장 시작 조건 요약.

## 6. 단계와 성공 조건

| 단계 | 성공 | 실패 사유 |
|---|---|---|
| `DETECTING` | 상자가 시작 위치 5 mm · 3° 안 | `RECOGNITION_ERROR`(팔이 움직이기 전) |
| `STANDING` · `VERIFYING` | 기울기 80° 초과(지금 기준) | `STAND_FAILED` |
| `PICKING` | 그리퍼 값이 쥔 범위에서 버팀, 상자 마커가 판에서 들림 | `PICK_FAILED` |
| `LOADING` | 녹화한 바구니 위 자세에서 놓고 **그리퍼가 정상적으로 열림**(명령한 열림 값에 닿음), 팔이 위로 빠진 뒤 **기존 스테레오 카메라에서 작업대 위 상자가 사라짐** | `PICK_FAILED`(`box_at`으로 자리 구분) |
| `RETURNING` | HOME 멈춤 확인 | 사유 없음, `home_pending = true` |

- 액션 성공은 `LOADING`의 성공입니다. 바구니 안을 보는 카메라 · 센서는 더하지 않습니다.

### 6-1. 적재 성공 판정의 한계 (간접 확인)

적재 성공은 **"그리퍼가 열렸다" + "작업대에서 상자가 사라졌다"**로 판정합니다. 바구니 안에 상자가 있는지는 직접 보지 않습니다. 그래서 아래 경우를 구분하지 못합니다.

| 실제 | 판정 | 왜 |
|---|---|---|
| 상자가 바구니 옆 · Pode 밖으로 떨어짐 | 성공 | 그리퍼는 열렸고 작업대에는 상자가 없음 |
| 바구니 위에서 놓기 전에 떨어짐(옮기는 중) | 성공일 수 있음 | 그리퍼 쥔 값으로 들다 놓침을 볼 수 있으나, 놓는 자리 근처에서 떨어지면 구분 어려움 |
| 상자가 바구니 가장자리에 걸침 | 성공 | 바구니 안을 보지 않음 |
| 작업대 위 상자를 카메라가 놓침(팔 가림 · 조명 · 마커 오인) | 성공일 수 있음 | "사라짐"을 카메라가 못 봄으로 오인 |

- **이 판정을 쓰는 조건:**
  - 놓는 자리는 녹화한 고정 자세 하나입니다. 바구니는 비어 있고, Pode는 움직이지 않습니다.
  - 상자가 사라졌는지는 팔이 위로 빠진 뒤 여러 장면으로 확인합니다(팔 가림을 줄임).
- **잘못된 성공을 바로잡는 길(새 기능 없음):**
  - 사람이 바구니를 비울 때 실제로 들어 있었는지 봅니다. 없으면 [RL 바구니 준비]를 누르기 전에 상자를 찾아 작업대에 다시 둡니다.
  - 이미 `SHIPPED`로 끝난 운반 건과 재고는 기존 재고 기능(입고 · 마감 실사 조정)과 관리자 메모로 바로잡습니다.
- 실물 시험 때 "판정 성공 · 실제 바구니 안" 일치율을 기록해, 이 방식이 쓸 만한지 봅니다.

## 7. 시간 한도 (잠정, 실측 뒤 조정)

| 구간 | 값 |
|---|---|
| 세우기(실측 47.9 s) | 120 s 안 |
| 집기 · 적재 · 복귀 | 실측 없음 |
| 노드 `timeout_s` 전체 | 120 → **280 s**(단계별 한도는 두지 않음, 넘으면 `ARM_FAULT`) |
| 관제 `stand_timeout_s` | **360 s**, 결과 모름 판단은 기존 `robot_timeout_settle_s` |

- 온도: 시작 때 높으면 `NOT_READY`, 도중 온도 정지는 `ARM_FAULT`(기존 정지 조건 그대로).

## 8. 담당별 할 일

### 8-1. 인터페이스(우리)

| # | 할 일 |
|---|---|
| I-1 | `StandBox.action`(5-1) |
| I-2 | `contract.yaml` 1.11(5-2) |
| I-3 | 명세 v0.27(5-3), `design/CHANGELOG.md` |
| I-4 | 가짜 서버(9장), `check_interfaces.py --mode fake` 확인 |
| I-5 | 판 번호는 병합 직전 최신 dev로 확인 |

### 8-2. 세우기 노드 (`arm/arm_stand_box`, 우리)

| # | 할 일 |
|---|---|
| N-1 | goal `kind` 받기, 빈 값 · 모르는 값 → `UNKNOWN_TARGET` |
| N-2 | 노드 설정 `stand_kinds`(kind → 프로필 · 바구니 위 자세 이름) |
| N-3 | 새 `motion/pick_load.py`: 집기 → 바구니 위 → 놓기 → 빼기(상자 자세는 기존 비전에서 읽기만) |
| N-4 | 바구니 위 → HOME 복귀 길(움직이기 전 거리 검사). 기존 `retreat.py`는 그대로 |
| N-5 | `worker.py`에서 세우기 회차(HOME 복귀 없이) 뒤 집기 · 적재 · 복귀를 이음, feedback `phase` |
| N-6 | 결과 `success` · `reason` · `box_at` · `home_pending`, `timeout_s` 280 s, `REASONS` 대응표 지움 |
| N-7 | 실물 차단 유지, 가짜 로봇 시험, README |

- RL 정책 · 보상 · 비전은 바꾸지 않습니다. 비상정지 코드는 더하지 않습니다.

### 8-3. 관제 (관제 담당)

| # | 할 일 |
|---|---|
| K-1 | `StandBox` 액션 클라이언트 |
| K-2 | 주문판에서 RL 운반 건(`stand_kinds`)을 가려 배차 호출을 내지 않음 |
| K-3 | RL 작업 처리기: 시작 조건 S-1 ~ S-7, 호출, 3장 결과 처리, 보고 `robot_id = arm_ship` |
| K-4 | action 사유 → 운반 건 사유 대응(3장), 알림은 기존 `FILL_FAILED` · `ARM_ERROR` |
| K-5 | 버튼: [담기 재개] · [보충 불가] · [보류 재개] · `abort_trip`을 RL 운반 건에서도 받음. 새 `rl_basket_ready`. 이 버튼들로 S-6을 풂 |
| K-6 | 비상정지 때 `StandBox` 취소 → `HELD(ESTOP)`, 해제 전 새 `StandBox` 없음(PR #93 위에) |
| K-7 | `stand_timeout_s` 360 s, `stand_enabled`, 재시도는 `NOT_READY`만 |

### 8-4. 백엔드 (백엔드 담당)

| # | 할 일 |
|---|---|
| B-1 | `product`에 RL 구분 칸(예: `handling`), 마이그레이션, 시드에 `box_blue` 한 줄(이름은 시드 작성 때) |
| B-2 | 접수: `box_blue`는 다른 상품과 섞지 않고 혼자 담은 운반 건(1개). 주문당 `box_blue` 2개 이상이면 기존 422 `OVER_MAX_ITEMS`(detail에 `product_id` · `max_per_order: 1`) |
| B-3 | [RL 바구니 준비] 버튼: 기존 `POST /api/admin/commands/{command}`에 명령 이름 `rl_basket_ready`(대상 `robot_id = arm_ship`) → `/fleet/rl_basket_ready`, `admin_action` 기록(`ck_admin_action` 동작 목록에 `RL_BASKET_READY` 하나 더함, 마이그레이션) |
| B-4 | 확인: `robot_id = arm_ship` 운반 건의 화면 · 스냅샷 · 마감 검사, `FILLING → SHIPPED` 운반 건의 SHIP 원장 |

- 이력 사유 · 알림 코드 · 화면 사유 글은 바꾸지 않습니다.

## 9. 가짜 서버 (`sim/fake_robots/fake_arm_node.py`)

- 가짜 `arm_ship` 노드에 `stand_box`를 엽니다. 교환과 바쁨 표시를 함께 쓰고, 바쁘면 접수한 뒤 `NOT_READY`를 줍니다.
- 6단계 feedback을 보냅니다. 시간은 시나리오의 `arm.stand_seconds` 하나(기본 20 s)로 정합니다.
- 결과는 시나리오 `arm.stand_outcomes`(순서 목록)로 고릅니다. 값은 `ok` · `RECOGNITION_ERROR` · `STAND_FAILED` · `PICK_FAILED` · `LOAD_MISS`(적재 단계 `PICK_FAILED`, `box_at = UNKNOWN`) · `HELD_IN_GRIPPER` · `ARM_FAULT` · `HOME_FAIL`이고, 값마다 `box_at` · `home_pending`을 정해 둡니다.
- 취소하면 `CANCELED`를 주고, 움직인 뒤였으면 `home_pending = true`로 둡니다. `request_id` 기억은 실제 노드와 같습니다. 비상정지는 없습니다.
- `home_pending` 뒤의 막힘 흉내와 강제 입력 키는 넣지 않습니다(최소화). 기존 시나리오는 기본값이라 동작이 그대로입니다.

## 10. 위험과 실물 선행 조건

| 위험 | 대응 |
|---|---|
| 손가락 폼 상충(세우기 바깥 폼 · 집기 안쪽 폼, 12-17 안쪽 폼 뒤 세우기 4번 실패) | 한 구성으로 둘 다 되는지 실물 확인 전에는 켜지 않음 |
| 그리퍼 보호 기능 | 얕게 잡기 · 명령 차이 5에서 멈춤. 보호 전류 변경은 승인 사항 |
| 팔이 HOME 밖에 남아 교환까지 막힘 | `ARM_ERROR` 알림, 사람 확인 |
| 새 팔 영점(12-18) | 변환을 `arm_stand_box`에 옮긴 뒤 실물 |
| 성공률 | `stand_enabled` 기본 꺼짐 |

## 11. 진행 순서 (지시가 있을 때)

1. **인터페이스 PR(우리):**
   1. action · contract 1.11 · 명세 v0.27 · CHANGELOG(같은 커밋)
   2. 세우기 노드 인터페이스 맞춤(집기 · 적재는 아직 `NOT_READY`)
   3. 가짜 서버
2. 백엔드 B-1 ~ B-3, 관제 K-1 ~ K-7(가짜 서버로 시험).
3. 세우기 노드 집기 · 적재 구현과 가짜 로봇 시험.
4. 실물(10장 선행 조건을 푼 뒤, 지시가 있을 때만).

## 12. 결정 기록

| 번호 | 내용 | 상태 |
|---|---|---|
| P-1 · P-2 | RL 전용 Pode는 관제에 등록하지 않고, 일반 도킹 · 입출고를 방해하지 않는 고정 위치에 둠 | 확정(사용자) |
| P-3 | RL 상품은 `box_blue` 하나만 | 확정(사용자) |
| P-4 · P-5 | 사람이 바구니를 비우고 [RL 바구니 준비], 카메라 · 센서 추가 없음 | 확정(사용자) |
| P-6 | 일반 입출고가 RL보다 우선, 완화 규칙 없음 | 확정(사용자) |
| P-7 | 적재 성공 = 그리퍼 정상 열림 + 기존 스테레오 카메라에서 작업대 위 상자 사라짐. 한계는 6-1 | 확정(사용자) |
| P-8 | 바구니 안 · 밖이 애매한 적재 실패: 사람이 상자를 작업대에 다시 놓고 [담기 재개] | 원칙 |
| P-9 | 주문당 `box_blue` 최대 1개 | 확정(사용자) |
| — | `PLACE_FAILED`를 두지 않고 `PICK_FAILED`로 통일 | 확정(사용자) |
| — | 운반 건 사유는 기존 `PICK_FAILED` · `RECOGNITION_ERROR` · `ARM_FAULT` · `ESTOP`, 알림은 기존 `FILL_FAILED` · `ARM_ERROR` | 원칙 |
| — | HOME 밖 팔(S-6)은 [RL 바구니 준비] · 그 RL 운반 건의 관리 버튼으로 풂(`fault_resolved`는 `arm_ship`을 받지 않으므로 바꾸지 않음) | 원칙 |
| — | 주문당 한도 초과는 기존 422 `OVER_MAX_ITEMS` 재사용 | 원칙 |
| — | 관제 재시작 때 RL 바구니 상태는 모름 → [RL 바구니 준비] 다시 | 원칙 |
| — | 백엔드에 "기능 꺼짐" 거절을 따로 두지 않음. 끄는 것은 관제 `stand_enabled`, 주문을 막으려면 `box_blue` 재고 0(기존 `OUT_OF_STOCK`) | 원칙 |

## 13. 최종 정리

### 13-1. 인터페이스 변경 전체

| 대상 | 변경 | 바뀌지 않는 것 |
|---|---|---|
| `StandBox.action` | goal: `kind` 추가(`request_id` · `order_id` 유지). result: 사유 상수 10개(`CANCELED` · `NOT_READY` · `UNKNOWN_TARGET` · `MODE_MISMATCH` · `LOCK_RELEASED` · `RECOGNITION_ERROR` · `STAND_FAILED` · `PICK_FAILED` · `ARM_FAULT` · `ESTOP`), `box_at`(값 4개 상수), `home_pending`. feedback: `phase` 값 6개 상수 | `success` · `reason` · `phase` 칸 |
| `contract.yaml` 1.11 | `version`, 변경 이력, 서비스 `/fleet/rl_basket_ready`(`RobotCommand`, `not_in_fake: true`), `stand_box`의 `not_in_fake` 지움 | 사유 코드 표 전부, 다른 토픽 · 액션 · 서비스 |
| 다른 ROS 형 | 없음 | `OrderItem` · `SubmitTrip` · `ReportTrip` · `FillBasket` · `SwapBasket` · `ArmState` · `RobotCommand` |
| 인터페이스 명세 v0.27 | 4.6 `StandBox`, 2.1 RL 운반 건(robot `arm_ship`, `TRANSPORTING` 없음, 사유 대응), 3.1 [RL 바구니 준비] · 접수 규칙, 5장 흐름 · 시작 조건, 적재 판정의 한계 | 나머지 |
| HTTP(명세 3.1, 구현은 백엔드) | 관리 명령 하나(RL 바구니 준비). 접수 한도는 기존 `OVER_MAX_ITEMS` | 나머지 API |
| DB(백엔드) | `product` RL 구분 칸, `admin_action` 동작 `RL_BASKET_READY`, 시드 `box_blue` | 상태 · 이력 사유 CHECK, 원장 · 마감 |

### 13-2. 담당자별 구현 범위

| 담당 | 구현 범위 | 하지 않는 것 |
|---|---|---|
| **인터페이스(우리)** | `StandBox.action`, `contract.yaml` 1.11, 명세 v0.27, `design/CHANGELOG.md`, 가짜 서버(`fake_arm_node.py` · `scenario_cfg.py` · 시험) | 관제 · 백엔드 코드 |
| **세우기 노드(우리)** | `node.py`(`kind` · 결과 칸 · 사유 상수 · `timeout_s` 280 s), 노드 설정 `stand_kinds = [box_blue]` · 바구니 위 자세, 새 `motion/pick_load.py` · 복귀 길, `worker.py` 단계 잇기, 적재 판정(그리퍼 열림 + 작업대 상자 사라짐), README · 시험 | RL 정책 · 보상 · 비전, 비상정지 코드, 실물 구동(지시 전) |
| **관제** | `StandBox` 클라이언트, 주문판에서 `box_blue` 운반 건 거르기(배차 호출 안 냄), RL 작업 처리기(시작 조건 S-1 ~ S-7 · 결과 처리 3장 · `STAND_FAILED` → `PICK_FAILED` · 보고 `robot_id = arm_ship`), 기존 버튼(담기 재개 · 보충 불가 · 보류 재개 · 강제 종료)을 RL 운반 건에서도 받기, `rl_basket_ready`, 비상정지 때 취소 → `HELD(ESTOP)`, `stand_timeout_s` 360 s · `stand_enabled` | 교통 층 · 맵 · 도킹 · 교환 흐름, 새 사유 · 알림 코드 |
| **백엔드** | `product` 구분 칸 · 시드 `box_blue`, 접수(혼자 담은 운반 건 · 주문당 1개 · `OVER_MAX_ITEMS`), [RL 바구니 준비] HTTP · 버튼 · `admin_action`, 확인(`robot_id = arm_ship` 운반 건의 화면 · 스냅샷 · 마감, `FILLING → SHIPPED`의 SHIP 원장) | 상태 전이 · 이력 사유 · 알림 코드 · 화면 사유 글 · 재고 계산 |
| **현장(사용자)** | 고정 Pode 자리 정하기 · 바구니 위 자세 녹화, 손가락 구성 확인, 적재 판정 일치율 기록 | — |

- 순서: 인터페이스 PR(우리) → 백엔드 · 관제(가짜 서버로 시험) → 세우기 노드 집기 · 적재 → 실물(10장 선행 조건 뒤, 지시가 있을 때만).
