# central

주문 흐름 1단계의 간이 central. DB 없이 메모리에 주문판만 둔다. 켜질 때마다 새 `boot_id`를 만들고 세 단계로 운영한다.

1. `CONNECTING`: 브리지의 `/bridge/list_board_trips` 서비스가 보이고 `/system/mode`를 한 번 받을 때까지 기다린다.
2. `SYNCING`: `list_board_trips`(`epoch=0`)로 브리지 DB의 끝나지 않은 운반 건을 받아 주문판을 다시 세운다(`HELD`는 관리자 조치 대기로 표시). 답이 없거나(3초) 거절이면 1 → 2 → 4 → 8 → 10초(±20%) 간격으로 다시 부른다. 목록은 받았는데 작업 모드가 아직이면 목록을 다시 부르지 않고 5초마다 "작업 모드 기다리는 중"을 로그로 남긴다.
3. `RUNNING`: 목록과 작업 모드(`set_run_mode`)를 둘 다 받아야 들어온다. 주문판 발행과 `SubmitTrip` · `ReportOrder` 처리를 시작한다.

`RUNNING` 전에는 주문판을 발행하지 않고(빈 판도 내지 않음), `SubmitTrip`은 `accepted=false, reason="NOT_READY"`(기억하지 않아 브리지가 다시 보내면 정상 접수), `ReportOrder`는 `accepted=false`로만 답한다(응답에 `reason` 칸이 없음). 지금 fleet은 이를 거절로 보고 다시 보내지 않고 `ORDER_REPORT_REFUSED`를 낸다. `NOT_READY`를 싣고 다시 보내는 일은 5회차 로드맵 #2 · #3(F-1, D-01 (나))에서 한다.

- 서비스: `submit_trip` (`SubmitTrip`, 같은 `trip_id`는 처음 응답 그대로), `set_run_mode` (`SetRunMode`, `RUN` · `PAUSE`만 받고 그 밖은 `accepted=false, reason="INVALID_REQUEST"` + WARN. 처음 값 `PAUSE`. 어느 단계에서나 받음), `report_order` (`ReportOrder`, `SHIPPED` · `PARTIAL` · `CANCELED`는 주문판에서 빼고 `HELD`는 남겨 관리자 조치 대기로 표시)
- 발행: `order_board` (`OrderBoard`, `RUNNING`에서만, 바뀔 때마다 + 1초마다. `run_mode`는 마지막에 받은 값), `central_state` (`/central/state`, `CentralState`: 단계 · `boot_id`, 단계가 바뀔 때 + 1초마다)
- 클라이언트: `list_board_trips` (`/bridge/list_board_trips`, `ListOpenTrips`, `SYNCING`에서 주문판 복구)
- 구독: `system_mode` (`SystemMode`, 한 번 받아야 `SYNCING`으로 감. 값이 바뀌면 로그만)
- 이름 · QoS는 `fleet_interfaces/contract.yaml`의 키로 읽는다.
- 실행: `ros2 run central central`
- 설계: `docs/superpowers/specs/2026-11-25-bridge-slice1-design.md` 7절, 재시작 복구는 `docs/superpowers/specs/2026-11-28-central-restart-design.md`
