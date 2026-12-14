# 로그 서버 연결 · comm_log 사용 안내

- **판:** v0.3 (2026-12-14)
- **상태:** 초안 · 검토 중
- **쓰는 사람:**
  - 자기 노드에 `comm_log`를 붙이거나 그 PR을 리뷰하는 사람(fleet 담당 포함)
  - 기록 파일을 확인 · 분석하는 사람
  - 로그 서버(받는 서비스)를 맡는 주문·운영 관제 담당. 받는 서비스 · 보내는 도구는 `pc/log_ingest`에 있습니다(설치 · 실행은 [`pc/log_ingest/README.md`](../pc/log_ingest/README.md))
- **코드가 있는 브랜치:** 모두 팀 `dev`에 있습니다(12-14 확인). `comm_log` 라이브러리와 브리지 · central에 붙인 코드는 #57 `7181a00`(12-10), 이 문서와 로그 DB · 기록 노드 · 받는 서비스 · 보내는 도구(`design/logdb`, `pc/log_recorder`, `pc/log_ingest`)는 #59 `ab63030`(12-10)으로 들어갔습니다. v0.2까지는 두 브랜치에 나뉘어 있어 경로만 적은 곳이 있었습니다.
- **12-14 상태:** 12-14 Gazebo 보충 시험(T-06)에서 관제 PC의 토픽 기록과 브리지 통신 기록이 로그 DB에 쌓였습니다(`reports/스프린트_6회차/연동_테스트_보고서.md`). fleet `Report*` 줄은 아직 코드에 없고 7회차로 넘겼습니다(TT-103). 0-1 · 0-2의 "지금(12-12 전)"은 12-10 기준 기록입니다.
- **원칙:** 설계안의 스케치와 코드가 다르면 코드가 맞습니다. 줄 번호는 바뀌기 쉬워 함수 · 파일 이름으로 적습니다. 근거 문서는 6-1에 모았습니다.
- **상태 표시:**

  | 표시 | 뜻 |
  |---|---|
  | 있음(코드) | 코드가 있습니다 |
  | 정함(날짜) | 결정했습니다. 코드가 있다는 뜻은 아닙니다 |
  | 제안 | 확정 전입니다. 설계안 CL 항목의 제안이거나, 이 문서가 낸 안(`제안(이 문서)`)입니다 |
  | 아직 안 만듦(시험 뒤) | 12-12 시험 뒤에 만듭니다 |

(v0.2: 받는 서비스 · 보내는 도구 · `comm_log` 표는 `pc/log_ingest` · `design/logdb`에 있습니다. v0.3: 모두 `dev`에 있음.)

**번호 · 낱말:** 이 문서는 다른 문서의 번호를 씁니다. 처음 보는 번호는 아래 표로 찾습니다. 설계안을 열지 않아도 읽히도록, 필요한 결정은 본문에 문장으로 풀어 적었습니다.

| 번호 · 낱말 | 뜻 | 원본 |
|---|---|---|
| 설계안 | 「통신 로그 기록 설계안」 v0.8. [`reports/스프린트_6회차/통신-로그-기록-설계안.md`](../reports/스프린트_6회차/통신-로그-기록-설계안.md) | |
| 설계안 3-7 등 | 설계안의 절 번호입니다. 이 문서의 절 번호(1-1 ~ 6-2)와 다릅니다. 이 문서에서는 늘 "설계안"을 붙여 씁니다 | |
| `CL-nn` | 설계안의 검토 항목 번호. 예: CL-01 "12-12까지 jsonl 파일까지만", CL-12 "로그 서버 연결은 HTTP + JWT" | 설계안 5장 |
| `K-n` | 설계안의 "아직 확인하지 못한 사실". K-1 = 중복 방지가 INSERT만 가진 계정으로 되는지, K-8 = 받는 서비스 포트를 어디에만 열지 | 설계안 6-1 |
| `RQ-F9` | fleet 개발 요청의 요청 번호. RQ-F9 = 통신 기록 | fleet 개발 요청(6-1) |
| `F-nn` | 같은 문서의 검토 항목. F-17 = 붙일 자리 · 파라미터, F-23 = `Report*` 줄을 누가 넣나, F-24 = 시험 뒤 fleet PC에 둘 것 | 〃 5장 |
| `IR-nn` | 통신 규칙. IR-31 콜백 안에서 기다리지 않기, IR-40 응답 한도, IR-42 시계, IR-55 로그 DB 분리 | `docs/설계/통신_규칙.md` |
| `LG-nn` · `Q-22` | 로그 기록 서비스 기술 조사의 항목, 설계 검토 사항의 로그 DB 항목 | `docs/설계/` |
| 12-12 시험 | 4차 연동 시험(2026-12-12 오후 가정) | |
| 받는 서비스 · 보내는 도구 | 로그 서버에서 줄을 받아 DB에 넣는 프로그램, 각 PC에서 jsonl을 읽어 보내는 프로그램. 둘 다 있음(`pc/log_ingest`) | 3장 |
| `boot_id` · `ref` · `attempt` | 노드 한 번 실행의 이름(1-1), 요청 번호(1-2), 같은 요청의 몇 번째 보냄(1-2) | |
| `OK` · `TIMEOUT` · `NOT_READY` · `LOST` 등 | 기록 줄의 결과 값 | 2-3 |

---

## 0. 지금 상태 한눈에

날짜는 2026-12-10 기준입니다(v0.2).

### 0-1. 역할별 할 일

| 역할 | 지금(12-12 전) | 시험 당일 | 시험 뒤 |
|---|---|---|---|
| fleet 담당 | `Report*` 줄 PR을 리뷰합니다(1-7 점검표). 이 PR은 fleet 담당의 RQ-F2 · F8 PR 뒤에 병합합니다. fleet PC에 설치할 것은 없습니다(12-12 시험은 관제 PC 기록만 보냅니다). 시험 전에 fleet PC에서 2-5 "시험 전"의 (각 PC) 항목(기록 폴더 비우기 · 머리 줄 확인 · `chronyc tracking` 확인)을 합니다 | fleet PC에서 `chronyc tracking`을 저장하고, 끝난 뒤 fleet jsonl(있으면)의 마지막 줄을 봅니다(2-5) | **12-27 전에** 키 쌍을 만들어 공개키를 전달하고, 보내는 도구를 `since`(시험 시작 전)와 `--once`로 돌려 fleet jsonl을 보냅니다(3-2, `pc/log_ingest/README.md` 5장) |
| 주문·운영 관제 담당 | `comm_log` PR을 `dev`로 올립니다. `Report*` 줄을 작은 PR로 넣습니다(F-23). 시험 전 확인(2-5)을 합니다 | 2-5 "시험 당일" 항목을 합니다 | jsonl을 모아 1차 분석을 합니다. fleet 공개키를 받아 지문을 맞추고 등록 · LAN 주소 · 방화벽을 엽니다(3-3). 12-12에는 관제 PC 안에서 받는 서비스와 보내는 도구(`control`)를 돌립니다 |
| 기록 파일을 보는 사람 | 없음 | 2-5 | 2-4 명령, 2-5 "해석할 때 주의" |
| 다른 노드에 붙이는 팀원 | 1장 순서대로 붙입니다 | 2-5 | 3-6 |

fleet PC의 키 쌍은 **12-12 시험 뒤에** 만듭니다. 만드는 법은 `pc/log_ingest/README.md` 2장입니다. 받는 범위가 지난 15일이라 **12-27 전에** 보내야 합니다.

### 0-2. 상태

| 무엇 | 상태 | 코드 · 문서 위치 | 언제 |
|---|---|---|---|
| `comm_log` 라이브러리(줄 만들기 · 쓰기 스레드 · jsonl · LOST 정리) | 있음(코드) | `pc/fleet_core/fleet_core/common/comm_log.py` | 지금 |
| 브리지에 붙임(`submit_trip` · 관리 명령 · `set_run_mode`) | 있음(코드) | `pc/service_bridge/service_bridge/ros/{dispatcher,command_sender,run_mode_sender}.py` | 지금 |
| central에 붙임(`list_board_trips`) | 있음(코드) | `pc/central/central/central_node.py` | 지금 |
| jsonl 기록(노드마다 실행마다 새 파일) | 있음(코드) | 기본 `~/iponic_logs/comm/` | 지금 |
| fleet `Report*` 줄(`hello` · `report_trip` · `report_order` · `report_command`) | 아직 코드에 없음. 넣기로 정함(F-23 · CL-05, 12-09) | `pc/fleet_manager/fleet_manager/fleet_manager_node.py` `_flush_reports`. 주문·운영 관제 담당이 작은 PR로 넣고 fleet 담당이 리뷰 | 12-11 병합 순서의 끝 |
| fleet → 로봇 관리 명령 · `set_mode` 줄 | 12-12 필수에서 뺌(CL-03, 정함 12-08). RQ-F8이 끝났을 때만 붙임 | `fleet_manager_node.py`, `robot_calls.py` | 시험 뒤 |
| 로그 DB · 기록 노드(`log_recorder`, 토픽 기록) | 있음(코드). `comm_log`와는 별개 | `design/logdb/`, `pc/log_recorder/` | 지금 |
| 로그 서버 연결 방식 HTTP + JWT | 정함(CL-12, 12-09) | 설계안 3-7, 이 문서 3장 | |
| 받는 서비스 · 보내는 도구 · DB `comm_log` 표 | 있음(`pc/log_ingest`, `design/logdb/migrations/002_comm_log.sql`). 요청 경로 · 포트 · 응답은 3-1 | [`pc/log_ingest/README.md`](../pc/log_ingest/README.md) | 지금 |
| CL-07 ~ CL-10(`comm_log` 표의 SQL은 위 줄에 있음) | 제안(SQL은 구현됨, 보관 기간 · 받는 쪽 기록 등은 아직 제안) | 설계안 5장, 설계안 3-7 | |

12-12 시험에서는 **관제 PC의 브리지 · central 기록만** 실제로 보냅니다(등록 이름 `control`, 사용자 2026-12-10). fleet PC는 시험 뒤 **자기 키로 직접** 보냅니다(`--once`, 12-27 전). 파일을 옮겨 `control`로 보내지 않습니다(3-6).

### 0-3. 구성

점선(┆)은 시험 뒤의 길입니다(관제 PC 안의 길은 12-12에도 돕니다). 받는 서비스 · 보내는 도구는 `pc/log_ingest`에 있습니다. 파일은 노드마다 하나씩 생깁니다.

