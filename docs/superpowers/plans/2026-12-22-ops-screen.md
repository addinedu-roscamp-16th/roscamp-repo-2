# 운영 화면 1차 구현 계획 (로드맵 9장 단계 1-a · 1-b)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `feat/bridge-docker` · `feat/fleet-launcher`를 `dev`에 넣고, 관제 PC `127.0.0.1:50001`에서만 열리는 운영 화면으로 브리지 · DB 컨테이너를 켜고 끄며 브리지 · DB · 주행 관제 · central · 디스커버리 서버 상태와 최근 로그, 조작 이력을 봅니다.

**Architecture:** 운영 화면은 호스트 프로세스 하나(FastAPI + uvicorn, `~/venv/iponic`)입니다. 판단은 순수 함수 모듈 `ops_core.py`, 명령 실행은 주입한 실행기를 쓰는 `ops_sys.py`, HTTP는 `ops_web.py`에 둡니다. 주행 관제 상태는 `tools/run/fleet_launcher_core` · `fleet_launcher_sys`를 그대로 import해 읽습니다. 브리지는 `tools/run/bridge_docker.sh`, DB는 `docker compose -f design/db/compose.yaml`만 부릅니다.

**Tech Stack:** Python 3.12, FastAPI 0.165.0 · uvicorn 0.54.0 · httpx 0.28.1(`pc/requirements.txt`, 새 의존 없음), pytest, bash, Docker Engine(rootful) · compose v2, tmux.

**Spec:** `docs/superpowers/specs/2026-12-22-lan-container-operations-design.md` v0.3

## Global Constraints

- 운영 화면 바인딩은 `127.0.0.1:50001` 고정(로그 서버 8090과 겹치지 않게, 사용자 12-22). 설정으로 바꾸는 칸을 두지 않음(설계 2장). 포트를 이미 누가 쓰면 `main()`이 "포트 50001을 다른 프로그램이 쓰고 있습니다"를 표준 오류에 찍고 종료 코드 1.
- 받는 `Host` 머리: `127.0.0.1:50001` · `localhost:50001`. 상태를 바꾸는 요청은 `POST`만, `Origin`은 `http://127.0.0.1:50001` · `http://localhost:50001`만(설계 2장).
- 허용 조작은 (DB 켜기 · 끄기), (브리지 켜기 `local` · `real` · 끄기)뿐. 주행 관제는 상태만(설계 2장 표, 3-1).
- `real` 브리지는 화면 확인 창에서 [계속]을 누른 호출에만 `bridge_docker.sh real up -d --confirmed-real`로 켬. 확인 방식으로 환경 변수를 쓰지 않음(설계 2장 "실물 망 확인 질문", 6장 6번, 사용자 12-22).
- DB 끄기는 `docker compose … stop`. `down`, `down -v`, 볼륨 삭제 명령을 코드 어디에도 쓰지 않음(설계 2장).
- 운영 화면은 주문 DB를 쓰지 않고, 브리지가 꺼져도 열림(설계 1-2).
- 조작 이력: `~/.local/state/iponic/ops_history.jsonl`, 한 줄 JSON. 비밀번호 · DSN 값은 남기지 않음(설계 2장).
- 상태 다시 읽기 5초, 로그는 마지막 200줄, 요청할 때만 읽음(설계 4-3).
- 화면 글은 화면에 보이는 말로 씀: "주행 관제"(fleet 아님), "비상정지"(estop 아님). 코드 값(`RUN` · `PAUSE` 등)은 괄호 안에만.
- ROS · rclpy를 import하지 않음(CI pytest 작업은 ROS 없이 돎).
- 브리지 · fleet · central · 비상정지 노드 코드는 고치지 않음. `tools/run/` 기존 파일은 Task 3(`bridge_docker.sh`) 밖에서 고치지 않음.
- 빌드 확인은 `cd ~/iponic_ws && colcon build`(symlink 없이). 이 계획은 colcon 패키지를 더하지 않음.
- push · PR은 사용자가 요청할 때만.

## Review Focus

1. **브리지가 이미 떠 있는데 다른 경로로 떠 있음**: 호스트 tmuxp 브리지(`iponic-real` 세션)가 돌 때 [브리지 켜기]는 "외부 실행"을 이유로 막혀야 하고, 컨테이너가 켜져 있다고 보이면 안 됨 → Task 5 `test_host_bridge_is_external`, Task 4 `test_bridge_start_blocked_by_external`.
2. **상태 읽기 명령 자체가 실패**(docker 데몬 꺼짐, 권한 없음): "꺼짐"이 아니라 "확인 불가"여야 하고, 확인 불가인 상대가 있으면 DB 끄기를 막아야 함 → Task 5 `test_docker_failure_is_unknown`, Task 4 `test_db_stop_blocked_when_bridge_unknown`.
3. **브리지 켜기가 오래 걸림**(첫 빌드 107초): 그동안 두 번째 클릭은 실행되지 않고 "처리 중"이어야 하며 상태 읽기는 계속 응답해야 함 → Task 6 `test_second_action_while_busy_is_409`, `test_state_answers_while_busy`.
4. **다른 사이트가 브라우저를 시켜 POST**: `Origin`이 없거나 다르면 403, `Host`가 다르면(DNS 재바인딩) GET도 403 → Task 4 `test_request_refusal_*`, Task 6 `test_cross_origin_post_is_403`.
5. **환경 변수 없이 운영 화면을 띄움**: `IPONIC_DB_DSN`이 없으면 브리지 켜기가 막히고 까닭이 보여야 함(bridge_docker.sh가 터미널 없이 실패하는 것으로 넘기지 않음) → Task 4 `test_bridge_start_needs_dsn`.

---

## 파일 구조

