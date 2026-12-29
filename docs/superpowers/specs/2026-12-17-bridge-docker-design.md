# 서비스 브리지 Docker 컨테이너 설계

- **판** v0.4 · 2026-12-22(화)
- 상태: 승인됨(12-17). v0.3은 구현 계획 codex 검토에서 정한 것을 맞춤(6장). 구현은 12-18 5차 연동 시험 전에 끝냄
- 범위: `pc/service_bridge` 프로세스(웹 FastAPI + rclpy 노드)를 지금 모양 그대로 컨테이너 하나로 띄운다.
> 2026-12-23: Q-30으로 주행 관제 · central도 컨테이너로 넓어졌습니다(docs/superpowers/specs/2026-12-23-fleet-container-ops-design.md). 아래 "central · fleet은 컨테이너에 넣지 않는다"는 12-17 기준입니다.
- 검토: 토의자 5명(ROS 통신 · 보안 · 사용성 · 코드 정합 · 프로젝트)과 codex 검토를 반영함. 지적별 처리는 8장 검토 반영표.

## 1. 왜 하나

지금 브리지를 띄우려면 각자 PC에 다음을 준비해야 합니다.

- ROS Jazzy
- colcon 작업 공간(`fleet_interfaces` · `fleet_core` · `service_bridge` 빌드)
- 공용 가상환경 `~/venv/iponic`(`--system-site-packages`, `pc/requirements.txt`)
- `pane_env.sh` · `net_ds.sh`를 source하는 순서

팀원은 **자기 노드(fleet · Pode 등)를 호스트에서 띄우고 브리지에 붙여** 시험합니다(사용자, 2026-12-17). 브리지 준비가 그 시험의 문턱입니다. 컨테이너로 만들면 팀원은 docker와 DB 접속 파일만 있으면 같은 판의 브리지를 띄울 수 있습니다. 통합 시험은 주문·운영 관제 PC에서 같은 컨테이너를 실물 망 설정으로 띄웁니다.

**성공:** 팀원이 가상환경 · colcon 빌드 없이 명령 한 줄로 브리지(웹 포함)를 띄우고, 호스트에서 띄운 자기 노드가 그 브리지의 서비스 · 토픽을 보고 **데이터를 주고받고**(4.8 D-2), 브라우저로 고객 · 관리자 화면을 엽니다.

**우선순위 · 시한 (사용자 결정 12-17).** 7회차 로드맵 0장 목표 · 일정에는 없는 개발 편의 작업입니다. 12-18 5차 연동 시험 **전에 구현까지 끝냅니다**. 연동 시험의 필수 조건은 아닙니다. 컨테이너가 늦거나 막히면 연동 시험은 지금 호스트 방식(tmuxp, `pane_env.sh`)으로 그대로 합니다(목표 6이 이 대체 경로를 지킴).

## 2. 배경 — 어디서 미뤄졌나

- `docs/설계/주문_흐름_1차_인터페이스.md` 5.3: 정상 운영은 웹 · DB를 docker로 따로 띄우고 웹 ↔ 브리지를 REST로 잇는다. 선행 개발에서는 웹과 브리지를 한 프로세스로 둔다.
- `docs/설계/서비스_브리지_기술_조사.md` 2.2 묶음 E "운영 분리": 웹 · DB를 docker로 나눌 때 한다.
- `reports/스프린트_5회차/토의_개발범위와_docker_2026-12-01.md` 2장("다섯 명이 같은 의견인 것" 1 ~ 4번)에서 다음을 정했습니다.
  - 웹 ↔ 브리지 REST 분리는 이번에 하지 않는다("일이 네 배"). (결정 2)
  - central · fleet · 브리지 ROS 노드는 컨테이너에 넣지 않는다. 넣으려면 host 망 · ipc · `net_ds.sh` 값이 꼭 필요하고, 4회차에 도메인 불일치(O-06 · O-07)가 있었다. (결정 3)
  - docker 범위는 운영 DB다. (결정 4, 이번 설계는 건드리지 않음)
- 이번 설계는 결정 3을 **브리지 하나에 한해** 바꿉니다(사용자 선택 A, 2026-12-17).
- 도메인 불일치(O-06: 터미널마다 도메인이 달랐던 일)는 다음 세 가지로 줄입니다.
  - 컨테이너(`bridge_docker.sh`)와 호스트 터미널(`iponic_local`)이 **같은 `IPONIC_MY_DOMAIN`**을 읽는다.
  - 켤 때 알림 줄에 도메인 · 서버를 보인다(4.5).
  - D-2로 실제 주고받기를 확인한다.
- 4.5의 켜기 전 검사는 실물 망과 섞이는 잘못된 조합만 막습니다(`net_ds.sh` 규칙). 컨테이너는 호스트의 다른 터미널을 볼 수 없으므로 O-06 자체를 막지는 못합니다.

## 3. 목표 · 비목표 · 반목표

**목표**

1. 저장소 소스로 빌드한 이미지 하나로 브리지(웹 포함)를 띄운다.
2. 망 설정 둘을 지원한다.
   - `local`: 혼자 시험. 개인 도메인 + `LOCALHOST`, 서버 없음.
   - `real`: 통합 시험. 도메인 6 + 디스커버리 서버(`net_ds.sh` 기본, 호출한 셸에 `FLEET_DS`가 있으면 그 값).
3. 호스트에서 띄운 ROS 노드와 서로 보이고 데이터가 오간다(같은 도메인 · 같은 범위).
4. DB 접속은 지금처럼 `service=…` + `pg_service.conf` + `.pgpass`. 이미지 · compose · 저장소에 비밀번호가 없다.
5. 같은 이미지로 정해진 브리지 시험 도구(4.5 6단계 목록)를 돌릴 수 있어 팀원이 가상환경 없이 시험 DB를 만든다(`setup_db`는 `local`에서만).
6. 지금 호스트 실행 방법(tmuxp · `python -m`)은 그대로 둔다.

**비목표**

- 웹만 떼는 분리(웹 ↔ 브리지 REST, 묶음 E). 나중 일.
- central · fleet · fake 노드의 컨테이너.
- 재시작 정책 · 자동 시작(운영 재시작 정책 3-6). 시험용이라 죽으면 죽은 채로 두어 원인을 본다.
- CI에서 이미지 빌드 · 게시, 이미지 저장소.
- DB compose(`design/db/compose.yaml`) · 로그 DB · `log_ingest` 변경.
- C-14 계정 분리 코드. 컨테이너는 C-14 앞뒤 모두 DSN 환경 변수만 넘긴다.
- 웹 인증. 웹은 호스트 실행과 같이 인증 없이 열린다(4.4 "웹 바인딩").
- Docker Desktop · rootless docker. Linux Docker Engine(rootful)만 지원한다.
- 브리지 코드 변경. 이 설계는 실행 틀(이미지 · compose · 스크립트 · 문서)만 더한다.

**반목표 (돌아가도 실패로 보는 것)**

- 팀원 PC의 컨테이너가 실물 망(도메인 6 · 디스커버리 서버)에 확인 없이 붙는다.
- 비밀번호가 이미지 층 · 빌드 맥락 · compose 파일 · `docker inspect` 환경 변수 · `docker compose config` 출력에 남는다.
- 컨테이너가 주문 DB와 관계없는 자격(로그 DB 등)을 읽을 수 있다.
- `real`에서 컨테이너 도구가 운영 DB(`ifp_test`)를 지운다.
- 호스트 실행 경로(tmuxp, `pane_env.sh`)가 깨진다.
- 브리지가 SIGTERM을 받고도 노드 · 풀을 닫지 않고 죽는다.

## 4. 설계

### 4.1 접근 (검토한 것)

| 안 | 내용 | 득실 | 결정 |
|---|---|---|---|
| A. 브리지 통째로 | 지금 한 프로세스를 그대로 ROS 이미지에 넣고 host 망 | 코드 변경 거의 없음. 나중 분리 때 이미지 · 실행 틀을 다시 씀. 5회차 결정 3을 브리지에 한해 바꿈 | **채택 (사용자)** |
| B. 웹만 분리 | 설계상 정상 운영 모습. 웹 컨테이너 + REST | 웹 ↔ 노드 결합 15곳(깨우기 3 · 콜백 3 · 모드 전환 포트 9)과 IR-55(운영에서 브리지는 DB를 안 씀)를 따르면 브리지 대부분을 고침. 여러 회차 일 | 미룸 |
| C. ROS 전부 | central · fleet까지 | 실물 망과 섞일 위험, 5회차 결정 3과 정면 충돌 | 뺌 |

### 4.2 파일

| 파일 | 하는 일 |
|---|---|
| `docker/bridge/Dockerfile` | 이미지 빌드 |
| `docker/bridge/compose.yaml` | 서비스 `bridge` 하나 |
| `docker/bridge/entrypoint.sh` | 망 · 모드 검사 · source 순서 · 브리지 또는 도구 실행 |
| `docker/bridge/README.md` | 팀원용 사용법(준비물 · local · real · 도구 · 문제 해결) |
| `tools/run/bridge_docker.sh` | 팀원이 치는 명령 하나(4.6). 값 검사 · 비밀 파일 준비 후 `docker compose`를 부름 |
| `.dockerignore` (저장소 뿌리) | 빌드 맥락을 줄이고 비밀 파일을 빼기 |

