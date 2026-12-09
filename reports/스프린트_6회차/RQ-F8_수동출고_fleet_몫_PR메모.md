# RQ-F8 [수동 출고 완료] fleet 몫 — PR 설명용 메모

요청서 9판(2026-12-07, Downloads 판) RQ-F8 · 사람용 F-15 · F-21 기준. 인터페이스(contract 1.7 `/fleet/manual_ship` · 사건 `MANUAL_SHIP_DONE`)는 그대로 쓴다.

## fleet이 하는 일 (이 PR)

| 단계 | 자리 | 내용 |
|---|---|---|
| 받기 | `fleet_manager_node.py` `_on_manual_ship` | `/fleet/manual_ship`(RobotCommand). `AdminCommands.local`로 같은 `request_id`는 처음 답 그대로(IR-20 · IR-21). `ReportCommand`에는 접수 판단(ACCEPTED · REJECTED와 사유)만 싣는다(F-21). |
| 판단 | `FleetManager.on_manual_ship(robot)` (기록 · 재생 입력) | 모르는 로봇 → `UNKNOWN_TARGET`. 주문 쪽 `on_manual_ship`이 없으면 → `NOT_IMPLEMENTED`. 출고 도크 · 출고 대기 자리(OUTBOUND의 dock · queue 노드)에 없으면 → `ORDER_STATE`. 출고 팔이 ERROR도 락 풀림도 아니고 그 Pode의 교환 실패(SWAP_FAILED, `ArmFault` kind SWAP)도 없으면 → `NOT_READY`. 이미 수동 출고 중이면 → `NOT_READY`. |
| 넘기기 | `orchestrator.on_manual_ship(robot)` | 조건이 맞으면 주문 코어에 넘긴다. 주문 코어가 거절하면 그 답을 그대로 돌려주고 아무것도 멈추지 않는다. |
| 교환 멈춤 | `ArmJobs.stop_swap` | 그 Pode의 새 교환 · 재시도를 막고, 진행 중 교환 목표는 취소한다. 그 목표의 결과(취소 포함)는 주문 코어에 넘기지 않고 버린다(`ARM_LATE_RESULT`). 결과 · 취소 확인이 올 때까지 시간 초과 · 팔 ERROR로 끝내지 않고 기다린다. 받기 전에 팔 ERROR · 무응답으로 놓은 교환 목표도 취소를 다시 보내고 그 결과를 기다린다. 출고 팔이 다시 켜지거나(boot_id 바뀜) 팔이 새 교환을 받으면 목표가 끝난 것으로 본다. 이 사이 `ArmLost` · `ArmFault`는 내지 않는다. |
| Pode 풀기 | `manager_route.py` `ManualShipReleaseCmd` | 주문 코어가 낸 명령을 받으면, 그 Pode의 교환이 끝난 뒤 한 번: 팔 작업 리셋(`ArmResetCmd`), 교통 층 `on_release`(출고 도크 구역을 풀고 대기 자리로, 출고 대기 줄의 다른 Pode 차례는 교통 층 그대로), 사건 `MANUAL_SHIP_DONE`(INFO, Pode, `"<건> <결과>"`). 수동 출고 중이 아닌 Pode에 온 명령, 받을 때 묶여 있던 건(`orchestrator.order_of`)과 `order_id`가 다른 명령은 버린다(두 번째 명령 · 앞선 건의 늦은 명령). 받을 때 묶인 건이 없었으면 그 Pode에서 이미 끝낸 수동 출고의 건(빈 id 제외)과 같은 명령만 버린다. |

## 주문 코어가 할 일 (주문·운영 관제 몫, `orders/orchestrator.py`)

```text
def on_manual_ship(robot) -> (accepted, reason, detail):
    rec = 그 로봇 기록
    b = rec.order                       # 그 Pode가 싣고 있는 건
    if b 없음 and 끝난 건도 없음: return (False, "ORDER_STATE", "no trip on robot")
    if b 가 운반 중 · 보류(HELD):
        b 를 SHIPPED(모자라게 담았으면 PARTIAL)로 끝 보고에 올림   # 출고 처리 · 재고 차감 한 번
        보류 목록에서 뺌
    elif b 가 이미 SHIPPED: 그대로
    rec 에 "수동 출고, 승인 대기" 표시 (같은 건을 두 번 끝내지 않게)
    return (True, "", "")

# report_queue 승인 → 주문 코어 입력 (끝 보고의 브리지 답)
def on_final_report_answer(trip_id, answer):
    if answer in (APPLIED, DUPLICATE(accepted=true)) or 이미 끝난 건:
        rec = 그 건의 로봇 기록 (수동 출고 승인 대기인 것만)
        rec.basket = EMPTY; rec.stage = ""; rec.held = ""; rec.asked = ""; rec.order = None
        if 그 Pode에 OUTBOUND 배차가 아직 열려 있으면(대기 자리에서 누른 경우):
            out(CancelDispatchCmd(그 배차 번호))
        out(ManualShipReleaseCmd(robot, trip_id, SHIPPED 또는 PARTIAL))   # 한 번만
    else:  # 승인 전 · DB_ERROR · 불확실
        내지 않고 다시 확인 (Pode는 그 자리에 남음, 화면은 "처리 중")
```

- `ReleaseCmd`는 내지 않는다. Pode 풀기는 `ManualShipReleaseCmd` 하나로 한다(fleet이 교환 끝을 기다린 뒤 푼다).
- 바구니 `EMPTY`는 주문 코어 상태라 주문 코어가 바꾼다. fleet은 주문 코어 상태를 고치지 않는다.
- `ManualShipReleaseCmd.order_id`에는 수동 출고를 받을 때 그 Pode에 묶여 있던 건 id를 싣는다. 같은 건에 두 번 내도 fleet은 한 번만 푼다. 그래도 끝 보고 · 재고 차감이 한 번이 되게 하는 일은 주문 코어 몫이다.
- 그 사이 출고 팔의 교환 결과는 fleet이 버리므로 주문 코어에는 `ArmSwapResult` · `ArmFault`가 오지 않는다. `asked`가 남아 있으면 위처럼 풀기 때 비운다.

## 시험

- `pc/fleet_core/test/test_manual_ship.py`: 조건별 접수 · 거절, 교환 취소와 늦은 결과 버리기, 취소 확인 없으면 팔 재시작까지 기다림, 받기 전 팔 ERROR로 놓은 교환도 기다림, 앞선 건의 늦은 풀기 명령 버림, 교환이 끝날 때까지 풀기 대기, `MANUAL_SHIP_DONE` 한 번, 풀린 Pode가 대기 자리로 감, 기록 · 재생(`tools/replay.py`).
- `pc/fleet_manager/test/test_node_admin.py`: `/fleet/manual_ship` 미구현 답, 같은 `request_id`면 같은 답 · 보고 한 번.
