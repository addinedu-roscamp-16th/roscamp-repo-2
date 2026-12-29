# 로그 서버(HTTP + JWT) 설계: 받는 서비스 · 보내는 도구 · `comm_log` 표

- 작성: 2026-12-10 · 상태: **사용자 승인 (2026-12-10)** · 빌더 점검 · 8절 검토 의견 반영 · 구현 계획 `docs/superpowers/plans/2026-12-10-log-ingest.md`
- 브랜치: `feat/logdb-dev` (최신 `dev` 합침, `1fc956e`)
- 근거: 설계안 `reports/스프린트_6회차/통신-로그-기록-설계안.md` v0.7 3-3 · 3-7(CL-12 정함 2026-12-09), [안내 문서](../../로그_서버_연결_및_comm_log_사용_안내.md) 2 · 3절, [로그 DB 안내](../../../design/logdb/README.md)
- 이 문서는 설계안 3-7이 정한 것을 그대로 따르고, 3-7이 "만들 때 정함"으로 남긴 것을 정합니다. 3-7과 다르게 정한 것은 "3-7과 다름"으로 표시합니다.

## 1. 왜 · 무엇을

- **왜:** 통신 기록(`comm_log` jsonl)은 노드가 도는 PC마다 파일로 남습니다. 응답 시간(IR-40)을 PC 사이에서 맞춰 보려면 한 곳(로그 DB)에 모아야 합니다. 사용자는 이 기능이 빠진 채 로그 DB · 기록 노드를 `dev`에 넣지 않기로 했습니다(2026-12-10).
- **무엇을:** 넷을 만듭니다.
  1. 받는 서비스 (관제 PC): 토큰을 확인하고 줄을 검사해 로그 DB `comm_log` 표에 넣습니다.
  2. 보내는 도구 (각 PC): `comm_log_dir`의 jsonl에서 새 줄만 읽어 토큰을 붙여 보냅니다.
  3. `comm_log` 표 · 계정 · 스키마 판 (로그 DB).
  4. 등록 목록 (관제 PC, 저장소 밖 파일): 보내는 쪽 이름(`sub`)과 공개키.
- **일정 ((나)안, 사용자 2026-12-10):** 12-11까지 `feat/logdb-dev`에 갖추고 12-11 병합 순서에 `dev`로 넣습니다. 12-12 시험에서는 **관제 PC의 브리지 · central 기록만** 실제로 보냅니다(등록 이름 `control`). fleet PC 키 설치(F-24)와 보내기는 시험 뒤입니다.
- **fleet PC의 12-12 기록 (A안, 사용자 2026-12-10):** 시험 뒤 fleet PC가 키 쌍을 만들어 등록한 뒤, **자기 키(`sub = fleet`)로 직접** 보냅니다(`--once`). 파일을 관제 PC로 옮겨 `control`로 보내지 않습니다(개인키는 그 PC 밖으로 내보내지 않음, `sender`가 실제 보낸 PC와 같아야 함). 받는 범위가 지난 15일이므로 **12-27 전에** 보내야 합니다.

## 2. 목표 · 하지 않는 것 · 실패로 보는 것

| 구분 | 내용 |
|---|---|
| 목표 | 관제 PC에서 jsonl → 보내는 도구 → 받는 서비스 → `comm_log` 표가 끝까지 돌고, 같은 줄을 여러 번 보내도 DB에는 한 번만 들어갑니다. 파일 줄 수(머리 줄 뺌)와 DB 줄 수를 맞춰 볼 수 있습니다 |
| 목표 | 등록된 `sub`의 키로 서명한 토큰만 받습니다. 토큰 규칙은 설계안 3-7 그대로입니다 |
| 하지 않는 것 | TLS, 요청 빈도 제한, `kid` · 키 교체 절차, `aud` · `iss`, `jti` 디스크 저장, 액션 줄(CL-08 제안), 보관 기간(CL-09 제안), 머리 줄 저장, 화면 · Grafana |
| 하지 않는 것 | `comm_log` 라이브러리 · 브리지 · central 코드 수정(`feat/sprint6-order-manage` 몫) |
| 실패로 보는 것 | 받는 서비스 · 보내는 도구가 주문 경로(브리지 · central · fleet)를 막거나 느리게 함. 로그 DB 포트가 `127.0.0.1` 밖으로 열림. 비밀번호 · 개인키 · 실제 주소가 저장소나 명령 줄 · 로그에 남음. 기존 볼륨 `ifp_logdb_data`의 기록이 사라짐 |

## 3. 방법 비교

