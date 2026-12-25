# 운영 화면 Pode 연결 준비 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 운영 화면에서 실물 Pode를 한 대씩 띄우고(bag · 주행 스택 · READY · 카메라 송출), 상태를 보이고, 한 번에 내립니다. Pode 안의 `HOME`으로 정규판 · 시험판을 고릅니다.

**Architecture:** PC 스크립트 `tools/ops/pode_connect.sh`가 SSH로 로봇에 깔린 `nav2fleet_real/` 스크립트를 부르고 진행을 세션 폴더의 상태 파일에 씁니다. 운영 화면은 판단(`ops_core`) → 세션 폴더 · 스크립트 실행(`ops_sys`) → HTTP · 화면(`ops_web`, `static/`) 순서로 넓히고, 상태 파일을 읽기만 합니다(SSH는 스크립트만).

**Tech Stack:** bash, OpenSSH(BatchMode), Python 3.12, FastAPI(새 의존 없음), pytest.

**Spec:** `docs/superpowers/specs/2026-12-24-pode-connect-design.md` v0.5 (구현 뒤 v0.6으로 맞춤. 이 계획과 어긋나면 설계 v0.6이 우선)

## Global Constraints

- 로봇 쪽 스크립트(`tools/real_pode/*`, `pode/pode_vision/scripts/camera_tx.sh`)는 고치지 않음. 배포판 경로 `<HOME>/nav2fleet_real/`에서 부름(설계 2장, 4-2).
- 원격 명령은 로그인 셸 안에서 `export HOME=<Pode HOME>`(비우면 넣지 않음) → `cd "$HOME/nav2fleet_real"` 순서. 값은 모두 `printf %q`로 인용(설계 4-1, 4-2).
- SSH는 `-o BatchMode=yes -o ConnectTimeout=5`. 비밀번호를 묻지 않음.
- 주행 스택 고정 값: `CLEANER=0 MPPI=0 DOCK_STUB=1 ESTOP_REQUIRED=1`, 그리고 `DISCOVERY_SERVER=<서버>`, 두 대 이상이면 `PEER_ROBOTS=<고른 Pode, 쉼표>`(설계 4-3, 사용자 12-24).
- bag과 로봇 ROS 확인에는 `DISCOVERY_SERVER=<서버> SUPER=1`(설계 4-2 v0.2).
- 연결 중 로봇 상태는 `ESTOP` 또는 `IDLE`이면 준비됨(설계 4-2 v0.2).
- 시작 자리: P-1 `0.12 0.10`, P-2 `0.38 0.10`, P-3 `0.64 0.10`, 방향 `1.5708`. 처음 값 Pode1 = P-2, Pode2 = P-1, Pode3 = P-3(설계 4-3).
- 카메라 포트는 `config/robots.yaml`의 `udp_port`를 PC가 읽어 인자로 넘김(pode1 4000 · pode2 4001 · pode3 4002).
- 제한 시간: READY 600초, 확인 간격 5초, LOCALIZING 90초, 정지 후 대기 25초, 지켜보기 15초(설계 4-2, 4-4, 4-5). 스크립트 환경 변수 `PC_READY_TIMEOUT` · `PC_POLL_S` · `PC_LOCALIZE_S` · `PC_STOP_WAIT_S` · `PC_WATCH_S`로 바꿀 수 있게 하고(시험은 0 · 1), 운영 화면은 넘기지 않음.
- 세션 폴더 `~/.local/state/iponic/pode_connect/<세션>/`, 현재 세션 링크 `~/.local/state/iponic/pode_connect/current`, 마지막 값 `~/.local/state/iponic/pode_connect.json`(설계 4-3, 4-4).
- 세션 이름 `sYYYYMMDD-HHMMSS[_메모]`, 메모는 `[A-Za-z0-9_-]{1,20}`(설계 4-4).
- Pode HOME은 비우거나 `^/[A-Za-z0-9._/-]+$`. 로봇 주소는 `^[a-z_][a-z0-9_-]*@[0-9]{1,3}(\.[0-9]{1,3}){3}$`(설계 4-3).
- 운영 화면 바인딩 · Host/Origin 검사 · 조작 잠금 하나 · 이력 파일은 지금 그대로.
- 화면 글은 화면에 보이는 말로(내부 이름 fleet 등 쓰지 않음). 환경변수 이름(`DOCK_STUB` 등)은 그대로 보임(설계 5-3).
- ROS · rclpy를 pytest 대상 모듈에서 import하지 않음(CI pytest는 ROS 없이 돎).
- push · PR은 사용자가 요청할 때만. 커밋은 파일 이름으로 스테이징(`git add -A` 금지, `design/db/secrets` 넣지 않음).

공통 시험 명령:
- 셸: `bash tools/ops/test/test_pode_connect.sh`
- pytest: `PYTHONPATH=tools/ops:tools/run ~/venv/iponic/bin/python -m pytest tools/ops/test -q`
- ruff: `ruff check tools/ops`

## Review Focus

