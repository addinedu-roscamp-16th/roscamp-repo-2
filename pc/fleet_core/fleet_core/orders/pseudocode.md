# 주문 코어(OrderOrchestrator) 의사코드

주문 코어는 주문판을 받아 로봇에 주문을 하나씩 묶고, 채우기와 교환을 거쳐 결과를 보고한다.
길, 구역, 도킹은 교통 층이 맡고 팔 goal의 시간 초과와 재시도는 ArmJobs가 맡는다.
주문 코어는 입력 함수로만 듣고 `take_output()`으로만 말한다. 명령은 모두 `common/commands.py`에 있다.

동작 기준은 설계 v2.4(주문 보류, 2026-11-19)다. 2026-12-09(C-03)에 `resume_fill` · 뺀 수 이어받기 · 0개 인식 부족 재배정 대기 · `RECOGNITION_SHORT`를 더했다. 보고 상태 가운데 끝은 SHIPPED, PARTIAL, CANCELED 셋이다.
HELD는 끝이 아니다. 보류된 주문은 주문판에 남아 있는 동안 다시 배정하지 않는다.
- `ARM_FAULT` 보류: 주문이 로봇에 묶인 채로 운영자의 강제 출고나 치움을 기다린다.
- `ROBOT_FAULT` 보류: 주문은 로봇에서 이미 떨어졌다(로봇에서 떨어진 보류 `_detached`). 관리자 버튼은 보고만 낸다(5장 "떨어진 보류의 버튼"). 주문판에서 그 id가 빠질 때까지 보류로 남는다.
- 주문판에서 빠졌다가 같은 id로 다시 들어오면 보류 기록이 지워진 뒤라 새 주문처럼 배정될 수 있다. 되살린 보류 · 재배정 대기(`_revived`, 6장)는 예외로 주문판 정리에서 지우지 않는다.

이 문서는 v2.4의 목표 동작이다. 1차는 주문판 처리, 작업대 호출 · 배정, 채우기, 출고 이동, 교환, 끝 상태 · 진행 보고, contract 1.0 팔 보고(일시 중지 · 재시작 · 작업대 막힘 · 늦은 결과 무시), ArmFault 보류(HELD), 서비스 정지를 구현한다.
2026-12-02(PR-1)에 치움(`on_robot_removed`), 다시 투입(`on_robot_reinstated`), 강제 출고(`on_force_ship`, 팔 고장 보류만)를 더했다. 운반 건 명령(trip command)은 `contract.yaml` 0.9부터 `TripCommand`로 있고, 주문 쪽 입력 `on_trip_command`는 2026-12-08(C-04)에 더했다.
격리(`on_robot_isolated`)와 격리된 로봇의 늦은 결과(`ArmLate`) 수량 반영은 2026-12-10(C-02)에 더했다(5장 "격리" · "늦은 팔 결과"). 치움 · 격리로 생긴 Pode 장애(`ROBOT_FAULT`) 보류의 강제 출고도 같은 날(C-01 ② · C-02) 더했다.
아직 남은 2차: 격리되지 않은 로봇의 늦은 결과 수량(`ArmLate`는 무시, 늦은 `placed_confirmed`는 F-22).
- `on_force_ship`은 로봇에 묶인 보류(`ARM_FAULT`)와 로봇에서 떨어진 보류(`_detached`, 치움으로 생긴 `ROBOT_FAULT` 포함)를 받는다. 떨어진 보류에는 끝 보고만 낸다(2026-12-10, C-01 ② · C-02, 5장 "떨어진 보류의 버튼").
- 2026-12-08(C-04)에 재배정 대기(`_parked`, H-6 · U-02), 운반 건 명령 `on_trip_command`(`force_partial` · `abort_trip`)를 더했다. 5장의 "재배정 대기"와 "운반 건 명령" 줄이다. 재배정 대기 주문은 끝나지 않아 central 주문판에 남지만 `_waiting_orders`에서 빠져 다시 배정되지 않고, 주문판에서 id가 빠지면 `on_order_board`가 지운다(되살린 것은 빼고). fleet을 다시 켜면 브리지 목록(`on_recover`)으로 되살린다(2026-12-10, C-01 ②, 6장).

## 1. 바꾸면 안 되는 접점

| 구분 | 이름 |
|---|---|
| 생성 | `OrderOrchestrator(stations, params, robots, clock)`. stations에서 action이 FILL인 곳이 WORK, SWAP인 곳이 OUTBOUND |
| 입력 | `on_order_board(run_mode, orders)`, `on_dispatch_feedback(goal_id, robot_id, phase)`, `on_dispatch_result(goal_id, success, robot_id, reason="")`, `on_arm_report(report)`, `on_robot_removed(robot)`, `on_robot_reinstated(robot, basket)`, `on_robot_isolated(robot, reason)`, `on_force_ship(order_id) -> (accepted, reason)`, `on_manual_ship(robot) -> (accepted, reason, text)`, `on_dispatch_gate(reasons)`, `on_recover(board_ids, trips)`, `on_reset()`, `on_basket_checked(robot, basket)`, `on_report_applied(order_id, result)`, `step(robot)` |
| 출력 | `take_output()`: 쌓인 명령 목록을 주고 비운다 |
| 읽기 속성 | `service_paused`: 마지막 `run_mode`가 `PAUSE`이면 True, `RUN` · `STOP`이면 False |
| 조회 | `order_of(robot)`: 묶인 주문 id, 없으면 `""`. `bound_order_while_isolated(robot)`: 격리된 채 아직 묶인 주문 id, 없으면 `""`. `has_revived_hold(robot)`: 그 로봇이 원래 Pode인 되살린 보류가 남았는지. 둘 다 기록하지 않는 조회다. `robot_view(robot)`: `stage`, `basket`, `order`, `placed`. 모르는 로봇이면 `{}`. `shipped`: 내보낸 주문 수 |
| 내는 명령 | DispatchCmd, CancelDispatchCmd, ReleaseCmd, ArmFillCmd, ArmSwapCmd, ArmResetCmd, ReportOrderCmd(HELD일 때 `hold_reason`), RobotFaultCmd(출고 배차 재시도 한도 초과만), ManualShipReleaseCmd(수동 출고 끝 보고 승인 뒤, C-05), EventOut, 그리고 고장 처리용 ArmFailedCmd, ArmStopCmd, ArmDropCmd |
| 받는 팔 보고 | ArmDeclined, ArmFillResult, ArmSwapResult, ArmLost, ArmLate, ArmFault |

