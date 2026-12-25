# 서비스 브리지 Docker 컨테이너 구현 계획

- **판** v0.3 · 2026-12-17(수)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 팀원이 가상환경 · colcon 빌드 없이 `tools/run/bridge_docker.sh local up` 한 줄로 지금 모양 그대로의 브리지(웹 포함)를 컨테이너로 띄운다. 호스트 노드와 데이터를 주고받고, 정해진 시험 도구도 같은 이미지로 돌린다.

**Architecture:** 실행 틀만 더한다. 브리지 코드는 바꾸지 않는다.
- `docker/bridge/entrypoint.sh`: 컨테이너 안에서 망 · 모드 · DSN · 도구 이름을 검사하고, `pane_env.sh`와 같은 순서로 source한 뒤 브리지나 도구를 `exec`한다.
- `tools/run/bridge_docker.sh`: 호스트에서 docker · 값 · 웹 포트를 검사하고 확인 질문을 한다. 호출마다 혼자 쓰는 임시 폴더에 필요한 DB 접속 줄만 뽑아 쓰고, `docker compose`를 부른다.
- `docker/bridge/Dockerfile` · `compose.yaml` · 저장소 뿌리 `.dockerignore`: 이미지와 실행 설정.
- 두 스크립트의 판단은 함수로 떼고, 맨 끝에 `if [ "${BASH_SOURCE[0]}" = "$0" ]; then <접두>_main "$@"; fi`를 둔다. 시험은 이 파일을 source하는 작은 실행기(`ep_call` · `bd_call`)로 docker 없이 함수를 부른다.

**Tech Stack:** bash, Docker Engine(rootful) · Compose v2, `ros:jazzy-ros-base`, colcon, rosdep, Python 3.12 가상환경.

**Spec:** `docs/superpowers/specs/2026-12-17-bridge-docker-design.md` (v0.3, 사용자 결정 12-17 7건과 계획 codex 검토 처리안). 실행자는 설계와 이 계획을 함께 읽는다. 계획 판단 대부분은 설계 v0.3에 반영됐고, 남은 차이는 맨 끝 "설계와 다른 곳" 표에 있다.

## Global Constraints

**일정 · 범위**
- 12-18 5차 연동 시험 **전에 구현까지 끝낸다**. 연동 시험의 필수 조건은 아니다. 늦거나 막히면 연동 시험은 호스트 방식(tmuxp, `pane_env.sh`)으로 한다.
- 작업 위치: worktree `/home/ane/dev_ws/roscamp-repo-2/.claude/worktrees/bridge-docker`, 브랜치 `feat/bridge-docker`(기준 `origin/dev` 36e6848). push · PR은 사용자가 요청할 때만.
- 브리지 코드(`pc/`) · `interfaces/` · `design/db/compose.yaml` · 로그 DB · `log_ingest`는 고치지 않는다.
- `.github/workflows/ci.yml`은 고치지 않는다. PR 설명에 "CI 설정은 건드리지 않음"을 적는다.
- `tools/run/`에는 `bridge_docker.sh`만 **새로 더한다**. `pane_env.sh` · `stop_1cha.sh` · `tmuxp_*.yaml`은 고치지 않는다.
- 자동 시험(pytest)은 더하지 않는다. bats도 쓰지 않는다. 셸 시험은 `docker/bridge/test_bridge_docker.sh` 하나에 모으고 docker 데몬 없이 돈다. Task 3의 `docker compose config`만 docker CLI를 부르는데, 이것도 데몬이 필요 없다.
- 비상정지 매개변수(`estop_url`, 브랜치 `feat/e-stop-bridge-web`, 아직 dev에 없음)는 `IPONIC_BRIDGE_ARGS`로 넘기는 길만 둔다. 그 매개변수가 하는 일에 기대는 시험은 넣지 않는다. 시험에서 넘기는 값은 아무도 듣지 않는 주소 `http://127.0.0.1:18199/estop`만 쓴다(실물 8100 금지).

**이미지 · 경로 (설계 4.3 · 4.4 값 그대로, 접속 폴더만 계획 판단 P-15)**
- 바탕 `ros:jazzy-ros-base`(태그 고정, 다이제스트 고정은 빌더 판단). 이미지 이름 `iponic/bridge:dev`, compose 프로젝트 `iponic-bridge`, 서비스 `bridge`.
- 저장소 복사 뿌리 `/opt/iponic`(= `IPONIC_REPO`), 가상환경 `/opt/venv`(`--system-site-packages`), colcon install `/opt/iponic/install`(symlink 없이).
- 가상환경에는 `pc/requirements.txt`에서 시험 의존 `pytest` · `httpx` 줄을 뺀 목록을 설치한다(설계 4.3 "시험 의존은 이미지에 넣지 않습니다", P-19).
- `ENTRYPOINT ["/opt/iponic/docker/bridge/entrypoint.sh"]`(JSON 배열).
- 컨테이너 안: `HOME=/tmp/home`, `ROS_LOG_DIR=/tmp/ros_log`, `PGSERVICEFILE=/run/pg/pg_service.conf`, `PGPASSFILE=/run/pg/pgpass`, comm 기록 `/run/iponic_logs/comm`(호스트 `~/iponic_logs/comm`).
- 호스트 접속 폴더: 호출마다 `mktemp -d "${XDG_RUNTIME_DIR:-/tmp}/iponic-bridge-<uid>.XXXXXXXX"`로 새로 만든다. 폴더 700, 파일 600, 주인 = 내 uid, 심볼릭 링크 아님을 확인한 뒤에만 쓴다. 정해진 이름의 폴더에 `mkdir -p`하지 않는다. 스크립트 맨 위에 `umask 077`.
- rosdep 명령(설계 4.3 그대로): `rosdep install -y --rosdistro jazzy --ignore-src --from-paths <세 패키지> -t buildtool -t build -t exec --skip-keys "rviz2 nav2_rviz_plugins python3-fastapi python3-uvicorn python3-websockets python3-httpx"`. apt로 `python3-venv`를 더 깐다.
- `stop_grace_period: 15s`, `init: true`, `network_mode: host`, `ipc: host`. `restart`와 `depends_on`은 두지 않는다.

**환경 변수 이름 (모두)**
- compose가 넘기는 것: `IPONIC_NET`, `IPONIC_MY_DOMAIN`, `IPONIC_FLEET_DS`, `IPONIC_FLEET_DOMAIN_ID`, `IPONIC_MODE`(기본 `NORMAL`), `IPONIC_DB_DSN`, `IPONIC_DB_DSN_TEST`, `IPONIC_WEB_HOST`(기본 `0.0.0.0`), `IPONIC_WEB_PORT`(기본 `8000`), `IPONIC_BRIDGE_ARGS`, `PGSERVICEFILE`, `PGPASSFILE`, `HOME`, `ROS_LOG_DIR`.
- 스크립트가 compose 보간에 넣는 것: `IPONIC_UID`, `IPONIC_GID`, `IPONIC_PG_DIR`(`down` · `logs`에서는 자리 값 `/nonexistent`), `IPONIC_GIT_REV`.
- 이미지 `ENV`: `IPONIC_REPO=/opt/iponic`, `IPONIC_GIT_REV`(빌드 인자).
- entrypoint가 도구에 넣는 것: `IPONIC_WEB_URL`(`abort_trip`만).
- 호스트 쪽에서 읽는 것: `FLEET_DS` · `FLEET_DOMAIN_ID`(`real`일 때만 `IPONIC_FLEET_*`로 옮김), `PGSERVICEFILE` · `PGPASSFILE`(P-3).
- compose는 호스트의 `ROS_*` · `FASTRTPS_*` · `FASTDDS_*`를 넘기지 않는다.

**값 검사**
- `local`: `IPONIC_MY_DOMAIN`이 `^[0-9]+$`이고, 정수로 바꾼 값이 0 ~ 101이고, 6이 아니어야 한다. 정수 바꾸기: 앞 0을 떼고, 비면 `0`, 남은 길이가 4 이상이면 거절, 그 뒤 `$((10#$v))`. 바꾼 정수를 `FLEET_DOMAIN_ID`로 넘긴다.
- `real`: `IPONIC_FLEET_DOMAIN_ID`가 있으면 같은 정수 검사(0 ~ 101, 6 허용). `FLEET_DS` · `FLEET_DOMAIN_ID`는 값이 있을 때만 붙인다. 둘 다 비면 `source net_ds.sh`만 한다.
- `IPONIC_MODE`는 `NORMAL` · `TEST`만 받는다. `TEST`인데 `IPONIC_DB_DSN_TEST`가 비면 끝낸다.
- DSN 두 값은 `service=<영문 · 숫자 · _>` 한 항목(`^service=[A-Za-z0-9_]+$`)만 받는다. 아니면 **값을 찍지 않고** 거절한다.
- 웹 포트 값 검사는 `up` · `tool` 공통이다: `^[1-9][0-9]{0,4}$`이고 65535 이하.
- 점유 검사(`ss`)는 `up`에만 한다. `tool`(`ws_watch` · `order` 등)은 떠 있는 브리지 포트에 붙는 것이 정상이므로 점유로 막지 않는다. `ss`가 실패하면 빈 포트로 보지 않고 멈춘다(P-11).

**사용자 결정 12-17 (설계 4.9 문구 그대로)**
1. `real`은 막지 않는다(2026-12-17). `real`은 어느 PC에서나 `net_ds.sh` 규칙대로 켜진다.
2. 5회차 결정 3 변경은 설계 검토 사항과 토의 기록 둘 다에 적는다(2026-12-17). 4.7.
3. 일정: 12-18 5차 연동 시험 전에 구현까지 끝낸다. 연동 시험에는 호스트 방식도 그대로 쓸 수 있다(사용자 결정 12-17). 1장.
4. 웹 바인딩은 `0.0.0.0` 유지. README · 설계에 "인증 없음 · 같은 망에 열림" 경고와 `IPONIC_WEB_HOST`(사용자 결정 12-17). 4.4.
5. `real`의 `FLEET_DS` · `FLEET_DOMAIN_ID`는 값이 있을 때만 넘긴다(사용자 결정 12-17). 4.5 3단계.
6. `real up`은 터미널에서 한 번 확인(`[y/N]`)(사용자 결정 12-17). 4.6.
7. 컨테이너 `local tool setup_db`는 지우기 전에 DB 이름을 입력해야 진행, 터미널이 아니면 진행 안 함(사용자 결정 12-17 (나)). 4.6.

**고정 문구 (설계 글 그대로. 터미널 출력이라 마크다운 역따옴표만 뺌, P-9)**
- 답 읽기는 모두 `IFS= read -r`로 한다. `real up` 확인은 `y` · `Y`만 진행한다. 표준 입력이 터미널이 아니면 켜지 않는다:
  ```
  실물 망(도메인 ${FLEET_DOMAIN_ID:-6}, 서버 ${FLEET_DS:-net_ds.sh 기본 192.168.0.252})에 붙습니다.
  학원 망에서 켜면 진짜 브리지와 같은 이름의 서비스가 하나 더 생겨 주문 보고가 이 PC의 DB로 갈 수 있습니다. 계속할까요? [y/N]
  ```
- `local tool setup_db` 확인. 입력이 DB 이름과 같을 때만 진행하고, 다르거나 비면 `취소했습니다`. 첫 줄 `접속 설정: <실제로 읽은 파일 경로> [<service 이름>]`은 계획이 더한 줄이다(P-3). 그 뒤 두 줄은 설계 글 그대로:
  ```
  접속 설정: /home/<나>/.pg_service.conf [ifp_test]
  DB <dbname>(포트 <port>)를 지우고 새로 만듭니다. 주문 · 재고 기록이 모두 사라집니다.
  주문·운영 관제 PC라면 여기서 멈추세요. 계속하려면 DB 이름을 입력하세요:
  ```
- 웹 포트 검사(`ss -ltnH "sport = :$IPONIC_WEB_PORT"`에 줄이 있을 때): `웹 포트 N이 이미 쓰이고 있습니다. 호스트 브리지(tmuxp)가 떠 있으면 tools/run/stop_1cha.sh <세션>으로, 컨테이너면 bridge_docker.sh down으로 먼저 끄세요`
- `up` · `tool` 전 검사:
  - `처음 한 번 bash tools/db/setup_db_secrets.sh를 돌리세요`
  - `export IPONIC_DB_DSN=service=ifp_test를 ~/.bashrc에 넣고 새 터미널을 여세요`
  - `IPONIC_DB_DSN(또는 _TEST)은 service=이름 꼴만 받습니다`
  - `~/.pg_service.conf에 [이름] 섹션이 없습니다`
  - `개인 도메인 번호(6 아님, 팀 안에서 겹치지 않게, 예 41 ~ 49)를 export하세요`
- docker 검사(모든 명령):
  - `sudo usermod -aG docker $USER 뒤 다시 로그인`
  - `docker-compose-v2 또는 docker-compose-plugin 설치`
  - `이 브리지 컨테이너는 Linux Docker Engine(rootful)에서만 됩니다. 호스트 방식(pane_env.sh)을 쓰세요`
- 알림 줄(설계 4.5 4단계 모양):
  - `[bridge · local] 도메인 43, 서버 '없음', 모드 NORMAL, 시험 DB 없음, contract 1.10, 커밋 36e6848`
  - `[bridge · real] 실물 망 도메인 6, 서버 '192.168.0.252:11811', 모드 NORMAL, 시험 DB 있음, contract 1.10, 커밋 36e6848`

**도구 목록 (설계 4.5 6단계 표 그대로)**

| 도구 | 쓰는 것 | 비고 |
|---|---|---|
| `check_db` · `prepare_test_orders` | DB | |
| `setup_db` | DB | `local`에서만, 지우기 전에 DB 이름 입력 확인(4.6). `real`에서는 거절 |
| `order` · `ws_watch` · `abort_trip` | 웹 | 주소를 넣어 줌 |
| `submit_trip` | ROS · DB | |
| `switch_roundtrip` | ROS · 웹 | 주소를 넣어 줌 |

- 받지 않는 도구: `fake_fleet` · `board_trips_stub`(서비스를 가로챔), `clone_test_db`(호스트 docker 필요), `common` · `trips` · `seed` · `switch_roundtrip_judge`(`__main__` 없음).
- 주소 넣기: `order` · `ws_watch` · `switch_roundtrip`은 인자 맨 앞에 `--url http://<주소>:$IPONIC_WEB_PORT`를 넣는다. 사용자 `--url`이 뒤에 오므로 그것이 이긴다. `abort_trip`은 `IPONIC_WEB_URL`을 넣는다. `<주소>`는 `IPONIC_WEB_HOST`가 `0.0.0.0`이거나 비면 `127.0.0.1`, 아니면 그 값이다.