| 방법 | 내용 | 판단 |
|---|---|---|
| **A. 새 패키지 `pc/log_ingest` (고름)** | 받는 서비스(FastAPI) · 보내는 도구(표준 라이브러리 + PyJWT) · 공용 토큰 · 줄 검사 모듈을 한 패키지에. 표 · 계정은 `design/logdb/` | 설계안 3-7의 "브리지와 다른 프로세스", "보내는 도구는 ROS 노드가 아님"과 맞음 |
| B. 받는 서비스를 `log_recorder`에 넣음 | 기록 노드(ROS)와 웹 서비스가 한 패키지 | ROS 노드와 웹 서비스가 섞이고, 재시작 · 부하가 서로 번짐 |
| C. `comm_log` 라이브러리가 직접 보냄 | 노드 안에서 HTTP | CL-01 A안(파일이 원본, 보내기는 따로)과 어긋남. 라이브러리 코드도 이 브랜치에 없음 |

사용자는 A와 아래 제안 1 ~ 7을 받아들였습니다(2026-12-10 "제안대로").

## 4. 설계

### 4-1. 패키지와 파일

| 위치 | 내용 |
|---|---|
| `pc/log_ingest/` | ament_python 패키지(ROS 의존 없음). colcon으로 다른 패키지와 함께 빌드하고 `python3 -m log_ingest.<모듈>`로 띄웁니다 |
| `log_ingest/token.py` | 토큰 만들기 · 확인(공용). PyJWT · cryptography만 씀 |
| `log_ingest/lines.py` | 줄 검사(칸 · 형 · 길이 · 시각 범위). 받는 쪽만 씀 |
| `log_ingest/registry.py` | 등록 목록 읽기(수정 시각이 바뀌면 다시 읽음) |
| `log_ingest/server.py` | 받는 서비스(FastAPI 앱 + 띄우기) |
| `log_ingest/store.py` | DB 넣기(psycopg) |
| `log_ingest/sender.py` | 보내는 도구 |
| `log_ingest/keys.py` | 키 쌍 만들기 · 지문 출력 도우미(`python3 -m log_ingest.keys`) |
| `pc/log_ingest/README.md` | 설치 · 실행 안내(아래 4-7) |
| `pc/log_ingest/systemd/log-ingest.service` | 받는 서비스 유닛 예시(설치는 손으로) |
| `design/logdb/migrations/002_comm_log.sql` | 표 · 계정 · 권한 · 판 표 |
| `tools/logdb/migrate.sh` | 기존 볼륨에 002를 적용(먼저 `pg_dump`) |

라이브러리: 관제 PC는 `~/venv/iponic`의 FastAPI 0.165 · uvicorn 0.54 · PyJWT 2.7 · psycopg 3.3(모두 설치돼 있음, `pc/requirements.txt`에 PyJWT · cryptography를 더함). 보내는 PC(fleet)는 apt `python3-jwt` · `python3-cryptography`만 씁니다(설계안 3-7 "라이브러리"). 보내는 도구는 FastAPI · psycopg를 import하지 않습니다.

### 4-2. 요청 모양 (제안 1)

- `POST /v1/comm_log`, 머리 `Authorization: Bearer <토큰>`, `Content-Type: application/x-ndjson`.
- 본문: jsonl 줄을 파일에 있던 바이트 그대로 이어 붙인 것(줄마다 `\n`으로 끝남). 토큰의 `bh` = 본문 바이트 전체의 SHA-256(소문자 16진수 64자).
- 한도: 본문 1 MiB(넘으면 413, `Content-Length`가 없어도 읽으면서 셈), 한 요청 1,000줄, 한 줄 4 KiB. 값은 설계안 3-7 그대로입니다.
- 응답 200: `{"inserted": n, "duplicate": m, "rejected": [{"line": i, "reason": "..."}]}`. `line`은 본문 안 줄 번호(1부터). 틀린 줄은 그 줄만 거절하고 나머지는 넣습니다. `inserted + duplicate + len(rejected)` = 본문 줄 수가 늘 성립합니다. 200은 DB 커밋이 끝난 뒤에만 돌려줍니다(검토 3).
- 오류: 401 토큰(`{"error": "token", "reason": "..."}`, 시계 때문이면 `"reason": "clock"`과 `"server_time"`), 413 크기, 400 본문(UTF-8 아님 · 줄 수 초과 · 빈 본문), 503 DB에 닿지 못함. 응답 본문과 서비스 로그에 토큰 · `Authorization` 머리를 남기지 않습니다.
- 처리 순서(설계안 3-7): ① 토큰 확인 ② 본문을 상한까지 읽기 ③ `bh` 대조 ④ 줄 검사 ⑤ 넣기.
- 건강 확인: `GET /v1/health` → `{"ok": true, "db": true|false}`(토큰 없음, 내용 없음).