모르는 로봇 이름은 무시한다. 다만 열린 WORK 호출의 결과는 로봇과 상관없이 그 호출을 닫고 호출 수를 다시 맞춘다.

## 2. 로봇 한 대의 기록

| 칸 | 값 |
|---|---|
| stage | `""`(쉼), `FILLING`, `SWAPPING` |
| basket | 처음 `EMPTY`. 채운 뒤 `FULL`, 찬 바구니를 뺀 뒤 `NONE` |
| order | 묶인 주문: id, items, placed(담긴 수), missing(못 담은 수) |
| last_order_id | 마지막으로 묶은 주문 id. 교환 명령에 쓴다 |
| outbound_goal | 답을 기다리는 OUTBOUND 호출 id |
| dispatch_failures, dispatch_retry_at, dispatch_reason | OUTBOUND 호출 실패 횟수, 다시 보낼 시각, 마지막 실패 이유 |
| asked | 답을 기다리는 팔 작업 종류(`fill`, `swap`), 없으면 `""` |
| bound | 주문을 묶을 때마다 1씩 오르는 번호. 늦은 팔 결과가 같은 묶음인지 가린다 |
| isolated | 격리 이유, 아니면 `""` |
| held | 팔 고장으로 작업대에 붙잡혔으면 `ARM_FAULT`, 아니면 `""` |

코어 전체로는 아래를 둔다.
- 주문판 목록
- 최종 보고(SHIPPED, PARTIAL, CANCELED)한 주문 id 집합
- 로봇에 묶인 보류(`_holds`): 주문 id → (로봇, 사유 `ARM_FAULT`). 주문은 로봇의 `order`에 그대로 묶여 있다.
- 로봇에서 떨어진 보류(`_detached`): 주문 id → 원래 로봇, 사유(`ROBOT_FAULT`), 품목별 주문 · 담은 · 뺀 · `uncertain` 수(`orders/recovery.py`의 `_DetachedHold`). 로봇의 `order`에는 묶이지 않는다. 주문판에서 빠지면 지운다.
- 용량 초과를 이미 알린 주문 id 집합
- 열어 둔 WORK 호출 id 목록, 결과를 잃은 팔 작업 목록
호출 id는 코어 안의 일련번호다.

## 3. 단계별 흐름

1. 쉼
   - held인 로봇은 `step`에서 아무것도 하지 않는다(강제 출고나 치움을 기다림).
   - `step`에서 stage가 `""`이고, 격리가 아니고, 답을 기다리는 OUTBOUND 호출과 재시도 대기가 없을 때
     - basket이 `NONE`이고 주문이 없으면 빈 바구니를 받으러 `DispatchCmd(id, OUTBOUND, robot)`를 낸다(5단계와 같은 길).
     - 그 밖에는 아무것도 하지 않는다. 다음 일은 교통 층이 열린 호출에 이 로봇을 고를 때 온다.
2. 주문 묶음
   - `on_order_board(run_mode, orders)`: 주문판을 통째로 바꾼다.
     - 최종 보고 집합, 보류 목록(로봇에 묶인 것 · 로봇에서 떨어진 것), 용량 초과 집합은 새 주문판에 있는 id만 남긴다.
     - held 로봇의 주문이 주문판에서 빠지면 로봇의 주문만 비운다. 로봇은 계속 붙잡혀 있고 운영자의 치움으로 풀린다.
     - 품목 수 합이 `basket_capacity`(4)보다 큰 주문은 배정하지 않는다. ReportOrder는 보내지 않는다.
       처음 넘을 때 `EventOut(WARN, ORDER_OVER_CAPACITY, "O-xxx: N items exceed the basket capacity of 4")`를 한 번 낸다.
       그 id가 주문판에서 빠지거나 용량 안으로 줄면 기록을 지운다. 그 뒤 다시 넘으면 다시 낸다.
   - 대기 주문 = 주문판 순서대로, 아직 묶이지 않았고, 최종 보고도 보류도 아니고, 용량 안이고, RL 상품(`stand_kinds`)이 들지 않은 주문. 목록 순서가 곧 우선순위다.
   - 열린 호출 맞추기: 열린 호출 수가 대기 주문 수보다 적으면 로봇 이름 없는 `DispatchCmd(id, WORK)`를 더 내고,
     많으면 가장 나중에 연 것부터 `CancelDispatchCmd(id)`를 낸다.
   - 실제로 주문을 로봇에 묶는 때는 3단계가 끝난 뒤다. `on_dispatch_result`가 열린 호출의 id로 오면
     - 그 호출을 목록에서 뺀다.
     - 성공이고 아는 로봇이면: 대기 주문이 없으면 `ReleaseCmd(robot)`. 있으면 맨 앞 주문을 묶고 bound를 올리고
       stage를 `FILLING`으로 두고 `EventOut(INFO, ORDER_BOUND, 주문 id, robot)`을 낸다.
     - 성공이든 실패든 열린 호출을 다시 맞춘다. 실패한 호출은 새 호출로 다시 열린다.
   - 로봇 하나에는 주문 하나만 묶인다. 주문판에서 빠진 주문도 이미 묶였으면 끝까지 진행한다.
     예외: held 로봇의 주문은 주문판에서 빠지면 로봇에서 떼어 낸다(위 `on_order_board`).
