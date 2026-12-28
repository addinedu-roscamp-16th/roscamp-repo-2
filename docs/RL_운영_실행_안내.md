# 고래밥(RL 상품) 운영 실행 안내

- **판:** v0.3 · 2026-12-28(월)
- **근거:** [RL 상품 StandBox 적재 설계](../reports/스프린트_7회차/설계_RL상품_StandBox_적재_2026-12-19.md) 4장, [인터페이스 명세](설계/인터페이스_명세.md) 2.1
- **읽는 사람:** 고래밥 주문을 가짜 시스템이나 실물 세우기 노드로 돌리는 사람
- **명령을 치는 곳:** 저장소 폴더. 환경 준비(빌드 · 가상환경 · DB)는 [개발 규칙](개발_규칙.md), 브리지 · central 명령은 [service_bridge README](../pc/service_bridge/README.md)를 따릅니다.
- **이름:** 고래밥의 상품 코드는 `box_blue`이고, DB 상품 이름도 "고래밥"입니다(12-25 이전 DB는 `design/db/migrate/2026-12-25-rl-product-name.sql`을 적용해야 "파란 상자"에서 바뀝니다).

주행 관제는 **일반 운영**(`stand_enabled: false`, 기본)과 **RL 운영**(`true`) 가운데 하나로 켭니다. RL 운영에서 실물 출고 팔은 세우기 노드(`arm/arm_stand_box`)만 쓰고, 출고대의 바구니 교환은 가짜 출고 팔이 맡는 동안 사람이 합니다.

> **지금(12-24) `dev`의 세우기 노드는 실물로 고래밥을 끝까지 싣지 못합니다.** 집기 · 적재가 없어 `stand_state`가 `ERROR`(`PICK_LOAD_NOT_IMPLEMENTED`)이고 관제가 목표를 보내지 않습니다. 집기 · 적재는 PR #112(Draft)에 있고, 병합 뒤에도 `[pick]` 설정(영점 오프셋 · 녹화 자세)을 채워야 합니다. 노드 없이 흐름만 보려면 2-2의 가짜 세우기 서버를 씁니다.

## 0. 운영 화면으로 켜기

관제 PC의 운영 화면([운영 화면 사용 안내](운영_화면_사용_안내.md))에서 주행 관제를 켤 때 **고래밥(RL) 처리**를 고르면 1 · 2절의 설정 복사와 관제 인자를 화면이 대신합니다.

| 고르기 | 같은 명령 | 따로 할 일 |
|---|---|---|
| 목업 | 2-2와 같되 브리지 컨테이너의 비상정지 노드가 듣고 있음(`estop_stub` 아님, 화면 [비상정지]가 들음) | 없음(가짜 출고 팔이 교환 · 세우기) |
| 실물 | 2-1의 E(관제) | 실물 세우기 노드(2-1 D)를 따로 켭니다. 실물 망에서만 |

- 끔이 아니면 출고 팔(Phony)은 목업으로 잠깁니다. 출고 자리의 실물 팔 하나를 세우기 노드가 쓰기 때문이고, 바구니 교환은 사람이 합니다.
- 켜진 동안은 바꿀 수 없습니다. 운영을 바꿀 때는 3절 조건과 순서를 따르고, 2번(관제 끄기) · 5번(새 설정으로 켜기)을 운영 화면의 [정지] · [실행]으로 합니다.
- 비상정지 노드는 서비스 브리지 컨테이너가 함께 띄우므로 2-1의 C는 켜지 않습니다. 아래 호스트 명령 절차(2절)는 그대로입니다.

## 1. 켜기 (RL용 설정 만들기)

`stand_enabled`는 launch 인자가 아니라 관제 설정 파일의 값입니다. 기본 설정(`fleet_params.yaml`)과 실물 설정(`fleet_params_real.yaml`)은 모두 `false`이므로, 복사해서 그 줄만 바꿉니다.