### 4-3. 토큰 · 등록 목록 (설계안 3-7 그대로, 제안 3)

- 칸: `sub` · `iat` · `exp`(= `iat` + 60) · `jti`(무작위 128비트, 16진수) · `bh`. 모두 필수. `alg` EdDSA.
- 확인: 서명 확인 전에 `sub`만 읽어 등록 목록에서 공개키 하나를 고름. 등록되지 않은 `sub`는 거절(여러 키를 대 보지 않음). `algorithms=["EdDSA"]`, `options={"require": ["sub","iat","exp","jti","bh"]}`, `leeway=10`, 따로 `exp - iat ≤ 60`.
- `jti`: 메모리에 **`exp + leeway`(10초)까지** 둠(토큰을 받을 수 있는 마지막 시각과 같게, 검토 5). 확인과 등록은 잠금 하나 안에서 한 번에 합니다(같은 `jti`가 동시에 와도 하나만 통과). 같은 `jti`는 거절. 서비스 시작 시각보다 앞선 `iat`는 거절.
- 키: Ed25519, PEM(PKCS#8 개인키 · SubjectPublicKeyInfo 공개키). 지문 = 공개키 DER의 SHA-256 16진수 앞 16자(`keys.py`가 출력). openssl로 만든 키도 같습니다.
- 개인키: 보내는 도구를 돌리는 계정의 홈 아래 저장소 밖 폴더(700), 파일 600, 암호 없음. 기본 위치 `~/.config/iponic/log_ingest/sender_key.pem`(설정으로 바꿈).
- 등록 목록: 관제 PC의 저장소 밖 TOML 파일 하나, 관리자 소유 644. 예시는 README에만 자리표시로:

  ```toml
  [senders.control]
  public_key = "/etc/iponic/log_ingest/keys/control.pub.pem"
  [senders.fleet]
  public_key = "/etc/iponic/log_ingest/keys/fleet.pub.pem"
  ```

  요청마다 파일 수정 시각을 보고 바뀌었으면 다시 읽습니다. 못 읽거나 형식이 틀리면 모든 요청을 401로 거절합니다(앞 목록을 계속 쓰지 않음).

### 4-4. 줄 검사 · 넣기

- 받는 줄(설계안 3-3, 코드 `comm_log.py` `_line`과 같은 19칸): `v` · `ts` · `seq` · `host` · `node` · `boot_id` · `up_s` · `system_mode` · `kind` · `side` · `name` · `target` · `ref` · `attempt` · `phase` · `result` · `reason` · `ms` · `limit_ms`.
- 칸이 빠지거나 모르는 칸이 있으면 그 줄을 거절합니다. `sender` · `loaded_at`이 본문에 있어도 거절합니다.
- 형: `v` = 1, `seq` 정수 1 ~ 2⁶³−1(`bigint`), `attempt` 정수 1 ~ 2³¹−1(`int`) 또는 `null`, `ms` 유한한 수 ≥ 0 또는 `null`, `limit_ms` 정수 0 ~ 2³¹−1(`int`), `up_s` 유한한 수 또는 `null`, `bool`은 정수로 받지 않음, 글자 칸 200자까지 · NUL 문자(`\u0000`) 거절(검토 4), `system_mode` ∈ `NORMAL` · `TEST` · `UNKNOWN`, `kind` = `srv`, `side` ∈ `client` · `server`. `NaN` · `Infinity`는 거절(`json.loads`에 `parse_constant`로 막음).
- `ts`: ISO 8601, **시간대 오프셋 필수**(없으면 거절, 검토 4), 받은 시각 기준 **지난 15일 ~ 1일 뒤** 안. **3-7과 다름(사용자 2026-12-10):** 3-7은 ±7일이었으나, 시험 뒤 fleet PC가 키를 설치하고 지난 기록을 보낼 시간을 두려고 지난 쪽을 15일로 넓힘. 먼 날짜가 hypertable 청크를 새로 만드는 것을 막는 목적은 그대로입니다.
- 머리 줄(`kind` = `header`, `seq` = 0)은 보내는 도구가 보내지 않습니다. 받는 쪽은 모르는 모양으로 거절합니다. **(진행자 결정: 머리 줄은 저장하지 않음. 파일 줄 수를 맞출 때 머리 줄 1줄을 뺌)**
- `phase` · `result` 값은 글자 칸으로만 검사합니다(값 목록을 CHECK로 묶지 않음, CL-08 제안 그대로).
- 넣기: 요청 하나 = 트랜잭션 하나. `INSERT ... ON CONFLICT DO NOTHING`(대상 지정 없이)으로 넣고, 줄마다 들어갔는지(`RETURNING` 또는 행 수)로 들어감 · 중복을 셉니다. `sender` = 확인된 토큰의 `sub`, `loaded_at` = DB 기본값.
- `ON CONFLICT`는 유일성 충돌만 막습니다(검토 4). 사전 검사를 지나고도 **값 오류**(SQLSTATE 22xxx · 23xxx 중 유일성 아닌 것)가 나면 그 줄만 SAVEPOINT로 되돌려 거절 목록에 넣고 나머지를 이어 넣습니다. **값 오류가 아닌 DB 오류**(연결 · 권한 42501 · 디스크 53xxx · 시간 초과 57014 등)는 줄 탓이 아니므로 그 요청 전체를 되돌리고 503을 돌려줍니다(보내는 도구가 다시 보냄). 안정성 검토에서 정상 행을 `BAD_ROW`로 버린 문제를 되풀이하지 않습니다.
- DB 연결: pg 서비스 이름 `ifp_log_ingest`(계정 `comm_ingest`). **요청마다 작은 연결 풀(`psycopg_pool`, 최대 4)에서 연결을 빌려** 그 요청의 트랜잭션에만 씁니다(검토 3: uvicorn 워커 하나여도 요청은 겹치고, 같은 연결의 커서는 트랜잭션을 공유함). 커밋이 성공한 뒤에만 200. 풀이 DB에 닿지 못하면 503.

### 4-5. 로그 DB (제안 4)

- `002_comm_log.sql`: 설계안 3-7의 `comm_log` 표(CHECK · hypertable 1일 · 유일 색인 `(boot_id, node, seq, ts)`)와 `log_schema_version(version int primary key, applied_at timestamptz default now())`(1 = `log_db.sql`, 2 = 이 파일). 다시 돌려도 같은 결과(`IF NOT EXISTS`).
- 계정: `comm_ingest` LOGIN. 권한은 DB `CONNECT` · 스키마 `USAGE` · `comm_log` `INSERT`를 명시합니다(`log_db.sql`이 `PUBLIC`의 접속 권한을 뺐으므로, 검토 6). 그 밖의 표에는 권한이 없습니다. `log_reader`에 `comm_log` SELECT. `PUBLIC`에서 권한을 뺌(`log_db.sql`과 같은 방식). `log_writer`와 따로입니다.
- **3-7과 다름(진행자 결정):** 설계안은 `001_base.sql`로 옮기자고 했지만, `log_db.sql`은 그대로 두고(compose가 `10_log_db.sql`로 씀) 002만 더합니다. 새 볼륨은 compose가 `15_comm_log.sql`로 002를 적용하고, `20_passwords.sh`가 `comm_ingest` 비밀번호도 넣습니다. 기존 볼륨은 `tools/logdb/migrate.sh`가 `pg_dump`를 받은 뒤 002와 비밀번호를 적용합니다.
- 비밀번호: `setup_logdb_secrets.sh`에 `comm_ingest`를 더해 `design/logdb/secrets/comm_ingest_password` · `~/.pgpass` · `~/.pg_service.conf [ifp_log_ingest]`를 만듭니다. 비밀번호를 명령 인자 · 환경 변수에 싣지 않습니다(stdin 또는 파일).
- 시험: 빈 DB에 `log_db.sql` + 002를 적용한 결과와 기존 모양에 002를 적용한 결과가 같음. **`comm_ingest`로 직접 로그인해** 넣기와 `ON CONFLICT DO NOTHING`(중복 응답)이 됨(K-1). `comm_ingest`가 `topic_log` · `recorder_log`에 쓰지 못함. 기존 볼륨에 적용해도 `topic_log` · `recorder_log` 행 수가 그대로.

### 4-6. 보내는 도구 (제안 5)

- 설정: 저장소 밖 TOML(`~/.config/iponic/log_ingest/sender.toml`): `server_url`, `sub`, `private_key`, `comm_log_dir`(기본 `~/iponic_logs/comm`), `state_file`(기본 `~/.local/state/iponic/log_ingest_sender.json`), `interval_s`(기본 5), `pause_after_failures`(기본 5), `pause_s`(기본 300), `since`(ISO 8601, 선택).
- **처음 켤 때 (사용자 2026-12-10, 검토 1 반영):** 폴더에 이미 있던 줄은 보내지 않습니다. 고르는 기준은 파일 수정 시각이 아니라 **줄**입니다(이미 있던 파일에 새 줄이 붙으면 수정 시각이 바뀌어 옛 줄까지 골라지는 문제가 재현됨).
  - `since`를 적지 않으면: 처음 켤 때 폴더의 모든 파일을 "현재 끝까지 보냄"으로 상태 파일에 적습니다. 그 뒤에 붙는 줄과 새 파일만 보냅니다.
  - `since`를 적으면(시험 뒤 fleet PC처럼 지난 기록을 보낼 때): 줄의 `ts`가 `since` 이상인 줄만 보냅니다. `until`(선택)도 같은 방식입니다. 범위 밖 줄은 보내지 않고 위치만 넘깁니다.
  - 실시간 시험(12-12)은 **시험용 `comm_log_dir`와 시험용 상태 파일**을 씁니다. README에 적습니다(설계안 6-2).
- 한 주기: 폴더의 `*.jsonl`을 이름 순으로 보고, 파일마다 상태 파일의 바이트 위치부터 읽습니다. 끝에 `\n`이 없는 마지막 줄은 쓰는 중으로 보고 다음 주기로 미룹니다. 파일이 5분 동안 바뀌지 않았으면(노드가 죽어 줄이 끊긴 경우) 그 줄은 **보내지 않고** `rejected.jsonl`에 `incomplete_line`으로 남긴 뒤 위치를 넘깁니다(검토 2: 받는 쪽 규격은 모든 줄이 `\n`으로 끝남). 보내는 묶음에는 완성된 줄만 넣습니다. 머리 줄은 건너뛰고 위치만 넘깁니다. 1,000줄 또는 1 MiB까지 묶어 요청마다 새 토큰으로 보냅니다.
- 결과 처리: 200이고 `inserted + duplicate + 거절 수`가 보낸 줄 수와 같을 때만 그 묶음을 처리한 것으로 봅니다(다르면 위치를 넘기지 않고 ERROR). 거절된 줄은 다시 보내지 않고, WARN 한 줄과 함께 상태 폴더의 `rejected.jsonl`에 `{"file", "offset", "reason", "line"}`으로 남깁니다. **거절 내역을 파일에 쓰고 flush · fsync한 뒤에** 위치를 넘깁니다(쓰기에 실패하면 위치를 넘기지 않음, 검토 2). 401 `clock`은 WARN 뒤 다음 주기. 연결 실패 · 503은 위치를 그대로 두고 다음 주기(간격을 60초까지 늘림, 연속 5번째부터는 아래 규칙). 401 `clock`도 실패로 셉니다. 413이면 묶음을 반으로 줄여 다시.
- **계속된 시도 막기 (사용자 2026-12-10):** 보내기에 **연속 5번** 실패하면(연결 실패 · 시간 초과 · 401 · 400 · 5xx · 모양 틀린 200, 413으로 묶음을 줄이는 것은 빼고) 그 뒤로는 **5분마다 한 번만** 시도합니다. 들어갈 때 WARN 한 줄(마지막 실패 사유 포함), 쉬는 동안 같은 실패는 다시 적지 않고, 한 번이라도 성공하면 INFO 한 줄과 함께 실패 수를 0으로 되돌리고 `interval_s`로 돌아갑니다. 횟수 · 시간은 `pause_after_failures` · `pause_s`로 바꿀 수 있습니다. `--once`는 한 번 실패하면 바로 0이 아닌 코드로 끝나므로 해당하지 않습니다.
- 상태 파일: 파일 이름마다 `{"dev", "ino", "head", "offset"}`(`head` = 첫 줄 바이트의 SHA-256). 임시 파일에 쓰고 이름 바꾸기. **같은 이름이라도** `dev` · `ino` · `head` 중 하나가 다르거나 크기가 `offset`보다 작으면 다른 파일로 보고 처음부터 읽습니다(크기가 같거나 커도 바뀐 파일을 알아봄, 검토 1). 중복은 DB가 막습니다.
- 실행: `python3 -m log_ingest.sender --config <파일>`(계속), `--once`(골라진 파일의 **모든 묶음을 끝까지** 보내고 끝. 보내지 못한 묶음이 남으면 0이 아닌 종료 코드, 검토 2), `--from-start`(상태를 무시하고 처음부터, 줄 수가 안 맞을 때. `since`가 있으면 그 범위 안에서).
- HTTP는 표준 라이브러리 `urllib.request`, 시간 한도 10초. 로그에 토큰을 남기지 않습니다.

### 4-7. 띄우기 · 망 (제안 2 · 6)

- 받는 서비스 설정: 저장소 밖 TOML(`/etc/iponic/log_ingest/server.toml` 또는 `--config`): `listen`(주소 목록), `port`(기본 **8090**), `registry`, `pg_service`(기본 `ifp_log_ingest`).
- uvicorn workers 1. 주소 여럿에 묶을 때는 소켓을 직접 만들어 `uvicorn.Server.run(sockets=[...])`로 넘깁니다(`0.0.0.0` 쓰지 않음).
- **12-12 (진행자 결정):** `listen = ["127.0.0.1"]`만. 관제 PC 안에서만 보내므로 LAN에 열지 않습니다. LAN 주소 · 방화벽(K-8)은 fleet PC를 붙일 때(시험 뒤) 엽니다. README에 ufw 규칙 예를 자리표시로 적습니다.
- systemd 유닛 예시: **전용 OS 계정**(`User=` 자리표시)으로 띄우고, 그 계정에는 `comm_ingest` 자격증명(`~/.pgpass` · `~/.pg_service.conf [ifp_log_ingest]`)만 둡니다. `ExecStart`는 **절대 경로**(`/home/<계정>/venv/iponic/bin/python -m log_ingest.server --config /etc/iponic/log_ingest/server.toml`, `~`는 systemd가 펼치지 않음, 검토 6), `Restart=on-failure`. README 설치 절차에 `systemd-analyze verify`를 넣습니다. 12-12에는 터미널에서 띄워도 됩니다(그때는 관리자 계정의 자격증명이 같은 계정에 있다는 점을 README에 적음).
- 보내는 도구는 관제 PC에서 등록 이름 `control`로 `http://127.0.0.1:8090`에 보냅니다. `127.0.0.1`이라도 토큰 없이 받지 않습니다.

### 4-8. 시험 (제안 7)

| 종류 | 내용 |
|---|---|
| 단위 | 토큰: 정상 · 서명 틀림 · 다른 `sub` 키 · 칸 빠짐 · `exp - iat > 60` · 시계 차이 10초 안/밖 · 같은 `jti` 두 번 · **같은 `jti` 동시 두 요청 · `exp`와 `exp + leeway` 사이 재사용** · 시작 전 `iat` · `bh` 불일치 |
| 단위 | 줄 검사: 19칸 정상 · 칸 빠짐 · 모르는 칸 · `sender` 칸 · `NaN` · 긴 글자 · `ts` 범위(14일 전 받음 · 16일 전 거절 · 2일 뒤 거절) · 시간대 없는 `ts` · 범위 밖 정수(`seq` 2⁶³, `attempt` · `limit_ms` 2³¹) · NUL 문자 · `bool` · 머리 줄 |
| 단위 | 등록 목록: 다시 읽기 · 못 읽으면 모두 거절 · 키 지움 |
| 단위 | 보내는 도구: 상태 파일 · 끝나지 않은 줄(5분 전엔 미룸, 뒤엔 `rejected.jsonl`) · 정상 묶음과 끝나지 않은 줄이 한 파일에 · 머리 줄 건너뛰기 · 묶음 한도 · 413 반으로 · 실패 뒤 위치 그대로 · 응답 건수 합이 다르면 위치 그대로 · 거절 내역 쓰기 실패면 위치 그대로 · **처음 켤 때 있던 파일에 줄이 붙음(새 줄만 보냄)** · **같은 이름 파일 교체(크기 같거나 큼)** · `since` · `until` 줄 고르기 · `--once` 여러 묶음 · `--once` 실패 종료 코드 |
| 서비스 | FastAPI 시험 클라이언트(httpx)로 4-2의 응답 · 오류 코드 전부, 본문 상한(`Content-Length` 없음 포함). DB는 가짜 저장소 |
| DB | 4-5의 시험(`IFP_LOGDB_ADMIN_DSN`이 있을 때만, 기존 `design/logdb/tests` 방식). 실제 DB에서: 한 요청에 정상 줄과 값 오류 줄이 섞임(정상 줄만 저장) · 권한 오류는 503이고 아무것도 저장 안 됨 · **두 요청이 겹칠 때 한쪽만 실패해도 다른 쪽 저장 유지** · **커밋 뒤 응답만 잃음 → 다시 보내면 모두 `duplicate`** |
| 끝까지 | 관제 PC: 받는 서비스(127.0.0.1) + 보내는 도구(`control`) + 표본 jsonl(코드 `_line` 모양) → DB 줄 수 = 파일 줄 수 − 머리 줄, 같은 파일을 `--from-start`로 다시 보내도 줄 수 그대로 |
| 시험 전 (12-11) | `feat/sprint6-order-manage`와 함께 빌드한 통합 실행에서 브리지 · central의 실제 jsonl이 들어가는지 |

## 5. 정해진 것 (다시 열지 않음)

- CL-12(2026-12-09): HTTP + JWT, 토큰 칸 · 확인 규칙, 리프레시 토큰 없음, 등록 목록은 미리 등록, 받는 서비스는 브리지와 다른 프로세스, DB 계정은 그 서비스만, 로그 DB 포트는 `127.0.0.1:55433`만.
- CL-06: 칸 표 `v = 1`. 12-08: 공개키 · 주소 · 비밀번호는 저장소에 넣지 않음.
- 2026-12-10 사용자: (나)안(12-11까지, 12-12에는 관제 PC 기록만 보냄), 위 제안 1 ~ 7, fleet 12-12 기록은 A안(fleet PC가 자기 키로 시험 뒤 보냄, 받는 범위 지난 15일), 처음 켤 때는 기준 시각 뒤 파일만. 보내기 연속 5번 실패면 5분마다 한 번만 시도(4-6).

## 6. 함께 고칠 문서 (구현과 같은 브랜치)

- 안내 문서 `docs/로그_서버_연결_및_comm_log_사용_안내.md`: 0 · 0-1 · 3절의 "아직 안 만듦"을 "있음"으로, 4-2의 경로 · 포트 · 응답을 적음.
- `design/logdb/README.md`(002 · 새 계정 · migrate), `pc/log_ingest/README.md`(새), `CLAUDE.md` · `AGENTS.md` 안내판 한 줄, `docs/개발_규칙.md` 실행 줄.
- 고치지 않음(사용자 · 검토 과정 몫): 설계안 `reports/`(CL-01 "12-12까지 jsonl만"이 (나)안으로 바뀜, 3-7 ±7일 → 지난 15일), 로드맵 · fleet 개발 요청(F-24: fleet PC 키 설치를 12-27 전에). 바뀔 줄을 끝 보고에 적습니다.

## 7. 구현자에게 맡기는 것

- 모듈 안 나누기 · 함수 이름, FastAPI 앱 구성, 로그 문구.
- 보내는 도구의 다시 시도 간격 세부(실패 1 ~ 4번째에 5초에서 60초까지 늘리는 방식). 연속 5번 실패 뒤 5분은 4-6에 정함.
- 시험 파일 이름 (`pc/log_recorder`의 `test_convert.py` 이름 겹침처럼 저장소 전체 `pytest`를 깨지 않게 패키지 이름을 붙임).

## 8. 검토 의견 (2026-12-10)

12월 12일 관제 PC 내부 시험 전에 전송 대상, 전송 위치 갱신, 요청별 DB 트랜잭션의 기준을 명확히 할 것을 권합니다. 현행 `CommLog`의 19개 필드는 설계의 수신 항목과 일치합니다.

1. **높음 · 파일 수정 시각과 전송 대상 행을 구분합니다 (§4-6, §4-8).** 시작 전에 있던 JSONL에 새 줄을 추가하면 수정 시각이 기준을 넘어 이전 줄과 새 줄이 함께 선택되는 것을 재현했습니다. 실시간 시험은 전용 로그 디렉터리와 상태 파일을 쓰고, 시험 뒤 fleet의 구간 적재는 행의 `ts`로 전송 범위를 판정하는 것을 권합니다. 파일이 같은 이름으로 교체되면서 크기가 이전과 같거나 더 커지는 경우에도 식별할 수 있어야 합니다. 기존 파일에 추가 기록이 생긴 경우와 같은 이름의 파일이 교체된 경우를 시험에 넣습니다.

2. **높음 · 미완성 줄 처리와 전송 위치 갱신 조건을 맞춥니다 (§4-2, §4-6).** 수신 규격은 모든 줄이 `\n`으로 끝나야 하지만, 송신 설계는 5분 동안 바뀌지 않은 미완성 줄을 그대로 보냅니다. 이 줄은 송신기에서 `rejected.jsonl`에 기록하고 완성된 줄만 묶어 보내는 것을 권합니다. 200 응답에서 삽입·중복·거절 건수 합이 전송한 줄 수와 일치하고 거절 내역 저장까지 완료된 뒤 전송 위치를 갱신합니다. `--once`는 선택된 파일의 여러 묶음을 끝까지 처리하고, 처리하지 못한 묶음이 남으면 종료 상태로 알려야 합니다. 정상 묶음과 미완성 줄이 같은 파일에 있는 경우, 거절 내역 저장이 실패한 경우, `--once`로 여러 묶음을 보내는 경우를 확인합니다.

3. **높음 · 요청마다 DB 트랜잭션의 경계를 보장합니다 (§4-4, §4-8).** Uvicorn 워커가 하나여도 요청은 겹칠 수 있으며, Psycopg의 같은 연결을 쓰는 커서들은 트랜잭션을 공유합니다. 요청별로 소규모 연결 풀에서 연결을 빌리거나, 단일 연결을 쓴다면 트랜잭션 전체를 직렬화합니다. 커밋 성공이 확인된 뒤에만 200을 돌려줍니다. 실제 DB에서 두 요청 중 한쪽만 실패하는 경우와 커밋 직후 HTTP 응답만 유실된 경우를 시험하고, 다른 요청의 저장과 재전송 중복 방지가 유지되는지 확인합니다. [Psycopg 동시성 문서](https://www.psycopg.org/psycopg3/docs/advanced/async.html)

4. **높음 · DB 자료형에 맞춰 행을 사전 검사합니다 (§4-2, §4-4, §4-8).** `seq`는 양수 조건만으로 DB의 `bigint` 범위를 보장하지 못합니다. `seq`와 `attempt`·`limit_ms`의 자료형별 정수 범위, 문자열의 NUL 문자, `ts`의 시간대 오프셋을 삽입 전에 확인합니다. `ON CONFLICT DO NOTHING`은 고유성 등 충돌을 처리하는 동작이므로, 다른 DB 오류까지 행 단위로 건너뛰지는 않습니다. 정상 줄과 범위 밖 정수·NUL 문자·시간대 없는 시각을 가진 줄을 한 요청에 섞어 정상 줄만 저장되는지 확인합니다. [PostgreSQL 16 INSERT](https://www.postgresql.org/docs/16/sql-insert.html)

5. **보통 · JWT 수락 시간과 `jti` 보관 시간을 일치시킵니다 (§4-3, §4-8).** `leeway=10`이면 `exp` 이후에도 토큰을 수락할 수 있는 구간이 남습니다. `jti` 확인과 등록을 원자적으로 처리하고, 토큰을 수락할 수 있는 시각인 `exp + leeway`까지 유지하도록 정합니다. 만료 경계와 같은 `jti`가 동시에 들어오는 경우를 시험합니다. [PyJWT 2.7 만료 판정](https://github.com/jpadilla/pyjwt/blob/2.7.0/jwt/api_jwt.py)

6. **보통 · 전용 계정으로 실제 기동과 삽입 권한을 확인합니다 (§4-5, §4-7).** 예시의 `ExecStart=~/...`는 로컬 `systemd-analyze verify`에서 기동 불가로 판정됐습니다. 실행 파일의 절대 경로를 적고, 받는 서비스의 전용 OS 계정에는 쓰기용 DB 자격증명만 제공합니다. 기존 DB는 `PUBLIC`의 접속 권한을 회수하므로 `comm_ingest`에 DB `CONNECT`, 스키마 `USAGE`, `comm_log` `INSERT`를 명시합니다. 해당 역할로 직접 로그인해 삽입과 중복 응답을 확인하고 기존 로그 표에 쓸 수 없는지도 검사합니다. [기존 DB 권한](../../../design/logdb/log_db.sql) · [systemd 서비스 문서](https://www.freedesktop.org/software/systemd/man/latest/systemd.service.html)

**검증 결과** · 합성 파일에서 수정 시각에 따른 과거 줄 선택과 미완성 줄의 줄바꿈 조건을 재현했습니다. 임시 systemd 유닛에서 실행 경로 오류를 확인했습니다. 신규 `log_ingest` 구현과 실제 TimescaleDB 적재는 이후 검증 범위입니다.

**반영 (2026-12-10, 진행자):** 1 → 4-6(줄 기준 고르기 · `since`/`until`은 줄 `ts` · 처음 켤 때 현재 끝 · `dev`/`ino`/`head`로 파일 알아보기, 12-12는 시험용 폴더 · 상태 파일). 2 → 4-6(끝나지 않은 줄은 보내지 않고 기록 · 건수 합 · fsync 뒤 위치 · `--once` 끝까지 · 종료 코드). 3 → 4-4(요청마다 풀에서 연결 · 커밋 뒤 200). 4 → 4-4(정수 범위 · NUL · 시간대 · 값 오류만 줄 단위 되돌림, 그 밖의 DB 오류는 503). 5 → 4-3(`exp + leeway`까지 · 잠금 안에서 확인과 등록). 6 → 4-5 · 4-7(권한 명시 · 직접 로그인 시험 · 전용 계정 · 절대 경로 · `systemd-analyze verify`). 모두 4-8 시험에 더함.