3. WORK로 이동
   - 로봇 고르기, 이동, 도킹은 교통 층이 한다. 주문 코어는 결과만 기다린다.
   - `on_dispatch_feedback`의 phase가 `NO_ROBOT`이면 `EventOut(WARN, NO_ROBOT_AVAILABLE, "[대기 주문 id] wait and no robot can take them")`.
4. 채우기 (`step`, stage `FILLING`)
   - asked가 있으면 기다린다.
   - 남은 것 = items에서 placed와 missing을 뺀 것. 남은 것이 있으면 asked=`fill`, `ArmFillCmd(robot, WORK, 주문 id, 남은 것)`.
   - 진행 보고: 주문마다 첫 `ArmFillCmd`에서 `ReportTripCmd(FILLING)`을 한 번만 낸다(재요청에서는 다시 내지 않음). 담기 일시 중지는 `FILLING_PAUSE`, 찬 바구니를 싣고 출고로 갈 때는 `TRANSPORTING`을 낸다.
     `missing`은 실제로 못 담은 것(`order.missing`)만 싣고, 남은 상품을 `missing`으로 싣지 않는다.
   - 담은 수 판단(담은 것이 있는지 · 0개인지)은 늘 담은 수 + `uncertain`(+ 아직 placed에 안 옮긴 진행 수)으로 센다(C-01 설계 5-1). 쥐고 있던 상품은 바구니에 있을 수 있어 0개로 보지 않는다.
   - 남은 것이 없으면 마무리: `ArmResetCmd(robot)`, missing = items - placed, 그다음
     - 담은 수 + `uncertain`이 0이면 CANCELED 보고("nothing could be placed, missing ..."), stage `""`, `ReleaseCmd`.
     - 그 밖(다 담았거나 일부만 담았거나)이면 basket `FULL`, stage `""`, 5단계로 간다. 모자라도 늘 내보낸다.
       v2.4에는 `ship_partial`이 없다(팀 params의 `ship_partial`을 지울지는 주문 담당이 정한다).
   - 팔 답(`on_arm_report`):
     - ArmDeclined: asked를 비운다. 다음 `step`에서 다시 묻는다.
     - ArmFillResult: asked를 비우고 placed에 더한다. `uncertain`(쥐고 있던 상품)은 주문의 `uncertain`에 품목별로 더한다(보고에는 싣지 않음). 격리된 로봇이면 5절 "격리 뒤 판단"으로 간다.
       성공이면 missing = items - placed. 실패면 `ArmFailedCmd(robot)`.
       횟수 세기와 `arm_retry_wait_s` 대기는 ArmJobs가 한다. `move_retry_limit`을 넘거나 답이 없으면 ArmJobs가 ArmFault를 보낸다(5절).
5. OUTBOUND로 이동
   - `DispatchCmd(새 id, OUTBOUND, robot)`를 내고 outbound_goal에 둔다.
   - `on_dispatch_result`가 outbound_goal로 오면 outbound_goal을 비우고
     - 성공: stage `SWAPPING`, 실패 횟수 0.
     - 실패: 횟수 1 증가, 다시 보낼 시각 = 지금 + `dispatch_retry_wait_s`(2.0 s), 이유 저장.
   - `step`에서 다시 보낼 시각이 되면: 실패 횟수가 `dispatch_retry_limit`(3)보다 크면 `RobotFaultCmd`와
     `EventOut(ERROR, DISPATCH_FAILED)`만 내고 끝낸다. 아니면 `EventOut(WARN, DISPATCH_RETRY)`와 새 id로 다시 보낸다.
6. 교환 (`step`, stage `SWAPPING`)
   - asked가 있으면 기다린다. basket이 `EMPTY`면 stage `""`, `ReleaseCmd`.
   - 아니면 asked=`swap`, `ArmSwapCmd(robot, OUTBOUND, last_order_id, take_full=(basket이 FULL), put_empty=True)`.
   - ArmSwapResult(took_full, put_empty_done): asked를 비운 뒤 차례로
     - took_full이고 basket이 `FULL`이면 basket `NONE`, 7단계 보고.
     - 격리된 로봇이면 put_empty_done이고 basket이 `NONE`일 때 basket `EMPTY`로 두고, `ArmResetCmd` · `ReleaseCmd` 없이 5장 "격리 뒤 판단"으로 간다.
     - put_empty_done이고 basket이 `NONE`이면 basket `EMPTY`, `ArmResetCmd`, stage `""`, `ReleaseCmd`. 1단계로 간다.
     - 그 밖에는 `ArmFailedCmd(robot)`. 다음 `step`에서 남은 일만 다시 묻는다(이미 뺐으면 take_full=False).
     - 재시도 한도를 넘으면 ArmJobs가 ArmFault를 보낸다(5절).
7. 보고
   - shipped를 1 올리고 `ReportOrderCmd(주문 id, robot, 상태, placed, missing, "")`. missing이 있으면 `PARTIAL`, 없으면 `SHIPPED`.
   - 보고는 찬 바구니를 뺀 순간에 나간다. 빈 바구니 놓기는 그 뒤다.
   - 최종 보고(SHIPPED, PARTIAL, CANCELED)는 주문 id를 최종 보고 집합에 넣고, 보류 목록에서 빼고, 로봇의 주문과 held를 비운다.
     그 주문은 주문판에 남아 있어도 다시 하지 않는다.
   - HELD 보고는 `ReportOrderCmd(주문 id, robot, HELD, placed, missing, detail, hold_reason)`이다.
     missing = items - placed. 주문 id를 보류 목록에 넣는다. HELD 뒤에도 같은 주문의 최종 보고가 한 번 더 나갈 수 있다.

## 4. 운행 모드