| 파일 | 책임 |
|---|---|
| `tools/ops/ops_core.py` (새) | 상태 자료형, 요청 검사, 조작 해석, 막는 조건, 응답 JSON, 이력 줄. 명령을 실행하지 않음 |
| `tools/ops/ops_sys.py` (새) | docker · tmux · /proc · 소켓 · HTTP로 상태를 읽고 허용된 명령을 실행. 실행기 주입 |
| `tools/ops/ops_web.py` (새) | FastAPI 앱, 조작 잠금 · 뒤에서 실행, 이력 파일, `main()` |
| `tools/ops/static/index.html` · `ops.js` · `ops.css` (새) | 화면 |
| `tools/ops/test/test_ops_core.py` · `test_ops_sys.py` · `test_ops_web.py` (새) | pytest(ROS 없이) |
| `tools/ops/README.md` (새) | 띄우는 법 · SSH 포트 전달 · 한계 |
| `tools/run/bridge_docker.sh`, `docker/bridge/test_bridge_docker.sh`, `docker/bridge/README.md` (Task 3) | `real up`의 `--confirmed-real` 인자 |
| `.github/workflows/ci.yml`, `docs/CI_안내.md` | 시험 단계 하나 |
| `CLAUDE.md` · `AGENTS.md` | 안내판 한 줄 |
| `reports/스프린트_8회차/주문-운영-로드맵.md` | 9장을 설계 v0.3에 맞춤(R-1). 이 브랜치에 커밋하지 않음(사용자 12-22) |

시험 실행 명령(모든 Task 공통): `PYTHONPATH=tools/ops:tools/run ~/venv/iponic/bin/python -m pytest tools/ops/test -q`

---

### Task 1: `feat/bridge-docker`를 최신 `dev`에 맞추고 PR 준비

**Files:** 브랜치 전체(코드 변경 없음, 충돌이 나면 그 파일만)

- [x] **Step 1: `dev` 최신에서 새 브랜치를 만들고 `feat/bridge-docker`를 병합으로 가져옴**(사용자 12-22. 원래 `feat/bridge-docker`는 그대로 둠)

```bash
cd /home/ane/dev_ws/roscamp-repo-2
git fetch origin
git switch -c feat/sprint8-bridge-docker origin/dev
git merge --no-ff feat/bridge-docker
```
Expected: 충돌 없음(로드맵 9-1의 `merge-tree` 결과). 충돌이 나면 멈추고 사용자에게 알림. 이 설계 · 계획 두 문서는 같은 브랜치에 따로 커밋. PR 병합 방식은 "Create a merge commit"(9개 커밋의 설계 판 · Q-30 이력을 남김).

- [x] **Step 2: 셸 시험**(12-22: 통과 472 · 실패 0. 같은 날 `docker compose … build`로 이미지 빌드 확인, 1.65GB)

Run: `bash docker/bridge/test_bridge_docker.sh`
Expected: 마지막 줄에 실패 0

- [x] **Step 3: 손 확인(사용자와)** — `IPONIC_MY_DOMAIN=<개인 도메인> IPONIC_DB_DSN=service=ifp_test tools/run/bridge_docker.sh local up -d` → `curl -s 127.0.0.1:8000/api/snapshot?view=admin | head -c 200` → `bridge_docker.sh down`. 기존 `tmuxp load tools/run/tmuxp_1cha_local.yaml` 경로도 한 번 켜고 끔.
  - 12-22 결과(사용자): `local up -d` 알림 줄 `도메인 45, 서버 '없음', 모드 NORMAL, contract 1.10, 커밋 8f619d80`, 로그 `DB 연결됨`. `/api/snapshot?view=admin`의 `work_state` 응답. 호스트 central(`~/iponic_ws`, contract 1.10)을 띄우자 브리지가 central 상태 CONNECTING → SYNCING → RUNNING을 받고 central도 브리지 서비스 응답으로 RUNNING(양방향). `down` 뒤 컨테이너 · 접속 폴더 남지 않음. `tmuxp_1cha_local.yaml`로 켜서 스냅샷 응답 확인 뒤 `stop_1cha.sh`로 닫음

- [ ] **Step 4: PR은 Task 7까지 끝난 뒤 하나로**(사용자 12-22, 기준 `dev`, 병합 방식 "Create a merge commit", 본문에 Task별 시험 결과).

### Task 2: `feat/fleet-launcher`를 이 브랜치로 병합, 로드맵 고침

**Files:**
- `feat/fleet-launcher` 전체(코드 변경 없음)
- Modify: `reports/스프린트_8회차/주문-운영-로드맵.md` 9-2 · 9-3 · 9-5와 변경 이력(파일만 고치고 이 브랜치에는 커밋하지 않음, 사용자 12-22. Task 2 커밋은 병합 커밋뿐)

- [x] **Step 1: 이 브랜치에 병합**(12-22 `fd5103d`, 충돌 없음, 안내판 둘 같음)

```bash
cd /home/ane/dev_ws/roscamp-repo-2   # feat/sprint8-bridge-docker
git merge --no-ff feat/fleet-launcher
```
Expected: 충돌 없음(로드맵 9-1: 두 브랜치끼리 · 기준과 텍스트 충돌 없음). 있으면 멈추고 알림. `CLAUDE.md` · `AGENTS.md` · `docs/설계/설계_검토_사항.md` · `.github/workflows/ci.yml`이 양쪽에서 바뀌었으므로 병합 뒤 안내판 둘이 같은지 확인.

- [x] **Step 2: pytest(ROS 없는 셸에서)**(12-22: 101건 통과, rclpy import 불가 확인. 브리지 셸 시험도 다시 472건 통과)

Run: `env -i HOME=$HOME PATH=/usr/bin:/bin bash -c 'PYTHONPATH=tools/run python3 -m pytest tools/run/test -q'`
Expected: 모두 통과(ROS source 없이 import되는지도 이것으로 확인)

- [x] **Step 3: 로드맵 9장 고침**(12-22 v0.7, 커밋하지 않음. U8-12 fleet 컨테이너 기록 방식 새로) — 9-2 표를 설계 v0.3 1-1 표의 1차 구성(업무 웹은 브리지가 냄, fleet은 호스트 실행 창, 운영 화면 `127.0.0.1`)으로, 9-3을 설계 5장 단계(1-a · 1-b · 1-c · 2-a ~ 2-c)로, 9-5 U8-09를 "정함: `127.0.0.1` + SSH 포트 전달(사용자 12-22)"로 바꾸고, 9장 머리 링크를 "설계안 v0.3"으로. 변경 이력에 `v0.7` 줄.

- [x] **Step 4: 박정욱 님 협의 문서 초안**(12-22 1판, `참고사항/스프린트_8회차/협의_fleet_실행창_운영화면_2026-12-22_{사람용,AI용}.md`, 커밋하지 않는 초안 폴더)(실행 창 설계 6장, 상황 | 제안, 사람용 · AI용)을 사용자에게 보임. "상황"에 운영 화면이 실행 창 판단 코드로 fleet 상태를 읽기만 하고, 다른 세션의 fleet은 외부 실행으로 표시한다는 줄을 넣음. 보내는 시점은 사용자가 정함.

