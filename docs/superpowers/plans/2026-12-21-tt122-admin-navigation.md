# TT-122 관리자 메뉴 분리와 클릭 유실 수정 구현 계획

> **구현 담당자 안내** `superpowers:executing-plans` 또는 `superpowers:subagent-driven-development`를 적용해 아래 작업을 순서대로 수행합니다. 체크박스로 진행과 검증 결과를 기록합니다.

**판** v0.2 · 독립 검토 의견 반영

**목표** 현황에 모인 관리자 기능을 메뉴별로 옮기고, 연속 상태 갱신 중에도 같은 조치 버튼을 정상적으로 누를 수 있게 합니다.

**구조** `/admin/`의 공통 고정 줄, 모달, 데이터 연결을 공유하고 주소 해시가 표시할 영역을 고릅니다. 첫 커밋은 메뉴와 화면 배치를, 두 번째 커밋은 주문·로봇·비상조치·시험·모드 전환 버튼의 DOM 보존을 담당합니다.

**기술** 기존 HTML·CSS·JavaScript ES 모듈, 관리자 `Source`와 스냅숏·WS, 기존 Chromium 화면 시험입니다.

**설계** [TT-122 설계안 v0.2](../specs/2026-12-21-tt122-admin-navigation-design.md)을 따릅니다. [B-06 시험 기록](../../../reports/스프린트_7회차/연동_테스트_보고서.md)과 [관리자 스토리보드](../../../design/diagrams/관리자_스토리보드.drawio)를 화면과 재현 조건의 근거로 사용합니다.

## 공통 조건

- 계획의 코드 기준은 `origin/dev` `45f011c`(`v0.7.0-rc.1`, contract 1.10)입니다. 구현을 시작할 때 `origin/dev`의 변경을 확인하고 깨끗한 작업 브랜치에서 진행합니다. [브랜치 운영 안내](../../브랜치_운영_안내.md)
- `/admin/`의 경로와 `?account=`, `?demo=`를 유지합니다. 화면 주소는 `#status`, `#orders`, `#robots`, `#stock`, `#test`입니다. 이력 메뉴 활성화는 TT-127에서 합니다.
- `testMenuVisible(s)`에 있는 TEST·DEV·전환 없음 조건, 기존 API·WS·DB·권한·확인 문구·멱등 요청 키를 사용합니다. 변경 범위는 관리자 정적 파일, 공통 `Source`의 관리자 분기, 브라우저 시험입니다.
- 기존 `columns(s)`의 순서대로 현황에 조치 필요·진행 중·접수됨·완료의 카드 수와 각 앞 3건을 표시합니다. 운영 상태를 보려면 운영자가 현황·재고 메뉴로 직접 이동합니다. 시험 메뉴 자격을 잃으면 현황으로 돌아갑니다.
- 알림 건수는 `s.alerts.length`, 장애 색상은 열린 알림 중 `level === "ERROR"`가 있는지를 기준으로 합니다. 주문 조치가 걸린 로봇의 [주문 관리로]와 대상 연결은 TT-124에 둡니다. 알림 [확인], 결품 조치 연결, 입고, 지도는 각각의 후속 범위를 따릅니다.

## 중점 검토 항목

| 놓치기 쉬운 상황 | 확인할 결과 | 담당 작업 |
|---|---|---|
| 이전 모드의 REST 스냅숏·역할·원장 응답이 새 WS보다 늦게 도착 | 현재 스냅숏·권한·순번을 보존. 같은 연결의 WS 스냅숏과 역할이 일치한 뒤 첫 원장 요청이 한 번 나감. 역할 조회 지연·실패와 반대 도착 순서도 확인 | 1 |
| 명령 A의 404가 같은 카드의 명령 B보다 늦게 도착하거나, 이전 모드의 [보충 불가] 결과가 도착 | B의 대기 상태 유지. 같은 모드의 정상 결과만 후속 반출을 열며 마감 시작 시 반출 대기열과 창을 정리 | 1 |
| 실사 외 메뉴에 있는 동안 마감 번호가 바뀜 | 같은 마감의 입력을 보존. 이전 마감의 늦은 409와 알림 처리 입력으로 새 마감을 확정하지 않음 | 1 |
| 로봇 상태 갱신 중 [다시 투입] 또는 전환 판의 [중단]을 누름 | 가능한 같은 버튼 요소가 제자리에 남아 확인 창을 한 번 엶. 이미 열린 창에서도 첫 전송 전 최신 조치 가능 조건을 확인 | 2 |
| 다른 화면에서 비상정지가 해제되거나, 초점이 있던 시험 화면에서 권한을 잃음 | 작업 재개 안내는 공통 줄에 유지. 실제로 숨은 요소·닫힌 창의 초점은 현황 제목으로 옮김 | 1 |