1. **시험판 HOME으로 띄우고 정지**: 정지 · 다시 시작이 세션의 HOME(`session.env`)을 써야 함. 화면 칸이 바뀌어도 → Task 3 `t_stop_uses_session_home`.
2. **셸 문자가 든 값**(`$(…)`, `;`, 띄어쓰기, 따옴표)이 HOME · 주소 · 메모에: 화면 해석이 400, 스크립트도 `session.env`를 거절 → Task 1 `t_session_env_rejects_shell_chars`, Task 4 `test_parse_pode_rejects_bad_home`.
3. **주행 관제가 켜진 채 [연결]**: 막혀야 함(외부 실행 포함) → Task 4 `test_pode_start_blocked_when_fleet_on`.
4. **PID 파일이 카메라가 아닌 프로세스를 가리킴**(로봇 재부팅 뒤 PID 재사용): 끄지 않아야 함 → Task 3 `t_stop_camera_pid_not_gst_untouched`.
5. **띄우는 도중 [정지]**(원격 `start.sh`가 40초 쉬는 중): 원격 `start.sh`가 끝난 뒤 `stop.sh` → Task 3 `t_stop_waits_remote_start`.

---

## 파일 구조

| 파일 | 책임 |
|---|---|
| `tools/ops/pode_connect.sh` (새) | `check` · `start` · `stop` · `restart`. `session.env` 읽기, 원격 명령 만들기, 단계 진행, 상태 파일 쓰기, 지켜보기 |
| `tools/ops/test/test_pode_connect.sh` (새) | 셸 시험(가짜 `ssh`) |
| `tools/ops/ops_core.py` (고침) | `pode` 조작 해석, 막는 조건 · 확인 질문, 주행 관제 켜기의 새 막음 · 알림, 세션 이름 · 자리, 상태 JSON, 이력 줄 |
| `tools/ops/ops_sys.py` (고침) | 세션 폴더 쓰기 · 읽기, 스크립트 실행(뒤에서/기다림), PC 주소 처음 값, 카메라 포트, 마지막 값 |
| `tools/ops/ops_web.py` · `static/*` (고침) | 조작 연결, 정지 이력, "Pode 연결 준비" 카드, 로그 |
| 문서 | 사용 안내 4-4 · 4-5 · 1절 · 막힐 때, `tools/ops/README.md`, 컨테이너 설계 v0.6 |

## 상태 파일 모양 (Task 2 · 3이 쓰고 Task 5가 읽음)

모두 `KEY=값` 줄, 값에 줄바꿈 없음, 임시 파일에 쓰고 `mv`로 바꿈.

- `session.env`(운영 화면이 씀, 스크립트가 읽음): `SESSION` · `SERVER` · `PC_IP` · `PODES`(예 `pode1,pode2`) 그리고 Pode마다 `PODE1_HOST` · `PODE1_HOME` · `PODE1_X` · `PODE1_Y` · `PODE1_YAW` · `PODE1_BAG`(0/1) · `PODE1_CAMERA`(0/1) · `PODE1_PORT`(2 · 3도 같음). 이 밖의 키, `=` 없는 줄, 값이 `[A-Za-z0-9@._/:,-]*` 밖이면 스크립트가 거절(종료 2).
- `session.state`(스크립트): `PHASE`(`checking` · `connecting` · `ready` · `stopping` · `stopped` · `failed`), `WAITING`(지금 다루는 Pode 또는 빈 값), `AT`(epoch).
- `<podeN>.state`(스크립트): `STEP`(`ssh` · `deploy` · `overlap` · `bag` · `start` · `ready` · `status` · `camera` · `watch` · `stop`), `RESULT`(`run` · `ok` · `fail` · `skip` · `unknown`), `AT`, `MSG`(한 줄, 160자 이하), `HOME`(풀린 절대 경로), `BAG_PATH`, `BAG_SIZE`, `ROBOT_STATE`.
- `runner.pid`: 뒤에서 도는 스크립트의 PID(스크립트가 `$$`를 씀).
- `lock`: `start` · `restart` · `stop`이 `flock`으로 잡는 잠금 파일(웹 · 터미널 공용).
- `run.log`: 스크립트 표준 출력 · 오류.

---

### Task 1: `pode_connect.sh` 뼈대 · `check`

**Files:**
- Create: `tools/ops/pode_connect.sh`, `tools/ops/test/test_pode_connect.sh`

**Interfaces:**
- Produces: `pode_connect.sh check <세션 폴더>`(종료 0 = 모든 Pode 1 ~ 3단계 통과, 1 = 실패, 2 = 쓰는 법 · 입력 오류). 함수(시험이 `source`해서 부름, 스크립트는 `[ "${BASH_SOURCE[0]}" = "$0" ]`일 때만 main): `load_session DIR`, `remote_cmd HOME INNER`(SSH에 넘길 문자열 하나를 찍음), `rssh PODE INNER`, `write_state FILE KEY=VAL…`.

- [ ] **Step 1: 시험 틀과 실패하는 시험 쓰기**

시험 틀은 `docker/fleet/test_fleet_docker.sh`와 같은 꼴(`t_eq` · `t_has` · `t_lacks` · `t_rc`, 마지막 줄 "통과 N · 실패 M"). 가짜 `ssh`를 `$T/bin`에 두고 `PATH` 앞에: 받은 인자를 `$T/ssh.log`에 "ARGS: …"로 덧붙이고, `$T/ssh.rules`(줄마다 `grep -E 패턴<TAB>종료 코드<TAB>표준 출력`)의 첫 맞는 줄로 답함, 없으면 0과 빈 출력.