**커밋 · 시험 데이터**
- `git add`에는 경로를 적는다. 커밋 끝 줄 `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- 설계 · 이 계획(지금 추적 안 됨)은 Task 1 전에 컨트롤러가 사용자 승인을 받아 커밋한다(사용자 승인 12-17). Task별 코드 커밋은 각 Task 끝 단계대로 한다.
- `docs/superpowers/*` · `docs/설계/*`를 만지는 커밋은 컨트롤러가 한다. 절차: spec-reviewer · decision-scout를 돌린 뒤 `bash /home/ane/dev_ws/roscamp-repo-2/.claude/hooks/precommit-review.sh --mark`.
- 셸 시험은 진짜 `~/.pgpass`를 읽지 않는다(`HOME`을 임시 폴더로 바꿈). 가짜 비밀번호는 DSN 안에서는 `x`만 쓰고(`.gitleaks.toml` 예외 `://[^:/\s]+:[xp]@`), `.pgpass` 모의 파일에서는 `ordpw` · `logpw`를 쓴다.
- 손 확인(Task 6)은 시험 전용 계정과 실행마다 새로 만든 시험 DB만 쓴다. `ifp_test` · `ifp_mode_test`를 지우거나 다시 만드는 명령은 어느 단계에서도 실행하지 않는다. 8000 · 8100 포트에는 시험이 bind하지 않고, 기본값 8000에 기대는 시험 명령도 없다.
- 비밀번호 값은 명령 인자로 넘기지 않는다. 비교는 보호된 파일(600)이나 표준 입력으로 한다(`grep -Ff 파일`).

## Review Focus

1. **도메인 값이 길거나 앞에 0이 붙음** (`0`, `0000`, `0006`, `99999999999999999999`): `0000`은 0, `0006`은 6으로 보고 `local`에서 거절한다. 4자리 이상은 정수로 바꾸기 전에 거절한다(넘침 방지). Task 1 `ep_parse_domain` · `ep_check_net` 시험.
2. **`IPONIC_BRIDGE_ARGS`에 `*` · `?`가 든 값**: 지금 폴더에 그 패턴에 실제로 맞는 파일(`a:=zz`, `b:=xy`)이 있어도 글자 그대로 넘어간다. Task 1 `ep_run_bridge` 시험.
3. **`~/.pg_service.conf` 모양이 여러 가지**: `[ifp_test]`와 `[ifp_test_admin]`처럼 앞이 같은 섹션, 주석 · 빈 줄, 끝 줄 바꿈이 없는 마지막 섹션. 정확히 그 섹션만 뽑는다. Task 2 `bd_pg_section` 시험.
4. **심볼릭 링크나 다른 폴더에서 부름** (`~/iponic_ws/src/roscamp-repo-2/tools/run/bridge_docker.sh`, 지금 폴더 `/`): 저장소 뿌리를 제대로 찾아 `-f <뿌리>/docker/bridge/compose.yaml`로 부른다. Task 2 `bd_main` 시험.
5. **웹 포트 값이 이상하거나 `ss`가 실패함** (`80a`, `0`, `65536`, `ss` 종료 코드 1): compose · uvicorn의 영어 오류 전에 한국어로 알리고 끝낸다. `ss` 실패를 빈 포트로 보지 않는다. 값 검사는 `up` · `tool` 공통, 점유 검사는 `up`에만 한다(브리지가 그 포트를 쓰는 중에 `ws_watch` · `order`가 막히지 않게). Task 2 `bd_check_port_value` · `bd_check_port_free` · `bd_main` 시험.

---

## 파일 구조

| 파일 | 맡는 일 | Task |
|---|---|---|
| `docker/bridge/entrypoint.sh` (새, 755) | 컨테이너 안 검사 · source · 알림 줄 · 브리지 / 도구 실행 (`ep_*` 함수) | 1 |
| `docker/bridge/test_bridge_docker.sh` (새, 755) | 두 스크립트 · 이미지 파일의 셸 시험. 가짜 `docker` · `ss` · `python`을 `PATH` 앞에 둠 | 1 · 2 · 3 |
| `tools/run/bridge_docker.sh` (새, 755) | 호스트 명령 하나 (`bd_*` 함수) | 2 |
| `docker/bridge/Dockerfile` · `docker/bridge/compose.yaml` · `.dockerignore` (새) | 이미지 · 실행 설정 · 빌드 맥락 | 3 |
| `docker/bridge/README.md` (새), `pc/service_bridge/README.md` · `docs/개발_규칙.md` · `CLAUDE.md` · `AGENTS.md` (고침) | 팀원 안내와 안내판 | 4 |
| `docs/설계/설계_검토_사항.md` · `reports/스프린트_5회차/토의_개발범위와_docker_2026-12-01.md` (고침) | 5회차 결정 3 변경 기록 | 5 |

시험 파일 하나로 모은 까닭은 P-1에 있다.

---

### Task 1: entrypoint — 컨테이너 안 검사와 실행

**Files:**
- Create: `docker/bridge/entrypoint.sh`
- Create: `docker/bridge/test_bridge_docker.sh`

**Interfaces:**
- Consumes: `tools/net/net_ds.sh`(규칙 그대로), `service_bridge.tools.check_db`(`--wait 15`, 종료 코드 0/1), `service_bridge.main`.
- Produces (Task 3 Dockerfile · Task 6 손 확인이 씀):
  - 실행 모양: 인자 없음이면 브리지, `tool <이름> [인자…]`이면 도구. 검사 실패는 종료 코드 1, 알림은 표준 오류에 `entrypoint: ` 머리를 붙인다.
  - 상수: `EP_TOOLS="check_db prepare_test_orders setup_db order ws_watch abort_trip submit_trip switch_roundtrip"`, `EP_URL_TOOLS="order ws_watch switch_roundtrip"`, `EP_COMM_DIR=/run/iponic_logs/comm`.
  - 함수(시험이 `ep_call`로 부름):
    - `ep_parse_domain VALUE` → 표준 출력에 정수, 종료 0. 숫자가 아님 · 4자리 이상(앞 0을 뗀 뒤) · 101 초과면 1.
    - `ep_check_net`: `IPONIC_NET` · `IPONIC_MY_DOMAIN` · `IPONIC_FLEET_DOMAIN_ID`를 읽고 전역 `EP_DOMAIN`을 정한다(local은 정수, real은 정수 또는 빈 값). 0 / 1.
    - `ep_check_mode`: 0 / 1.
    - `ep_check_dsn`: `IPONIC_DB_DSN`(필수) · `IPONIC_DB_DSN_TEST`(비어도 됨)의 모양 검사. 값은 찍지 않는다. 0 / 1.
    - `ep_check_args "$@"`: 인자 없음은 0, `tool` + 목록 안 이름은 0. 목록 밖 · 이름 없음 · `real`의 `setup_db` · 그 밖의 첫 인자는 1. 목록 밖이면 받는 이름을 보인다.
    - `ep_net_assign` → `net_ds.sh` 앞에 붙일 `이름=값` 줄을 한 줄에 하나씩 출력한다. local은 `FLEET_DOMAIN_ID=<EP_DOMAIN>`과 `FLEET_LOCAL=1`. real은 값이 있는 것만(`FLEET_DS=…`, `FLEET_DOMAIN_ID=<EP_DOMAIN>`).
    - `ep_source_net NET_DS_PATH`: `ep_net_assign`의 줄을 내보낸 뒤 `source`. 종료 코드는 `net_ds.sh`의 것.
    - `ep_contract_version FILE` → `version:` 줄의 값(따옴표 · 뒤 주석을 뗌, 예 `1.10`). 파일이나 줄이 없으면 `?`.
    - `ep_banner CONTRACT_FILE` → 알림 줄 한 줄. 지금 셸의 `ROS_DOMAIN_ID` · `ROS_DISCOVERY_SERVER` · `IPONIC_MODE` · `IPONIC_DB_DSN_TEST` · `IPONIC_GIT_REV`(비면 `unknown`)를 쓴다.
    - `ep_web_url` → `http://<주소>:<포트>`.
    - `ep_wait_child CMD…`: CMD를 `( trap - INT QUIT TERM; exec "$@" ) &`로 띄우고 `wait`한다. 비대화형 bash에서 `cmd &`로 바로 띄우면 자식이 SIGINT를 무시한 채 시작하므로 하위 셸에서 신호 처리를 기본으로 되돌린 뒤 `exec`한다(이 PC bash 5.2에서 확인, P-18). 기다리는 동안 INT · TERM을 받으면 자식에게 같은 신호를 보내고, 최대 10초 기다린 뒤에도 살아 있으면 `kill -KILL`하고 130 · 143으로 끝낸다. 보통은 자식의 종료 코드를 돌려준다.
    - `ep_run_bridge`: `ep_wait_child python -m service_bridge.tools.check_db --wait 15`를 부르고, TEST면 `IPONIC_DB_DSN=$IPONIC_DB_DSN_TEST`로 한 번 더 부른다. 실패하면 그 코드로 끝낸다. 그 뒤 `exec python -m service_bridge.main --ros-args -p mode:=$IPONIC_MODE -p comm_log_dir:=/run/iponic_logs/comm <IPONIC_BRIDGE_ARGS 낱말들>`.
    - `ep_run_tool NAME [ARGS…]`: 주소를 넣은 뒤 `exec python -m service_bridge.tools.NAME …`.
    - `ep_main "$@"`: `mkdir -p "$HOME"` → `ep_check_net` → `ep_check_mode` → `ep_check_dsn` → `ep_check_args` → `/opt/ros/jazzy/setup.bash` → `$IPONIC_REPO/install/setup.bash` → `/opt/venv/bin/activate` → `ep_source_net "$IPONIC_REPO/tools/net/net_ds.sh"` → `ep_banner "$IPONIC_REPO/install/fleet_interfaces/share/fleet_interfaces/contract.yaml"` → `ep_run_bridge` 또는 `ep_run_tool`.

- [ ] **Step 1: 시험 틀과 entrypoint 시험을 쓴다** (`docker/bridge/test_bridge_docker.sh`)

틀:
- `#!/usr/bin/env bash`. `set -u`는 시험 파일 자신에만 쓴다. 함수는 `ep_call` · `bd_call`이 띄우는 따로 된 `bash`(nounset 없음)에서 돌므로 ROS `setup.bash`가 `set -u`에 걸리지 않는다.
- `T=$(mktemp -d)`, `trap 'rm -rf -- "$T"' EXIT`. 저장소 뿌리는 `ROOT=$(git -C "$(dirname "$(readlink -f "$0")")" rev-parse --show-toplevel)`.
- 사용자 셸에서 새어 들어오는 값을 지운다: `unset ${!IPONIC_@} ${!FLEET_@} ROS_DOMAIN_ID ROS_DISCOVERY_SERVER ROS_AUTOMATIC_DISCOVERY_RANGE ROS_SUPER_CLIENT PGSERVICEFILE PGPASSFILE`.
- 진짜 docker 경로를 먼저 `REAL_DOCKER=$(command -v docker || true)`에 잡아 둔다(Task 3에서 씀). 그 뒤에 다음을 **명시적으로 export**한다: `HOME=$T/home`, `XDG_RUNTIME_DIR=$T/run`(700), `PATH="$T/bin:$PATH"`, `T`, `ROOT`, `EP=$ROOT/docker/bridge/entrypoint.sh`, `BD=$ROOT/tools/run/bridge_docker.sh`. 가짜 명령을 조종하는 `FAKE_*` 값은 경우마다 `env FAKE_…=… 명령`으로 넘긴다.
- 실행기 `$T/bin/ep_call`: `#!/bin/bash` · `source "$EP" || exit 99` · `"$@"`. `$T/bin/bd_call`도 같은 모양으로 `$BD`를 source한다. 함수를 여럿 이어 부를 때는 `ep_call eval 'ep_check_net && ep_net_assign'`로 부른다.
- 돕는 함수: `t_eq 이름 기대 실제`, `t_has 이름 바늘 건초`, `t_lacks 이름 바늘 건초`, `t_rc 이름 기대코드 명령…`, `t_skip 이름 까닭`.
  - 결과는 변수가 아니라 `$T/results`에 한 줄씩(`PASS 이름` · `FAIL 이름` · `SKIP 이름`) 쌓는다.
  - 실패 줄에는 기대값과 실제값을 함께 찍는다.
  - `t_rc`는 실제 종료 코드가 99이고 기대가 99가 아니면 `FAIL 이름 (source 실패)`로 적는다. source 실패를 "의도한 거절 1"과 섞지 않으려는 것이다.
  - 경우를 하위 셸 `( … )`로 감쌀 때는 `t_case 이름 '본문'`을 쓴다. `t_case`는 본문을 하위 셸에서 돌리고, 하위 셸이 0이 아닌 코드로 끝났거나 이름 붙은 결과 줄을 하나도 남기지 않았으면 `FAIL 이름 (중단)`을 적는다. 그래서 `a && t_eq …`처럼 앞에서 끊겨도 실패가 셈에 들어간다.
- 끝에 `$T/results`를 세어 `통과 N · 실패 M · 건너뜀 K`를 찍고, M > 0이면 종료 1.
- 시험 묶음은 함수 `sec_entrypoint` · `sec_bridge_docker` · `sec_image_files`로 나눈다.

가짜 `python`(`$T/bin/python`):
- 부를 때마다 `ARGV: <인자들>`과 `DSN=<IPONIC_DB_DSN> URL=<IPONIC_WEB_URL>` 두 줄을 `$T/python.log`에 남긴다.
- 둘째 인자가 `service_bridge.tools.check_db`이면 다음 차례로 끝난다: `IPONIC_DB_DSN`이 `$FAKE_CHECK_FAIL_DSN`과 같으면 1. `FAKE_CHECK_SLEEP`이 있으면 자기 PID와 `/proc/self/status`의 `SigIgn` 값을 `$T/check.pid` · `$T/check.sigign`에 쓰고 그 초만큼 잔다. 그 밖에는 `${FAKE_CHECK_RC:-0}`.
- 신호 시험은 `$T/bin/sigrun`으로 띄운다. 이것은 INT · QUIT · TERM을 기본 처리로 되돌리고 `os.setsid()`한 뒤 인자를 `exec`하는 세 줄 python이다. 시험 셸의 `&`가 물려주는 SIGINT 무시를 지우려는 것이다. 끝나기를 기다릴 때는 늘 `timeout 30 tail --pid=<pid> -f /dev/null`로 시간 제한을 둔다.
- 시험은 `$T/python.log` 전체를 기대 글과 비교한다. 예상 밖 호출이 한 줄이라도 있으면 실패다.

```bash
# ep_parse_domain
t_eq "도메인 43"          43 "$(ep_call ep_parse_domain 43)"
t_eq "도메인 06은 6"       6 "$(ep_call ep_parse_domain 06)"
t_eq "도메인 0043은 43"   43 "$(ep_call ep_parse_domain 0043)"
t_eq "도메인 0 · 0000"    "0 0" "$(ep_call ep_parse_domain 0) $(ep_call ep_parse_domain 0000)"
t_eq "도메인 101 경계"   101 "$(ep_call ep_parse_domain 101)"
for bad in 102 abc "" -1 " 43" 99999999999999999999; do t_rc "도메인 '$bad' 거절" 1 ep_call ep_parse_domain "$bad"; done

# ep_check_net
t_eq "local 43 → EP_DOMAIN" 43 "$(IPONIC_NET=local IPONIC_MY_DOMAIN=43 ep_call eval 'ep_check_net && echo "$EP_DOMAIN"')"
for d in 6 06 0006 102 abc ""; do t_rc "local 도메인 '$d' 거절" 1 env IPONIC_NET=local IPONIC_MY_DOMAIN="$d" ep_call ep_check_net; done
t_rc "local 도메인 0 통과"     0 env IPONIC_NET=local IPONIC_MY_DOMAIN=0000 ep_call ep_check_net
t_rc "real 도메인 없음 통과"   0 env IPONIC_NET=real ep_call ep_check_net
t_rc "real 도메인 6 통과"      0 env IPONIC_NET=real IPONIC_FLEET_DOMAIN_ID=6 ep_call ep_check_net
t_rc "real 도메인 abc 거절"    1 env IPONIC_NET=real IPONIC_FLEET_DOMAIN_ID=abc ep_call ep_check_net
t_rc "IPONIC_NET 없음 거절"    1 ep_call ep_check_net
t_rc "IPONIC_NET=lan 거절"     1 env IPONIC_NET=lan ep_call ep_check_net

# ep_check_mode
t_rc "NORMAL 통과"                 0 env IPONIC_MODE=NORMAL ep_call ep_check_mode
t_rc "test(소문자) 거절"           1 env IPONIC_MODE=test ep_call ep_check_mode
t_rc "TEST인데 시험 DSN 없음 거절" 1 env IPONIC_MODE=TEST ep_call ep_check_mode
t_rc "TEST + 시험 DSN 통과"        0 env IPONIC_MODE=TEST IPONIC_DB_DSN_TEST=service=ifp_mode_test ep_call ep_check_mode

# ep_check_dsn — 값을 찍지 않음
out=$(IPONIC_DB_DSN='postgresql://u:x@127.0.0.1/db' ep_call ep_check_dsn 2>&1); rc=$?
t_eq "URI DSN 거절" 1 "$rc"; t_lacks "URI 값 안 찍음" "u:x@" "$out"; t_has "문구" "service=이름 꼴만 받습니다" "$out"
out=$(IPONIC_DB_DSN=service=ifp_test IPONIC_DB_DSN_TEST='host=h password=x' ep_call ep_check_dsn 2>&1)
t_lacks "키워드 DSN 값 안 찍음" "password=x" "$out"
t_rc "service=ifp test(빈칸) 거절" 1 env IPONIC_DB_DSN='service=ifp test' ep_call ep_check_dsn
t_rc "DSN 없음 거절"               1 ep_call ep_check_dsn
t_rc "두 service DSN 통과"         0 env IPONIC_DB_DSN=service=ifp_test IPONIC_DB_DSN_TEST=service=ifp_mode_test ep_call ep_check_dsn

# ep_check_args
t_rc "인자 없음(브리지)"     0 env IPONIC_NET=local ep_call ep_check_args
t_rc "local tool setup_db"   0 env IPONIC_NET=local ep_call ep_check_args tool setup_db
t_rc "real setup_db 거절"    1 env IPONIC_NET=real  ep_call ep_check_args tool setup_db
for n in fake_fleet board_trips_stub clone_test_db common seed ../order ""; do t_rc "tool '$n' 거절" 1 env IPONIC_NET=local ep_call ep_check_args tool "$n"; done
t_has "받는 이름을 보임" "switch_roundtrip" "$(IPONIC_NET=local ep_call ep_check_args tool fake_fleet 2>&1)"
t_rc "첫 인자 bash 거절" 1 env IPONIC_NET=local ep_call ep_check_args bash

# ep_net_assign
t_eq "local 43" $'FLEET_DOMAIN_ID=43\nFLEET_LOCAL=1' "$(IPONIC_NET=local EP_DOMAIN=43 ep_call ep_net_assign)"
t_eq "real 값 없음 → 아무것도" "" "$(IPONIC_NET=real EP_DOMAIN= ep_call ep_net_assign)"
t_eq "real FLEET_DS만" "FLEET_DS=10.0.0.5:11811;10.0.0.6:11811" "$(IPONIC_NET=real EP_DOMAIN= IPONIC_FLEET_DS='10.0.0.5:11811;10.0.0.6:11811' ep_call ep_net_assign)"
t_eq "real 도메인 07 → 7" "FLEET_DOMAIN_ID=7" "$(IPONIC_NET=real IPONIC_FLEET_DOMAIN_ID=07 ep_call eval 'ep_check_net && ep_net_assign')"

# ep_source_net — 진짜 net_ds.sh (/opt/ros/jazzy/setup.bash가 없으면 t_skip)
#   local 43 → ROS_DOMAIN_ID=43, ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST, ROS_DISCOVERY_SERVER 없음
#   real 값 없음 → ROS_DOMAIN_ID=6, ROS_DISCOVERY_SERVER=192.168.0.252:11811
#   real IPONIC_FLEET_DOMAIN_ID=43, FLEET_DS 없음 → 종료 1 (net_ds.sh 규칙)
#   각 경우 ep_call eval 'ep_check_net && ep_source_net "$ROOT/tools/net/net_ds.sh" && echo "$ROS_DOMAIN_ID|$ROS_AUTOMATIC_DISCOVERY_RANGE|${ROS_DISCOVERY_SERVER:-}"'

# ep_contract_version · ep_banner
printf 'version: "1.10"   # 따옴표 필수: …\n' > "$T/contract.yaml"
t_eq "contract 판"  1.10 "$(ep_call ep_contract_version "$T/contract.yaml")"
t_eq "contract 없음" "?" "$(ep_call ep_contract_version "$T/none.yaml")"
t_eq "알림 local" "[bridge · local] 도메인 43, 서버 '없음', 모드 NORMAL, 시험 DB 없음, contract 1.10, 커밋 36e6848" \
  "$(IPONIC_NET=local ROS_DOMAIN_ID=43 IPONIC_MODE=NORMAL IPONIC_GIT_REV=36e6848 ep_call ep_banner "$T/contract.yaml")"
t_eq "알림 real" "[bridge · real] 실물 망 도메인 6, 서버 '192.168.0.252:11811', 모드 NORMAL, 시험 DB 있음, contract 1.10, 커밋 36e6848" \
  "$(IPONIC_NET=real ROS_DOMAIN_ID=6 ROS_DISCOVERY_SERVER=192.168.0.252:11811 IPONIC_MODE=NORMAL IPONIC_DB_DSN_TEST=service=ifp_mode_test IPONIC_GIT_REV=36e6848 ep_call ep_banner "$T/contract.yaml")"
t_has "커밋 없으면 unknown" "커밋 unknown" "$(IPONIC_NET=local ROS_DOMAIN_ID=43 IPONIC_MODE=NORMAL ep_call ep_banner "$T/contract.yaml")"

# ep_web_url
t_eq "0.0.0.0:18080" http://127.0.0.1:18080 "$(IPONIC_WEB_HOST=0.0.0.0 IPONIC_WEB_PORT=18080 ep_call ep_web_url)"
t_eq "빈 주소"        http://127.0.0.1:18080 "$(IPONIC_WEB_HOST= IPONIC_WEB_PORT=18080 ep_call ep_web_url)"
t_eq "PC 주소"        http://192.168.0.148:18080 "$(IPONIC_WEB_HOST=192.168.0.148 IPONIC_WEB_PORT=18080 ep_call ep_web_url)"

# ep_run_tool (가짜 python, IPONIC_WEB_HOST=0.0.0.0 IPONIC_WEB_PORT=18080, python.log 전체 비교)
#   order --account 1                → "ARGV: -m service_bridge.tools.order --url http://127.0.0.1:18080 --account 1"
#   order --url http://h:9 --account 1 → 넣은 --url이 앞, 사용자 --url이 뒤
#   ws_watch --admin · switch_roundtrip --account 1 → 같은 --url 넣기
#   abort_trip --account 3           → ARGV에 --url 없음, "URL=http://127.0.0.1:18080"
#   check_db                         → "ARGV: -m service_bridge.tools.check_db" (넣는 것 없음)

# ep_run_bridge (가짜 python, 실행 폴더 $T/cwd, 그 안에 파일 'a:=zz' · 'b:=xy'를 만들어 둠)
#   NORMAL, IPONIC_BRIDGE_ARGS='-p estop_url:=http://127.0.0.1:18199/estop -p a:=* -p b:=x?'
#     → 줄: ARGV: -m service_bridge.tools.check_db --wait 15
#     → 줄: ARGV: -m service_bridge.main --ros-args -p mode:=NORMAL -p comm_log_dir:=/run/iponic_logs/comm -p estop_url:=http://127.0.0.1:18199/estop -p a:=* -p b:=x?
#       (a:=* · b:=x?가 a:=zz · b:=xy로 바뀌지 않음)
#   TEST + IPONIC_DB_DSN_TEST=service=ifp_mode_test → check_db 두 번, 둘째 줄 DSN=service=ifp_mode_test, 그 뒤 main
#   TEST + FAKE_CHECK_FAIL_DSN=service=ifp_mode_test → 둘째 check_db만 실패, 종료 1, main 줄 없음
#   FAKE_CHECK_RC=1 → 종료 1, main 줄 없음
#   신호 전달: FAKE_CHECK_SLEEP=30으로 sigrun ep_call ep_run_bridge를 뒤에서 띄우고 $T/check.pid가 생긴 뒤 그 프로세스에 TERM을 보냄
#     → 3초 안에 끝남(시간 제한 30초), 종료 143, check.pid의 프로세스가 없음(kill -0 실패). INT도 같은 방법으로 130
#     → check.sigign의 SIGINT 비트(0x2)가 0 (자식이 SIGINT를 무시한 채 시작하지 않음)
#   자식이 TERM을 무시함(FAKE_CHECK_IGNORE_TERM=1) → 10초 뒤 KILL, 종료 143, 프로세스 없음

# 실행 비트
t_rc "entrypoint 실행 비트" 0 test -x "$ROOT/docker/bridge/entrypoint.sh"
```

- [ ] **Step 2: 시험이 실패하는지 본다**

Run: `bash docker/bridge/test_bridge_docker.sh`
Expected: `entrypoint.sh`가 없어 `ep_call`이 99로 끝나고 `FAIL … (source 실패)`가 줄줄이 나온다. 종료 1.

- [ ] **Step 3: `docker/bridge/entrypoint.sh`를 쓴다**

- `#!/bin/bash`. 머리 주석에 이 파일의 local/real 검사와 source 순서는 `tools/run/pane_env.sh` 12 ~ 46줄을 옮긴 것이라 그 파일이 바뀌면 함께 본다고 적는다.
- source 구간에서는 `set -u`를 쓰지 않는다(ROS `setup.bash`가 멈춤). source마다 뒤에 `|| exit 1`을 둔다.
- 함수와 상수는 위 Interfaces 그대로 둔다. 맨 끝에 `if [ "${BASH_SOURCE[0]}" = "$0" ]; then ep_main "$@"; fi`.
- `ep_parse_domain`: Global Constraints의 정수 바꾸기 그대로.
- `IPONIC_BRIDGE_ARGS` 나누기: `set -f` 아래에서 `read -r -a`로 빈칸 기준으로 배열에 넣고 `"${arr[@]}"`로 넘긴다. 빈 값이면 아무것도 붙이지 않는다. 빈칸이 든 값은 넘기지 못한다(설계 4.5 5단계).
- `ep_wait_child`: `( trap - INT QUIT TERM; exec "$@" ) & child=$!`, `trap '…' INT TERM`, `wait "$child"`. 신호를 받으면 `kill -s <신호> "$child"`, `kill -0`으로 최대 10초 살펴본 뒤 살아 있으면 `kill -KILL`, `wait "$child"`, `exit 130|143`. bash는 신호를 trap했을 때만 `wait` 중에 곧바로 깨어나므로 이 꼴로 둔다. 가짜 python에 `FAKE_CHECK_IGNORE_TERM`(TERM을 무시)을 더해 KILL 경로를 시험한다.
- `ep_source_net`의 `FLEET_*` 값은 `export`한다. 컨테이너 프로세스 하나라 남아도 해가 없다.
- 설계가 문구를 정하지 않은 알림(P-9):
  - `IPONIC_NET은 local · real 중 하나여야 합니다`
  - `IPONIC_MY_DOMAIN은 0 ~ 101의 정수이고 6이 아니어야 합니다(지금 값: <값>)`
  - `FLEET_DOMAIN_ID는 0 ~ 101의 정수여야 합니다(지금 값: <값>)`
  - `IPONIC_MODE는 NORMAL · TEST 중 하나여야 합니다`
  - `IPONIC_MODE=TEST는 IPONIC_DB_DSN_TEST(시험 DB)가 있어야 합니다. 없으면 운영 DB를 시험 모드로 엽니다`
  - `실물 망(real)에서는 setup_db를 받지 않습니다(운영 DB ifp_test가 _test 검사를 통과함)`
  - `받는 도구: <EP_TOOLS>`
- `chmod 755 docker/bridge/entrypoint.sh docker/bridge/test_bridge_docker.sh`.

- [ ] **Step 4: 시험이 통과하는지 본다**

Run: `bash -n docker/bridge/entrypoint.sh && bash -n docker/bridge/test_bridge_docker.sh && bash docker/bridge/test_bridge_docker.sh`
Expected: 마지막 줄 `통과 N · 실패 0 · 건너뜀 0`(이 PC는 `/opt/ros/jazzy`가 있음). 종료 0.

- [ ] **Step 5: 커밋**

```bash
git add docker/bridge/entrypoint.sh docker/bridge/test_bridge_docker.sh
git commit -m "feat(bridge-docker): entrypoint — 망 · 모드 · DSN · 도구 검사와 브리지 · 도구 실행

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: `bridge_docker.sh` — 호스트 명령 하나

**Files:**
- Create: `tools/run/bridge_docker.sh`
- Modify: `docker/bridge/test_bridge_docker.sh` (`sec_bridge_docker` 묶음 더함)

**Interfaces:**
- Consumes: Task 1의 실행 모양(인자 없음 = 브리지, `tool <이름> …`). 검사 대부분은 entrypoint가 다시 하므로, 이 스크립트는 설계 4.6에 적힌 것과 웹 포트 범위만 검사한다.
- Produces (Task 4 README · Task 6이 씀):
  - 명령: `bridge_docker.sh <local|real> up [-d]`, `bridge_docker.sh [local|real] down`, `bridge_docker.sh [local|real] logs [-f]`, `bridge_docker.sh <local|real> tool <이름> [인자…]`. 알림은 표준 오류에 `bridge_docker.sh: ` 머리를 붙인다. 실패 · 취소는 종료 1.
  - compose 부르기: `docker compose -p iponic-bridge -f <뿌리>/docker/bridge/compose.yaml …`
    - `up --build [-d]`
    - `run --rm --build bridge tool <이름> …`
    - `down --remove-orphans`
    - `logs [-f]`(이것만 `exec`)
  - `up` · `tool`은 compose를 `bd_wait_child`로 부른다. 끝나면 자기 접속 폴더를 지운다. 단 `up -d`가 성공하면 폴더를 남기고, 그 전에 돌던 컨테이너가 쓰던 다른 폴더가 있으면 그 폴더를 지운다.
  - 폴더 지우기 조건(P-15): 모든 경우(`down`, 기동 실패, 신호 종료, 포그라운드 `up` · `tool`이 끝남)에 `bd_pg_dir_in_use PATH`가 "쓰는 컨테이너 없음"일 때만 지운다. `down`은 그 앞에 compose down이 성공(0)해야 한다. 조건이 맞지 않으면 지우지 않고 `접속 폴더를 쓰는 컨테이너가 아직 있어 남겨 둡니다: <경로>. bridge_docker.sh down으로 끈 뒤 다시 지웁니다`를 알린다.
  - 내보내는 값:
    - 모든 명령: `IPONIC_UID=$(id -u)`, `IPONIC_GID=$(id -g)`.
    - `up` · `tool`: `IPONIC_PG_DIR=<이번 호출의 폴더>`, `IPONIC_NET`, `IPONIC_GIT_REV`, 검사한 `IPONIC_WEB_PORT`(없으면 `8000`). `real`에서만 `IPONIC_FLEET_DS=${FLEET_DS:-}` · `IPONIC_FLEET_DOMAIN_ID=${FLEET_DOMAIN_ID:-}`, `local`에서는 이 둘을 빈 값으로.
    - `down` · `logs`: `IPONIC_PG_DIR=/nonexistent`.
  - 원본 접속 파일: `BD_PGSERVICE_SRC=${PGSERVICEFILE:-$HOME/.pg_service.conf}`, `BD_PGPASS_SRC=${PGPASSFILE:-$HOME/.pgpass}`(P-3).
  - 함수:
    - `bd_root`: `readlink -f` 기준으로 저장소 뿌리.
    - `bd_parse_args "$@"`: 전역 `BD_NET` · `BD_CMD` · `BD_DETACH` · `BD_FOLLOW` · 배열 `BD_ARGS`를 정한다. 틀리면 쓰는 법을 보이고 1.
    - `bd_check_docker`.
    - `bd_dsn_service VALUE` → service 이름.
    - `bd_pg_section FILE NAME` → 그 섹션의 머리 줄과 키 줄. 없으면 1.
    - `bd_section_value TEXT KEY`.
    - `bd_pgpass_for_port FILE PORT` → 포트 칸(둘째 칸)이 같은 줄. 주석 줄 · `*` 포트 줄은 뺀다.
    - `bd_preflight`: 전역 `BD_SERVICE` · `BD_SERVICE_TEST`를 정하고 `~/iponic_logs/comm`을 만든다.
    - `bd_make_pg_dir` → 새 폴더 경로 출력(아래 Step 3).
    - `bd_pg_dir_ok PATH`: `${XDG_RUNTIME_DIR:-/tmp}/iponic-bridge-<uid>.` 로 시작하고, 링크가 아닌 폴더이고, 주인이 내 uid이고, 권한이 700일 때만 0.
    - `bd_remove_pg_dir PATH`: `bd_pg_dir_ok`일 때만 지운다. 아니면 건드리지 않고 1.
    - `bd_running_pg_dir` → `docker inspect -f '{{range .Mounts}}{{if eq .Destination "/run/pg"}}{{.Source}}{{end}}{{end}}' iponic-bridge-bridge-1`. 컨테이너가 없으면 빈 값.
    - `bd_pg_dir_in_use PATH`: `docker ps -q --filter label=com.docker.compose.project=iponic-bridge`로 돌고 있는 컨테이너(`run` 포함)를 모두 구하고, 각각의 `/run/pg` 마운트 원본(`docker inspect -f '{{range .Mounts}}{{if eq .Destination "/run/pg"}}{{.Source}}{{end}}{{end}}' <id…>`)이 PATH와 같은 것이 있으면 0(쓰는 중). 없으면 1. `docker ps`가 실패하면 쓰는 중으로 본다(지우지 않는 쪽).
    - `bd_check_port_value PORT`: 값 검사만(`up` · `tool` 공통).
    - `bd_check_port_free PORT`: `ss` 점유 검사(`up`만).
    - `bd_is_tty`: `[ -t 0 ]`. 시험이 다시 정의한다.
    - `bd_confirm_real`.
    - `bd_confirm_setup_db PG_DIR SERVICE`: DB 이름 · 포트를 원본이 아니라 **이번 호출의 복사본** `PG_DIR/pg_service.conf`에서 읽는다. 컨테이너의 `setup_db`도 같은 복사본을 읽으므로 확인한 DB와 지우는 DB가 같다. 첫 줄에 `접속 설정: <BD_PGSERVICE_SRC> [<SERVICE>]`를 보인다.
    - `bd_git_rev ROOT` → 짧은 해시. 이미지 입력 경로(P-10)에 바뀜 · 새 파일이 있으면 `+dirty`를 붙인다.
    - `bd_wait_child CMD…`: `( trap - INT QUIT TERM; exec "$@" ) &`로 띄우고 `wait`한다(P-18). 비대화형 bash의 `cmd &`는 자식이 SIGINT를 무시한 채 시작해 터미널 Ctrl+C가 compose에 닿지 않으므로, 하위 셸에서 신호 처리를 기본으로 되돌린다. 그래도 compose는 같은 프로세스 그룹에 남아 터미널 Ctrl+C를 직접 받는다. 그래서 INT는 전달하지 않고 자식이 끝나기를 기다린다(두 번 받으면 compose가 강제 종료함). TERM · HUP은 자식에게 TERM을 한 번 보낸다. 신호 뒤 기다림은 최대 30초(끄기 유예 15초 + 여유)로 두고, 넘으면 compose CLI에 `kill -KILL`한 뒤 `bridge_docker.sh down`으로 끄라고 알린다. 자식의 종료 코드를 돌려주고, 신호로 끝났으면 위 폴더 지우기 조건을 따른 뒤 130 · 143으로 끝낸다.
    - `bd_compose ARGS…`.
    - `bd_main "$@"`.

- [ ] **Step 1: 시험을 쓴다** (`sec_bridge_docker`, 함수는 `bd_call`로 부름)

가짜 `docker`(`$T/bin/docker`):
- 받는 모양만 처리하고, 부를 때마다 `ARGS: $*`를 `$T/docker.log`에, `env | grep -E '^(IPONIC_|PG)' | sort`를 `$T/docker.env`에 남긴다.
- 받는 모양:
  - `info --format '{{.OperatingSystem}} | {{json .SecurityOptions}}'` → `$FAKE_DOCKER_INFO`(기본 `Ubuntu 24.04.5 LTS | ["name=apparmor","name=seccomp,profile=builtin"]`)를 찍고 `${FAKE_INFO_RC:-0}`으로 끝남.
  - `compose version` → `${FAKE_COMPOSE_RC:-0}`.
  - `inspect -f '{{range .Mounts}}…{{end}}' iponic-bridge-bridge-1` → `$FAKE_RUNNING_PG_DIR`를 찍음(없으면 종료 1).
  - `ps -q --filter label=com.docker.compose.project=iponic-bridge` → `$FAKE_PS_IDS`(빈 값이면 출력 없음)를 찍고 `${FAKE_PS_RC:-0}`.
  - `inspect -f '{{range .Mounts}}…{{end}}' <FAKE_PS_IDS의 id들>` → id마다 `$FAKE_INUSE_DIR`을 한 줄씩 찍음.
  - `compose -p iponic-bridge -f $ROOT/docker/bridge/compose.yaml <up|run|down|logs> …` → 받은 `IPONIC_PG_DIR`의 두 파일 내용을 `$T/pgdir.seen`에, 자기 `/proc/self/status`의 `SigIgn`을 `$T/compose.sigign`에 남긴다. `FAKE_COMPOSE_SLEEP`이 있으면 INT · TERM을 받을 때마다 신호 이름을 `$T/signals`에 한 줄씩 적으며 그 초만큼 기다린다(INT 한 번이면 정상 끝냄을 흉내 내 0으로 끝남. TERM이면 143으로 끝나되, `FAKE_COMPOSE_IGNORE_TERM=1`이면 TERM을 적기만 하고 계속 잠). 그 밖에는 `${FAKE_RUN_RC:-0}`. `down`은 `${FAKE_DOWN_RC:-0}`.
- 그 밖의 호출은 `UNEXPECTED: $*`를 로그에 쓰고 97로 끝난다.

가짜 `ss`: 인자가 정확히 `-ltnH` `sport = :$FAKE_SS_PORT`일 때만 `$FAKE_SS_OUT`를 찍고 `${FAKE_SS_RC:-0}`으로 끝난다. 아니면 97.

모의 파일:
- `$HOME/.pg_service.conf`: `[ifp_test]`(55432) · `[ifp_mode_test]`(55432) · `[ifp_test_admin]` · `[logdb]`(55433). 주석 · 빈 줄을 넣고, 마지막 섹션은 끝 줄 바꿈 없이.
- `$HOME/.pgpass`: `# 주석`, `127.0.0.1:55432:*:postgres:ordpw`, `127.0.0.1:55433:*:log_writer:logpw`, `127.0.0.1:55433:*:postgres:logpw`.

```bash
# bd_parse_args
#   "local up" → NET=local CMD=up DETACH=0 · "local up -d" → DETACH=1 · "down" · "real down" · "logs -f" → FOLLOW=1
#   "local tool order --account 1" → CMD=tool, BD_ARGS=(order --account 1)
#   거절(1): "up" · "tool order" · "local tool" · "foo" · "local up -x" · "" · "lan up"

# bd_dsn_service
t_eq "service 이름" ifp_test "$(bd_call bd_dsn_service service=ifp_test)"
out=$(bd_call bd_dsn_service 'postgresql://u:x@h/db' 2>&1); t_eq "URI 거절" 1 $?; t_lacks "값 안 찍음" "u:x@" "$out"

# bd_pg_section — 정확한 섹션만
sec=$(bd_call bd_pg_section "$HOME/.pg_service.conf" ifp_test)
t_has "ifp_test 머리" "[ifp_test]" "$sec"; t_lacks "admin 안 섞임" "ifp_test_admin" "$sec"; t_lacks "다음 섹션 안 섞임" "55433" "$sec"
t_eq "dbname" ifp_test "$(bd_call bd_section_value "$sec" dbname)"; t_eq "port" 55432 "$(bd_call bd_section_value "$sec" port)"
t_has "끝 줄 바꿈 없는 마지막 섹션" "[logdb]" "$(bd_call bd_pg_section "$HOME/.pg_service.conf" logdb)"
t_rc "없는 섹션" 1 bd_call bd_pg_section "$HOME/.pg_service.conf" nope

# bd_pgpass_for_port
t_eq "55432 줄만" "127.0.0.1:55432:*:postgres:ordpw" "$(bd_call bd_pgpass_for_port "$HOME/.pgpass" 55432)"

# bd_make_pg_dir (IPONIC_DB_DSN=service=ifp_test, IPONIC_DB_DSN_TEST=service=ifp_mode_test)
#   두 번 부르면 서로 다른 폴더, 둘 다 $XDG_RUNTIME_DIR/iponic-bridge-<uid>. 로 시작
#   폴더 700 · 주인 내 uid · 링크 아님, 두 파일 600 (stat -c '%a %u')
#   pg_service.conf: [ifp_test] · [ifp_mode_test]만, ifp_test_admin · logdb 없음
#   pgpass: 55432 줄 한 번만(두 섹션이 같은 포트여도), "logpw" 없음
#   DSN_TEST가 DSN과 같은 service면 섹션 하나
#   DSN_TEST=service=nope → 1, "~/.pg_service.conf에 [nope] 섹션이 없습니다", 만든 폴더가 남지 않음
#   XDG_RUNTIME_DIR이 쓸 수 없는 폴더(chmod 500) → 1, 알림, compose 부름 없음
#   PGSERVICEFILE=$T/other.conf · PGPASSFILE=$T/other.pgpass를 주면 그 파일에서 뽑음

# bd_pg_dir_ok · bd_remove_pg_dir
#   bd_make_pg_dir로 만든 폴더 → 0, 지워짐
#   $HOME(무늬 밖) → 1, 남음
#   무늬에 맞지만 링크인 경로(ln -s "$HOME" "$XDG_RUNTIME_DIR/iponic-bridge-<uid>.evil") → 1, 링크 대상 $HOME이 그대로
#   무늬에 맞지만 755인 폴더 → 1

# bd_preflight 문구
#   ~/.pgpass 없음 → "처음 한 번 bash tools/db/setup_db_secrets.sh를 돌리세요"
#   IPONIC_DB_DSN 없음 → "export IPONIC_DB_DSN=service=ifp_test를 ~/.bashrc에 넣고 새 터미널을 여세요"
#   IPONIC_DB_DSN=postgresql://u:x@h/db → "service=이름 꼴만 받습니다", 출력에 "u:x@" 없음
#   local + IPONIC_MY_DOMAIN 없음 → "개인 도메인 번호(6 아님, 팀 안에서 겹치지 않게, 예 41 ~ 49)를 export하세요"
#   real + IPONIC_MY_DOMAIN 없음 → 통과
#   통과하면 $HOME/iponic_logs/comm 이 생김

# bd_check_docker
#   FAKE_INFO_RC=1 → "sudo usermod -aG docker $USER 뒤 다시 로그인"
#   FAKE_COMPOSE_RC=1 → "docker-compose-v2 또는 docker-compose-plugin 설치"
#   FAKE_DOCKER_INFO='Docker Desktop | []' → "Linux Docker Engine(rootful)에서만"
#   FAKE_DOCKER_INFO='Ubuntu | ["name=rootless"]' → 같은 문구
#   기본값 → 0

# bd_check_port_value
#   80a · 0 · 65536 · 08080 · "" → 1, "IPONIC_WEB_PORT는 1 ~ 65535의 숫자여야 합니다"
#   1 · 18080 · 65535 → 0
# bd_check_port_free (가짜 ss, FAKE_SS_PORT=같은 값)
#   18080, FAKE_SS_OUT='LISTEN 0 2048 0.0.0.0:18080 0.0.0.0:*' → 1, "웹 포트 18080이 이미 쓰이고 있습니다. 호스트 브리지(tmuxp)가 떠 있으면 tools/run/stop_1cha.sh <세션>으로, 컨테이너면 bridge_docker.sh down으로 먼저 끄세요"
#   18080, FAKE_SS_OUT='' → 0
#   18080, FAKE_SS_RC=1, 출력 없음 → 1, "웹 포트를 확인하지 못했습니다(ss 실패)"

# bd_pg_dir_in_use
#   FAKE_PS_IDS='a1 b2', FAKE_INUSE_DIR=<폴더> → 0(쓰는 중)
#   FAKE_PS_IDS='' → 1 · FAKE_INUSE_DIR=<다른 폴더> → 1
#   FAKE_PS_RC=1 → 0(쓰는 중으로 봄)

# bd_confirm_real
#   </dev/null (터미널 아님) → 1, "터미널에서만 물을 수 있어 켜지 않습니다"
#   bd_is_tty(){ return 0; } + 입력 y → 0 · Y → 0 · n → 1 · 빈 입력 → 1 · " y" → 1
#   FLEET_DS 없음 → 질문에 "서버 net_ds.sh 기본 192.168.0.252", FLEET_DS=10.0.0.5:11811 → "서버 10.0.0.5:11811"
#   질문 둘째 줄이 Global Constraints 글과 같음

# bd_confirm_setup_db (bd_make_pg_dir로 만든 복사본)
#   tty + "ifp_test" → 0 · "ifp" → 1과 "취소했습니다" · 빈 입력 → 1 · 터미널 아님 → 1과 "터미널에서만 물을 수 있어 진행하지 않습니다"
#   첫 줄 "접속 설정: $HOME/.pg_service.conf [ifp_test]", 다음 줄 "DB ifp_test(포트 55432)를 지우고 새로 만듭니다. 주문 · 재고 기록이 모두 사라집니다."
#   복사본을 만든 뒤 원본의 [ifp_test] dbname을 other_test로 바꿔도, 질문 · 비교는 복사본의 ifp_test로 함
#   섹션에 dbname이 없음 → 묻지 않고 1, "DB 이름을 찾지 못해 멈춥니다"

# bd_git_rev — 임시 git 저장소($T/repo, git -c user.name=t -c user.email=t@t commit)
#   깨끗함 → ^[0-9a-f]{7,}$
#   docker/bridge/README.md만 고침 → +dirty 없음
#   docker/bridge/test_bridge_docker.sh만 고침 → +dirty 없음
#   docker/bridge/entrypoint.sh 고침 → +dirty
#   pc/service_bridge/새파일.py 추가(추적 안 됨) → +dirty

# bd_main 끝까지 (가짜 docker · ss, IPONIC_DB_DSN=service=ifp_test, IPONIC_MY_DOMAIN=43, IPONIC_WEB_PORT=18080, FAKE_SS_PORT=18080)
#   docker.log 전체를 기대 글과 비교 (info · compose version · inspect · compose 줄 순서까지)
#   local up      → "compose -p iponic-bridge -f $ROOT/docker/bridge/compose.yaml up --build"
#                   docker.env에 IPONIC_UID=$(id -u), IPONIC_GID=$(id -g), IPONIC_NET=local, IPONIC_WEB_PORT=18080, IPONIC_PG_DIR=<무늬에 맞는 폴더>
#                   FLEET_DS=10.0.0.5:11811을 줘도 IPONIC_FLEET_DS 값이 빔
#                   끝난 뒤 그 폴더가 지워짐, pgdir.seen에 55432 줄 · [ifp_test]가 있음
#   local up -d   → "up --build -d", 폴더가 남음. FAKE_RUNNING_PG_DIR=<앞서 만든 다른 무늬 폴더>면 그 폴더는 지워짐
#   local up -d, FAKE_RUN_RC=1 → 종료 1, 새 폴더가 지워짐
#   real up </dev/null · real up -d </dev/null → compose 부름 없음, 종료 1, 남은 폴더 없음
#   real up (tty, y, FLEET_DS=10.0.0.5:11811 FLEET_DOMAIN_ID=6) → IPONIC_FLEET_DS=10.0.0.5:11811, IPONIC_FLEET_DOMAIN_ID=6
#   down (IPONIC_DB_DSN 없음, FAKE_RUNNING_PG_DIR=<무늬 폴더>, FAKE_PS_IDS='') → inspect 뒤 "down --remove-orphans", 그 폴더 지워짐, IPONIC_PG_DIR=/nonexistent
#   down, FAKE_DOWN_RC=1 → 종료 1, 폴더 남음
#   down, 성공했지만 FAKE_PS_IDS='r1' · FAKE_INUSE_DIR=<그 폴더>(남은 run 컨테이너) → 폴더 남음, "남겨 둡니다" 알림
#   down (FAKE_RUNNING_PG_DIR=$HOME) → $HOME 그대로, 종료 0
#   down (컨테이너 없음) → 종료 0
#   local up -d, FAKE_RUN_RC=1, 그러나 FAKE_PS_IDS · FAKE_INUSE_DIR가 새 폴더를 가리킴 → 종료 1, 새 폴더 남음
#   logs -f (IPONIC_DB_DSN 없음) → "logs -f"
#   local tool order --account 1 → "run --rm --build bridge tool order --account 1", 끝난 뒤 폴더 지워짐
#   local tool order, FAKE_RUN_RC=3 → 종료 3
#   local tool setup_db </dev/null → compose 부름 없음
#   local tool setup_db (tty, "ifp_test") → compose run 부름, pgdir.seen이 질문 때 읽은 복사본과 같음
#   real tool setup_db → 묻지 않고 compose run 부름(거절은 entrypoint가 함)
#   FAKE_SS_OUT이 있는 local up → compose 부름 없음
#   FAKE_SS_OUT이 있는 local tool ws_watch → ss 부름 없음(ss가 불리면 가짜 ss가 97), compose run 부름(점유는 tool을 막지 않음)
#   IPONIC_WEB_PORT=80a인 local tool order → compose 부름 없음, 값 문구
#   신호: FAKE_COMPOSE_SLEEP=30으로 sigrun bd_call bd_main local tool order 를 띄움(시간 제한 30초로 기다림)
#     - compose.sigign의 SIGINT 비트(0x2)가 0 (compose가 SIGINT를 무시한 채 시작하지 않음)
#     - bridge_docker.sh 프로세스에만 TERM → signals에 TERM 한 번, 종료 143, 폴더 지워짐(FAKE_PS_IDS='')
#     - 세션 프로세스 그룹에 INT(kill -INT -- -<pgid>) → signals에 INT 한 번만(두 번 아님), 종료 130, 폴더 지워짐
#     - TERM을 받은 가짜 compose가 계속 잠(FAKE_COMPOSE_IGNORE_TERM=1) → 30초 안에 KILL, "bridge_docker.sh down" 알림
#   비밀: docker.log · docker.env 어디에도 "ordpw" · "logpw" 없음
#   심볼릭 링크($T/link/bridge_docker.sh → 진짜 파일)를 cd / 에서 부름 → -f $ROOT/docker/bridge/compose.yaml
```

- [ ] **Step 2: 시험이 실패하는지 본다**

Run: `bash docker/bridge/test_bridge_docker.sh`
Expected: `bridge_docker.sh`가 없어 `bd_call`이 99로 끝나고 `sec_bridge_docker`가 실패한다. `sec_entrypoint`는 그대로 통과. 종료 1.

- [ ] **Step 3: `tools/run/bridge_docker.sh`를 쓴다**

- `#!/usr/bin/env bash`, 맨 위 `umask 077`. `set -uo pipefail`은 `bd_main` 안에서 건다(source만 할 때 시험 셸을 바꾸지 않게).
- 맨 끝에 `if [ "${BASH_SOURCE[0]}" = "$0" ]; then bd_main "$@"; fi`.
- `bd_main` 순서:
  1. `bd_parse_args`
  2. `bd_check_docker`
  3. `IPONIC_UID` · `IPONIC_GID` 내보내기
  4. `down`: `old=$(bd_running_pg_dir)` → compose down → 그 종료 코드를 잡아 둠 → 코드가 0이고 `old`가 있고 `bd_pg_dir_in_use "$old"`가 1일 때만 `bd_remove_pg_dir "$old"` → 잡아 둔 코드로 끝남
  5. `logs`: `exec` compose logs
  6. `up` · `tool`:
     1. `bd_preflight`
     2. `bd_check_port_value`(공통)
     3. (`up`이면) `bd_check_port_free`
     4. (`real up`이면) `bd_confirm_real`
     5. `BD_PG_DIR=$(bd_make_pg_dir)`
     6. (`local tool setup_db`이면) `bd_confirm_setup_db "$BD_PG_DIR" "$BD_SERVICE"`
     7. 값 내보내기
     8. (`up -d`이면) `old=$(bd_running_pg_dir)`
     9. `bd_wait_child` compose
     10. 뒷정리(모두 `bd_pg_dir_in_use`가 1일 때만): 실패 · 신호 · 포그라운드 `up` · `tool`이면 `BD_PG_DIR`을 지운다. `up -d`가 성공했고 `old`가 있고 다르면 `old`를 지운다.
     11. compose의 종료 코드로 끝남
  - 5 ~ 6에서 멈추면(확인 취소 등) 컨테이너를 띄우기 전이므로 만든 폴더를 바로 지운다.
- `bd_make_pg_dir`:
  1. `d=$(mktemp -d "${XDG_RUNTIME_DIR:-/tmp}/iponic-bridge-$(id -u).XXXXXXXX")`
  2. `bd_pg_dir_ok "$d"`로 확인
  3. `pg_service.conf`에 `BD_SERVICE`(와 다르면 `BD_SERVICE_TEST`) 섹션을 쓴다.
  4. 두 섹션의 서로 다른 `port`마다 `bd_pgpass_for_port` 줄을 `pgpass`에 쓴다.
  5. 각 쓰기의 종료 코드와 `pg_service.conf`가 비지 않았음을 확인하고, `chmod 600`한다.
  6. 하나라도 실패하면 `d`를 지우고 1.
  - pgpass에 맞는 줄이 없으면 빈 파일로 둔다. 붙지 못하면 entrypoint의 `check_db`가 알린다.
- `docker info` 한 번에 `--format '{{.OperatingSystem}} | {{json .SecurityOptions}}'`로 데몬 확인과 Desktop · rootless 감지를 함께 한다.
- `bd_pg_section`은 `awk`로 머리 줄이 정확히 `[NAME]`인 줄부터 다음 `[` 줄 앞까지 뽑는다. 주석 · 빈 줄은 뺀다.
- `bd_confirm_setup_db`에서 `dbname` · `port` 중 하나라도 없으면 `~/.pg_service.conf의 [이름] 섹션에서 DB 이름을 찾지 못해 멈춥니다`를 알리고 묻지 않는다.
- `bd_git_rev` 경로(P-10): `interfaces/fleet_interfaces pc/fleet_core pc/service_bridge pc/requirements.txt tools/net/net_ds.sh design/db/order_db.sql design/db/order_db_extra.sql docker/bridge/Dockerfile docker/bridge/entrypoint.sh`. 이 경로에서 `git status --porcelain`이 비지 않으면 `+dirty`를 붙인다.
- 쓰는 법 문구: `쓰는 법: bridge_docker.sh <local|real> up [-d] | [local|real] down | [local|real] logs [-f] | <local|real> tool <이름> [인자…]`.
- `chmod 755 tools/run/bridge_docker.sh`.

- [ ] **Step 4: 시험이 통과하는지 본다**

Run: `bash -n tools/run/bridge_docker.sh && bash docker/bridge/test_bridge_docker.sh`
Expected: `통과 N · 실패 0`. 종료 0. 진짜 `~/.pgpass` · `~/.pg_service.conf`는 읽지 않았다(`HOME`이 임시 폴더).

- [ ] **Step 5: 기존 파일을 고치지 않았는지 본다**

Run: `git status --short tools/run`
Expected: `?? tools/run/bridge_docker.sh` 한 줄만.

- [ ] **Step 6: 커밋**

```bash
git add tools/run/bridge_docker.sh docker/bridge/test_bridge_docker.sh
git commit -m "feat(bridge-docker): bridge_docker.sh — docker · 값 · 웹 포트 검사, 확인 질문, 호출마다 혼자 쓰는 접속 폴더

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: 이미지 · compose · `.dockerignore`

**Files:**
- Create: `docker/bridge/Dockerfile`
- Create: `docker/bridge/compose.yaml`
- Create: `.dockerignore`
- Modify: `docker/bridge/test_bridge_docker.sh` (`sec_image_files` 묶음 더함)

**Interfaces:**
- Consumes: `docker/bridge/entrypoint.sh`(Task 1). Task 2의 보간 변수 `IPONIC_UID` · `IPONIC_GID` · `IPONIC_PG_DIR` · `IPONIC_GIT_REV`와 `docker compose -p iponic-bridge -f docker/bridge/compose.yaml`.
- Produces: 이미지 `iponic/bridge:dev`. 컨테이너 이름은 compose 기본 `iponic-bridge-bridge-1`이고, 라벨 `com.docker.compose.project=iponic-bridge`가 붙는다(Task 2 `bd_running_pg_dir`, Task 6이 씀).

- [ ] **Step 1: 시험을 쓴다** (`sec_image_files`)

```bash
# .dockerignore — 설계 4.2 목록 그대로 + 이름 차단 두 줄(P-20)을 끝에
t_eq ".dockerignore 목록" "$(cat <<'EOF'
*
!interfaces/fleet_interfaces
… (설계 4.2 코드 블록 19줄 그대로)
**/pg_service.conf
**/.pg_service.conf
**/postgres_password
EOF
)" "$(cat "$ROOT/.dockerignore")"