> Task 2 ~ 7도 같은 브랜치 `feat/sprint8-bridge-docker`에서 이어서 하고, 개발이 끝나면 PR 하나로 올립니다(사용자 12-22). Task 2는 `feat/fleet-launcher`를 이 브랜치에 `git merge --no-ff`로 가져옴(Task 1과 같은 방식). 설계 5장 "도입 시점"에 따라 Task 4 이후는 최종 연동 시험 뒤 착수합니다.

### Task 3: `bridge_docker.sh real up`의 `--confirmed-real` 인자

**Files:**
- Modify: `tools/run/bridge_docker.sh` (`BD_USAGE`, `bd_parse_args`, `bd_confirm_real`, 머리 주석의 쓰는 법)
- Modify: `docker/bridge/test_bridge_docker.sh` (`# ---- bd_parse_args ----` · `# ---- bd_confirm_real ----` 묶음)
- Modify: `docker/bridge/README.md` real 절
- Modify: `docs/설계/설계_검토_사항.md` Q-30 "고친 곳", `docs/superpowers/specs/2026-12-17-bridge-docker-design.md` 4.6 · 판 기록(각 한 줄: "12-22 `real up --confirmed-real` 추가(사용자), 터미널 질문은 그대로")

**Interfaces:**
- Produces: `bridge_docker.sh real up [-d] [--confirmed-real]`(두 인자 순서 무관, 각각 한 번). 전역 `BD_CONFIRMED_REAL`(0 · 1). Task 5 `OpsProbe.run_action`이 `[… "real", "up", "-d", "--confirmed-real"]`로 부름.

- [x] **Step 1: 실패하는 셸 시험 추가**(12-22: 이 목록에 더해 `real tool … --confirmed-real`은 도구 인자, `--confirmed-real=1` 거절, `bd_main real up -d --confirmed-real` 터미널 없이 compose 부름 · 바깥 `BD_CONFIRMED_REAL=1`로는 안 됨) — `pa` 출력 꼴에 `BD_CONFIRMED_REAL`을 여섯째 칸으로 더하고, 기존 기대값에 `|0`을 붙임.

```bash
  t_eq "인자 real up --confirmed-real" "real|up|0|0||1" "$(bd_call eval "$pa" real up --confirmed-real)"
  t_eq "인자 real up -d --confirmed-real" "real|up|1|0||1" "$(bd_call eval "$pa" real up -d --confirmed-real)"
  t_eq "인자 real up --confirmed-real -d" "real|up|1|0||1" "$(bd_call eval "$pa" real up --confirmed-real -d)"
  t_rc "인자 local up --confirmed-real 거절"     1 bd_call bd_parse_args local up --confirmed-real
  t_rc "인자 real down --confirmed-real 거절"    1 bd_call bd_parse_args real down --confirmed-real
  t_rc "인자 real up --confirmed-real 두 번 거절" 1 bd_call bd_parse_args real up --confirmed-real --confirmed-real
  t_rc "인자 real up -d -d 거절"                 1 bd_call bd_parse_args real up -d -d
  t_rc "real 확인: 인자 있음 + 터미널 아님 → 0" 0 bd_call eval 'BD_CONFIRMED_REAL=1 bd_confirm_real' < /dev/null
  out=$(bd_call eval 'BD_CONFIRMED_REAL=1 bd_confirm_real' 2>&1 < /dev/null)
  t_has "real 확인: 인자로 건너뛰어도 알림 줄은 남김" "$out" "실물 망(도메인"
  t_rc "real 확인: 환경 변수로는 건너뛰지 않음" 1 env BD_CONFIRMED_REAL=1 IPONIC_REAL_CONFIRMED=1 \
       bd_call eval 'bd_parse_args real up && bd_confirm_real' < /dev/null
```

마지막 시험의 뜻: `bd_parse_args`가 `BD_CONFIRMED_REAL`을 늘 0으로 먼저 정하므로, 바깥 환경에 같은 이름이 있어도 인자 없이는 건너뛰지 않음.

- [x] **Step 2: 실패 확인**(12-22: 실패 16) — Run: `bash docker/bridge/test_bridge_docker.sh` Expected: 새 줄들 FAIL
- [x] **Step 3: 구현**(12-22: `bd_parse_up_opts` 도우미) — `bd_parse_args` 맨 앞에서 `BD_CONFIRMED_REAL=0`. `up`은 남은 인자를 돌며 `-d` · `--confirmed-real`를 각각 한 번만 받고, `--confirmed-real`은 `BD_NET`이 `real`일 때만 받음. 그 밖은 쓰는 법 오류. `bd_confirm_real` 맨 앞: `BD_CONFIRMED_REAL`이 1이면 경고 첫 줄(`실물 망(도메인 …, 서버 …)에 붙습니다.`)과 `(--confirmed-real 인자로 확인함)`을 표준 오류에 찍고 0. 그 밖은 지금 그대로. `BD_USAGE`와 머리 주석에 `<local|real> up [-d]` 다음 `real up [-d] [--confirmed-real]`을 적고, 기존 시험 `t_has "쓰는 법" …`의 기대 글도 같이 고침.
- [x] **Step 4: 통과 확인**(12-22: 통과 491 · 실패 0) — Run: `bash docker/bridge/test_bridge_docker.sh` Expected: 실패 0
- [x] **Step 5: README** — `docker/bridge/README.md` real 절에 한 단락: 운영 화면이 확인 창을 거쳐 이 인자를 붙임, 사람이 직접 쓰면 질문을 건너뛰므로 실물 망에 붙는 것을 알고 쓸 것, 환경 변수로는 건너뛸 수 없음.
- [x] **Step 5b: 결정 기록**(브리지 설계 v0.4, 설계 검토 사항 v1.28) — 위 Files의 Q-30 · 브리지 설계 두 곳에 한 줄씩.
- [x] **Step 6: 커밋**(12-22 `952d51b1`) — `git commit -m "feat(bridge-docker): real up --confirmed-real (운영 화면 확인 창용, 사용자 12-22)"`

### Task 4: `ops_core.py` — 상태 자료형과 판단

**Files:**
- Create: `tools/ops/ops_core.py`
- Test: `tools/ops/test/test_ops_core.py`