```bash
# 가짜 Pode: fleet_params.yaml, 실물 Pode: fleet_params_real.yaml 을 복사
cp pc/fleet_core/fleet_core/data/fleet_params.yaml ~/fleet_params_rl.yaml
sed -i 's/^stand_enabled: false/stand_enabled: true/' ~/fleet_params_rl.yaml
grep '^stand_enabled' ~/fleet_params_rl.yaml      # stand_enabled: true
```

- 저장소의 설정 파일은 고치지 않습니다. 원본 설정이 바뀌면 복사본을 다시 만듭니다.
- 설정은 관제가 켜질 때 읽습니다. 켜져 있는 동안에는 운영을 바꾸지 않습니다(바꿀 때는 3절).
- 고래밥 재고는 실물 준비가 끝날 때까지 0으로 두고, 가짜 시스템 확인 때만 넣습니다. `service=ifp_test`는 지금 운영 DB 이름이기도 하므로([시험 모드 실행 안내](시험_모드_실행_안내.md) 0절) 브리지가 쓰는 DB를 확인하고 넣고, 확인이 끝나면 관리자 화면의 재고 반출([반출 등록])로 다시 0으로 둡니다.

  ```bash
  psql service=ifp_test -c "INSERT INTO stock_ledger (product_id, entry_type, change_qty, reason) SELECT product_id, 'INBOUND', 3, 'REGULAR' FROM product WHERE kind = 'box_blue'"
  ```

## 2. 실행 명령

터미널마다 먼저 통신 설정을 `source`합니다. 혼자 가짜 시스템을 돌릴 때는 `FLEET_DOMAIN_ID=<내 번호> FLEET_LOCAL=1 source tools/net/net_ds.sh`, 실물 망은 `source tools/net/net_ds.sh`입니다. 워크스페이스의 `install/setup.bash`도 `source`합니다.

### 2-1. 실물 세우기 노드와 함께

| 터미널 | 명령 |
|---|---|
| A 브리지(웹) | `~/venv/iponic/bin/python -m service_bridge.main --ros-args -p mode:=NORMAL -p estop_url:=http://localhost:8100/estop` (`IPONIC_DB_DSN`은 앞에서 `export`) |
| B central | `ros2 run central central` |
| C 비상정지 | `ros2 run estop estop_node` |
| D 세우기 노드 | `ros2 launch arm_stand_box stand_box.launch.py config_file:=<실물 설정>` (설정 · 가상환경은 [arm_stand_box README](../arm/arm_stand_box/README.md)) |
| E 관제 | 아래 |

```bash
ros2 launch iponic_bringup pc.launch.py use_fake:=true \
  fake_arms:="arm_left arm_right arm_ship" fake_stand_box:=false \
  params_file:=$HOME/fleet_params_rl.yaml \
  fake_central:=false bridge_stub:=false monitor:=false
```

- `fake_stand_box:=false`는 가짜 출고 팔의 `stand_box` · `stand_state`를 끕니다. 빠뜨리면 `/arm_ship/stand_box` 서버가 둘이 됩니다. 바구니 교환은 가짜 출고 팔이 그대로 맡습니다.
- 양팔이 실물이면 `fake_arms:="arm_ship"`으로 둡니다. 실물 Pode는 [pc.launch.py](../bringup/iponic_bringup/launch/pc.launch.py) 머리말의 실물 시험 인자(`use_sim_clock:=false fake_robots:=none` 등)를 더합니다.
- **실물 Phony 노드는 켜지 않습니다.** 세우기 노드와 같은 팔 · 잠금 파일을 씁니다.
- `fake_central:=false bridge_stub:=false`는 가짜 central과 브리지 대역을 끕니다. 진짜 브리지 · central과 함께 쓰지 않습니다.
- **비상정지 입력원은 하나만** 둡니다. 실물 팔 · Pode가 있으면 `estop_node`입니다. 처음 켜면 정지 상태일 수 있습니다(화면의 [장치 준비 완료]).
- **세우기 노드는 비상정지를 직접 받지 않습니다.** 관제가 세우기 액션을 취소해 멈추므로, 관제가 꺼졌거나 연결이 끊기면 [비상정지]가 출고 팔(세우기)에 닿지 않습니다.
- RL 운영에서는 비상정지 판의 출고 팔 줄이 "비상정지 보고 없음 · 현장에서 확인"으로 보이는 것이 정상입니다. 해제 뒤 출고 팔이 고장으로 남으면 판의 안내대로 팔을 HOME에 두고 [RL 바구니 준비]를 누릅니다. 락을 풀었다 잠가도 세우기 노드의 오류는 풀리지 않습니다.