시험:
- `t_session_env_rejects_unknown_key`: `FOO=1` 줄이면 `check` 종료 2, `ssh.log` 비어 있음.
- `t_session_env_rejects_shell_chars`: `PODE1_HOME=/home/a;rm -rf /`, `PODE1_HOME=$(id)`, `PODE1_HOST=pinky@1.2.3.4 x` 각각 종료 2.
- `t_remote_cmd_home_after_login`: `remote_cmd /home/pinky/ifp_it1218 'true'` 출력이 `bash -lc`로 시작하고 `export HOME=/home/pinky/ifp_it1218`가 `cd "$HOME/nav2fleet_real"`보다 앞.
- `t_remote_cmd_empty_home`: 빈 HOME이면 `export HOME` 없음.
- `t_check_ssh_fail_message`: `ssh.rules`에서 `true$`에 255 → `pode1.state`에 `STEP=ssh RESULT=fail`, `MSG`에 `ssh-copy-id pinky@`.
- `t_check_missing_deploy`: 배포판 확인 명령이 "없음 nav2fleet_ws/install/local_setup.bash"를 찍고 1 → `STEP=deploy RESULT=fail`, `MSG`에 그 이름.
- `t_check_overlap_running`: 겹침 확인이 `pode_fsm`을 찾으면 `STEP=overlap RESULT=fail`, 시작 명령(`start.sh`)을 보내지 않음.
- `t_check_camera_busy_only_when_camera_on`: `PODE1_CAMERA=0`이면 카메라 겹침을 묻지 않음.
- `t_check_all_ok`: 세 Pode 모두 통과면 종료 0, `session.state`의 `PHASE=checking` 뒤 끝에 빈 `WAITING`.

- [ ] **Step 2: 실패 확인** — `bash tools/ops/test/test_pode_connect.sh` → 실패 M > 0(스크립트 없음).

- [ ] **Step 3: 구현**

- `load_session`: 줄 단위 `IFS='=' read -r k v`, 허용 키 목록과 값 패턴 검사, 통과한 값만 연관 배열에. `source` 쓰지 않음.
- 1단계 `rssh pode 'true'`(원격 명령 없이 `ssh … host true`).
- 2단계 원격: 설계 4-2 표의 파일 목록(`camera_tx.sh`는 그 Pode 카메라를 켰을 때만)을 `[ -e ]`로 보고 없는 것을 "없음 <상대 경로>"로 찍고 1. HOME을 풀어 `echo HOME=$HOME`도 찍어 상태 파일 `HOME`에 씀.
- 3단계 원격: `pgrep -af '[p]ode_fsm|[c]ontroller_server'`(있으면 "이미 떠 있습니다: <첫 줄 160자>"), 카메라 켜면 `pgrep -af '[c]amera_tx|[c]am_tx|[g]st-launch'`.

- [ ] **Step 4: 통과 확인** — 같은 명령 → 실패 0. `shellcheck tools/ops/pode_connect.sh`가 있으면 경고 0.

- [ ] **Step 5: 커밋** — `git add tools/ops/pode_connect.sh tools/ops/test/test_pode_connect.sh` → `feat(ops): Pode 연결 스크립트 뼈대와 확인(check)`

### Task 2: `start` — 순서대로 띄우기 · 지켜보기

**Files:**
- Modify: `tools/ops/pode_connect.sh`, `tools/ops/test/test_pode_connect.sh`

**Interfaces:**
- Consumes: Task 1 함수들.
- Produces: `pode_connect.sh start <세션 폴더>`: 세션 폴더 `lock`을 `flock`으로 잡음(못 잡으면 종료 3 "다른 연결 · 정지가 진행 중") → `runner.pid` 씀 → Pode마다 1 ~ 8단계(다음 Pode 1단계 전에 주행 관제 켜짐 확인: `docker inspect iponic-fleet-fleet-1`의 실행 중 또는 `pgrep -f fleet_manager_node`, 켜져 있으면 `PHASE=failed` · `MSG` "주행 관제가 켜져 있어 연결을 멈춤"으로 끝) → 준비된 Pode는 그때부터 `PC_WATCH_S`마다 지켜보기 → 모두 준비되면 `PHASE=ready`(`PC_WATCH_ONCE=1`이면 지켜보기를 한 번 돌고 끝, 시험용). SSH가 `ConnectTimeout` · 명령 제한(`timeout 60 ssh …`)으로 답이 없으면 `RESULT=unknown`, `MSG` "결과 확인 못함". 한 Pode가 1 ~ 7단계에서 실패하면 `PHASE=failed`, `WAITING=<그 Pode>`로 남기고 끝(종료 1). 함수 `start_one PODE`, `stack_env PODE`(5단계 환경 문자열을 찍음).

