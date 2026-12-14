# log_ingest: 로그 서버 (받는 서비스 · 보내는 도구)

각 PC의 통신 기록 jsonl(`comm_log`)을 관제 PC의 로그 DB `comm_log` 표에 모읍니다. HTTP + JWT(CL-12)로 보냅니다. ROS 노드가 아니고, 주문 경로(브리지 · central · fleet)와 다른 프로세스로 돕니다.

설계: `docs/superpowers/specs/2026-12-10-log-ingest-design.md`. 사용법 전체(기록 파일 읽기 · 문제 해결): `docs/로그_서버_연결_및_comm_log_사용_안내.md`.

| 이름 | 어디서 | 하는 일 |
|---|---|---|
| 받는 서비스 `python -m log_ingest.server` | 관제 PC | 토큰을 확인하고 줄을 검사해 `comm_log` 표에 넣습니다 |
| 보내는 도구 `python -m log_ingest.sender` | 각 PC(관제 PC · fleet PC) | `comm_log_dir`의 jsonl에서 새 줄만 읽어 토큰을 붙여 보냅니다 |
| 키 도우미 `python -m log_ingest.keys` | 보내는 PC | 키 쌍 만들기 · 공개키 지문 출력 |

보내는 도구는 `fastapi` · `psycopg` · `uvicorn`을 쓰지 않습니다. fleet PC에는 apt 패키지 `python3-jwt` · `python3-cryptography`만 있으면 됩니다.

## 한눈에 (12월 일정)

| 날짜 | 할 일 | 누가 |
|---|---|---|
| 12-12 시험 | 관제 PC 안에서만: 받는 서비스(`127.0.0.1`) + 보내는 도구(등록 이름 `control`). LAN은 열지 않습니다 | 주문·운영 관제 담당 |
| 12-12 시험 뒤 | fleet PC가 키 쌍을 만들어 공개키를 전달하고, 관제 담당이 등록 · LAN 열기 | fleet 담당 · 관제 담당 |
| **12-27 전** | fleet PC가 자기 키(`fleet`)로 시험 때 기록을 `--once`로 보냅니다. 받는 범위가 지난 15일이라 12-27이 지나면 12-12 줄이 거절됩니다 | fleet 담당 |

12-14 상태: 이 패키지는 2026-12-10 PR #59(`ab63030`)로 `dev`에 들어갔습니다. 12-14 보충 시험(T-06)에서 관제 PC 안의 받는 서비스(포트 8090)와 보내는 도구(`control`)로 브리지 통신 기록 4줄이 들어갔습니다. fleet 관제에는 아직 통신 기록 줄이 없어(`Report*` 줄, 7회차 TT-103) 위 "12-12 시험 뒤" · "12-27 전" 줄의 fleet 몫은 보낼 기록이 없습니다.

## 1. 관제 PC: 받는 서비스 설치

### 1-1. 준비

```bash
# 저장소 폴더에서. venv는 ~/venv/iponic(FastAPI · uvicorn · PyJWT · cryptography · psycopg)
~/venv/iponic/bin/pip install -r pc/requirements.txt
source /opt/ros/jazzy/setup.bash
colcon build --symlink-install --packages-select log_ingest
source install/setup.bash
```

로그 DB는 비밀번호 · 표 · 계정을 먼저 갖춰야 합니다(`design/logdb/README.md`).

```bash
bash tools/db/setup_logdb_secrets.sh                    # 1) comm_ingest 비밀번호 · ~/.pgpass · ~/.pg_service.conf [ifp_log_ingest]
docker compose -f design/logdb/compose.yaml up -d        # 2) 로그 DB가 떠 있어야 함. 1에서 비밀번호 파일이 늘었으면 여기서 컨테이너만 다시 만듦(볼륨은 그대로)
bash tools/logdb/migrate.sh                              # 3) 이미 돌고 있는 볼륨에 002 적용(먼저 pg_dump 백업, 행 수 대조)
docker compose -f design/logdb/compose.yaml up -d        # 4) 새 비밀번호 파일이 컨테이너에 보이도록 한 번 더(볼륨은 그대로)
```