**Interfaces:**
- Consumes: `fleet_launcher_core.Choice`
- Produces:

```python
OPS_HOST = "127.0.0.1"; OPS_PORT = 50001
ALLOWED_HOSTS = frozenset({"127.0.0.1:50001", "localhost:50001"})
ALLOWED_ORIGINS = frozenset({"http://127.0.0.1:50001", "http://localhost:50001"})
BRIDGE_PORT = 8000; POLL_S = 5; LOG_TAIL = 200
BRIDGE_CONTAINER = "iponic-bridge-bridge-1"; DB_VOLUME = "ifp_orderdb_data"

class Health(Enum): RUNNING = "켜짐"; STOPPED = "꺼짐"; EXTERNAL = "외부 실행"; UNKNOWN = "확인 불가"

@dataclass(frozen=True)
class DbState: health: Health; ready: bool | None; others: tuple[str, ...] = ()   # others: 같은 볼륨을 쓰는 compose 밖 컨테이너 이름
@dataclass(frozen=True)
class BridgeState:
    health: Health                 # 컨테이너 기준. 호스트 tmux 브리지만 있으면 EXTERNAL
    net: str | None                # 컨테이너의 IPONIC_NET
    external: tuple[str, ...]      # 호스트 브리지의 tmux 세션 이름 또는 "프로세스 <pid>"
    port_busy: bool | None         # 8000을 누가 듣는가, None = 못 읽음
    work_state: dict | None        # /api/snapshot?view=admin 의 work_state, None = 응답 없음
@dataclass(frozen=True)
class FleetState: status: str; external: tuple[str, ...]; last_choice: Choice | None
    # status: fleet_launcher_core.Status 값 글("꺼짐" 등) 또는 Health.UNKNOWN.value
@dataclass(frozen=True)
class OpsState: db: DbState; bridge: BridgeState; fleet: FleetState; ds_addr: str; ds_ok: bool | None; read_at: float

@dataclass(frozen=True)
class Action: target: str; verb: str; net: str | None = None; confirmed: bool = False

REAL_WARNING: str   # bridge_docker.sh bd_confirm_real의 두 줄을 한 글로(도메인 · 서버 자리는 format 인자 domain, server). 도메인은 env FLEET_DOMAIN_ID 또는 6, 서버는 OpsState.ds_addr

def request_refusal(method: str, host: str | None, origin: str | None) -> str | None
def parse_action(body: Mapping[str, object]) -> tuple[Action | None, str | None]
def blockers(a: Action, s: OpsState, env: Mapping[str, str], secrets_present: bool) -> tuple[list[str], str | None]
    # (막는 까닭 목록, 확인 질문). 까닭이 있으면 질문은 None
def state_json(s: OpsState) -> dict
def history_record(a: Action, ok: bool, detail: str, user: str, now: float) -> dict
```

- [x] **Step 1: 실패하는 시험 작성**(12-22: 57건. 이 목록에 더해 켜짐·꺼짐·확인 불가 상태에서 다시 켜기·끄기, 포트 사용 중, 까닭 여럿 함께, 본문 꼴 거절, 실물 망은 개인 도메인 불요, `FLEET_DOMAIN_ID` 반영) — 상태는 시험 안의 도우미 `st(**바꿀 칸)`으로 만듦(기본: DB 켜짐 · 준비됨, 브리지 꺼짐 · 포트 비었음 · 외부 없음, 주행 관제 꺼짐, `ds_ok=True`). 고정할 것:

```python
def test_request_refusal_get_ok():           assert request_refusal("GET", "127.0.0.1:50001", None) is None
def test_request_refusal_bad_host():         assert request_refusal("GET", "evil.example:50001", None) == "허용되지 않은 주소입니다"
def test_request_refusal_post_no_origin():   assert request_refusal("POST", "localhost:50001", None) == "허용되지 않은 요청입니다"
def test_request_refusal_post_other_origin():assert request_refusal("POST", "localhost:50001", "http://evil.example") == "허용되지 않은 요청입니다"
def test_request_refusal_post_ok():          assert request_refusal("POST", "localhost:50001", "http://localhost:50001") is None

def test_parse_action_rejects_unknown():     assert parse_action({"target": "fleet", "verb": "start"})[1] == "허용되지 않은 조작입니다"
def test_parse_action_bridge_start_needs_net(): assert parse_action({"target": "bridge", "verb": "start"})[1] == "망(local · real)을 고르세요"
def test_parse_action_confirmed_must_be_bool(): assert parse_action({"target": "db", "verb": "stop", "confirmed": "yes"})[1] == "허용되지 않은 조작입니다"

def test_db_stop_blocked_by_bridge():        assert blockers(Action("db", "stop"), st(bridge_health=Health.RUNNING), ENV, True)[0] == ["브리지가 DB를 쓰고 있습니다. 브리지를 먼저 끄세요"]
def test_db_stop_blocked_by_external_bridge(): ...external=("iponic-real",) → 같은 글
def test_db_stop_blocked_when_bridge_unknown(): bridge_health=UNKNOWN → ["브리지 상태를 확인하지 못해 DB를 끄지 않습니다"]
def test_db_start_needs_secret():            secrets_present=False → ["DB 비밀번호 파일이 없습니다. bash tools/db/setup_db_secrets.sh를 먼저 돌리세요"]
def test_db_start_blocked_by_other_volume_user(): db others=("old-pg",) → ["볼륨 ifp_orderdb_data를 다른 컨테이너(old-pg)가 쓰고 있습니다"]
def test_bridge_start_blocked_by_external(): external=("iponic-real",) → ["호스트에서 띄운 브리지가 돌고 있습니다(iponic-real). 그 세션을 먼저 끄세요"]
def test_bridge_start_port_unknown():        port_busy=None → ["웹 포트 8000을 확인하지 못했습니다"]
def test_bridge_start_needs_db():            db ready=False → ["DB가 응답하지 않습니다. DB를 먼저 켜세요"]
def test_bridge_start_needs_dsn():           env={} → ["운영 화면을 띄운 셸에 IPONIC_DB_DSN이 없습니다"]
def test_bridge_local_needs_domain():        net local, env에 IPONIC_MY_DOMAIN 없음 → ["운영 화면을 띄운 셸에 IPONIC_MY_DOMAIN이 없습니다"]
def test_bridge_real_needs_ds():             net real, ds_ok=False → ["디스커버리 서버(192.168.0.252:11811)가 응답하지 않습니다"]
def test_bridge_real_asks_once():            net real, confirmed=False → ([], REAL_WARNING.format(...)) ; confirmed=True → ([], None)
def test_bridge_stop_blocked_when_running(): work_state={"run_mode": "RUN"} → ["서비스가 실행 중입니다(RUN). 관리자 화면에서 [서비스 정지]를 먼저 누르세요"]
def test_bridge_stop_paused_ok():            work_state={"run_mode": "PAUSE"} → ([], None)
def test_bridge_stop_no_answer_asks():       work_state=None, confirmed=False → ([], "브리지가 응답하지 않습니다. 그래도 끌까요?")
def test_bridge_stop_external_refused():     health=EXTERNAL → ["호스트에서 띄운 브리지는 운영 화면에서 끄지 않습니다"]
def test_history_record_has_no_env():        rec = history_record(Action("bridge","start","local"), True, "ok", "ane", 0.0); assert set(rec) == {"at","user","target","verb","net","ok","detail"}
def test_state_json_roundtrips():            json.dumps(state_json(st())) 가 예외 없이 되고 rec["bridge"]["health"] == "꺼짐"
```