- 경로는 설계 판단입니다. 까닭: DB는 `design/db/`에 있지만 브리지 이미지는 설계 자료가 아니라 실행물이라 새 `docker/` 아래에 둡니다.
- `tools/run/`에는 `bridge_docker.sh`를 **추가만** 합니다. `pane_env.sh` · `stop_1cha.sh` · `tmuxp_*.yaml`은 고치지 않습니다(설계 판단. 까닭: 호스트 경로를 깨지 않음, 반목표).
- entrypoint의 local/real 검사와 source 순서는 `pane_env.sh` 12 ~ 46줄을 옮긴 것입니다. 그래서 `pane_env.sh`나 `net_ds.sh` 사용법이 바뀌면 entrypoint도 함께 봅니다. 짧은 프로젝트라 둘을 공용 파일로 합치지는 않습니다.

**`.dockerignore` (설계 판단. 까닭: 맥락이 저장소 뿌리라 걸러 두지 않으면 비밀 파일이 빌더로 넘어감).** "전부 막고 필요한 것만 허용"한 뒤 비밀 · 캐시를 다시 막습니다(뒤 규칙이 이김).

```
*
!interfaces/fleet_interfaces
!pc/fleet_core
!pc/service_bridge
!pc/requirements.txt
!tools/net/net_ds.sh
!design/db/order_db.sql
!design/db/order_db_extra.sql
!docker/bridge
# 허용한 폴더 안에서도 다시 막음
**/__pycache__
**/.pytest_cache
**/.ruff_cache
**/secrets
**/.env*
**/*.pem
**/*.key
**/.pgpass*
**/pg_service.conf
**/.pg_service.conf
**/postgres_password
```

- 처음 `*`로 막히는 것 가운데 특히 신경 쓴 것: `.git`, `.claude/`, `참고사항/`, `design/db/secrets/`, `design/logdb/secrets/`, `build/` · `install/` · `log/`, `bags/`, `out_scenarios/`, `.playwright-mcp/`, `reports/`, `docs/`.
- Dockerfile은 `COPY . .`를 쓰지 않습니다. 4.3의 경로만 하나씩 복사합니다. 나중에 누가 `COPY . .`로 바꿔도 위 목록이 막습니다.

### 4.3 이미지

- **바탕:** `ros:jazzy-ros-base`(CI `ros` 일과 같은 이미지). 태그는 고정, 다이제스트 고정은 빌더 판단.
- **복사 순서(층 캐시를 살림):**
  1. `pc/requirements.txt` → 가상환경 설치
  2. `interfaces/fleet_interfaces`
  3. `pc/fleet_core`
  4. `pc/service_bridge`
  5. `tools/net/net_ds.sh`, `design/db/order_db.sql` · `order_db_extra.sql`(`setup_db`가 읽음)

  이렇게 두면 소스만 바뀐 판은 4 · 5 층만 다시 만듭니다.
- **apt:** 바탕 이미지에 없는 `python3-venv`를 깝니다(Ubuntu 24.04는 이것이 없으면 `python3 -m venv`가 ensurepip 없음으로 실패. 이미지를 돌려 확인하지는 않음).
- **rosdep:** 실행 · 빌드 의존만 깝니다(설계 판단. 까닭: `service_bridge`의 `<test_depend>central</test_depend>`를 시스템 패키지로 찾다 멈춤). 명령은 다음과 같습니다.

  ```
  rosdep install -y --rosdistro jazzy --ignore-src \
    --from-paths <위 세 패키지> -t buildtool -t build -t exec \
    --skip-keys "rviz2 nav2_rviz_plugins python3-fastapi python3-uvicorn python3-websockets python3-httpx"
  ```

  - `--skip-keys`는 CI와 같은 값입니다(`.github/workflows/ci.yml` 의존성 설치).
  - `buildtool`은 `fleet_interfaces`의 `rosidl_default_generators` 때문에 넣습니다. 바탕 이미지에 이미 있어 보통은 깔 것이 없습니다.
  - 시험 의존(`central` · pytest · httpx)은 이미지에 넣지 않습니다.
- **빌드:** `colcon build --packages-up-to service_bridge`로 `fleet_interfaces` · `fleet_core` · `service_bridge`를 빌드합니다(symlink 없이).
- **가상환경:** `/opt/venv`(`--system-site-packages`)에 `pc/requirements.txt`에서 시험 의존(`pytest` · `httpx`)을 뺀 목록을 설치합니다(위 "시험 의존은 넣지 않음"과 맞춤, v0.3). 호스트 방식과 같은 판입니다(psycopg 3.3.9, fastapi 0.165.0, uvicorn 0.54.0).
  - 파이썬은 바탕과 같은 3.12(`/usr/bin/python3`)입니다. colcon도 같은 파이썬으로 빌드합니다. 그래서 rclpy와 install 쪽 패키지가 가상환경에서 보입니다.
  - 웹 파이썬 패키지는 apt가 아니라 가상환경 pip 판을 씁니다.
- **화면 파일:** `web/static/`은 `package_data`로 패키지와 함께 설치됩니다(`setup.py:7-11`).
- **`IPONIC_REPO`:** 이미지 안에서 복사한 뿌리(예 `/opt/iponic`)로 둡니다. `setup_db.find_sql_dir()`가 `$IPONIC_REPO/design/db`에서 SQL 두 파일을 찾으므로 `tool setup_db`가 `--sql-dir` 없이 돕니다(설치된 패키지 위치로는 못 찾음).
- **실행 계정:** 이미지 안에 고정 계정을 두지 않습니다. compose가 호스트 uid:gid로 돌립니다(4.4).
  - 그 uid는 이미지 `/etc/passwd`에 없습니다. 그래서 `HOME=/tmp/home`을 두고 entrypoint가 `mkdir -p "$HOME"`을 합니다.
  - libpq는 `PGPASSFILE` · `PGSERVICEFILE`을 쓰므로 `HOME`이 필요 없습니다(`setup_db.py:19`도 `PGSERVICEFILE`을 먼저 읽음).
  - `setup_db_secrets.sh`가 만드는 섹션에는 `user=`가 들어 있어 사용자 이름을 조회할 일이 없습니다.
- **기록:**
  - 브리지 통신 기록 `comm_log`는 기본으로 켜져 있습니다. 호스트 `~/iponic_logs/comm`만 붙이고 `-p comm_log_dir:=/run/iponic_logs/comm`으로 넘깁니다(설계 판단. 까닭: `log_ingest/sender.py`가 그 호스트 경로를 읽어 통합 시험 날 로그 모으기가 그대로 이어짐. `~/iponic_logs` 전체를 열지 않음).
  - ROS 파일 로그는 `ROS_LOG_DIR=/tmp/ros_log`(컨테이너 안)로 두고 호스트에 붙이지 않습니다. 화면에 나오는 로그는 `bridge_docker.sh logs`로 봅니다. 컨테이너를 지우면 ROS 파일 로그도 사라집니다(5장 한계).
- **커밋 표시:** `bridge_docker.sh`가 `--build-arg IPONIC_GIT_REV=<git rev-parse --short HEAD, 이미지에 들어가는 입력(복사하는 소스 · Dockerfile · entrypoint)에 고친 파일이 있으면 +dirty>`를 넘깁니다. README만 고친 것은 `+dirty`가 아닙니다(v0.3). Dockerfile은 이 `ARG`를 맨 끝(빌드 뒤)에 두어 캐시를 깨지 않게 하고 `ENV`로 남깁니다. `.git`은 맥락에 들어가지 않으므로 이 길로만 넣습니다.
- **ENTRYPOINT:** JSON 배열 형식(`["/opt/iponic/docker/bridge/entrypoint.sh"]`)으로 둡니다. 셸 형식은 신호와 도구 인자 전달을 깨뜨립니다.
- **신호 전달(v0.3):** entrypoint와 `bridge_docker.sh`가 자식을 띄울 때는 하위 셸에서 신호 처리를 기본값으로 되돌린 뒤 `exec`합니다(비대화형 bash의 `&` 자식은 SIGINT를 무시한 채 시작하기 때문). 신호를 보낸 뒤 기다림에는 시간 한도를 둡니다: entrypoint 10초 뒤 KILL, `bridge_docker.sh` 30초 뒤 KILL하고 `down`으로 끄라고 안내. 스크립트는 TERM · HUP(터미널 닫힘)을 받으면 compose에 TERM 한 번만 넘기고, INT는 넘기지 않습니다(터미널 Ctrl+C는 같은 그룹의 compose가 이미 받으므로 또 보내면 강제 종료).
- **다시 빌드:** 소스는 이미지에 굳습니다. 코드를 바꾸면 다시 빌드합니다(`bridge_docker.sh … up`이 늘 `--build`, 캐시로 빠름). 다단 빌드는 첫 판에서 하지 않습니다.

### 4.4 compose