## 파일 배치

| 파일 | 작업 | 책임 |
|---|---:|---|
| `pc/service_bridge/service_bridge/web/static/admin/index.html` | 1 | 메뉴 링크, 현황·주문·로봇·재고·시험 영역, 고정 줄 및 모달 위치 |
| `pc/service_bridge/service_bridge/web/static/admin/style.css` | 1 | 메뉴 선택·비활성·배지 스타일, 현황의 두 칸과 다른 화면의 전체 너비 배치, 기존 반응형 규칙 |
| `pc/service_bridge/service_bridge/web/static/admin/state.js` | 1 | 주소·열린 알림 배지의 순수 판정, 원장 조회 무효화에 필요한 상태 계산 |
| `pc/service_bridge/service_bridge/web/static/admin/app.js` | 1·2 | 메뉴 접근과 갱신 순서, 기존 모달·재고 상태 연결, 목록 요소 갱신 |
| `pc/service_bridge/service_bridge/web/static/common/live.js` | 1 | 관리자 연결 번호와 WS·REST 출처 전달, 늦은 REST 응답 차단, 역할 조회 시간 제한 |
| `pc/service_bridge/service_bridge/web/static/common/demo.js` | 1 | 관리자 데모의 초기·재연결 스냅숏과 다시 읽기 구분 |
| `pc/service_bridge/service_bridge/web/static/admin/render_list.js` | 2 · 신규 | 식별자 기반 목록 갱신과 카드의 실제 명령 버튼 목록 갱신 |
| `pc/service_bridge/service_bridge/web/static/test/source.test.js` | 1 | 지연된 REST 응답과 WS 재연결, 역할 조회 시간 제한 시험 |
| `pc/service_bridge/service_bridge/web/static/test/admin.test.js` | 1·2 | 기존 `test`·`eq`·`ok` 도구로 주소, 상태, DOM 보존 회귀를 검증 |

모든 자동 확인은 저장소 루트에서 아래 명령으로 실행합니다. 성공 기준은 `결과: 통과 <건수> · 실패 0`과 종료 코드 `0`입니다. 이 스크립트가 사용하는 Chromium과 실행 안내는 [서비스 브리지 README](../../../pc/service_bridge/README.md)를 참고합니다.

```bash
bash pc/service_bridge/service_bridge/web/static/test/run_headless.sh
```

## 작업 1 · 메뉴 전환과 기존 동작 이동

**파일** `admin/index.html`, `admin/style.css`, `admin/state.js`, `admin/app.js`, `common/live.js`, `common/demo.js`, `test/source.test.js`, `test/admin.test.js`를 수정합니다. 경로는 위 파일 배치 표를 따릅니다.

**작업 간 연결** `state.js`의 `resolveAdminPage(hash, testAccess)`는 `{ page, replaceHash }`를 반환합니다. `page`는 `status | orders | robots | stock | test`, `replaceHash`는 `null` 또는 `"#status"`입니다. `testAccess`는 `pending | allowed | denied`입니다. `adminAlertBadge(alerts)`는 `{ count, hasError }`, `resetLedgerRead(lg)`는 선택 상품을 유지하고 `seq`를 1 올린 뒤 `items`, `nextBefore`, `error`, `loading`을 초기화한 원장 상태를 반환합니다. `app.js`는 고정 줄과 모달 갱신 경로 및 화면별 그리기 함수를 준비합니다. 작업 2는 이 화면 구성을 사용합니다.