```
 [fleet PC]                                 [주문·운영 관제 PC]
  fleet_manager (Report* 줄 PR 뒤)            service_bridge        central
        │ comm_log                               │ comm_log            │ comm_log
        ▼                                        ▼                     ▼
  ~/iponic_logs/comm/                        ~/iponic_logs/comm/
    {host}_fleet_manager_{boot_id}.jsonl       {host}_service_bridge_{boot_id}.jsonl
                                               {host}_central_{boot_id}.jsonl
        ┆                                        ┆
        ┆ 시험 뒤(12-27 전): fleet PC의 보내는 도구 ─ HTTP + JWT ─▶ 받는 서비스
        (관제 PC) 보내는 도구 ─ HTTP + JWT(127.0.0.1) ─▶ 받는 서비스 ─▶ 로그 DB ifp_log의 comm_log 표

  (별개) log_recorder ─▶ 로그 DB ifp_log (127.0.0.1:55433) ─▶ topic_log · recorder_log
```

`log_recorder`는 토픽을 로그 DB에 기록하는 노드입니다. `comm_log`와 따로 돌고, 이 문서에서는 2-5의 질의 `04`에만 나옵니다.

---

## 1. comm_log 함수 사용 방법

서비스를 부르는 쪽(클라이언트) 노드가 "보냈다 · 답을 받았다 · 시간이 지나 버렸다 · 서버가 안 보인다"를 jsonl 줄로 남기는 공용 라이브러리입니다. 상태: **있음(코드)**. 파일은 `pc/fleet_core/fleet_core/common/comm_log.py`(`feat/sprint6-order-manage`, `dev` 병합 뒤)입니다.

| 함수 | 부르는 자리 | 돌려주는 것 |
|---|---|---|
| `CommLog(node, mode, boot_id=None, ...)` | 노드 생성자에서 한 번 | 객체 |
| `ready(client, name, target="")` | `service_is_ready()`를 부르던 자리 | `bool` (`service_is_ready()` 그대로) |
| `sent(future, name, target="", ref="", limit_ms=0)` | `call_async` 바로 뒤 | 없음 |
| `dropped(future, result)` | `remove_pending_request` 바로 뒤 | 없음 |
| `sweep()` | 부를 일 없음(쓰기 스레드가 10초마다 부름) | 쓴 줄 수 |
| `close()` | 노드 `destroy_node`에서 | 없음 |

공통 성질:
- **부르는 쪽을 막지 않습니다(IR-31).** `sent` · `dropped` · `ready`는 줄을 메모리 대기열에 넣기만 합니다. 파일은 쓰기 스레드 하나가 씁니다. 파일을 못 써도 예외를 위로 던지지 않고 줄만 버립니다.
- 시각: `ts`는 보낸 때의 벽시계(`time.time()`), `ms`는 보낸 때부터 콜백이 돈 때까지의 `time.monotonic()` 차이(밀리초)입니다. ROS 시계 · sim time은 쓰지 않습니다.
- `comm_log=false`로 끄면(1-6) `sent` · `dropped` · `sweep`은 아무 일도 하지 않고, `ready`는 `service_is_ready()` 값만 돌려줍니다.

### 1-1. 가져오기 · 만들기

```python
from fleet_core.common.comm_log import CommLog

# 노드 생성자에서 한 번
self._comm = CommLog(self, mode=lambda: self._mode or "UNKNOWN", boot_id=self._boot_id)
```

시그니처(코드 그대로): `CommLog(node, mode, boot_id=None, *, wall=time.time, mono=time.monotonic, sink=None, thread=True)`

| 인자 | 뜻 |
|---|---|
| `node` | rclpy 노드(자기 자신). `get_name()` · 파라미터 · `get_logger()`만 씁니다 |
| `mode` | **필수.** 인자 없이 부르면 운영 모드 문자열(`NORMAL` · `TEST`)을 돌려주는 함수입니다. 줄을 만들 때마다 부릅니다. 모드를 받기 전에는 `"UNKNOWN"`을 돌려주게 만듭니다. 라이브러리는 돌려받은 값을 `str()`로 적으므로 `None`을 돌려주면 `"None"`이 적힙니다. 그래서 `or "UNKNOWN"`을 붙입니다(central이 이 모양). 함수가 예외를 내면 `"UNKNOWN"`으로 적습니다 |
| `boot_id` | 노드 한 번 실행의 이름입니다. 파일 이름과 모든 줄에 들어갑니다. 넘기지 않으면 무작위 12자리 16진수입니다. 노드에 이미 `boot_id`가 있으면 넘깁니다(central은 자기 boot_id 32자리를 넘김. fleet은 `_fleet_boot_id`(uuid 36자)를 넘길 예정) |
| `wall` · `mono` · `sink` · `thread` | 시험용(1-5). 운영 코드에서는 넘기지 않습니다 |

설계안 3-2 스케치와 다른 점: `mode`는 생략할 수 없고, 생략했을 때 `/system/mode`를 구독하는 기능은 없습니다. 시험용 시계 인자는 `clock=`이 아니라 `wall=` · `mono=`입니다.

만들 때 일어나는 일:
- 파라미터 `comm_log` · `comm_log_dir`를 없으면 선언하고 읽습니다. 한 번만 읽습니다(1-6).
- 켜져 있으면 쓰기 스레드를 띄우고 머리 줄(2-1)을 대기열에 넣습니다. 파일은 쓰기 스레드가 머리 줄을 쓸 때(노드가 뜬 직후) 열고, 폴더가 없으면 만듭니다. 그래서 폴더 · 권한 문제는 생성자 예외가 아니라 그때의 WARN `comm log write failed`로 나타납니다.
- 파일 이름: `{comm_log_dir}/{host}_{node}_{boot_id}.jsonl`. 실행마다 새 파일입니다.
- 꺼져 있으면 WARN `comm log off (comm_log=false)`를 한 번 남기고 스레드도 파일도 만들지 않습니다.

객체 속성 가운데 볼 만한 것은 `path`(기록 파일 전체 경로)와 `dropped_lines`(못 쓰고 버린 줄 수, 정상이면 0)입니다.

한 노드에 `CommLog`는 하나만 만들고 그 노드의 모든 클라이언트에 같은 객체를 씁니다. 다른 클래스에 넘길 때는 키워드 인자 `comm=`로 받고 기본값을 `NULL_COMM_LOG`(1-5)로 둡니다. 브리지의 `Dispatcher` · `CommandSender` · `RunModeSender`가 이 모양입니다.

### 1-2. `sent(future, name, target="", ref="", limit_ms=0)`

**언제:** `client.call_async(request)`로 future를 받은 **바로 뒤**.

| 인자 | 뜻 |
|---|---|
| `future` | `call_async`가 돌려준 것. `dropped`에도 같은 객체를 넘깁니다 |
| `name` | contract의 key(예: `report_trip`, `submit_trip`) |
| `target` | 로봇 · 팔 이름. 상대가 브리지 · central이거나 대상이 주문인 호출은 빈 값 |
| `ref` | 요청 번호. 같은 요청을 다시 보낼 때 늘 같은 값을 넘깁니다. 무엇을 넣는지는 호출마다 정합니다(브리지 `submit_trip`은 `trip_id`, 관리 명령은 `request_id`, `set_run_mode` · `list_board_trips`는 빈 값, fleet `Report*`는 1-7 표) |
| `limit_ms` | 이 호출에 실제로 쓰는 응답 한도(밀리초). 줄에 적히고 `LOST` 판정(1-5)에도 씁니다 |

하는 일:
1. `(name, target, ref)`마다 `attempt`를 셉니다. 처음이면 1이고 같은 키로 또 부르면 1씩 늘어납니다. **`OK` · `REJECTED` 답을 받으면 그 키의 셈을 지웁니다**(다음에는 다시 1). 시간 초과로 버렸거나 `ERROR`이면 지우지 않습니다. 그래서 `attempt`는 "답을 받을 때까지 이어 보낸 횟수"입니다.
2. 보낸 시각 · 모드 · `attempt` · `limit_ms`를 열린 호출 목록에 적어 둡니다. 줄은 **답이나 `dropped`가 와야** 파일에 나갑니다.
3. `future.add_done_callback`으로 라이브러리가 콜백을 직접 붙입니다.

답이 오면 콜백이 한 줄을 씁니다(`phase=answer`):
- 응답의 `accepted`가 참이면 `OK`, 거짓이면 `REJECTED`. `accepted`가 없는 응답은 `OK`. 응답의 `reason`을 `reason` 칸에 적습니다(200자까지).
- `future.result()`가 예외를 던지면 `ERROR`(`reason`은 `"예외이름: 메시지"`), 취소된 future는 `ERROR` + `cancelled`.

하지 않는 것: 요청을 보내거나, 시간 한도를 감시하거나, 다시 보내지 않습니다. 시간 초과 판단은 부르는 쪽 몫이고 결과를 `dropped`로 알립니다. future 하나에 `sent`는 한 번입니다. 넘긴 인자가 잘못이면(예: `add_done_callback`이 없는 객체) 부르는 쪽에서 예외가 납니다.

### 1-3. `dropped(future, result)`

**언제:** 답을 기다리다 포기하고 `client.remove_pending_request(future)`를 부른 **바로 뒤**. 순서는 늘 `remove_pending_request` → `dropped`입니다. `dropped`가 `remove_pending_request`를 대신 부르지 않습니다.

`result`에는 버린 까닭을 넘깁니다. 라이브러리는 값을 검사하지 않습니다. 쓰는 값은 `TIMEOUT`(한도를 넘겨 버림) · `SUPERSEDED`(같은 요청의 다른 시도 · 새 요청에 밀림) · `CONFIRMED`(답 없이 상태 관측으로 확정)입니다.

하는 일: 그 future의 열린 줄을 `phase=drop`, `result=<넘긴 값>`, `ms`=보낸 뒤 지난 시간으로 닫아 한 줄 씁니다.
- **늦은 답:** `dropped`가 줄을 이미 닫았으면 나중에 답이 와도 아무것도 쓰지 않습니다. 답이 먼저 왔으면 뒤의 `dropped`도 아무것도 쓰지 않습니다. 한 호출에 줄은 하나입니다.
- 모르는 future를 넘겨도 조용히 돌아옵니다.
- `attempt` 셈은 지우지 않습니다. 다시 보내면 다음 `sent`가 `attempt` + 1입니다.

### 1-4. `ready(client, name, target="")`

**언제:** `client.service_is_ready()`를 부르던 자리를 **대신**합니다.

```python
if not self._comm.ready(client, "submit_trip"):   # = client.service_is_ready()
    ...
```

