# 스프린트 5 #7 개발자 강제 종료 스크립트 · fleet `ReportCommand` 송신 설계

- 작성: 2026-12-03 · 상태: 승인(2026-12-03 사용자). 남은 확인: 6장 1번의 2(신초희 님 단계 목록 확인), 6장 2번(#7 범위 밖)
- 로드맵: `reports/스프린트_5회차/주문-운영-로드맵.md` #7 (D-05f, D-05f-3 · 4), 7장 #7 행, 4장 #7(열린 것: 안전 확인 형식, 실행 위치별 접속 정보)
- 브랜치: `feat/sprint5-admin-commands`(PR-2). 2026-12-03 사용자 결정으로 #7을 PR-2에 넣는다.
- 함께 보는 설계: [#5 관리 명령 설계](2026-12-02-sprint5-admin-commands-design.md) (4.1 API, 4.4 결과 길, 7장 Q1 · Q2), [`ReportCommand` 받는 쪽 설계](2026-11-27-report-command-receiver-design.md), [fleet 보고 설계](2026-11-26-fleet-report-trip-design.md) 5.1

## 1. 왜 하나

11-30 오전 시험처럼 양팔 앱이 죽거나 통신이 끊기면, 앱은 "개발자 강제 종료"(`OPERATOR_ABORT`)를 보낼 수 없다. 그러면 담던 운반 건은 팔 상태를 모르는 채 담는 중에 머문다. 지금은 재시작 말고는 끝낼 길이 없다.

#5(PR-2)는 관리 명령 API와 fleet의 `force_partial` 처리를 만들었다. 하지만 두 가지가 비어 있다.
- **사람이 쓸 입구:** 관리자 화면 버튼은 보류(HELD) 카드에만 있다. 담는 중이면서 팔 상태를 모르는 건에는 버튼이 없다(D-05f-1은 이 경우도 받기로 했다).
- **끝 결과:** fleet이 관리 명령 결과(`ReportCommand`)를 브리지에 보내지 않는다(`fleet_manager_node.py` `TODO(TT-27)`). 그래서 화면과 스크립트는 "fleet이 받음"까지만 알고 "처리됨"을 모른다.

#7은 이 둘을 채운다.

## 2. 목표 · 목표 아님

목표
- G1. 개발자가 브리지 PC나 fleet PC에서 스크립트 하나로 그 운반 건을 일부 출고 강제 처리한다. 담은 것이 1개 이상이면 PARTIAL, 0개면 CANCELLED(`OPERATOR_ABORT`)가 된다. 보류 건도 같다(설계 검토 사항 Q-27, 2026-12-05, 12-04 연동 시험 R-2. 그 전 D-05f-5는 보류 0개를 접수됨으로 되돌림).
- G2. 안전 확인 입력을 받은 뒤에만 보낸다(D-05f-3). 입력은 `admin_action`에 남는다(D-05f-4).
- G3. fleet이 `ReportCommand`를 브리지에 보낸다. Hello 뒤에만 보내고, 실패하면 포기 없이 다시 보낸다(IR-22 · IR-40, #5 설계 Q2). 그 결과 화면 카드가 "처리됨"까지 가고 `admin_action.final_result`가 채워진다.
- G4. 스크립트는 WS 없이 결과를 읽어 한 줄로 보여 준다.

목표 아님
- `force_partial` 말고 다른 명령을 스크립트로 여는 것(D-05f는 이 명령 하나).
- 팔 상태를 모르면서 담기가 멈춤 중이거나 [복구]를 기다리는 건을 받게 하는 것(6장 2번, 사용자 결정 대기. 정해지면 주문 코어 조건만 바뀌고 이 설계는 그대로).
- fleet이 다시 켜질 때 보내지 못한 `ReportCommand`를 되살리는 것. 기억에만 두므로 재시작하면 잃는다. 브리지 쪽 기록은 "결과 모름"으로 남고 알림이 뜬다(#5 설계 4.2 ④ · ⑦).
- 인증. 관리자 화면과 같이 계정 번호로 권한을 본다(#5 설계 4.1).

하면 안 되는 것
- 확인 입력 없이 보내지는 길(오타 · 습관적 Enter 포함).
- 스크립트가 fleet 서비스를 직접 부르는 길(D-05f에서 버림: 기록이 없고 결과가 늦은 `NOT_FOUND`가 됨).
- 같은 명령이 두 번 실행되는 것. 다시 보낼 때는 늘 같은 `request_id`를 쓴다.

## 3. 지금 있는 것

| 무엇 | 어디 | 상태 |
|---|---|---|
| 관리 명령 API: `POST /api/admin/commands/{command}`(202, `Idempotency-Key`=`request_id`, 본문 `account_id` · `trip_id` · `via` · `confirm`), `GET /api/admin/commands/{request_id}`(+ `trip_status`) | `web/app.py`, `core/admin_commands.py` | 있음(#5). `via` · `confirm`은 `admin_action.payload`에 그대로 저장 |
| 관리자 스냅샷 `GET /api/snapshot?view=admin`: `trips`(끝나지 않은 운반 건: `trip_id` · `status` · `robot_id`(Pode) · `items`의 주문 · 담음 · 못 담음 수), `robots`(팔 포함, `robot_id` · `fault` · `trip_id`) | `core/snapshot.py`, `ros/convert.py` | 있음. 팔 줄의 `trip_id`는 fleet이 그 팔이 담는 운반 건을 싣는다(`adapters.arm_status`). 앱이 죽어 `fault=COMM_LOST`여도 실린다 |
| 브리지 `ReportCommand` 서버: 처음 끝 상태면 `final_result`를 쓰고 `command_result` 사건을 냄. 중복 · 늦은 결과도 `accepted=true`. `accepted=false`는 DB 오류뿐 | `core/commands.py` | 있음 |
| fleet 관리 명령 결과: `report_command(...)`가 메모리 `deque`에만 쌓음 | `fleet_manager_node.py:924-930` `TODO(TT-27)` | **#7에서 채움** |
| fleet 보고 큐: Hello 뒤에만, (종류, 키)마다 칸 하나, 실패하면 1 → 2 → 4 → 8 → 10 s(±20%)로 포기 없이, 답 기다리는 수 상한 | `report_queue.py` | 있음. 종류 `COMMAND`를 더함 |
| DB 없는 브리지 대역이 `ReportCommand`에 답함 | `tools/board_trips_stub.py` | 있음(PR-1) |

## 4. 방법

### 4.1 고른 길

| 부분 | 고른 길 | 버린 길과 까닭 |
|---|---|---|
| 스크립트가 보내는 곳 | 브리지 관리 API(`POST` · `GET`) | fleet 서비스 직접 호출: D-05f에서 버림(기록 없음, 늦은 `NOT_FOUND`) |
| 스크립트 의존 | 파이썬 표준 라이브러리만(`urllib` · `json` · `uuid`). `python3 <경로>`로 venv · ROS 없이 실행 | `requests` · `websockets` 등: fleet PC에 브리지 venv가 없을 수 있다. 결과는 `GET`으로 읽으므로 WS가 필요 없다 |
| 스크립트 위치 | `pc/service_bridge/service_bridge/tools/abort_trip.py`(`python -m service_bridge.tools.abort_trip`로도, 파일 경로로도 실행) | 저장소 `tools/` 아래: 브리지 시험(`pc/service_bridge/test`)과 떨어져 시험 틀을 새로 만들어야 한다 |
| fleet 송신 | `report_queue.py`에 종류 `COMMAND`를 더하고, 노드는 클라이언트 하나와 답 처리 한 갈래만 더함(#5 설계 Q2 결정) | 노드에 따로 보내는 고리: 다시 보내기 규칙이 둘이 되고 팀원 파일을 더 많이 고침. 브리지가 202의 `accepted`를 끝 상태로 씀: Q2에서 버림 |

### 4.2 스크립트 흐름

```
$ python3 pc/service_bridge/service_bridge/tools/abort_trip.py --url http://192.168.0.10:8000 --account 3
진행 중인 운반 건 (팔이 담는 중):
  1) T-20261203-0004-1  FILLING  pode_1  arm_left (통신 끊김)  담음 2 / 주문 5
  2) T-20261203-0005-1  FILLING  pode_2  arm_right            담음 0 / 주문 3
번호를 고르세요 [1-2]: 1

T-20261203-0004-1 · pode_1 · arm_left(통신 끊김) 을 일부 출고 강제 처리합니다.
  담은 것 2개는 출고, 남은 3개는 못 담음이 됩니다. (0개면 취소됩니다)
  팔이 멈추고 작업 구역이 빈 것을 눈으로 확인한 뒤에만 계속하세요. (그만두려면 Enter)
어느 단계에서 멈춘 것으로 추측되나요?
  1) 인식(캡처 · 물체 찾기)       2) 접근 계획(IK · 경로)    3) 미세조정
  4) 집기 실행(접근 · 하강 · 집기)  5) 바구니로 이동           6) 바구니에 놓기
  7) 복귀(놓은 뒤 · 실패 뒤)       8) 모름
번호: 2
사유나 본 것을 적어 주세요 (5글자 이상): 두 번째 상품 PLAN code=99999 반복
보냄 (request_id 6f1c2a0e-…). 결과를 기다립니다…
fleet이 받음 → 처리됨: 일부 출고(PARTIAL). 운반 건 상태 PARTIAL
```

1. **목록 읽기.** `GET /api/snapshot?view=admin`. 팔 줄(`robots` 중 contract의 팔 이름) 가운데 `trip_id`가 있는 것을 `trips`와 이어 보여 준다. 팔 상태(`fault`)를 사람 말로 붙인다(`COMM_LOST` → 통신 끊김).
   - 보류(HELD) 건도 목록에 넣는다. 팔과 이어지지 않으면 팔 칸은 "-"로 둔다.
   - 팔 상태가 정상(`fault=NONE`)인 건도 목록에 넣되, "앱이 살아 있으면 앱의 개발자 강제 종료를 쓰세요. fleet이 거절할 수 있습니다" 한 줄을 붙인다. 받을지는 fleet이 판단한다(IR-60, 웹도 상태를 보지 않음). 지금 주문 코어는 팔 상태를 아는 담는 중 건을 거절하므로(`FORCE_NOT_HELD`) 정상인 팔을 끊을 일은 없다. **(설계자 판단)**
   - 팔과 이어지지 않은 담는 중 건도 보낼 수 있다. 다만 "팔을 알 수 없습니다(fleet 상태가 브리지에 오지 않을 수 있음). 현장의 두 팔을 모두 확인하세요" 한 줄을 붙인다. 확인은 팔 이름 대조가 아니라 사람의 눈과 단계 · 설명 입력으로 하므로(2번), 팔을 몰라도 막지 않는다. **(설계자 판단)**
   - `--trip <id>`를 주면 고르기를 건너뛴다. 목록에 없는 번호면 그대로 보내지 않고 멈춘다(오타 막기).
2. **안전 확인과 멈춘 단계 기록(D-05f-3, 6장 1번 2026-12-03 사용자 결정).**
   - 먼저 고른 건을 한 줄로 다시 보여 준다: 운반 건 번호 · Pode · 팔(상태) · 담은 수. 다른 건을 고른 실수는 이 줄을 읽고 잡는다(9장 한계).
   - "팔이 멈추고 작업 구역이 빈 것을 눈으로 확인한 뒤에만 계속하세요"를 보여 준다.
   - "어느 단계에서 멈춘 것으로 추측되나요?"를 묻고 단계를 고르게 한다. 단계 목록은 4.3의 표(Phody 앱의 단계)를 따른다. **(2026-12-03 사용자 결정. 목록은 신초희 님 확인 대기, 6장 1번)**
   - 이어서 사유나 본 것을 받는다(IK 실패인지, 충돌인지, 그 밖인지 등). 앞뒤 공백을 뺀 글자 수가 5 이상이어야 한다(한글 · 영문 모두 한 글자씩).
   - 빈 입력(Enter)이면 아무것도 보내지 않고 끝낸다(종료 코드 1). 5글자 미만이면 다시 묻고, 세 번 모자라면 보내지 않고 끝낸다.
3. **보내기.** `POST /api/admin/commands/force_partial`. `Idempotency-Key`는 새 UUID 하나, 본문은 `{"account_id", "trip_id", "via": "script", "confirm": {...}}`(4.3).
   - 202 → 4로.
   - 400 · 403 · 404 · 409 → 답의 코드와 문구를 보여 주고 끝(종료 코드 1). 다시 보내지 않는다.
   - 망 오류 · 503 → **같은 키**로 1초 간격 최대 5번 다시 보낸다. 그래도 안 되면 "결과 모름"과 `request_id`를 보여 주고 끝(종료 코드 3). 같은 키라 나중에 다시 보내도 두 번 실행되지 않는다.
4. **결과 읽기.** 1초마다 `GET /api/admin/commands/{request_id}`, 최대 45초(브리지 보내기 창 15 s + fleet 결과 한도 30 s).
   - `final_result`가 차면 멈추고 보여 준다: `ACCEPTED` → "처리됨" + `trip_status`, `REJECTED` → "거절: 사유", `UNCONFIRMED` · `TIMEOUT` → "결과 모름".
   - 45초가 지나도 비어 있으면 지금 `result`(보냄 · fleet이 받음)와 `request_id`를 보여 주고 끝(종료 코드 3).
   - `GET`이 망 오류면 다음 1초에 다시 읽는다.
5. **종료 코드.** 0 처리됨(`ACCEPTED`), 1 거절 · 보내지 않음 · 입력 오류, 2 사용법 오류, 3 결과 모름.
6. **다시 확인 모드.** `--status <request_id>`는 1 ~ 3을 건너뛰고 4만 한다. "결과 모름"으로 끝난 뒤, 늦게 온 fleet 결과(`UNCONFIRMED` → 끝 상태, #5 설계 4.6)를 볼 때 쓴다. 결과 모름으로 끝날 때 이 명령줄을 그대로 보여 준다. **(설계자 판단)**

**접속 정보(로드맵 4장 #7):**
- 주소: `--url`, 없으면 환경 변수 `IPONIC_WEB_URL`, 없으면 `http://localhost:8000`. 브리지 PC에서는 기본값으로 되고, fleet PC에서는 브리지 PC 주소를 준다. 브리지 웹은 `IPONIC_WEB_HOST=0.0.0.0`(기본)으로 열려 있다.
- 계정: `--account`, 없으면 `IPONIC_ADMIN_ACCOUNT`. 둘 다 없으면 "계정 번호가 필요합니다(관리자 화면 주소의 `?account=` 값)"를 보여 주고 끝(종료 코드 2). 권한은 웹이 본다(`ADMIN` · `DEV`가 아니면 403).
- README(`pc/service_bridge/README.md`) 도구 표에 한 줄을 더하고, 실행 위치별 예를 적는다.

### 4.3 `confirm`에 남기는 것

```json
{ "method": "interactive",
  "stage": "PLAN",
  "note": "두 번째 상품 PLAN code=99999 반복",
  "arm": "arm_left",
  "statement": "팔 멈춤 · 작업 구역 빔 확인" }
```

- `method`: `interactive`(대화식 입력), `flag`(시험용 비대화식 `--stage ik --note "…"`. 설명 5글자 규칙은 같게 검사).
- `stage`: 아래 표의 값. `arm`: 목록에서 이어진 팔, 모르면 빈 값.

**단계 목록 (Phody 앱 `origin/phody-fleet` 7fc809e, 2026-11-30 기준에서 뽑음)**

담기 한 번은 아래 순서로 돈다. 앱은 멈출 때 `pause_motion(reason, stage=…)`로 단계와 사유를 앱 기록(`recovery`)에 남긴다(`sam_multi_real.py`). 스크립트의 단계 값은 이 이름을 따른다.

| 번호 | 스크립트 값 | 화면 말 | 앱 쪽 이름 | 이 단계에서 본 멈춤 예(앱 작업 기록 · 코드) |
|---|---|---|---|---|
| 1 | `CAPTURE` | 인식(캡처 · 물체 찾기) | fleet 진행 `CAPTURING` | 물체 안정 판정이 20초 안에 안 됨 |
| 2 | `PLAN` | 접근 계획(IK · 경로) | 작업자 단계 `PLAN` | `POSE PLAN code=99999`, `Target outside configured …`, 계획기가 시작 안 됨 (IK · 경로 실패가 여기) |
| 3 | `FINE` | 미세조정 | `FINE` | `AUTO FINE PAUSED: selected object not stable` |
| 4 | `EXECUTE` | 집기 실행(접근 · 하강 · 집기) | `EXECUTE`, fleet 진행 `PICKING` | 실행 전 관절 상태가 낡음, 게이트 잠금(`latched` · `physical stop`) (충돌 · 물리 정지가 여기) |
| 5 | `TO_BASKET` | 바구니로 이동 | `STAGE2_ENTER`, fleet 진행 `TO_BASKET` | 이동 작업자 실패 |
| 6 | `PLACE` | 바구니에 놓기 | `STAGE3_PLACE`, fleet 진행 `PLACING` | 놓은 뒤 TCP 높이가 안 맞음 |
| 7 | `RETURN` | 복귀(놓은 뒤 · 실패 뒤) | `STAGE2_RETURN`, `MISS_RETURN`, `RESET_RETURN`, fleet 진행 `RETURNING` | 복귀 뒤 관절이 안정되지 않음 |
| 8 | `UNKNOWN` | 모름 | – | 앱이 죽어 볼 수 없음 |

- 사유(IK · 충돌 · 그 밖)는 단계와 다른 축이라 설명 글에 쓴다. 예: 2번 + "IK 실패 99999 반복", 4번 + "케이스 벽에 부딪힘".
- 이 이름들은 아직 `dev`에 없는 Phody 브랜치의 것이고, 앱의 fleet 진행 값에는 `TODO(DECIDE-3)`(팀이 정하면 바꿈)가 달려 있다. 목록은 신초희 님 확인을 받는다(6장 1번).
- 기록을 보는 곳은 DB `admin_action.payload -> 'confirm'`이다(예: `SELECT payload->'confirm'->>'stage', count(*) FROM admin_action WHERE payload->>'via' = 'script' GROUP BY 1`). 화면에 보여 주는 것은 이번 범위 밖이다.
- 웹은 `confirm`을 보지 않고 그대로 저장한다(#5 설계 4.1). 확인을 강제하는 곳은 스크립트뿐이다. 이 한계는 README에 적는다. 같은 API를 직접 부르면 확인 없이도 보낼 수 있다(버튼도 같은 API를 쓰고 자체 확인 창을 가짐).

### 4.4 fleet `ReportCommand` 송신

**`report_queue.py`(사용자 파일)**
- 종류 `COMMAND = "command"`를 더한다. 칸 키는 `(COMMAND, request_id)`.
- 새 메서드 `add_command(report)`: 결과 하나를 넣는다. 같은 `request_id` 칸에 기다리는 것이 있으면 최신으로 바꿔 끼운다(`UNCONFIRMED`를 기다리던 중 끝 상태가 오면 끝 상태만 보냄. 브리지는 NULL → 끝 상태를 바로 받는다). 보내는 중인 것이 있으면 그 답 뒤에 보낸다.
- 보내는 규칙은 `ReportTrip`과 같다:
  - epoch를 받기 전에는 보내지 않는다(IR-22). `ReportCommand`에는 epoch 칸이 없지만 브리지가 준비된 뒤에 보내는 규칙은 같다.
  - 답을 기다리는 수 상한(IR-41)에는 **세지 않는다.** 관리 명령 결과는 드물고(사람이 누를 때만), 같이 세면 밀린 `ReportTrip` 뒤에서 기다리다 fleet 결과 한도(30 s)와 스크립트 대기(45 s)를 넘길 수 있다. `request_id`마다 한 번에 하나만 보내는 것은 칸 규칙이 지킨다. **(설계자 판단)**
  - 답 없음 · 한도 넘김 · `accepted=false` → 1 → 2 → 4 → 8 → 10 s(±20%)로 포기 없이 다시 보낸다. 브리지는 DB 오류일 때만 `false`를 주므로 같은 결과가 쌓이지 않는다.
  - `accepted=true` → 칸을 지운다.
- 늦은 답과 바꿔 끼우기: 지금 큐의 칸 규칙을 그대로 쓴다. 답은 요청 번호(key)로 찾고, 답이 오면 `sending`만 비우며 `waiting`은 남긴다. 칸은 `waiting`도 비었을 때만 지운다. 그래서 `UNCONFIRMED`를 보내는 중에 끝 상태가 들어오고 그 뒤 `UNCONFIRMED`의 답이 와도, 끝 상태는 지워지지 않고 다음 차례에 나간다. 한도를 넘겨 버린 요청의 늦은 답은 모르는 key라 무시된다. 시험으로 묶는다(7장).
- `ReportTrip`을 먼저 보내지 않는다(운반 건 보고가 아님). `report_n`도 늘리지 않는다.
- 요청 칸(ROS 타입 아님) `CommandReport(request_id, command, target, result, reason, detail, stamp)`. `stamp`는 결과가 만들어진 때(`report_command`가 불린 때)로, 다시 보낼 때도 그대로 쓴다(IR-42 "보내는 쪽 시각").
- `request_id`가 빈 결과는 넣지 않는다. 브리지 거치지 않고 손으로 부른 명령(`ros2 service call` 등)이라 브리지에 행이 없고, 보내면 늦은 결과 알림(`NOT_FOUND`)만 쌓인다. 빈 값이 아닌 모르는 번호는 보낸다(브리지가 알림으로 남김, #5 설계 4.6 "스크립트가 fleet을 직접 부름").

**`fleet_manager_node.py` · `adapters.py`(박정욱 님 파일, 5장 협의 뒤)**
- `_report_clients`에 `COMMAND: create_client(ReportCommand, name("report_command"), callback_group=inbox)`를 더한다.
- `_REQUEST[COMMAND] = adapters.report_command_request`. `adapters.py`에 함수 둘을 더한다: `report_command_request`(`CommandReport` → `ReportCommand.Request`, `stamp`는 `to_time`)와 `report_command_accepted`(응답의 `accepted` 읽기).
- `_report_answered`에 `COMMAND` 갈래: `accepted = bool(response.accepted)`. 지금은 TRIP이 아니면 ORDER로 처리하므로 명시해 갈라야 한다.
- `report_command(...)`의 `TODO(TT-27)`를 `self._reports.add_command(...)`로 바꾼다. `deque`와 로그 한 줄은 그대로 둔다(기존 시험 `test_node_admin.py`가 씀).
- 바뀌는 줄은 +45/−5줄이다(두 협의 문서의 줄 표와 같다).

**대역 · 가짜 실행:** contract에서 `report_command`는 `not_in_fake: true`다. 가짜 시나리오는 PR-1의 브리지 대역이 답한다. 대역 없이 가짜 로봇만 띄우면 Hello가 없어 보내지 않고 쌓이기만 한다(지금 `ReportTrip`과 같음).

### 4.5 화면 · 문서에 생기는 변화

- 관리자 화면: `command_result`가 오므로 카드가 "처리됨"까지 간다. #5 설계 4.5의 "처리됨 (#7 뒤)" 줄이 살아난다. 화면 코드는 바꾸지 않는다.
- `통신_규칙.md`: IR-40 표에 `ReportCommand` 줄이 없으면 `ReportTrip` 값을 따른다고 한 줄 더한다(`report_queue.py`의 `TODO(Q-09)`와 같은 처리).
- 로드맵: 3장 #7 행 상태, 4장 #7(안전 확인 형식 · 접속 정보)의 답, ⑥ 결과 보고 칸의 "fleet 송신은 #7" 문구를 바꾼다.
- `서비스_브리지_기술_조사.md`, 인터페이스: 바뀌지 않는다(`ReportCommand` 칸 그대로).

## 5. 팀원 파일 협의

`fleet_manager_node.py` · `adapters.py`는 박정욱 님 파일이다. 코드보다 먼저 협의 문서를 쓴다(사람용 · AI용 두 가지, 서문에 브랜치 정보).
- 위치: `reports/스프린트_5회차/협의_fleet_ReportCommand_송신_2026-12-03_사람용.md` · `…_AI용.md`
- 내용: 바꾸는 줄(4.4), 까닭(#5 설계 Q2 · IR-60), 큐 규칙이 `ReportTrip`과 같다는 것, 시험, 되돌리는 법.
- 순서: 협의 문서 → 구현은 이 브랜치에서 진행 → 박정욱 님 검토는 GitHub PR(PR-2)에서 요청하고, `dev` 병합 전에 확인을 받는다(2026-12-03 사용자 결정, 6장 3번). #5 설계 Q2 "알리고 검토를 받는다"를 이렇게 풀었다.

## 6. 사용자에게 확인할 것

### 1. 안전 확인 형식 (D-05f-3, 로드맵 4장 #7) — 사용자 결정(2026-12-03), 세부 하나 확인 필요

**무엇을 막으려는가.** 앱이 죽었다고 팔이 멈췄다는 보장은 없다. 팔이 아직 움직이거나 사람이 작업 구역에 있는데 강제 처리하면, fleet은 그 운반 건을 끝내고 다음 일을 진행한다. 그래서 "팔이 멈추고 작업 구역이 빈 것을 눈으로 확인했다"는 입력을 받은 뒤에만 보낸다(D-05f-3). 확인이 막아야 하는 실수는 둘이다.
- 확인하지 않고 습관처럼 넘어가는 것
- 다른 운반 건(다른 팔)을 고르는 것. 목록에 두 건이 보일 때 번호를 잘못 고르기 쉽다.

처음 검토한 안은 (가) `y/N` 한 번, (나) 팔 이름 직접 입력(그 운반 건을 담는 팔과 대조), (다) 명령줄 플래그만이었다.

**결정(2026-12-03, 사용자):** 팔 이름 대신 "어느 단계에서 멈춘 것으로 추측되나요?"를 묻고, 사유나 단계를 5글자 이상 입력받는다.
- 까닭: 멈춘 원인이 IK(역 계산)인지, 충돌인지, 그 밖인지를 기록으로 남기기 위해서다. 팔로 구분하는 것은 제한적이다(팔과 이어지지 않은 건, 원인 기록이 남지 않음).
- 확인 효과: 5글자 이상을 직접 써야 하므로 습관처럼 넘어가는 실수를 막는다. 확인 입력이 그대로 사고 기록이 된다.
- 잃는 것: 팔 이름 대조가 잡던 "다른 건을 고른 실수"는 자동으로 잡히지 않는다. 고른 건을 한 줄로 다시 보여 주어 사람이 읽고 잡게 한다(4.2의 2, 9장 한계).
- 시험용 비대화식 플래그 `--stage` · `--note`를 둔다. 설명 5글자 규칙은 똑같이 검사한다.

**사용자 보충(2026-12-03):** IK · 충돌 · 그 밖은 예시였다. 자세한 단계는 Phody 브랜치(`origin/phody-fleet`)에서 확인한다. → 4.3 "단계 목록"에 앱 코드 · 작업 기록에서 뽑은 8단계를 적었다.

**결정(2026-12-03, 사용자):** 1번 안. 단계를 번호로 고르고(4.3 표의 8개), 사유나 본 것을 5글자 이상 쓴다.

**남은 확인:**
1. ~~단계를 번호로 고르고(4.3 표의 8개), 사유나 본 것을 5글자 이상 쓰는 모양으로 할까요?~~ → 위 결정
   - 좋은 점: 번호 하나만 더 누르면 되고, 나중에 단계별로 셀 수 있다(4.3의 SQL). 자유 글만 받으면 "IK" · "역계산" · "plan 실패"처럼 흩어져 세기 어렵다.
   - 나쁜 점: 앱 단계 이름이 바뀌면 목록도 바꿔야 한다. 목록은 스크립트 한 곳의 표라 고치기 쉽다.
2. 단계 목록을 신초희 님께 확인받을까요? 앱의 fleet 진행 값이 아직 확정 전(`TODO(DECIDE-3)`)이다. 5장 협의 문서와 함께 짧게 묻는 것을 제안한다.

### 2. 멈춤 · [복구] 기다림 중 팔 상태 모름 건 (최종 검토에서 나온 질문) — 결정 대기, #7 범위 밖

지금 주문 코어는 "담는 중 + 팔 상태 모름 + 담기 목표를 기다리는 중"일 때만 받는다. 담기가 멈춤 중이거나 [복구]를 기다리다 앱이 죽은 건은 거절되고, 이번 회차에는 끝낼 길이 없다. 받기로 하면 주문 코어 조건 한 줄과 시험만 바뀐다. 스크립트는 거절 사유를 그대로 보여 주므로 어느 쪽이든 이 설계는 바뀌지 않는다.

### 3. 팀원 파일 순서 (5장)

**결정(2026-12-03, 사용자):** 협의 문서를 먼저 쓰고 코드는 이 브랜치에서 진행한다. 박정욱 님 검토는 GitHub PR 때 요청한다.

## 7. 시험

| 무엇 | 시험 | 기대 |
|---|---|---|
| 큐 `COMMAND` | `pc/fleet_manager/test/test_report_queue.py`에 더함(ROS 없음) | epoch 전에는 내지 않음 · 답 없음 · `false`면 늘어나는 간격으로 다시 · `true`면 칸 지움 · 같은 `request_id` 바꿔 끼우기 · 보내는 중이면 답 뒤에(`UNCONFIRMED` 답이 끝 상태를 지우지 않음) · `ReportTrip`이 상한까지 차 있어도 명령 결과는 나감 · `report_n` 그대로 · 빈 `request_id`는 넣지 않음 |
| 노드 연결 | fleet_manager 노드 시험에 가짜 `/bridge/hello` · `/bridge/report_command` 서버를 두고 `force_partial`을 부름 | 서버가 같은 `request_id` · 결과를 받음. 서버가 처음 한 번 `accepted=false`면 다시 받음 |
| 스크립트 | `pc/service_bridge/test/test_abort_trip.py`(표준 `http.server`로 가짜 웹을 띄움, ROS · DB 없음. 기다리는 시간은 인자로 줄여 시험) | 빈 입력이면 POST가 0번 · 설명이 5글자 미만이면 다시 묻고 세 번 모자라면 POST 0번(공백만은 0글자) · 맞으면 `via=script`, `confirm`의 `stage` · `note` · `arm` 칸 · 503 뒤 같은 키로 다시 · 4xx는 다시 보내지 않음 · `final_result`가 차면 멈춤 · 대기 한도를 넘으면 코드 3과 `--status` 안내 · 목록에 없는 `--trip`은 보내지 않음 · `--stage` · `--note`(5글자 미만이면 보내지 않음)로 비대화식 · 팔과 이어지지 않은 건은 경고와 함께 보내짐(`arm` 빈 값) · `--status`는 POST 없이 GET만 |
| 끝까지 (손으로, 기록 남김) | 가짜 로봇 + 브리지(`mode:=TEST`, 시험 DB `service=ifp_test`) | 가짜 작업대에는 팔 통신 끊김 고장 종류가 없다(`comm_loss`는 Pode 전용). 그래서 `sim/`을 고치지 않고, 담는 중에 `fake_workcell` 프로세스를 멈춰 팔 상태가 끊기게 한다(앱이 죽은 것과 같음). fleet이 팔 상태 모름으로 막은 뒤 스크립트 실행 → 20분 기다리지 않고 PARTIAL(담은 것 ≥ 1) 또는 CANCELLED(0개). `admin_action.final_result=ACCEPTED`, 관리자 화면 "처리됨". 자동 시험으로 만들지 않고 절차와 결과를 계획의 마지막 작업 기록에 남긴다 **(설계자 판단)** |
| 기존 | 전체 시험 · 가짜 시나리오 11개 | 그대로 통과(대역이 `ReportCommand`에 답하므로 시나리오에 영향 없음) |

## 8. 구현 순서 (계획에서 작업으로 나눔)

1. 협의 문서(5장)
2. `report_queue.py` `COMMAND`와 시험
3. 노드 · `adapters.py` 연결과 시험(1번 협의 내용대로)
4. 스크립트와 시험, README
5. 문서(로드맵 · 통신 규칙)와 끝까지 시험

## 9. 위험 · 한계

- **다른 건을 고른 실수는 자동으로 잡지 않는다.** 팔 이름 대조를 하지 않기로 했으므로(6장 1번), 고른 건을 다시 보여 주는 한 줄을 사람이 읽는 데 기댄다. 잘못 끝낸 건은 되돌릴 수 없다(PARTIAL · CANCELLED는 끝 상태).
- **확인은 스크립트에만 있다.** API를 직접 부르면 확인 없이 보낼 수 있다(4.3). 개발용 도구라 받아들이고 README에 적는다.
- **fleet 재시작 때 보내지 못한 결과를 잃는다.** 브리지에는 "결과 모름"과 알림이 남는다(2장).
- **결과 모름 알림은 늦은 끝 결과가 와도 닫히지 않는다.** #5 설계 4.6의 한계 그대로.
- **팔과 운반 건의 이음은 fleet 상태 발행에 기댄다.** 브리지가 fleet 상태를 못 받는 중이면 팔 칸이 "-"가 되고, 고른 건을 다시 보여 주는 줄에서 팔 칸이 "-"로 보인다(확인 자체는 그대로 멈춘 단계 + 사유다. 6장 1번).