- [x] **1.1 기존 시험 기준을 기록합니다.** 위 Chromium 명령을 구현 전 한 번 실행합니다. `?demo=recovery`에서 `pode1`은 되살린 보류가 두 건 있어 [다시 투입]이 꺼져 있는 것을 확인합니다. 같은 데모에서 그 두 건을 각각 해당 카드의 허용된 조치로 정리하고 `trip_changed` 반영 뒤 [다시 투입] 확인 창을 열었다가 취소합니다. `?demo=testing`의 시험 메뉴도 확인합니다.
- [x] **1.2 주소·배지·원장 상태 시험을 먼저 추가합니다.** `test/admin.test.js`의 기존 상태 시험 옆에 아래 판정과 이전 응답 회귀를 추가합니다. 새 모듈이나 내보내기에 필요한 최소 선언을 먼저 만들어 스위트가 로드되게 하고, 새로 등록한 시험 이름에서 의도한 단언 실패가 발생하는지 확인한 다음 구현합니다.

  ```js
  eq(resolveAdminPage("", "pending"), { page: "status", replaceHash: null });
  eq(resolveAdminPage("#orders", "denied"), { page: "orders", replaceHash: null });
  eq(resolveAdminPage("#robots", "denied"), { page: "robots", replaceHash: null });
  eq(resolveAdminPage("#stock", "denied"), { page: "stock", replaceHash: null });
  eq(resolveAdminPage("#test", "pending"), { page: "status", replaceHash: null });
  eq(resolveAdminPage("#test", "allowed"), { page: "test", replaceHash: null });
  eq(resolveAdminPage("#test", "denied"), { page: "status", replaceHash: "#status" });
  eq(resolveAdminPage("#history", "allowed"), { page: "status", replaceHash: "#status" });
  eq(resolveAdminPage("#unknown", "allowed"), { page: "status", replaceHash: "#status" });
  eq(adminAlertBadge([]), { count: 0, hasError: false });
  eq(adminAlertBadge([{ level: "WARN" }, { level: "ERROR" }]), { count: 2, hasError: true });
  const read = { productId: "7", seq: 4, items: [{ ledger_id: 17 }], nextBefore: 17,
    loading: true, error: "" };
  const reset = resetLedgerRead(read);
  eq(reset, { productId: "7", seq: 5, items: [], nextBefore: null, loading: false, error: "" });
  eq(ledgerReply(reset, 4, 200, { items: [{ ledger_id: 18 }], next_before: null }), reset);
  ```