- 돌려주는 값은 `bool(client.service_is_ready())` 그대로입니다. 꺼져 있어도, `NULL_COMM_LOG`여도 같습니다. 그래서 바꿔 넣어도 동작이 달라지지 않습니다.
- `(name, target)`마다 마지막 값을 기억하고, **false로 바뀔 때(처음부터 false일 때 포함) 한 줄**만 씁니다: `phase=ready`, `result=NOT_READY`, `ms=null`, `attempt=null`, `ref` 빈 값, `limit_ms=0`. false가 이어지는 동안은 쓰지 않습니다. 그래서 줄 수는 "끊김 횟수"입니다.
- `NOT_READY`는 "서버가 보이지 않아 이번에는 보내지 않음"입니다. `sent`를 부르지 않는 경우의 유일한 기록입니다.
- `client.service_is_ready()`가 던지는 예외는 막지 않습니다.
- 여러 종류를 한 루프에서 확인하면(예: fleet `_flush_reports`) 종류마다 `name`을 달리 넘깁니다. 같은 `name` · `target`이면 서버 둘의 끊김이 하나로 묶여 가려집니다.

### 1-5. `close` · `sweep` · `NULL_COMM_LOG` · 시험용

**`close()`:** 노드가 끝날 때 한 번 부릅니다. 대기열에 남은 줄을 쓰고(최대 2초 기다림) 스레드를 멈추고 파일을 닫습니다. 두 번 불러도 됩니다.

```python
def destroy_node(self):
    comm = getattr(self, "_comm", None)    # 생성자가 중간에 실패해도 안전하게
    try:
        if comm is not None:
            comm.close()
    finally:
        super().destroy_node()
```

부르지 않으면: 이미 쓴 줄은 남습니다(한 줄마다 flush). 그러나 **종료 순간 대기열에 있던 줄은 사라집니다.** 쓰기 스레드는 daemon이라 종료를 막지는 않습니다. `close` 뒤의 `sent` · `dropped`는 파일에 나가지 않습니다(쓰기 스레드가 있을 때).

**`sweep()`:** 노드가 부를 일이 없습니다. 쓰기 스레드가 10초마다 부릅니다. 열린 호출 가운데 `max(limit_ms × 10, 120초)` 넘게 지난 것을 `phase=drop`, `result=LOST`, `ms=null`로 닫습니다. 쓴 줄 수를 돌려주고, 꺼져 있으면 0입니다. `LOST`는 **`dropped`를 부르는 자리를 빠뜨렸다**는 신호이고, 정상이면 0줄입니다. 직접 부르는 것은 시험용 `thread=False`일 때뿐입니다(쓰기 스레드가 없음).

**`NULL_COMM_LOG`:** 아무 일도 하지 않는 대역입니다. `sent` · `dropped` · `close`는 빈 함수, `sweep`은 0, `ready`는 `client.service_is_ready()`를 돌려줍니다.

**시험:**
- 노드 없이 클래스를 만드는 시험(가짜 노드)에는 `comm=NULL_COMM_LOG`를 쓰거나 `_comm = NULL_COMM_LOG` 한 줄을 더합니다. `_comm`이 없으면 `AttributeError`가 납니다.
- 노드 전체를 띄우는 시험은 실제 `~/iponic_logs/comm`에 파일을 남기지 않게 `comm_log.DEFAULT_DIR`을 임시 폴더로 바꿉니다. 노드를 만들기 **전에** 바꿉니다. 예: `pc/service_bridge/test/conftest.py`의 `comm_dir` fixture(`feat/sprint6-order-manage`, `dev` 병합 뒤).
- 라이브러리 자체 시험은 `pc/fleet_core/test/test_comm_log.py`에 있습니다. 시험용 인자(`sink=list` · `thread=False` · 가짜 `wall` · `mono`)와 가짜 노드 · future 클래스는 그 파일을 봅니다. `feat/sprint6-order-manage`(병합 뒤에는 `dev`)를 받은 저장소의 맨 위 폴더에서:

```bash
cd pc/fleet_core && PYTHONPATH=. python3 -m pytest test/test_comm_log.py test/test_comm_loss_policy.py -q
```

**한도와 실패 처리:**

| 경우 | 동작 |
|---|---|
| 대기열 10,000줄이 가득 참 | 그 줄은 버리고 `dropped_lines`를 올립니다. WARN `comm log queue full: dropped N lines`는 60초에 한 번 |
| 폴더를 못 만들거나 파일을 못 씀(`OSError`) | WARN `comm log write failed: ...` **한 번**. 그 뒤 모든 줄을 버립니다. 다시 열어 보지 않으므로 노드를 다시 띄웁니다 |
| JSON으로 못 바꾸는 줄 | 그 줄만 버리고 뒤 줄은 계속 씁니다. WARN `comm log bad line dropped`는 처음 한 번 |
| 콜백 · 쓰기 스레드 안의 예외 | 삼키고 `dropped_lines`만 올립니다. 부르는 쪽 실행기는 죽지 않습니다 |

### 1-6. 파라미터 `comm_log` · `comm_log_dir`

| 파라미터 | 기본 | 뜻 |
|---|---|---|
| `comm_log` | `true` | `false`면 기록하지 않음. 시작 때 WARN 한 줄 |
| `comm_log_dir` | `~/iponic_logs/comm` | 기록 폴더. 라이브러리가 `~`를 펼칩니다(ROS 파라미터는 펼치지 않음) |

- **라이브러리가 선언하고 읽습니다.** 노드 코드에서 따로 선언하지 않습니다. `pc.launch.py` 인자로도 넘기지 않습니다(F-17, 정함 12-09). 기본이 켬입니다.
- **시작할 때 한 번만 읽습니다.** 실행 중에 `ros2 param set`으로 바꿔도 반영되지 않습니다.
- 끄기: `--ros-args -p comm_log:=false`(브리지 예: `~/venv/iponic/bin/python -m service_bridge.main --ros-args -p mode:=NORMAL -p comm_log:=false`. 브리지는 필수 파라미터 `mode`가 없으면 켜지지 않습니다). 폴더 바꾸기: `--ros-args -p comm_log_dir:=<폴더>`.

### 1-7. 붙이는 예

붙이는 모양은 넷입니다: 생성자에서 `CommLog` 한 번 · `service_is_ready` 자리에 `ready` · `call_async` 뒤 `sent` · 버린 뒤 `dropped`. 그리고 `destroy_node`에서 `close`.

**브리지에 붙은 실제 코드**(`pc/service_bridge/service_bridge/ros/dispatcher.py`). `BridgeNode`가 `CommLog(self, mode=lambda: self._mode)`로 하나를 만들어 `comm=`으로 넘깁니다. 브리지의 `_mode`는 시작 파라미터 `mode`(NORMAL · TEST, 필수)라 `UNKNOWN`이 되지 않습니다.

```python
if not self._comm.ready(self._client, "submit_trip"):        # service_is_ready 자리
    ...
self._future = self._client.call_async(convert.submit_request(item))
self._comm.sent(self._future, "submit_trip", ref=item.trip_id,
                limit_ms=int(REPLY_TIMEOUT_SEC * 1000))

def _abandon(self) -> None:                                   # 한도를 넘겨 버릴 때
    future, trip_id = self._future, self._trip_id
    self._future = None
    self._client.remove_pending_request(future)
    self._comm.dropped(future, "TIMEOUT")
    self._fail(trip_id, "TIMEOUT")
```

같은 모양이 `command_sender.py`(관리 명령, `ref=item.request_id`) · `run_mode_sender.py`(`set_run_mode`) · `central_node.py`(`list_board_trips`)에도 있습니다.

**fleet `Report*`에 붙이기.** 상태: **아직 코드에 없음.** 정함(F-23, 12-09):
1. 주문·운영 관제 담당이 `comm_log` PR(12-10) 위에서 브랜치를 따 작은 PR로 넣고, fleet 담당이 리뷰합니다.
2. 병합은 fleet 담당의 RQ-F2 · F8 PR 뒤, 12-11 병합 순서의 끝입니다.
3. `fleet_manager`는 이미 `fleet_core`에 의존합니다(`package.xml`). 그래서 fleet PC는 병합된 `dev`를 받아 평소처럼 빌드하면 됩니다. 따로 설치할 것은 없습니다.
4. 12-12 시험에 fleet 줄이 못 실리면 브리지가 받는 쪽 기록으로 대신하기로 했습니다(F-23). 그 받는 쪽 기록(`side=server`, CL-10)은 제안이고 지금 코드에 없습니다.

붙일 자리는 `fleet_manager_node.py` `_flush_reports`의 세 곳입니다: 한도를 넘긴 요청을 `remove_pending_request`로 버리는 자리, `ready` 딕셔너리를 만드는 `service_is_ready()` 자리, `call_async` 자리. 자리별 값은 fleet 개발 요청 AI용 RQ-F9의 자리 표를 따릅니다.

| 종류 | `name` | `target` | `ref` | `limit_ms` |
|---|---|---|---|---|
| `HELLO` | `hello` | 노드 이름(RQ-F9 표 그대로. 어떤 값인지는 PR에서 확정) | `""` | 3000 |
| `TRIP` | `report_trip` | `""` | `f"{trip_id}#{report_epoch}.{report_n}"` | 3000 |
| `ORDER` | `report_order` | `""` | `order_id` | 3000 |
| `COMMAND` | `report_command` | `""` | `request_id` | 3000 |

- 3000 ms는 `ReportQueue`가 쓰는 응답 한도 `REPORT_REPLY_LIMIT_S`(3.0초, `fleet_core/common/params.py`)와 같은 값입니다. 코드에서는 이 상수로 넘기면 어긋나지 않습니다.
- `ref`는 `Send.key`(대기열 안 번호)가 아니라 `send.payload`에서 꺼냅니다. payload는 종류마다 다릅니다: `HELLO`는 boot_id 문자열, `TRIP`은 `TripReport`(`trip_id` · `epoch` · `n`, 이것이 `ReportTrip`의 `report_epoch` · `report_n`), `ORDER`는 `ReportOrderCmd`(`order_id`), `COMMAND`는 `CommandReport`(`request_id`). `ReportTrip`에는 `request_id` 칸이 없습니다.
- 다시 보낼 때 대기열은 같은 payload를 보내므로 `ref`가 시도마다 같고, `attempt`가 이어서 세어집니다.

붙인 모양의 **예**입니다. 제안 모양이고 PR에서 확정합니다. `HELLO_TARGET`은 PR에서 정할 자리입니다.