### 2-2. 가짜 시스템만 (노드 없이 흐름 확인)

A · B는 2-1과 같되 `-p estop_url:=…`을 빼고, C · D는 띄우지 않습니다. 관제는 `fake_stand_box:=false`를 빼고(가짜 출고 팔이 세우기까지 맡음) `estop_stub:=true`를 더합니다. 이때 화면의 [비상정지]는 듣지 않습니다.

```bash
ros2 launch iponic_bringup pc.launch.py use_fake:=true params_file:=$HOME/fleet_params_rl.yaml \
  fake_central:=false bridge_stub:=false monitor:=false estop_stub:=true
```

### 2-3. 켠 뒤

1. 관리자 화면 `http://localhost:8000/admin/?account=<관리자 계정>`을 엽니다.
2. 서비스가 정지면 [작업 시작]을 누릅니다.
3. 팔이 HOME이고 RL 바구니가 빈 것을 확인한 뒤, 출고 팔 카드의 **[RL 바구니 준비]**를 누릅니다. 관제를 켤 때마다, 그리고 한 건을 실어 바구니를 비울 때마다 누릅니다.

## 3. 켜고 끄는 순서 (T-1 ~ T-4)

**아래가 모두 맞을 때만** 일반 운영과 RL 운영을 바꿉니다. 하나라도 아니면 끝날 때까지 기다립니다. 관제는 이 조건을 검사하지 않으므로 사람이 지킵니다.

| # | 조건 | 확인 방법 |
|---|---|---|
| T-1 | 운행이 멈춰 있고(`PAUSE`, [서비스 정지]) 진행 중인 운반 건이 없음. 관제를 다시 켜면 진행 중 건이 `HELD(FLEET_RESTART)`로 돌아옴 | 관리자 화면 |
| T-2 | 출고 팔이 하던 일이 없음: 교환(`swap_basket`) · `StandBox`(세우기 작업) 모두 진행 중 아님. 출고대에서 교환을 기다리는 Pode 없음 | 관리자 화면("담는 중"인 RL 건 없음), `/arm_ship/state`가 `IDLE`. 세우기 노드의 `stand_state`는 `IDLE`이 아니어도 됨(지금은 늘 `ERROR`, 머리 상자) |
| T-3 | 실물 팔이 HOME으로 확인되고 Pi의 `.hold`가 없음 | `ros2 run phony arm_home` |
| T-4 | 실물 팔이 상자 · 바구니를 쥐고 있지 않음 | 눈으로 확인 |

순서:

1. T-1 ~ T-4를 확인합니다.
2. 관제를 끕니다.
3. 지금 켜진 실물 팔 노드를 끄고(일반 → RL: Phony 노드, RL → 일반: 세우기 노드) **꺼졌는지 확인합니다**(프로세스 없음, `ros2 action list`에 그 노드의 액션 없음).
4. 다른 쪽 노드를 켭니다(일반 → RL: 세우기 노드, 가짜 출고 팔은 `fake_stand_box:=false`. RL → 일반: 실물 Phony 노드).
5. 관제를 새 설정으로 켭니다. RL 운영이면 [RL 바구니 준비]를 다시 누릅니다(재시작하면 바구니 상태를 모름).

## 4. 켜졌는지 확인