- `migrate.sh`는 컨테이너 안에서 `psql` · `pg_dump`를 돌리므로 **컨테이너가 먼저 떠 있어야** 합니다. 새 볼륨이면 2)에서 compose가 002를 알아서 적용하므로 3)은 필요 없습니다.
- 기존 볼륨에는 `migrate.sh`를 씁니다. 백업은 `~/iponic_backups/logdb/`에 남습니다.
- compose는 명령을 돌린 체크아웃(저장소 폴더)의 `design/logdb/secrets/` · SQL 파일을 컨테이너에 묶습니다. 1) · 2) · 4)는 **같은 체크아웃에서** 돌리고, 지울 수 있는 작업용 폴더(worktree)가 아닌 늘 남는 체크아웃을 씁니다. 다른 체크아웃에서 띄운 컨테이너가 떠 있으면 1)은 비밀번호를 `~/.pgpass` 줄에서 가져와 파일을 만들고, 2)에서 컨테이너가 이 체크아웃 기준으로 다시 만들어집니다(볼륨은 그대로).
- `docker compose ... down -v`는 쓰지 않습니다(로그를 모두 지움).

### 1-2. 설정 파일 (저장소 밖)

`/etc/iponic/log_ingest/server.toml` (또는 `--config <파일>`). 관리자 소유 644.

```toml
listen = ["127.0.0.1"]                          # IP 글자 목록. 12-12에는 이것만
port = 8090                                     # 기본 8090
registry = "/etc/iponic/log_ingest/registry.toml"
pg_service = "ifp_log_ingest"                   # 기본값
```

- `listen`은 IP 글자만 받습니다. 호스트 이름은 안 됩니다. `0.0.0.0` · `::` 같은 모든 주소(줄여 쓴 `0`도)는 거절하고 서비스가 뜨지 않습니다.
- 등록 목록 `registry.toml` (관리자 소유 644). 자리표시를 실제 값으로 바꿉니다.

```toml
[senders.control]
public_key = "/etc/iponic/log_ingest/keys/control.pub.pem"
[senders.fleet]
public_key = "/etc/iponic/log_ingest/keys/fleet.pub.pem"
```

  - `public_key`는 **절대 경로**로 씁니다. 상대 경로는 등록 목록 파일이 있는 폴더 기준입니다.
  - 보내는 쪽 이름(`sub`)에는 점(`.`)을 쓰지 않습니다(`control` · `fleet`처럼).
  - 요청마다 **등록 목록 파일의 수정 시각**을 보고, 바뀌었으면 다시 읽습니다. 키 PEM 파일만 바꿔 넣으면 알아채지 못합니다. 키를 바꿔 넣은 뒤에는 등록 목록을 `touch`하거나 한 줄 고쳐 저장합니다.
  - 목록을 읽지 못하면(없음 · 형식 틀림 · 키 파일 이상) **모든 요청이 401**입니다. 앞 목록을 계속 쓰지 않습니다.
  - 키를 막으려면 목록에서 그 항목을 지웁니다. 서비스를 다시 띄우지 않아도 됩니다.

### 1-3. 실행

12-12(터미널):

```bash
source /opt/ros/jazzy/setup.bash && source install/setup.bash
~/venv/iponic/bin/python -m log_ingest.server --config /etc/iponic/log_ingest/server.toml
```

터미널로 띄우면 **지금 로그인한 계정**의 `~/.pgpass` · `~/.pg_service.conf`를 씁니다. 그 계정에는 `comm_ingest`뿐 아니라 관리자 자격증명도 있다는 점을 알고 쓰세요. 12-12 뒤에는 전용 계정으로 systemd에 올립니다(1-4).

확인:

```bash
curl -s http://127.0.0.1:8090/v1/health      # {"ok":true,"db":true}  (db가 false면 DB에 못 닿음)
```

### 1-4. 전용 계정 · systemd

전용 OS 계정(`<전용 계정>`)을 만들고, 그 계정의 홈에 `comm_ingest` 자격증명(`~/.pgpass` · `~/.pg_service.conf [ifp_log_ingest]`)**만** 둡니다. 관리자 자격증명은 두지 않습니다. 패키지와 venv도 그 계정이 읽을 수 있는 곳에 있어야 합니다.

```bash
sudo cp pc/log_ingest/systemd/log-ingest.service /etc/systemd/system/log-ingest.service
sudoedit /etc/systemd/system/log-ingest.service     # <전용 계정> · <작업 공간> 자리표시를 실제 값으로
systemd-analyze verify /etc/systemd/system/log-ingest.service    # 아무 말이 없어야 함
sudo systemctl daemon-reload
sudo systemctl enable --now log-ingest
journalctl -u log-ingest -f
```