```python
# 모듈 수준: 종류 → contract 키. 네 종류 모두
_NAME = {HELLO: "hello", TRIP: "report_trip", ORDER: "report_order", COMMAND: "report_command"}

def _report_ref(send) -> str:
    p = send.payload
    if send.kind == TRIP:
        return f"{p.trip_id}#{p.epoch}.{p.n}"
    if send.kind == ORDER:
        return p.order_id
    if send.kind == COMMAND:
        return p.request_id
    return ""                                  # HELLO

# 생성자: self._fleet_boot_id를 만든 뒤 한 번
self._comm = CommLog(self, mode=lambda: self._mode_sync.system_mode or "UNKNOWN",
                     boot_id=self._fleet_boot_id)

# _flush_reports 안
#  1) 한도를 넘겨 버리는 자리: remove_pending_request 바로 뒤
self._report_clients[kind].remove_pending_request(future)
self._comm.dropped(future, "TIMEOUT")
#  2) service_is_ready 자리
ready = {kind: self._comm.ready(client, _NAME[kind])
         for kind, client in self._report_clients.items()}
#  3) call_async 바로 뒤
future = self._report_clients[send.kind].call_async(_REQUEST[send.kind](send.payload))
self._comm.sent(future, _NAME[send.kind],
                target=HELLO_TARGET if send.kind == HELLO else "",
                ref=_report_ref(send), limit_ms=int(REPORT_REPLY_LIMIT_S * 1000))

# destroy_node: 1-5의 모양으로 self._comm.close()
```

- `self._mode_sync.system_mode`는 `/system/mode`를 받기 전에 `None`입니다. `or "UNKNOWN"`이 없으면 줄에 `"None"`이 적힙니다(1-1).
- fleet 노드 이름은 `fleet_manager`이므로 파일은 `{host}_fleet_manager_{boot_id}.jsonl`, 줄의 `node`는 `fleet_manager`가 됩니다.
- 서버로 보내는 일은 이 라이브러리가 하지 않습니다. 파일이 원본이고, 보내는 일은 따로 도는 보내는 도구가 합니다(3장).

**PR 리뷰 점검표** (fleet `Report*`와 다른 노드 모두):
- [ ] 생성자에서 `CommLog`를 한 번 만들고, `mode`가 받기 전 `"UNKNOWN"`을 돌려준다(1-1)
- [ ] `destroy_node`에서 `close()`를 부른다(1-5)
- [ ] `service_is_ready()` 자리를 `ready()`로 바꿨고, 종류마다 `name`이 다르다(1-4)
- [ ] `_NAME`에 네 종류가 모두 있다. 빠지면 `_NAME[kind]`에서 `KeyError`가 나 fleet 노드가 멈춘다
- [ ] `sent`는 `call_async` 바로 뒤이고, `ref`는 위 표대로 시도마다 같다(1-2)
- [ ] 버리는 자리마다 `remove_pending_request` 바로 뒤에 `dropped`가 있다. 빠지면 `LOST`가 남는다(1-3 · 1-5)
- [ ] `limit_ms`는 실제 쓰는 한도다. 0이면 `LOST` 기한이 120초로만 정해지고 분석에서 TIMEOUT 줄을 가르기 어렵다
- [ ] 가짜 노드 시험은 `NULL_COMM_LOG`, 노드 전체를 띄우는 시험은 `DEFAULT_DIR`을 임시 폴더로(1-5)

---

## 2. 기록 파일 읽기와 확인

상태: 파일 쓰기는 **있음(코드)**입니다. 2-4의 명령은 표본 파일(브리지 · central 두 노드, 가짜 호출)로 돌려 본 것입니다. 결과 숫자는 표본 값입니다.

### 2-1. 파일 이름 · 머리 줄

| 항목 | 내용 |
|---|---|
| 폴더 | 파라미터 `comm_log_dir`. 기본 `~/iponic_logs/comm` |
| 파일 이름 | `{comm_log_dir}/{host}_{node}_{boot_id}.jsonl` |
| `host` | 그 PC의 `socket.gethostname()` |
| `node` | ROS 노드 이름. 지금 붙은 곳은 `service_bridge` · `central`. fleet은 줄을 넣으면 `fleet_manager` |
| `boot_id` | 1-1. 브리지는 12자리 16진수, central은 32자리, fleet은 36자(예정) |
| 새 파일 | 노드를 켤 때마다 `boot_id`가 새로 정해져 **실행마다 새 파일**입니다 |
| `comm_log=false` | 파일을 만들지 않습니다. 시작 때 WARN 한 줄만 남습니다 |

첫 줄은 **머리 줄**입니다. 호출 줄과 칸이 다릅니다.

| 칸 | 값 |
|---|---|
| `v` · `seq` · `kind` | 1 · 0 · `"header"` |
| `host` · `node` · `boot_id` | 위와 같음 |
| `ros_domain_id` · `discovery_server` | 노드가 켜질 때의 환경 변수 `ROS_DOMAIN_ID` · `ROS_DISCOVERY_SERVER`(없으면 빈 문자열) |
| `ts` | `CommLog`를 만든 시각(벽시계, UTC, 밀리초) |

머리 줄에는 `result` · `ms`가 없습니다. 호출 줄만 보려면 `kind == "srv"`로 거릅니다. 머리 줄의 `ros_domain_id` · `discovery_server`로 그 노드가 어느 망에 붙어 있었는지 확인합니다.

### 2-2. 칸 표 (`v = 1`)

한 줄 = JSON 하나. 아래는 코드가 호출 줄에 쓰는 순서입니다(`CommLog._line`). 칸 표는 CL-06(정함 12-08)으로 고정했습니다.

| 순서 | 칸 | 뜻 |
|---|---|---|
| 1 | `v` | 칸 표 판. 지금 1 |
| 2 | `ts` | **보낸** 시각(벽시계, ISO 8601, UTC `+00:00`, 밀리초). 답이 온 시각이 아닙니다 |
| 3 | `seq` | 그 파일 안의 줄 번호. 머리 줄이 0, 호출 줄은 1부터. 줄은 닫힌 순서로 쓰이므로 `ts`가 늘 늘어나지는 않습니다 |
| 4 · 5 · 6 | `host` · `node` · `boot_id` | 2-1 |
| 7 | `up_s` | 보낼 때 노드가 뜬 지 몇 초째인지. 켠 직후 호출을 따로 보려는 칸 |
| 8 | `system_mode` | 보낼 때 `mode()` 값. 브리지는 자기 `mode` 파라미터(`NORMAL` · `TEST`). central · fleet은 `/system/mode`를 받기 전 `UNKNOWN` |
| 9 | `kind` | 호출 줄은 `srv`(액션용 `action`은 쓰는 곳 없음) |
| 10 | `side` | 지금 코드는 `client`(보낸 쪽)만 씁니다. `server`(받는 쪽)는 CL-10(제안)이 들어가면 씁니다 |
| 11 | `name` | contract `key` |
| 12 | `target` | 로봇 · 팔 이름. 빈 값이 있음(1-2) |
| 13 | `ref` | 요청 번호(1-2, 1-7 표) |
| 14 | `attempt` | 같은 `(name, target, ref)`의 몇 번째 보냄(1-2). `NOT_READY` 줄은 `null` |
| 15 | `phase` | `answer`(답을 받음) · `drop`(부르는 쪽이 버림) · `ready`(준비 안 됨) |
| 16 | `result` | 2-3 |
| 17 | `reason` | 응답 사유 또는 예외. 200자까지 |
| 18 | `ms` | 보낸 뒤 걸린 시간(밀리초). `NOT_READY` · `LOST`는 `null` |
| 19 | `limit_ms` | 그때 쓴 응답 한도. `NOT_READY`는 0 |

설계안 3-3과 다른 점: 코드에는 설계안에 없는 머리 줄이 있습니다. 설계안이 액션용으로 적은 `phase` 값 `accepted` · `rejected` · `result`는 쓰지 않습니다(액션은 12-12 범위가 아님).

### 2-3. `result` 값

값 목록은 CL-06(정함 12-08)입니다. 집계 규칙은 CL-04(잠정 확정, 정함 12-08)입니다. IR-40 한도 자체는 시험 뒤 확정합니다.

| 값 | 언제 | 집계에서 (설계안 3-4) |
|---|---|---|
| `OK` · `REJECTED` | 답을 받았을 때(`accepted` 참 · 거짓). `phase=answer` | 응답 시간 표본 |
| `TIMEOUT` | 부르는 쪽이 한도를 넘겨 `dropped(future, "TIMEOUT")`으로 버릴 때 | TIMEOUT 수 |
| `SUPERSEDED` | 같은 요청의 다른 시도가 답을 받았거나 새 요청에 밀려 버릴 때 | 분모에서 뺌 |
| `CONFIRMED` | 답 없이 상태 관측으로 확정되어 버릴 때 | 분모에서 뺌 |
| `NOT_READY` | `ready()`가 서버 없음을 보았을 때. 준비 상태가 false로 **바뀔 때만** 한 줄 | 분모에서 빼고 따로 셈 |
| `ERROR` | 응답을 받다가 예외가 났거나 호출이 취소됐을 때 | 따로 셈 |
| `LOST` | `dropped` 없이 `max(limit_ms × 10, 120초)` 넘게 열려 있던 호출(1-5) | 따로 셈. **0이어야 정상** |

설계안 3-4의 액션 결과용 `SUCCEEDED` · `ABORTED` · `CANCELED`는 코드에 없습니다.

### 2-4. 확인 명령 예

`jq`가 필요합니다. `jq`가 없는 PC는 끝의 파이썬 한 줄을 씁니다. 시험 전 · 당일에 꼭 쓰는 것은 ① ② ④ ⑤ ⑦이고, ③ ⑥은 더 볼 때 씁니다.

폴더에 `.jsonl` 파일이 하나도 없으면 `*.jsonl`이 글자 그대로 넘어가 "No such file" 오류가 납니다. 먼저 ①로 파일이 있는지 봅니다.

```bash
cd ~/iponic_logs/comm          # 또는 바꾼 comm_log_dir
# ① 파일별 줄 수 (머리 줄 1 + 호출 줄)
wc -l *.jsonl
# ② 노드별 result 수
jq -r 'select(.kind=="srv") | [.node, .result] | @tsv' *.jsonl | sort | uniq -c
```

②의 표본 결과: `2 central OK`, `1 central REJECTED`, `1 central TIMEOUT` … 처럼 노드 · result별 개수가 나옵니다.

**③ `name` · `target`별 `ms` 최댓값과 건수** (`ms`가 `null`인 줄은 뺌)

```bash
jq -s -r '[.[] | select(.kind=="srv" and .ms!=null)]
          | group_by([.name,.target])[]
          | [.[0].name, .[0].target, (map(.ms)|max), length] | @tsv' *.jsonl
```

표본 결과 한 줄: `report_trip  pinky1  2100.226  2`. `target`이 빈 호출은 둘째 칸이 빕니다. 응답 시간 표본만 보려면 `select`에 `and (.result=="OK" or .result=="REJECTED")`를 더합니다.