- 서비스 정지(`PAUSE`, 설계 4.8, 회의 정리 2026-11-27 8번): 이미 묶인 주문은 채우기, 출고 이동, 교환, 끝 상태 보고까지 그대로 진행한다. OUTBOUND 재시도도 한다.
  새 일은 막는다. 열린 WORK 호출은 0으로 맞추고(열린 것은 `CancelDispatchCmd`), 그 사이 성공한 WORK 호출 결과가 와도 묶지 않고 `ReleaseCmd`를 낸다.
  바구니 없는 쉬는 로봇이 빈 바구니를 받으러 가는 것도 하지 않는다. `RUN`으로 돌아오면 열린 호출을 다시 맞춘다.
- 모드의 효과는 바깥에서 난다. FleetManager는 교통 층이 `RUN`이고 모든 로봇이 지도 위 위치를 보고했을 때만, 일할 수 있는 로봇마다
  `step` → 교통 `step` → `step` 순서로 부른다. `STOP`에서는 `step`이 불리지 않고, `PAUSE`에서는 주문 코어에 `service_paused`가 있어 불린다(`FleetManager.tick`).
- `STOP`으로 바뀌면 ArmJobs가 진행 중인 팔 goal을 취소한다. 이렇게 취소된 결과는 시도로 세지 않고, `RUN`이 오면 다시 묻는다.
- 주문판 검사는 FleetManager가 한다. 모드가 틀리면 주문판 전체를 버리고, 주문이 틀리면 모드만 받고 주문은 앞의 것을 쓴다.
- 배정 닫힘(`reasons`가 비어 있지 않음): 정지와 같이 열린 WORK 호출을 0으로 맞추고 닿은 Pode는 묶지 않고 놓는다. 열리면 다시 맞춘다. `recovery` · `mode_switch`가 있으면 `on_force_ship` · `on_trip_command` · `on_manual_ship`은 `NOT_READY`(Q-17).

## 5. 고장 처리

- 이동 실패 재시도: OUTBOUND 호출 실패는 5단계대로 다시 보낸다. 이동 goal 자체의 재시도는 교통 층의 일이다.
- 로봇 치움 `on_robot_removed(robot)` (운영자의 구역 풀기가 받아들여졌을 때):
  1. 격리 표시와 이 로봇의 결과를 잃은 작업 기록(`_lost`)을 지운다. asked가 있으면 `ArmDropCmd(robot, False, 주문 id, bound)`를 내고 asked를 비운다.
     기다리던 팔 작업은 버리고, 그때까지 담은 것으로 판단한다.
  2. 주문이 묶여 있고 담은 것 + `uncertain`이 있으면 HELD(`ROBOT_FAULT`, "robot cleared") 보고를 하고 로봇의 주문을 비운다. 다시 배정하지 않는다. 주문은 로봇에서 떨어진 보류(`_detached`)로 품목별 수와 함께 남긴다(로봇에 묶인 보류 `_holds`에서는 뺀다).
  3. 주문이 묶여 있고 담은 것 + `uncertain`이 없으면 `EventOut(INFO, ORDER_REQUEUED, ...)`을 내고 주문을 놓는다. 대기 주문으로 돌아간다.
  4. held, stage `""`, outbound_goal과 OUTBOUND 실패 기록을 지우고 열린 호출을 다시 맞춘다. basket은 그대로 둔다.
- 격리 `on_robot_isolated(robot, reason)` (교통 층이 주행 고장이나 무응답으로 격리하면 온다. 팔 고장으로는 오지 않는다):
  1. 모르는 로봇이면 끝. 수동 출고 대기를 지우고 isolated에 이유를 적는다.
  2. 주문이 묶여 있지 않으면 주문을 다시 처리하지 않는다(치움 · 앞선 격리 판단이 이미 처리함, C-02 8번). asked가 있으면 `ArmDropCmd(robot, True, "", bound)`를 내고 asked를 비운 뒤 끝낸다. basket · stage는 그대로 둔다.
  3. 교환을 묻는 중이면 `ArmStopCmd(robot)`만 내고 교환 답을 기다린다.
  4. 채우기를 묻는 중이면 채우기 결과를 기다린다.
  5. 그 밖에 asked가 있으면(`paused` · `resume_wait`) `ArmDropCmd(robot, True, 주문 id, bound)`를 내고 asked를 비운다.
  6. 그다음 "격리 뒤 판단"의 조건을 따진다(조건이 안 맞으면 기다림).