- [x] **1.3 탐색 메뉴와 화면 영역을 만듭니다.** `index.html`에서 `m-status`, `m-test`를 링크로 바꾸고 `m-orders`, `m-robots`, `m-stock` 링크를 추가합니다. 이력은 비활성 텍스트로 둡니다. `status-view` 안에 알림, `estop-box`, `switch-box`, `map-box`, 요약을 둡니다. 기존 `cols`는 `orders-view`, `robots`는 `robots-view`, 재고 요약·반출·마감·원장은 `stock-view`에 한 번씩 둡니다. `test-view`와 문서 수준의 모달 ID를 유지합니다. `style.css`에서 메뉴 링크에 기존 메뉴 치수를 적용하고 현황만 기존 알림 옆 배치를 사용합니다. `[hidden]`인 영역과 메뉴는 키보드로 접근할 수 없어야 합니다.
- [x] **1.4 WS 스냅숏과 REST 다시 읽기를 구분합니다.** `common/live.js`의 관리자 콜백은 `onMessage((msg, meta) => ...)`에 `{ channel: "ws" | "rest", connectionId }`, `onState((state, meta) => ...)`에 `{ connectionId }`를 전달합니다. `common/demo.js`도 같은 콜백 계약으로 초기·재연결 스냅숏은 `"ws"`, `reloadSnapshot()`의 스냅숏은 `"rest"`로 전달합니다. 이 값들은 브라우저 내부에서만 사용합니다. 연결할 때 번호를 올리고 닫힌 소켓의 이벤트를 걸러냅니다. 관리자 REST 다시 읽기는 연결 번호·최근 WS 스냅숏의 브라우저 내부 번호·운영 모드를 기억하고, 응답 시 그 값과 응답 본문의 `work_state.system_mode`를 대조합니다. 요청이 속한 연결이 끝났거나 그 뒤에 WS 스냅숏 또는 운영 모드가 바뀌었으면 화면과 순번 필터에 반영하기 전에 응답을 버립니다. 유효한 REST 응답을 관리자 화면에 전달할 때도 WS 순번 필터를 초기화하지 않습니다. 고객 화면은 기존 콜백과 순번 처리 경로를 사용합니다.
- [x] **1.5 역할 판정·주소·초점을 연결합니다.** `state.js`에 1.2의 주소·배지 함수를 추가합니다. `app.js`의 `renderNavigation()`에서 해시·`aria-current`·영역 `hidden`과 `testMenuVisible(s)`를 연결합니다. 현재 연결의 WS 스냅숏만 `fresh`를 채웁니다. `readRole()`은 연결 번호와 자체 요청 순번을 기억하고 역할 응답의 `work_state.system_mode`를 확인합니다. 응답이 WS 스냅숏보다 먼저 오면 현재 연결에 임시 보관하고, 두 값의 연결·모드가 맞을 때만 `applyRole()`로 적용합니다. 연결 끊김·모드 변경에서는 `roleSeq`를 올리고 이전 역할을 지웁니다. WS의 역할 없는 스냅숏이 이전 역할을 되살리지 않게 한 뒤 새 연결 또는 새 모드를 기준으로 역할을 확인합니다. 역할 조회에서만 `getSnapshot({ timeoutMs: 10000 })`를 사용하고, `common/live.js`는 선택 인자가 있을 때 기존 `fetchLimited()`로 그 한도를 적용합니다. 최초 접근 판정을 기다릴 때는 `#test`를 보존하고, 계정 누락·조회 실패·시간 초과·권한 상실이면 `history.replaceState()`로 현재 해시를 현황으로 바꿉니다. 메뉴를 직접 옮기거나 현재 초점이 있는 시험 영역·미전송 창이 닫히면 새 화면 제목으로 초점을 옮깁니다. 보이는 입력과 전송 중인 창의 초점은 유지합니다.
- [x] **1.6 공통 줄과 화면 본문 갱신을 나눕니다.** `render()`에서 공통 줄과 메뉴를 먼저 갱신하고, `renderStatus()`, `renderOrders()`, `renderRobots()`, `renderStock()`, `renderTest()` 중 선택된 본문을 갱신합니다. `renderModeSwitch()`와 `renderEstop()`에서 공통 헤더 갱신을 분리합니다. `admin/index.html`의 `estop-notice`는 공통 줄에 옮겨 다른 세션에서 비상정지를 해제해도 기존 작업 재개 안내가 표시되게 합니다. `s.alerts` 수와 장애 색은 비현황 화면의 현황 링크에 붙입니다. `estopPanel(s)`·`switchView(s)`가 판을 표시하면 고정 줄의 [현황으로]에서 접근하게 하고, `outboundAllowed(s)`가 거짓인 진행 중 마감은 재고 메뉴에 표시합니다. 현황 요약은 `robotCards(s)`·`columns(s)`를 사용합니다.
- [x] **1.7 모달과 명령 응답을 메뉴·모드 경계에서 처리합니다.** `openSource()`는 시작 시 한 번 호출합니다. `onMessage()`·`setState()`는 메뉴와 관계없이 상태·후속 반출을 처리하고 열린 창을 갱신합니다. `checkCommand()`는 성공·실패 모두 응답을 받은 뒤 현재 카드가 같은 `requestId`의 대기 상태인지 다시 확인합니다. 같은 모드로 재연결하면 기존 명령 확인을 이어갑니다. 실제 모드 변경을 관측하면 기존 명령·타이머를 만료시키고, 이전 모드에서 시작한 HTTP 응답·결과 확인이 새 상태 또는 `outboundToOpen()`에 반영되지 않게 합니다. 모드가 원래 값으로 돌아와도 이전 결과를 적용하지 않도록 화면 내부의 모드 변경 번호를 사용합니다. 열린 시험 창에는 기존 `tf.sending` 판정과 닫기 규칙을 적용합니다.
- [x] **1.8 원장 조회와 실사·마감 확정의 소유 범위를 잡습니다.** `resetLedgerRead(lg)`와 기존 `ledgerReply()`를 사용합니다. 끊김·모드 변경·권한 상실에서 진행 조회의 순번을 무효화합니다. 현재 WS 스냅숏·같은 연결과 모드의 ADMIN·DEV 역할·선택 상품이 준비되고 재고 화면이 보일 때 한 경로에서 첫 쪽을 요청합니다. `wasHidden`과 `onMessage()`의 직접 재조회는 없애고 메뉴 왕복에서 선택·행·`nextBefore`를 유지합니다. 실사 표는 기존 `keepDrafts()`·`leaveWarning()`·`beforeunload`를 사용합니다. `confirmFlow()`와 `openAlertDialog()`에는 시작한 운영 모드 변경 번호·`closeId`·`COUNTING` 문맥을 전달합니다. 스냅숏·확정 응답 뒤, 알림 창을 열기 전, [보내기] 직전에 현재 WS 스냅숏의 마감과 문맥이 맞는지 확인합니다. 문맥이 달라진 창을 닫고 그 응답·알림 입력은 다른 마감의 오류 표시나 요청 본문에 반영하지 않습니다. 재시도 비교에는 HTTP 메서드와 마감 번호를 포함한 요청 경로를 기존 서명과 함께 사용합니다.
- [x] **1.9 지연·역순 응답 시험을 실행합니다.** `test/source.test.js`에서 가짜 WebSocket과 보류 가능한 `fetch`를 사용합니다. `try/finally`로 원래 전역과 모의 연결을 복구합니다. NORMAL의 REST 응답을 묶어 둔 채 새 WS의 TEST 스냅숏과 순번 20 이벤트를 전달하고 옛 REST를 푼 뒤, 수신 상태가 TEST에 남고 순번 19가 버려지는지 확인합니다. 관리자 역할 조회의 시간 제한은 응답을 기다리지 않고 가짜 fetch의 중단 신호로 검증합니다. 관리자 브라우저 검사에서는 응답 순서를 바꿔 역할→WS, WS→역할을 각각 전달하고 권한이 필요한 동작의 판정을 확인합니다. 새 역할은 기존 역할과 다른 값으로 준비합니다. 현재 연결·모드의 두 응답이 도착하기 전 원장 요청 0건, 뒤 첫 쪽 1건, 재고 메뉴 왕복 뒤 추가 0건을 확인합니다.
- [ ] **1.10 자동 시험과 아래 브라우저 동작을 확인합니다.** 1.1 명령을 다시 실행합니다. 정적 서버가 필요하면 `python3 -m http.server 8765 --bind 127.0.0.1 --directory pc/service_bridge/service_bridge/web/static`로 엽니다. 데모가 제공하지 않는 경우에는 팀의 격리된 예행 환경을 사용합니다.

  | 확인 방법 | 통과 기준 |
  |---|---|
  | `/admin/?demo=recovery#robots`에서 주문 관리 → 재고 → 뒤로·앞으로 → 새로고침. `#history`와 알 수 없는 주소도 직접 입력 | 쿼리를 유지하고 선택 영역 하나만 표시. 이력은 비활성, 지원하지 않는 주소는 기록을 추가하지 않고 현황으로 복귀. 화면 이동 자체가 새 WS나 스냅숏 요청을 만들지 않음(실연결은 브라우저 Network에서 확인) |
  | `?demo=testing#test`, `?demo=maintenance#test`(TEST·ADMIN), `?demo=switching#test`. 예행에서 열린 시험 화면의 권한 상실과 역할 조회 실패도 재현 | TEST·DEV만 시험 화면 표시. 응답 대기 중 `#test` 유지, 실패하면 현황 해시로 교체. 열린 시험 화면에서 조건을 잃으면 현황으로 돌아가고, 숨겨진 조작이나 닫힌 창의 초점이 제목으로 이동 |
  | `?demo=estop_off_first#orders`, `?demo=switching#stock`, `?demo=held#orders`. 예행에서 비현황 화면을 연 상태로 다른 세션에서 비상정지 해제 | 비상정지·모드 전환 상태에서 현황 판에 접근. 해제로 비상조치 판이 닫혀도 고정 줄의 작업 재개 안내를 확인. 열린 알림 수와 ERROR 색 표시, 현황에선 배지 없음 |
  | 예행에서 [보충 불가] 처리 중 화면 이동, 반출 창 중 마감 시작, 명령 A GET 대기 중 A를 완료한 뒤 같은 카드 B 요청 후 늦은 A의 404 전달 | 같은 모드에서 기존 후속 반출 흐름 유지, 마감이 앞서면 창과 대기열 정리. B의 대기 상태 유지. 이전 모드의 결과로 새 후속 반출 창이 열리지 않음 |
  | 실사 중 재고 메뉴 왕복·새로고침. A 마감의 알림 처리 409를 지연시킨 뒤 다른 세션에서 A를 취소하고 B의 실사를 엶. A 알림 창을 먼저 열어 둔 경우도 확인 | 같은 마감의 입력과 미저장 경고 보존, 실사 중 수량 가림. 늦은 A 창이 열리지 않거나 열린 창은 닫히고, A의 알림 처리 사유를 넣은 B 확정 POST가 나가지 않음 |
  | 상품을 선택해 원장 다음 쪽까지 읽은 뒤 재고 메뉴 왕복. 이어 조회가 진행 중일 때 연결 재시도 또는 운영 모드 전환 | 왕복은 추가 조회 없이 같은 페이지 유지. 재연결·모드 전환 뒤 늦은 응답 무시, 새 스냅숏 뒤 재고 화면에서 첫 쪽 요청 한 번. 모드 전환 중 원장에 이전 모드 행이 보이지 않음 |

