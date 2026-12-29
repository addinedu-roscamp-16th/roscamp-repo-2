# 주문 DB (design/db)

주문 관리 웹 서비스가 쓰는 PostgreSQL DB의 원본과 시험입니다.
설계: [docs/superpowers/specs/2026-11-18-order-db-design.md](../../docs/superpowers/specs/2026-11-18-order-db-design.md)

## 파일

| 파일 | 내용 |
|---|---|
| `order_db.dbml` | **원본 (v1.6, 2026-12-23).** 테이블 18개, 노트에 기능 ID · 값 목록. ERD 그림과 DDL을 여기서 만든다 |
| `order_db.sql` | `dbml2sql`로 만든 DDL. **손으로 고치지 않는다** |
| `order_db.dbdiagram` | dbdiagram.io 표 배치(위치만). 같은 화면에서 DBML과 함께 불러와 ERD 배치를 되살린다. v1.1에서 더한 `ws_event` · `bridge_session`과 `trip_dispatch` · `run_state` · `stock_count_history`는 아직 위치가 없다 |
| `order_db_extra.sql` | DBML로 못 쓰는 것: CHECK · 부분 UNIQUE · 생성 칼럼 · 원장 · 마감 트리거 · `v_in_flight` · `v_close_blocking` · `v_reassign_wait` · RL 운반 건 뷰(`v_rl_trip` · `v_rl_trip_held` · `v_order_rl_wait`) · 재확인 함수 · NOTIFY(주문 · 운반 건 · 알림 사건은 커밋 때 마지막 값으로 `ws_event`에 넣음) · 처음 설정 값 |
| `compose.yaml` | PostgreSQL 16 (127.0.0.1:55432만 열림, 비밀번호는 `secrets/` 파일, 데이터는 볼륨 `ifp_orderdb_data`에 남음. 아래 "데이터 보관") |
| `tools/gen_sql.sh` | Docker(`node:20-alpine`)로 `@dbml/cli` 12.1.0의 `dbml2sql` 실행 |
| `tests/` | pytest 시험 |
| `migrate/` | 이미 있는 DB에 적용하는 변경 SQL(날짜 순). 새로 만드는 DB는 필요 없음. `2026-12-08-admin-action-abort-trip.sql`: `admin_action.action` CHECK에 `ABORT_TRIP` 추가(C-04). `2026-12-09-c03-trip-notify.sql`: `fn_notify_change`를 바꿔 운반 건 사건 조건(로봇 · 보고 번호) · `pause_reason` 추가(C-03). `2026-12-09-c03-stock-outbound.sql`(위 파일과 순서 무관): 원장 반출 사유에 `LOST` 더하고 `stock_ledger.request_id`(UNIQUE) 칼럼 추가(C-03 ②). `2026-12-10-admin-action-manual-ship.sql`: 같은 CHECK에 `MANUAL_SHIP` 추가(C-05, 배포 순서 DB → 브리지 → fleet). `2026-12-10-c15-close-blocking.sql`(순서 무관): 뷰 `v_close_blocking` 추가(C-15, 두 번 돌려도 됨). `2026-12-10-c01-trip-hold-view.sql`(c03-trip-notify 뒤): 함수 `trip_event_data`를 더하고 `fn_notify_change`가 부르게 함 — 운반 건 사건 · 스냅샷에 `held_from` · `revived`(C-01 ④, 두 번 돌려도 됨, 배포 순서 DB → 브리지 → fleet, fleet은 C-01 PR 1 포함). `2026-12-10-admin-action-requeue-trip.sql`(`admin-action-manual-ship` 뒤, 두 번 돌려도 됨): 같은 CHECK에 `REQUEUE_TRIP` 추가(C-01 ④, 배포 순서 DB → 브리지 → fleet, fleet은 C-01 PR 1 포함). CHECK를 통째로 다시 만드는 `abort-trip` · `manual-ship` · `requeue-trip` 셋은 이 차례로 돌리고, 앞의 둘을 `requeue-trip` 뒤에 다시 돌리지 않음(옛 목록으로 되돌아가고 `REQUEUE_TRIP` 줄이 있으면 실패). `c01-trip-hold-view` 파일 뒤에 `2026-12-09-c03-trip-notify.sql`을 다시 돌리면 `held_from` · `revived`가 없는 옛 `fn_notify_change`로 되돌아가니 돌리지 않음. `2026-12-16-c13-close.sql`(7회차 C-13, 두 번 돌려도 됨, 배포 순서 DB → 브리지): 마감 7001 선잠금 확인 함수 · 뷰 `v_reassign_wait` · `book_qty` 찍기 트리거 · 표 `stock_count_history` · `admin_action` CHECK에 `CLOSE_COUNTING` · `ALERT_RESOLVE`(CHECK를 통째로 다시 만들므로 `requeue-trip` · `c15-close-blocking` 뒤에 적용. c13 뒤에는 `admin_action` CHECK를 다시 만드는 옛 마이그레이션(`requeue-trip` 등)을 다시 돌리지 않음 — `CLOSE_COUNTING` · `ALERT_RESOLVE`가 빠짐). `2026-12-16-es04-estop.sql`(7회차 ES-04, c13 뒤 · C-14 앞, 두 번 돌려도 됨, 배포 순서 DB → 브리지 → fleet): 이력 사유 `ESTOP`, `admin_action.account_id` NULL은 비상정지 기록 줄만, 있는 서비스 계정에 정지 기록 권한. 새 열 · 표 주석은 `order_db.sql`과 같은 글. `2026-12-21-rl-product.sql`(주문 DB v1.5, es04 뒤, 두 번 돌려도 됨, 배포 순서 DB → 브리지): `product.handling`(PICK · STAND_LOAD, CHECK) 칸, 뷰 `v_rl_trip` · `v_rl_trip_held` · `v_order_rl_wait`, `v_in_flight`(접수됨 RL 운반 건 제외) · `fn_recheck_rejects`(RL 대기 주문 포함) 새 정의, 상품 `box_blue`(재고 0) 등록. `2026-12-23-admin-action-rl-basket-ready.sql`(주문 DB v1.6, `rl-product` 뒤, 두 번 돌려도 됨, 배포 순서 DB → 브리지 → fleet): `admin_action` CHECK에 `RL_BASKET_READY`(로봇 조치, [RL 바구니 준비] RL 계획 2) 추가. c13 목록 전체를 다시 만들므로 이 파일 뒤에는 `admin_action` CHECK를 다시 만드는 옛 마이그레이션(c13 · `requeue-trip` 등)을 다시 돌리지 않음. `2026-12-25-rl-product-name.sql`(`rl-product` 뒤, 두 번 돌려도 됨, 배포 순서 상관없음): 상품 `box_blue` 이름을 '파란 상자'에서 '고래밥'으로(이름이 아직 '파란 상자'일 때만, 표 · 칸 변경 없음). |