```yaml
name: iponic-bridge              # 프로젝트 이름 고정: 어느 폴더에서 불러도 같은 컨테이너
services:
  bridge:
    build:
      context: ../..
      dockerfile: docker/bridge/Dockerfile
      args: { IPONIC_GIT_REV: "${IPONIC_GIT_REV:-unknown}" }
    image: iponic/bridge:dev
    network_mode: host           # 호스트 노드 · DB(127.0.0.1:55432) · 웹 포트
    ipc: host                    # Fast DDS 공유 메모리 전송을 호스트 노드와 함께
    init: true                   # 켜기 전 대기(check_db) 중에 끌 때도 신호가 닿게
    user: "${IPONIC_UID:?}:${IPONIC_GID:?}"   # bridge_docker.sh가 늘 넣음(down · logs 포함)
    environment:
      IPONIC_NET: ${IPONIC_NET:-}                       # local | real. 비면 entrypoint가 끝냄
      IPONIC_MY_DOMAIN: ${IPONIC_MY_DOMAIN:-}
      IPONIC_FLEET_DS: ${IPONIC_FLEET_DS:-}             # real: 호출한 셸의 FLEET_DS (비면 넘기지 않음)
      IPONIC_FLEET_DOMAIN_ID: ${IPONIC_FLEET_DOMAIN_ID:-} # real: 호출한 셸의 FLEET_DOMAIN_ID (같음)
      IPONIC_MODE: ${IPONIC_MODE:-NORMAL}               # -p mode:= 로 넘김
      IPONIC_DB_DSN: ${IPONIC_DB_DSN:-}                 # service=이름 만 (스크립트가 검사)
      IPONIC_DB_DSN_TEST: ${IPONIC_DB_DSN_TEST:-}
      IPONIC_WEB_HOST: ${IPONIC_WEB_HOST:-0.0.0.0}      # 호스트 실행과 같음 (아래 "웹 바인딩")
      IPONIC_WEB_PORT: ${IPONIC_WEB_PORT:-8000}
      IPONIC_BRIDGE_ARGS: ${IPONIC_BRIDGE_ARGS:-}       # 브리지 ROS 매개변수 (예 -p estop_url:=…)
      PGSERVICEFILE: /run/pg/pg_service.conf
      PGPASSFILE: /run/pg/pgpass
      HOME: /tmp/home
      ROS_LOG_DIR: /tmp/ros_log
    volumes:
      - ${IPONIC_PG_DIR:?}:/run/pg:ro                   # 스크립트가 뽑아 쓴 접속 파일 (아래 "비밀")
      - ${HOME}/iponic_logs/comm:/run/iponic_logs/comm  # comm_log
    stop_grace_period: 15s       # 호스트 끄기 도구(stop_1cha.sh)와 같은 15초
    # restart 없음 (비목표)
```

위는 모양을 보이는 초안이고 줄 단위 값은 빌더가 정합니다.

- **필수 변수:** DSN은 compose `:?`에 묶지 않습니다. 검사는 `bridge_docker.sh`(`up` · `tool`일 때)와 entrypoint가 합니다. 그래서 새 셸에서 DSN이 없어도 `down` · `logs`가 됩니다(codex 18). `IPONIC_UID` · `IPONIC_GID` · `IPONIC_PG_DIR`은 스크립트가 모든 명령에서 넣습니다.
- **DB compose와 묶지 않음:** `depends_on`이 없습니다. DB는 지금처럼 `design/db/compose.yaml`로 따로 켭니다. 브리지는 켤 때 `check_db --wait 15`로 기다립니다(4.5).
- **compose가 넘기지 않는 것:** 호스트의 `ROS_*`, `FASTRTPS_*` · `FASTDDS_*` 값은 넘기지 않습니다. 그래서 "`LOCALHOST`인데 서버 값이 남음" 같은 섞임이나 예상 밖 DDS 프로필이 컨테이너에 들어올 길이 없습니다.

**호스트 uid · `ipc: host`의 근거**

확인한 사실:
- `.pgpass`는 600이라 주인만 읽습니다. libpq는 권한만 보고 주인 uid는 보지 않지만, 호스트 파일을 읽으려면 같은 uid여야 합니다.
- 이 PC의 `/dev/shm/fastrtps_port*` 파일은 `-rw-r--r--`입니다. 만든 계정만 씁니다.
- `docs/설계/디스커버리_서버_안내.md` 72행: docker로 띄우는 노드는 `network_mode: host`와 `ipc: host`로 띄웁니다. IPC가 갈라지면 찾기는 되는데 데이터가 오지 않습니다.
- Docker 문서: userns-remap(rootless 포함)에서는 host 망 · uid 대응에 제약이 있습니다.

가설(D-2로 검증):
- 같은 uid + `ipc: host`면 호스트 노드와 공유 메모리로 데이터가 오갑니다.
- uid나 IPC가 어긋나면 목록은 보이는데 데이터만 오지 않습니다.
- 비정상 종료 뒤 남은 공유 메모리 파일이 다음 실행을 방해할 수 있습니다(그때 `fastdds shm clean`).

**비밀 (설계 판단. 까닭: 실제 `~/.pgpass`에는 로그 DB(55433)의 `postgres` · `log_writer` · `log_reader` · `comm_ingest` 줄까지 있고, `~/.pg_service.conf`에는 `[ifp_test_admin]` 등 모든 섹션이 있음)**

- `~/.pgpass` · `~/.pg_service.conf`를 통째로 붙이지 않습니다.
- `bridge_docker.sh`가 `up` · `tool` 때마다 다음 두 파일을 만들어 그 폴더만 `/run/pg`에 읽기 전용으로 붙입니다.
  - `pg_service.conf`: `IPONIC_DB_DSN` · `IPONIC_DB_DSN_TEST`의 `service=` 이름에 해당하는 섹션만 뽑습니다. `setup_db`는 같은 섹션에 `dbname=postgres`만 바꿔 붙으므로 `[ifp_test_admin]`도 필요 없습니다.
  - `pgpass`: 뽑은 섹션의 `port=` 값(지금 55432, 주문 DB)과 포트 칸이 같은 줄만 뽑습니다.
- 둘 다 **호출마다 `mktemp -d`로 새로 만든 폴더**(700, 파일 600, 주인 = 내 uid, 링크가 아님을 확인)에 둡니다. 스크립트 맨 위에 `umask 077`을 둡니다. 정해진 경로를 쓰지 않는 것은 미리 만든 링크를 따라 다른 파일을 덮지 않고, `setup_db` 확인 질문과 실행이 같은 복사본을 보게 하려는 것입니다(v0.3, 계획 codex 검토 C1).
- 지우기: `down`이 성공하고 그 폴더를 붙인 컨테이너가 남아 있지 않을 때만, 이 스크립트가 만든 이름 꼴 · 주인인 폴더를 지웁니다. 기동 실패 · 신호 종료도 같습니다.
- 원본은 libpq와 같이 `PGSERVICEFILE` · `PGPASSFILE`이 있으면 그 파일, 없으면 `~/.pg_service.conf` · `~/.pgpass`입니다. `setup_db` 확인 질문 첫 줄에 실제로 읽은 파일 경로를 보입니다(v0.3).
- DSN 두 값은 `service=<영문 · 숫자 · _>` 한 항목만 받습니다. 아니면 **값을 찍지 않고** 거절합니다(codex 05). 그래서 `docker inspect` · `docker compose config`에는 service 이름만 남습니다. 비밀번호를 넣은 URI · 키워드 DSN은 컨테이너로 넘어가지 않습니다.

**웹 바인딩 (사용자 결정 12-17: 0.0.0.0 유지)**

- 호스트 실행과 같게 `IPONIC_WEB_HOST` 기본 `0.0.0.0`입니다(`main.py:19`).
- host 망이라 같은 망의 다른 PC에서 웹 포트로 들어올 수 있습니다. 웹에는 인증이 없습니다. 관리 명령 · 모드 전환(`/api/admin/*`)과 관리자 WS(`/ws/admin`)까지 열립니다.
- 자기 PC 브라우저로만 볼 때는 `IPONIC_WEB_HOST=127.0.0.1 bridge_docker.sh local up`으로 좁힙니다.
- README 첫 화면과 `real` 절에 이 경고와 바꾸는 법을 적습니다.

### 4.5 켜기 전 검사와 실행 순서 (`entrypoint.sh`)

`#!/bin/bash`. source 구간에는 `set -u`를 쓰지 않고(ROS `setup.bash`가 멈춤), 각 source 뒤에 `|| exit 1`을 둡니다(빌더 메모).

1. **`IPONIC_NET` 검사**
   - `local`: `IPONIC_MY_DOMAIN`이 `^[0-9]+$`이어야 합니다. 정수로 바꾼 값(`$((10#$v))`)이 0 ~ 101이고 6이 아니어야 합니다. 아니면 할 일을 알리고 끝냅니다(코드 1).
     - 설계 판단. 까닭: `06`은 문자열로는 6이 아니지만 ROS는 6으로 읽습니다(codex 08). 0 ~ 101은 ROS 문서가 Linux에서 안전하다고 한 범위입니다.
     - 정수로 바꾼 값을 그대로 `FLEET_DOMAIN_ID`로 넘깁니다.
   - `real`: 그대로 진행합니다. `IPONIC_FLEET_DOMAIN_ID`가 있으면 같은 정수 검사(0 ~ 101)를 합니다(6 허용).
   - 그 밖: 끝.
2. **`IPONIC_MODE` 검사**
   - `NORMAL` · `TEST`만 받습니다.
   - `TEST`인데 `IPONIC_DB_DSN_TEST`가 비었으면 끝냅니다(codex 07). 까닭: `DbHolder.start()`는 시험 DSN이 없으면 운영 DSN을 열고 모드만 `TEST`로 기록합니다(`core/db.py:148-160`).
3. **source 순서:** `source /opt/ros/jazzy/setup.bash` → `install/setup.bash` → 가상환경 → `net_ds.sh`
   - `local`: `FLEET_DOMAIN_ID=<정수 도메인> FLEET_LOCAL=1 source net_ds.sh`
   - `real` (사용자 결정 12-17: 값이 있을 때만 넘김):
     - `IPONIC_FLEET_DS`가 비어 있지 않으면 `FLEET_DS=$IPONIC_FLEET_DS`를 붙입니다.
     - `IPONIC_FLEET_DOMAIN_ID`가 비어 있지 않으면 `FLEET_DOMAIN_ID=<정수>`를 붙입니다.
     - 둘 다 비면 아무것도 붙이지 않고 `source net_ds.sh`(도메인 6, `.252`).
     - 빈 값을 그대로 `FLEET_DS=`로 붙이면 `net_ds.sh`가 "빈 값" 규칙으로 실패합니다(`net_ds.sh:25-27`). 그래서 compose는 다른 이름(`IPONIC_FLEET_*`)으로 받고, entrypoint가 값이 있을 때만 `FLEET_*`로 바꿉니다.
     - 호스트 `pane_env.sh … real`과 같은 동작입니다. 대체 서버 날(fleet PC 서버가 꺼져 주문·운영 관제 PC를 서버로 쓰는 날, 5회차 O-09)에도 tmux의 central과 같은 서버에 붙습니다.
   - `net_ds.sh`가 실패하면 끝. 잘못된 조합 막기는 `net_ds.sh` 규칙을 그대로 씁니다(새 규칙을 만들지 않음).