# Dockerfile 정적 검사
D="$ROOT/docker/bridge/Dockerfile"
t_rc   "바탕"          0 grep -qE '^FROM ros:jazzy-ros-base(@sha256:[0-9a-f]+)?$' "$D"
t_eq   "COPY . 금지"   "" "$(grep -E '^\s*(COPY|ADD)(\s+--\S+)*\s+\.\s' "$D")"
t_eq   "ADD 안 씀"     "" "$(grep -E '^\s*ADD\s' "$D")"
t_eq   "docker/bridge 통째 복사 안 함" "" "$(grep -E '^\s*COPY\s.*docker/bridge/?\s' "$D")"
t_has  "ENTRYPOINT JSON" 'ENTRYPOINT ["/opt/iponic/docker/bridge/entrypoint.sh"]' "$(cat "$D")"
t_has  "rosdep 범위"   "-t buildtool -t build -t exec" "$(cat "$D")"
t_has  "skip-keys"     '--skip-keys "rviz2 nav2_rviz_plugins python3-fastapi python3-uvicorn python3-websockets python3-httpx"' "$(cat "$D")"
t_has  "python3-venv"  "python3-venv" "$(cat "$D")"
t_has  "venv 위치"     "--system-site-packages /opt/venv" "$(cat "$D")"
t_has  "시험 의존 뺌"  "grep -vE '^(pytest|httpx)" "$(cat "$D")"
t_lacks "symlink 없음" "--symlink-install" "$(cat "$D")"
t_has  "IPONIC_REPO"   "IPONIC_REPO=/opt/iponic" "$(cat "$D")"
t_rc   "ARG가 빌드 뒤" 0 test "$(grep -n '^ARG IPONIC_GIT_REV' "$D" | cut -d: -f1)" -gt "$(grep -n 'colcon build' "$D" | tail -1 | cut -d: -f1)"