- `ExecStart`는 **절대 경로**입니다(systemd는 `~`를 펼치지 않습니다).
- 서비스 로그에는 토큰 · `Authorization` 머리가 남지 않습니다. 요청마다 한 줄(`sub` · 줄 수 · 넣음 · 중복 · 거절 · 상태)만 남습니다.

### 1-5. 방화벽 (fleet PC를 붙일 때, K-8)

12-12에는 `listen = ["127.0.0.1"]`이라 LAN에서 닿지 않습니다. fleet PC를 붙일 때만 아래처럼 합니다.

1. `listen`에 관제 PC의 LAN 주소를 더합니다: `listen = ["127.0.0.1", "<관제 PC LAN 주소>"]`. `listen` · `port`를 바꾸면 **받는 서비스를 다시 띄워야** 적용됩니다(등록 목록과 달리 자동으로 다시 읽지 않음).
2. 포트를 fleet PC에만 엽니다(ufw 예):

   ```bash
   sudo ufw allow from <fleet PC 주소> to any port 8090 proto tcp
   sudo ufw status numbered
   ```

3. 로그 DB 포트(`127.0.0.1:55433`)는 열지 않습니다. 다른 PC는 DB에 직접 닿지 않습니다.

서비스를 Docker 안에서 띄우면 ufw가 듣지 않습니다. systemd(Docker 밖)로 띄웁니다.

## 2. 보내는 PC: 키와 설정

관제 PC(`control`)와 fleet PC(`fleet`) 모두 같습니다.

### 2-1. 패키지

```bash
sudo apt install python3-jwt python3-cryptography      # 둘 다. venv 필요 없음
```

저장소가 없는 PC에서는 `pc/log_ingest/` 폴더를 옮겨 와 아래 `PYTHONPATH`로 씁니다.

### 2-2. 키 쌍 만들기 · 지문 · 전달

```bash
PYTHONPATH=pc/log_ingest python3 -m log_ingest.keys new \
  --private ~/.config/iponic/log_ingest/sender_key.pem \
  --public  ~/.config/iponic/log_ingest/sender_key.pub.pem
# 지문(16자)이 출력됩니다. 폴더는 700, 개인키는 600, 암호 없음. 이미 있으면 멈춥니다.
```

1. **공개키(`sender_key.pub.pem`)만** 관제 담당에게 저장소 밖으로 보냅니다(메신저 가능). 개인키는 그 PC 밖으로 내보내지 않습니다.
2. 지문을 말로 대조합니다. 보내는 쪽이 읽고, 관제 담당이 받은 공개키에서 같은 값이 나오는지 봅니다. 다르면 등록하지 않습니다.

   ```bash
   PYTHONPATH=pc/log_ingest python3 -m log_ingest.keys fingerprint <공개키 경로>
   ```

3. 관제 담당이 공개키를 `/etc/iponic/log_ingest/keys/`에 두고 등록 목록에 넣습니다(1-2).
4. 시계는 chrony로 맞춥니다. 서버와 10초 넘게 어긋나면 401 `clock`입니다.

### 2-3. 보내는 설정 (저장소 밖)

`~/.config/iponic/log_ingest/sender.toml`

```toml
server_url = "http://<서버 주소>:8090"          # 관제 PC 안에서는 http://127.0.0.1:8090
sub = "<등록 이름>"                               # control 또는 fleet
private_key = "/home/<계정>/.config/iponic/log_ingest/sender_key.pem"
comm_log_dir = "/home/<계정>/iponic_logs/comm"   # 기본 ~/iponic_logs/comm
state_file = "/home/<계정>/.local/state/iponic/log_ingest_sender.json"   # 기본값
interval_s = 5                                   # 기본 5
pause_after_failures = 5                         # 기본 5
pause_s = 300                                    # 기본 300
# since = "2026-12-12T00:00:00+09:00"            # 선택. 시간대 오프셋 필수
# until = "..."                                  # 선택
```

필수는 `server_url` · `sub`입니다. `private_key`를 안 적으면 `~/.config/iponic/log_ingest/sender_key.pem`을 씁니다. 나머지도 기본값이 있습니다.

## 3. 보내는 도구 실행