4. **알림 줄** (`pane_env.sh`와 같은 모양에 몇 칸 더함):
   - `[bridge · local] 도메인 43, 서버 '없음', 모드 NORMAL, 시험 DB 없음, contract 1.10, 커밋 36e6848`
   - `[bridge · real] 실물 망 도메인 6, 서버 '192.168.0.252:11811', 모드 NORMAL, 시험 DB 있음, contract 1.10, 커밋 36e6848`
   - contract 판은 설치된 `fleet_interfaces/share/.../contract.yaml`의 `version` 줄입니다. 커밋은 `IPONIC_GIT_REV`입니다.
   - 같은 contract 판 안에서도 미병합 변경이 모일 수 있어 커밋을 함께 보입니다.
5. **인자가 없으면(브리지):**
   - `python -m service_bridge.tools.check_db --wait 15`가 성공해야 합니다. `check_db`는 `console_scripts`에 없으므로 모듈로 부릅니다(`setup.py:19-26`, codex 02). `TEST`면 시험 DSN으로 한 번 더 부릅니다(`IPONIC_DB_DSN=$IPONIC_DB_DSN_TEST`). 실패하면 그 종료 코드로 끝.
   - 그 뒤 `exec python -m service_bridge.main --ros-args -p mode:=$IPONIC_MODE -p comm_log_dir:=/run/iponic_logs/comm $IPONIC_BRIDGE_ARGS`.
   - `exec`라야 SIGTERM이 브리지에 바로 가서 지금의 끄기 순서(웹 → 노드 → 풀)를 탑니다. `init: true`는 켜기 전 대기 중에 끌 때를 위함입니다.
   - `IPONIC_BRIDGE_ARGS`는 브리지 ROS 매개변수를 넘기는 길 하나입니다(설계 판단. 까닭: 매개변수가 늘 때마다 compose · entrypoint를 고치지 않음). 비상정지 브리지(`feat/e-stop-bridge-web`)가 병합되면 `IPONIC_BRIDGE_ARGS="-p estop_url:=http://<주문·운영 관제 PC 주소>:8100/estop"`처럼 씁니다. 이 주소는 브라우저가 부르는 주소라 다른 PC에서 화면을 열면 `localhost`를 쓰지 않습니다. `/safety/estop` 구독과 8100 포트는 host 망이라 따로 할 일이 없습니다. 값은 빈칸으로 나누므로 빈칸이 든 값은 넘기지 못합니다.
6. **인자가 `tool <이름> [인자…]`이면:** `exec python -m service_bridge.tools.<이름> …`
   - 받는 이름은 목록으로 고정합니다(설계 판단):

     | 도구 | 쓰는 것 | 비고 |
     |---|---|---|
     | `check_db` · `prepare_test_orders` | DB | |
     | `setup_db` | DB | `local`에서만, 지우기 전에 DB 이름 입력 확인(4.6). `real`에서는 거절 |
     | `order` · `ws_watch` · `abort_trip` | 웹 | 주소를 넣어 줌 |
     | `submit_trip` | ROS · DB | |
     | `switch_roundtrip` | ROS · 웹 | 주소를 넣어 줌 |

   - 목록 밖 이름은 받을 수 있는 이름을 보이고 끝냅니다. 받지 않는 도구와 까닭:
     - `fake_fleet` · `board_trips_stub`: 같은 도메인에서 진짜 브리지 · 팀원 노드의 서비스를 가로챕니다(`board_trips_stub.py:22-23`).
     - `clone_test_db`: 기본으로 `docker exec -i db-pg-1`을 불러 호스트 전용입니다(`clone_test_db.py:8`).
     - `common` · `trips` · `seed` · `switch_roundtrip_judge`: `__main__`이 없습니다.
   - `setup_db`를 `real`에서 거절하는 까닭: 운영 DB 이름이 `ifp_test`라 `_test` 검사(`setup_db.py:44-52`)를 통과해 지워질 수 있습니다(codex 01).
   - 웹 도구 주소: `order` · `ws_watch` · `switch_roundtrip`은 인자 맨 앞에 `--url http://<주소>:$IPONIC_WEB_PORT`를 넣습니다(사용자가 준 `--url`이 뒤에 오므로 그것이 이김). `abort_trip`은 `IPONIC_WEB_URL`을 넣습니다(`abort_trip.py:256`). `<주소>`는 `IPONIC_WEB_HOST`가 `0.0.0.0`이면 `127.0.0.1`, 아니면 그 값입니다. 그래서 포트를 바꿔도 도구가 다른 브리지(기존 8000)로 가지 않습니다(codex 03).

`net_ds.sh`는 이미지 빌드 때 복사합니다. 그래서 그 안의 실물 서버 주소(`DS_FLEET`)가 바뀌면 다시 빌드해야 합니다. README에 적습니다.

### 4.6 팀원이 치는 명령 (`tools/run/bridge_docker.sh`)

```
bridge_docker.sh local up        # 빌드 → 띄움 (앞에서, Ctrl+C로 끔)
bridge_docker.sh local up -d     # 뒤에서
bridge_docker.sh down            # 끔 (망 인자는 줘도 되고 안 줘도 됨)
bridge_docker.sh logs [-f]
bridge_docker.sh local tool setup_db
bridge_docker.sh local tool order --account 1 --items 3:2
bridge_docker.sh real up         # 통합 시험 (주문·운영 관제 PC), 한 번 확인을 받음
bridge_docker.sh real up -d --confirmed-real   # 운영 화면이 확인 창을 거친 뒤 부름(v0.4)
```

- 스크립트는 저장소 뿌리를 자기 위치로 찾고 `docker compose -p iponic-bridge -f <뿌리>/docker/bridge/compose.yaml …`를 부릅니다. 모든 명령에서 `IPONIC_UID=$(id -u)` · `IPONIC_GID=$(id -g)` · `IPONIC_PG_DIR`을 넣습니다.
- **docker 검사(모든 명령)** — 실패하면 할 일을 알리고 끝냅니다.
  - `docker info`가 실패하면 데몬이 꺼졌거나 docker 그룹이 없는 것입니다. 알림: "`sudo usermod -aG docker $USER` 뒤 다시 로그인".
  - `docker compose version`이 실패하면 compose v2가 없는 것입니다. 알림: "`docker-compose-v2` 또는 `docker-compose-plugin` 설치".
  - `docker info`의 `OperatingSystem`에 "Docker Desktop"이 있거나 `SecurityOptions`에 `rootless`가 있으면 끝냅니다. 알림: "이 브리지 컨테이너는 Linux Docker Engine(rootful)에서만 됩니다. 호스트 방식(pane_env.sh)을 쓰세요".
- **`up` · `tool` 전 검사:** compose를 부르기 전에 모두 검사해, compose의 영어 오류가 팀원 눈에 가지 않게 합니다. 문구는 다음처럼 못 박습니다.
  - `~/.pg_service.conf` · `~/.pgpass`가 없으면: "처음 한 번 `bash tools/db/setup_db_secrets.sh`를 돌리세요".
  - `IPONIC_DB_DSN`이 없으면: "`export IPONIC_DB_DSN=service=ifp_test`를 `~/.bashrc`에 넣고 새 터미널을 여세요".
  - DSN 모양이 틀리면: "IPONIC_DB_DSN(또는 _TEST)은 service=이름 꼴만 받습니다". 값은 찍지 않습니다.
  - 뽑은 섹션이 없으면: "`~/.pg_service.conf`에 [이름] 섹션이 없습니다".
  - `local`인데 `IPONIC_MY_DOMAIN`이 없으면: "개인 도메인 번호(6 아님, 팀 안에서 겹치지 않게, 예 41 ~ 49)를 export하세요". 정수 · 범위 검사는 entrypoint 한 곳에서 합니다.
  - `~/iponic_logs/comm`이 없으면 내 계정으로 만듭니다(docker가 root로 만들지 않게).
- **웹 포트 값 검사(`up` · `tool`):** `IPONIC_WEB_PORT`는 1 ~ 65535 정수만 받습니다(v0.3).
- **`up` 전 웹 포트 검사(`tool`에는 하지 않음):** `ss`가 실패하면 "점유 없음"으로 보지 않고 멈춥니다. `ss -ltnH "sport = :$IPONIC_WEB_PORT"`에 줄이 있으면 알리고 끝냅니다(설계 판단. 까닭: 같은 PC에서 호스트 브리지와 컨테이너 브리지가 같은 도메인에 뜨면 `/bridge/*` 서버가 둘이 됨, 이 PC에는 실가동 브리지가 8000에 있음). 알림: "웹 포트 N이 이미 쓰이고 있습니다. 호스트 브리지(tmuxp)가 떠 있으면 `tools/run/stop_1cha.sh <세션>`으로, 컨테이너면 `bridge_docker.sh down`으로 먼저 끄세요".
  - 포트만 바꿔 두 브리지를 같은 도메인에 띄우는 일은 장치로 막지 않습니다. README 첫 화면의 "같은 도메인에 브리지는 하나만" 문구로 둡니다.