- [ ] **Step 1: 실패하는 시험 쓰기**
- `t_start_env_values`: 세 Pode면 `start.sh` 원격 명령에 `DISCOVERY_SERVER=192.168.2.252:11811 CLEANER=0 MPPI=0 DOCK_STUB=1 ESTOP_REQUIRED=1 PEER_ROBOTS=pode1,pode2,pode3 ./start.sh pode1 0.38 0.10 1.5708`.
- `t_start_single_pode_no_peer`: 한 대면 `PEER_ROBOTS` 없음.
- `t_bag_before_start`: `PODE1_BAG=1`이면 `ssh.log`에서 `DISCOVERY_SERVER=… SUPER=1 ./bag_record.sh start pode1 <SESSION>`이 `start.sh`보다 앞. `PODE1_BAG=0`이면 `bag_record.sh` 없음, 상태 `STEP=bag RESULT=skip`은 남김.
- `t_ready_waits_new_log`: 가짜가 시작 전 가장 새 로그 이름 `launch_a.log`, 이후 `launch_b.log`와 두 줄을 돌려주면 `STEP=ready RESULT=ok`. 옛 로그(`launch_a.log`)에 두 줄이 있어도 READY로 보지 않음.
- `t_ready_timeout`: `PC_READY_TIMEOUT=0`이고 줄이 없으면 `STEP=ready RESULT=fail`, `MSG`에 "준비되지 않았습니다", 다음 Pode의 `ssh`를 부르지 않음, `PHASE=failed WAITING=pode1`.
- `t_status_estop_is_ready`: 상태 읽기가 `ESTOP`, `estop_required` 참 → `STEP=status RESULT=ok ROBOT_STATE=ESTOP`. `IDLE`도 같음.
- `t_status_estop_required_false_fails`: `False`면 `RESULT=fail`.
- `t_status_localizing_hint`: `PC_LOCALIZE_S=0`, `LOCALIZING`이면 `RESULT=fail`, `MSG`에 "이 Pode만 다시 시작".
- `t_camera_cmd_and_pid`: `PODE1_CAMERA=1 PODE1_PORT=4000 PC_IP=192.168.2.20` → `setsid nohup ./camera_tx.sh 192.168.2.20 4000`와 `logs/camera_tx.pid`가 원격 명령에 들어감.
- `t_camera_dead_continues`: 살아 있음 확인이 1이면 `STEP=camera RESULT=fail`인데 다음 Pode로 넘어가고 끝에 `PHASE=ready`.
- `t_sequential_order`: `ssh.log`에서 pode2의 첫 명령이 pode1의 카메라 살아 있음 확인(카메라 끔이면 `status`) 뒤.
- `t_stops_when_fleet_on`: pode1 준비 뒤 가짜 `docker`가 주행 관제 실행 중을 답하면 pode2에 SSH를 보내지 않음, `PHASE=failed`, `MSG`에 "주행 관제가 켜져 있어 연결을 멈춤".
- `t_lock_busy`: 다른 프로세스가 `lock`을 쥐고 있으면 `start` 종료 3, SSH 없음.
- `t_ssh_timeout_unknown`: 가짜 `ssh`가 124(시간 초과)면 `RESULT=unknown`, `MSG`에 "결과 확인 못함".
- `t_remote_cmd_syntax`: 가짜 `ssh`가 받은 원격 문자열마다 `bash -n -c`로 문법 검사, 하나라도 실패면 시험 실패(모든 시험에 적용).
- `t_watch_marks_dead`: `PC_WATCH_ONCE=1`, 주행 스택 프로세스 확인이 1이면 그 Pode `STEP=watch RESULT=fail`, `MSG`에 "내려감".
- `t_watch_starts_per_pode`: pode2가 READY 기다리는 중에도 준비된 pode1의 지켜보기 명령이 `ssh.log`에 있음.

- [ ] **Step 2: 실패 확인.**

- [ ] **Step 3: 구현**
- 6단계: 5단계 직전 원격 `ls -t logs/launch_*.log 2>/dev/null | head -1`을 기억, 이후 `PC_POLL_S`마다 가장 새 로그가 그것과 다르고 `grep -q 'Nav2 is active'`와 `grep -q 'start pose trusted'`가 둘 다 참일 때까지.
- 7단계 원격: `DISCOVERY_SERVER=… SUPER=1; source env.sh; timeout 10 ros2 topic echo --once --field state /<pode>/state; timeout 10 ros2 param get /<pode>/pode_fsm estop_required`. `LOCALIZING`이면 `PC_LOCALIZE_S`까지 다시 읽음. 노드 이름 `/<pode>/pode_fsm`과 출력 모양은 실물 손 확인 때 맞춤(설계 12장).
- 8단계 원격: `setsid nohup ./camera_tx.sh <PC_IP> <PORT> > logs/camera_tx.log 2>&1 < /dev/null & echo $! > logs/camera_tx.pid`, 3초(`PC_CAMERA_WAIT_S`, 시험 0) 뒤 `kill -0`; 죽었으면 `tail -n 3 logs/camera_tx.log`를 `MSG`로.
- 원격 `start.sh` 출력은 `run.log`에도 남김.

- [ ] **Step 4: 통과 확인.**

- [ ] **Step 5: 커밋** — `feat(ops): Pode 연결 시작 — 순서대로 띄우기 · READY · 카메라 · 지켜보기`

### Task 3: `stop` · `restart`

**Files:**
- Modify: `tools/ops/pode_connect.sh`, `tools/ops/test/test_pode_connect.sh`