- [x] **Step 2: 실패 확인**(12-22 확인) — Run: 공통 시험 명령. Expected: `ModuleNotFoundError: ops_core`
- [x] **Step 3: 구현**(12-22. 계획에 없던 글: "DB가 이미 켜져 있습니다" · "DB가 켜져 있지 않습니다" · "DB 상태를 확인하지 못했습니다" · "브리지가 이미 켜져 있습니다" · "브리지 상태를 확인하지 못했습니다" · "웹 포트 8000을 다른 프로그램이 쓰고 있습니다" · "브리지 컨테이너가 켜져 있지 않습니다") — 위 시그니처대로. `blockers`는 조작별 검사를 위 시험 순서대로 쌓고, 까닭이 하나라도 있으면 질문 없이 돌려줌. 같은 상태에서 까닭이 여럿이면 모두 돌려줌(화면이 다 보임).
- [x] **Step 4: 통과 확인**(12-22: 57 통과, ROS 없는 셸에서도 같음, ruff 0.17.6 깨끗) — Expected: 모두 PASS
- [x] **Step 5: 커밋**(12-22 `a82ce94b`) — `git add tools/ops/ops_core.py tools/ops/test/test_ops_core.py && git commit -m "feat(ops): 운영 화면 판단 — 요청 검사 · 조작 해석 · 막는 조건"`

### Task 5: `ops_sys.py` — 상태 읽기와 명령 실행

**Files:**
- Create: `tools/ops/ops_sys.py`
- Test: `tools/ops/test/test_ops_sys.py`

**Interfaces:**
- Consumes: Task 4 전부; `fleet_launcher_core.{SESSION, SETTINGS_REL, read_procs, owner_session, status_from, default_server, load_settings}`; `fleet_launcher_sys.{Probe, observe, CheckError, default_runner, Runner}`. `owner_session(pid, procs, pane_sessions)`의 셋째 인자는 `Probe.pane_sessions()`(tmux 서버가 없으면 `{}`)
- Produces:

```python
class OpsProbe:
    def __init__(self, repo: Path, run: Runner = default_runner, proc_root: Path = Path("/proc"),
                 http_get: Callable[[str, float], dict | None] = _http_json,
                 tcp_ok: Callable[[str, float], bool] = _tcp_ok, home: Path = Path.home()): ...
    def read_state(self, env: Mapping[str, str]) -> OpsState
    def secrets_present(self) -> bool                      # design/db/secrets/postgres_password 존재
    def logs(self, target: str) -> str                     # "db" | "bridge" | "fleet"
    def run_action(self, a: Action, env: Mapping[str, str]) -> tuple[bool, str]   # (성공, 마지막 출력 20줄)
def is_bridge_argv(argv: Sequence[str]) -> bool            # "-m" 바로 뒤가 "service_bridge.main"
```

명령(시험에서 가짜 실행기로 고정):
- DB 상태: `docker compose -f <repo>/design/db/compose.yaml ps --all --format json` → 서비스 `pg`의 `State`가 `running`이면 RUNNING. 준비: `docker compose -f … exec -T pg pg_isready -U postgres` 반환 0. 볼륨 사용자: `docker ps -a --filter volume=ifp_orderdb_data --format {{.Names}}`에서 compose가 보인 이름을 뺀 것.
- 브리지: `docker inspect -f '{{.State.Status}}|{{range .Config.Env}}{{println .}}{{end}}' iponic-bridge-bridge-1`. "No such object"는 STOPPED, 다른 실패는 UNKNOWN. 외부: `read_procs` 중 `is_bridge_argv`이고 `owner_session`이 있는 것 → 세션 이름, 없으면 `프로세스 <pid>`. 컨테이너 안 프로세스도 호스트 /proc에 보이므로 tmux 자손인 것만 외부로 셈. 포트: `ss -ltnH 'sport = :8000'`. 응답: `http_get("http://127.0.0.1:8000/api/snapshot?view=admin", 2.0)["work_state"]`.
- 주행 관제: `fleet_launcher_sys.Probe(repo, run)` + `observe` → `status_from(obs, None, now).value`. `CheckError`면 UNKNOWN. 외부: `fleet_manager_node` 프로세스 중 주인 세션이 `iponic-fleet`이 아닌 것. 마지막 선택: `load_settings(home / SETTINGS_REL, default_server(repo))`.
- 디스커버리 서버: 주소는 `env["FLEET_DS"]`가 있으면 그것, 없으면 `default_server(repo)`. `tcp_ok(addr, 1.0)`.
- 로그: DB `docker compose -f … logs --tail 200 pg`, 브리지 `docker logs --tail 200 iponic-bridge-bridge-1`, 주행 관제 `tmux capture-pane -p -t =iponic-fleet -S -200`. 실패하면 오류 글 한 줄을 돌려줌(예외를 내지 않음).
- 실행: DB 켜기 `docker compose -f … up -d`, 끄기 `docker compose -f … stop`. 브리지 켜기 `<repo>/tools/run/bridge_docker.sh <net> up -d`, `real`이고 `confirmed`면 끝에 `--confirmed-real`을 붙임(`real`인데 `confirmed`가 거짓이면 실행하지 않고 `(False, "실물 망 확인이 없어 켜지 않습니다")`), 끄기 `… down`. 브리지 명령은 `stdin=DEVNULL`, 환경은 `env` 복사본(값을 더하거나 빼지 않음), 시간 한도 900초, DB 명령 120초.