```bash
PYTHONPATH=pc/log_ingest python3 -m log_ingest.sender --config ~/.config/iponic/log_ingest/sender.toml          # 계속 돎
PYTHONPATH=pc/log_ingest python3 -m log_ingest.sender --config <설정> --once         # 보낼 줄을 끝까지 보내고 끝
PYTHONPATH=pc/log_ingest python3 -m log_ingest.sender --config <설정> --from-start   # 상태를 무시하고 처음부터
```

| 항목 | 동작 |
|---|---|
| 처음 켤 때 | `since`가 없으면 폴더에 **이미 있던 줄은 보내지 않습니다**. 현재 끝을 상태 파일에 적고, 그 뒤에 붙는 줄과 새 파일만 보냅니다 |
| `since` · `until` | 줄의 `ts`가 범위 안인 줄만 보냅니다(파일 수정 시각이 아니라 줄 기준). 범위 밖 줄은 보내지 않고 위치만 넘깁니다 |
| `--once` | 골라진 파일의 모든 묶음을 끝까지 보냅니다. 미전송 묶음이 남거나 원본 폴더를 읽을 수 없으면 종료 코드 1 |
| `--from-start` | 줄 수가 안 맞을 때. 상태를 무시하고 처음부터 보냅니다(`since`가 있으면 그 범위 안에서). 중복은 DB가 막으므로 몇 번 보내도 줄 수는 그대로입니다 |
| 같은 상태 파일 | 한 번에 하나만 돕니다(잠금). 둘째는 오류로 끝납니다(종료 코드 2) |
| 끝나지 않은 줄 | 끝에 `\n`이 없는 마지막 줄은 쓰는 중으로 보고 다음 주기로 미룹니다. 파일이 5분 안 바뀌면 `rejected.jsonl`에 `incomplete_line`으로 남기고 넘어갑니다 |
| 머리 줄 | 보내지 않습니다(DB에도 저장하지 않음) |
| 묶음 | 1,000줄 또는 1 MiB. 요청마다 새 토큰 |
| 파일이 바뀜 | 같은 이름이라도 파일 정체(`dev` · `ino` · 첫 줄 해시)가 다르거나 줄었으면 다른 파일로 보고 처음부터 읽습니다 |

### 3-1. 응답 · 오류 코드

`POST /v1/comm_log` (`Authorization: Bearer <토큰>`, `Content-Type: application/x-ndjson`, 본문은 jsonl 줄 그대로). `GET /v1/health`는 토큰 없이 `{"ok": true, "db": true|false}`.

200 응답: `{"inserted": n, "duplicate": m, "rejected": [{"line": i, "reason": "..."}]}`. `line`은 본문 안 줄 번호(1부터)이고, `inserted + duplicate + 거절 수` = 본문 줄 수입니다. 200은 DB 커밋이 끝난 뒤에만 옵니다. 틀린 줄만 거절하고 나머지는 넣습니다.

| 코드 | 본문 | 뜻 · 할 일 |
|---|---|---|
| 200 | `inserted` · `duplicate` · `rejected` | 처리됨. 거절된 줄은 다시 보내지 않고 `rejected.jsonl`에 남습니다 |
| 401 | `{"error":"token","reason":"format"}` | `Authorization` 머리 모양이 틀림 |
| 401 | `reason: unknown_sub` | 등록되지 않은 `sub`. 이름 철자 · 등록 확인 |
| 401 | `reason: registry` | 서버가 등록 목록을 못 읽음. 서버 쪽 파일 확인(모든 보내는 쪽이 막힘) |
| 401 | `reason: signature` | 서명이 안 맞음. 등록된 공개키와 개인키가 짝인지 지문으로 확인 |
| 401 | `reason: claims` | 토큰 칸이 빠졌거나 `exp - iat > 60` |
| 401 | `reason: clock` (+ `server_time`) | 시계가 10초 넘게 어긋남. chrony 확인 |
| 401 | `reason: replay` | 같은 `jti` 재사용, 또는 서비스를 띄우기 전에 만든 토큰. 새 토큰으로 다시 보내면 됩니다 |
| 401 | `reason: body_hash` | 본문 SHA-256이 `bh`와 다름 |
| 400 | `{"error":"body","reason":...}` | `empty`(빈 본문) · `utf8` · `no_newline`(끝에 `\n` 없음) · `too_many_lines`(1,000줄 초과) |
| 413 | `{"error":"too_large"}` | 본문 1 MiB 초과. 보내는 도구가 묶음을 반으로 줄입니다 |
| 503 | `{"error":"db"}` | DB에 닿지 못함. 위치를 넘기지 않고 다시 보냅니다 |