- **`real up` 확인 (사용자 결정 12-17: 막지 않되 한 번 확인).** compose를 부르기 전에 다음을 묻습니다. `y` · `Y`만 진행합니다. 표준 입력이 터미널이 아니면 묻지 못하므로 켜지 않고 끝냅니다(통합 시험은 사람이 터미널에서 켬).

  ```
  실물 망(도메인 ${FLEET_DOMAIN_ID:-6}, 서버 ${FLEET_DS:-net_ds.sh 기본 192.168.0.252})에 붙습니다.
  학원 망에서 켜면 진짜 브리지와 같은 이름의 서비스가 하나 더 생겨 주문 보고가 이 PC의 DB로 갈 수 있습니다. 계속할까요? [y/N]
  ```

  - `-d`에도 똑같이 묻습니다. `real tool …`은 묻지 않습니다(도구는 짧게 돌고, 지우는 `setup_db`는 거절됨).
  - **`--confirmed-real` (사용자 결정 12-22, v0.4).** 운영 화면(`docs/superpowers/specs/2026-12-22-lan-container-operations-design.md` 2장)은 같은 경고 문구를 확인 창으로 보이고, [계속]을 누른 호출에만 `real up [-d] --confirmed-real`로 부릅니다. 이 인자가 있으면 묻지 않고 위 첫 줄과 `(--confirmed-real 인자로 확인함)`을 남깁니다. `real up`에서만 받고(`local` · 다른 명령은 쓰는 법 오류), 환경 변수로는 받지 않습니다(셸에 남아 확인 없이 실물 망에 붙는 일을 막음). 사람이 터미널에서 이 인자를 직접 쓰면 질문을 건너뛰므로 실물 망에 붙는 것을 알고 씁니다. 이 인자를 붙여 부르는 프로그램은 운영 화면 하나뿐이라는 전제입니다(cron · 다른 스크립트에서 쓰지 않음). 인자가 없으면 위 동작 그대로입니다.
- **`local tool setup_db` 확인 (사용자 결정 12-17: (나) 한 번 확인).** `setup_db`는 DB를 지우고 다시 만드는데, 주문·운영 관제 PC의 운영 DB도 이름이 `ifp_test`라 `_test` 검사(`setup_db.py:44-52`)를 통과하고 팀원 PC와 이름 · 포트가 같아 PC를 가려낼 수 없습니다. 그래서 컨테이너를 부르기 전에 스크립트가 `IPONIC_DB_DSN`의 `service=` 이름으로 `~/.pg_service.conf`에서 DB 이름 · 포트를 읽어 다음을 묻고, 입력이 DB 이름과 같을 때만 진행합니다. 표준 입력이 터미널이 아니면 묻지 못하므로 진행하지 않습니다. `real up` 확인과 같은 방식이라 새 장치를 늘리지 않습니다. 호스트 가상환경의 `python -m … setup_db`는 고치지 않습니다(이 확인은 컨테이너 도구에만).

  ```
  DB ifp_test(포트 55432)를 지우고 새로 만듭니다. 주문 · 재고 기록이 모두 사라집니다.
  주문·운영 관제 PC라면 여기서 멈추세요. 계속하려면 DB 이름을 입력하세요:
  ```

  - 입력이 다르거나 비면 "취소했습니다"를 알리고 끝냅니다. 섹션이나 DB 이름을 찾지 못하면 묻지 않고 끝냅니다(이름을 모르면 무엇을 지우는지 보일 수 없음).
- **`real`에서 넘기는 값:** 호출한 셸의 `FLEET_DS` · `FLEET_DOMAIN_ID`를 `IPONIC_FLEET_DS` · `IPONIC_FLEET_DOMAIN_ID`로 넘깁니다. `local`에서는 넘기지 않습니다.
- **`tool`:** `docker compose run --rm bridge tool …`. 도구도 같은 망 설정으로 돕니다(ROS를 쓰는 도구가 있으므로). `--name`은 주지 않습니다(겹침).
- **`down`:** `docker compose down --remove-orphans` 뒤 `IPONIC_PG_DIR`을 지웁니다. 터미널을 닫아 남은 `iponic-bridge-bridge-run-…` 컨테이너는 README 문제 해결에서 `docker ps`로 보게 합니다.
- **호스트 터미널:** 자기 노드를 띄우는 터미널은 지금처럼 `iponic_local`(같은 `IPONIC_MY_DOMAIN`, `docs/개발_규칙.md`)입니다. 두 쪽 도메인이 같아야 서로 보입니다. README 첫 화면에 적습니다.

### 4.7 문서와 할 일

새 문서 1개, 고치는 문서 3개, 할 일 목록에만 두는 것 2개입니다.

**새로: `docker/bridge/README.md`**

- **첫 화면:**
  - 지원 범위: Ubuntu 22.04 · 24.04의 Linux Docker Engine(rootful). Docker Desktop · rootless는 안 됨.
  - "같은 도메인에 브리지는 하나만. 호스트 tmuxp 브리지가 떠 있으면 먼저 `tools/run/stop_1cha.sh <세션>`으로 끄세요."
  - "웹은 인증 없이 `0.0.0.0`에 열립니다. 같은 망의 다른 PC에서도 관리 화면 · 관리 명령에 들어올 수 있습니다. 내 PC에서만 볼 때는 `IPONIC_WEB_HOST=127.0.0.1`."
  - 호스트 터미널은 `iponic_local`(같은 `IPONIC_MY_DOMAIN`).
  - 대응 표 한 번: `source pane_env.sh bridge local` ↔ `bridge_docker.sh local up`, `stop_1cha.sh` ↔ `bridge_docker.sh down`.
- **준비물:**
  - `docker --version` · `docker compose version`이 나오고 `groups`에 docker가 있어야 함.
  - DB 컨테이너, `tools/db/setup_db_secrets.sh`(처음 한 번), `IPONIC_DB_DSN` · `IPONIC_MY_DOMAIN` export.
  - 자기 노드를 띄울 호스트에는 ROS Jazzy와 **이미지와 같은 커밋으로 빌드한 `fleet_interfaces`**. 확인: 알림 줄의 contract 판 · 커밋과 `grep ^version $(ros2 pkg prefix fleet_interfaces)/share/fleet_interfaces/contract.yaml`. 판이 다르면 서비스는 보이는데 답이 없을 수 있음.
  - 처음 빌드는 몇 분 · 이미지 크기는 빌더가 재서 채움. 그 뒤 소스만 바뀌면 소스 층만 다시 빌드함. `git pull` 뒤에는 `up`만 치면 됨.
- **환경 변수 표:** `IPONIC_DB_DSN`, `IPONIC_DB_DSN_TEST`(시험 모드 전환 버튼을 쓸 때. 시험 DB는 호스트 `clone_test_db`로 만듦), `IPONIC_MY_DOMAIN`, `IPONIC_MODE`, `IPONIC_WEB_HOST`, `IPONIC_WEB_PORT`, `IPONIC_BRIDGE_ARGS`, `FLEET_DS` · `FLEET_DOMAIN_ID`(`real`).
- **local 한 바퀴:**
  1. DB up
  2. `tool setup_db` — 출력의 계정 번호 N, 상품 id를 적어 둠
  3. `up`
  4. 호스트 노드
  5. 브라우저 `http://localhost:8000/customer/?account=N`, `http://localhost:8000/admin/?account=N`
- **닫힌 한 바퀴의 한계:** `fake_fleet` · `central`로 도는 닫힌 한 바퀴는 호스트 빌드가 있는 PC(주문·운영 관제 PC 등)에서만 됩니다. 팀원은 자기 노드로 `Hello` ~ `ReportTrip`을 시험합니다.
- **real** (첫 줄): "학원 망에서 켜면 진짜 브리지와 같은 이름의 서버가 하나 더 생겨 주문 보고가 내 DB로 샐 수 있음. 통합 시험 때 주문·운영 관제 PC에서, 실가동 브리지를 끈 뒤에만."
  - 알림 줄의 서버 목록이 다른 장치와 같은지 볼 것. 대체 서버 날에는 `FLEET_DS=<주소>:11811 bridge_docker.sh real up`.
  - `real`에서 `tool setup_db`는 거절됨(운영 DB `ifp_test`).
  - **주문·운영 관제 PC에서는 `local`이어도 `tool setup_db`를 치지 않음.** 같은 DB 서버의 `ifp_test`, 곧 운영 DB를 지움. 지우기 전에 DB 이름을 입력하라고 묻는 것은 이 실수를 막는 마지막 확인임.
  - 웹 인증 없음 경고를 다시 적음.
- **도구:** 4.5 6단계 표와 받지 않는 도구 · 까닭. `clone_test_db`는 호스트 가상환경에서 돌림.
- **문제 해결:**
  - 도메인이 달라 안 보임: 알림 줄과 `echo $ROS_DOMAIN_ID`를 비교. 설정을 바꿨으면 호스트 `ros2 daemon stop`.
  - 목록은 보이는데 서비스 호출 · 토픽 데이터가 안 옴: `ipc: host` · 실행 uid · `/dev/shm/fastrtps_*` 주인 확인. 다른 계정 파일이면 `fastdds shm clean`. 공유 메모리 파일은 만든 계정만 쓰므로 같은 uid여야 함.
  - `check_db`가 "시험 DB 없음"이라 할 때: 비밀번호 · 계정 오류일 수도 있음. `setup_db`(지우는 명령) 전에 `~/.pgpass`를 먼저 확인. DB 서버가 없다고 하면 호스트에서 `docker compose -f design/db/compose.yaml up -d`.
  - 시험 모드 전환이 409 `NO_TEST_DB`: `IPONIC_DB_DSN_TEST` 없음(알림 줄 "시험 DB 없음").
  - 웹 포트 사용 중: `IPONIC_WEB_PORT=8001 bridge_docker.sh local up`. 브라우저 주소도 8001. 도구는 스크립트가 주소를 맞춰 줌.
  - `.pgpass` 권한(600).
  - `net_ds.sh` 실패 메시지.
  - 남은 `bridge-run-…` 컨테이너: `docker ps`로 보고 `docker rm -f`.
  - 끄기가 15초를 넘음(`Exited (137)`).