- 격리 뒤 판단(`_judge_isolated`):
  - 조건: 격리됐고, asked가 없고, 결과를 잃은 작업(`_lost`) 가운데 이 로봇 · 지금 주문 id · 지금 bound인 것이 없다. 안 맞으면 기다린다.
  - 들어오는 곳: 격리 입력, 격리된 로봇의 팔 답, 늦은 결과(`ArmLate`). 격리된 로봇의 팔 답은 보통 갈래(성공 · 실패 · `ArmFailedCmd` · `RECOGNITION_SHORT` · HELD 보고)로 가지 않는다.
    - ArmFillResult(asked `fill`일 때만): placed · uncertain에 더하고 progress와 asked를 비운다.
    - ArmSwapResult: asked를 비운다. took_full이고 basket이 `FULL`이면 basket `NONE`과 7단계 끝 보고, put_empty_done이고 basket이 `NONE`이면 `EMPTY`. `ArmResetCmd` · `ReleaseCmd`는 내지 않는다.
    - ArmFault · ArmDeclined: asked를 비운다. held를 두지 않고 HELD 보고도 내지 않는다.
    - ArmLost: 치움 · 격리로 버린 것(cleared)이면 무시. 아니면 asked를 비우고 잃은 작업으로 적는다(그 늦은 결과를 기다리게 됨).
    - ArmFillPlaced(팔 재시작, asked `fill`일 때만): placed에 더하고 progress와 asked를 비운다. 쥔 상품의 행방을 모르면(`held`) 로봇에 묶인 보류(`_holds`, `ARM_FAULT`)로 적어 담은 것이 0이어도 보류로 가게 하고, 아니면 ArmJobs의 [복구] 대기를 버리게 `ArmDropCmd(robot, True, 주문 id, bound)`를 낸다(최종 리뷰 I1. 무시하면 asked `fill`이 남아 판단이 끝없이 기다림).
    - ArmFillPaused · ArmFillResumed는 무시한다. 진행(ArmFillProgress)은 보통 길이다.
  - 주문이 있으면 progress를 placed로 옮긴 뒤
    - 그 id가 이미 로봇에서 떨어진 보류(`_detached`, 답을 기다리는 버튼 보고 포함)면 보고를 다시 내지 않는다.
    - 이미 로봇에 묶인 보류(`_holds`, `ARM_FAULT`)면 담은 수와 상관없이 사유만 바꾼다: `_holds`에서 빼 떨어진 보류(`ROBOT_FAULT`)로 옮기고 HELD(`ROBOT_FAULT`, "robot isolated: 이유", missing = 주문 − 담음) 보고.
    - 아니고 담은 것 + `uncertain`이 있으면 같은 HELD 보고와 떨어진 보류. 되돌리지 않는다.
    - 아니면 `EventOut(INFO, ORDER_REQUEUED, "id: robot was isolated (이유)", robot, trip_id=id)`, 확정된 뺀 수가 있으면 `_carry_missing`에 두고 로봇 없는 `ReportTrip(RECEIVED, 뺀 수)`. 대기 주문으로 돌아간다.
    - 로봇의 주문을 비운다.
  - 주문 유무와 상관없이 held를 지우고 basket `NONE`, stage `""`, OUTBOUND 기록을 지우고 열린 호출을 다시 맞춘다.
  - 격리된 로봇은 묶을 자격이 없고(`_can_bind`) 빈 바구니를 받으러 가지도 않는다(1단계). 묶인 보류의 `on_force_ship`도 `NOT_HELD`이고, `on_trip_command`(판단을 기다리는 동안 묶인 건) · `on_manual_ship`은 `ORDER_STATE`로 거절한다(복구 중 `NOT_READY` 검사가 먼저). [다시 투입]으로 풀린다. 다만 판단을 기다리며 주문이 묶여 있는 동안은 [다시 투입]도 `ORDER_STATE`로 거절되므로 [치움]으로 먼저 판단한다(최종 리뷰 I2).
- 팔 고장 ArmFault(robot, kind, server, reason) (ArmJobs가 재시도 한도를 넘거나 답이 없을 때 보낸다):
  - 교통 층에는 알리지 않는다. 그래서 Pode는 격리되지 않고 사용 가능 상태로 작업대 구역을 잡고 있다.
  - asked를 비운다. 이미 격리된 로봇이면 held 없이 "격리 뒤 판단"의 조건을 따진다(남은 작업이 있으면 기다린다).
  - 아니면 held = `ARM_FAULT`. 주문이 있으면 HELD(`ARM_FAULT`, reason) 보고를 한다. 주문은 로봇에 묶인 채로 둔다.
  - 출고 보고 뒤 빈 바구니를 넣다가 고장 나면 주문이 없으므로 Pode만 붙잡는다.
- 강제 출고 `on_force_ship(order_id) -> (accepted, reason)` (운영자가 `/fleet/force_ship`을 부르면 manager를 거쳐 온다):
  - 로봇에서 떨어진 보류(`_detached`)면 아래 "떨어진 보류의 버튼"의 `force_ship` 줄로 간다.
  - 보류 목록에 없으면 거절. 주문판이나 로봇에 있는 주문이면 `NOT_HELD`, 없으면 `UNKNOWN_ORDER`.
  - 로봇이 격리됐거나, held가 아니거나, 그 주문이 더는 로봇에 없거나, stage가 FILLING·SWAPPING이 아니면 `NOT_HELD`로 거절한다.
  - 받아들이면 보류 목록에서 빼고 held를 지운다.
    - FILLING이고 담은 것(담은 수 + `uncertain`)이 없으면 아무것도 바꾸지 않고 `ORDER_STATE`(`FORCE_NOT_HELD`)로 거절하며 보류를 그대로 둔다(2026-12-08, C-04 P1-3. 관리자 0개는 바구니 · 쥔 상품 확인 창이 있는 `force_partial`의 재배정 대기로 모음. 그 전에는 취소(`OPERATOR_ABORT`, Q-27 2026-12-05)였고, 더 전에는 `ReportTrip(RECEIVED)`로 접수됨으로 되돌렸음, Q-03).
    - FILLING이고 담은 것이 있으면 4단계 마무리를 하고 출고로 간다(5단계).
    - SWAPPING이면 `ArmResetCmd(robot)`. 다음 `step`에서 교환을 다시 묻는다.
  - 돌려주는 값은 `(True, "")` 또는 `(False, 사유)`. 사유 상수는 commands의 `FORCE_*`다.