1. `ros2 topic echo /arm_ship/stand_state`: 1.5 s 안에 계속 오고 `state: IDLE`. 관제는 이보다 오래된 값은 없는 것으로 봅니다.
2. 관제 터미널에 설정 오류가 없고, 브리지의 `Hello 받음` 로그가 있습니다.
3. 고래밥 주문을 넣으면, 같은 주문의 일반 상품이 끝난 뒤 RL 건이 "접수됨"에서 **"담는 중"** 으로 넘어갑니다(RL 건은 "배정됨"을 거치지 않음). 성공하면 "출고됨"입니다.

"접수됨"에 머물면 6절을 봅니다.

## 5. 끄기 · 되돌리기

- 3절 순서로 RL → 일반으로 바꿉니다. 일반 운영은 `params_file:=`를 빼거나 `stand_enabled: false`인 설정으로 켜고, `fake_stand_box:=false`도 뺍니다.
- `stand_enabled: false`면 락 · 배차가 RL 기능이 없을 때와 같습니다.
- 아직 시작하지 않은 RL 운반 건은 "접수됨"으로 남고 마감을 막지 않습니다.
- "담기 일시 중지" · "주문 처리 보류"인 RL 건은 마감을 막고, 일반 운영에서는 다시 실을 수 없습니다. RL 운영에서 처리하고 바꿉니다(T-1).

## 6. 막혔을 때

**팔이 HOME 밖에 남았으면** 아래를 마치기 전에는 관리 버튼을 누르지 않습니다. 관제는 버튼만 보고 제한을 풀며, 버튼은 복구를 대신하지 않습니다.

1. **멈춤 확인과 주변 정리:** 팔이 멈춰 있는지 눈으로 확인하고, 팔 · RL 적재대 주변을 비웁니다. 세우기 노드는 비상정지를 받지 않으므로 팔에 다가가기 전에 전원 차단 위치에 사람이 섭니다.
2. **상자 정리:** 그리퍼에 상자가 있으면 빼서 작업대 시작 위치에 둡니다. 바구니 안 · 밖이 애매하면 바구니를 확인합니다.
3. **HOME 복귀 확인:** 팔을 HOME으로 옮기고 `ros2 run phony arm_home`으로 HOME을 확인합니다. 확인되면 Pi의 `.hold`가 풀려 교환 · 세우기가 다시 됩니다. `arm_home --move`(팔을 움직임)는 사람이 보면서만 씁니다.

### 6-1. 접수됨에서 넘어가지 않음

| 볼 것 | 할 일 |
|---|---|
| `stand_state`가 안 옴 | 세우기 노드가 켜졌는지, 통신 설정(도메인)이 같은지 |
| `state: ERROR` | `detail`을 봅니다. `PICK_LOAD_NOT_IMPLEMENTED` · `PICK_LOAD_NOT_READY`는 집기 · 적재 준비 전(`[pick]` 설정, 머리 상자 참고). `REAL_NOT_ALLOWED`는 설정의 `allow_real`, `HOLD_FILE`은 팔을 HOME으로 옮기고 `ros2 run phony arm_home`. 나머지는 [arm_stand_box README](../arm/arm_stand_box/README.md) |
| [RL 바구니 준비]를 안 누름, 또는 팔 막힘 | 팔 · 상자 · 바구니를 확인한 뒤 [RL 바구니 준비] |
| 서비스 정지 · 비상정지 | [작업 시작], [비상정지 해제] |
| 멈춤 · 보류인 다른 RL 건이 있음 | RL 건은 하나씩 처리합니다. 그 건을 먼저 끝냅니다 |
| 같은 주문의 일반 상품이 안 끝남 | 일반 운반 건을 먼저 끝냅니다 |

### 6-2. 알림이 뜸