- **맨 끝:**
  - "이미지를 팀 밖 저장소에 올리지 않는다(실물 서버 주소가 이미지에 들어 있음)."
  - "entrypoint의 local/real 검사는 `pane_env.sh`를 옮긴 것이라 `pane_env.sh`가 바뀌면 함께 본다."
  - "5회차 결정 3을 브리지에 한해 바꿈(설계 검토 사항 Q-30)."

**고침: `pc/service_bridge/README.md` "실행 · 시험"** — 컨테이너로 띄우는 길 한 줄과 링크.

**고침: 5회차 결정 3 변경 기록** (사용자, 2026-12-17 "둘 다 적기")

- `docs/설계/설계_검토_사항.md`: 새 항목 Q-30 "브리지 컨테이너(5회차 결정 3 일부 변경)", 상태 결정(2026-12-17, 사용자).
  - 내용: 브리지 프로세스만 컨테이너 가능, host 망 · ipc host · `net_ds.sh`, central · fleet은 그대로 컨테이너 밖, `real`은 막지 않고 한 번 확인.
  - 1장 한눈에 표 한 줄과 변경 이력 한 줄을 더하고, 머리 판을 한 단계 올립니다(지금 dev v1.25).
  - **번호는 PR 열기 직전에 다시 셉니다.** `git fetch` 뒤 `git grep -n 'Q-3[0-9]' origin/dev -- docs/`와, 열린 PR 브랜치(`git for-each-ref`로 본 원격 브랜치)의 `docs/설계/설계_검토_사항.md`에서 가장 큰 번호를 봅니다. 지금은 어디서나 Q-29까지입니다. 머리 판도 그때 셉니다.
- `reports/스프린트_5회차/토의_개발범위와_docker_2026-12-01.md` 2장 결정 3 바로 아래 하위 줄에 다음을 더합니다. 본문은 고치지 않고 취소선도 쓰지 않습니다(결정을 철회한 것이 아니라 일부 변경이므로).

  > 갱신 (2026-12-17, 사용자): 브리지 프로세스 하나에 한해 컨테이너로 바꿈. 설계 검토 사항 Q-30, `docs/superpowers/specs/2026-12-17-bridge-docker-design.md`

- 이 설계와 `docker/bridge/README.md`에도 같은 사실을 적습니다(2장, README 맨 끝).

**할 일 목록에만 (이 설계 문서 작업에서는 고치지 않음)**

- `CLAUDE.md` · `AGENTS.md` 표의 "서비스 브리지 코드 · 시험 도구" 행에 ", 컨테이너로 띄우기는 `docker/bridge/README.md`"를 덧붙입니다. 두 파일은 같은 커밋에서 같이 고칩니다.
- `docs/개발_규칙.md` "주문 처리(브리지) 개발 환경"에 README 링크 한 줄을 더합니다.

PR 설명에는 "CI 설정은 건드리지 않음"을 적습니다.

### 4.8 확인 방법

| 번호 | 확인 | 통과 |
|---|---|---|
| D-1 | `bridge_docker.sh local up` (DB 컨테이너 켬, `setup_db` 끝) | 알림 줄의 도메인이 `IPONIC_MY_DOMAIN`, "시험 DB 없음", contract 판 · 커밋이 보임. 웹 `GET /api/snapshot?view=admin` 200, `?view=customer&account_id=<setup_db 계정>` 200. 브라우저 `/customer/` · `/admin/`의 JS · CSS가 열리고 WS 첫 스냅샷이 옴. 컨테이너 `dpkg -l ros-jazzy-fastrtps`가 호스트와 같은 2.14.x |
| D-2 | 호스트(같은 `IPONIC_MY_DOMAIN`, `iponic_local`)에서 세 가지 | ① `ros2 service list --no-daemon --spin-time 3`에 `/bridge/list_board_trips`가 보임(DB 연결 뒤에 서버가 생김). ② `ros2 service call /bridge/list_board_trips fleet_interfaces/srv/ListOpenTrips "{epoch: 0}"`이 `accepted=True`로 돌아옴(읽기만 하는 서버라 부작용 없음, 호스트 → 컨테이너 요청과 응답). ③ `ros2 topic echo --once --no-daemon --qos-durability transient_local --qos-reliability reliable /system/mode`가 값을 한 번 받음(컨테이너 → 호스트 데이터) |
| D-3 | 주문·운영 관제 PC 호스트(colcon 빌드가 있음)에서 `fake_fleet` · `central`을 띄우고 `tool order --account <setup_db 출력 계정> --items <상품 id>:2` | `ws_watch`에 `접수됨` → … → `출고 완료`(README "손으로 한 바퀴"와 같음) |
| D-4 | 거절되는 경우 | 아래 모두 브리지가 뜨지 않고 할 일을 알림: `IPONIC_MY_DOMAIN` 없음 · `6` · `06` · `102` · `abc`, `IPONIC_MODE=TEST`인데 시험 DSN 없음, DSN이 `service=` 꼴이 아님(값이 화면에 안 찍힘), `real tool setup_db`, `tool fake_fleet`, 비대화형 `real up` |
| D-5 | 끄기: `bridge_docker.sh down`, 앞에서 띄운 `up`의 Ctrl+C, DB를 끈 채 `up` 한 뒤 `check_db` 대기 중 Ctrl+C. 새 셸(DSN 없음)에서 `down` · `logs` | 로그 끝에 `브리지 끝`, `docker compose -p iponic-bridge ps -a`에서 `Exited (0)`(137이면 강제 종료). 대기 중 끄기는 곧 끝남. 새 셸에서도 `down` · `logs`가 됨 |
| D-6 | 비밀 | ① 비밀 값(`~/.pgpass`에서 형식대로 뽑은 값 · 시험 계정)을 보호된 파일에 두고 `docker inspect`, `docker history --no-trunc`, `docker compose config` 출력을 `grep -Ff`로 대조 → 없음(값은 화면 · 인자에 안 찍음, 추출 실패면 멈춤). ② `docker run --rm --entrypoint sh iponic/bridge:dev -c 'find / -name postgres_password -o -name ".pgpass*" 2>/dev/null'`이 빈 결과. ③ 컨테이너 `/run/pg/pgpass`에 주문 DB 포트 줄만 있음 |
| D-7 | 웹 포트: 빈 포트에 잠깐 띄운 리스너가 있을 때 그 포트로 `local up`, 그리고 다른 빈 포트로 `up` 뒤 `tool ws_watch`(주소 넣기 확인)와 `tool order --url <시험 주소>` | 앞은 알리고 끝냄. 뒤는 `ws_watch`가 시험 포트에 붙고 주문이 시험 브리지로 감. 8000 · 8100에는 bind하지 않음(v0.3, 계획 codex 검토 C3) |
| D-8 | 실행마다 새 이름(`ifp_docker_<무작위>_test`)과 그 DB만 만드는 시험 역할로, 컨테이너에서 `tool setup_db`(확인 질문에 틀린 이름 → 취소, 맞는 이름 → 진행, `</dev/null`로 부르면 진행 안 함) 뒤 `down` · `up` | 틀린 이름 · 터미널 아님은 DB가 그대로임. 맞는 이름이면 `setup_db`가 계정 · 상품을 출력하고 시험 DB가 만들어짐. 따로 브리지가 뜬 뒤 호스트 `~/iponic_logs/comm`에 `<PC 이름>_service_bridge_<boot_id>.jsonl`이 내 계정 소유로 새로 생김. 시험 DB는 이번에 만든 것(소유 역할 · oid 확인)만 시험 역할 권한으로 지우고, 운영 DB(`ifp_test` · `ifp_mode_test`)에는 닿지 않음(v0.3, 계획 codex 검토 C2) |
| D-9 | 이미지 빌드 뒤 호스트 tmuxp 실행 | 지금처럼 뜸(호스트 경로 안 깨짐) |
| D-10 | `real up`은 통합 시험 날 주문·운영 관제 PC에서(실가동 호스트 브리지를 끈 뒤) | 확인 질문이 나옴. 알림 줄 서버 목록이 다른 장치와 같음. 호스트 `SUPER=1`(컨테이너와 같은 `FLEET_DS`)에서 `ros2 node list --no-daemon`에 컨테이너 브리지와 fleet PC 노드가 함께 보임. 관리자 화면 로봇 목록이 채워짐. **판정은 실제 주문 한 바퀴:** 주문 한 건이 `출고 완료`까지 감. 그 전에는 "미검증"으로 적음 |

자동 시험(pytest)은 더하지 않습니다.

### 4.9 정한 것 · 설계 판단 · 빌더 판단

**정한 것 (사용자)**