- [x] **1.11 검토 단위를 커밋합니다.** `git diff --check`와 Chromium 통과 수를 확인한 뒤 작업 1에 적은 파일만 스테이징하고 `feat(admin): TT-122 관리자 메뉴와 화면 분리`로 커밋합니다.

## 작업 2 · 상태 갱신 중 기존 조치 버튼 유지

**파일** `admin/render_list.js`를 만들고 `admin/app.js`, `admin/state.js`, `test/admin.test.js`를 수정합니다. 경로는 위 파일 배치 표를 따릅니다.

**작업 간 연결** 작업 1의 화면별 그리기 함수와 확인된 연결·역할을 사용합니다. `syncKeyedChildren(parent, rows, keyOf, createRow, updateRow)`는 부모 안에서 유일한 문자열 키로 기존 요소를 갱신합니다. `createRow(row)`는 새 `HTMLElement`를 반환합니다. `syncActionButtons(parent, buttons, enabled, onAction)`은 같은 모듈의 카드 버튼 갱신 함수입니다. `buttons`는 `commandView(s, ...)`의 버튼 목록을 사용하고, `onAction(button)`은 눌렀을 때의 최신 버튼 모델을 받습니다. `state.js`의 `currentCardAction(s, target, id, command, kind)`는 현재 대상의 활성 버튼 모델 또는 `null`을 반환합니다. 계정과 현재 역할이 확인됐는지는 `app.js`의 호출부에서 판정합니다.