**④ TIMEOUT · LOST 줄 보기**

```bash
jq -c 'select(.result=="TIMEOUT" or .result=="LOST")
       | {ts,node,name,target,ref,attempt,ms,limit_ms,result}' *.jsonl
```

TIMEOUT 줄의 `ts`는 보낸 시각이고 `ms`는 버린 때까지입니다. 이 사이에 같은 `target`의 상태 토픽이 비었는지 로그 DB에서 맞춰 보는 것이 설계안 3-8의 "잇기"입니다.

**⑤ `system_mode`가 바뀌었는지** (파일마다 연속 구간별 줄 수)

```bash
for f in *.jsonl; do echo "$f"; jq -r 'select(.kind=="srv").system_mode' "$f" | uniq -c; done
```

central · fleet 파일은 처음에 `UNKNOWN`일 수 있고 모드를 받은 뒤 `NORMAL` · `TEST`가 되어야 합니다. 끝까지 `UNKNOWN`뿐이면 그 노드가 `/system/mode`를 받지 못한 것입니다. 브리지 파일은 처음부터 `NORMAL` · `TEST`입니다. 호출 줄이 없는 파일은 이 방법으로 알 수 없으니 ①을 먼저 봅니다.

**⑥ 줄 번호가 빠짐없이 이어지는지**

```bash
for f in *.jsonl; do echo -n "$f "; jq -s '[.[].seq] == [range(0; length)]' "$f"; done
```

`true`면 빠진 줄이 없습니다. `false`면 번호를 받은 줄이 쓰이지 못하고 버려진 것입니다(대기열이 가득 참 · JSON으로 못 바꿈 등, 1-5 표).

**⑦ 파일마다 마지막 줄**

```bash
tail -q -n1 *.jsonl | jq -c '{host,node,seq,ts,result}'
```

`-q`가 없으면 파일이 둘 이상일 때 `tail`이 파일 이름 줄을 끼워 넣어 `jq`가 멈춥니다.

**jq가 없을 때 (② 대신)**

```bash
python3 -c '
import json,glob,collections
c=collections.Counter()
for f in glob.glob("*.jsonl"):
    for l in open(f):
        d=json.loads(l)
        if d.get("kind")=="srv": c[(d["node"],d["result"])]+=1
print(dict(c))'
```

**p95를 낼 때(CL-04, 정함 12-08):** 한 구간(`name` × `target`)의 응답 시간 표본(`OK` · `REJECTED`)이 20건 미만이면 p95를 내지 않고 max만 냅니다. TIMEOUT 비율이 5%를 넘으면 p95는 "한도 이상(잘림)"으로만 적습니다. 건수는 ③의 `select`에 `OK` · `REJECTED` 조건을 더한 뒤 마지막 칸으로 봅니다.

### 2-5. 확인 순서 (시험 전 · 당일 · 뒤)

설계안 6-2 ~ 6-4 가운데 `comm_log`에 관련된 항목입니다. 괄호는 하는 사람입니다. 설계안의 일정(12-11까지 준비, 12-12 시험)은 가정입니다.

**시험 전**

- [ ] (각 PC) `~/iponic_logs/comm`을 비우거나 시험용 `comm_log_dir`를 정합니다. 파라미터는 시작할 때만 읽으므로 노드를 켜기 전에 정합니다.
- [ ] (주문·운영 관제 담당) 브리지 · central을 띄우고 노드마다 새 jsonl이 생기는지 봅니다. 머리 줄과 호출 줄 1줄 이상(①, ②). fleet 파일은 `Report*` 줄 PR이 들어간 판일 때만 생깁니다. 없으면 브리지 · central 두 파일만 있는 것이 정상입니다.
- [ ] (노드를 띄운 사람) 시작 로그에 `comm log off` WARN이 없는지 봅니다.
- [ ] (주문·운영 관제 담당) 모드를 한 번 바꿔 본 뒤 ⑤로 central(과 fleet)의 `system_mode`가 `UNKNOWN`에서 바뀌는지 봅니다.
- [ ] (각 PC) 머리 줄의 `ros_domain_id` · `discovery_server`가 쓰려던 값인지 봅니다.
- [ ] (각 PC) `chronyc tracking`이 돌아가는지 봅니다. 시험 당일에 결과를 저장해야 합니다(이 문서가 더한 항목).

**시험 당일**

- [ ] (각 PC) 시작 전: `chronyc tracking` 결과를 저장합니다. 각 터미널의 `ROS_DOMAIN_ID` · `ROS_DISCOVERY_SERVER`를 적어 둡니다.
- [ ] (주문·운영 관제 담당) 시험 중: 일부러 넣은 장애(재시작 · 망 끊기 · 강제 입력)의 벽시계 시각표를 적습니다. 가짜 로봇 `target` 목록도 적습니다(관제 PC 안이라 응답이 빠름).
- [ ] (각 PC) 끝난 뒤: `chronyc tracking`을 다시 저장합니다. jsonl 파일 크기와 마지막 줄을 봅니다(①, ⑦).
- [ ] (주문·운영 관제 담당) `log_recorder`도 돌렸다면 질의 `tools/logdb/queries/04_recorder_log.sql`로 기록 노드의 GAP · DROP을 봅니다. 기록 노드가 끊긴 구간을 망 탓으로 읽지 않기 위해서입니다. 기록 노드가 멈춰도 시험은 이어 갑니다(IR-55).

**시험 뒤**

- [ ] (각 PC → 관제 PC) jsonl을 옮깁니다(3-6).
- [ ] (분석하는 사람) 1차 분석은 DB 없이 jsonl로 바로 해도 됩니다(설계안 3-8 결과 표).

**해석할 때 주의** (설계안 3-8, 해석 방법)

| 주의 | 내용 |
|---|---|
| `ts`는 UTC | `+00:00`이 붙은 UTC입니다. 현지 시각이 아닙니다 |
| `ms`의 뜻 | 보낸 뒤 **부르는 쪽 실행기가 응답 콜백을 돌 때까지**입니다. 실행기가 바빠 늦게 돈 시간이 섞입니다 |
| 한 PC 안에서만 | 응답 시간은 한 PC 안의 `ms`만 씁니다. PC 사이 순서는 벽시계 `ts`로 맞추고, 허용 오차는 각 PC의 chrony 오프셋 + 1초입니다(설계안 3-8. 시계 기준은 IR-42) |
| dispatcher TIMEOUT | dispatcher는 시간 초과를 1초 간격으로 확인합니다. 실제 한도는 2~3초이고 TIMEOUT 줄의 `ms`는 2000~3000이 정상입니다 |
| 한도보다 긴 OK | `ms > limit_ms`인 `OK`는 이상이 아닙니다(확인 시각이 오기 전에 답이 도착한 경우) |
| 따로 볼 것 | `NOT_READY` · `SUPERSEDED` · `CONFIRMED`는 분모에서 빼고 따로 셉니다. `up_s`가 작은 켠 직후 호출도 따로 봅니다(디스커버리 전일 수 있음, K-6) |
| `set_run_mode`의 NOT_READY | 보낼 것이 없을 때에도 central이 사라진 것으로 셉니다 |
| 표본 수 | CL-04(2-4 끝) |
| `LOST` | 0이어야 정상입니다. 0이 아니면 그 `name`의 버리는 자리를 확인합니다 |
| 버린 줄 | `dropped_lines`는 노드 안의 값이라 파일에 남지 않습니다. 노드 로그의 WARN(1-5 표)과 ⑥으로 봅니다 |

---

## 3. 로그 서버 연결 준비 (HTTP + JWT)

통신 기록 jsonl을 로그 서버(주문·운영 관제 PC)로 보내기 위한 준비입니다. 연결 방식은 정했습니다(CL-12, 12-09). 받는 서비스와 보내는 도구는 `pc/log_ingest`에 **있습니다**(설치 · 실행: [`pc/log_ingest/README.md`](../pc/log_ingest/README.md)). 12-12 시험에서는 관제 PC 안에서만 보내고, fleet PC는 시험 뒤 **12-27 전에** 보냅니다. 이 절은 정해진 값과 규칙을 모아 둔 것입니다.

### 3-1. 무엇이 정해졌고 무엇이 아직인지

| 항목 | 상태 | 내용 |
|---|---|---|
| 연결 방식 | 정함(CL-12, 12-09) | 보내는 PC가 HTTP로 보내고, 요청마다 자기 개인키로 서명한 토큰(JWT)을 붙입니다. 서버는 미리 등록한 공개키로만 확인합니다 |
| 서명 방식 | 정함(12-09) | Ed25519 키 쌍, 알고리즘 `EdDSA`. 리프레시 토큰은 없습니다. 만료되면 새로 서명합니다 |
| 토큰 칸 | 정함(12-09) | `sub`(등록 이름) · `iat`(만든 시각) · `exp`(`iat` + 60초) · `jti`(무작위 128비트 번호) · `bh`(본문 SHA-256). 모두 필수(3-4) |
| 전송 | 정함(12-09) | 연구실 망 안이라 HTTP로 시작합니다. TLS는 지금 하지 않습니다(약점은 4-3) |
| 크기 상한 | 있음(코드) | 본문 1,048,576바이트(넘으면 413), 한 요청 1,000줄, 한 줄 4,096바이트(줄바꿈 뺀 길이), 글자 칸 200자. 보내는 도구도 이 안에서 묶습니다 |
| 받는 서비스 | 있음(`pc/log_ingest`) | 관제 PC에서 브리지와 다른 프로세스로 돕니다(FastAPI, uvicorn workers 1, systemd 유닛 예시). `0.0.0.0`에는 묶지 않고, `listen`은 IP 글자만 받습니다 |
| 요청 경로 · 포트 · 본문 형식 · 응답 모양 | 있음(코드) | 아래 "요청 · 응답" 표 |
| 보내는 도구 | 있음(`pc/log_ingest`) | 각 PC에서 새 줄만 읽어 묶음으로 보내고, 보낸 위치를 PC 쪽 상태 파일에 기억합니다. 표준 라이브러리 + `python3-jwt` · `python3-cryptography`만 씁니다(F-24) |
| DB `comm_log` 표 | 있음(`design/logdb/migrations/002_comm_log.sql`, 스키마 판 2) | 유일 색인 `(boot_id, node, seq, ts)`, 계정 `comm_ingest`(INSERT만) |
| 키 파일 형식 · 저장 위치 | 있음(코드) | PEM(Ed25519). 개인키는 홈 아래 저장소 밖 폴더(700), 파일 600, 암호 없음. 기본 `~/.config/iponic/log_ingest/sender_key.pem`(설정에 `private_key`를 안 적으면 이 경로, 적으면 그 경로) |
| 서버 주소 · 포트 · 등록 이름 | 저장소 밖으로 따로 전달 | 저장소에 넣지 않습니다. 이 문서에서는 `<서버 주소>` · `<포트>` · `<등록 이름>`으로 씁니다 |
| 12-12 | 정함(사용자 2026-12-10) | 관제 PC의 브리지 · central 기록만 보냅니다(`control`, `127.0.0.1`). fleet PC는 시험 뒤 12-27 전에 자기 키로 보냅니다. 원본 설계안의 CL-01 "12-12까지 jsonl만"과 다르게 바뀐 점입니다 |
| `ts` 받는 범위 | 정함(사용자 2026-12-10) | 받은 시각 기준 **지난 15일 ~ 1일 뒤**, 시간대 오프셋 필수. 설계안 3-7의 ±7일을 넓혔습니다. 12-12 줄은 **12-27 전에** 보내야 합니다 |
| 보낼 줄 고르기 | 있음(코드) | 처음 켤 때 폴더에 있던 줄은 보내지 않고(현재 끝부터), `since` · `until`을 적으면 **줄의 `ts`** 로 고릅니다(파일 수정 시각이 아님) |