**Interfaces:**
- Produces: `pode_connect.sh stop <세션 폴더>`: `runner.pid`를 끝내고(`TERM`, 10초 뒤 `KILL`) `lock`을 잡은 뒤, 1단계를 시작한 Pode만 내림(종료 0 = 모두 내려감, 1 = 하나라도 남거나 결과 확인 못함). 모두 내려가면 `PHASE=stopped`, 아니면 `PHASE=failed`. Pode마다 `STEP=stop` · `BAG_PATH` · `BAG_SIZE`. `pode_connect.sh restart <세션 폴더> <podeN>`: `lock`을 잡고 그 Pode `stop.sh` → `PC_STOP_WAIT_S` → 정리 → **1단계부터** 다시(bag은 `logs/bag.pid` 이름이 세션 이름이면 4단계 `skip`, 카메라 PID가 살아 있고 이 세션 것이면 8단계 `skip`) → 성공하면 `PHASE`가 `failed`였고 `WAITING`이 그 Pode면 다음 Pode부터 `start` 흐름을 이어 감.

- [ ] **Step 1: 실패하는 시험 쓰기**
- `t_stop_kills_runner_first`: `runner.pid`에 살아 있는 가짜 프로세스(`sleep 30`) → 정지 뒤 그 프로세스가 없음.
- `t_stop_waits_remote_start`: 원격 `pgrep -f '[s]tart.sh'`가 처음 두 번 0(돎), 그다음 1 → `stop.sh`가 그 뒤에 불림(`ssh.log` 순서). 계속 돌면 원격 `pkill -f '[s]tart.sh'` 뒤 진행.
- `t_stop_skips_unstarted`: `pode3.state`가 없거나 `STEP`이 비었으면 pode3에 SSH를 보내지 않음.
- `t_stop_bag_only_this_session`: 원격 `logs/bag.pid`의 이름이 다른 세션이면 `bag_record.sh stop`을 보내지 않고 `MSG`에 "이 세션의 녹화가 아니라".
- `t_stop_failure_phase_failed`: 한 Pode라도 실패 · 결과 확인 못함이면 종료 1, `PHASE=failed`.
- `t_stop_order`: 한 Pode의 원격 명령 순서가 카메라 → `bag_record.sh stop`(bag 켰고 이 세션 녹화일 때만) → `stop.sh` → 정리(`pkill -f '[j]oint_state_publisher|[p]lan_keep'`) → 남은 것 확인 → `du -sh bags/<SESSION>`.
- `t_stop_uses_session_home`: `PODE1_HOME=/home/pinky/ifp_it1218`이면 정지의 모든 원격 명령에 `export HOME=/home/pinky/ifp_it1218`.
- `t_stop_camera_pid_not_gst_untouched`: 원격 PID 명령줄 확인이 `gst-launch-1.0 … udpsink host=<PC_IP> port=<PORT>`가 아니면 `kill`을 보내지 않고 `MSG`에 "이 세션이 띄운 것이 아니라".
- `t_stop_leftover_reports`: 남은 것 확인이 `pode_fsm`을 찍으면 그 Pode `RESULT=fail`, 종료 1, 다른 Pode는 계속 내림.
- `t_restart_keeps_bag_camera`: `restart`는 `bag_record.sh stop` · 카메라 끄기를 보내지 않고, 이 세션 녹화 · 송출이 살아 있으면 `bag_record.sh start` · `camera_tx.sh`도 다시 보내지 않음.
- `t_restart_from_step1`: `STEP=deploy RESULT=fail`인 Pode를 다시 시작하면 1단계(SSH)부터 부름.
- `t_restart_resumes_next`: `PHASE=failed WAITING=pode1`에서 pode1 다시 시작이 성공하면 pode2의 `ssh`가 불림.

- [ ] **Step 2: 실패 확인.**

- [ ] **Step 3: 구현** — Pode별 정지는 하위 셸로 동시에, 모두 기다림(`wait`). 카메라 판정은 원격 `tr '\0' ' ' < /proc/<pid>/cmdline`에 `gst-launch-1.0`과 `host=<PC_IP>`와 `port=<PORT>`가 모두 있을 때만 `kill`.

- [ ] **Step 4: 통과 확인.**

- [ ] **Step 5: 커밋** — `feat(ops): Pode 연결 정지 · 다시 시작`

### Task 4: 판단 (`ops_core`)

**Files:**
- Modify: `tools/ops/ops_core.py`
- Test: `tools/ops/test/test_ops_core.py`