- [x] **Step 1: 실패하는 시험 작성**(12-23: 55건. 이 목록에 더해 DB 준비 안 됨 · 꺼진 컨테이너 · 볼륨 확인 실패와 JSON 아님은 확인 불가, 포트 사용 중 · 못 읽음, tmux 서버 없음은 정상 · 다른 tmux 실패는 브리지 확인 불가, 마지막 선택 없음, 디스커버리 주소 없음은 `ds_ok=None`, 실패 출력 20줄, 시간 초과, 로그 대상 밖) — 가짜 실행기 `FakeRun({tuple(cmd 앞부분): CompletedProcess})`, 가짜 `/proc`은 `tmp_path`에 `<pid>/cmdline` · `stat`(fleet_launcher 시험과 같은 방식, `tools/run/test/test_fleet_launcher_sys.py`의 도우미를 본뜸).

```python
def test_db_running_and_ready(): ... assert s.db == DbState(Health.RUNNING, True, ())
def test_db_stopped_when_no_container(): ps 출력 "" → DbState(Health.STOPPED, None, ())   # 준비는 묻지 않음
def test_docker_failure_is_unknown(): docker 반환 1, stderr "Cannot connect to the Docker daemon" → db.health == bridge.health == Health.UNKNOWN
def test_bridge_container_running_reads_net(): inspect "running|IPONIC_NET=real\n..." → health RUNNING, net "real"
def test_bridge_no_such_object_is_stopped(): stderr "Error: No such object: iponic-bridge-bridge-1" → STOPPED
def test_host_bridge_is_external(): /proc에 `python3 -m service_bridge.main` 가 tmux 세션 iponic-real 자손 → health EXTERNAL, external ("iponic-real",)
def test_container_bridge_process_not_external(): 같은 argv지만 tmux 자손 아님 + 컨테이너 running → health RUNNING, external ()
def test_bridge_no_http_answer(): http_get None → work_state None
def test_fleet_other_session_is_external(): fleet_manager_node가 iponic-fake 자손 → fleet.external == ("iponic-fake",), status "꺼짐"
def test_fleet_check_error_is_unknown(): tmux 반환 1 stderr "permission denied" → fleet.status == "확인 불가"
def test_ds_uses_env_override(): env FLEET_DS=10.0.0.5:11811 → tcp_ok 가 그 주소로 불림
def test_run_db_stop_uses_stop_not_down(): 불린 명령 == ["docker","compose","-f",f"{repo}/design/db/compose.yaml","stop"]
def test_run_bridge_start_stdin_devnull(): 실행기에 넘어간 kwargs/환경에 IPONIC_DB_DSN 그대로, 명령 [f"{repo}/tools/run/bridge_docker.sh","local","up","-d"]
def test_run_bridge_real_adds_flag(): Action("bridge","start","real",True) → 명령 [f"{repo}/tools/run/bridge_docker.sh","real","up","-d","--confirmed-real"]
def test_real_warning_matches_script_defaults(): env에 FLEET_DS · FLEET_DOMAIN_ID 없음 → 확인 창 글에 "도메인 6"과 `default_server(repo)` 주소가 들어감(스크립트 알림 줄과 같은 기본값). env FLEET_DS=10.0.0.5:11811 FLEET_DOMAIN_ID=43 → 그 두 값
def test_run_bridge_real_unconfirmed_refused(): Action("bridge","start","real",False) → (False, "실물 망 확인이 없어 켜지 않습니다"), 명령 안 불림
def test_run_bridge_local_never_flag(): Action("bridge","start","local",True) → 명령에 "--confirmed-real" 없음
def test_no_down_v_anywhere(): assert "-v" not in 모든 기록된 docker compose 명령   # 설계 2장
def test_logs_failure_is_text(): tmux 실패 → "로그를 읽지 못했습니다(...)" 로 시작하는 글
```

실행기 주입: 브리지 명령에 `stdin` · `env`를 넘겨야 하므로 `OpsProbe`는 실행용으로 `exec_cmd: Callable[[list[str], float, Mapping[str,str]], CompletedProcess[str]]`를 하나 더 받음(기본은 `subprocess.run(cmd, stdin=DEVNULL, capture_output=True, text=True, timeout=t, env=dict(env), cwd=repo)`). 시험은 이 호출을 기록함.

- [x] **Step 2: 실패 확인**(12-23 확인) — Expected: `ModuleNotFoundError: ops_sys`
- [x] **Step 3: 구현**(12-23. 계획과 다르게 정한 것: ① 이 PC docker는 `error: no such object`(소문자)라 대소문자 무시로 봄 ② `compose ps --format json`은 줄마다 객체(2.40) · 배열(옛 판) 둘 다 받음 ③ 브리지 로그는 표준 오류로 나와 `bash -c 'docker logs … 2>&1'`로 합침 ④ tmux 밖 브리지 프로세스는 컨테이너가 없을 때만 `프로세스 <pid>`로 외부(컨테이너 안 프로세스와 구별) ⑤ tmux 조회가 실패하면 브리지도 확인 불가 ⑥ `is_bridge_argv`는 python 인터프리터일 때만(grep -m 제외) ⑦ `home`은 `None`이면 `Path.home()`. 이 PC 실제 읽기: DB 켜짐 · 응답, 브리지 · 주행 관제 꺼짐) — `ops_sys.py` 맨 위에서 `sys.path`에 `Path(__file__).resolve().parents[1] / "run"`을 넣어 `fleet_launcher_*`를 import(실행 때 PYTHONPATH 없이도 되게). `_http_json`은 `urllib.request`(새 의존 없음), 예외 · 200 아님 · JSON 아님이면 None. `_tcp_ok`는 `socket.create_connection`.
- [x] **Step 4: 통과 확인**(12-23: tools/ops 112 통과, ROS 없는 셸에서 tools/run 합쳐 213 통과, ruff 깨끗) — Expected: 모두 PASS
- [x] **Step 5: 커밋**(12-23 `0ec9459d`) — `git commit -m "feat(ops): 운영 화면 상태 읽기 · 허용된 명령 실행"`