- [x] **2.1 식별자와 DOM 회귀 시험을 추가합니다.** `test/admin.test.js`에 다음 목록 시험을 추가합니다. 새 모듈과 내보내기의 최소 선언을 먼저 만들어 스위트가 로드되게 하고, 명명한 회귀 시험의 단언 실패를 확인한 뒤 구현합니다.

  ```js
  const parent = document.createElement("div");
  let lastAction = null;
  const draw = rows => syncKeyedChildren(parent, rows, row => row.id,
    () => document.createElement("button"), (button, row) => {
      button.textContent = row.label;
      button.disabled = row.disabled;
      button.onclick = () => { lastAction = row.label; };
    });
  const other = { id: "pode1", label: "다른 조치", disabled: false };
  const action = { id: "pode2", label: "다시 투입", disabled: false };
  draw([other, action]);
  const button = parent.lastElementChild;
  const changes = new MutationObserver(() => {});
  changes.observe(parent, { childList: true });
  draw([{ ...action, label: "다시 투입 · 빈 바구니" }]);
  ok(parent.firstElementChild === button);
  eq(changes.takeRecords().flatMap(record => [...record.addedNodes]).length, 0);
  changes.disconnect();
  button.click();
  eq(lastAction, "다시 투입 · 빈 바구니");
  draw([{ ...action, disabled: true }]);
  ok(parent.firstElementChild === button && button.disabled);
  button.click();
  eq(lastAction, "다시 투입 · 빈 바구니");
  draw([]);
  eq(parent.childElementCount, 0);
  ```