| 화면의 알림 글 | 할 일 |
|---|---|
| "출고 팔이 HOME 밖에 멈췄을 수 있습니다. 팔과 고래밥 상자 · 바구니를 확인해 정리하고 팔을 HOME으로 옮긴 뒤 [RL 바구니 준비]를 누르세요." | 글대로 합니다. 팔이 HOME 밖에서 끝나면 다음 세우기가 막히고, 막힘은 [RL 바구니 준비]로 풉니다. 같은 RL 건이 남아 있으면 그 건 카드의 버튼으로도 풀립니다(멈춤: [담기 재개] · [보충 불가] · [강제 종료], 보류: [접수됨으로 되돌림], 다시 보내기를 기다리는 중: [강제 종료]) |
| "출고 팔이 고래밥을 싣지 못했습니다. 팔과 상자를 확인한 뒤 [접수됨으로 되돌림]으로 다시 받으세요." | 팔 · 상자를 확인하고(HOME 밖이면 HOME으로 옮김) 보류 카드의 [접수됨으로 되돌림]. 받아지면 막힘도 함께 풀립니다 |

- **담기 일시 중지**(인식 · 집기 · 세우기 실패): 팔을 HOME에, 상자를 작업대 시작 위치에 두고 [담기 재개]. 싣지 않으려면 [보충 불가].
- **비상정지 보류:** 해제한 뒤 팔 · 상자를 확인하고 [접수됨으로 되돌림].
- **강제 종료**([`abort_trip.py`](../pc/service_bridge/service_bridge/tools/abort_trip.py)): 도는 중 · 멈춤 · 다시 보내기를 기다리는 RL 건에 씁니다. 보류인 건은 [접수됨으로 되돌림]을 씁니다. 아직 시작하지 않은 접수됨 건에는 누를 버튼이 없고, RL 바구니가 준비되면 실립니다.
- 강제 종료가 "팔 답을 기다리는 중입니다. 잠시 뒤 보류로 바뀌면 [접수됨으로 되돌림]으로 처리하세요."로 거절되면, 시간 한도(360 s)로 취소를 보낸 상태입니다. 글대로 기다립니다.

## 7. 관리자 화면의 출고 팔 표시

**RL 운영 중 관리자 화면의 출고 팔 표시(락 · 상태)는 세우기 노드 기준**(`/arm_ship/stand_state`)입니다. 가짜 출고 팔의 값이 아닙니다. 1.5 s 넘게 값이 없으면 끊긴 것으로 보입니다.

출고 팔 카드의 오류 안내는 일반 운영과 고래밥(RL) 운영을 함께 적습니다. 고래밥 운영에서는 팔을 HOME에 두고 바구니를 비운 뒤 [RL 바구니 준비]를 누릅니다. 락을 풀었다 잠가도 세우기 노드의 오류는 풀리지 않습니다. [RL 바구니 준비]가 받아들여지면 그 전에 열린 "HOME 밖에 멈춤" 알림은 저절로 닫힙니다. 오류 · 끊김이면 6-1을 따릅니다. 카드의 상태 말은 `PICKING`처럼 번역 없이 보일 수 있습니다.

## 판 기록

| 날짜 | 판 | 내용 |
|---|---|---|
| 2026-12-28 | v0.3 | 0절: 컨테이너로 켤 때 비상정지 노드는 서비스 브리지 컨테이너에 있음(TT-185) |
| 2026-12-25 | v0.2 | 0절: 운영 화면의 고래밥(RL) 처리 고르기로 켜기 |
| 2026-12-24 | v0.1 | 처음 씀: RL용 설정, 실행 명령, 운영 전환 T-1 ~ T-4, 확인 · 되돌리기 · 막혔을 때 |
| 2026-12-25 | v0.2 | 상품 이름이 "고래밥"으로 바뀜(#127). 출고 팔 카드 오류 안내가 고래밥 운영도 함께 적고, [RL 바구니 준비]가 받아들여지면 그 전 "HOME 밖에 멈춤" 알림이 닫힘(보완 N-1 · N-2). 비상정지 해제 뒤 출고 팔 안내도 고래밥 경우를 적음 |