### Task 6: `ops_web.py` — HTTP, 잠금, 이력

**Files:**
- Create: `tools/ops/ops_web.py`
- Test: `tools/ops/test/test_ops_web.py`

**Interfaces:**
- Consumes: Task 4 · 5
- Produces:

```python
def create_app(probe: OpsProbe, history: Path, env: Mapping[str, str],
               user: str = getpass.getuser(), clock: Callable[[], float] = time.time) -> FastAPI
def main() -> None           # uvicorn.run(create_app(OpsProbe(repo), ~/.local/state/iponic/ops_history.jsonl, os.environ), host=OPS_HOST, port=OPS_PORT)
```

경로:

| 경로 | 응답 |
|---|---|
| 모든 요청(미들웨어) | `request_refusal` 글이 있으면 403 `{"error": 글}` |
| `GET /` | `static/index.html`. `/static/*`는 그 폴더 |
| `GET /api/state` | `state_json(probe.read_state(env))` + `"busy": {"target","verb","since"} \| null`, `"last": 마지막 이력 줄 \| null`, `"history": 최근 20줄(새것 먼저)` |
| `GET /api/logs/{target}` | `db` · `bridge` · `fleet`만, 그 밖 404. `{"text": probe.logs(target)}` |
| `POST /api/action` | 해석 실패 400 `{"error"}`, 잠금 중 409 `{"error": "처리 중입니다"}`, 막힘 200 `{"blocked": [...]}`, 확인 필요 200 `{"confirm": 글}`, 시작 202 `{"accepted": true}` |

- 잠금은 `threading.Lock().acquire(blocking=False)`. 막는 조건 검사는 잠금을 잡은 뒤 새로 읽은 상태로 함(화면의 오래된 상태로 판단하지 않음). 실행은 `threading.Thread(daemon=True)`에서 `probe.run_action` → 이력 한 줄 덧붙임 → 잠금 풂.
- 이력 파일: 폴더가 없으면 `mkdir(parents=True, mode=0o700)`, 덧붙일 때 `open(..., "a")`. 읽을 때 깨진 줄은 건너뜀.
- 운영 화면 자신이 다시 켜져도 잠금 · 진행 중 표시는 메모리뿐이라 사라짐. 상태는 다시 읽기로 복구(설계 2장 직렬화).

- [x] **Step 1: 실패하는 시험 작성**(12-23: 20건. 이 목록에 더해 Origin 없는 POST 403, `/docs` · `/openapi.json` 닫힘, JSON 아닌 본문 400, 실행 중 예외도 이력 · 잠금 풂, 이력 최근 20줄 새것 먼저 · 깨진 줄 건너뜀, 이력 폴더 0700, `/` 화면 파일, `main` 포트 사용 중 종료 1 · `127.0.0.1:50001` 바인딩) — `fastapi.testclient.TestClient(app, base_url="http://127.0.0.1:50001")`, 가짜 probe(상태를 돌려주고 `run_action`은 `threading.Event`를 기다리게 할 수 있음).

```python
def test_state_ok(): r = c.get("/api/state"); assert r.status_code == 200 and r.json()["busy"] is None
def test_bad_host_is_403(): c.get("/api/state", headers={"host": "evil.example:50001"}).status_code == 403
def test_cross_origin_post_is_403(): c.post("/api/action", json=..., headers={"origin": "http://evil.example"}).status_code == 403
def test_unknown_action_is_400(): ...{"target": "fleet", "verb": "stop"} → 400
def test_blocked_returns_reasons(): probe 상태: 브리지 켜짐 → POST db stop → 200, "blocked" == ["브리지가 DB를 쓰고 있습니다. 브리지를 먼저 끄세요"], run_action 안 불림
def test_confirm_then_accept(): 브리지 응답 없음 → bridge stop → {"confirm": ...}; 같은 요청 + confirmed true → 202
def test_second_action_while_busy_is_409(): 첫 POST 202(Event 미설정) → 두 번째 POST 409 "처리 중입니다" → Event.set() 뒤 이력 1줄
def test_state_answers_while_busy(): 위 진행 중에 GET /api/state 200, busy.target == "db"
def test_history_written_without_secrets(): env에 IPONIC_DB_DSN="service=ifp_test" → 이력 파일 내용에 "service=" 가 없음
def test_logs_unknown_target_404(): c.get("/api/logs/central").status_code == 404
def test_real_start_asks_then_runs(): bridge start real → 200 {"confirm": REAL_WARNING 채운 글}, run_action 안 불림; 같은 요청 + confirmed true → 202, run_action이 Action("bridge","start","real",True)로 불림
```

모든 POST 시험은 `headers={"origin": "http://127.0.0.1:50001"}`.

- [x] **Step 2: 실패 확인**(12-23 확인) — Expected: `ModuleNotFoundError: ops_web`
- [x] **Step 3: 구현**(12-23. 더한 것: 이력 `detail`에서 이름에 DSN · PASSWORD · SECRET · TOKEN이 든 환경 값을 `***`로 가림(스크립트 출력에 섞일 때), FastAPI 기본 `/docs` · `/openapi.json` 끔, 조작 판단 · 상태 읽기는 스레드에서(이벤트 루프 막지 않음), `user` 기본값은 호출 때 `getpass.getuser()`. 손으로 띄워 상태 · 주소 거절 · 출처 거절 · 127.0.0.1 바인딩 · 두 번째 실행 종료 1 확인) — 위 표대로.
- [x] **Step 4: 통과 확인**(12-23: tools/ops 132 통과, ROS 없는 셸에서 tools/run 합쳐 233, ruff 깨끗. starlette TestClient의 httpx 지원 종료 예고 경고 1건은 시험 도구 쪽) — Expected: 모두 PASS
- [ ] **Step 5: 커밋** — `git commit -m "feat(ops): 운영 화면 HTTP — 조작 잠금 · 이력 · 로그"`

### Task 7: 화면, 안내, CI

**Files:**
- Create: `tools/ops/static/index.html`, `tools/ops/static/ops.js`, `tools/ops/static/ops.css`, `tools/ops/README.md`
- Modify: `.github/workflows/ci.yml`(pytest 작업, `주행 관제 실행 창 판단` 단계 다음), `docs/CI_안내.md` 단계 목록, `CLAUDE.md` · `AGENTS.md` 안내판 한 줄