# compose config (진짜 docker CLI, 데몬 필요 없음. REAL_DOCKER가 없거나 compose가 없으면 t_skip)
#   env -i PATH="$PATH" HOME="$T/home" IPONIC_UID=1000 IPONIC_GID=1000 IPONIC_PG_DIR="$T/pg" ROS_DOMAIN_ID=99 \
#     "$REAL_DOCKER" compose -p iponic-bridge -f "$ROOT/docker/bridge/compose.yaml" config
#   → 종료 0이고 출력에 다음이 있음:
#     network_mode: host · ipc: host · init: true · user: 1000:1000 · stop_grace_period: 15s
#     image: iponic/bridge:dev · IPONIC_GIT_REV: unknown (build args)
#     PGSERVICEFILE: /run/pg/pg_service.conf · PGPASSFILE: /run/pg/pgpass · HOME: /tmp/home · ROS_LOG_DIR: /tmp/ros_log
#     IPONIC_MODE: NORMAL · IPONIC_WEB_HOST: 0.0.0.0 · IPONIC_WEB_PORT: "?8000"? (정규식)
#     target: /run/pg 와 read_only: true · target: /run/iponic_logs/comm
#   → 출력에 없음: restart: · depends_on · ROS_DOMAIN_ID
#   같은 명령에서 IPONIC_UID만 빼면 → 종료 ≠ 0
#   IPONIC_DB_DSN 없이(위와 같음) → 종료 0 (down · logs가 DSN 없이 되는 근거)
```

- [ ] **Step 2: 시험이 실패하는지 본다**

Run: `bash docker/bridge/test_bridge_docker.sh`
Expected: `sec_image_files`의 경우가 파일 없음으로 실패한다. 종료 1.

- [ ] **Step 3: 세 파일을 쓴다**

`.dockerignore`: 설계 4.2 코드 블록을 그대로 쓰고(주석 줄 포함), 끝에 `**/.pg_service.conf`와 `**/postgres_password` 두 줄을 더한다(P-20).

`Dockerfile` 층 차례(P-4. 결과는 설계 4.3의 `--packages-up-to service_bridge`와 같음):
1. `FROM ros:jazzy-ros-base`. `SHELL ["/bin/bash", "-c"]`. `WORKDIR /opt/iponic`.
2. `apt-get update` 뒤 `apt-get install -y --no-install-recommends python3-venv`. 같은 `RUN`에서 `/var/lib/apt/lists`를 지운다.
3. 세 패키지의 `package.xml`만 제 경로에 복사한다(`interfaces/fleet_interfaces/package.xml`, `pc/fleet_core/package.xml`, `pc/service_bridge/package.xml`). 그 뒤 `apt-get update && rosdep update --rosdistro jazzy && rosdep install …`(Global Constraints 명령, `--from-paths interfaces/fleet_interfaces pc/fleet_core pc/service_bridge`).
4. `COPY pc/requirements.txt`. 그다음 `grep -vE '^(pytest|httpx)([^A-Za-z0-9_.-]|$)' pc/requirements.txt > /tmp/req-image.txt && python3 -m venv --system-site-packages /opt/venv && /opt/venv/bin/pip install --no-cache-dir -r /tmp/req-image.txt`(P-19).
5. `COPY interfaces/fleet_interfaces` → `source /opt/ros/jazzy/setup.bash && colcon build --packages-select fleet_interfaces`.
6. `COPY pc/fleet_core` → 같은 방법으로 `fleet_core`(`install/setup.bash`도 source).
7. `COPY pc/service_bridge` → `service_bridge`.
8. `COPY tools/net/net_ds.sh`, `design/db/order_db.sql`, `design/db/order_db_extra.sql`, `docker/bridge/entrypoint.sh`를 제 경로에 하나씩 복사한다.
9. `ENV IPONIC_REPO=/opt/iponic PYTHONDONTWRITEBYTECODE=1`.
10. 맨 끝에 `ARG IPONIC_GIT_REV=unknown`, `ENV IPONIC_GIT_REV=$IPONIC_GIT_REV`, `ENTRYPOINT [...]`.

`USER`는 두지 않는다(compose가 호스트 uid로 돌림).

`compose.yaml`: 설계 4.4 초안을 그대로 쓴다. 주석은 줄 끝에 한국어로 남긴다.

- [ ] **Step 4: 시험이 통과하는지 본다**

Run: `bash docker/bridge/test_bridge_docker.sh`
Expected: `통과 N · 실패 0`. 이 PC에는 docker compose 2.40이 있으므로 compose config 경우는 건너뛰지 않는다.

- [ ] **Step 5: 커밋**

```bash
git add docker/bridge/Dockerfile docker/bridge/compose.yaml .dockerignore docker/bridge/test_bridge_docker.sh
git commit -m "feat(bridge-docker): 이미지 · compose · .dockerignore (host 망 · ipc host · 호스트 uid, 비밀은 붙이는 폴더로만)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: 팀원 안내 — README와 안내판