**Interfaces:**
- Produces:
  - `SPOTS = {"P-1": (0.12, 0.10), "P-2": (0.38, 0.10), "P-3": (0.64, 0.10)}`, `SPOT_YAW = 1.5708`, `DEFAULT_SPOTS = {"pode1": "P-2", "pode2": "P-1", "pode3": "P-3"}`.
  - `@dataclass(frozen=True) PodeInput(host: str, home: str, spot: str, bag: bool, camera: bool)`.
  - `Action`에 칸 더함: `podes: tuple[tuple[str, PodeInput], ...] | None = None`, `pc_ip: str | None = None`, `memo: str | None = None`, `robot: str | None = None`.
  - `_TARGETS["pode"] = ("start", "check", "restart", "stop")`, `_BODY_KEYS`에 `podes` · `pc_ip` · `memo` · `robot` · `consent`(주행 관제 켜기에서만, 문자열). `Action.consent: str | None = None`. `CONSENT_PHRASE = "준비 안 된 Pode 확인"`.
  - `@dataclass(frozen=True) PodeState(session: str | None, phase: str | None, runner_alive: bool, waiting: str | None, robots: tuple[tuple[str, dict], ...])`, `OpsState.pode: PodeState`(기본 빈 값).
  - `session_name(now: float, memo: str | None) -> str`.
  - `pode_blockers(a, s) -> tuple[list[str], str | None]`(`blockers`가 `target == "pode"`이면 부름).
  - `fleet_pode_reasons(a, s) -> list[str]`(준비된 Pode 0대면 막음), `fleet_pode_consent(a, s) -> dict | None`(준비 안 된 Pode가 남았고 `a.consent != CONSENT_PHRASE`면 `{"text": 안내, "phrase": CONSENT_PHRASE}`), `fleet_pode_notes(a, s) -> list[str]`(세션 없을 때 알림, `start_notes`가 더함). `blockers`는 `fleet_pode_consent`가 값을 내면 실물 장치 질문 대신 그것을 돌려주고, `decide`는 `{"consent": …}`로 응답. `parse_action`은 `consent == CONSENT_PHRASE`이면 `Action.confirmed = True`로 만들어 실행 단계까지 확인 값이 넘어가게 함(실물 장치 질문을 겸함).
  - `pode_history_record(verb, session, rows, ok, detail, user, now) -> dict`(`target: "pode"`).
  - `state_json`에 `"pode"` 칸.

- [ ] **Step 1: 실패하는 시험 쓰기**
- `test_parse_pode_start_ok`: 설계 5-1 본문 → `Action(target="pode", verb="start", server="192.168.2.252:11811", podes=(("pode1", PodeInput(...)),))`.
- `test_parse_pode_rejects_bad_home`: `"~/x"`, `"/a b"`, `"/a;b"`, `"rel/x"` → `(None, 까닭)`. 빈 문자열은 통과.
- `test_parse_pode_rejects_bad_host`: `"pinky@host"`, `"pinky@1.2.3.4;x"` 거절.
- `test_parse_pode_rejects_unknown_spot_and_key`.
- `test_parse_pode_requires_server_for_start_check`: `server` 없으면 거절. `restart`는 `robot`만, `stop`은 `confirmed`만 받음.
- `test_session_name`: `session_name(<2026-12-24 15:30:12 현지>, "it") == "s20261224-153012_it"`, 메모 없으면 `_` 없음.
- `test_pode_start_blocked_when_session_exists`.
- `test_pode_start_blocked_when_fleet_on`: 주행 관제 `ON`, 그리고 외부 실행 각각 → 까닭에 "주행 관제를 끄고 연결하세요".
- `test_pode_start_blocked_same_spot`: 두 Pode가 `P-1`.
- `test_pode_start_blocked_other_net`: 켜진 브리지가 `local` 또는 다른 주소(`same_net_reasons` 재사용).
- `test_pode_start_question_names_home`: 까닭이 없으면 질문 "실물 로봇을 띄웁니다: Pode1(시험판 /home/pinky/ifp_it1218), Pode2(정규판). 계속할까요?". `confirmed`면 질문 없음. `check`는 질문 없음.
- `test_pode_restart_rules`: 세션 없음 · 세션에 없는 Pode · 주행 관제 켜짐 → 막음.
- `test_pode_stop_rules`: 세션 없음 막음, 브리지 `RUN` 막음(`_run_block`), 브리지 응답 없음 → 질문 `FLEET_STOP_NO_ANSWER`, 주행 관제 켜짐 → 질문 "주행 관제가 켜져 있습니다. 로봇을 내리면 주행 관제가 로봇을 잃습니다. 그래도 내릴까요?".
- `test_fleet_start_blocked_no_ready_pode`: 세션이 있고 준비된 Pode 0대 → 까닭 "준비된 Pode가 없습니다. Pode 연결이 끝난 뒤 켜세요".
- `test_fleet_start_consent_when_some_not_ready`: 준비 1대 · 연결 중 1대, 그리고 준비 1대 · 실패 1대(`estop_required` 거짓) 각각 → 동의 요구, 안내에 "Pode2 READY 기다리는 중" 같은 Pode별 줄, "도킹 실패가 발생할 수 있습니다"와 `phrase == "준비 안 된 Pode 확인"`.
- `test_fleet_start_consent_accepted`: `consent == "준비 안 된 Pode 확인"`이면 까닭 · 동의 · 실물 질문 없음. 한 글자라도 다르거나 앞뒤 띄어쓰기가 있으면 다시 동의 요구.
- `test_fleet_start_all_ready_no_consent`: 모두 준비면 기존 실물 장치 질문만.
- `test_parse_consent_only_fleet_start`: `consent`를 다른 조작에 넣으면 거절.
- `test_fleet_start_note_unconnected_real`: 실물 Pode3인데 세션에서 준비됨이 아니면 알림 "Pode3은 이 화면에서 연결하지 않았습니다. 따로 띄웠다면 무시하세요". 막지 않음.
- `test_pode_history_rows`: 연결 줄 `ok` · 세션 · Pode별 `host` · `home`(빈 값은 `"정규판"`) · `spot` · `bag` · `camera`, 정지 줄 Pode별 `step` · `bag_path` · `bag_size`.