보내는 쪽은 두 곳이고 등록 이름도 둘입니다(설계안 3-7).

| 보내는 곳 | 등록 이름(`sub`) | 보낼 곳 |
|---|---|---|
| fleet PC | `fleet` | 관제 PC의 LAN 주소와 받는 서비스 포트 |
| 관제 PC의 브리지 · central 파일 | `control` | `127.0.0.1`. 같은 PC라도 토큰 없이 받지 않습니다 |

로봇에는 키를 두지 않습니다. 12-12에는 `127.0.0.1`에만 묶고, LAN에 열 때(fleet PC를 붙일 때) 방화벽을 겁니다(K-8, `pc/log_ingest/README.md` 1-5).

**요청 · 응답** (있음, 코드):

| 항목 | 내용 |
|---|---|
| 경로 · 포트 | `POST /v1/comm_log`, 기본 포트 **8090**. 건강 확인 `GET /v1/health` → `{"ok": true, "db": true\|false}`(토큰 없음) |
| 머리 | `Authorization: Bearer <토큰>`, `Content-Type: application/x-ndjson` |
| 본문 | 파일에 있던 jsonl 줄을 바이트 그대로 이어 붙인 것(줄마다 `\n`). 토큰의 `bh` = 본문 전체의 SHA-256. 머리 줄(`kind = header`)은 보내지 않습니다 |
| 200 | `{"inserted": n, "duplicate": m, "rejected": [{"line": i, "reason": "..."}]}`. `line`은 본문 안 줄 번호(1부터). `inserted + duplicate + 거절 수` = 본문 줄 수. DB 커밋 뒤에만 돌려줍니다. 틀린 줄만 거절합니다 |
| 401 | 토큰 문제 `{"error": "token", "reason": ...}`. 시계 때문이면 `reason = clock`과 `server_time` |
| 400 | 본문 문제(빈 본문 · UTF-8 아님 · 끝에 `\n` 없음 · 1,000줄 초과) |
| 413 | 본문 1 MiB 초과 |
| 503 | DB에 닿지 못함. 보내는 도구가 위치를 그대로 두고 다시 보냅니다 |

오류 사유 · 줄 거절 사유 표는 `pc/log_ingest/README.md` 3-1에 있습니다.

### 3-2. 보내는 PC 준비

대상은 fleet PC와 관제 PC입니다. fleet PC는 **12-12 시험 뒤, 12-27 전에** 합니다(F-24). 키를 만들고 지문을 맞추는 가장 쉬운 방법은 `pc/log_ingest/README.md` 2장입니다(`python3 -m log_ingest.keys`). 아래 openssl 명령으로 만들어도 같은 PEM · 같은 지문(공개키 DER의 SHA-256 앞 16자)입니다. 폴더 이름만 다릅니다.

1. 패키지를 설치합니다. 둘 다 설치합니다. `python3-jwt`는 `python3-cryptography`를 권장(Recommends)으로만 걸어 두어, 따로 설치하지 않으면 EdDSA가 안 될 수 있습니다. 보내는 도구는 ROS 노드가 아니라서 venv 제약이 없습니다.

   ```bash
   sudo apt install python3-jwt python3-cryptography
   ```

   Ubuntu 24.04 apt의 `python3-jwt` 2.7 · `python3-cryptography` 41로 EdDSA 서명 · 확인이 됩니다(설계안 3-7, 부록 B).