**Files:**
- Create: `docker/bridge/README.md`
- Modify: `pc/service_bridge/README.md` ("실행 · 시험" 절 첫 문단 뒤에 한 줄)
- Modify: `docs/개발_규칙.md` ("주문 처리(브리지) 개발 환경" 절 끝에 한 줄)
- Modify: `CLAUDE.md:24`, `AGENTS.md:24` (같은 줄)

**Interfaces:**
- Consumes: Task 1 ~ 3의 명령 · 변수 · 문구(Global Constraints).
- Produces: README 절 이름 `준비물` · `local 한 바퀴` · `real` · `도구` · `문제 해결`. 첫 화면은 첫 `## ` 앞이다. Task 6이 첫 빌드 시간 · 이미지 크기를 `준비물`에 채운다. 설계 검토 사항 번호는 우선 `Q-30`으로 적고, Task 5가 다시 센 번호로 맞춘다.

- [ ] **Step 1: 빠진 것을 찾는 검사를 먼저 돌린다** (RED)

검사 스크립트(이 단계와 Step 4에서 같이 씀, 빠진 수가 0이 아니면 종료 1):
```bash
R=docker/bridge/README.md; miss=0
need() { grep -qF -- "$2" <<<"$1" || { echo "빠짐($3): $2"; miss=$((miss+1)); }; }
all=$(cat "$R" 2>/dev/null); first=$(awk 'NR>1 && /^## /{exit} {print}' "$R" 2>/dev/null)
realsec=$(awk '/^## /{p=($0 ~ /^## real/)} p' "$R" 2>/dev/null)
for s in "Ubuntu 22.04" "Docker Desktop" "같은 도메인에 브리지는 하나만" "stop_1cha.sh" "인증 없이" \
  "IPONIC_WEB_HOST=127.0.0.1" "iponic_local" "source pane_env.sh bridge local"; do need "$first" "$s" 첫화면; done
for s in "인증 없이" "IPONIC_WEB_HOST=127.0.0.1" "주문·운영 관제 PC에서는" "FLEET_DS=" "setup_db"; do need "$realsec" "$s" real; done
for s in "groups" "setup_db_secrets.sh" "contract.yaml" "IPONIC_DB_DSN_TEST" "IPONIC_BRIDGE_ARGS" \
  "/customer/?account=" "/admin/?account=" "fake_fleet" "clone_test_db" "ros2 daemon stop" "fastdds shm clean" \
  "NO_TEST_DB" "IPONIC_WEB_PORT=" "docker rm -f" "Exited (137)" "팀 밖 저장소" "pane_env.sh가 바뀌면" \
  "test_bridge_docker.sh" "다시 빌드"; do need "$all" "$s" 전체; done
grep -qE 'Q-[0-9]+' <<<"$all" || { echo "빠짐(전체): Q 번호"; miss=$((miss+1)); }
[ "$miss" -eq 0 ]
```
Expected: 파일이 없으므로 `빠짐(…)` 줄이 나오고 종료 1.

- [ ] **Step 2: `docker/bridge/README.md`를 쓴다**

설계 4.7 "새로: `docker/bridge/README.md`"의 항목을 그 순서대로 빠짐없이 쓴다: 첫 화면 · 준비물 · 환경 변수 표 · local 한 바퀴 · 닫힌 한 바퀴의 한계 · real · 도구 · 문제 해결 · 맨 끝 세 줄. 그 밖에는 다음만 더한다.
- `real` 절에 대체 서버 날 예로 `FLEET_DS=<주소>:11811 bridge_docker.sh real up`과, 웹 경고에 이어 `IPONIC_WEB_HOST=127.0.0.1 bridge_docker.sh …`로 좁히는 예를 적는다(설계 4.4 · 4.7).
- 맨 끝 앞에 "고칠 때: `bash docker/bridge/test_bridge_docker.sh`(docker 없이 돎. CI가 이미지를 빌드하지 않으므로 브리지 코드를 바꾼 PR은 PR 전에 `bridge_docker.sh local up`으로 봄)"을 적는다.
- 문제 해결에 "접속 설정은 호출마다 `${XDG_RUNTIME_DIR:-/tmp}/iponic-bridge-<uid>.XXXXXXXX`에 새로 만들고 `down`이 지운다. 터미널을 닫아 남은 폴더는 지워도 된다"를 적는다(P-15).
- 첫 빌드 시간 · 이미지 크기 자리는 `(Task 6에서 잼)`으로 남긴다.
- `net_ds.sh`의 서버 주소가 바뀌면 다시 빌드해야 한다는 줄을 적는다(설계 4.5 끝).
- 화면 안내문이 아니라 개발자 문서라 `fleet` 등 내부 이름을 써도 된다.

- [ ] **Step 3: 링크 네 곳을 고친다**

- `pc/service_bridge/README.md` "실행 · 시험" 첫 문단 뒤: `가상환경 · colcon 빌드 없이 컨테이너로 띄우려면 [docker/bridge/README.md](../../docker/bridge/README.md)(bridge_docker.sh).`
- `docs/개발_규칙.md` "주문 처리(브리지) 개발 환경" 절 끝(`### 비밀번호가 커밋에…` 바로 앞): `가상환경 없이 브리지를 컨테이너로 띄우는 길은 [docker/bridge/README.md](../docker/bridge/README.md)에 있습니다.`
- `CLAUDE.md` · `AGENTS.md` 24행: `| 서비스 브리지 코드 · 시험 도구 (실행 · 시험 명령) | \`pc/service_bridge/README.md\`, 컨테이너로 띄우기는 \`docker/bridge/README.md\` |`

- [ ] **Step 4: 검사를 다시 돌린다** (GREEN)

Run: Step 1 스크립트, 그리고 다음을 돌린다.
```bash
diff <(sed -n 24p CLAUDE.md) <(sed -n 24p AGENTS.md) && grep -c 'docker/bridge/README.md' CLAUDE.md AGENTS.md
bad=0; for f in docker/bridge/README.md pc/service_bridge/README.md docs/개발_규칙.md; do
  while read -r p; do [ -e "$(dirname "$f")/$p" ] || { echo "깨진 링크: $f → $p"; bad=$((bad+1)); }; done \
    < <(grep -oE '\]\([^)#]+' "$f" | sed 's/](//' | grep -v '^http'); done; [ "$bad" -eq 0 ]
```
Expected: Step 1 스크립트 종료 0, `diff` 출력 없음, 두 파일 모두 `:1`, 링크 검사 종료 0.

- [ ] **Step 5: 커밋**

```bash
git add docker/bridge/README.md pc/service_bridge/README.md docs/개발_규칙.md CLAUDE.md AGENTS.md
git commit -m "docs(bridge-docker): 팀원용 README, 브리지 README · 개발 규칙 · 안내판에 컨테이너 길

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: 5회차 결정 3 변경 기록 (설계 검토 사항 · 토의 기록) — 커밋은 컨트롤러

**Files:**
- Modify: `docs/설계/설계_검토_사항.md` (머리 판, 1장 표 한 줄, 2장 새 항목, 변경 이력 한 줄)
- Modify: `reports/스프린트_5회차/토의_개발범위와_docker_2026-12-01.md` (2장 결정 3 바로 아래 하위 줄)
- Modify(번호가 바뀌었을 때만): `docker/bridge/README.md`

**Interfaces:**
- Consumes: 설계 4.7 "고침: 5회차 결정 3 변경 기록". Task 4 README의 임시 번호 `Q-30`.
- Produces: 셸 변수 `QN`(예 `Q-30`)과 `VER`(예 `v1.26`). 아래 모든 단계와 커밋 메시지가 이 두 값을 쓴다. 지금 셈으로는 Q-30 · v1.26이지만 고정하지 않는다. 같은 셈을 PR 열기 직전에 다시 하고, 다르면 이 Task의 고침을 그 값으로 바꾼다.

- [ ] **Step 1: 번호와 판을 센다** (설계의 명령을 숫자 최댓값으로)

```bash
git fetch origin
refs="origin/dev $(git for-each-ref --format='%(refname:short)' refs/remotes/origin/ | grep -v '^origin$')"
F=docs/설계/설계_검토_사항.md
maxq=$(for r in $refs; do git grep -hoE 'Q-[0-9]+' "$r" -- docs/ 2>/dev/null; done | sed 's/Q-//' | sort -n | tail -1)
maxv=$(for r in $refs; do git show "$r:$F" 2>/dev/null | sed -n 3p | grep -oE 'v1\.[0-9]+'; done | sed 's/v1\.//' | sort -n | tail -1)
QN="Q-$((maxq+1))"; VER="v1.$((maxv+1))"; echo "$QN $VER"
```
Expected: 지금은 `Q-30 v1.26`. 두 값을 아래 단계에 그대로 쓴다.

- [ ] **Step 2: `설계_검토_사항.md`를 고친다**

- 3행 머리: `$VER (2026-12-17)`.
- 1장 표의 마지막 줄 다음: `| $QN | 브리지 컨테이너(5회차 결정 3 일부 변경) | 결정 (2026-12-17, 사용자) | \`docker/bridge/README.md\`, 5회차 토의 기록 |`
- 2장 마지막 항목 뒤에 `### $QN 브리지 컨테이너(5회차 결정 3 일부 변경)`. Q-29와 같은 칸을 쓴다.
  - **상태:** 결정 (2026-12-17, 사용자).
  - **근거:** `docs/superpowers/specs/2026-12-17-bridge-docker-design.md`, 5회차 토의 2장 결정 3.
  - **문제:** 결정 3이 브리지까지 컨테이너 밖에 두어, 팀원이 자기 노드를 브리지에 붙여 시험하려면 ROS · colcon · 가상환경을 모두 준비해야 함.
  - **결정:** 설계 4.7의 네 가지. 브리지 프로세스만 컨테이너 가능, host 망 · ipc host · `net_ds.sh`, central · fleet은 그대로 컨테이너 밖, `real`은 막지 않고 한 번 확인.
  - **고친 곳:** 표 4열과 같음.
- 변경 이력 표 맨 위: `| 2026-12-17 | $VER | $QN 새로 만듦(결정, 사용자): 브리지 컨테이너 — 5회차 결정 3을 브리지 프로세스 하나에 한해 바꿈. host 망 · ipc host · net_ds.sh, central · fleet은 컨테이너 밖, real은 한 번 확인 |`

- [ ] **Step 3: 토의 기록에 한 줄을 더하고 README 번호를 맞춘다**

2장 `3. **central · fleet · 브리지 ROS 노드는…**` 줄 바로 다음 줄에, 4번 항목의 하위 줄과 같은 들여쓰기(빈칸 3)로 다음을 넣는다(`$QN` 자리에 셈한 값).
```
   - 갱신 (2026-12-17, 사용자): 브리지 프로세스 하나에 한해 컨테이너로 바꿈. 설계 검토 사항 $QN, `docs/superpowers/specs/2026-12-17-bridge-docker-design.md`
```
본문은 고치지 않고 취소선도 쓰지 않는다. `$QN`이 `Q-30`이 아니면 `docker/bridge/README.md`의 `Q-30`도 `$QN`으로 바꾼다.

- [ ] **Step 4: 확인한다**

```bash
git diff --stat -- "$F" reports/ docker/bridge/README.md
[ "$(grep -c -- "$QN" "$F")" -ge 3 ] && grep -q -- "$QN" docker/bridge/README.md && grep -q -- "$VER" "$F" && echo 번호 맞음
git diff -U0 reports/ | grep '^[-+]' | grep -v '^+++\|^---'
```
Expected: 바뀐 파일은 둘(번호가 바뀌었으면 README까지 셋). `번호 맞음`. 토의 기록 diff는 `+` 한 줄뿐이고 `-` 줄이 없다.

- [ ] **Step 5: 커밋은 컨트롤러**

컨트롤러가 spec-reviewer · decision-scout → `bash /home/ane/dev_ws/roscamp-repo-2/.claude/hooks/precommit-review.sh --mark` 절차를 밟은 뒤 다음을 커밋한다.
```bash
git add docs/설계/설계_검토_사항.md "reports/스프린트_5회차/토의_개발범위와_docker_2026-12-01.md"   # 번호가 바뀌었으면 docker/bridge/README.md도
git commit -m "docs: $QN 브리지 컨테이너(5회차 결정 3 일부 변경), 토의 기록에 갱신 줄

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 6: 이미지를 띄우는 손 확인 (D-1 ~ D-10)

**Files:**
- Modify: `docker/bridge/README.md` (첫 빌드 시간 · 이미지 크기 채움, 손 확인에서 고친 것)
- 손 확인 중 고친 스크립트가 있으면 그 파일. 그때는 해당 Task의 시험에 경우를 먼저 더하고 다시 돌린다.

**Interfaces:**
- Consumes: Task 1 ~ 4의 결과 전부. 컨테이너는 라벨 `com.docker.compose.project=iponic-bridge`로 찾는다.
- Produces: D-1 ~ D-10 결과표(통과 · 미검증 · 사용자 확인 필요). 이 결과표를 컨트롤러 보고에 넣는다.

**이 PC의 제약.** 지금 이 PC에는 사용자가 띄운 실가동 스택이 떠 있다.
- tmux `iponic-ds` · `iponic-real` · `iponic-fake`
- 호스트 브리지 웹 `0.0.0.0:8000`, 도메인 6, 서버 `192.168.0.168:11811`
- DB 컨테이너 `db-pg-1`(127.0.0.1:55432)의 `ifp_test` · `ifp_mode_test`

손 확인은 이것을 **끄지 않고** 한다. 규칙은 다음과 같다.
- tmux 세션 · 8000 브리지 · `db-pg-1`을 멈추거나 다시 띄우는 명령은 쓰지 않는다.
- `ifp_test` · `ifp_mode_test`를 지우거나 다시 만드는 명령은 쓰지 않는다.
- 시험 포트는 매번 빈 포트를 골라 쓰고, 8000 · 8100에는 bind하지 않는다. 기본값 8000에 기대는 명령도 쓰지 않는다. 웹 도구에는 시험 주소를 직접 준다.
- DB는 시험 전용 계정(`CREATEDB`만, 슈퍼유저 아님)과 실행마다 새로 만든 이름의 시험 DB만 쓴다. 이 계정은 자기가 만든 DB만 지울 수 있다(P-16).
- 끝나면 이 Task가 만든 것만 지운다. 그 판단은 기록해 둔 oid · 계정 oid로 하고, DB는 시험 계정 자신의 권한으로 지운다. 조회 오류 · 이름 겹침 · 만들기 실패는 알리고 넘어가지 않고 바로 멈춘다(P-16).

이 PC에서 할 수 있는 것과 사용자에게 물어야 하는 것은 다음과 같다.

| 확인 | 이 PC에서 지금 | 조건 · 대신하는 것 |
|---|---|---|
| D-1 | 할 수 있음 | `local`, 도메인 47, 빈 포트 `$P`, `IPONIC_WEB_HOST=127.0.0.1`, 시험 DB `$DB` |
| D-2 | 할 수 있음 | 호스트 터미널도 도메인 47 · `FLEET_LOCAL=1`. source 결과를 먼저 단언함 |
| D-3 | 조건부 | `~/iponic_ws`에 설치된 `fleet_interfaces`가 이 worktree 소스와 같을 때만 도메인 47에서 `central` · `fake_fleet`을 띄움. 다르면 "미검증"으로 적고 사용자에게 알림 |
| D-4 | 할 수 있음 | 모두 브리지가 뜨기 전에 끝남. `real tool setup_db`는 도구 이름 검사가 source보다 앞이라 망에 붙지 않음(P-6) |
| D-5 | 할 수 있음 | "DB를 끈 채"는 `db-pg-1`을 끄지 않고, 아무도 듣지 않는 빈 포트 `$PN`을 가리키는 섹션으로 대신함 |
| D-6 | 할 수 있음 | 비밀번호 값은 보호된 파일로만 비교함. 빌드 맥락도 따로 확인함 |
| D-7 | 할 수 있음 | 포트 겹침은 빈 포트 `$PB`에 잠깐 띄운 리스너로 확인함. 주소 넣기는 읽기만 하는 `ws_watch`로만 확인하고, `order`는 `--url`을 직접 줌 |
| D-8 | 할 수 있음 | 시험 DB `$DB`만. comm 파일은 실가동 브리지 파일과 같은 폴더라 시작 전 · 뒤 목록을 비교함 |
| D-9 | 일부 | 이미지 빌드 · 컨테이너 실행 동안 실가동 tmux 세션과 8000 웹이 그대로 도는지, `tools/run` 기존 파일이 그대로인지 확인함. **tmuxp로 다시 띄우는 확인은 실가동을 꺼야 하므로 사용자에게 물음**(12-18 연동 시험 준비 때 하는 것을 제안) |
| D-10 | 하지 않음 | **사용자에게 물음.** `real up`은 실가동 호스트 브리지를 끈 뒤에만 함(12-18 연동 시험 날). 오늘 서버는 `.168`이라 `FLEET_DS=192.168.0.168:11811 bridge_docker.sh real up`. 판정은 실제 주문 한 바퀴이고, 그 전까지는 "미검증" |
| 운영 DB(`ifp_test` · `ifp_mode_test`)를 쓰는 확인 | 하지 않음 | **사용자에게 물음.** TEST 모드로 `up`하는 것 포함 |

**블록을 돌리는 방법.** 아래 각 Step의 코드 블록은 비대화형 bash 하나씩으로 돌린다(Bash 도구는 셸 변수를 다음 부름에 넘기지 않는다). 그래서 다음 규칙을 따른다.
- Step 1이 만든 `$S/lib.sh`를 Step 2부터 블록 첫 줄에서 읽는다. `lib.sh`는 `$S/state.sh`(포트 · 이름 · oid 같은 기록. 비밀번호는 넣지 않음)를 읽고 값이 다 있는지 단언한다. 못 읽으면 그 블록은 바로 끝난다.
- 앞 단계가 성공해야 뜻이 있는 명령은 `need 명령…`(실패하면 `멈춤: …`을 찍고 블록을 끝냄)이나 `&&`로 잇는다. `|| echo …`로 알리고 다음 줄로 넘어가는 꼴은 쓰지 않는다.
- 블록이 뒤에 띄운 프로세스(리스너 · central · fake_fleet · 로그 따라가기)는 그 블록의 `trap … EXIT`가 PID로 끈다. 기다림에는 모두 시간 제한(`timeout`)을 둔다.
- 블록이 `멈춤`으로 끝나면 다음 Step으로 가지 않고, 원인을 결과표에 적은 뒤 Step 12(정리)만 돈다. Step 12도 멈추면 `$S`를 지우지 않고 사용자에게 알린다.

- [ ] **Step 1: 준비**

```bash
cd /home/ane/dev_ws/roscamp-repo-2/.claude/worktrees/bridge-docker || exit 1
need() { "$@" || { echo "멈춤: $*" >&2; exit 1; }; }
umask 077
S=$(mktemp -d "${XDG_RUNTIME_DIR:-/tmp}/iponic-handcheck.XXXXXXXX") || exit 1
printf '%s\n' "$S" > "${XDG_RUNTIME_DIR:-/tmp}/iponic-handcheck.path" || exit 1
st() { printf '%s=%q\n' "$1" "$2" >> "$S/state.sh"; }   # 기록은 성공한 것만, 하나씩 더함
st S "$S"; st WT "$PWD"