DB에 적용하는 순서: `order_db.sql` → `order_db_extra.sql`.

## DDL 다시 만들기

`order_db.dbml`을 고친 뒤:

```bash
bash design/db/tools/gen_sql.sh
```

## 시험

접속 · 비밀번호 · DBeaver 설명은 [DB_접속_안내.md](DB_접속_안내.md)에 있습니다.

DB는 처음 한 번 비밀번호 파일과 접속 설정을 만든 뒤 띄웁니다.

1. `bash tools/db/setup_db_secrets.sh` (`design/db/secrets/`, `~/.pgpass`, `~/.pg_service.conf`를 만듦. 이미 있으면 건너뜀)
2. `docker compose -f design/db/compose.yaml up -d --force-recreate`
3. `export IPONIC_DB_DSN=service=ifp_test IFP_PG_DSN=service=ifp_test_admin` (시험 모드를 쓰면 `IPONIC_DB_DSN_TEST=service=ifp_mode_test`도)

`IFP_PG_DSN`은 기본값이 없습니다. 위처럼 `service=ifp_test_admin`을 주거나 다른 PostgreSQL의 접속 문자열을 줍니다. 예시 파일은 `pg_service.conf.example` · `pgpass.example`입니다.

이후에는 아래 명령을 씁니다.

```bash
docker compose -f design/db/compose.yaml up -d
```

```bash
uv run --with pytest --with 'psycopg[binary]' pytest design/db/tests -q
```

```bash
docker compose -f design/db/compose.yaml down
```

## 데이터 보관 (7회차 C-13부터)

마감 기록(실사 · 차이 · 원장)을 남기려고 데이터를 이름 있는 볼륨 `ifp_orderdb_data`에 둡니다. `down` · `up`이나 PC를 다시 켜도 데이터가 그대로입니다(컨테이너는 `restart: unless-stopped`라 PC를 켜면 다시 뜸). 6회차까지는 tmpfs라 내리면 비었습니다.

- **바꾸는 날 한 번(tmpfs → 볼륨):** 새 compose로 처음 `up`하면 볼륨이 비어 있으므로 시험 DB를 한 번 다시 만듭니다. 그 전 데이터는 남지 않습니다.

  ```bash
  docker compose -f design/db/compose.yaml up -d --force-recreate
  (cd pc/service_bridge && python -m service_bridge.tools.setup_db)
  ```