- 떨어진 보류의 버튼 (`_detached`에 있는 건, 설계 C-01 5-1 · 5-2 4 · 6 · 9번, `orders/recovery.py`의 `_detached_command`):
  - 보고만 낸다. `_finish_fill` · `_start_outbound` · `ArmResetCmd` · `ReleaseCmd` · `DispatchCmd`를 내지 않는다(떼어 낸 뒤에는 바구니 · 팔 상태를 모름). 바구니 실물은 관리자가 처리하고 Pode는 [다시 투입]으로 푼다.
  - 주문 코어는 보류 직전 상태를 모르므로 담은 수 `n = 담은 수 + uncertain`만 본다.

    | 명령 | 받는 때 | 내는 것 | 답을 기다리는 상태(`pending`) |
    |---|---|---|---|
    | `force_ship` | `n >= 1` | `ReportOrderCmd(id, 원래 로봇, 남은 것(주문 − 담음) 없으면 SHIPPED 아니면 PARTIAL, 담음, 주문 − 담음, "force_ship")`, 끝 사유 없음 | 그 상태 |
    | `force_partial` | `n >= 1` | `ReportOrderCmd(id, 원래 로봇, PARTIAL, 담음, 주문 − 담음, "force_partial", 끝 사유 FORCED_PARTIAL)` | `PARTIAL` |
    | `requeue_trip` | `n == 0` | 로봇 없는 `ReportTrip(RECEIVED, 확정된 뺀 수)` | `RECEIVED` |

  - 표와 맞지 않거나 이미 답을 기다리는 중(`pending`이 있음, 두 번 누름 · 재전송)이면 `ORDER_STATE`로 거절하고 아무것도 내지 않는다.
  - `requeue_trip`은 떨어진 보류만 받는다. 그 밖에 주문판 · 로봇 · 로봇에 묶인 보류 · 재배정 대기에 있는 건은 `ORDER_STATE`, 모르는 건은 `NOT_FOUND`.
  - 풀리는 때(`on_report_applied`가 맨 앞에서 `_detached_applied`를 부름): 버튼이 낸 보고의 답이 오면 `_detached`에서 빼고 `_revived`에서도 뺀다. 끝 보고였으면 최종 집합에 넣고 SHIPPED · PARTIAL이면 `shipped`를 올린다. RECEIVED였으면 확정된 뺀 수를 `_carry_missing`에 두어 다시 묶일 때 이어 간다. 그 뒤 호출을 다시 맞춘다(다시 배정).
    - 되살린 보류(`_revived`)는 답이 `APPLIED` · `DUPLICATE`일 때만 푼다. `LATE_REPORT`(빈 값 포함)면 보류를 그대로 두고 최종 집합에 넣지 않으며 `pending`만 비워 다시 누를 수 있게 한다(5-2 6번).
    - 치움 · 격리 보류(되살린 것 아님)는 어느 답이든 푼다(C-05 수동 출고와 같은 규칙).
    - `report_queue.take_applied`는 끝 보고와 RECEIVED 보고의 답을 넘긴다. HELD · 진행 보고는 넘기지 않는다.
- 운반 건 명령 `on_trip_command(command, trip_id, mark_missing) -> (accepted, code, why)` (`/fleet/force_partial` · `/fleet/abort_trip` · `/fleet/resume_fill` · `/fleet/requeue_trip`. 다른 이름은 `NOT_IMPLEMENTED`):
  - `force_partial` · `requeue_trip`이고 떨어진 보류(`_detached`)면 위 "떨어진 보류의 버튼"으로 간다.
  - `abort_trip`이고 재배정 대기 목록에 있으면 `_cancel_parked`: 로봇이 없으므로 `ArmResetCmd` · `ReleaseCmd` 없이 `ReportOrderCmd(CANCELED, 끝 사유 OPERATOR_ABORT)`만 내고 최종 집합에 넣는다. 받아들인다.
  - 그 밖에는 이 주문을 묶은 로봇을 찾는다. 없으면 주문판에 있으면 `ORDER_STATE`, 아니면 `UNKNOWN_ORDER`. 재배정 대기 건의 `force_partial`도 여기서 로봇이 없어 `ORDER_STATE`로 거절된다.
  - 보류(`ARM_FAULT`)이고 교환 중이면 팔만 `ArmResetCmd`하고 다음 `step`에서 교환을 다시 묻는다. 끝은 담은 수와 상관없이 일부 출고(`force_partial`은 `FORCED_PARTIAL`, `abort_trip`은 `OPERATOR_ABORT`).
  - 보류(`ARM_FAULT`)이고 담는 중이거나, 팔 상태 모름으로 담기 결과가 오지 않는 중이면(`ArmDropCmd`로 버리고 진행 보고가 말한 만큼으로) 담는 중 마무리(`_end_fill_by_command`):
    - `abort_trip`: 담은 것이 있으면 일부 출고(`OPERATOR_ABORT`), 0개면 취소(`CANCELED`, `OPERATOR_ABORT`).
    - `force_partial`: 담은 것이 있으면 일부 출고(`FORCED_PARTIAL`), 0개면 재배정 대기(`_park`).
  - 그 밖의 상태는 `ORDER_STATE`로 거절한다. 재시작 뒤 되살린 보류(`FLEET_RESTART` 포함)는 `_detached`라 위 "떨어진 보류의 버튼"으로 간다(6장).
  - `resume_fill`([담기 재개] · [보충 불가], C-03)은 두 갈래다. 둘 다 `mark_missing`(관리자가 못 담는다고 표시한 수)을 확정된 뺀 수 `b.missing`에 더한다.
    - 재배정 대기 건: `_parked`에서 꺼내 뺀 수를 `_carry_missing[주문 id]`에 두고, 로봇 없는 `ReportTrip(RECEIVED, 뺀 수)`로 접수됨에 되돌린다. 다음에 어느 Pode에 묶여도 `_bind`가 `_carry_missing`을 새 `_Bound.missing`으로 이어받아 줄인 수만 요청한다. 다 뺐으면 끝 보고만 낸다(로봇 명령 없음).
    - Pode 작업대 대기(`asked == paused`) 건: `asked`를 비우고, 남은 것이 있으면 `ArmResetCmd(robot)`를 내 다음 `step`이 줄인 수만 새 담기 목표로 묻게 하며 운반 건 FILLING을 보고한다(막힘 표시 `r.blocked`는 `ArmResetCmd`로만 지워지므로 이 명령이 꼭 필요하다. 없으면 `ArmDeclined`가 되풀이된다). 남은 것이 없으면 `_finish_fill`로 간다(담은 것 1개 이상이면 `PARTIAL` 출고, 0개면 취소하고 Pode를 풂).
    - `asked == resume`(팔 재시작 대기)이면 `ORDER_STATE`("팔 재시작 뒤 [복구]를 먼저 누르세요"). 담는 중 · 보류 · 배정 전(주문판에만 있음) 건은 `ORDER_STATE`, 모르는 주문 · 끝나서 주문판에서 빠진 주문은 `NOT_FOUND`. 뺀 수가 모르는 상품이거나 0 이하이거나 남은 수(주문 − 담음 − 뺌)보다 크면 상태를 바꾸기 전에 `INVALID_REQUEST`(`REJECT_INVALID_REQUEST`)로 거절한다.
    - 다 뺀 재배정 대기 건은 끝 사유 없이 `CANCELED`로 끝낸다(`report_queue`가 `NOTHING_TO_FILL`로 채움).
    - 첫 담기 전에 치운 다시 묶인 Pode(`on_robot_removed`, 담은 것 0개)도 `b.missing`을 `_carry_missing`에 되돌리고 접수됨 보고에 싣는다.
  - 재배정 대기 `_park(robot, reason=HOLD_ARM_FAULT)`의 사유 기본값은 `ARM_FAULT`이고, 0개 인식 부족에서는 `RECOGNITION_ERROR`를 싣는다. 보고의 missing은 `b.missing`이며 기록(`_parked`)에 남아 꺼낼 때 이어진다. 작업대 대기에서 온 길이라 `asked`도 비운다.
  - 담기 실패 결과(`ArmFillResult`)의 `reason == RECOGNITION_ERROR`이면 `EventOut(WARN, RECOGNITION_SHORT, "주문 id: need 품목=수 …, short 품목=수 …", robot)`을 낸다(품목 이름순, 0개 · 1개 이상 모두). need는 담기 요청 때 `b.asked_items`에 둔 `_remaining` 값, short는 결과의 `missing`이다. 이 수는 확정된 뺀 수가 아니라 `b.missing`에 넣지 않는다.
  - `ArmFillPaused`의 사유가 `RECOGNITION_ERROR`이고 담은 합계(placed + progress + `uncertain`)가 0이면 `_park(robot, RECOGNITION_ERROR)`(`ArmResetCmd`, 로봇 없는 `FILLING_PAUSE`, `ReleaseCmd`). 1개 이상이거나 다른 사유면 `asked = paused`와 `FILLING_PAUSE` 보고(Pode 작업대 대기)다.
  - 모든 운반 건 보고(FILLING · FILLING_PAUSE · RECEIVED · TRANSPORTING 등)가 확정된 뺀 수 `b.missing`을 `missing`으로 싣는다.
  - 재배정 대기 `_park(robot, reason)`(H-6): `ArmResetCmd(robot)`, 로봇 없는 `ReportTrip(FILLING_PAUSE, 담은 수, 사유 reason)`(기본 `ARM_FAULT`, 0개 인식 부족은 `RECOGNITION_ERROR`), 주문을 `_parked`로 옮기고 보류 기록 · 로봇의 주문 · stage를 비운 뒤 `ReleaseCmd(robot)`로 Pode를 푼다. 주문은 끝나지 않았으므로 최종 집합에 넣지 않는다. 접수됨으로 되돌리지 않아 같은 Pode에 바로 다시 묶이지 않는다(12-04 R-2). 브리지는 이 보고의 `HELD → FILLING_PAUSE`를 로봇 빈 값일 때만 받는다(`transitions.rejection`, SB-03).