# 도구 파일을 먼저 만든다: 아래 어디서 멈춰도 Step 12가 lib.sh로 정리할 수 있게
# 신호를 기본으로 되돌리는 실행기(P-18). 비대화형 bash의 & 자식은 SIGINT를 무시한 채 시작하므로 이것으로 띄움
cat > "$S/sigrun" <<'EOF'
#!/usr/bin/env python3
import os, signal, sys
for s in (signal.SIGINT, signal.SIGQUIT, signal.SIGTERM): signal.signal(s, signal.SIG_DFL)
os.setsid(); os.execvp(sys.argv[1], sys.argv[1:])
EOF
chmod 700 "$S/sigrun" || exit 1

cat > "$S/lib.sh" <<'EOF'
need() { "$@" || { echo "멈춤: $*" >&2; exit 1; }; }
source "$S/state.sh" || exit 1
for v in S WT P PB PN H R DB ROID; do [ -n "${!v:-}" ] || { echo "멈춤: 기록에 $v 없음" >&2; exit 1; }; done
cd "$WT" || exit 1
export PGSERVICEFILE=$S/pg_service.conf PGPASSFILE=$S/pgpass IPONIC_DB_DSN=service=ifp_docker_t \
       IPONIC_MY_DOMAIN=47 IPONIC_WEB_PORT=$P IPONIC_WEB_HOST=127.0.0.1
unset IPONIC_DB_DSN_TEST FLEET_DS FLEET_DOMAIN_ID IPONIC_MODE IPONIC_BRIDGE_ARGS
dbq() { docker exec -i db-pg-1 psql -U postgres -v ON_ERROR_STOP=1 -tA "$@"; }
bd() { tools/run/bridge_docker.sh "$@"; }
cid() { docker ps -aq --filter label=com.docker.compose.project=iponic-bridge --filter label=com.docker.compose.service=bridge --filter label=com.docker.compose.oneoff=False; }
run_case() { local n=$1; shift; "$@" >"$S/$n.out" 2>&1; echo $? >"$S/$n.rc"; }
# 터미널 Ctrl+C 흉내: 신호를 기본으로 되돌린 새 세션으로 띄우고, s초 뒤 그 그룹 전체에 INT. 30초 안에 안 끝나면 KILL하고 124
ctrlc_after() { local s=$1; shift; ( exec "$S/sigrun" "$@" ) & local pid=$!; sleep "$s"; kill -INT -- -"$pid"
  timeout 30 tail --pid="$pid" -f /dev/null || { echo "30초 안에 안 끝나 KILL: $*" >&2; kill -KILL -- -"$pid"; wait "$pid"; return 124; }
  wait "$pid"; }
# 시험 DB의 oid. 이름 · 주인(이번 시험 계정 oid)이 모두 맞을 때만 값이 나옴. 조회 실패는 종료 코드로 알림
owned_oid() { dbq -c "select d.oid from pg_database d join pg_roles r on r.oid=d.datdba where d.datname='$DB' and r.rolname='$R' and r.oid=$ROID"; }
db_count() { dbq -c "select count(*) from pg_database where datname='$DB'"; }
# 테스트 브리지가 $P를 쥐고 있는지: 그 포트를 듣는 프로세스가 모두 이번 컨테이너 안 프로세스여야 함
port_is_bridge() { local c l pids cp p; c=$(cid) && [ -n "$c" ] || return 1
  l=$(ss -ltnpH "sport = :$P") && [ -n "$l" ] || return 1
  pids=$(grep -oE 'pid=[0-9]+' <<<"$l" | cut -d= -f2 | sort -u); [ -n "$pids" ] || return 1
  cp=$(docker top "$c" -eo pid) || return 1
  for p in $pids; do grep -qx "$p" <<<"$(tail -n +2 <<<"$cp")" || return 1; done; }
# 호스트 노드 환경: 도메인 47 · LOCALHOST · 디스커버리 서버 없음까지 단언해야 0
host_env() { source /opt/ros/jazzy/setup.bash && source ~/iponic_ws/install/setup.bash \
  && FLEET_DOMAIN_ID=47 FLEET_LOCAL=1 source "$WT/tools/net/net_ds.sh" \
  && [ "$ROS_DOMAIN_ID" = 47 ] && [ "$ROS_AUTOMATIC_DISCOVERY_RANGE" = LOCALHOST ] && [ -z "${ROS_DISCOVERY_SERVER:-}" ]; }
EOF

# 포트: 숫자 · 서로 다름 · 실가동 포트 아님을 단언. 하나라도 어긋나면 멈추고 Step 1을 처음부터 다시 함(8000으로 물러서지 않음)
freeport() { python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])'; }
P=$(freeport) && PB=$(freeport) && PN=$(freeport) || { echo "멈춤: 빈 포트를 고르지 못함" >&2; exit 1; }
for p in "$P" "$PB" "$PN"; do
  [[ $p =~ ^[1-9][0-9]{0,4}$ ]] && (( p <= 65535 )) || { echo "멈춤: 포트 값 [$p]" >&2; exit 1; }
  case $p in 8000|8100|18199|55432|55433) echo "멈춤: 포트 $p는 쓰지 않음" >&2; exit 1;; esac
done
[ "$P" != "$PB" ] && [ "$P" != "$PN" ] && [ "$PB" != "$PN" ] || { echo "멈춤: 시험 포트가 겹침" >&2; exit 1; }
o=$(ss -ltnH 'sport = :18199') || { echo "멈춤: ss 실패" >&2; exit 1; }
[ -z "$o" ] || { echo "멈춤: 18199에 누가 듣고 있음" >&2; exit 1; }
st P "$P"; st PB "$PB"; st PN "$PN"

# 이름: 조회가 성공하고 둘 다 0개일 때만 씀
dbq() { docker exec -i db-pg-1 psql -U postgres -v ON_ERROR_STOP=1 -tA "$@"; }
H=$(openssl rand -hex 4) && [[ $H =~ ^[0-9a-f]{8}$ ]] || { echo "멈춤: 무작위 이름 실패" >&2; exit 1; }
R=ifp_docker_$H; DB=ifp_docker_${H}_test     # setup_db는 _test로 끝나는 이름만 받음
nd=$(dbq -c "select count(*) from pg_database where datname='$DB'") || { echo "멈춤: DB 이름 조회 실패" >&2; exit 1; }
nr=$(dbq -c "select count(*) from pg_roles where rolname='$R'")    || { echo "멈춤: 계정 이름 조회 실패" >&2; exit 1; }
[ "$nd" = 0 ] && [ "$nr" = 0 ] || { echo "멈춤: 이름이 이미 있음 — Step 1을 처음부터 다시" >&2; exit 1; }
st H "$H"; st R "$R"; st DB "$DB"

# 시험 계정: 비밀번호는 변수에만 두고, SQL은 printf(셸 내장)로 표준 입력에 보냄. 줄 바꿈 없는 같은 값이 SQL과 pgpass에 들어감
PW=$(openssl rand -hex 16) && [[ $PW =~ ^[0-9a-f]{32}$ ]] || { echo "멈춤: 비밀번호 만들기 실패" >&2; exit 1; }
printf "CREATE ROLE %s LOGIN CREATEDB PASSWORD '%s';\n" "$R" "$PW" | dbq >/dev/null || { echo "멈춤: 계정 만들기 실패" >&2; exit 1; }
st ROLE_MADE 1
ROID=$(dbq -c "select oid from pg_roles where rolname='$R' and rolcreatedb and not rolsuper and not rolcreaterole") \
  && [[ $ROID =~ ^[0-9]+$ ]] || { echo "멈춤: 계정 $R의 oid · 권한을 확인하지 못함 — 사용자에게 알림" >&2; exit 1; }
st ROID "$ROID"
LW=$(openssl rand -hex 16) || exit 1                     # 로그 DB 줄의 미끼 값
printf '127.0.0.1:55432:*:%s:%s\n127.0.0.1:55433:*:log_writer:%s\n' "$R" "$PW" "$LW" > "$S/pgpass" || exit 1
unset PW LW
cat > "$S/pg_service.conf" <<EOF || exit 1
[ifp_docker_t]
host=127.0.0.1
port=55432
dbname=$DB
user=$R

[ifp_docker_nodb]
host=127.0.0.1
port=$PN
dbname=ifp_docker_nodb_test
user=$R
EOF

# 비교용 비밀 목록: .pgpass 이스케이프(\: \\)를 풀어 다섯째 칸만 뽑음. 출처마다 1개 이상이어야 함. 값은 화면에 안 찍음
cat > "$S/pgpass_pw.py" <<'EOF'
import sys
n = 0
with open(sys.argv[1], encoding="utf-8") as f:
    for line in f:
        line = line.rstrip("\n")
        if not line or line.startswith("#"):
            continue
        fields, cur, esc = [], "", False
        for ch in line:
            if esc:
                cur += ch; esc = False
            elif ch == "\\":
                esc = True
            elif ch == ":" and len(fields) < 4:
                fields.append(cur); cur = ""
            else:
                cur += ch
        fields.append(cur)
        if len(fields) == 5 and fields[4]:
            print(fields[4]); n += 1
sys.exit(0 if n else 3)
EOF
python3 -I "$S/pgpass_pw.py" ~/.pgpass > "$S/secrets.home" || { echo "멈춤: ~/.pgpass를 읽지 못했거나 비밀이 없음" >&2; exit 1; }
python3 -I "$S/pgpass_pw.py" "$S/pgpass" > "$S/secrets.test" && [ "$(wc -l < "$S/secrets.test")" = 2 ] \
  || { echo "멈춤: 시험 pgpass에서 비밀 2개를 뽑지 못함" >&2; exit 1; }
cat "$S/secrets.home" "$S/secrets.test" > "$S/secrets" && ! grep -qx '' "$S/secrets" || { echo "멈춤: 비밀 목록 이상" >&2; exit 1; }

echo "준비됨: S=$S (포트 · 이름은 $S/state.sh)"
```
Expected: `준비됨: S=…` 한 줄. `멈춤`이 나오면 다음 Step으로 가지 않는다. 계정을 만든 뒤에 멈췄으면(`ROLE_MADE=1`이 기록됨) Step 12만 돈다. `~/.pgpass` · `~/.pg_service.conf`는 고치지 않는다. 비밀번호는 명령 인자 · 화면 · `state.sh`에 나오지 않는다(SQL은 셸 내장 `printf`로 표준 입력에, 값은 600 파일에만).

Step 2부터 각 블록의 첫 줄은 다음이다(아래에서는 `# (머리)`로 줄여 적음).
```bash
S=$(cat "${XDG_RUNTIME_DIR:-/tmp}/iponic-handcheck.path") && source "$S/lib.sh" || exit 1
```

- [ ] **Step 2: D-8 앞부분 — 시험 DB 만들기 (확인 질문 세 갈래)**

```bash
# (머리)
run_case sd_notty bd local tool setup_db </dev/null
n=$(db_count) || { echo "멈춤: DB 조회 실패" >&2; exit 1; }; echo "notty rc=$(cat "$S/sd_notty.rc") DB 수=$n"
script -qec 'tools/run/bridge_docker.sh local tool setup_db' "$S/sd_wrong.out" <<< 'ifp_wrong'
n=$(db_count) || { echo "멈춤: DB 조회 실패" >&2; exit 1; }; echo "wrong DB 수=$n"
/usr/bin/time -f '%e' -o "$S/build_s" script -qec 'tools/run/bridge_docker.sh local tool setup_db' "$S/sd_ok.out" <<< "$DB"; rc=$?
# oid는 setup_db가 성공하고 DB 주인이 이번 시험 계정일 때만 기록
[ "$rc" = 0 ] || { echo "멈춤: setup_db 종료 코드 $rc" >&2; exit 1; }
grep -qF "setup_db: $DB 준비됨" "$S/sd_ok.out" || { echo "멈춤: 준비됨 줄 없음" >&2; exit 1; }
OID=$(owned_oid) || { echo "멈춤: 주인 조회 실패" >&2; exit 1; }
[[ $OID =~ ^[0-9]+$ ]] || { echo "멈춤: $DB의 주인이 $R(oid $ROID)이 아님 — 정리하지 말고 사용자에게 알림" >&2; exit 1; }
printf 'OID=%q\n' "$OID" >> "$S/state.sh"
ACC=$(sed -nE 's/.*계정 ([0-9]+),.*/\1/p' "$S/sd_ok.out"); PROD=$(sed -nE "s/.*'mentos': ([0-9]+).*/\1/p" "$S/sd_ok.out")
[[ $ACC =~ ^[0-9]+$ && $PROD =~ ^[0-9]+$ ]] || { echo "멈춤: 계정 · 상품 번호를 못 읽음" >&2; exit 1; }
printf 'ACC=%q\nPROD=%q\n' "$ACC" "$PROD" >> "$S/state.sh"; echo "계정 $ACC 상품 $PROD"
script -qec 'tools/run/bridge_docker.sh local tool setup_db' "$S/sd_wrong2.out" <<< 'ifp_wrong'
o=$(owned_oid) || { echo "멈춤: 조회 실패" >&2; exit 1; }; [ "$o" = "$OID" ] && echo "oid 그대로"
cat "$S/build_s"; docker image ls iponic/bridge:dev --format '{{.Size}}'
```
Expected:
- 첫 줄: `notty rc=1 DB 수=0`, `sd_notty.out`에 "터미널에서만 물을 수 있어 진행하지 않습니다".
- `sd_wrong.out`: `접속 설정: $S/pg_service.conf [ifp_docker_t]`, `DB ifp_docker_<H>_test(포트 55432)를 지우고 새로 만듭니다.`, `취소했습니다`. `wrong DB 수=0`.
- `sd_ok.out`: 이미지 첫 빌드 뒤 `setup_db: ifp_docker_<H>_test 준비됨, 계정 …, 상품 …`. `계정 $ACC 상품 $PROD`가 찍힘.
- 넷째 묶음: `oid 그대로`.
- 첫 빌드 시간(초) · 이미지 크기를 적어 둔다.
- 질문에 `ifp_test`나 `ifp_mode_test`가 보이면 **입력하지 말고 멈춘다**(`lib.sh`의 export가 빠진 것).
- `script`가 파이프 입력을 넘기지 못하면, 사용자에게 이 세 부름을 터미널에서 쳐 달라고 한다. 그 뒤 위 블록의 oid 기록 부분(`OID=$(owned_oid)`부터)만 다시 돌린다.

- [ ] **Step 3: D-1 — 띄우고 웹 · 판 확인**

```bash
# (머리)
need test -n "${ACC:-}"
ls ~/iponic_logs/comm > "$S/comm_before" || exit 1
IPONIC_BRIDGE_ARGS="-p estop_url:=http://127.0.0.1:18199/estop" run_case d1_up bd local up -d; cat "$S/d1_up.rc"
for i in $(seq 30); do docker logs "$(cid)" 2>&1 | grep -q 'DB 연결됨' && break; sleep 1; done
docker logs "$(cid)" > "$S/d1.log" 2>&1
grep -F "[bridge · local] 도메인 47, 서버 '없음', 모드 NORMAL, 시험 DB 없음, contract 1.10, 커밋 " "$S/d1.log"
grep -c 'DB 연결됨' "$S/d1.log"; grep -cE 'ERROR|Traceback' "$S/d1.log"
need port_is_bridge                                    # 아래 요청이 모두 이번 시험 브리지로 감을 먼저 단언
code() { curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$P$1"; }
bad=0
for u in "/api/snapshot?view=admin" "/api/snapshot?view=customer&account_id=$ACC" /customer/ /admin/; do [ "$(code "$u")" = 200 ] || { echo "200 아님: $u"; bad=$((bad+1)); }; done
for pg in customer admin; do
  while read -r a; do u=$(python3 -c 'import sys, urllib.parse as p; print(p.urljoin(sys.argv[1], sys.argv[2]))' "/$pg/" "$a")
    [ "$(code "$u")" = 200 ] || { echo "200 아님: $u"; bad=$((bad+1)); }
  done < <(curl -s "http://127.0.0.1:$P/$pg/" | grep -oE '(src|href)="[^"]+\.(js|css)"' | sed -E 's/^(src|href)="//; s/"$//'); done
echo "200 아닌 것 $bad개"
# ws_watch가 쓸 주소를 부르기 전에 찍고 단언: 이미지 안 entrypoint의 ep_run_tool을 가짜 python으로 부름(망 없음)
need test "$(docker exec "$(cid)" printenv IPONIC_WEB_HOST IPONIC_WEB_PORT | paste -sd' ')" = "127.0.0.1 $P"
docker run --rm --network none --entrypoint bash -e IPONIC_WEB_HOST=127.0.0.1 -e IPONIC_WEB_PORT="$P" iponic/bridge:dev -c '
  mkdir -p /tmp/fb && printf "#!/bin/sh\necho \"ARGV: \$*\"\n" > /tmp/fb/python && chmod +x /tmp/fb/python \
  && PATH=/tmp/fb:$PATH && source /opt/iponic/docker/bridge/entrypoint.sh && ep_run_tool ws_watch --admin' > "$S/ws_argv" 2>&1
cat "$S/ws_argv"
need grep -qxF "ARGV: -m service_bridge.tools.ws_watch --url http://127.0.0.1:$P --admin" "$S/ws_argv"
ctrlc_after 8 tools/run/bridge_docker.sh local tool ws_watch --admin </dev/null >"$S/ws.out" 2>"$S/ws.err"
grep -F "# 연결됨 ws://127.0.0.1:$P/" "$S/ws.err"; head -1 "$S/ws.out" | grep -F '"type": "snapshot"'
docker run --rm --entrypoint dpkg iponic/bridge:dev -l ros-jazzy-fastrtps | tail -1; dpkg -l ros-jazzy-fastrtps | tail -1
docker run --rm --entrypoint /opt/venv/bin/pip iponic/bridge:dev list --local --format=freeze | grep -iE '^(pytest|httpx)=='
```
Expected:
- d1_up rc 0. 알림 줄이 찍히고, `DB 연결됨` 1 이상, `ERROR|Traceback` 0. `port_is_bridge`가 통과한다(아니면 멈춤).
- 선언 안 된 `estop_url` 때문에 실패하지 않음(P-8). 18199에는 아무도 듣지 않으므로 이 값으로 요청이 나가도 실물 비상정지에 닿지 않는다.
- `200 아닌 것 0개`. 두 화면 각각의 JS · CSS를 포함한다.
- `ws_argv`가 `ARGV: -m service_bridge.tools.ws_watch --url http://127.0.0.1:$P --admin` 한 줄. 이것이 맞아야 진짜 `ws_watch`를 부른다(주소 넣기가 깨졌을 때 기본값 8000에 읽기 연결이라도 가지 않게).
- `ws.err`에 `# 연결됨 ws://127.0.0.1:$P/…`, `ws.out` 첫 줄에 `"type": "snapshot"`.
- Fast DDS 판 둘 다 2.14.x(이 PC 호스트 2.14.7). 다르면 빌더 판단(설계 4.9): `apt-get install --only-upgrade ros-jazzy-fastrtps ros-jazzy-rmw-fastrtps-cpp`를 Dockerfile에 넣을지 정하고, 넣으면 다시 빌드한다.
- 마지막 줄 출력 없음(가상환경에 직접 깐 `pytest` · `httpx` 없음). 다른 패키지가 끌고 온 경우라면 결과표에 그렇게 적는다.