- [ ] **Step 2: 실패 확인** — pytest → 새 시험 실패.
- [ ] **Step 3: 구현** — 글은 설계 5-2 그대로. 순수 함수만(명령 실행 없음).
- [ ] **Step 4: 통과 확인** — pytest 전체 통과, `ruff check tools/ops`.
- [ ] **Step 5: 커밋** — `feat(ops): Pode 연결 조작 해석과 막는 조건`

### Task 5: 세션 폴더 · 실행 (`ops_sys`)

**Files:**
- Modify: `tools/ops/ops_sys.py`
- Test: `tools/ops/test/test_ops_sys.py`

**Interfaces:**
- Consumes: Task 4 `Action` · `PodeState` · `session_name`, 상태 파일 모양(위 표).
- Produces (`OpsProbe` 메서드):
  - `read_pode() -> PodeState`(`read_state`가 `OpsState.pode`에 넣음). `current` 링크 없으면 빈 값. `runner.pid`는 `proc_root/<pid>`가 있는지로.
  - `write_session(a: Action, now: float) -> Path`(세션 폴더 만들고 `session.env` 씀, `start`일 때만 `current` 링크 · 마지막 값 저장. `check`는 `pode_connect/check/`에 덮어써 쓰고 `current`를 만들지 않음 — 확인만 하고 다음 [연결]이 "이미 세션"으로 막히지 않게).
  - `camera_ports() -> dict[str, int]`(`config/robots.yaml`에서 `^(pode[123]):.*udp_port:\s*(\d+)` 정규식, 새 의존 없음).
  - `default_pc_ip(robot_ip: str) -> str | None`(`ip route get <ip>`의 `src`).
  - `pode_saved() -> dict`(마지막 값, 없으면 `DEFAULT_SPOTS`와 빈 칸).
  - `run_action`의 `pode` 갈래: `start` · `restart`는 `setsid -f bash tools/ops/pode_connect.sh <verb> <폴더> [pode]`를 `run.log`에 덧붙이도록 띄우고 바로 `(True, "시작함")`, `check`는 기다림(240초, 시간 초과 때 그때까지의 출력을 남김), `stop`은 기다림(240초) 뒤 `current` 링크를 지움.
  - `logs("pode")`: `run.log` 끝 200줄.
  - `video_seen(robots: list[str]) -> dict[str, bool | None]`: 주행 관제 컨테이너가 켜져 있을 때만, 컨테이너 안에서 `timeout 5 ros2 topic echo --once --no-arr /<pode>/camera/image_raw`(토픽 이름은 `camera_rx` 이름공간 확인 뒤 확정, 설계 12장). 꺼져 있으면 모두 `None`. 5초마다 돌리지 않고 화면 버튼으로만.

- [ ] **Step 1: 실패하는 시험 쓰기** (가짜 `exec_cmd` · `tmp_path` 홈 · 가짜 `proc_root`)
- `test_write_session_check_no_current`: `check`면 `current` 링크가 생기지 않음.
- `test_write_session_env`: 키와 값이 상태 파일 표대로, `PODE1_X=0.38` · `PODE1_PORT=4000`, `current`가 그 폴더를 가리킴, 마지막 값 파일에 주소 · HOME.
- `test_read_pode_none` · `test_read_pode_states`(상태 파일 두 개 → `robots`), `test_read_pode_runner_dead`(PID 폴더 없음 → `runner_alive=False`).
- `test_read_pode_ignores_partial`: `.tmp`로 끝나는 파일은 읽지 않음.
- `test_camera_ports`: 저장소의 실제 `config/robots.yaml` → `{"pode1": 4000, "pode2": 4001, "pode3": 4002}`.
- `test_default_pc_ip`: 가짜 출력 `192.168.2.11 dev wlp2s0 src 192.168.2.20 uid 1000` → `"192.168.2.20"`, 실패면 `None`.
- `test_run_action_pode_start_detached`: 명령이 `setsid` · `-f` · `pode_connect.sh` · `start`와 세션 폴더를 담고, 바로 돌아옴.
- `test_run_action_pode_stop_waits_and_clears_current`: 종료 0이면 `current` 지움.
- `test_run_action_pode_stop_failure_keeps_current`: 종료 1이면 `current` 남김, 결과 `(False, …)`.
- `test_video_seen_fleet_off_none` · `test_video_seen_ok_and_timeout`(가짜 `exec_cmd`가 0 · 124).

- [ ] **Step 2: 실패 확인.** — [ ] **Step 3: 구현.** — [ ] **Step 4: 통과 확인.**
- [ ] **Step 5: 커밋** — `feat(ops): Pode 연결 세션 폴더 · 스크립트 실행 · 상태 읽기`

### Task 6: HTTP · 화면 (`ops_web`, `static/`)