- [x] **2.2 기존 카드에서 실제로 사용하는 조치 버튼을 시험합니다.** 되살린 보류가 없는 `BASKET_CHECK` 상태에서 `commandView()`가 만든 `reinstate_empty`·`reinstate_none` 두 모델을 `syncActionButtons()`에 넘깁니다. 다른 로봇 카드의 앞 삽입·제거와 대상 로봇의 상태 문구 변경 뒤 대상 카드, 버튼 부모, 두 버튼의 요소가 각각 동일하고 실제 클릭이 해당 `kind`를 한 번 전달하는지 확인합니다. `currentCardAction()`은 현재 운반 건이 삭제됐을 때, 로봇의 `BASKET_CHECK`가 풀렸을 때, 되살린 보류가 추가되었을 때 각각 `null`을 반환해야 합니다. 둘이 같은 `command: "reinstate"`를 가질 때도 각각의 최신 `kind`를 반환하는지 확인합니다.
- [x] **2.3 목록 갱신 함수와 실제 버튼 렌더러를 만듭니다.** `render_list.js`에서 자식의 `dataset.renderKey`로 요소를 찾습니다. 먼저 사라진 요소를 제거하고, 현재 자리가 원하는 순서와 다른 요소만 삽입하거나 이동합니다. 새 요소는 한 번만 만들며 기존 요소의 글·활성 여부·클릭 문맥을 갱신합니다. `syncActionButtons()`에서 키를 `command`와 `kind`로 구분하고, `app.js`의 카드 조치 영역이 이 함수를 실제 사용하도록 연결합니다.
- [x] **2.4 주문·로봇·비상조치 판과 확인 창에 연결합니다.** `cols` 네 열을 재사용하고, 열별 목록과 비상조치 판을 분리합니다. 카드 키는 로봇 ID, `trip:${tripId}`, `order:${orderId}`입니다. `currentCardAction()`은 먼저 `s.trips[id]` 또는 `s.robots`에서 대상을 찾아 최신 `status`·`fsm_state`를 얻고, `commandView()`의 `show`, `enabled`, 같은 `command`·`kind`의 `disabled`를 검사합니다. `openConfirm()`과 첫 `sendCommand()`에서 이 검사를 사용하고, `refreshDialog()`에서도 아직 보내지 않은 조치에 적용해 금지 시 [보내기]를 끄고 “상태가 바뀌었습니다. 화면에서 조치 가능 여부를 다시 확인해 주세요.”를 표시합니다. 이미 보내고 응답을 잃은 요청의 재전송은 같은 운영 모드에서 기존 `requestId`·`d.sent`와 기존 규칙을 사용합니다.
- [x] **2.5 시험과 운영 모드 전환 버튼에 적용합니다.** 시험 행은 로봇 ID, 행의 버튼은 조치 종류를 사용합니다. 상단 전환 버튼은 목적 모드로 구분합니다. 전환 판은 상태 글·막는 운반 건 목록·[취소]를 한 번 구성합니다. 같은 출발·도착 모드의 전환 판이 이어지는 동안 운반 건 ID별로 [중단] 행과 버튼, 공통 [취소]를 유지합니다. 개별 [중단]의 문구·결과·활성 여부는 `abortRowsVisible(s)`·`abortBusy()`·`abortResultText()`로 갱신하고 전송에는 기존 `abortPayload()`를 사용합니다. 전환 판이 닫히거나 전환 방향이 달라지면 요소를 새로 구성합니다. 단계나 `s.switch` 객체 참조의 변화만으로는 요소를 교체하지 않습니다.
- [x] **2.6 자동 시험을 다시 실행합니다.** 각 커밋에서 Chromium 통과 수를 남깁니다. 자동 시험의 `.click()`은 요소의 활성 상태와 최신 클릭 문맥을 확인합니다. 실제 포인터 중간에 상태 메시지가 들어오는 검증은 다음 단계에서 진행합니다.
- [ ] **2.7 같은 조건에서 B-06의 수정 전후를 확인합니다.** `recovery` 데모는 1.1의 보류 정리 후 기존 확인 문구를 살피는 데 사용합니다. 포인터 재현은 `/admin/?account=<ADMIN 또는 DEV 번호>#robots`에서 되살린 보류가 없고 `BASKET_CHECK`인 Pode, 약 5 Hz의 `robots` 갱신이 있는 예행 환경을 사용합니다. 커밋 1과 커밋 2에서 조건을 동일하게 맞춥니다. [다시 투입]을 누르고 0.5초 이상 기다린 뒤 뗍니다. 누름·뗌 사이의 WS 메시지와 누른 요소가 현재 요소와 같은지(`isSameNode`)를 기록합니다. 수정 후 확인 창이 한 번 열려야 하며, 해당 바구니의 상태를 확인해 상자를 체크하고 [보내기]를 한 번 눌러 `POST /api/admin/commands/reinstate` 한 건과 올바른 `basket` 값(`EMPTY` 또는 `NONE`), 명령 결과를 확인합니다. 두 선택지를 각각 새로 준비한 바구니 확인 대기 상태에서 검증합니다.
- [ ] **2.8 다른 조작과 중간 상태 변경을 확인합니다.** DEV가 TEST→NORMAL의 `WAITING` 단계에 있고 막는 운반 건이 있는 별도 예행에서 [중단]을 누른 동안 `robots` 메시지를 받아도 같은 요소에서 창이 한 번 열리는지 확인합니다. [취소]와 시험 화면 버튼도 실제 누름과 뗌 사이에 관계없는 갱신을 전달해 확인합니다. `testing` 데모의 정적 초기 상태만으로는 이 단계를 통과 처리하지 않습니다. 포인터를 누른 중 조치가 막힌 경우 창과 요청이 생기지 않아야 하고, 창이 이미 열린 뒤 막혔으면 [보내기]가 꺼져야 합니다. 정상 전송 후 같은 모드에서 메뉴를 이동하거나 다시 연결했을 때 진행·결과를 확인하고, 응답이 확인되지 않아 재시도하는 경우 기존 요청 키와 본문을 사용했는지 확인합니다.
- [x] **2.9 두 번째 검토 단위를 커밋합니다.** `git diff --check`와 Chromium 통과 수를 확인한 뒤 작업 2에 적은 파일만 스테이징하고 `fix(admin): TT-122 상태 갱신 중 조치 버튼 유지`로 커밋합니다.