줄 거절 사유(`rejected[].reason`):

| 사유 | 뜻 |
|---|---|
| `too_long` | 한 줄 4,096바이트 초과 |
| `json` | JSON이 아니거나 `NaN` · `Infinity` 포함 |
| `fields` | 19칸이 정확히 아님(빠짐 · 모르는 칸 · `sender` 칸) |
| `header` | 머리 줄 |
| `type:<칸>` · `range:<칸>` · `nul:<칸>` | 그 칸의 형 · 범위(글자 200자, 정수 범위) · NUL 문자 |
| `ts_format` · `ts_range` | `ts`가 ISO 8601이 아니거나 시간대 오프셋이 없음 · 받은 시각 기준 **지난 15일 ~ 1일 뒤** 밖 |
| `db:<코드>` | 사전 검사를 지나고도 DB가 그 줄만 거절 |

한도: 본문 1,048,576바이트, 한 요청 1,000줄, 한 줄 4,096바이트(줄바꿈 뺀 길이), 글자 칸 200자.

### 3-2. 다시 시도 규칙

| 연속 실패 | 기다림 |
|---|---|
| 1 ~ 4번째 | 10 · 20 · 40 · 60초 |
| 5번째부터 | **5분(300초)마다 한 번** |
| 한 번 성공 | `interval_s`(5초)로 돌아감 |

- 실패는 연결 실패 · 시간 초과 · 401 · 400 · 5xx · 모양이 틀린 200입니다. 413으로 묶음을 줄이는 것은 세지 않습니다.
- 5번째 실패에서 WARN 한 줄(`연속 5번 실패, 5분 뒤 다시 시도 (마지막 사유: ...)`)이 한 번 나옵니다. 쉬는 동안 같은 실패는 다시 적지 않습니다. 다시 되면 INFO 한 줄(`보내기가 다시 됨 ...`)이 나옵니다.
- **그 WARN 줄이 보이면** 받는 서비스가 떠 있는지(`curl .../v1/health`), 이 도구의 앞쪽 WARN(`서버가 토큰을 거절함 reason=...`)으로 사유를 봅니다. 고친 뒤에도 최대 5분은 기다려야 하므로, 급하면 도구를 껐다 켭니다.
- `pause_after_failures` · `pause_s`로 횟수 · 시간을 바꿉니다. `--once`는 한 번 실패하면 바로 종료 코드 1입니다.
- **12-12에는 받는 서비스를 먼저 띄운 뒤 보내는 도구를 띄웁니다.** 늦게 띄우면 첫 전송이 최대 5분 늦어질 수 있습니다.
- 줄은 jsonl이 원본이라 잃지 않습니다. 위치는 DB가 받은 뒤에만 넘어갑니다.

### 3-3. `rejected.jsonl` 읽는 법

상태 파일과 같은 폴더(`state_file`의 부모 폴더)의 `rejected.jsonl`에 거절된 줄이 한 줄씩 쌓입니다. 거절 내역을 쓴 뒤에만 위치를 넘깁니다.

```json
{"file": "<파일 이름>.jsonl", "offset": 1234, "reason": "ts_range", "line": "<원래 줄>"}
```

| 칸 | 뜻 |
|---|---|
| `file` · `offset` | 어느 파일의 몇 바이트에서 시작한 줄인지(`comm_log_dir` 안의 파일) |
| `reason` | 3-1의 줄 거절 사유, 또는 `incomplete_line`(끝나지 않은 줄) · `too_large`(한 줄이 묶음 한도 초과) |
| `line` | 거절된 줄 원문 |

사유별로 세어 봅니다: `python3 -c "import json,collections as c;print(c.Counter(json.loads(l)['reason'] for l in open('<폴더>/rejected.jsonl')))"`. `ts_range`가 많으면 파일이 15일보다 오래됐거나 시계가 어긋난 것입니다.

## 4. 12-12 시험 절차 (관제 PC)

시험 기록이 옛 기록과 섞이지 않게 **시험용 폴더 · 시험용 상태 파일**을 씁니다.

1. 시험용 설정을 만듭니다(`sender.toml`을 복사해 아래 둘만 바꿉니다). 노드도 같은 폴더에 쓰도록 `comm_log_dir` 파라미터를 맞춥니다.

   ```toml
   comm_log_dir = "/home/<계정>/iponic_logs/comm_1212"
   state_file = "/home/<계정>/.local/state/iponic/log_ingest_1212/sender.json"
   ```