**Files:**
- Modify: `tools/ops/ops_web.py`, `tools/ops/static/index.html` · `ops.js` · `ops.css`
- Test: `tools/ops/test/test_ops_web.py`

**Interfaces:**
- Consumes: Task 4 · 5 전부.
- Produces: `GET /api/video`(실물로 켠 Pode마다 영상 받음 여부, `probe.video_seen`). `LOG_TARGETS`에 `"pode"`. `decide`에서 `target == "pode"`이고 `verb in ("start", "check")`면 `probe.server_ok` 확인(기존 `real` 확인과 같은 글). `worker`의 이력: `pode` 조작은 `pode_history_record`로(정지는 끝난 뒤 상태 파일의 단계 · bag 경로 · 크기를 담음). `/api/state`에 `pode` 칸과 `pode_saved` · 카메라 포트 · PC 주소 처음 값.

- [ ] **Step 1: 실패하는 시험 쓰기**
- `test_pode_start_accepted_writes_history`: 질문 확인 뒤 202, 이력 마지막 줄 `target == "pode"`, `verb == "start"`, Pode별 HOME.
- `test_pode_stop_history_has_bag`: 가짜 probe가 정지 뒤 상태(`BAG_PATH` · `BAG_SIZE`)를 돌려주면 이력에 담김.
- `test_pode_start_server_down_blocked`.
- `test_logs_pode`.
- `test_state_has_pode`.
- `test_api_video`.
- `test_fleet_start_consent_flow`: 동의 필요 상태에서 `consent` 없이 → 200 `{"consent": {"text", "phrase"}}`, 맞는 문구로 다시 → 202, 그리고 가짜 probe의 `run_action`이 받은 `Action.confirmed == True`(실물 장치가 있으면 명령에 `--confirmed-real-devices`).

- [ ] **Step 2: 실패 확인.**
- [ ] **Step 3: 구현** — 화면은 설계 5-3 그림대로: 주행 관제 카드 위 "Pode 연결 준비" 카드, Pode 줄 입력(체크 · 주소 · HOME · 자리 · bag · 카메라), 공용 칸(영상 받을 PC · 메모 · 고정 값 표시), [확인] [연결] [정지] [로그], 단계 칩(●◐○✕)과 한 줄 설명, 실패 줄에 [다시 시작], 세션 중 입력 잠금, 준비되면 "세 대 준비되면 주행 관제를 켜세요"(고른 대수로). 디스커버리 주소는 기존 공용 칸 값을 보냄. 주행 관제 카드에 [영상 확인] 버튼과 Pode별 "영상 받음 · 안 들어옴". 스크립트가 죽었는데 세션이 남았으면 "연결 스크립트가 멈췄습니다. 상태가 낡았을 수 있습니다"와 [정지]. 질문 · 막음 · 알림은 기존 조작과 같은 대화상자. 동의 응답이면 경고창: 안내 글, 입력할 문구 표시, 입력란(`paste` · `drop` 막음, `autocomplete="off"`), 문구가 정확히 같을 때만 [켜기] 활성, 보내면 `consent`에 입력값.
- [ ] **Step 4: 통과 확인** — pytest 전체. 가짜 상태로 화면을 띄워 눈으로 확인(`run` 스킬 또는 Playwright 캡처, 사용 안내에 쓸 캡처를 함께 뜸).
- [ ] **Step 5: 커밋** — `feat(ops): 운영 화면 Pode 연결 준비 카드`

### Task 7: 문서 · 손 확인

**Files:**
- Modify: `docs/운영_화면_사용_안내.md`, `tools/ops/README.md`, `docs/superpowers/specs/2026-12-23-fleet-container-ops-design.md`(v0.6)
- Create(커밋하지 않음): `참고사항/스프린트_8회차/협의_Pode_연결_준비_박정욱.md`(사람용 · AI용 두 절, 설계 10장 "상황 | 제안" 표)

- [ ] **Step 1: 사용 안내** — 1절 준비에 `ssh-copy-id`, 4-4 · 4-5를 카드 사용법으로(켜는 순서 설계 6장, 준비됨 = `ESTOP`, 비상정지 해제 뒤 `IDLE`), 막힐 때에 단계별 까닭, Task 6 캡처. 읽는 사람은 초보 개발자, 쉬운 말.
- [ ] **Step 2: README · 컨테이너 설계 v0.6**(8장 순서, 6-4에 주행 관제 켜기의 새 막음 · 알림).
- [ ] **Step 3: 협의 초안** — 보내는 시점은 사용자.
- [ ] **Step 4: 커밋** — `docs: Pode 연결 준비 — 사용 안내 · README · 컨테이너 설계 v0.6`
- [ ] **Step 5: 손 확인(사용자 · 박정욱 님, 학원 망)** — 설계 9장 순서: Pode 한 대 정규판 → 연결 → 준비됨(`ESTOP`) → 주행 관제 켬 → 관리자 화면 [비상정지] → 정지 확인 → 비상정지 해제 → `IDLE`(관리자 화면 `대기`) · 영상 받음 → 정지 → 이력의 bag 경로 · 크기. 같은 로봇 시험판 HOME으로 한 번 더. 그다음 세 대. 7단계 명령 출력 모양 · 영상 토픽 이름이 다르면 그때 고침.