## 완료 확인

- [ ] 커밋 1만 적용한 상태에서 메뉴 전환과 기존 기능 이동을 확인했습니다. 같은 예행 조건에서 커밋 1의 클릭 유실과 커밋 2의 해결을 확인하고 요소 동일성, 확인 창 횟수, 바구니 값과 요청 건수를 기록했습니다.
- [ ] 지연된 이전 모드 스냅숏·역할·원장 응답, 늦은 명령 결과, 다른 마감의 확정 응답은 현재 화면이나 요청을 덮지 않았습니다. 예행 환경의 확인을 실행할 수 없던 사례는 PR에 미검증으로 기록하고 DOM 시험으로 대체 판정하지 않습니다.
- [ ] 설계안의 이력 메뉴 활성화, 장애·결품 대상 이동, 입고, 지도 연결은 각 후속 일감의 범위와 일치합니다. PR에 브라우저 시험 결과와 B-06에서 관측한 WS·요청 건수를 남깁니다.

## 실행 기록

로컬 작업 브랜치는 `feat/sprint8-admin-menu-split`입니다. 관리자 메뉴 분리는 `782e73b`, 조치 버튼 보존은 `42d5b10`에 기록했습니다.

| 시험 대상 | 통과 | 실패 |
|---|---:|---:|
| 기준 `45f011c` | 300 | 0 |
| 작업 1 | 305 | 0 |
| 작업 2 | 308 | 0 |

Snap Chromium은 실행 권한 오류로 시작되지 않았습니다. 설치된 Playwright Chromium에서 저장소의 동일한 `test/index.html`을 실행했습니다. 서비스 브리지의 DB 없는 단위 시험은 25건 통과, 1건 건너뜀입니다.

### B-06 격리 브라우저 재현

로컬에서 모의 WS·HTTP를 연결한 Chromium의 실제 포인터로 시험했습니다. 각 경우 [다시 투입]을 누른 채 0.6초 이상 기다렸으며, 누름과 뗌 사이 로봇 배터리 표시 3번의 갱신을 확인했습니다.

| 적용 커밋 | 바구니 | WS | 같은 버튼 요소 | 확인 창 | 다시 투입 POST | 요청의 basket |
|---|---|---:|---|---:|---:|---|
| `782e73b` | 빈 바구니 | 3 | 아니요 | 0 | 0 | 해당 없음 |
| `782e73b` | 바구니 없음 | 3 | 아니요 | 0 | 0 | 해당 없음 |
| `42d5b10` | 빈 바구니 | 3 | 예 | 1 | 1 | `EMPTY` |
| `42d5b10` | 바구니 없음 | 3 | 예 | 1 | 1 | `NONE` |

수정 후 두 가짜 명령 결과 모두 화면에 ‘처리됨’으로 표시됐습니다. 전환 판의 중단·취소, 시험·주문·비상조치·상단 전환 버튼을 같은 포인터 방식으로 시험했습니다. 확인 창을 열고 조치 조건이나 격리 구역, 선택한 Pode가 바뀌면 첫 요청을 막았습니다. 503 뒤 같은 모드로 재연결했을 때 멱등 키와 본문이 유지됐습니다.

메뉴 탐색·초점, 비현황 화면의 비상정지 해제 안내, 역할과 WS의 양쪽 도착 순서, 지연된 원장 응답, 명령 A의 늦은 404 뒤 B의 대기, 마감 A의 늦은 409와 마감 B의 분리, 동일 마감의 WS 선행 확정 결과를 확인했습니다.

팀 예행 서버와 실장비 연결에서 확인할 1.10, 2.7, 2.8의 현장 항목은 미검증입니다. 원격 PR에 옮길 관측값은 위 표와 같습니다.