- [x] **Step 1: 화면**(12-23. central 칸 이름 · 상태 글은 관리자 화면 `common/words.js`와 같게 "주문 처리(central)" · 연결 중 · 주문판 갱신 중 · 실행 중 · 연결 안 됨. 켜는 중 · 끄는 중은 주황. 이력 없으면 "아직 없습니다", 로그는 열 때 최근 줄로 내림. 시험 2건 더함: 실제 화면 파일 제공, 보이는 글에 fleet · estop 없음. 브라우저로 열어 콘솔 오류 없음 · [로그] 확인) — 칸 다섯(DB, 브리지, 주행 관제, central, 디스커버리 서버). 칸마다 상태 글과 색(켜짐 녹색, 꺼짐 회색, 외부 실행 파랑, 확인 불가 · 이상 빨강), 브리지 칸에 운영 모드(`system_mode`) · 서비스 실행(`run_mode`) · 실행 망을 따로. 버튼: DB [켜기] [끄기], 브리지 망 고르기(`local` · `real`) + [켜기] [끄기]. 주행 관제 칸은 버튼 없이 "켜고 끄기는 관제 PC의 주행 관제 실행 창(`python3 tools/run/fleet_launcher.py`)에서"와 마지막으로 고른 값(실행 중인 값과 다를 수 있음), 꺼져 있으면 "주행 관제가 꺼져 있는 동안 비상정지 장치도 꺼져, 관리자 화면에서 [작업 시작]이 막힙니다". 아래에 막힌 까닭 · 확인 질문(`confirm` → 확인 창 → `confirmed: true`로 다시 보냄), 진행 중 표시, 최근 이력 20줄, 칸마다 [로그] 버튼(누를 때만 `/api/logs`). 5초마다 `/api/state`. `fetch`는 같은 출처라 `Origin`이 자동으로 붙음.
- [x] **Step 2: README**(12-23, 한계 · 이력 가림 한계 포함, 안내판 CLAUDE.md · AGENTS.md 한 줄) — 띄우기: `cd <저장소 뿌리> && export IPONIC_DB_DSN=service=ifp_test IPONIC_DB_DSN_TEST=service=ifp_mode_test IPONIC_MY_DOMAIN=<개인 도메인> && ~/venv/iponic/bin/python tools/ops/ops_web.py`(tmux 세션 `iponic-ops` 권장). 다른 PC: `ssh -N -L 50001:127.0.0.1:50001 <계정>@<관제 PC>` 뒤 `http://127.0.0.1:50001`. 한계: 주행 관제 켜고 끄기 없음, LAN 직접 접속 없음. `real` 브리지는 확인 창을 거쳐 `--confirmed-real`로 켬(설계 5장 2-a · 2-b).
- [x] **Step 3: CI 단계**(12-23, `docs/CI_안내.md` v1.3 9묶음 · 내 PC 명령 한 줄)

```yaml
      - name: 운영 화면 판단 (tools/ops/test)
        if: ${{ !cancelled() && steps.deps.outcome == 'success' }}
        run: PYTHONPATH=tools/ops:tools/run python -m pytest tools/ops/test -q
```
- [x] **Step 4: 확인**(12-23: ruff 깨끗, ROS 없는 셸 134 통과, ci.yml YAML 읽힘) — Run: `ruff check tools/ops && env -i HOME=$HOME PATH=/usr/bin:/bin:$HOME/venv/iponic/bin bash -c 'PYTHONPATH=tools/ops:tools/run python -m pytest tools/ops/test -q'` Expected: ruff 깨끗, 시험 통과(ROS 없는 환경).
- [x] **Step 5: 손 확인(사용자와, 설계 5장 1-b 인수 기준)**(12-23 사용자 확인: 1 이 PC · Windows PC에서 SSH 포트 전달로 열림, 2 다른 출처 POST 403, 3 DB 켜기 막힘 · 브리지 local 켜는 동안 처리 중 · DB 끄기 막힘, 4 시험 모드 주문 출고 완료, 5 RUN 동안 브리지 끄기 막힘 → 정지 뒤 끔 → DB 끔 · 볼륨 남음 · 다시 켬, 6 tmuxp 브리지 외부 실행 · 켜기 · 끄기 막힘. worktree에서 띄울 때 `design/db/secrets`를 메인 checkout으로 링크해야 DB 켜기가 됨 — 링크는 gitignore에 걸리지 않으니 커밋하지 않음)
  1. 관제 PC 브라우저에서 `http://127.0.0.1:50001` 열림, 다른 PC에서 SSH 포트 전달로 열림.
  2. `curl -X POST -H 'Origin: http://evil.example' -H 'Content-Type: application/json' -d '{"target":"db","verb":"stop"}' 127.0.0.1:50001/api/action` → 403.
  3. DB 켜기 → 브리지 `local` 켜기(첫 빌드 동안 [켜기]를 다시 눌러 "처리 중" 확인) → 브리지가 도는 동안 DB 끄기가 막힘.
  4. 시험 모드 DB로 주문 한 건이 출고 완료까지(기존 `docs/시험_모드_실행_안내.md` 절차, 주행 관제는 실행 창으로 목업).
  5. 관리자 화면 [서비스 정지] 전에는 브리지 끄기가 막힘 → 정지 뒤 끔 → DB 끔. 끈 뒤에도 운영 화면 상태가 보임. `docker volume ls`에 `ifp_orderdb_data`가 남음.
  6. tmuxp 브리지(`iponic-real` 또는 `iponic-1cha-local`)를 띄운 채 운영 화면에서 브리지가 "외부 실행"으로 보이고 켜기 · 끄기가 막힘.
- [x] **Step 6: 커밋** — `git commit -m "feat(ops): 운영 화면 화면 · 안내 · CI 단계"`

---

## 이 계획에 넣지 않은 것 (설계 5장)

- 1-c fleet 컨테이너: 박정욱 님 협의와 Q-30 갱신 뒤 별도 설계 판. 그때 설계 7장 R-3의 네 경로(`~/.ros/estop_state.json`, `~/iponic_logs/comm`, fleet 기록 파일, ROS 로그)를 호스트 폴더로 붙이고 호스트 uid로 실행.
- 2-a 운영 화면에서 주행 관제 켜고 끄기, 2-b LAN 직접 접속, 2-c 업무 웹 분리.