- **스키마 변경:** 이미 있는 DB에는 `migrate/`의 파일을 위 표의 차례대로 적용합니다. `setup_db`는 DB를 지우고 다시 만드므로 기록을 남길 DB에는 쓰지 않습니다. 주문 표는 `ifp_test` DB에 있으니 `ifp_test_admin`(관리용 `postgres` DB)으로 적용하지 않습니다. PC에 `psql`이 없으면 컨테이너 안의 것을 씁니다.

  ```bash
  docker exec -i db-pg-1 psql -U postgres -d ifp_test -v ON_ERROR_STOP=1 < design/db/migrate/<파일>
  ```
- **백업:** 리허설 · 연동 시험 · 마이그레이션 전에 떠 둡니다. 덤프 파일에는 주문 · 계정 데이터가 들어 있으니 저장소 밖에 둡니다.

  ```bash
  mkdir -p ~/iponic_backup && chmod 700 ~/iponic_backup
  (umask 077; docker exec db-pg-1 pg_dump -U postgres -Fc ifp_test > ~/iponic_backup/ifp_test_$(date +%Y%m%d_%H%M%S).dump) && echo 백업 성공
  ```

  덤프는 `ifp_test` DB 하나만 담습니다(볼륨 전체가 아님). `백업 성공`이 안 나오면 파일을 믿지 않습니다.

  되살리기는 먼저 빈 DB에 해 보고 확인한 뒤 본 DB에 합니다. `pg_restore`는 기본으로 오류가 나도 계속하므로 `--exit-on-error --single-transaction`을 붙입니다.

  ```bash
  docker exec db-pg-1 psql -U postgres -c "CREATE DATABASE ifp_restore_test TEMPLATE template0"
  docker exec -i db-pg-1 pg_restore -U postgres -d ifp_restore_test --exit-on-error --single-transaction < ~/iponic_backup/<파일>.dump && echo 되살리기 성공
  ```

  본 DB(`ifp_test`)를 되살릴 때는 브리지를 끄고, 지금 데이터를 한 번 더 백업한 뒤 `DROP DATABASE ifp_test WITH (FORCE)` → `CREATE DATABASE ifp_test TEMPLATE template0` → 위 `pg_restore`를 `-d ifp_test`로 합니다. 자세한 순서는 [주문 DB 운영 안내](../../docs/주문_DB_운영_안내.html) 5절.
- **시험 모드 DB(`ifp_mode_test`, 7회차 C-15):** 운영 DB와 같은 서버에 둡니다. 시험 전마다 `python -m service_bridge.tools.clone_test_db`가 운영 DB를 덤프해 이 DB를 지우고 다시 만든 뒤 진행 건을 정리합니다(위 백업 · 되살리기와 같은 컨테이너 안 `pg_dump` · `pg_restore` 길, 컨테이너 이름은 `IPONIC_PG_EXEC`). 기록을 남길 DB가 아니며 다음 복제 때까지 남습니다. 순서는 [시험 모드 실행 안내](../../docs/시험_모드_실행_안내.md).
- **일부러 비우기:** `docker compose -f design/db/compose.yaml down -v`는 볼륨까지 지웁니다. 다음 `up`은 비밀번호 파일로 새로 시작하고, `setup_db`를 다시 돌립니다.
- **비밀번호 바꾸기:** 볼륨이 있으면 비밀번호 파일은 다시 읽지 않습니다. [DB_접속_안내.md](DB_접속_안내.md) 5절(`ALTER ROLE`)을 따릅니다.

## ERD 그림 (제출용)

