# 로봇 로그 DB (TimescaleDB)

로그 기록 노드가 쓰는 DB입니다. 주문 DB(`design/db`, 포트 55432, 볼륨 `ifp_orderdb_data`)와 따로 돌며, 데이터는 이름 있는 볼륨 `ifp_logdb_data`에 남습니다.
설계는 `docs/설계/로그_기록_서비스_기술_조사.md` 7장(`LG-nn`)을 봅니다.

| 항목 | 값 |
|---|---|
| 이미지 | `timescale/timescaledb:2.32.2-pg16` |
| 접속 | `127.0.0.1:55433` (이 PC만), DB `ifp_log` |
| 계정 | `log_writer`(INSERT만, 기록 노드) · `comm_ingest`(`comm_log`에 INSERT만, 받는 서비스) · `log_reader`(SELECT만) · `postgres`(관리). `log_owner`는 표 주인이며 로그인 못 함 |
| 표 | `topic_log`(hypertable, ts 기준 1일 chunk) · `recorder_log`(보통 표) · `comm_log`(통신 기록, hypertable 1일 chunk, 유일 색인 `(boot_id, node, seq, ts)`) · `log_schema_version`(스키마 판) |
| pg 서비스 이름 | `ifp_log`(기록 노드) · `ifp_log_reader` · `ifp_log_admin` · `ifp_log_ingest`(받는 서비스, `comm_ingest`) |
| 스키마 판 | 1 = `log_db.sql`, 2 = `migrations/002_comm_log.sql`(`comm_log` · `comm_ingest`). `SELECT * FROM log_schema_version`으로 봅니다 |

## 켜기 · 끄기

```bash
bash tools/db/setup_logdb_secrets.sh        # 처음 한 번: 비밀번호 · ~/.pgpass · ~/.pg_service.conf (comm_ingest 포함)
docker compose -f design/logdb/compose.yaml up -d
export IPONIC_LOGDB_DSN=service=ifp_log IFP_LOGDB_ADMIN_DSN=service=ifp_log_admin

docker compose -f design/logdb/compose.yaml down   # 끄기: 기록은 남음
```

`~/.pg_service.conf`의 `[ifp_log]` · `[ifp_log_reader]` · `[ifp_log_admin]` · `[ifp_log_ingest]`로 접속합니다. 비밀번호는 `design/logdb/secrets/*_password`(폴더 700, 파일 644, git 제외)와 `~/.pgpass`에만 있고 소스 · SQL에는 없습니다.

## 이미 돌고 있는 DB에 `comm_log` 더하기 (`migrate.sh`)

새 볼륨은 compose가 `002_comm_log.sql`을 알아서 적용하고 `comm_ingest` 비밀번호도 넣습니다. **기존 볼륨**(`ifp_logdb_data`)에는 아래를 한 번 돌립니다.

```bash
bash tools/db/setup_logdb_secrets.sh     # comm_ingest 비밀번호 파일이 없으면 먼저
bash tools/logdb/migrate.sh
```

순서: `topic_log` · `recorder_log` 행 수 기록 → `pg_dump` 백업(`~/iponic_backups/logdb/`) → 002 적용 → `comm_ingest` 로그인 켜기 → 행 수 대조(적용 뒤가 앞보다 줄었으면 오류. 기록 노드가 쓰는 중이면 늘 수 있음). 002는 다시 돌려도 같은 결과입니다(`IF NOT EXISTS`). 받는 서비스 · 보내는 도구 안내는 `pc/log_ingest/README.md`입니다.

## 경고: 기록을 모두 지우는 명령

`docker compose ... down -v`와 `docker volume rm ifp_logdb_data`는 **쌓인 로그를 모두 지웁니다.** 되돌릴 수 없습니다. 지우고 다시 `up`하면 빈 DB로 처음부터 만들어집니다.

## 비밀번호 바꾸기

초기화 스크립트(`initdb/20_passwords.sh`)는 볼륨이 빌 때만 돌므로, 이미 쓰는 DB는 아래 순서로 바꿉니다. 새 값은 **영숫자 32자**여야 합니다(`setup_logdb_secrets.sh`가 다른 형식을 거부함). 아래는 `log_writer` 기준이며 `log_reader` · `postgres`도 같습니다.

1. 새 값을 만듭니다: `openssl rand -base64 48 | tr -dc 'A-Za-z0-9' | head -c 32`
2. `design/logdb/secrets/log_writer_password`(줄바꿈 없이)와 `~/.pgpass`의 `127.0.0.1:55433:*:log_writer:` 줄을 같은 값으로 고칩니다.
3. DB 안의 값을 바꿉니다. 호스트에 psql이 없어도 되는 방법:
   ```bash
   docker compose -f design/logdb/compose.yaml exec db psql -U postgres -d ifp_log
   ifp_log=# \password log_writer      -- 새 값을 두 번 입력(셸 기록 · 서버 로그에 값이 남지 않음)
   ```
   호스트에 psql이 있으면 `psql service=ifp_log_admin -d ifp_log`로 접속해 같은 `\password`를 써도 됩니다.
4. `log_writer`를 바꿨다면 **기록 노드를 다시 시작**합니다(연결이 이미 열려 있어도 다음 재접속부터 새 값이 필요함).

`postgres`를 바꾸면 컨테이너 안의 `POSTGRES_PASSWORD_FILE`은 처음 초기화 때만 쓰이므로 위 1~3으로 충분합니다.

## 시험

```bash
IFP_LOGDB_ADMIN_DSN=service=ifp_log_admin ~/venv/iponic/bin/python -m pytest design/logdb/tests -q
```

시험마다 `lr_<무작위>` DB를 만들고 끝나면 지웁니다. `IFP_LOGDB_ADMIN_DSN`이 없으면 DB 시험은 모두 건너뜁니다(skip, 이유에 안내 문장).

## 다른 PC에서 볼 때

포트는 이 PC에만 열려 있으므로 SSH 터널을 씁니다(`design/db/DB_접속_안내.md` 6절과 같은 방식).

```bash
ssh -N -L 55433:127.0.0.1:55433 <사용자>@<관제 PC>
```

터널을 연 PC의 `~/.pgpass`에 `127.0.0.1:55433:*:log_reader:<비밀번호>` 줄과 `[ifp_log_reader]` 서비스 섹션을 두면 같은 이름으로 접속됩니다. 읽기는 `log_reader`로만 합니다.