- 다시 투입 `on_robot_reinstated(robot, basket)`: 로봇 기록을 새로 만들고 basket(`EMPTY` 또는 `NONE`)을 넣는다.
  `ArmResetCmd(robot, forget=True)`. basket이 `NONE`이면 1단계대로 빈 바구니를 받으러 간다.
  격리된 채 주문이 아직 묶여 있으면(`bound_order_while_isolated`, 격리 뒤 판단이 팔 답 · 늦은 결과를 기다림) `FleetManager.reinstate`가 `ORDER_STATE`로 거절하고 이 입력을 부르지 않는다. 먼저 [치움]으로 판단한다(최종 리뷰 I2, 그대로 부르면 주문이 보고 없이 다른 Pode에 묶임).
- 늦은 팔 결과:
  1. 치움 · 격리로 버린 것(cleared)이 아닌 ArmLost가 주문이 묶인 로봇에 오면 goal id별로 잃은 작업을 적는다(`_lost[goal] = (로봇, 주문 id, bound)`). asked는 위 ArmLost 줄대로 비운다.
     로봇 치움 · 다시 투입은 그 로봇 것을, 리셋은 전부를 지운다.
  2. ArmLate(goal id, 종류)가 오면 그 잃은 작업을 한 번만 꺼낸다. 없으면 무시한다.
  3. 로봇이 격리되지 않았으면 꺼내기만 하고 무시한다(수량 반영 없음, F-22 범위 밖).
  4. 격리됐고 주문 id와 bound가 지금도 같으면 채우기는 placed · uncertain에 더한다. 교환은 took_full이고 basket이 `FULL`일 때 7단계 끝 보고를 하고 basket을 `EMPTY`(빈 바구니도 놓음) 또는 `NONE`으로 둔다.
     그다음 `EventOut(WARN, ARM_LATE_RESULT, ..., trip_id=주문 id)`을 내고 "격리 뒤 판단"의 조건을 따진다. 주문 id나 bound가 다르면 무시한다.
  5. 늦은 결과로는 `ReleaseCmd`를 내지 않는다.

## 6. 재시작 · 모드 전환 복구

설계 C-01 4-1 · 5-2 2 · 3번(2026-12-10, C-01 ②). 몸통은 `orders/recovery.py`다. 입력은 넷이다. `set_dispatch_gate` · `recover_trips` · `reset_orders`는 `FleetManager._input`을 거쳐 기록 · 재생되고, `on_basket_checked`는 기록되는 `reinstate` 안에서 불러(PR 3) 따로 공개 입력을 두지 않는다. 조회 `has_revived_hold`만 기록하지 않는다. 매니저는 `recover_trips`에서 `recover_problem`으로 모양을 검사해 틀리면 `INPUT_REJECTED`로 거절한다.

