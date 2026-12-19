# 7회차 12-17 시험 보완 · TT-92 확인 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 12-17 시험에서 드러난 보완 다섯 가지와 TT-92 완료 확인을 브리지 · 관리자 화면 · 시험 주문 도구에 넣는다.

**Architecture:** 모두 주문·운영 관제 담당 파일 안에서 끝난다. contract · 명세 · DB 스키마 · fleet 파일은 바꾸지 않는다.
- 로그는 rclpy 없이 불러지는 새 모듈에서 설정한다(CI pytest는 ROS 없이 돎).
- P-5는 관리 명령 최종 결과를 적는 같은 트랜잭션에서 알림을 닫는다.
- 화면 두 가지(C-1 · C-2)는 PR #86(비상정지 브리지 · 화면)이 만든 `commandView`의 꺼진 버튼 · 까닭(`disabled` · `note` · `buttonNotes`) 위에 얹는다.

**Tech Stack:** Python 3.12 · FastAPI · psycopg 3 · pytest, 관리자 화면 ES 모듈 JS(`test/*.test.js`, `run_headless.sh`)

**Spec:** `docs/superpowers/specs/2026-12-17-sprint7-test-followup-design.md` 4판

- **판** v0.4 · 2026-12-18(금). v0.4: Task 7 Step 1 명령에 작업 공간 source 더함. 이전 v0.3 · 2026-12-17(목) 밤. 설계 4판(P-5 신호 = 관리 명령 최종 `ACCEPTED`, 사용자 12-17)을 따름. v0.3: Codex 2차 리뷰 반영(맨 끝 표).
- **기준 코드** `origin/dev` `52511dc`(#86 병합 포함). 줄 번호는 모두 이 판에서 다시 읽었다. TT-120(비상정지 fleet, 로컬 `feat/e-stop-core-fleet`)은 아직 dev에 없다.
- **경로 줄임:** `sb/` = `pc/service_bridge/service_bridge/`, `st/` = `sb/web/static/`, `t/` = `pc/service_bridge/test/`

## Global Constraints

- **시점(설계 3판):** 12-18 시험 전에는 Task 0 · 1(C-3)만 한다. Task 2 ~ 6은 비상정지(TT-120 · TT-119) 구현과 12-18 시험 뒤에 한다. Task 4 Step 6(비상정지 보류로 [다시 투입] 막기)은 TT-120이 dev에 **병합된 뒤**에만 한다(설계 4-3).

- 화면 말에 내부 이름(fleet, central, DB, 코드 값)을 쓰지 않는다. 거절 까닭 코드는 지금처럼 `commandRejectText`의 괄호 안에만 남는다.
- contract · 명세 · DB 스키마는 바꾸지 않는다. 새 사건 · 새 칸 · 마이그레이션 없이 끝낸다.
- 두 번 보내기를 막는 기존 동작(같은 키로 다시 보냄, 결과 전 버튼 끔, `COMMAND_WAIT_MS` 30초 확인)을 바꾸지 않는다.
- C-2 상수는 `COMMAND_SLOW_MS = 5000`, 글은 "응답이 늦습니다. 다시 누르지 말고 기다려 주세요".
- C-3 로그 형식: `2026-12-17 19:43:02.123 [INFO] [이름] 내용`. 파일 `~/iponic_logs/bridge/bridge.log`, 자정 교체, 14개 보관, 지난 파일 `bridge.log.YYYY-MM-DD`. 위치는 환경 변수 `IPONIC_BRIDGE_LOG_DIR`로 바꿈.
- B-1 `--keep-run` 출력: "작업 상태 그대로(진행 중이면 바로 배정됨)".
- 명령은 모두 저장소 루트에서, 브리지 가상환경의 Python(`PY=~/venv/iponic/bin/python`, 아래 명령의 `"$PY"`. [개발 규칙](../../개발_규칙.md) "주문 처리(브리지) 개발 환경")으로, 경로는 루트부터 다 적어 친다(`python3` · `test/...` 쓰지 않음). 브리지 pytest는 늘 `IFP_PG_DSN=service=ifp_test_admin`을 붙인다. `t/conftest.py:24-28`이 수집 때 이 값을 읽고 없으면 종료 2로 끝나기 때문이다(DB를 쓰지 않는 시험 파일도 같음). 한 번에 한 세션만. 포트 8000 · 8100을 쓰지 않는다. `ifp_test` · `ifp_mode_test`를 지우지 않는다.
- 새 시험 파일은 모듈 머리에서 `rclpy`를 import하지 않는다. PR 전에 ROS를 끈 셸에서 `pytest --collect-only -q`로 확인한다.
- 커밋 끝 줄: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. push · PR은 사용자가 요청할 때만, `ci-ros` 라벨은 붙이지 않는다.

## Review Focus

1. **uvicorn이 핸들러를 덮어씀.** 실제 서버 시작(`uvicorn.Config`) 뒤에도 파일 핸들러가 살아 있어야 한다. → Task 1 `test_uvicorn_config_keeps_file_handler`
2. **`manual_ship`이 아닌 명령의 `ACCEPTED`.** 같은 Pode의 [다시 투입] 등이 받아들여져도 교환 실패 알림은 열려 있어야 한다. → Task 3 `test_other_command_accepted_keeps_swap_failed_open`
3. **결과 모름 뒤에 온 늦은 `ACCEPTED`(표 2번 줄).** 이때도 닫아야 한다. → Task 3 `test_unconfirmed_then_accepted_closes`
4. **망 오류로 같은 키로 다시 보냄.** 늦음 안내가 옛 타이머로 새 시도에 붙지 않아야 한다. 요청 번호가 같으니 시작 시각으로 가린다. → Task 5 "slow: 같은 요청 번호로 다시 시작하면 옛 타이머 무시"
5. **되살린 보류가 끝나면 [다시 투입]이 다시 켜짐.** 보류가 `HELD`에서 끝 상태로 바뀌면 버튼이 켜지고 까닭 줄이 사라져야 한다. → Task 4 "reinstate: 보류가 끝나면 다시 켜지고 까닭 없음"
6. **늦음 타이머가 전송을 막음.** 네 전송 경로가 저마다 다른 이름으로 키 · 요청 번호를 쥔다. 잘못된 변수를 쓰면 HTTP를 보내기 전에 멈춘다. → Task 5 경로별 "5초 전에 한 번 보냄"
7. **이전 창의 재시도 상태가 새 창에 쓰임.** 망 오류가 난 창을 닫고 새 창을 열면, 새 요청의 처음 보내기는 보류 재확인을 받아야 한다. → Task 4 `reinstateSendBlocked`

---

### Task 0: 설계 4판 · 계획 커밋

**Files:**
- Add: `docs/superpowers/specs/2026-12-17-sprint7-test-followup-design.md`(4판), `docs/superpowers/plans/2026-12-17-sprint7-test-followup.md`

- [ ] **Step 1:** 브랜치 `feat/sprint7-test-followup`(origin/dev `52511dc`, #86 병합 포함)인지 확인한다.
- [ ] **Step 2:** 커밋 전 훅의 순서를 따른다.
  1. spec-reviewer와 decision-scout를 돌리고 지적을 고친다.
  2. `git add`를 따로 부른다.
  3. `bash /home/ane/dev_ws/roscamp-repo-2/.claude/hooks/precommit-review.sh --mark`를 실행한다.
  4. 커밋한다: `docs: 7회차 시험 보완 설계 4판 · 구현 계획 (TT-92, P-5)`

### Task 1: C-3 로그 파일과 요청 줄

**Files:**
- Create: `sb/logging_setup.py`
- Modify:
  - `sb/main.py:83-94` (`_setup_logging`을 지우고 :135에서 `setup_logging()`을 부름. 부르는 곳은 이 줄과 `test_hello.py:263`뿐)
  - `sb/main.py:156` (`uvicorn.Config`)
  - `sb/web/app.py:586` 뒤 (미들웨어. 정적 마운트 `/`는 :1085)
  - `pc/service_bridge/README.md` "Hello 로그" 절(:191) 옆에 "로그 파일" 절
  - `t/conftest.py`, `t/test_hello.py:244-280`
- Test: `t/test_bridge_logging.py`, `t/test_web.py`

**Interfaces:**
- Produces:
  - `setup_logging(log_dir: str | None = None) -> None`
    - `log_dir`가 None이면 `IPONIC_BRIDGE_LOG_DIR`를 읽고, 그것도 없으면 `~/iponic_logs/bridge`를 쓴다.
    - 대상 로거는 `service_bridge`와 `uvicorn.error`다. 둘 다 INFO, `propagate=False`.
    - stderr 핸들러에는 `_bridge_handler`, 파일 핸들러에는 `_bridge_file_handler` 표시를 단다.
    - 두 핸들러는 모듈에 **한 객체씩**만 만들고, 두 로거가 같은 객체를 쥔다. 다시 불러도 새로 만들지 않고, 빠진 로거에만 붙인다. 파일 핸들러가 로거마다 따로면 자정 교체 뒤 한쪽이 옛 파일(이름이 바뀐 `bridge.log.날짜`)에 계속 쓴다(`TimedRotatingFileHandler`는 자기가 연 파일만 바꿈).
    - 형식은 `"%(asctime)s.%(msecs)03d [%(levelname)s] [%(name)s] %(message)s"`, `datefmt="%Y-%m-%d %H:%M:%S"`.
  - `_reset_for_tests() -> None`: 두 로거에서 표시 핸들러를 떼고 닫는다. 모듈에 둔 핸들러와 "경고 한 번" 표시도 비운다. 시험 정리용이다.
  - 요청 줄 로거 이름은 `service_bridge.http`다. 줄 모양:
    - 읽기: `GET /api/... 200 3.2ms`
    - 쓰기: `POST /api/admin/commands/manual_ship 202 12.3ms key=<uuid 또는 ->`

- [ ] **Step 1: 실패하는 시험을 쓴다** 새 시험 파일 머리에 도우미 `_flush()`를 둔다. `service_bridge` 로거의 핸들러 가운데 파일 핸들러(`logging.FileHandler` 갈래)를 모두 `flush()`한다. 새 모듈 `sb/logging_setup.py`는 `rclpy`를 import하지 않는다(`rclpy`는 `main.py`만 씀). 그래서 이 시험은 ROS 없이 돈다.

```python
def test_file_line_has_ms_and_name(tmp_path):
    setup_logging(str(tmp_path))
    logging.getLogger("service_bridge.x").info("hello")
    _flush()
    line = (tmp_path / "bridge.log").read_text().splitlines()[-1]
    assert re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3} \[INFO\] \[service_bridge\.x\] hello", line)

def test_twice_adds_each_handler_once(tmp_path):        # 두 번 불러도 stderr 1 · 파일 1
def test_both_loggers_share_one_file_handler(tmp_path):
    # service_bridge와 uvicorn.error의 파일 핸들러가 같은 객체(is), stderr 핸들러도 같은 객체
def test_env_dir_is_used(tmp_path, monkeypatch):         # IPONIC_BRIDGE_LOG_DIR
def test_bad_dir_warns_once_and_keeps_stderr(tmp_path, capsys):
    # log_dir가 파일 경로 → 예외 없음, stderr에 경고 한 줄, 파일 핸들러 0, stderr 핸들러 1
def test_uvicorn_error_goes_to_file(tmp_path):
def test_uvicorn_config_keeps_file_handler(tmp_path):   # Review Focus 1
    setup_logging(str(tmp_path))
    uvicorn.Config(FastAPI(), log_config=None, access_log=False)
    assert any(getattr(h, "_bridge_file_handler", False) for h in logging.getLogger("uvicorn.error").handlers)
def test_rotation_settings(tmp_path):                    # when='midnight', backupCount=14
def test_log_file_is_a_directory_warns_once(tmp_path):   # tmp_path/bridge.log가 폴더 → 경고 1, 파일 핸들러 0
```

- [ ] **Step 1-2: 옛 시험이 홈 폴더에 쓰지 않게 한다.**
  - `t/conftest.py`에 autouse 픽스처를 둔다. `IPONIC_BRIDGE_LOG_DIR`를 `tmp_path`로 돌린다.
  - 끝나면 `logging_setup._reset_for_tests()`를 부르고, `service_bridge` · `uvicorn.error` · `uvicorn.access` 로거의 수준 · `propagate` · `disabled`를 되돌린다. 시험마다 새 `tmp_path` 파일을 쓰게 하기 위해서다.
  - `test_hello.py:244-280`(`test_main_logging_emits_hello_info_without_raising_level`)도 고친다.
    - 가져오기를 `service_bridge.logging_setup.setup_logging`으로 바꾸고, `importorskip("rclpy")`를 지운다(이제 ROS 없이 돎).
    - `logging.config.dictConfig(uvicorn.config.LOGGING_CONFIG)`(:270)를 지운다. `dictConfig`는 전역 핸들러를 모두 닫으므로(`logging/config.py` `_clearExistingHandlers`) 로거 셋만 되돌려서는 다음 시험이 깨끗해지지 않는다. 대신 운영과 같은 `uvicorn.Config(FastAPI(), log_config=None, access_log=False)`를 두 `setup_logging()` 호출 사이에 둔다.
    - 단언: `service_bridge` 로거의 표시 핸들러가 stderr 1 · 파일 1, `propagate is False`. `apply_hello` 뒤 stderr 버퍼(:277 `setStream`)와 `tmp_path/"bridge.log"` 둘 다에 `Hello 받음: fleet boot_id=b1`과 `[INFO]`가 있다.
- [ ] **Step 2: 요청 줄 시험을 쓴다.** `t/test_web.py`의 `client` 픽스처를 쓰고(포트 없음), 로그는 기존 도우미 `log_of("service_bridge.http", logging.INFO)`(`t/conftest.py:114`)로 잡는다.
  - `test_request_line_for_get`: `GET /api/... 200`과 `\d+\.\dms`가 있고 `key=`는 없다.
  - `test_request_line_for_post_has_uuid_key`: `_cmd(..., key=k)` 뒤 줄에 `key={k}`가 있다.
  - `test_request_line_non_uuid_key_is_dash`: 키가 `"abc"`이면(400 답) 줄에 `key=-`가 있다.
  - `test_request_line_on_unhandled_error_is_500`: 새 라우트를 붙이지 않는다(`create_app` 뒤에 붙이면 먼저 등록된 정적 마운트 `/`(:1085)가 받아 404가 됨). 기존 API의 의존 함수에 예외를 넣는다.
    - `monkeypatch.setattr(service_bridge.web.app, "read_command", boom)`. `GET /api/admin/commands/{id}`(:1018)가 모듈 이름으로 부른다.
    - `TestClient(client.app, raise_server_exceptions=False)`로 그 주소를 부른다.
    - 단언: 응답 500, `service_bridge.http` 줄이 **정확히 하나**이고 그 줄에 `GET /api/admin/commands/` · ` 500 `이 있다.
- [ ] **Step 3: 실패를 확인한다.** 두 번 나눠 돌린다.
  - `IFP_PG_DSN=service=ifp_test_admin "$PY" -m pytest pc/service_bridge/test/test_bridge_logging.py -q` → `ModuleNotFoundError: service_bridge.logging_setup`
  - `IFP_PG_DSN=service=ifp_test_admin "$PY" -m pytest pc/service_bridge/test/test_web.py -k request_line -q` → FAIL
- [ ] **Step 4: 구현한다**
  - `logging_setup.py`
    - `TimedRotatingFileHandler(path, when="midnight", backupCount=14, encoding="utf-8")`를 쓴다.
    - 폴더 만들기와 파일 핸들러 만들기 어느 쪽에서든 `OSError`가 나면, 경고 한 줄을 남기고 두 로거 모두 파일 핸들러 없이 돌아간다. 경고는 한 번만이다.
  - `main.py`
    - `_setup_logging`(:83-94)을 지우고 :135에서 `setup_logging()`을 부른다(test_hello는 Step 1-2에서 새 모듈을 부름).
    - :156을 `uvicorn.Config(app, host=host, port=port, log_config=None, access_log=False)`로 바꾼다.
  - `app.py`
    - `FastAPI(...)` 바로 뒤에 `@app.middleware("http")`를 붙인다. `time.perf_counter()`로 시간을 잰다.
    - 키는 `uuid.UUID(k)` 검사를 통과할 때만 적는다.
    - 쓰기 메서드는 `POST`, `PUT`, `PATCH`, `DELETE`다.
    - `call_next`가 예외를 던지면 상태 500으로 요청 줄을 한 번 남기고 예외를 다시 올린다.
    - WebSocket은 HTTP 미들웨어를 거치지 않으므로 따로 다루지 않는다.
- [ ] **Step 5: 통과를 확인한다.** Step 3의 두 명령과 `IFP_PG_DSN=service=ifp_test_admin "$PY" -m pytest pc/service_bridge/test/test_hello.py -q`가 PASS여야 한다. ROS 없는 수집 검사는 Task 7 Step 2와 같다.
- [ ] **Step 6: README를 고친다.** `README.md:195`의 옛 형식(`[INFO] [시각] [로거]: 내용`, "stderr로만")을 새 형식과 파일 출력으로 바꾸고, "로그 파일" 절을 쓴다. 담을 것:
  - 위치, 교체 · 보관, 환경 변수
  - ROS 쪽 줄(`ReportCommand APPLIED …`)은 `~/.ros/log`에 있다는 것
  - 두 파일을 요청 번호(`Idempotency-Key` = `request_id`)로 잇는 법: `grep <uuid> ~/iponic_logs/bridge/bridge.log ~/.ros/log/latest/*.log`
- [ ] **Step 7: 커밋한다.** `feat(bridge): 브리지 로그를 날짜별 파일에, 요청마다 시각 · 걸린 시간 · 요청 번호 한 줄 (C-3)`

### Task 2: TT-92 웹 재전송 시험과 5차 시험 절차

**Files:**
- Modify:
  - `t/test_web.py` (`test_admin_command_replay_same_answer_wakes_once` 옆, :616)
  - `docs/시험_모드_실행_안내.md`: "## 4." 앞에 "3-1. [수동 출고 완료] 같은 요청 다시 보내기 (TT-92)" 절을 넣는다.

**Interfaces:**
- Consumes: Task 1 요청 줄. 절차에서 두 번째 요청이 파일에 남았는지 본다.

- [ ] **Step 1: 시험을 쓴다**

```python
def test_admin_manual_ship_replay_same_answer_wakes_once(client, conn, seeded):
    key = str(uuid.uuid4())
    first = _cmd(client, seeded, command="manual_ship", key=key, robot_id="pode2")
    again = _cmd(client, seeded, command="manual_ship", key=key, robot_id="pode2")
    assert first.status_code == again.status_code == 202
    assert again.json() == first.json()
    assert first.json()["target"] == "pode2"
    assert client.wake_cmd.count == 1
    assert _admin_actions(conn) == 1
```

- [ ] **Step 2: 실행한다.** 구현은 이미 있으므로(PR #58) 처음부터 PASS가 정상이다. FAIL이면 멈추고 보고한다.
  - Run: `IFP_PG_DSN=service=ifp_test_admin "$PY" -m pytest pc/service_bridge/test/test_web.py -k manual_ship_replay -q`
- [ ] **Step 3: 절차 절을 쓴다.** SQL은 모두 `docker exec -i db-pg-1 psql -U postgres -d ifp_mode_test -c "…"`로 친다. 담을 것:
  0. **대상 고르기.** 시험 주문은 상품 한 종류로 넣고, 담은 수가 1 이상인 운반 건으로 한다. 담은 수가 0이면 `SHIP` 줄이 생기지 않는다(`core/stock.py` `ship_stock` :247, `qty_placed > 0`인 상품만).
  1. **누르기 전에 적기.** 교환 실패 Pode의 운반 건 번호(`trip_id`), 주문 번호, 시험 시작 시각을 적는다. 열린 교환 실패 알림 번호도 적는다: `select alert_id from alert where code='SWAP_FAILED' and robot_id='<pode>' and status='OPEN'`.
  2. **누르기.** 출고 팔 카드의 [수동 출고 완료]를 눌러 창에서 그 Pode를 고른다(Pode 카드에는 이 버튼이 없음. `admin/state.js` `manualShipForm` :362). 브라우저 개발자 도구 네트워크 탭에서 그 요청의 `Idempotency-Key`와 본문(`via` 포함)을 그대로 복사한다. 요청 키는 브리지 로그 파일의 요청 줄로도 맞춰 본다.
  3. **다시 보내기.** 같은 키와 같은 본문으로 보낸다. 주소는 시험 브리지 주소이고, 8000 · 8100은 쓰지 않는다.
     `curl -s -X POST http://<브리지>/api/admin/commands/manual_ship -H 'Content-Type: application/json' -H 'Idempotency-Key: <uuid>' -d '<복사한 본문>'`
     두 답의 접수 결과(`result`)와 최종 결과(`final_result`)를 따로 적는다.
  4. **출고 반영을 기다린다.** 화면에서 그 운반 건이 출고로 바뀔 때까지, 또는 아래 출고 이력 줄이 생길 때까지.
  5. **한 번씩만 일어났는지 본다.**
     - 명령 기록: `select count(*) from admin_action where request_id='<uuid>'` = 1
     - 출고 이력(운반 건 번호로): `select count(*) from status_history where trip_id='<trip>' and to_status in ('SHIPPED','PARTIAL')` = 1
     - 재고(운반 건 + 상품으로): `select product_id, count(*) from stock_ledger where entry_type='SHIP' and trip_id='<trip>' group by product_id` → 상품마다 1
     - Pode 풀기: `MANUAL_SHIP_DONE`에는 요청 키가 없다(`fleet_core/manager_route.py:107`, 내용은 주문 번호와 결과). fleet 로그에서 그 Pode · 주문 번호 · 시험 시간대로 찾아 한 줄인지 본다.
     - 알림 닫힘(Task 3 뒤): 적어 둔 알림 번호마다 `select count(*) from ws_event where type='alert_resolved' and data->>'alert_id'='<id>'` = 1. 화면에서 사라진 것만으로는 횟수를 셀 수 없다.
  6. 두 번째 답이 `ACCEPTED`여도 정상이다(IR-20 · IR-21). 결과는 TT-92 댓글로 남긴다.
  - 문서 머리를 `판: v0.5 (2026-12-17)`로 올리고 `## 판 기록` 표 맨 위에 한 줄을 더한다(Task 6이 같은 판에 줄 내용을 보탬).
- [ ] **Step 4: 커밋한다.** `test(web): [수동 출고 완료] 같은 키 재전송은 기록 한 줄 · 깨움 한 번, 5차 시험 절차 (TT-92)`

### Task 3: P-5 수동 출고 받아들임에 교환 실패 알림 닫기

**Files:**
- Modify: `sb/core/commands.py:47-58` (`_apply`의 `SELECT … FOR UPDATE`와 표 1 · 2번 줄)
- Test: `t/test_commands.py`

**Interfaces:**
- Produces: `close_swap_failed(conn: psycopg.Connection, robot_id: str) -> int`. 같은 파일에 두고, 닫은 행 수를 돌려준다.
  - SQL은 설계 4-2 그대로다: `UPDATE alert SET status='RESOLVED', resolved_at=now() WHERE code='SWAP_FAILED' AND robot_id=%s AND status='OPEN'`
  - `resolved_by`는 쓰지 않는다(NULL).
- 부르는 곳은 `_apply`의 `write_final` 바로 뒤 한 곳뿐이다.
  - `_apply`의 `SELECT … FOR UPDATE`에 `action`을 더해 읽는다.
  - 조건: `rep.result == "ACCEPTED"`, 행의 `action == "MANUAL_SHIP"`, `rep.command == "manual_ship"`, `rep.target == row_robot`. 넷이 모두 맞아야 한다.
  - 로봇은 행의 `robot_id`다. `rep.target`으로 대신하지 않는다.
  - 1 이상 닫았으면 `log.info("manual_ship %s ACCEPTED: SWAP_FAILED %d건 닫음", robot, n)`을 남긴다.
  - `admin_commands.record_reply` · `record_unconfirmed` · `record_not_sent`의 `write_final`에는 붙이지 않는다. 거절 · 결과 모름 · 안 보냄뿐이기 때문이다.

- [ ] **Step 1: 실패하는 시험을 쓴다.**
  - 픽스처 `ms_row`는 `seeded["account_id"]`로 `admin_action`(`MANUAL_SHIP`, `robot_id='pode2'`, `request_id='R-1'`, `result='SENT'`)을 바로 넣는다. `conn`은 autocommit이다.
  - 기존 `row`(`test_commands.py:21-29`)는 **행을 만드는 함수**를 돌려준다. 그 픽스처를 받는 시험은 본문 첫 줄에서 `row()`를 불러야 `LOCK_RELEASE` · `pode1` · `R-1` 행이 생긴다.
  - 도우미 `ms(result, request_id="R-1", target="pode2", reason="")`는 기존 `cmd(result, request_id, reason, command="manual_ship", target=target)`다. 나머지는 `cmd`의 `detail=""`, `CommandIn`의 `stamp=""`(`core/types.py:34`) 그대로다.
  - 도우미 `swap_alert(conn, robot, event_id)`는 `alert`에 `('ERROR','SWAP_FAILED', event_id, 'fleet', robot, 'm')`을 넣는다.
  - 조회는 `ORDER BY event_id`로 한다.

```python
def test_manual_ship_accepted_closes_open_swap_failed(pool, conn, ms_row):
    swap_alert(conn, "pode2", "E-1"); swap_alert(conn, "pode2", "E-2")
    assert apply_command(pool, ms("ACCEPTED"), D()) == CommandOut(True, "APPLIED")
    assert swap_status(conn) == [("E-1", "RESOLVED", None), ("E-2", "RESOLVED", None)]  # (event_id, status, resolved_by)

def test_manual_ship_rejected_or_unconfirmed_keeps_open(pool, conn, ms_row):   # 둘 다 OPEN
def test_unconfirmed_then_accepted_closes(pool, conn, ms_row):                 # Review Focus 3
def test_duplicate_accepted_does_not_touch_later_alert(pool, conn, ms_row):
    # ACCEPTED → 새 SWAP_FAILED E-3 → 같은 ACCEPTED(DUPLICATE) → E-3 OPEN
def test_other_robot_alert_stays_open(pool, conn, ms_row):                     # pode1 알림 OPEN
def test_other_command_accepted_keeps_swap_failed_open(pool, conn, row):       # Review Focus 2
    # row() → pode1 SWAP_FAILED → cmd("ACCEPTED")(set_lock pode1) → OPEN
def test_manual_ship_close_emits_alert_resolved_event(pool, conn, ms_row):
    # 닫힌 alert_id마다 ws_event type='alert_resolved' 한 줄 (DB 트리거, order_db_extra.sql)
def test_command_mismatch_does_not_close(pool, conn, row):     # row() → ms("ACCEPTED", target="pode1") → pode1 OPEN (행 action으로 막힘)
def test_report_command_mismatch_does_not_close(pool, conn, ms_row):
    # 역방향: MANUAL_SHIP 행(pode2, R-1)에 같은 R-1 · target pode2로 cmd("ACCEPTED", target="pode2")(set_lock) → pode2 OPEN (보고 command로 막힘)
def test_target_mismatch_does_not_close(pool, conn, ms_row):   # 행 pode2, 보고 target pode1 → 둘 다 OPEN
def test_other_code_and_already_resolved_untouched(pool, conn, ms_row):  # 다른 code · 이미 RESOLVED 행은 그대로(resolved_at 안 바뀜)
```

- [ ] **Step 2: 실패를 확인한다.**
  - Run: `IFP_PG_DSN=service=ifp_test_admin "$PY" -m pytest pc/service_bridge/test/test_commands.py -q`
  - Expected: 새 시험 가운데 "닫힘"을 보는 셋(첫 시험, 표 2번 줄, 사건)이 FAIL이고 나머지는 PASS다.
  - 알림 UPDATE가 실패하면 최종 결과도 함께 되돌려진다. 같은 트랜잭션(`run_tx_guarded`)이라 따로 시험하지 않고, 보고서에 근거(`core/retry.py`)만 적는다.
- [ ] **Step 3:** `close_swap_failed`를 구현하고 `_apply`에서 부른다.
- [ ] **Step 4: 통과를 확인한다.** Step 2와 같은 명령이 모두 PASS여야 한다. `IFP_PG_DSN=service=ifp_test_admin "$PY" -m pytest pc/service_bridge/test/test_admin_commands.py -q`도 함께 돌린다.
- [ ] **Step 5: 커밋한다.** `feat(bridge): [수동 출고 완료]가 받아들여지면 그 Pode의 열린 바구니 교환 실패 알림을 닫음 (P-5)`

### Task 4: C-1 [다시 투입] 막기 · 다음 할 일 · [중단] 거절 키

**선행:** #86은 기준 코드(`52511dc`)에 있다. Step 1 ~ 5는 바로 한다. Step 6(비상정지 보류 갈래)은 TT-120이 dev에 병합된 뒤 `git rebase origin/dev`(사용자 허락 뒤)를 하고 나서 한다. 그 전에 넣으면 fleet이 받는 [다시 투입]을 화면이 막는다(설계 4-3).

**Files:**
- Modify:
  - `st/admin/state.js`: `commandView`(:199), `reinstateBlockedByHold`(:333), `abortResultText`(:728, :733의 `FORCE_NOT_HELD` 조건 지움), 새 `reinstateSendBlocked`
  - `st/admin/app.js`: `sendCommand`(:179-206). `d.sent = sendPayload(...)`(:187) **앞**에서 `reinstateSendBlocked`를 본다
  - `st/common/words.js`: `ABORT_REJECT_TEXT`(:496), 새 `REINSTATE_HOLD_NOTE` · `NEXT_STEP_TEXT`, `commandText`(:167)
- Create: `st/test/next_step_cases.json`
- Test: `st/test/admin.test.js`, `st/test/words.test.js`

**Interfaces:**
- Produces:
  - `REINSTATE_HOLD_NOTE: string`. 글은 "끝나지 않은 보류 건이 있어 다시 투입할 수 없음 · 보류 건을 먼저 처리하세요".
  - `NEXT_STEP_TEXT: {[command + ":" + reason]: string}`
  - `nextStepText(command: string, reason: string) -> string | null`
  - `commandText(entry)`는 거절일 때, `entry.command`와 `entry.reason`의 짝이 표에 있으면 글 끝에 `" · " + nextStepText(...)`를 붙인다.
- `reinstateBlockedByHold(s, robotId)`: Step 1 ~ 5에서는 지금 조건(`HELD` 그리고 `revived`) 그대로다. Step 6(TT-120 병합 뒤)에서 `hold_reason === "ESTOP"`도 참으로 넓힌다. TT-120(R2-09)의 `has_revived_hold`가 ESTOP 보류도 거절하기 때문이다(`feat/e-stop-core-fleet` `orders/recovery.py:145-163` `_like_revived`). 판단 전(`estop_caught`) Pode는 화면이 알 수 없으므로 fleet 거절 글에 맡긴다.
- `commandView`의 `reinstatable` 갈래: `reinstateBlockedByHold(s, key)`가 참이면 두 버튼을 `{...button(..), disabled: true, note: REINSTATE_HOLD_NOTE}`로 바꾼다. 까닭은 `buttonNotes`로 한 줄만 보인다.
- `reinstateSendBlocked(s, d) -> boolean`: 확인 창 `d`(`{key, kind, target, requestId, sent}`)에서 보내기를 막을지.
  - 확인 창을 연 뒤 보류가 생기면 카드 버튼만 꺼지고 창은 열려 있다. 그래서 보내기 직전에 다시 본다.
  - 참: `d.kind`가 `reinstate_empty` · `reinstate_none`이고, `reinstateBlockedByHold(s, d.key)`가 참이며, **이 창이 이미 보낸 요청의 재전송이 아닐 때**.
  - 재전송 = `d.sent`가 있고 `s.commands[d.key].requestId === d.requestId`. `commandRetry(s, key)`는 칸의 단계만 보고 요청 번호를 보지 않는다(`state.js:159-162`). 그래서 그것만 보면, 이전 창에서 망 오류가 난 칸이 새 창의 처음 보내기를 통과시킨다.
  - `app.js` `sendCommand`는 참이면 보내지 않고 창에 `REINSTATE_HOLD_NOTE`를 보인다.
- `ABORT_REJECT_TEXT`에 `UNKNOWN_TRIP`을 더한다. 웹 접수 404이므로 `phase: "error"`이고, `abortResultText`가 이미 error도 본다. 시험은 `abortKey(tripId)` 칸으로 한다. 글은 `ORDER_STATE`와 같다. 옛 키 `FORCE_*`는 지운다. 사유 코드로는 오지 않기 때문이다(`fleet_core/common/commands.py`). `abortResultText`의 `c.reason === "FORCE_NOT_HELD"` 조건도 지운다.

**`NEXT_STEP_TEXT`에 넣는 기준**
- fleet · 로봇 코드에서 그 명령이 그 까닭을 내는 곳이 **한 곳**이고, 사람이 할 일이 하나로 정해지는 짝만 넣는다.
- `next_step_cases.json`의 각 항목은 `{"key", "source": "파일:줄", "text"}`다. 시험은 표의 키 집합과 JSON 키 집합이 같은지 본다.
- **넣지 않음**
  - 키로 쓰지 않는 까닭: `ORDER_STATE` · `NOT_READY` · `INVALID_REQUEST` · 빈 까닭. 원인이 여럿이다(설계 4-3).
  - 이미 `REJECT_REASON_TEXT` 글에 할 일이 있는 `NOT_STOPPED` · `LOCK_RELEASED` · `ESTOP`. 같은 말을 두 번 하지 않는다.
- **후보.** 화면의 `entry.reason`까지 그 코드 그대로 오는 짝만 고른다. 로봇이 낸 거절이 `ROBOT_REJECTED`의 `detail`로 감싸져 오는 길(`fleet_manager/robot_calls.py:179-183`)은 키가 될 수 없다. 구현할 때 코드로 한 곳인지 확인하고, 아니면 빼고 보고서에 이유를 적는다.
  - `confirm_clear:NOT_FOUND`는 넣지 않는다. 구역 목록 모양 · 모르는 구역 검사(`common/validate.py:96-105`)에서 나와 원인이 여럿이다.
  - 로봇 쪽 `HOLDING_ITEM` · `BATTERY_LOW` · `NOT_TEST_MODE`는 화면에 그 코드로 오는 경우만 후보다.
  - 표가 비게 되면 빈 표와 빈 JSON으로 두고, 보고서에 적는다. 짐작으로 채우지 않는다. 그때 "표에 있는 짝 하나를 넣은 `commandText`" 시험은 빼고, 두 키 집합이 같다는 시험만 남긴다.

- [ ] **Step 1: 실패하는 시험을 쓴다** (`admin.test.js`)

```js
test("reinstate: 되살린 보류가 남으면 두 버튼 꺼짐 · 까닭 한 줄", () => {
  // robots pode3 = 서비스 제외(reinstatable), trips T-1 {status:"HELD", revived:true, robot_id:"pode3"}
  const v = commandView(s, "pode3", "robot", "OUT_OF_SERVICE");
  eq(v.buttons.map(b => b.disabled), [true, true]);
  eq(v.buttonNotes, [REINSTATE_HOLD_NOTE]);
});
test("reinstate: 치움 · 격리 보류(revived 아님)는 막지 않음", ...);
test("reinstate: 보류가 끝나면 다시 켜지고 까닭 없음", ...);   // Review Focus 5: T-1 status SHIPPED
test("reinstate: 창을 연 뒤 보류가 생기면 처음 보내기를 막음, 같은 창 재전송은 허용", ...);
  // d {key:"pode3", kind:"reinstate_empty", target:"robot", requestId:"R-1", sent:null} → true
  // d.sent 있음 · commands.pode3 {requestId:"R-1", phase:"error", retry:true} → false
test("reinstate: 이전 창의 망 오류가 남아도 새 창의 처음 보내기는 막음", ...);   // Review Focus 7
  // commands.pode3 {requestId:"R-old", phase:"error", retry:true}, 새 d {requestId:"R-new", sent:null} → true
  // 새 d에 sent가 있어도 requestId가 다르면 → true
test("abort: UNKNOWN_TRIP 오류는 화면 글", ...);              // applyCommandReply 404 {code:"UNKNOWN_TRIP"} → abortResultText = ABORT_REJECT_TEXT.UNKNOWN_TRIP
test("abort: ESTOP 보류의 ORDER_STATE 거절은 비상정지 글", ...); // #86 시험 유지 확인(FORCE_NOT_HELD 조건 제거 뒤)
```

  `words.test.js`:
  - `ABORT_REJECT_TEXT`의 키 집합이 `["NOT_FOUND","ORDER_STATE","UNKNOWN_TRIP"]`와 같다.
  - `NEXT_STEP_TEXT`의 키 집합이 `next_step_cases.json`의 키 집합과 같다.
  - 키에 `ORDER_STATE` · `NOT_READY` · `INVALID_REQUEST`로 끝나는 것이 없다.
  - 표의 글마다 `/fleet|central|DB|[A-Z_]{4,}/`에 걸리지 않는다.
  - 표에 있는 짝 하나를 넣은 `commandText`는 `"거절: …(REASON) · <할 일>"`이다. `detail`이 있으면 `detail` 뒤에 붙는다.
- [ ] **Step 2: 실패를 확인한다.**
  - Run: `bash pc/service_bridge/service_bridge/web/static/test/run_headless.sh` (빈 포트를 고르는 판, 8000 · 8100 아님)
  - Expected: 새 시험 FAIL
- [ ] **Step 3:** 구현한다. 옛 키를 단언하는 #86 시험 두 곳을 실제 키 `ORDER_STATE` · `NOT_FOUND`로 바꾼다: `admin.test.js:1376-1385`, `words.test.js:164-165`.
- [ ] **Step 4: 통과를 확인한다.** Step 2와 같은 명령으로 실패 0이어야 한다.
- [ ] **Step 5: 커밋한다.** `fix(admin): 되살린 보류가 남으면 [다시 투입]을 끄고 까닭, 거절 옆 다음 할 일, [중단] 거절 키 바로잡음 (C-1)`
- [ ] **Step 6 (TT-120 병합 뒤에만): 비상정지 보류도 막는다.** TT-120이 dev에 없으면 이 Step을 하지 않고 PR 본문에 "남음"으로 적는다(열린 것).
  - 시험 먼저: `test("reinstate: 비상정지 보류(hold_reason ESTOP)가 남으면 꺼짐", ...)`. revived 아님, `hold_reason:"ESTOP"` → 두 버튼 꺼짐 · `buttonNotes` 한 줄, `reinstateSendBlocked` 참.
  - `reinstateBlockedByHold`에 `|| t.hold_reason === "ESTOP"`을 더하고, 주석의 근거를 `has_revived_hold`(TT-120 판)로 바꾼다.
  - `run_headless.sh` 실패 0. 커밋: `fix(admin): 비상정지 보류가 남아도 [다시 투입]을 끔 (C-1, TT-120)`

### Task 5: C-2 응답 늦음 안내

**Files:**
- Modify:
  - `st/admin/state.js`: `startCommand`(:142), `startRelease`(:985), 새 `markCommandSlow` · `dialogSlowText` · `sendWithSlowMark`, `COMMAND_SLOW_MS`
  - `st/admin/app.js`: 네 전송 경로(아래 표), 확인 창 글(`refreshDialog` :138, `refreshTest` :592, 중단 창은 갱신 함수가 없어 `render()` :1041 안에서)
  - `st/admin/index.html`: 세 창에 늦음 글 줄(`dlg-slow` · `ab-slow` · `tf-slow`, 평소 `hidden`)
  - `st/common/words.js`: `COMMAND_TEXT.slow`, `commandText`
- Test: `st/test/admin.test.js`, `st/test/words.test.js`

**Interfaces:**
- Produces:
  - `COMMAND_SLOW_MS = 5000` (`state.js`, `COMMAND_WAIT_MS` 옆)
  - `startCommand(s, key, command, requestId, variant = null, sentMissing = null, now = Date.now())`. 항목에 `startedAt: now`, `slow: false`를 더한다. `startRelease(s, requestId, now = Date.now())`도 `now`를 넘긴다.
  - `markCommandSlow(s, key, requestId, startedAt) -> s`
    - 항목의 `phase`가 `sending` 또는 `waiting`이고, `requestId`와 `startedAt`이 모두 같을 때만 `slow: true`로 바꾼다.
    - 그 밖에는 `s`를 그대로 돌려준다.
  - `commandText`: `phase`가 sending · waiting이고 `slow`가 참이면 `COMMAND_TEXT.slow` = "응답이 늦습니다. 다시 누르지 말고 기다려 주세요".
  - `dialogSlowText(s, key, requestId) -> string | null`: 칸의 `requestId`가 창의 것과 같고, `phase`가 sending · waiting이며, `slow`가 참일 때만 `COMMAND_TEXT.slow`. 그 밖에는 null.
    - 단계를 꼭 본다. 상태 갱신은 칸을 병합하므로(`setCommand` :138), WebSocket 결과가 202보다 먼저 오면 `done` 칸에 `slow: true`가 남는다.
  - `sendWithSlowMark({ get, key, requestId, post, onSlow, clock = globalThis }) -> Promise<{status, body}>`
    - `get().commands[key].startedAt`을 읽고, `clock.setTimeout(() => onSlow(markCommandSlow(get(), key, requestId, startedAt)), COMMAND_SLOW_MS)`를 건 뒤 `post()`를 **한 번** 불러 그 약속을 돌려준다.
    - 타이머를 `startCommand` 직후, 202를 기다리기 전에 걸기 위한 이음매다. 화면 시험이 가짜 시계와 늦게 끝나는 `post`를 넣을 수 있게 하는 자리이기도 하다.
- `app.js` 네 곳은 `startCommand` · `startRelease` 바로 뒤의 `await source.post…`를 `await sendWithSlowMark({...})`로 감싼다. `onSlow`는 `(n) => { s = n; render(); }`다(`render`가 `refreshDialog` · `refreshTest`를 부름). 곳마다 키와 요청 번호의 이름이 다르니 그대로 쓴다.

  | 경로 | 줄 | `key` | `requestId` | `post` |
  |---|---|---|---|---|
  | `sendCommand` | :192-194 | `key` | `requestId` | `source.postCommand(command, body, requestId)` |
  | `sendAbort` | :477-479 | `d.key` | `d.requestId` | `source.postCommand("abort_trip", p, d.requestId)` |
  | `sendTest` | :620-622 | `key`(`testKey(d.robotId)`) | `d.requestId` | `source.postTest(d.sent.path, d.sent.body, d.requestId)` |
  | `onEstopReleaseClick` | :1008-1010 | `ESTOP_KEY` | `requestId` | `source.postCommand("estop_release", …, requestId)` |

- 세 확인 창의 늦음 글: 일반 `dialogSlowText(s, dlg.key, dlg.requestId)`, 중단 `(ab.key, ab.requestId)`, 시험 명령 `(testKey(tf.robotId), tf.requestId)`. null이면 줄을 숨긴다. 비상정지 해제는 창이 없어(`window.confirm`) 패널 글만이다. 패널 글이 `commandText`를 거치지 않으면 같은 조건을 패널에도 쓴다(구현 때 확인).

**화면 시험이 가짜 출처 · 시계를 넣는 법.** `test/index.html`은 `*.test.js`만 불러온다. `admin/app.js`는 머리에서 DOM을 잡고 `openSource`(:1163)를 부르므로 시험 페이지에서 불러올 수 없다. 그래서 다음처럼 나눈다.
- 시계와 출처가 닿는 부분(`sendWithSlowMark`, `dialogSlowText`)은 `state.js`에 둔다.
- 시험은 `demo.test.js:8`의 `fakeClock()`과 같은 가짜 시계를 쓴다. `post`는 호출 수를 세고, 시험이 직접 끝내는 약속을 돌려준다. 그것으로 시험 명령의 `postTest`를 늦춘다.
- `app.js`의 네 곳은 위 표의 인자만 넘긴다. 이것은 Step 4의 손 확인으로 본다.

- [ ] **Step 1: 실패하는 시험을 쓴다**

```js
test("slow: 보내는 중 · 기다리는 중에만 늦음 글", () => {
  let s = startCommand(base, "pode1", "manual_ship", "R-1", null, null, 1000);
  s = markCommandSlow(s, "pode1", "R-1", 1000);
  eq(commandView(s, "pode1", "robot", "IDLE").text, COMMAND_TEXT.slow);
  s = applyCommandReply(s, "pode1", 202, {});           // waiting이어도 늦음 글 유지
  eq(commandView(s, "pode1", "robot", "IDLE").text, COMMAND_TEXT.slow);
});
test("slow: 결과가 온 뒤의 타이머는 아무것도 바꾸지 않음", ...);  // done 뒤 markCommandSlow → 같은 s
test("slow: 다른 요청 번호의 타이머는 무시", ...);
test("slow: 같은 요청 번호로 다시 시작하면 옛 타이머 무시", ...);          // Review Focus 4: 같은 R-1, startedAt 1000 → 재시작 2000, 타이머(1000) 무시
test("slow: 30초 확인 타이머 상수는 그대로", () => eq(COMMAND_WAIT_MS, 30000));
// 경로 넷: 일반(key "pode1", manual_ship) · 중단(abortKey("T-1"), abort_trip) · 시험 명령(testKey("pode1"), force_input, postTest 늦춤) · 비상정지 해제(ESTOP_KEY, startRelease)
for (const p of PATHS) test(`slow: ${p.name} 5초 전에 한 번 보내고 5초에 늦음 글`, ...);
  // 시작(now=0) 뒤 sendWithSlowMark → post 호출 1회(시계 0에서). advance(4999) → dialogSlowText null
  // advance(1) → commandView 글 · dialogSlowText 모두 COMMAND_TEXT.slow. post는 여전히 1회
for (const p of PATHS.filter(p => p.dialog)) test(`slow: ${p.name} 창 글은 결과가 오면 숨김`, ...);
  // 5초 뒤 늦음 → post를 202로 끝냄 → 그대로 늦음 → command_result ACCEPTED → dialogSlowText null
test("slow: 결과(WS)가 202보다 먼저 와도 창 글 숨김", ...);   // slow 뒤 command_result → done 칸에 slow:true 남음 → null
test("slow: 창의 요청 번호가 칸과 다르면 창 글 없음", ...);
```

- [ ] **Step 2: 실패를 확인한다.** `bash pc/service_bridge/service_bridge/web/static/test/run_headless.sh`의 새 시험이 FAIL이어야 한다.
- [ ] **Step 3:** 구현한다.
- [ ] **Step 4: 통과를 확인한다.** Step 2와 같은 명령의 실패가 0이어야 한다. 그리고 `app.js` 네 곳을 손으로 확인한다.
  - 가짜 데이터 화면(`admin/?demo=<장면>`, `run_headless.sh`처럼 빈 포트의 `http.server`)에서 확인한다. `postCommand` · `postTest`가 있는 장면(`common/demo_scenes.js` :401 · :441 · :450)에서 네 버튼을 한 번씩 누른다.
  - 브라우저 콘솔 오류가 0이고, 보낸 횟수가 버튼마다 1이어야 한다.
- [ ] **Step 5: 커밋한다.** `feat(admin): 보낸 뒤 5초가 지나도 결과가 없으면 응답 늦음 안내 (C-2)`

### Task 6: B-1 시험 주문 도구

**Files:**
- Modify:
  - `sb/tools/prepare_test_orders.py`: `prepare`(:78), `main`(:102)
  - `docs/시험_모드_실행_안내.md` 2장, `pc/service_bridge/README.md`의 도구 설명
- Test: `t/test_clone_test_db.py`

**Interfaces:**
- Produces: `prepare(conn, account_id, items, count, keep_run: bool = False) -> list[PlaceOk | PlaceError]`
  - `keep_run`이면 `_pause`를 부르지 않는다.
  - 아니면 넣은 주문(`PlaceOk`)이 1건 이상일 때만 `_pause`를 부른다. 예외가 나도 같다.
- `main`
  - `--keep-run`(store_true)을 더하고, 도움말 글에 "진행 중인 시험에 주문을 더 넣을 때만. 처음 준비 때는 쓰지 않음"을 적는다.
  - 모르는 상품 갈래(:124-129)에서 `_pause`와 "작업 모드 정지" 줄을 지운다(0건).
  - 마지막 줄은 셋 가운데 하나를 찍는다.
    - 정지를 썼으면: "prepare_test_orders: 작업 모드 정지"
    - `--keep-run`이면: "prepare_test_orders: 작업 상태 그대로(진행 중이면 바로 배정됨)"
    - 0건이면: "prepare_test_orders: 넣은 주문이 없어 작업 상태를 바꾸지 않음"
  - `main`의 `psycopg.Error` 갈래(:131-133)도 같은 기준이다.
    - `prepare`는 정지를 해 본 뒤 **원래 예외 객체**를 다시 올린다(정지 쓰기의 예외로 바꾸지 않음). 예외에 `placed: int`와 `pause_outcome: "PAUSED" | "KEPT" | "NONE" | "FAILED"`, `pause_error: psycopg.Error | None`을 싣는다.
    - 정상 끝(:93)의 `_pause`가 실패할 때도 같다. 그 정지 예외에 같은 속성을 실어 올린다.
    - `main`은 stderr에 "DB 오류로 멈춤: …"을 찍는다. 넣은 주문이 1건 이상이면 이어서 stderr에 "prepare_test_orders: 넣은 주문 N건"을 찍는다. 그 뒤 결과 줄 하나를 찍는다.
      - `PAUSED`면 "작업 모드 정지"
      - `KEPT`면 "작업 상태 그대로(진행 중이면 바로 배정됨)"
      - `NONE`이면 "넣은 주문이 없어 작업 상태를 바꾸지 않음"
      - `FAILED`면 stderr에 "prepare_test_orders: 작업 모드 정지 실패: <정지 오류>". 이때 "작업 모드 정지"는 찍지 않는다.
    - 어느 경우든 종료 값은 1이다.
  - 이미 `PAUSE`인 DB에 정지를 다시 쓰면 지금처럼 "작업 모드 정지"를 찍는다.

- [ ] **Step 1: 실패하는 시험을 쓴다.** 작업 모드는 기존 도우미 `_run_mode(dsn)`로 본다.
  - 기존 시험 셋은 "0건이면 정지"를 단언한다(M12). 이것을 `RUN` 유지로 바꾼다. 설계 4-6이 그 결정을 바꿨기 때문이다(설계 5-3).
    - `test_prepare_unknown_account_still_pauses`(:242). :253의 `("PAUSE", None)`을 RUN으로 바꾼다.
    - `test_prepare_number_is_unknown`(:301). :309의 모드 단언을 RUN으로 바꾼다. stdout 단언(:307 `"prepare_test_orders: 작업 모드 정지" in cap.out`)도 바꾼다. "넣은 주문이 없어 작업 상태를 바꾸지 않음"이 있고 "작업 모드 정지"는 없어야 한다.
    - `test_prepare_unknown_name_no_orders_still_pauses`(:312)
  - 이름에 `still_pauses`가 든 시험은 `..._keeps_run`으로 바꾼다.

```python
def test_prepare_zero_placed_does_not_pause(test_db, ...):          # 첫 주문이 PlaceError(재고 없음) → 모드 RUN 그대로
def test_prepare_exception_before_any_order_does_not_pause(...):    # place_order가 처음부터 예외 → raise, 모드 그대로
def test_prepare_exception_after_one_order_pauses(...):             # 첫 주문은 실제로 커밋, 두 번째 place_order가 psycopg.Error → raise, 모드 PAUSE (C-15 3-5)
def test_main_db_error_after_one_order_prints_pause(..., capsys):   # main: 원래 오류 메시지 + "작업 모드 정지", 종료 1
def test_main_keep_run_db_error_after_one_order_keeps_run(...):     # --keep-run 부분 성공 + 예외 → RUN
def test_prepare_order_and_pause_both_fail_keeps_original(...):
    # 두 번째 place_order가 OperationalError("boom"), _pause도 OperationalError("pause")
    # → pytest.raises(OperationalError, match="boom"), e.placed == 1, e.pause_outcome == "FAILED", 모드 RUN
def test_main_order_and_pause_both_fail_prints_both(..., capsys):
    # 종료 1, err에 "DB 오류로 멈춤: boom" · "넣은 주문 1건" · "작업 모드 정지 실패: pause", out에 "작업 모드 정지" 없음
def test_prepare_keep_run_does_not_pause(...):                      # 2건 넣고 모드 RUN 그대로
def test_main_unknown_product_does_not_pause(..., capsys):          # 출력에 "작업 모드 정지" 없음
def test_main_keep_run_prints_state_kept(..., capsys):              # "작업 상태 그대로(진행 중이면 바로 배정됨)"
```

- [ ] **Step 2: 실패를 확인한다.** `IFP_PG_DSN=service=ifp_test_admin "$PY" -m pytest pc/service_bridge/test/test_clone_test_db.py -q`
- [ ] **Step 3:** 구현한다.
- [ ] **Step 4: 통과를 확인한다.** Step 2와 같은 명령이 PASS여야 한다.
- [ ] **Step 5: 문서를 쓴다.** `시험_모드_실행_안내.md`는 Task 2가 올린 v0.5 판 기록 줄에 B-1을 보탠다. 2장 :78 · :80의 옛 문장 둘("번호가 틀려 주문이 거절돼도 정지는 씀", "작업 모드 정지는 그대로 쓰고")도 고친다.
  - 처음 준비는 이미 정지인 상태에서 한다. 주문 커밋과 정지 사이에 틈이 있기 때문이다(설계 4-6).
  - `--keep-run`은 진행 중 추가에만 쓴다.
- [ ] **Step 6: 커밋한다.** `fix(tools): 시험 주문 도구 — 0건이면 정지로 바꾸지 않음, --keep-run (B-1)`

### Task 7: 전체 확인

- [ ] **Step 1: 브리지 pytest를 ROS를 켠 채 돌린다.** 저장소 루트에서 `source /opt/ros/jazzy/setup.bash && source ~/iponic_ws/install/setup.bash && IFP_PG_DSN=service=ifp_test_admin "$PY" -m pytest pc/service_bridge/test -q`. 실패 0이어야 한다.
- [ ] **Step 2: ROS를 끈 셸에서 CI와 같게 돌린다.** ROS를 source하지 않은 새 셸의 저장소 루트에서 아래를 그대로 친다. CI(`.github/workflows/ci.yml:175`, [CI 안내](../../CI_안내.md))와 같은 `PYTHONPATH`이고, `IFP_PG_DSN`이 없으면 conftest가 import 확인 전에 끝난다. import 오류가 없어야 한다.
  `IFP_PG_DSN=service=ifp_test_admin PYTHONPATH=pc/fleet_core "$PY" -m pytest pc/service_bridge/test --collect-only -q`
- [ ] **Step 3: 화면 시험을 돌린다.** `bash pc/service_bridge/service_bridge/web/static/test/run_headless.sh`의 실패가 0이어야 한다.
- [ ] **Step 4: 린트를 돌린다.** `ruff check pc/service_bridge`
- [ ] **Step 5: PR 본문 초안을 쓴다.** push와 PR은 사용자가 요청할 때만 한다.
  - 시험 결과 숫자
  - Task 4 Step 6(비상정지 보류로 [다시 투입] 막기)을 했는지. TT-120이 dev에 없어 안 했으면 "남음"으로 적는다.
  - 12-18 이후 예행 항목: 합친 판에서 "교환 실패 → [수동 출고 완료]"

## 열린 것

- **TT-120 병합 시점.** #86은 병합됐다(`52511dc`). Task 4 Step 6만 TT-120 병합 뒤다. 이 PR을 올릴 때 TT-120이 dev에 없다고 하자. 그러면 Step 6을 뺀 채 올리고 뒤에 따로 넣을지, PR을 TT-120 뒤로 미룰지 사용자에게 묻는다.
- **`NEXT_STEP_TEXT` 후보가 한 곳에서 나오는지.** 구현할 때 코드로 확인한다. 하나도 없으면 빈 표로 둔다(설계 4-3 "원인이 하나로 정해지는 짝만").

## Self-Review

- **설계 범위**
  - 4-1 → Task 2
  - 4-2 → Task 3
  - 4-3 → Task 4
  - 4-4 → Task 5
  - 4-5 → Task 1
  - 4-6 → Task 6
  - 5장 순서 C-3 → TT-92 → P-5 → C-1 · C-2 → B-1. C-1의 비상정지 갈래(Task 4 Step 6)만 TT-120 병합 뒤.
- **하지 않는 것(2장)은 계획에 없음:** A-5 · B-5 · C-4 · C-5, B-1 화면 표시, 운반 건 끝으로 닫기, 버튼 전부 미리 막기.
- **이름 맞춤**
  - `setup_logging` · `_reset_for_tests` · `close_swap_failed` · `REINSTATE_HOLD_NOTE` · `NEXT_STEP_TEXT` · `nextStepText` · `reinstateSendBlocked` · `markCommandSlow` · `dialogSlowText` · `sendWithSlowMark` · `COMMAND_SLOW_MS`는 Interfaces에서 한 번 정하고 단계에서 같은 이름을 쓴다.
  - `startCommand` · `startRelease`의 새 인자 `now`는 맨 끝이라 기존 호출이 그대로 돈다.

## 판 기록

| 판 | 내용 |
|---|---|
| v0.4 | Task 7 Step 1 명령에 `source ~/iponic_ws/install/setup.bash`를 더함. 빠지면 `test_board_trips_stub.py`가 모듈째 건너뛰어 수집이 "no tests collected"로 끝남(구현 중 확인) |
| v0.3 | Codex 2차 리뷰. 기준 `52511dc`(#86 병합)에서 줄 번호를 다시 읽음. 늦음 타이머를 경로별 인자(표)와 `sendWithSlowMark`로, 5초 전 한 번 보냄 시험. 창 늦음 글은 요청 번호 · 단계 · `slow`(`dialogSlowText`), 가짜 시계 · 늦춘 `postTest`로 세 창 시험. 보류 재확인은 같은 창 · 같은 요청 번호일 때만 건너뜀(`reinstateSendBlocked`, `app.js` 더함). 비상정지 보류 갈래는 TT-120 병합 뒤 Step 6으로(설계 4-3 · 5-3). `test_hello`는 `dictConfig` 대신 `log_config=None` · 파일 출력 단언, 500 시험은 기존 API 의존 함수에 예외. 파일 핸들러 한 객체 공유. 모든 명령 루트 · `"$PY"` · 전체 경로 · `IFP_PG_DSN`(수집 명령 포함). 시험 주문 도구 주문 · 정지 둘 다 실패 출력. P-5 역방향 시험 · `row()` · `ms` 기본값. TT-92 절차 대상 · 대기 · 조회 키. 커밋 전 검토: `PY` 정의, Review Focus 4 · 5를 JS 시험 제목으로, Task 4 Files에 `abortResultText`, `logging_setup`은 `rclpy` 없음 · `_flush()` 도우미 설명 |
| v0.2 (보탬) | 비상정지 Task 3(R2-09) 반영: [다시 투입] 막기에 비상정지 보류 포함 |
| v0.2 | 커밋 전 검토: Review Focus 번호, 12-18 전 시점, 옛 키 시험 · `test_hello` · README · 실행 안내 판. Codex 리뷰: P-5 명령 · 대상 대조, 늦음 글을 확인 창에도, 로그 파일 열기 실패 · 500 줄, 시험 주문 도구 기존 시험 셋 · DB 오류 갈래, 수동 출고 절차(본문 복사 · 상품 한 종류), `confirm_clear:NOT_FOUND` 뺌, 창을 연 뒤 보류, 명령 위치 통일 |
| v0.1 | 처음 씀 |