1. `real`은 막지 않는다(2026-12-17). `real`은 어느 PC에서나 `net_ds.sh` 규칙대로 켜진다.
2. 5회차 결정 3 변경은 설계 검토 사항과 토의 기록 둘 다에 적는다(2026-12-17). 4.7.
3. 일정: 12-18 5차 연동 시험 전에 구현까지 끝낸다. 연동 시험에는 호스트 방식도 그대로 쓸 수 있다(사용자 결정 12-17). 1장.
4. 웹 바인딩은 `0.0.0.0` 유지. README · 설계에 "인증 없음 · 같은 망에 열림" 경고와 `IPONIC_WEB_HOST`(사용자 결정 12-17). 4.4.
5. `real`의 `FLEET_DS` · `FLEET_DOMAIN_ID`는 값이 있을 때만 넘긴다(사용자 결정 12-17). 4.5 3단계.
6. `real up`은 터미널에서 한 번 확인(`[y/N]`)(사용자 결정 12-17). 4.6. 운영 화면 확인 창을 거친 호출은 `--confirmed-real` 인자로 건너뜀(사용자 결정 12-22, v0.4).
7. 컨테이너 `local tool setup_db`는 지우기 전에 DB 이름을 입력해야 진행, 터미널이 아니면 진행 안 함(사용자 결정 12-17 (나)). 4.6.

**설계 판단 (까닭 한 줄씩)**

- `tool`은 이름 목록 고정. `fake_fleet` · `board_trips_stub` · `clone_test_db`는 넣지 않음. 까닭: 같은 도메인에서 서비스를 가로채거나 호스트 docker가 필요함.
- `setup_db`는 `local`에서만. 까닭: 운영 DB `ifp_test`가 `_test` 검사를 통과함.
- 웹 도구에 컨테이너 웹 주소를 넣어 줌. 까닭: 포트를 바꿔도 다른 브리지로 POST하지 않게.
- `.pgpass` · `pg_service.conf`는 필요한 줄 · 섹션만 뽑아 붙이고, DSN은 `service=` 꼴만 받음. 까닭: 로그 DB 자격 노출과 DSN 원문 노출을 막음.
- `.dockerignore`는 허용 목록 + 비밀 재차단, `COPY . .` 금지. 까닭: 빌드 맥락에 비밀이 실리지 않게.
- 브리지 매개변수는 `IPONIC_BRIDGE_ARGS` 하나로. 까닭: 매개변수마다 장치를 늘리지 않음.
- Docker Desktop · rootless는 지원하지 않고 감지 한 줄로 안내 후 끝. 까닭: host 망 · ipc · uid 전제가 무너짐.
- 같은 PC 브리지 겹침은 웹 포트 검사와 README 문구로만. 까닭: 도메인 안 서비스 탐지 같은 새 장치를 늘리지 않음.
- TEST 모드는 시험 DSN 없으면 거절, 도메인은 정수로 바꿔 검사. 까닭: 운영 DB를 TEST로 여는 일과 `06` 우회를 막음.
- `init: true`, 끄기 유예 15초. 까닭: 켜기 전 대기 중 끄기, 호스트 끄기 도구와 같은 기준.
- 기록은 `comm`만 호스트에 붙이고 ROS 파일 로그는 컨테이너 안. 까닭: 통합 시험 로그 모으기에 필요한 것만 열음.
- `down` · `logs`는 DSN 없이 됨. 까닭: 새 셸에서도 끌 수 있어야 함.
- 경로 `docker/bridge/`. 까닭: 실행물이라 설계 자료 폴더(`design/`)와 나눔.

**빌더 판단**

- 다이제스트 고정.
- `ARG` · 층 순서의 세부, 스크립트 인자 모양의 세부.
- 처음 빌드 시간 · 이미지 크기를 재서 README에 채움.
- 컨테이너 Fast DDS 판이 호스트와 다르면(D-1) `apt-get install --only-upgrade ros-jazzy-fastrtps ros-jazzy-rmw-fastrtps-cpp`를 쓸지.

## 5. 제약 · 한계

**제약**

- 기준 브랜치 `dev`, PR로만 병합. 커밋 · 푸시 · PR은 사용자가 요청할 때만.
- 비밀번호 · DSN 값(`service=` 이름 말고)은 커밋하지 않는다.
- 문서 · 메시지는 한국어.
- C-14(서비스 계정 셋)가 아직 dev에 없다. 병합 뒤 DSN 환경 변수가 늘면 compose `environment`에 그 이름만 더하고, 스크립트가 뽑는 섹션 목록에도 더한다.

**한계 (알고 둠)**

- **CI는 이미지를 빌드하지 않는다.** 새 파일은 기존 CI(ruff · gitleaks)만 받는다. `pc/` · `interfaces/` 변경으로 이미지가 깨져도 PR에서 못 잡는다. 브리지 코드를 바꾼 PR은 PR 전 `bridge_docker.sh local up`으로 본다. CI 설정은 바꾸지 않는다(박정욱 님 협의 필요 없음).
- 호스트 노드와 이미지의 `fleet_interfaces`가 같은 커밋이어야 한다. 검사 장치는 두지 않고 알림 줄과 README 확인 명령으로 둔다.
- 끄기 유예 15초는 보통 충분하다. 다만 최악의 경우 넘을 수 있다(실행기 2초 + 스레드 3초 + 풀 닫기 각 5초에 uvicorn 요청 대기). 그때는 `Exited (137)`로 드러난다(D-5). uvicorn 종료 한도 설정은 코드 변경이라 하지 않는다.
- `check_db`는 `select 1`만 보고, 인증 오류도 "시험 DB 없음"으로 안내한다(`check_db.py:21-22`). 코드는 고치지 않고 README에 "`setup_db` 전에 `.pgpass` 확인"을 적는다. 실제 준비 판정은 D-2의 서비스 호출이다.
- 호출한 셸에 `FLEET_DS`가 빈 값으로 있으면, 호스트 `net_ds.sh`는 실패하지만 컨테이너는 값이 없는 것으로 보고 기본 서버(`.252`)에 붙는다. 알림 줄 서버 목록과 `real up` 확인 문구로 본다.
- ROS 파일 로그는 컨테이너를 지우면 사라진다. 화면 로그(`logs`)와 `comm_log`는 남는다.
- 주문·운영 관제 PC에서 `local tool setup_db`는 DB 이름을 입력하면 운영 DB를 지운다(사용자 결정 12-17: 한 번 확인까지만, 기록이 있으면 거절하는 장치는 두지 않음). 호스트에서 `python -m … setup_db`를 칠 때는 이 확인도 없다.
- `real tool …`(예 `submit_trip`)은 확인 없이 실물 망에 붙는다.

## 6. 판 기록

| 판 | 날짜 | 바뀐 것 |
|---|---|---|
| v0.1 | 2026-12-17 | 처음 씀(질문 답 반영: 접근 A, `real` 막지 않음, 결정 3 변경 두 곳 기록) |
| v0.2 | 2026-12-17 | 토의자 5명 · codex 검토 반영, 사용자 결정 5건(일정 · 웹 바인딩 · `real`의 `FLEET_DS` · `real up` 확인 · `local tool setup_db` 이름 입력 확인) |
| v0.3 | 2026-12-17 | 구현 계획 codex 검토 · 재검토 처리안(사용자 승인 12-17)에 맞춤: 접속 폴더는 호출마다 `mktemp -d` · 지우기 조건(4.4), 원본은 `PGSERVICEFILE` · `PGPASSFILE` 우선 · 확인 질문에 경로, `.dockerignore` 두 줄, 자식 신호 처리 · 기다림 한도(4.3), 가상환경에서 `pytest` · `httpx` 뺌(4.3 안의 어긋남 바로잡음), `+dirty`는 이미지 입력만, 웹 포트 값 1 ~ 65535 · `ss` 실패 시 멈춤 · 점유 검사는 `up`만(4.6), D-6 · D-7 · D-8 확인 방법(시험 전용 이름 · 역할, 빈 포트 리스너, 8000 · 8100 bind 금지). 세부 절차는 구현 계획 Task 6 |
| v0.4 | 2026-12-22 | `real up [-d] --confirmed-real` 더함(사용자 결정 12-22): 운영 화면 확인 창을 거친 호출은 질문을 건너뛰고 알림 줄만 남김. `real up`에서만, 환경 변수로는 받지 않음(4.6, 결정 6). 쓰는 법 문구 |

## 7. 용어

- **주문·운영 관제 PC:** 브리지 · central을 띄우는 사용자 PC(.148). `net_ds.sh` · 디스커버리 안내의 "fleet(관제) PC"(.252, 디스커버리 서버 0번)와 다름.

## 8. 검토 반영표

검토 파일: r1(ROS 통신), r2(보안 · S-n), r3(사용성), r4(코드 정합), r5(프로젝트 · P-n), codex.