- 배정 열림 `on_dispatch_gate(reasons)`(`DispatchGate`): 이유(`mode` · `recovery` · `mode_switch`)가 하나라도 있으면 열린 WORK 호출을 거두고 새로 열지 않는다. 복구 중(`recovery` · `mode_switch`)에는 관리자 버튼이 `NOT_READY`. 비면 한 번 다시 맞춘다.
- 되살리기 `on_recover(board_ids, trips)`(`RecoverTrips`, `trips`는 브리지 열린 운반 건 목록 `OpenTripIn`):
  - 버튼 보고의 답을 기다리는 떨어진 보류(`_detached`에 있고 `pending`이 있음)와 같은 id면 덮어쓰지 않고 `EventOut(WARN, INPUT_REJECTED, ..., trip_id=id)`만 낸다(답이 와야 풀림).
  - `HELD`: 사유와 상관없이 되살린 보류. `_detached[id] = (원래 로봇, 사유, 주문 · 담은 · 뺀 수)`, `_revived`에 넣는다. Pode 기록(`rec.order`)에는 묶지 않는다(원래 로봇은 보고와 [다시 투입] 검사에만 씀).
  - `FILLING_PAUSE`이고 로봇이 없음: 재배정 대기로 되살린다. `_parked[id] = _Bound(id, 주문, 담은, 뺀 수)`, `_revived`에 넣는다.
  - `RECEIVED`: 뺀 수가 있으면 `_carry_missing[id]`에 두어 다음 배정 보고(`_bind`)에 이어 간다. 없으면 아무것도 안 한다(주문판으로 다시 묶임).
  - 그 밖(로봇 있는 `FILLING_PAUSE` 포함): `EventOut(WARN, INPUT_REJECTED, "recover: id 상태 skipped, ...", trip_id=id)`만 낸다. 브리지 Hello가 이미 바꿔 놓았어야 하는 상태다.
  - F-1 판정: `board_ids`(판정용 주문판의 id)에 있고 `trips`에 없는 id는 이미 끝난 것으로 보고 최종 집합에 넣는다. `board_ids`에 없는 id는 아무것도 하지 않는다(판정 뒤 처음 보이면 새 주문).
  - 끝에 호출을 다시 맞춘다.
- 되살린 보류 · 재배정 대기의 수명: `on_order_board`의 주문판 정리와 뗀다. 주문판이 늦거나 한 번 비어 와도 `_revived`에 있는 id는 `_detached` · `_parked`에서 지우지 않는다(지우면 다시 들어올 때 새 주문으로 다른 Pode에 묶임). 푸는 때는 5장 "떨어진 보류의 버튼"의 풀리는 때(`APPLIED` · `DUPLICATE`만, `LATE_REPORT`면 유지)와, 재배정 대기를 꺼내는 `resume_fill` · `abort_trip`이다. 꺼낼 때 `_revived`에서도 뺀다.
- 되살린 보류 조회 `has_revived_hold(robot)`: `_revived`에 있는 `_detached` 가운데 원래 로봇이 `robot`인 것이 있는지. 매니저의 [다시 투입] 검사가 쓴다.
- 바구니 확인 `on_basket_checked(robot, basket)`(`BasketChecked`): 확인 대기 Pode의 [다시 투입] 안에서 매니저가 부른다. 아는 로봇이고 basket이 `EMPTY` · `NONE`이면 `rec.basket`에 넣는다. 그 밖은 무시. 출력 없음(`NONE`이면 다음 `step`이 1단계대로 빈 바구니를 받으러 감).
- 리셋 `on_reset()`(`ResetOrders`, 모드 전환): `_holds` · `_detached` · `_revived` · `_parked` · 최종 집합 · `_last_final` · `_carry_missing` · 결과를 잃은 작업(`_lost`)을 비운다. 로봇마다 묶인 주문 · held · asked를 비우고 stage가 FILLING이면 `""`로 돌린다. 팔 작업도 버린다: asked가 fill · paused · resume_wait이면 먼저 `ArmDropCmd(robot, False, 주문 id, bound)`(목표 취소 · 늦은 결과 무시 · [복구] 대기 지움)를 내고, 그 로봇과 held · FILLING이던 로봇에 `ArmResetCmd(robot)`(팔 막힘 · 재시도 수 · 교환 고장 표시 `swap_failed` 지움, [강제 출고]의 교환 고장 갈래와 같음)를 낸다. asked swap(교환 중)은 지우지 않고 결과를 기다린다(2026-12-11, C-01 ⑤ 최종 리뷰 I1). basket · bound · SWAPPING · outbound_goal · 수동 출고(`_manual`) · 주문판은 둔다. 새 DB의 값은 뒤이은 `on_recover`가 다시 채운다. 끝에 호출을 다시 맞춘다.

## 7. 구현 확인

1. 가짜 central과 가짜 로봇, 가짜 팔로 `real_two_orders`를 띄운다. 이 시나리오에는 pode1, pode2만 있어 로봇 목록을 맞춘다.
   `ros2 launch iponic_bringup pc.launch.py use_fake:=true scenario:=real_two_orders map_file:=v7 robots:="pode1 pode2" fake_robots:="pode1 pode2"`
2. 주문 R-001부터 R-004까지 네 건이 20 s 간격으로 들어온다. `ros2 topic echo /central/events`에서
   `ORDER_SHIPPED` 네 건이 나오면 된다. `ORDER_PARTIAL`, `ORDER_HELD`는 0건이어야 한다.
3. 보류와 강제 출고를 확인하려면 가짜 central부터 v2.4에 맞춰야 한다.
   - 지금 팀의 가짜 central은 CANCELED를 거절하고 HELD를 끝으로 본다.
   - 개인 레포의 `arm_fault` 시나리오가 예다: HELD(ARM_FAULT) 뒤 force_ship이 오면 PARTIAL로 끝난다.