2. 시작 전에 시험용 폴더를 **비우되 지우지는 않습니다**(옛 파일이 없어야 줄 수가 맞습니다). 폴더가 없거나 읽을 수 없으면 보내는 도구는 그 주기를 실패로 세고, 연속 5번이면 5분 쉬기에 들어가 첫 전송이 늦어집니다. 보내는 도구를 띄우기 전에 폴더가 있어야 합니다.

   ```bash
   d=~/iponic_logs/comm_1212
   mkdir -p "$d" && rm -f "$d"/*.jsonl
   ```
3. 받는 서비스를 먼저 띄우고(1-3), 보내는 도구를 띄웁니다. 그다음 노드를 띄웁니다.
4. 시험이 끝나고 노드를 끄면, 보내는 도구가 남은 줄을 보낼 때까지 한 주기(5초 안팎) 기다립니다. 계속 도는 도구가 떠 있는 동안에는 `--once`를 돌릴 수 없습니다(같은 상태 파일 잠금, 종료 코드 2). 남은 줄까지 확실히 보내려면 먼저 계속 도는 도구를 멈추고(Ctrl-C, systemd면 `systemctl stop`) 같은 설정으로 `--once`를 한 번 돌립니다.
5. 줄 수를 맞춰 봅니다. **파일 줄 수 − 머리 줄(파일마다 1줄) = DB 줄 수**입니다.

   ```bash
   d=~/iponic_logs/comm_1212
   files=$(ls $d/*.jsonl | wc -l); lines=$(cat $d/*.jsonl | wc -l)
   echo "파일 $files개, 호출 줄 $((lines - files))"
   docker compose -f design/logdb/compose.yaml exec -T db psql -U postgres -d ifp_log -qAt \
     -c "SELECT count(*) FROM comm_log WHERE sender = 'control'"
   ```

   두 수가 같아야 합니다. DB에 옛 기록이 있으면 `AND ts >= '<시험 시작 시각>'`을 더해 같은 범위로 맞춥니다. 다르면 `rejected.jsonl`을 보고, 그래도 모자라면 `--from-start`로 다시 보냅니다(중복은 DB가 막음).
6. 끝난 뒤 `~/.local/state/iponic/log_ingest_1212/rejected.jsonl`이 비어 있는지 봅니다.

## 5. fleet PC: 시험 뒤 지난 기록 보내기 (12-27 전)

1. 2-1 ~ 2-3을 합니다(`sub = "fleet"`). 관제 담당이 공개키를 등록하고 `listen` · 방화벽을 엽니다(1-5).
2. 설정의 `since`를 **시험을 시작하기 전 시각**으로 적습니다(시간대 오프셋 포함). 시험 줄이 모두 범위 안에 들어와야 합니다. 이 PC에 상태 파일이 이미 있으면 `since`만으로는 옛 줄을 보내지 않으므로, 한 번만 `--from-start`를 함께 씁니다(`since` 범위 안에서 처음부터 보냄).
3. `--once`로 한 번 보냅니다.

   ```bash
   PYTHONPATH=pc/log_ingest python3 -m log_ingest.sender --config ~/.config/iponic/log_ingest/sender.toml --once --from-start
   echo $?       # 0이면 모두 보냄
   ```

4. 관제 담당이 DB에서 `sender = 'fleet'`의 줄 수를 파일 줄 수 − 머리 줄과 맞춰 봅니다(4장 5번).
5. 개인키는 그 PC 밖으로 내보내지 않습니다. fleet 파일을 관제 PC로 옮겨 `control`로 보내지 않습니다(`sender` 칸이 실제 보낸 PC와 달라집니다).

**12-27이 지나면** 12-12 줄(`ts`)이 지난 15일 밖이 되어 `ts_range`로 거절됩니다. 그 전에 보냅니다.

## 6. 시험

```bash
# DB 없는 것
PYTHONPATH=pc/log_ingest ~/venv/iponic/bin/python -m pytest pc/log_ingest/test -q
# DB 시험까지(임시 DB를 만들고 지움. 실제 ifp_log에는 쓰지 않음)
IFP_LOGDB_ADMIN_DSN=service=ifp_log_admin PYTHONPATH=pc/log_ingest \
  ~/venv/iponic/bin/python -m pytest pc/log_ingest/test design/logdb/tests -q
```