| 지적 | 반영한 절 / 반영 안 함과 까닭 |
|---|---|
| r1 R1-1 `real`이 `FLEET_DS`를 못 받음 | 4.4 · 4.5 3단계 · 4.6(사용자 결정 12-17: 값 있을 때만, `FLEET_DOMAIN_ID`도). 빈 값 한계는 5장 |
| r1 R1-2 D-2 · D-8이 찾기만 봄 | 4.8 D-2(서비스 호출 · 토픽 한 번 받기), D-10(실제 주문 한 바퀴로 판정), README 문제 해결 |
| r1 R1-3 O-06 막는 주체 · 절 번호 | 2장 마지막 두 항목, 4.6 "호스트 터미널" |
| r1 R1-4 `fleet_interfaces` 판 | 4.5 4단계 알림 줄(contract 판 · 커밋), 4.3 커밋 표시, 4.7 준비물, 5장 한계 |
| r1 R1-5 Docker Desktop · rootless | 3장 비목표, 4.6 docker 검사, 4.7 첫 화면 |
| r1 R1-6 도구 허용 범위 | 4.5 6단계 목록 고정 |
| r1 R1-7 uid 근거를 원본 안내 두 문서에 | 반영 안 함: 원본 안내(디스커버리 · QoS) 수정은 범위를 늘림. 같은 내용을 4.4 근거와 README 문제 해결에 둠 |
| r1 R1-8 Fast DDS 판 | 4.8 D-1, 4.9 빌더 판단 |
| r1 R1-9 `estop_url` | 4.5 5단계 `IPONIC_BRIDGE_ARGS` |
| r1 R1-10 entrypoint 셸 주의 | 4.5 머리 빌더 메모 |
| r1 R1-11 "관제 PC" 이름 | 전체를 "주문·운영 관제 PC"로, 7장 용어 |
| r1 R1-12 README `real` 첫 줄 | 4.7 README "real", 4.6 확인 문구 |
| r2 S-1 `.pgpass` 통째 마운트 | 4.4 "비밀", 4.6, D-6 ③ |
| r2 S-2 웹 기본 바인딩 | 사용자 결정 12-17로 `0.0.0.0` 유지. 경고 · `IPONIC_WEB_HOST`는 4.4 · 4.7 |
| r2 S-3 `.dockerignore` 목록 | 4.2 목록, `COPY . .` 금지, D-6 ② |
| r2 S-4 passwd 없는 uid | 4.3 실행 계정(`HOME=/tmp/home`, mkdir), 4.4 compose |
| r2 S-5 `~/iponic_logs` 전체 마운트 | 4.3 기록, 4.4(`comm`만) |
| r2 S-6 `real` 남는 위험 · 확인 | 4.6(사용자 결정 12-17: `[y/N]`). "REAL 입력" · `--yes`는 반영 안 함: 사용자가 `[y/N]`을 고름, 비대화형은 켜지 않고 끝내 새 옵션을 늘리지 않음. 12-22 운영 화면을 위해 `--confirmed-real` 하나를 더함(v0.4, 사용자 결정) |
| r2 S-7 이미지에 내부 주소 | 4.7 README 맨 끝 |
| r2 S-8 D-6 확인법 | 4.8 D-6 ① |
| r2 S-9 rootless | 4.6 docker 검사, 4.7 |
| r2 S-10 `umask 077` | 4.4 "비밀" |
| r3-1 같은 PC 브리지 겹침 | 4.6 웹 포트 검사, 4.7 첫 화면, D-7 |
| r3-2 `clone_test_db` | 4.5 6단계(받지 않음), 4.7 도구 · 환경 변수 표 |
| r3-3 시험 DB 유무 | 4.5 4단계 알림 줄, 4.7 문제 해결(409) |
| r3-4 값 없을 때 문구 | 4.6 `up` · `tool` 전 검사(문구 못 박음) |
| r3-5 docker 설치 · 그룹 · compose v2 | 4.6 docker 검사, 4.7 준비물 |
| r3-6 운영체제 지원 범위 | 3장 비목표, 4.6, 4.7 첫 화면 |
| r3-7 첫 빌드 시간 · 층 순서 | 4.3 복사 순서, 4.7 준비물(수치는 빌더가 잼) |
| r3-8 인터페이스 판 | R1-4와 같이 |
| r3-9 도구 URL · 계정 id | 4.5 6단계 주소 넣기, 4.7 local 한 바퀴 |
| r3-10 남는 `run` 컨테이너 | 4.6 `down --remove-orphans`, 4.7 문제 해결 |
| r3-11 PID 1 · Ctrl+C | 4.4 `init: true`, D-5 |
| r3-12 `check_db` 안내 | 4.7 문제 해결 |
| r3-13 명령 모양 | 4.6(`down` · `logs` 망 인자 선택), 4.7 대응 표 |
| r3-14 `.dockerignore` 허용 목록 방식 | 4.2 |
| r3-15 `~/.ros/log` 섞임 | 해당 없음: ROS 파일 로그를 호스트에 붙이지 않음(4.3) |
| r3-16 `estop_url` | 4.5 5단계 `IPONIC_BRIDGE_ARGS`(r4 Q1 (b) 이름) |
| r3-17 D-3 id 출처 · 닫힌 한 바퀴 한계 | D-3, 4.7 local 한 바퀴 · 한계 |
| r3-18 포트 바꾸기 | 4.7 문제 해결, D-7 |
| r4 4-1 rosdep `central` | 4.3 rosdep(`-t buildtool -t build -t exec`, CI `--skip-keys`) |
| r4 4-2 `python3-venv` | 4.3 apt. 이미지를 돌려 확인하지는 않음(CI도 `python3-pip`를 따로 깖) |
| r4 4-3 `tool` 범위 | 4.5 6단계 |
| r4 4-4 `estop_url` | 4.5 5단계 `IPONIC_BRIDGE_ARGS` |
| r4 4-5 D-1 422 | D-1 `?view=admin` |
| r4 4-6 D-5 로그 줄 | D-5(`브리지 끝`, `Exited (0)`) |
| r4 4-7 PID 1 공백 | 4.4 `init: true`, 4.5 5단계 |
| r4 4-8 유예 10초 | 4.4 `15s`, D-5, 5장 한계 |
| r4 4-9 jsonl 이름 | D-8 |
| r4 4-10 도구 기본 주소 | 4.5 6단계 주소 넣기 |
| r4 4-11 `real setup_db` | 4.5 6단계 거절(README 한 줄보다 강하게. 컨트롤러 처리안), 4.7 |
| r4 4-12 같은 커밋 | 4.7 준비물, 5장 한계 |
| r5 P-1 우선순위 · 시한 | 1장(사용자 결정 12-17: 연동 전에 끝냄, 대체 경로) |
| r5 P-2 Q-30 다시 세기 | 4.7(명령, 머리 판 올림) |
| r5 P-3 갱신 줄 문구 | 4.7 |
| r5 P-4 인용 범위 · 결정 4 | 2장 |
| r5 P-5 CI 한계 | 5장 한계, 4.7 PR 설명 |
| r5 P-6 `tools/run` 담당 · 중복 검사 | 4.2 |
| r5 P-7 bats 문장 | 4.8 끝에서 지움. `IPONIC_DB_DSN_TEST` 쓰임은 4.7 환경 변수 표 |
| r5 P-8 문서 형식 | 머리 판, D 번호 순서대로 다시 매김, "내 판단" → "설계 판단", 4.9 나눔. `setup_db_secrets.sh` 있음 확인 |
| r5 P-9 안내판 등록 | 4.7 할 일 목록에만(이 문서 작업에서 `CLAUDE.md` · `AGENTS.md`를 고치지 않음) |
| r5 P-10 비상정지 맞물림 | 4.5 5단계 |
| r5 P-11 문서 갱신 범위 수 | 4.7 머리(새 1, 고침 3, 할 일 목록 2) |
| codex 01 운영 DB 삭제 | 4.5 6단계 `real` 거절. "운영 DB와 같으면 거절"하는 비교 장치는 반영 안 함: 경우별 장치를 늘리지 않음, 관제 PC `local`은 4.6 이름 입력 확인(사용자 결정 12-17)과 5장 한계 |
| codex 02 `check_db` 실행 | 4.5 5단계 `python -m … --wait 15`(코드로 확인: `console_scripts`에 없음) |
| codex 03 8000 충돌 · 오발송 | 4.6 포트 검사, 4.5 6단계 주소 넣기, D-7 |
| codex 04 `local` 웹 노출 | 반영 안 함: 사용자 결정 12-17 `0.0.0.0` 유지. 경고 · 바꾸는 법은 4.4 · 4.7 |
| codex 05 DSN 원문 · `.pgpass` 전체 | 4.4 "비밀"(`service=` 꼴만, 값 안 찍음), D-6 ① |
| codex 06 빌드 맥락 비밀 | 4.2, D-6 ② |
| codex 07 TEST 기동 | 4.5 2단계 · 5단계(시험 DSN으로도 `check_db`), D-4 |
| codex 08 도메인 `06` · 범위 | 4.5 1단계, D-4 |
| codex 09 `FLEET_DS` · DDS 프로필 | 4.5 3단계. 예상 밖 프로필 거절은 반영 안 함: compose가 `FASTRTPS_*`를 넘기지 않아 들어올 길이 없음(4.4) |
| codex 10 발견 ≠ 통신, 가설 | 4.4 근거(사실 · 가설 나눔), D-2, D-10, 3장 비목표(Engine만) |
| codex 11 PID 1 · ENTRYPOINT 형식 | 4.3 JSON 배열, 4.4 `init: true`, D-5 |
| codex 12 10초 보장 안 됨 | 4.4 15초, D-5 종료 코드, 5장 한계(uvicorn 한도 설정은 코드 변경이라 안 함) |
| codex 13 `check_db`가 얕음 | 5장 한계, 4.7 문제 해결, D-2 ② 서비스 호출. `check_db` 코드 변경은 반영 안 함: 이 설계는 코드를 고치지 않음 |
| codex 14 D-1 · 화면 파일 | D-1 |
| codex 15 `ROS_LOG_DIR` · 로그 실패 | 4.3 기록, 4.4 `ROS_LOG_DIR`, D-8(파일 생성 따로 확인) |
| codex 16 rosdep 범위 | 4.3 rosdep |
| codex 17 도구 공개 범위 | 4.5 6단계 |
| codex 18 정지 · 로그가 DSN에 묶임 | 4.4 필수 변수, 4.6, D-5 |
| codex 19 범위 | 다단 빌드 뺌(4.3), 도구 목록 고정, `comm`만 붙임. 래퍼 스크립트는 남김: 팀원 문턱을 낮추는 것이 목표(1장)라 검사 · 비밀 준비를 한 곳에 둠 |