2. 키 폴더를 만들고 Ed25519 키 쌍을 만듭니다. 보내는 도구를 돌리는 계정의 홈 아래, 저장소 밖입니다. 보내는 PC 한 대에 키 하나입니다. 개인키에는 암호를 걸지 않습니다(무인 실행). 괄호 `( … )` 안에서만 `umask 077`이 걸리므로 지금 셸의 설정은 바뀌지 않습니다. 이미 `private.pem`이 있으면 멈춥니다. 다시 만들면 키가 바뀌어, 등록한 공개키와 맞지 않게 됩니다.

   ```bash
   ( umask 077
     d=~/.config/comm-sender                     # 폴더 이름은 예
     [ -e "$d/private.pem" ] && { echo "이미 키가 있습니다. 다시 만들지 않습니다."; exit 1; }
     mkdir -p "$d" && chmod 700 "$d"
     openssl genpkey -algorithm ED25519 -out "$d/private.pem"
     openssl pkey -in "$d/private.pem" -pubout -out "$d/public.pem" )
   ls -l ~/.config/comm-sender/                  # 두 파일 모두 -rw------- 이어야 합니다
   ```

   이 명령은 PEM 파일을 만듭니다. 보내는 도구는 PEM(PKCS#8 개인키 · SubjectPublicKeyInfo 공개키)만 읽습니다. `ssh-keygen -t ed25519`로 만든 OpenSSH 형식 키는 쓰지 않습니다.

3. **공개키(`public.pem`)만** 주문·운영 관제 담당에게 저장소 밖으로 보냅니다. 공개키는 비밀이 아니므로 팀 메신저 등으로 보내도 됩니다. 어느 PC의 키인지 함께 알립니다. `private.pem`은 그 PC 밖으로 내보내지 않습니다. 등록 이름(`fleet` · `control`)과 서버 주소 · 포트는 주문·운영 관제 담당이 따로 알려 줍니다.

4. 공개키 지문을 말로 맞춰 봅니다. 지문(SHA-256) 앞 16자 이상을 읽어 대조합니다(설계안 3-7). 보내는 쪽은 자기 개인키에서:

   ```bash
   openssl pkey -in ~/.config/comm-sender/private.pem -pubout -outform DER | sha256sum | cut -c1-16
   ```

   주문·운영 관제 담당은 받은 공개키에서:

   ```bash
   openssl pkey -pubin -in <받은 공개키 경로> -outform DER | sha256sum | cut -c1-16
   ```

   두 값이 같아야 합니다. `python3 -m log_ingest.keys fingerprint <공개키>`도 같은 값을 냅니다. 다르면 등록하지 않습니다(5장).

5. 시계를 chrony로 맞춥니다(IR-42, 관제 PC 기준). 시계가 10초 넘게 어긋나면 서버가 토큰을 받지 않습니다(3-4).

   ```bash
   chronyc tracking        # System time 줄(기준 시계와의 차이)을 저장해 둡니다
   ```

### 3-3. 서버 쪽 준비

주문·운영 관제 담당의 몫입니다. 보내는 PC 쪽은 읽기만 해도 됩니다. 설치 절차는 `pc/log_ingest/README.md` 1장입니다.

| 준비 | 상태 | 내용 |
|---|---|---|
| 등록 목록 | 있음(TOML, README 1-2) | 저장소 밖 파일에 이름(`sub`)과 공개키 경로를 한 쌍씩 둡니다. 키 경로는 절대 경로, 이름에는 점을 쓰지 않습니다. 키 PEM만 바꾸면 알아채지 못하므로 목록 파일을 `touch`합니다. 지금은 `fleet` · `control` 두 항목입니다. 관리자 소유 644이고 받는 서비스 계정은 읽기만 합니다(쓰기 권한이 곧 접근 허가). 처음 연결 때 키를 올려 승인하는 기능은 만들지 않습니다 |
| 받는 서비스 | 있음 | 브리지와 다른 프로세스, 전용 OS 계정의 systemd 유닛 예시(`pc/log_ingest/systemd/log-ingest.service`). 주문 경로가 로그 수신 부하 · 재시작의 영향을 받지 않게 합니다 |
| 포트 · 방화벽 | 포트 8090 정함. 방화벽은 fleet PC를 붙일 때(K-8) | 받는 서비스 포트를 fleet PC와 `127.0.0.1`에만 엽니다. 서비스는 Docker 밖(systemd)에서 띄우고 LAN 주소와 `127.0.0.1`에만 묶습니다(`0.0.0.0`을 쓰지 않음). fleet PC는 고정 주소 또는 DHCP 예약. Docker로 띄우면 ufw가 듣지 않으므로 `DOCKER-USER` 체인에서 막습니다. 포트 번호와 주소는 저장소 밖 설정 파일과 따로 전달로 알립니다 |
| 로그 DB 포트 | 정함 | 지금처럼 `127.0.0.1:55433`에만 엽니다. 다른 PC는 DB에 직접 닿지 않습니다 |
| DB 계정 | 있음(`comm_ingest`, pg 서비스 `ifp_log_ingest`) | 받는 서비스 하나만 `comm_log` 표에 INSERT만 가집니다. 기록 노드의 `log_writer`와 따로 둡니다. 보내는 PC에는 DB 계정 · 비밀번호를 주지 않습니다 |
| `sender` 칸 | 정함 | DB `comm_log` 표에만 있는 칸으로, 어느 PC가 보낸 줄인지 적습니다. 받는 서비스가 확인된 토큰의 `sub`로 채웁니다. 줄 안의 값을 쓰지 않습니다 |
| `comm_log` 표 | 있음 | `design/logdb/migrations/002_comm_log.sql`. 같은 DB `ifp_log`에 둡니다 |

받는 서비스가 요청을 처리하는 순서(정함 12-09, 설계안 3-7): 토큰 확인(서명 · 칸 · `jti`) → 본문 읽기(1 MiB 상한) → 본문 해시와 `bh` 비교 → 줄 검사(1,000줄 · 4 KiB, `v = 1` 칸 · 형) → `INSERT … ON CONFLICT DO NOTHING`. 틀린 줄은 그 줄만 거절합니다(구현: `pc/log_ingest/log_ingest/server.py`).

fleet PC를 붙이는 순서(12-12 시험 뒤):
1. fleet PC의 공개키를 받아 지문을 말로 맞추고 등록 목록에 넣습니다(3-2).
2. `listen`에 관제 PC의 LAN 주소를 더하고 fleet PC에만 포트를 엽니다(K-8).
3. fleet PC에서 `--once`로 보냅니다(`since` = 시험 시작 전, **12-27 전**).
4. DB `sender = 'fleet'` 줄 수를 파일 줄 수 − 머리 줄과 맞춰 봅니다.

### 3-4. 토큰 규칙

보내는 도구가 요청마다 새로 서명합니다(다시 보낼 때도). 아래는 설계안 3-7이 정한 것입니다(정함 12-09).

| 칸 | 값 |
|---|---|
| `sub` | 등록 이름(`fleet` · `control`). 서버가 이 값으로 공개키 **하나**를 고릅니다 |
| `iat` | 만든 시각(초) |
| `exp` | `iat` + 60초. 서버는 따로 `exp - iat ≤ 60`을 봅니다 |
| `jti` | 무작위 128비트(예: 16바이트를 16진수로) |
| `bh` | 요청 본문의 SHA-256. 본문을 바꿔치기하거나 다른 본문을 붙이면 맞지 않습니다 |

서버의 확인:
- 서명을 확인하기 전에 토큰의 `sub`만 읽어 등록 목록에서 공개키 하나를 고릅니다. 등록되지 않은 `sub`는 거절하고, 여러 키를 차례로 대 보지 않습니다(다른 `sub` 사칭을 막음).
- `algorithms=["EdDSA"]`로만 확인합니다. `options={"require": ["sub","iat","exp","jti","bh"]}`, `leeway=10`(시계 차이 10초까지 봐줌)입니다. PyJWT 기본값은 `exp`가 없거나 아주 긴 토큰을 통과시키므로 `require`와 `exp - iat` 검사를 따로 둡니다.
- `jti`는 받는 서비스 메모리에 `exp + 10초`(= 토큰을 받을 수 있는 마지막 시각)까지 둡니다. 서비스를 다시 띄운 시각보다 앞선 `iat`의 토큰은 거절합니다(보내는 도구가 새 토큰으로 다시 보냄).
- 시계 때문에 거절되면 서버는 401에 사유(`clock`)와 서버 시각을 돌려주고, 보내는 도구는 WARN 한 줄을 남긴 뒤 다음 주기에 다시 보냅니다. jsonl이 원본이라 잃는 줄은 없습니다.
- 토큰과 `Authorization` 머리는 로그에 남기지 않습니다.

PyJWT로 서명 · 확인하는 예는 부록 A에 있습니다(받는 서비스 · 보내는 도구를 만드는 사람용).

### 3-5. 키 끊기 · 바꾸기

| 상황 | 방법 | 상태 |
|---|---|---|
| 그 PC의 키를 막기 | 서버의 등록 목록에서 그 공개키를 지웁니다. 다음 요청부터 막히고, 이미 만든 토큰도 확인할 키가 없어 거절됩니다 | 정함(12-09) |
| 목록을 고쳤을 때 | 받는 서비스가 요청마다 등록 목록 파일의 수정 시각을 보고, 바뀌었으면 다시 읽습니다. 서비스를 다시 띄우지 않아도 됩니다 | 정함(12-09) |
| 목록 파일이 읽히지 않거나 형식이 틀림 | 모든 요청을 거절합니다. 앞 목록을 계속 쓰지 않습니다 | 정함(12-09) |
| 개인키가 새거나 잃어버림 | 위 방법으로 막은 뒤, 3-2의 2 ~ 4로 새 키를 만들어 등록합니다(2의 옛 키 파일은 먼저 지움) | 막기는 정함, 다시 등록하는 절차는 제안(이 문서) |
| 키를 바꾸기 | 설계안은 키 교체 절차(`kid`로 한 `sub`에 키 둘을 잠시 둠)를 "지금 하지 않는 것"으로 두었습니다. 바꿀 일이 생기면 새 키 쌍을 3-2로 전달 · 대조한 뒤 목록의 키를 바꿀 수 있습니다. 바꾸는 순간 옛 키의 토큰은 거절되어 잠시 보내기가 멈추지만, jsonl이 원본이라 잃는 줄은 없습니다 | 예(이 문서) |
| 보내는 PC를 바꾸거나 없앰 | 그 PC의 공개키를 목록에서 지우고 개인키 파일도 지웁니다 | 제안(이 문서) |

### 3-6. 파일 옮기기 (보내기가 안 될 때의 길)

보내는 도구로 보내는 것이 기본입니다. 12-12 시험에서 관제 PC 기록은 도구가 보냅니다. fleet 기록은 시험 뒤 fleet PC가 **자기 키로 직접** 보냅니다. 파일을 관제 PC로 옮겨 `control`로 보내면 `sender` 칸이 실제 보낸 PC와 달라지므로 그렇게 하지 않습니다. 아래는 보내기가 막혔을 때 jsonl을 손으로 모아 분석하는 길입니다(DB 없이). 키 · 토큰 준비와 상관없습니다.

| 항목 | 내용 |
|---|---|
| 파일 위치 | 각 PC의 `~/iponic_logs/comm/`(또는 바꾼 `comm_log_dir`). 파일 이름 `{host}_{node}_{boot_id}.jsonl` |
| 옮기는 법 | USB 메모리 또는 일반 계정으로 복사 |
| 옮기기 전 | 노드를 끄거나 기록이 끝난 파일만 옮깁니다. 실행 중인 파일은 마지막 줄을 쓰는 중일 수 있습니다. 파일 크기 · 마지막 줄을 봅니다(2-4 ⑦) |
| 원본 | 옮긴 뒤에도 원본을 지우지 않습니다. jsonl이 원본입니다 |
| 1차 분석 | DB 없이 jsonl로 바로 해도 됩니다(설계안 3-8 결과 표) |

**DB에서의 중복 방지(K-1):** 시험은 임시 DB에서 `SET ROLE comm_ingest`로 합니다. 실제 계정으로 직접 로그인해 넣기 · 중복이 되는지는 실제 DB에 002를 적용할 때(설치 절차) 확인합니다. 같은 줄은 `(boot_id, node, seq, ts)` 유일 색인과 `INSERT … ON CONFLICT DO NOTHING`으로 걸러져 `duplicate`로 셉니다(INSERT 권한만으로 됨). 서버로 보낸 뒤에는 분석 전에 jsonl 줄 수 − 머리 줄과 DB 줄 수를 맞춰 보고, 모자라면 `--from-start`로 처음부터 다시 보냅니다.

---

## 4. 주의 사항

함수를 붙일 때의 점검은 1-7 끝 "PR 리뷰 점검표"에, 파일 · 해석 주의는 2-5 끝 "해석할 때 주의"에 있습니다. 이 장은 그 밖의 것만 적습니다.

### 4-1. 비밀

| 주의 | 근거 |
|---|---|
| 개인키는 보내는 PC 밖으로 내보내지 않습니다. 서버에 올리거나 메신저로 보내지 않습니다 | 설계안 3-7 인증 |
| 공개키 · 서버 주소 · 포트를 저장소(문서 포함)에 넣지 않습니다. 등록 목록과 보내는 도구 설정 파일은 저장소 밖에 둡니다 | 설계안 3-7(등록 목록 · 설정 파일은 저장소 밖) |
| 공개키는 비밀이 아니어서 팀 메신저 등으로 보내도 됩니다. 받은 쪽은 지문 앞 16자 이상을 말로 맞춰 봅니다 | 설계안 3-7 인증, 3-2 |
| 토큰과 `Authorization` 머리는 로그에 남기지 않습니다 | 설계안 3-7 인증 |
| 로그 DB 비밀번호는 `design/logdb/secrets/`(git 제외)와 `~/.pgpass`에만 있습니다. 명령 줄 · 환경 변수에 쓰지 않습니다 | 로그 DB 안내 "켜기 · 끄기" |

### 4-2. 운영

| 주의 | 근거 |
|---|---|
| 기록이 멈춰도 운영은 계속합니다. 로그 DB의 값으로 운영 상태를 정하거나 바꾸지 않습니다. 기록 노드가 멈춰도 시험은 이어 갑니다 | IR-55, 설계안 6-3 |
| 로그 DB 포트는 `127.0.0.1:55433`에만 엽니다. 다른 PC에서 DB를 **읽을** 때는 SSH 터널을 씁니다(로그 DB 안내 "다른 PC에서 볼 때", `log_reader`만). 통신 기록을 **보낼** 때는 받는 서비스(HTTP + JWT)를 거칩니다. SSH 터널로 넣는 안(설계안 3-7 처음 안)은 쓰지 않습니다 | 로그 DB 안내, CL-12 |
| 받는 서비스는 브리지와 다른 프로세스로 만듭니다 | 설계안 3-7 |
| jsonl 파일은 라이브러리가 지우지 않습니다. 옮긴 뒤에도 원본을 남기므로 디스크 여유를 봅니다. (DB `comm_log` 표의 보관 기간은 CL-09, 제안) | 코드, 3-6 |

### 4-3. HTTP의 약점 셋

연구실 망 안이라 HTTP로 시작하고, 아래 셋은 받아들이기로 정했습니다(CL-12, 설계안 3-7 "전송").

| 약점 | 대응 |
|---|---|
| 엿보기: 같은 망의 누구나 내용을 볼 수 있습니다 | 통신 기록은 비밀이 아닙니다. 본문 바꿔치기는 토큰의 `bh`가 막습니다 |
| 서버 확인 없음: 가짜 서버가 받으면 그 줄이 DB에 빠집니다 | jsonl이 원본입니다. 분석 전에 파일 줄 수와 DB 줄 수를 맞춰 보고, 모자라면 처음부터 다시 보냅니다. 다시 보낼 때 중복을 거르는 것은 계획입니다(받는 서비스를 만들 때 K-1로 확인, 3-6) |
| 새로 짠 받는 서비스가 망에 열립니다 | 본문 크기 상한, 방화벽(K-8)으로 줄입니다. TLS가 필요해지면 그때 더합니다 |

---

## 5. 문제가 생기면

코드와 설계안에서 확인한 증상만 적었습니다.

| 증상 | 까닭 | 볼 곳 |
|---|---|---|
| 기록 파일이 안 생김, WARN `comm log off` | `comm_log`가 꺼져 있음 | 1-6 |
| 파일이 안 생기거나 중간에 멈춤, WARN `comm log write failed` | 폴더 권한 · 디스크. 한 번 실패하면 그 실행 동안 줄을 버림. 고친 뒤 노드를 다시 띄움 | 1-5 표 |
| 파일에 머리 줄과 `NOT_READY`만 있음 | 서버를 못 봄. 상대 노드가 떴는지, `ROS_DOMAIN_ID` · `ROS_DISCOVERY_SERVER`가 같은지 머리 줄로 대조 | 2-1 |
| 마지막 줄이 없거나 끊김 | `close()` 없이 끝남(대기열의 줄을 잃음) | 1-5 |
| `system_mode`가 계속 `UNKNOWN` | 모드를 받지 못했거나 `mode` 함수가 예외를 냄 | 1-1, 2-4 ⑤ |
| `system_mode`가 `"None"` | `mode` 함수가 `None`을 돌려줌. `or "UNKNOWN"`을 붙임 | 1-1 |
| `LOST` 줄이 생김 | `sent` 뒤 `dropped`를 안 부르는 길이 있음 | 1-3 · 1-5 |
| `NOT_READY`가 여러 줄 | 끊길 때마다 한 줄. 짧은 사이에 여러 줄이면 준비 상태가 오르내리는 것. 켠 직후면 `up_s`로 따로 봄 | 1-4 |
| `attempt`가 계속 커짐 | `ERROR` · `TIMEOUT`이 이어짐. `ref`가 매번 다르면 다시 보냄이 안 보임 | 1-2 |
| WARN `comm log queue full` | 쓰기가 호출을 못 따라감(대기열 10,000) | 1-5 표 |
| WARN `comm log bad line dropped` | JSON으로 못 쓰는 값. 그 줄만 버림 | 1-5 표 |
| `OK`인데 `ms`가 `limit_ms`보다 큼 | 이상 아님 | 2-5 해석 |
| 시험이 실제 기록 폴더에 파일을 남김 | 노드 전체를 띄우는 시험에서 `DEFAULT_DIR`을 안 바꿈 | 1-5 시험 |
| 가짜 노드 시험에서 `AttributeError: _comm` | `NULL_COMM_LOG`를 안 넣음 | 1-5 시험 |
| 2-4 명령이 "No such file" | 폴더에 jsonl이 없음 | 2-4 |
| 로그 DB에 접속이 안 됨 | 로그 DB가 꺼짐 · 접속 주소. 기록 노드는 DB가 끊겨도 멈추지 않고 60초마다 WARN | 로그 DB 안내, 기록 노드 안내 "준비" |

받는 서비스 · 보내는 도구의 증상(자세한 오류 코드 표는 `pc/log_ingest/README.md` 3-1):

| 증상 | 까닭 | 볼 곳 |
|---|---|---|
| 시계 때문에 거절(401 `clock`) | 보내는 PC 시계가 10초 넘게 어긋남. 시계를 맞추면 다음 주기에 다시 보냄 | 3-2의 5, 3-4 |
| 키 지문이 맞지 않음 | 다른 키를 받았음. 등록하지 않고 공개키를 다시 받음. 이미 넣었으면 목록에서 지움 | 3-2의 4 |
| 토큰 거절 · 인증 실패 | `sub`가 목록에 없음, 공개키를 지움, 목록 파일을 못 읽음(모두 거절) | 3-4, 3-5 |
| 파일 줄 수와 DB 줄 수가 다름 | 가짜 서버 등으로 빠짐. `rejected.jsonl`을 보고, 그래도 모자라면 `--from-start`로 처음부터 다시 보냄(중복은 DB가 거름) | 3-6, 4-3, `pc/log_ingest/README.md` 3-3 |

그래도 풀리지 않으면 기록 파일의 머리 줄(`host` · `node` · `boot_id`)과 문제 줄을 함께 주문·운영 관제 담당에게 전합니다.

---

## 6. 근거 문서 · 판 기록

### 6-1. 근거 문서

모두 `dev`에 있습니다(v0.3).

| 문서 | 위치 | 무엇을 볼 때 |
|---|---|---|
| `comm_log.py` | `pc/fleet_core/fleet_core/common/comm_log.py` | 실제 함수 모양 · 동작. 설계안과 다르면 이쪽이 맞음 |
| 라이브러리 시험 | `pc/fleet_core/test/test_comm_log.py` · `test_comm_loss_policy.py` | 동작 시험, 시험용 인자 |
| 실제 붙인 곳 | `pc/service_bridge/service_bridge/ros/{bridge_node,dispatcher,command_sender,run_mode_sender}.py`, `pc/central/central/central_node.py` | 붙이는 모양 |
| 서비스 브리지 안내 "통신 로그" 절 | `pc/service_bridge/README.md` | 파라미터 · 칸 · `result` 요약 |
| fleet 개발 요청 사람용 · AI용 | `reports/스프린트_6회차/개발요청_fleet_시험모드_재시작복구_2026-12-07_사람용.md` · `…_AI용.md` 17판(`dev`. F-23 · F-24는 9판에 제안, 10판에 정함) | RQ-F9(AI용에 `Report*` 자리 표), F-17 · F-23 · F-24 |
| 설계안 | [`reports/스프린트_6회차/통신-로그-기록-설계안.md`](../reports/스프린트_6회차/통신-로그-기록-설계안.md) v0.8 | 칸 · `result`(설계안 3-3 · 3-4), 붙이는 자리(설계안 3-5), 서버 쪽 · HTTP + JWT(설계안 3-7), 해석(설계안 3-8), CL(설계안 5장), K · 확인 목록(설계안 6장) |
| [통신 규칙](설계/통신_규칙.md) | `dev` | IR-31 · IR-40 · IR-41 · IR-42 · IR-55 |
| [로그 DB 안내](../design/logdb/README.md) · [기록 노드 안내](../pc/log_recorder/README.md) | `dev` | 로그 DB 접속 · 비밀번호 · 다른 PC에서 읽기, 기록 노드 실행 |
| 로그 DB 질의 | `tools/logdb/queries/01_topic_counts.sql` ~ `06_disk.sql` (`dev`) | 2-5의 질의 `04` |
| [로그 기록 서비스 기술 조사](설계/로그_기록_서비스_기술_조사.md) · [설계 검토 사항](설계/설계_검토_사항.md) | `dev` | LG-nn · Q-22 |

### 6-2. 판 기록

| 날짜 | 판 | 내용 |
|---|---|---|
| 2026-12-09 | v0.1 | 첫 판(작성자 4명 · 검토자 2명 검토 반영) |
| 2026-12-10 | v0.2 | 로그 서버 있음(`pc/log_ingest`): 요청 경로 · 포트 8090 · 응답 · 오류 코드, `ts` 지난 15일, fleet 보내기 12-27 전, 줄 기준 고르기, 12-12는 관제 PC 기록만 실제로 보냄(3-6 · 0-1 · 0-2 고침) |
| 2026-12-14 | v0.3 | 코드 위치를 `dev`로(#57 `7181a00` · #59 `ab63030`): 머리 "코드가 있는 브랜치", 12-14 상태 줄(T-06 성공, `Report*` 줄 TT-103 7회차), 번호 표 설계안 v0.8, 0-2 위치 칸, 1-7 · 2-4 위치, 6-1 근거 문서 위치 · 판. 동작 설명은 바꾸지 않음 |

---

## 부록 A. 토큰 서명 · 확인 예 (받는 서비스 · 보내는 도구를 만드는 사람용)

설계 칸과 확인 옵션을 보여 주는 예입니다. 실제 코드는 `pc/log_ingest/log_ingest/token.py`입니다. 요청에 싣는 모양은 3-1입니다.

```python
import jwt, time, hashlib, secrets

priv = open("private.pem", "rb").read()
pub  = open("public.pem", "rb").read()
body = b'...'                         # 보낼 본문 그대로의 바이트
iat  = int(time.time())
token = jwt.encode(
    {"sub": "<등록 이름>", "iat": iat, "exp": iat + 60,
     "jti": secrets.token_hex(16), "bh": hashlib.sha256(body).hexdigest()},
    priv, algorithm="EdDSA")

# 서버 쪽 확인(등록 목록에서 sub로 고른 공개키 하나)
claims = jwt.decode(token, pub, algorithms=["EdDSA"],
                    options={"require": ["sub", "iat", "exp", "jti", "bh"]},
                    leeway=10)
assert claims["exp"] - claims["iat"] <= 60
```

PyJWT 2.7.0 · cryptography 41.0.7에서 임시 키로 확인한 동작입니다.

| 시험 | 결과 |
|---|---|
| 위 서명 → 확인 | 통과. 헤더 `{'alg': 'EdDSA', 'typ': 'JWT'}` |
| 확인 때 `algorithms=["HS256"]` | `InvalidAlgorithmError`로 거절 |
| `exp` · `jti` · `bh`가 없는 토큰 | `MissingRequiredClaimError`로 거절 |
| 1시간 전에 만료된 토큰 | `ExpiredSignatureError`로 거절 |

라이브러리 동작만 본 것입니다. `bh` 대조, `jti` 중복 검사, 서비스 시작 시각 검사, 등록 목록 읽기는 받는 서비스(`pc/log_ingest`)가 하고, 그 시험은 `pc/log_ingest/test/test_ingest_token.py` · `test_ingest_registry.py` · `test_ingest_server.py`에 있습니다.

## 부록 B. 작성 때 확인한 것 (2026-12-09)

작성에 쓴 개발 PC 한 대에서 확인했습니다. 관제 PC · fleet PC에서 확인한 것이 아닙니다.

| 확인 | 결과 |
|---|---|
| 라이브러리 시험(1-5 명령, `python3`) | 34개 통과 |
| 2-4 명령 ① ~ ⑦과 파이썬 한 줄 | 표본 두 파일로 실행. ⑦은 `tail -q`로 정상, `-q` 없이는 `jq` parse error. 파일이 없는 폴더에서는 "No such file" |
| 3-2의 키 만들기 명령 | 폴더 700, 두 파일 600. 지금 셸의 umask는 그대로. 두 번째 실행은 멈춤. 지문 두 명령의 값이 같음 |
| apt 패키지 | `python3-jwt` 2.7.0 · `python3-cryptography` 41.0.7 · OpenSSL 3.0.13(시스템 `/usr/bin/python3`) |
| chrony | 그 PC에는 설치돼 있지 않아 `chronyc tracking`을 돌리지 못했습니다(`timedatectl`의 시계 동기는 yes). 그래서 2-5 시험 전에 `chronyc` 확인 항목을 더했습니다 |
| 표본 파일 | 가짜 노드 · future로 만든 것입니다. ⑤의 표본처럼 브리지 줄에 `UNKNOWN`이 섞이는 것은 실제 브리지에서는 나오지 않습니다 |