- [ ] **Step 4: D-2 — 호스트 노드와 주고받기**

```bash
# (머리)
host_env || { echo "멈춤: 호스트 망이 도메인 47 · LOCALHOST · 서버 없음이 아님 — ros2 명령을 부르지 않음" >&2; exit 1; }
echo "호스트 준비됨: 도메인 $ROS_DOMAIN_ID, $ROS_AUTOMATIC_DISCOVERY_RANGE, 서버 없음"
ros2 service list --no-daemon --spin-time 3 | grep -x /bridge/list_board_trips
timeout 15 ros2 service call /bridge/list_board_trips fleet_interfaces/srv/ListOpenTrips "{epoch: 0}" | grep -F 'accepted=True'
timeout 10 ros2 topic echo --once --no-daemon --qos-durability transient_local --qos-reliability reliable /system/mode
```
Expected: `호스트 준비됨: 도메인 47, LOCALHOST, 서버 없음`, 서비스 한 줄, `accepted=True`, `/system/mode` 한 번. 목록만 보이고 데이터가 안 오면 README 문제 해결 순서(`ipc` · uid · `/dev/shm/fastrtps_*` 주인)로 원인을 적는다. 첫 줄에서 멈추면 `ros2` 명령은 하나도 돌지 않는다(실가동 도메인 6에 붙지 않음).

- [ ] **Step 5: D-3 — 닫힌 한 바퀴 (조건부)**

설치된 인터페이스가 이 worktree 소스와 같을 때만 호스트 노드를 띄운다(브랜치 이름이나 `+dirty`가 붙은 알림 값은 git 인자로 쓰지 않는다). 호스트 노드는 `host_env`가 성공한 하위 셸에서만 `exec`한다.
```bash
# (머리)
need test -n "${ACC:-}"
I=~/iponic_ws/install/fleet_interfaces/share/fleet_interfaces; diff_n=0
cmp -s "$I/contract.yaml" interfaces/fleet_interfaces/contract.yaml || diff_n=$((diff_n+1))
for f in interfaces/fleet_interfaces/{msg,srv,action}/*; do [ -e "$f" ] || continue
  cmp -s "$f" "$I/${f#interfaces/fleet_interfaces/}" || diff_n=$((diff_n+1)); done
echo "다른 파일 $diff_n개"
[ "$diff_n" = 0 ] || { echo "미검증(호스트 설치 인터페이스가 소스와 다름)"; exit 0; }
CP=; FP=; WSP=
# 셋 다 sigrun으로 새 세션 그룹을 만들어 띄우므로 그룹째 끔(ros2 run이 TERM을 자식에게 넘기지 않아도 central까지 끝남)
trap 'for p in $WSP $FP $CP; do kill -TERM -- -"$p" 2>/dev/null; timeout 15 tail --pid="$p" -f /dev/null || kill -KILL -- -"$p" 2>/dev/null; done' EXIT
( host_env && exec "$S/sigrun" ros2 run central central ) > "$S/central.log" 2>&1 & CP=$!
( host_env && exec "$S/sigrun" ~/venv/iponic/bin/python -m service_bridge.tools.fake_fleet ) > "$S/fake_fleet.log" 2>&1 & FP=$!
sleep 5; need kill -0 "$CP"; need kill -0 "$FP"          # host_env가 실패했으면 하위 셸이 이미 끝나 있음
need port_is_bridge                                       # 주문 전에 $P가 이번 시험 브리지임을 단언
( exec "$S/sigrun" tools/run/bridge_docker.sh local tool ws_watch --account "$ACC" ) </dev/null >"$S/d3.ws" 2>&1 & WSP=$!
run_case d3_order bd local tool order --url "http://127.0.0.1:$P" --account "$ACC" --items "$PROD:2" </dev/null
sleep 60; kill -INT -- -"$WSP"; timeout 30 tail --pid="$WSP" -f /dev/null && WSP=
cat "$S/d3_order.rc"; grep -oE '접수됨|준비 중|출고 중|출고 완료' "$S/d3.ws" | uniq
```
Expected: d3_order rc 0(`status 202`), 상태가 `접수됨` → `준비 중` → `출고 중` → `출고 완료`. 블록이 끝나면 `trap`이 ws_watch · fake_fleet · central을 PID로 끈다. `다른 파일`이 0개가 아니면 "미검증(호스트 설치 인터페이스가 소스와 다름)"으로 적고 아무것도 띄우지 않는다. `kill -0`에서 멈추면 `central.log` · `fake_fleet.log`로 까닭을 적는다.

- [ ] **Step 6: D-7 — 포트 겹침과 도구 주소**

```bash
# (머리)
need test -n "${ACC:-}"
LPID=; trap '[ -n "$LPID" ] && kill "$LPID" 2>/dev/null' EXIT
python3 -m http.server --bind 127.0.0.1 "$PB" >/dev/null 2>&1 & LPID=$!
for i in $(seq 20); do [ -n "$(ss -ltnH "sport = :$PB")" ] && break; sleep 0.5; done
o=$(ss -ltnH "sport = :$PB") && [ -n "$o" ] || { echo "멈춤: $PB 리스너가 뜨지 않음 — 겹침 확인 무효" >&2; exit 1; }
before=$(docker ps -aq --filter label=com.docker.compose.project=iponic-bridge | sort)
IPONIC_WEB_PORT=$PB run_case d7_busy bd local up -d
kill "$LPID"; timeout 10 tail --pid="$LPID" -f /dev/null; LPID=
cat "$S/d7_busy.rc"; grep -F "웹 포트 $PB이 이미 쓰이고 있습니다" "$S/d7_busy.out"
[ "$before" = "$(docker ps -aq --filter label=com.docker.compose.project=iponic-bridge | sort)" ] && echo "컨테이너 그대로"
need grep -qxF "ARGV: -m service_bridge.tools.ws_watch --url http://127.0.0.1:$P --admin" "$S/ws_argv"   # Step 3의 주소 단언
ctrlc_after 6 tools/run/bridge_docker.sh local tool ws_watch --account "$ACC" </dev/null >"$S/d7.out" 2>"$S/d7.err"
grep -F "# 연결됨 ws://127.0.0.1:$P/" "$S/d7.err"
need port_is_bridge
run_case d7_order bd local tool order --url "http://127.0.0.1:$P" --account "$ACC" --items "$PROD:1" </dev/null
cat "$S/d7_order.rc"; docker logs "$(cid)" 2>&1 | grep -ci 'order'
```
Expected:
- 리스너가 떴음이 단언된 뒤 d7_busy rc 1과 겹침 문구, `컨테이너 그대로`.
- `d7.err`에 `# 연결됨 ws://127.0.0.1:$P/…`. 점유 검사가 `tool`을 막지 않음도 이것으로 본다(브리지가 `$P`를 쓰는 중에 `ws_watch`가 뜸).
- d7_order rc 0. `order`는 `port_is_bridge` 단언 뒤 시험 주소를 직접 받으므로 실가동 8000에 가지 않는다.

- [ ] **Step 7: D-6 — 비밀과 빌드 맥락**

```bash
# (머리)
C=$(cid) && [ -n "$C" ] || { echo "멈춤: 컨테이너 없음" >&2; exit 1; }
docker inspect "$C" > "$S/inspect" && docker history --no-trunc iponic/bridge:dev > "$S/history" \
  && IPONIC_UID=$(id -u) IPONIC_GID=$(id -g) IPONIC_PG_DIR=/nonexistent docker compose -p iponic-bridge -f docker/bridge/compose.yaml config > "$S/config" \
  || { echo "멈춤: 수집 실패" >&2; exit 1; }
for f in inspect history config secrets.home secrets.test; do need test -s "$S/$f"; done
for f in inspect history config; do
  grep -qFf "$S/secrets" "$S/$f"; rc=$?
  case $rc in 1) echo "$f: 비밀 없음";; 0) echo "$f: 비밀이 보임 — 실패";; *) echo "멈춤: $f 검사 오류 rc=$rc" >&2; exit 1;; esac
done
docker run --rm --entrypoint sh iponic/bridge:dev -c 'find / -path /proc -prune -o \( -name postgres_password -o -name ".pgpass*" -o -name pg_service.conf -o -name .pg_service.conf \) -print 2>/dev/null'
docker exec "$C" cut -d: -f1-2 /run/pg/pgpass
docker build -q --no-cache -t iponic/ctxcheck:tmp -f - . <<'EOF' && echo "맥락 깨끗함"
FROM iponic/bridge:dev
COPY . /ctx
RUN ! find /ctx \( -name postgres_password -o -name '.pgpass*' -o -name pg_service.conf -o -name .pg_service.conf -o -name secrets -o -name .git -o -name .claude \) -print | grep .
EOF
docker rmi iponic/ctxcheck:tmp >/dev/null
```
Expected:
- 다섯 파일이 비지 않음(`~/.pgpass` · 시험 pgpass 각각에서 비밀이 뽑혔음은 Step 1이 단언함).
- 세 줄 모두 `비밀 없음`. `grep`의 1(맞는 것 없음)만 통과로 보고, 0은 실패, 2 이상(읽기 오류)은 멈춤이다.
- `find` 빈 결과, `/run/pg/pgpass`는 `127.0.0.1:55432` 한 줄.
- `맥락 깨끗함`. 빌드 맥락에 비밀 파일 · `.git` · `.claude`가 들어가지 않는다.

- [ ] **Step 8: D-8 뒷부분 — comm 파일**

```bash
# (머리)
C=$(cid) && [ -n "$C" ] || { echo "멈춤: 컨테이너 없음" >&2; exit 1; }
HN=$(docker exec "$C" python3 -c 'import socket; print(socket.gethostname())') || exit 1; echo "컨테이너 호스트 이름 $HN · 호스트 $(hostname)"
ls ~/iponic_logs/comm | grep -vxFf "$S/comm_before" | grep -E "^${HN}_service_bridge_[0-9a-f]{12}\.jsonl$" | while read -r f; do stat -c '%U %n' ~/iponic_logs/comm/"$f"; done
```
Expected: 파일 이름은 `CommLog`가 쓰는 컨테이너의 `socket.gethostname()` 값을 따른다. host 망이면 호스트 이름과 같을 것으로 보지만 결과표에 두 값을 그대로 적는다. 새 파일 하나가 `ane` 소유로 보인다. Step 9의 `down` · `up` 뒤 다시 보면 boot_id가 다른 파일이 하나 더 생긴다.

- [ ] **Step 9: D-5 — 끄기 네 가지와 새 셸**

```bash
# (머리)
LP=; trap '[ -n "$LP" ] && kill "$LP" 2>/dev/null' EXIT
# (가) down: 종료 코드 · 끝 로그 · 접속 폴더
C=$(cid) && [ -n "$C" ] || { echo "멈춤: 컨테이너 없음" >&2; exit 1; }
PGD=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/run/pg"}}{{.Source}}{{end}}{{end}}' "$C") || exit 1
timeout 60 docker logs -f "$C" > "$S/d5a.log" 2>&1 & LP=$!
( timeout 60 docker wait "$C" > "$S/d5a.exit" ) & WP=$!
run_case d5a_down bd down; timeout 60 tail --pid="$WP" -f /dev/null; kill "$LP" 2>/dev/null; LP=
echo "down rc=$(cat "$S/d5a_down.rc") 종료=$(cat "$S/d5a.exit")"; tail -1 "$S/d5a.log"; [ -e "$PGD" ] && echo "폴더 남음" || echo "폴더 지워짐"
# (나) 앞에서 띄운 up의 Ctrl+C (새 세션 그룹 전체에 INT 한 번)
ctrlc_after 40 tools/run/bridge_docker.sh local up > "$S/d5b.out" 2>&1; echo "나 rc=$?"; docker inspect -f '{{.State.Status}} {{.State.ExitCode}}' "$(cid)"
# (다) DB 대기 중 앞에서 Ctrl+C
s=$(date +%s); IPONIC_DB_DSN=service=ifp_docker_nodb ctrlc_after 4 tools/run/bridge_docker.sh local up > "$S/d5c.out" 2>&1; echo "다 rc=$?"
echo "걸린 초 $(( $(date +%s) - s ))"; docker inspect -f '{{.State.Status}} {{.State.ExitCode}}' "$(cid)"
# (라) DB 대기 중 down
IPONIC_DB_DSN=service=ifp_docker_nodb run_case d5d_up bd local up -d; sleep 3
s=$(date +%s); run_case d5d_down bd down; echo "down rc=$(cat "$S/d5d_down.rc") 걸린 초 $(( $(date +%s) - s ))"
# (마) 새 셸(DSN · 접속 파일 변수 없음)에서 logs · down
run_case d5e_up bd local up -d
env -u IPONIC_DB_DSN -u PGSERVICEFILE -u PGPASSFILE timeout 20 bash -c 'tools/run/bridge_docker.sh logs >/dev/null 2>&1; echo "logs rc=$?"'
env -u IPONIC_DB_DSN -u PGSERVICEFILE -u PGPASSFILE timeout 60 bash -c 'tools/run/bridge_docker.sh down >/dev/null 2>&1; echo "down rc=$?"'
ls -d "${XDG_RUNTIME_DIR:-/tmp}"/iponic-bridge-"$(id -u)".* 2>/dev/null | wc -l
```
Expected:
- (가) `down rc=0 종료=0`, 로그 끝에 `브리지 끝`, `폴더 지워짐`(down 성공 · 그 폴더를 쓰는 컨테이너 없음일 때만 지움, P-15).
- (나) `나 rc=0`(124면 30초 안에 안 끝난 것), `exited 0`. `137`이면 15초를 넘긴 것이라 결과표에 적는다.
- (다) 걸린 초 10 이하, 상태 `exited`(종료 코드 143 또는 130을 적음). `check_db` 자식이 entrypoint의 신호 전달로 곧 끝났다는 뜻이다.
- (라) `down rc=0`, 걸린 초 10 이하.
- (마) `logs rc=0`, `down rc=0`. 남은 접속 폴더 수 0.

- [ ] **Step 10: D-4 — 거절되는 경우** (빈 포트 `$P`, 브리지가 뜨지 않아야 함)

```bash
# (머리)
# 호스트 스크립트가 막는 것: 종료 1, 문구, 새 컨테이너 없음
env -u IPONIC_MY_DOMAIN bash -c 'tools/run/bridge_docker.sh local up' >"$S/r_nodom.out" 2>&1; echo $? >"$S/r_nodom.rc"
IPONIC_DB_DSN='postgresql://u:x@127.0.0.1/db' run_case r_uri bd local up
IPONIC_WEB_PORT=80a run_case r_port bd local tool order --url "http://127.0.0.1:$P" --account 1 </dev/null
run_case r_real bd real up </dev/null
run_case r_reald bd real up -d </dev/null
for n in r_nodom r_uri r_port r_real r_reald; do echo "$n rc=$(cat "$S/$n.rc")"; done; grep -c 'u:x@' "$S/r_uri.out"; [ -z "$(cid)" ] && echo "컨테이너 없음"
# entrypoint가 막는 것: 문구, "DB 연결됨" 없음, 컨테이너 종료 코드 1
for d in 6 06 0006 102 abc; do IPONIC_MY_DOMAIN=$d run_case "r_dom_$d" bd local up
  echo "$d: $(docker inspect -f '{{.State.ExitCode}}' "$(cid)") $(grep -c 'DB 연결됨' "$S/r_dom_$d.out")"; done
IPONIC_MODE=TEST run_case r_test bd local up; echo "TEST: $(docker inspect -f '{{.State.ExitCode}}' "$(cid)")"
run_case r_realsd bd real tool setup_db </dev/null
run_case r_fake bd local tool fake_fleet </dev/null
for n in r_realsd r_fake; do echo "$n rc=$(cat "$S/$n.rc")"; done
run_case r_down bd down; echo "down rc=$(cat "$S/r_down.rc")"
```
Expected:
- 호스트 쪽 다섯 경우는 rc 1이고 각 문구가 나온다(`개인 도메인 번호…`, `service=이름 꼴만…`, `IPONIC_WEB_PORT는 1 ~ 65535의 숫자여야 합니다`, `터미널에서만…` 둘). `u:x@` 0개, `컨테이너 없음`.
- entrypoint 쪽은 도메인 다섯 경우 모두 `1 0`(종료 코드 1, `DB 연결됨` 없음)이고 도메인 문구가 나온다. `TEST: 1`.
- `r_realsd` · `r_fake`는 rc 1과 각 문구. `real` 경우는 망에 붙지 않고 끝난다(도구 이름 검사가 source 앞).
- `down rc=0`.

- [ ] **Step 11: D-9 일부 — 호스트 경로**

Run: `tmux ls; curl -s -o /dev/null -w '%{http_code}\n' 'http://127.0.0.1:8000/api/snapshot?view=admin'; git diff --stat origin/dev -- tools/run`
Expected: `iponic-ds` · `iponic-real` · `iponic-fake`가 그대로 있고 8000이 200(읽기만 함). `tools/run`은 `bridge_docker.sh` 추가만. tmuxp를 다시 띄우는 확인은 하지 않고 "사용자 확인 필요"로 적는다.

- [ ] **Step 12: 정리와 README 채우기**