1. [dbdiagram.io](https://dbdiagram.io)에서 새 다이어그램을 열고 `order_db.dbml` 내용을 붙여 넣습니다.
2. 배치를 다듬고(저장한 배치는 `order_db.dbdiagram`) Export → PNG로 내보냅니다.
3. `design/exports/2팀_ERD_주문DB.png`로 저장하고 `design/README.md` 제출본 표에 한 줄 더합니다.

외부 사이트에 스키마를 올리는 일이므로 팀이 직접 합니다.

## DB가 지키는 규칙 (요약)

- 재고(`product.stock_qty`)는 `stock_ledger`에 기록을 넣을 때만 바뀝니다. 직접 UPDATE하면 거절합니다. 원장 기록은 고치거나 지울 수 없고 반대 기록으로 바로잡습니다.
- 마감 중에는 반출 · 수시 조정을 받지 않고, 입고는 실사를 연 뒤부터 받지 않습니다.
- 실사는 central 배정 보류 반영 + 막는 운반 건 0(`v_close_blocking`에서 재배정 대기 `v_reassign_wait`를 뺀 것)일 때만 열고, 확정은 모든 상품 실사 · 차이 사유가 있어야 됩니다.
- **마감 시작 · 실사 열기 · 확정 · 취소는 앱이 트랜잭션 첫 문장에서 `SELECT pg_advisory_xact_lock(7001)`을 먼저 잡습니다.** 트리거(`fn_assert_lock_7001`)는 쥐었는지만 확인하고, 잠금 없이 오면 거절합니다(`hold_acked_at` · `release_acked_at`만 바꾸는 갱신은 제외). 확정은 차이만 `CLOSE_ADJUST` → `status = 'CONFIRMED'` 순입니다. `book_qty`는 확정 때가 아니라 **실사 저장 때 트리거(`tg_stock_count_stamp`)가 찍고**(앱 값 무시, 같은 수량으로 다시 저장해도 다시 찍음), 저장 이력은 `stock_count_history`에 남습니다. 잠금 없이 넣은 `CLOSE_ADJUST`는 거절되고, 확정 순간 재고가 센 수량과 다르면 확정이 거절됩니다. 끝난 마감은 `release_acked_at`만 적을 수 있습니다.
- `fn_recheck_rejects()`는 마감 뒤 재고를 다시 확인해 거절할 주문을 돌려줍니다 (취소 기록은 웹 서비스가).
- 주문 · 운반 건 · 알림이 생기거나 상태가 바뀌면 `ws_event`에 한 줄(사건 순번 `seq`) 넣고 같은 트랜잭션에서 `ifp_events` 채널로 알립니다. 웹 서비스가 `ws_event`에 직접 넣은 사건도 같이 알립니다. 마감은 순번 없이 알리기만 합니다.
- 같은 번호는 한 줄만: `orders.idem_key`, `alert.event_id`, `admin_action.request_id` (UNIQUE). 보고 반영 규칙(`(report_epoch, report_n)` 비교)은 웹 서비스 `apply_report`가 합니다 (설계 문서 5절).
- 주문 요약 상태 계산, 운반 건 나누기, 재고 부족 알림 열기 · 닫기는 웹 서비스가 합니다.

## 재고 부족(`NEGATIVE_STOCK`) 바로잡기 (개발용 SQL)

5회차에는 관리자 화면에 알림이 보이지 않으므로(로드맵 8장 L-02) 개발 DB에서 손으로 바로잡습니다. 출고 때 재고가 모자라면 장부는 0까지만 빠지고, 모자란 수는 알림 `detail`에 남습니다. 원장 `SHIP` 줄은 "장부에서 실제로 뺀 수"이고 실제로 나간 수는 `trip_item.qty_placed`입니다.

1. 열린 알림을 봅니다: `SELECT alert_id, product_id, trip_id, detail FROM alert WHERE code = 'NEGATIVE_STOCK' AND status = 'OPEN';`
2. 재고 실사(수시 조정): `stock_count`에 실제로 센 수(`counted_qty`)와 지금 장부(`book_qty`)를 넣고(`close_id`는 비움), 그 `diff_qty`와 같은 `change_qty`로 `stock_ledger`에 `SPOT_ADJUST` 줄을 넣습니다. 원장 규칙(실사 차이와 같은 수, 실사 하나에 한 번)은 그대로 적용됩니다. `stock_count.account_id`는 NOT NULL에 기본값이 없어 반드시 넣습니다. `diff_qty`는 `counted_qty - (book_qty - in_transit_qty)`로 자동 계산되므로, `in_transit_qty`에는 진행 중 운반 건이 그 상품을 이미 담은 수를 넣습니다. 원장 `change_qty`는 이 `diff_qty`와 같아야 합니다. `diff_qty`가 0이면 `change_qty <> 0` 검사 때문에 `SPOT_ADJUST` 줄을 넣지 않습니다(실사 행만 남깁니다). 장부를 바로 고치는 `UPDATE product`는 거절됩니다.
3. 알림을 닫습니다: `UPDATE alert SET status = 'RESOLVED', resolved_at = now() WHERE alert_id = <번호>;`

마감이 진행 중이면 수시 조정을 받지 않으므로 이 절차를 쓸 수 없습니다(L-03). 수시 조정은 그 상품을 담는 진행 중 운반 건의 담은 수를 모를 때도 막힙니다. 알림만 닫고 재고를 맞추지 않으면 안 됩니다.