지우는 것은 이번에 만든 `$DB`와 `$R` 둘뿐이고, 기록된 것만 지운다. DB는 **시험 계정 자신의 권한으로** 지운다(postgres 강제 삭제를 쓰지 않음). 어느 단계든 실패하면 `$S`와 기록을 그대로 두고 멈춘 뒤 사용자에게 알린다.
```bash
# (머리) — Step 1이 ACC 등을 기록하기 전에 멈췄어도 lib.sh는 읽힘. ROID가 기록되지 않았으면 lib.sh가 멈추고, 그때는 사용자에게 알림
run_case cl_down bd down; need test "$(cat "$S/cl_down.rc")" = 0
o=$(docker ps -aq --filter label=com.docker.compose.project=iponic-bridge) && [ -z "$o" ] || { echo "멈춤: 시험 컨테이너가 남음" >&2; exit 1; }
[[ $DB =~ ^ifp_docker_[0-9a-f]{8}_test$ && $R =~ ^ifp_docker_[0-9a-f]{8}$ && $ROID =~ ^[0-9]+$ ]] || { echo "멈춤: 기록 값 모양 이상" >&2; exit 1; }
if [ -n "${OID:-}" ]; then
  cur=$(owned_oid) || { echo "멈춤: 주인 조회 실패" >&2; exit 1; }
  if [ "$cur" = "$OID" ]; then
    ~/venv/iponic/bin/python -I -c 'import sys, psycopg
with psycopg.connect("service=ifp_docker_t dbname=postgres", autocommit=True) as c:
    c.execute("DROP DATABASE " + sys.argv[1] + " WITH (FORCE)")' "$DB" || { echo "멈춤: 시험 계정으로 DB를 지우지 못함" >&2; exit 1; }
  elif [ -n "$cur" ]; then echo "멈춤: oid가 기록과 다름($cur ≠ $OID)" >&2; exit 1; fi
fi
n=$(db_count) || { echo "멈춤: DB 조회 실패" >&2; exit 1; }
[ "$n" = 0 ] || { echo "멈춤: $DB가 남음(기록되지 않은 것은 지우지 않음) — 사용자에게 알림" >&2; exit 1; }
r=$(dbq -c "select oid from pg_roles where rolname='$R'") || { echo "멈춤: 계정 조회 실패" >&2; exit 1; }
if [ -n "$r" ]; then
  [ "$r" = "$ROID" ] || { echo "멈춤: 계정 oid가 기록과 다름" >&2; exit 1; }
  printf 'DROP ROLE %s;\n' "$R" | dbq >/dev/null || { echo "멈춤: 계정을 지우지 못함" >&2; exit 1; }
fi
r=$(dbq -c "select count(*) from pg_roles where rolname='$R'") && [ "$r" = 0 ] || { echo "멈춤: 계정이 남음" >&2; exit 1; }
echo "시험 DB · 계정 지워짐"
rm -rf -- "$S" && rm -f "${XDG_RUNTIME_DIR:-/tmp}/iponic-handcheck.path"
```
- `시험 DB · 계정 지워짐`이 나와야 `$S`를 지운다. 계정은 `DROP ROLE`만 postgres로 하되, 이름과 기록한 oid가 같을 때만 한다(계정은 자기 DB를 지울 수 있어도 자기 자신은 지울 수 없음).
- Step 1에서 `ROLE_MADE=1`만 기록되고 `ROID`가 없으면 `lib.sh`가 멈춘다. 그때는 계정 이름(`state.sh`의 `R`)을 사용자에게 알리고 지우지 않는다.
- `bash ~/.claude/hooks/bg-check.sh --print`로 이 손 확인이 띄운 셸이 남지 않았는지 본다. 리스너 · central · fake_fleet · 로그 따라가기는 각 블록의 `trap`이 PID로 껐다.
- README `준비물`의 `(Task 6에서 잼)`을 Step 2에서 잰 값으로 바꾼다.
- 손 확인에서 고친 스크립트가 있으면 해당 Task 시험에 경우를 더한 뒤 `bash docker/bridge/test_bridge_docker.sh`가 `실패 0`인지 본다.

- [ ] **Step 13: 커밋**

```bash
git add docker/bridge/README.md   # 고친 스크립트 · 시험 파일이 있으면 그 경로도
git commit -m "docs(bridge-docker): 첫 빌드 시간 · 이미지 크기, 손 확인에서 고친 것

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

결과표(D-1 ~ D-10: 통과 / 미검증 / 사용자 확인 필요와 까닭)는 컨트롤러 보고에 넣는다. PR은 사용자가 요청할 때 연다. PR 설명에는 "CI 설정은 건드리지 않음"과 이 결과표를 적는다.

---

## 설계 절 → Task 대응

| 설계 절 | 구현 · 확인 Task |
|---|---|
| 1 왜 · 성공 · 우선순위 | Global Constraints(일정), Task 6 D-1 · D-2 |
| 2 배경(결정 3 변경, O-06 줄이기) | Task 5(기록), Task 1 알림 줄, Task 4 README 첫 화면 |
| 3 목표 1 · 2 · 3 · 4 · 5 · 6 | 1 → Task 3 · 2 → Task 1 · 2 · 3 → Task 6 D-2 · 4 → Task 2 · 3 · 5 → Task 1 · 2 · 6 → Task 2 Step 5 · Task 6 D-9 |
| 3 비목표 | Global Constraints(코드 · CI · DB compose 안 고침, restart 없음), Task 3 시험(`restart:` 없음) |
| 3 반목표 | 확인 없는 실물 망 → Task 2 `bd_confirm_real` · 비밀 → Task 2 · 3 · 6 D-6 · 로그 DB 자격 → Task 2 `bd_pgpass_for_port` · `real` setup_db → Task 1 `ep_check_args` · 호스트 경로 → Task 2 Step 5 · Task 6 D-9 · SIGTERM → Task 1 `exec` · `ep_wait_child` · Task 6 D-5 |
| 4.2 파일 · `.dockerignore` | Task 1 ~ 4, `.dockerignore`는 Task 3 |
| 4.3 이미지 | Task 3 (층 차례는 P-4, 시험 의존 빼기는 P-19) |
| 4.4 compose · 근거 · 비밀 · 웹 바인딩 | Task 3(compose), Task 2(접속 폴더, P-15), Task 4(웹 경고) |
| 4.5 entrypoint 1 ~ 6단계 | Task 1 |
| 4.6 bridge_docker.sh | Task 2 |
| 4.7 문서 · 할 일 | Task 4(README · 브리지 README · 개발 규칙 · CLAUDE.md · AGENTS.md), Task 5(설계 검토 사항 · 토의 기록) |
| 4.8 D-1 ~ D-10 | Task 6 |
| 4.9 정한 것 · 설계 판단 · 빌더 판단 | Global Constraints, 빌더 판단(다이제스트 · 층 · 빌드 시간 · Fast DDS)은 Task 3 · 6 |
| 5 제약 · 한계 | Global Constraints, Task 4 README 문제 해결 |

## 계획 판단 (설계가 정하지 않아 계획이 정한 것)

| 번호 | 정한 것 | 까닭 |
|---|---|---|
| P-1 | 시험 파일을 `docker/bridge/test_bridge_docker.sh` 하나로 함. CI에는 넣지 않고 README에 적음 | 설계 4.2가 `tools/run`에 `bridge_docker.sh`만 더하라고 함. 저장소 관례(`test_<이름>.sh`, 가짜 명령을 `PATH`에 둠, `tools/real_pode/transport_cleaner/test_fleet.sh`)를 따름. CI는 고치지 않음 |
| P-2 | 두 스크립트를 함수로 나누고 맨 끝 `BASH_SOURCE` 가드를 둠. 시험은 `ep_call` · `bd_call` 실행기로 부르고, source 실패(99)와 하위 셸 중단을 실패로 셈 | docker 없이 RED/GREEN을 돌리고, 시험 자체가 끊겨도 통과로 보이지 않게 하려는 것 |
| P-3 | 원본 접속 파일은 `PGSERVICEFILE` · `PGPASSFILE`이 있으면 그것, 없으면 `~/.pg_service.conf` · `~/.pgpass`. `setup_db` 확인 첫 줄에 실제로 읽은 경로를 보임 | libpq · `setup_db.py:19`와 같은 차례. 사용자의 `~` 파일을 고치지 않고 손 확인용 시험 섹션을 쓸 수 있음. 읽은 파일을 보여 어느 설정으로 지우는지 알 수 있게 함 |
| P-4 | Dockerfile 층: apt → `package.xml`만 복사해 rosdep → 가상환경 → 패키지마다 복사 · `colcon build --packages-select` | 설계 순서 그대로면 rosdep이 소스 층 뒤에 와서 소스가 바뀔 때마다 apt를 다시 돎. 결과는 `--packages-up-to service_bridge`와 같고, "소스만 바뀌면 소스 층만" 목표를 지킴. D-1이 설치 결과(알림 줄 contract · 화면 파일 · 웹)를 확인함 |
| P-5 | `IPONIC_BRIDGE_ARGS`는 `set -f` + `read -r -a`로 나눔 | 따옴표 없는 펼침은 `*` · `?`를 파일 이름으로 바꿀 수 있음 |
| P-6 | 도구 이름 검사(`real`의 `setup_db` 포함)를 source보다 앞으로 당김 | ROS 환경이 필요 없는 검사라 빨리 끝냄. `real tool setup_db`가 `net_ds.sh`를 source하기 전에 끝남 |
| P-7 | `tool`도 `run --rm --build` | `up`과 같이 늘 지금 소스로 돎(캐시로 빠름). compose 2.40에 있음 |
| P-8 | `estop_url`은 "넘겨도 브리지가 그대로 뜬다"까지만 보고, 값은 아무도 듣지 않는 `127.0.0.1:18199`만 씀 | 설계에는 "선언 안 된 `-p`는 rclpy가 무시한다"는 문장이 **없음**. rclpy 노드는 기본이 `allow_undeclared_parameters=False`이고 선언 안 된 덮어쓰기 값은 쓰지 않음(`bridge_node.py:55`). 실물 8100과 `~/.ros/estop_state.json`에 닿을 길을 없앰 |
| P-9 | 터미널 알림에서 설계 문구의 마크다운 역따옴표만 뺌. 설계가 문구를 정하지 않은 알림은 Task 1 · 2에 적은 계획 문구. 답 읽기는 `IFS= read -r` | 터미널에 마크다운 기호가 보이지 않게 하고, 앞뒤 빈칸이 든 답을 정확히 비교함 |
| P-10 | `+dirty`는 이미지에 들어가는 입력만 봄: 복사하는 소스 경로와 `Dockerfile` · `entrypoint.sh`. README · 셸 시험 · `compose.yaml` · `.dockerignore`는 보지 않음 | 설계 4.3 "커밋 표시"의 "고친 파일"을 이미지 입력으로 읽음(설계 v0.3에 반영). 문서 · 시험만 고친 상태를 dirty로 보이지 않게 함 |
| P-11 | 도메인은 앞 0을 떼고 비면 0, 4자리 이상이면 거절. 웹 포트는 1 ~ 65535 십진수만(`up` · `tool` 공통), `ss` 점유 검사는 `up`에만 하고 실패하면 멈춤 | 정수 넘침 · 빈 값 오류를 막고, compose · uvicorn 영어 오류 전에 알림(설계 4.6) |
| P-12 | D-5 "DB를 끈 채"는 듣지 않는 빈 포트 섹션으로 대신함. `down` 뒤 종료 코드는 `docker wait`로, Ctrl+C는 신호 처리를 기본으로 되돌린 새 세션(`sigrun`)의 그룹에 INT를 보내 흉내 냄. 기다림은 30초 제한 | 실가동 `db-pg-1`을 끄지 않음. `down`이 컨테이너를 지워 `ps -a`로는 볼 수 없음 |
| P-13 | 손 확인의 DB 조회는 `docker exec db-pg-1 psql`로 함. 시험 DB는 시험 계정이 `psycopg`로 지우고, postgres는 이름 · oid가 기록과 같은 시험 계정의 `DROP ROLE`만 함 | 이 PC에 `psql`이 없음. 실가동 DB 서버에서 고정 이름을 지우지 않고, 슈퍼유저 강제 삭제를 쓰지 않음 |
| P-14 | `.pgpass`의 `*` 포트 줄은 뽑지 않음 | 설계 문구("포트 칸이 같은 줄만") 그대로. `setup_db_secrets.sh`는 `55432` 줄을 씀 |
| P-15 | 접속 폴더는 호출마다 `mktemp -d`로 만들고 주인 · 권한 · 링크를 확인함. `setup_db` 확인과 실행이 같은 복사본을 씀. `down`은 컨테이너가 붙인 폴더만(무늬 · 주인 확인 뒤) 지움. 지우는 것은 언제나(`down`, 기동 실패, 신호 종료, 포그라운드 끝) 그 폴더를 쓰는 `iponic-bridge` 컨테이너가 없을 때만이고, `down`은 compose down이 성공해야 함 | 정해진 경로에 `mkdir -p`하면 미리 놓인 링크를 따라 다른 파일을 덮을 수 있음. 확인한 DB와 지우는 DB가 달라질 틈을 없앰. 다른 호출의 폴더를 지우지 않음. 아직 도는 컨테이너의 접속 파일을 지우지 않음 |
| P-16 | D-8은 실행마다 `ifp_docker_<무작위>_test` DB와 `CREATEDB`만 가진 시험 계정 `ifp_docker_<무작위>`를 씀. 이름 조회가 성공하고 0개일 때만 만들고, 조회 오류 · 겹침 · 만들기 실패는 바로 멈춤. oid는 `setup_db`가 성공하고 DB 주인이 이번 계정(oid까지)임을 확인한 뒤에만 기록. 정리는 시험 계정 권한으로 하고 실패하면 기록을 두고 멈춤. 비밀번호는 줄 바꿈 없는 같은 값을 셸 내장 `printf`로 SQL(표준 입력)과 `pgpass`에 씀 | 고정 이름 강제 삭제를 없앰. 슈퍼유저가 아니라 잘못돼도 `ifp_test`를 지울 수 없음. `setup_db`는 `_test`로 끝나는 이름만 받으므로 무작위 부분을 가운데 둠 |
| P-17 | 시험 포트 셋은 숫자 · 서로 다름 · 8000 · 8100 · 18199 · 55432 · 55433 아님을 단언하고, 어긋나면 멈춤(8000으로 물러서지 않음). 포트 겹침은 빈 포트에 띄운 리스너가 듣고 있음을 확인한 뒤 봄. 주소 넣기는 `ws_watch`로만 확인하되, 부르기 전에 이미지 안 `ep_run_tool`이 만드는 인자를 찍어 단언함. `order`는 늘 `--url`을 주고, 보내기 전에 그 포트를 이번 시험 컨테이너가 쥐고 있음을 확인함 | 실가동 8000에 기대거나 잘못 보낸 주문이 운영 DB에 들어갈 길을 없앰. 주소 넣기가 깨져도 읽기 연결조차 8000에 가지 않게 함 |
| P-18 | 두 스크립트 모두 자식을 `( trap - INT QUIT TERM; exec "$@" ) &`로 띄움. entrypoint는 `check_db` 대기 자식에게 INT · TERM을 전달하고 10초 뒤 KILL. `bridge_docker.sh`는 TERM · HUP을 받으면 compose 자식에게 TERM 한 번만 전달하고 INT는 기다리기만 하며, 신호 뒤 30초가 넘으면 KILL하고 `down`을 안내함. 시험 · 손 확인은 신호를 기본으로 되돌리고 새 세션을 만드는 `sigrun`으로 띄우고 `timeout`으로 기다림 | 비대화형 bash의 `&` 자식은 SIGINT를 무시한 채 시작함(이 PC bash 5.2.21에서 확인: 바로 띄우면 SIG_IGN, 하위 셸에서 `trap - INT` 뒤 `exec`하면 기본 처리). `init: true`(tini)는 바로 아래 bash에만 신호를 줌. 터미널 Ctrl+C는 같은 그룹의 compose가 이미 받으므로, 또 보내면 compose가 강제 종료함 |
| P-19 | 이미지 가상환경에는 `pc/requirements.txt`에서 `pytest` · `httpx`를 뺀 목록을 설치함 | 설계 4.3 "시험 의존은 이미지에 넣지 않습니다"(설계 v0.3 가상환경 줄에 반영) |
| P-20 | `.dockerignore` 끝에 `**/.pg_service.conf` · `**/postgres_password`를 더함 | 허용한 폴더 안에 같은 이름의 파일이 생겨도 맥락에 실리지 않게 함 |

## 설계와 다른 곳

P-3 · P-10 · P-11 · P-15 · P-18 · P-19 · P-20(접속 폴더, 원본 파일 순서, 포트 검사, 신호 전달, 시험 의존, `+dirty`, `.dockerignore`)과 D-6 · D-7 · D-8 확인 방법은 설계 v0.3에 반영됐다. 남은 차이는 아래뿐이다.

| 설계 | 계획 | 판단 |
|---|---|---|
| 4.8 D-5 "DB를 끈 채" | 빈 포트 섹션으로 DB 대기를 만듦(실가동 DB를 끄지 않음) | P-12, Task 6 |
| 4.8 D-8 `<PC 이름>_service_bridge_…` | comm 파일 이름은 컨테이너 `socket.gethostname()`으로 확인함 | Task 6 Step 8 |
| 5장 "커밋 · 푸시 · PR은 사용자가 요청할 때만" | 설계 · 계획 선행 커밋과 Task별 코드 커밋을 계획 단계로 둠. 푸시 · PR은 그대로 요청할 때만 | 사용자 승인 12-17 |

## 판 기록

| 판 | 날짜 | 바뀐 것 |
|---|---|---|
| v0.1 | 2026-12-17 | 처음 씀(설계 v0.2 기준, Task 6개, 이 PC 실가동 제약 반영) |
| v0.2 | 2026-12-17 | codex 계획 검토 반영(사용자 승인 12-17). 호출마다 혼자 쓰는 접속 폴더와 확인 · 실행 같은 복사본(C1 · I-1). D-8 시험 전용 계정 · 실행마다 새 이름 · 만든 것만 지움(C2). 빈 포트 리스너 · `order --url` 직접(C3). 비밀 비교는 파일로, 빌드 맥락 확인, `.dockerignore` 두 줄(I-2). compose 명령 고침(I-3). 대기 중 신호 전달과 D-5 앞에서 Ctrl+C(I-4). 시험 실행기 실패 집계(I-5). 가짜 명령 인자 정확 비교 · 글롭 회귀 사례(I-6). 포트 범위 · `ss` 실패(I-7). D-1 두 화면 · 자산 200, 표준 출력 · 오류 나눠 판정, 자리표시자를 변수로(I-8). 호스트 source 단언 · 서비스 호출 시간 제한 · 설치 인터페이스 비교(I-9). D-4 종료 코드 보존(I-10). `estop_url`은 18199(I-11). 시험 의존 빼고 설치(I-12). 선행 커밋 승인 문구(I-13). 도메인 0 · README 검사 종료 코드 · comm 호스트 이름 · 번호 셈 변수 · `+dirty` 범위(Minor). 맨 끝 "설계와 다른 곳" 표 |
| v0.3 | 2026-12-17 | codex 재검토 반영(Critical 2 · Important 6). D-8: 조회 오류 · 이름 겹침 · 만들기 실패는 바로 멈춤, oid는 `setup_db` 성공과 DB 주인(계정 oid) 확인 뒤에만 기록, 정리는 시험 계정 권한 · 실패하면 기록을 두고 멈춤, 비밀번호는 줄 바꿈 없는 같은 값을 표준 입력 SQL과 `pgpass`에(P-16). D-2 · D-3: 호스트 망 단언이 성공해야 `ros2` · central · fake_fleet이 돎(`|| echo` 없앰). 자식 신호: `& ` 자식의 SIGINT 무시를 하위 셸 `trap -` 뒤 `exec`으로 풂, 시험 · 손 확인은 `sigrun`, 기다림 시간 제한(P-18). 접속 폴더는 down 성공 · 쓰는 컨테이너 없음일 때만 지움, 기동 실패 · 신호 종료도 같음(P-15). 포트 값 검사는 공통 · 점유 검사는 `up`만(P-11). 시험 포트 단언 · 8000 물러섬 없음 · 리스너 확인 · `order` 전 포트 주인 확인 · `ws_watch` 주소 미리 단언(P-17). D-6: 출처별 비밀 추출 단언, `.pgpass` 이스케이프 풀기, `grep` 1 · 0 · 2 구분. 손 확인 블록은 `lib.sh` · `state.sh`로 이어 돌림. 설계 v0.3과 맞춤: 맨 위 판 줄, 설계 인용을 절 이름으로, "설계와 다른 곳" 표를 남은 차이만으로 |
