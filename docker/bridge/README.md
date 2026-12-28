# 브리지를 컨테이너로 띄우기

가상환경 · colcon 빌드 없이 명령 한 줄로 서비스 브리지(웹 포함)를 띄웁니다. 호스트에서 띄운 내 노드가 그 브리지의 서비스 · 토픽을 보고 데이터를 주고받습니다. 이 컨테이너는 브리지와 **비상정지 노드**(`estop_node`, 관리 화면 [비상정지]를 받아 로봇에 알림)를 함께 띄웁니다(TT-185). central · fleet은 지금처럼 컨테이너 밖입니다.

아래 명령은 모두 **저장소 뿌리**에서 칩니다(경로가 상대 경로입니다).

- 지원 범위: Ubuntu 22.04 · 24.04의 Linux Docker Engine(rootful). Docker Desktop · rootless는 안 됩니다. 컨테이너는 둘 다에서 돌지만, 그 브리지에 붙는 내 ROS 노드를 호스트에서 돌리려면 ROS Jazzy(Ubuntu 24.04)가 필요합니다.
- **같은 도메인에 브리지는 하나만.** 호스트 tmuxp 브리지가 떠 있으면 먼저 `tools/run/stop_1cha.sh <세션>`으로 끄세요.
- **웹은 인증 없이 `0.0.0.0`에 열립니다.** 같은 망의 다른 PC에서도 관리 화면 · 관리 명령에 들어올 수 있습니다. 내 PC에서만 볼 때는 `IPONIC_WEB_HOST=127.0.0.1 tools/run/bridge_docker.sh local up`.
- 내 노드를 띄우는 호스트 터미널은 지금처럼 `iponic_local`입니다. 브리지와 같은 `IPONIC_MY_DOMAIN`이어야 서로 보입니다.

| 호스트 방식 | 컨테이너 방식 |
|---|---|
| `source pane_env.sh bridge local` 뒤 브리지 실행 | `tools/run/bridge_docker.sh local up` |
| `tools/run/stop_1cha.sh <세션>` | `tools/run/bridge_docker.sh down` |

## 준비물

- `docker --version` · `docker compose version`이 나오고, `groups`에 docker가 있어야 합니다(없으면 `sudo usermod -aG docker $USER` 뒤 다시 로그인). 빌드 때 "buildx가 없다"는 영어 경고가 나와도 내장 빌더로 빌드되니 실패가 아닙니다. 없애려면 `docker-buildx-plugin`(또는 `docker-buildx`)을 설치합니다.
- DB 컨테이너(`design/db/compose.yaml`), `bash tools/db/setup_db_secrets.sh`(처음 한 번), 그리고 `~/.bashrc`에 `export IPONIC_DB_DSN=service=ifp_test`와 개인 도메인 `export IPONIC_MY_DOMAIN=<번호>`.
- 내 노드를 띄울 호스트에는 ROS Jazzy와 **이미지와 같은 커밋으로 빌드한 `fleet_interfaces`**가 필요합니다. 켤 때 나오는 알림 줄의 contract 판 · 커밋과 `grep ^version $(ros2 pkg prefix fleet_interfaces)/share/fleet_interfaces/contract.yaml`을 비교하세요. 판이 다르면 서비스는 보이는데 답이 없을 수 있습니다.
- 처음 빌드는 약 2분(12-18 실측 107초, 바탕 이미지 `ros:jazzy-ros-base` 받기 포함, 망 속도에 따라 다름), 이미지 크기는 디스크 약 1.6GB(압축 360MB). 그 뒤 소스만 바뀌면 소스 층만 다시 빌드합니다(바뀐 것이 없으면 `up -d`가 1초 남짓). `git pull` 뒤에는 `up`만 치면 됩니다.
- `tools/net/net_ds.sh`의 실물 서버 주소가 바뀌면 이미지에 든 사본이 낡으므로 다시 빌드해야 합니다(`up`이 빌드를 먼저 하므로 `up`을 다시 치면 됩니다).

## 환경 변수

| 변수 | 뜻 | 기본 |
|---|---|---|
| `IPONIC_DB_DSN` | 주문 DB 접속. `service=이름` 꼴만 받음 | 없음(필수) |
| `IPONIC_DB_DSN_TEST` | 시험 모드 전환 버튼을 쓸 때의 시험 DB(`service=이름`). 시험 DB는 호스트 `clone_test_db`로 만듦 | 없음 |
| `IPONIC_MY_DOMAIN` | `local`의 개인 도메인(0 ~ 101, 6 아님, 팀 안에서 겹치지 않게. 예 41 ~ 49) | 없음(`local`은 필수) |
| `IPONIC_MODE` | 시작 모드 `NORMAL` · `TEST`(`TEST`는 `IPONIC_DB_DSN_TEST` 필요) | `NORMAL` |
| `IPONIC_WEB_HOST` | 웹을 묶는 주소 | `0.0.0.0` |
| `IPONIC_WEB_PORT` | 웹 포트(1 ~ 65535) | `8000` |
| `IPONIC_BRIDGE_ARGS` | 브리지 ROS 매개변수를 그대로 넘김(빈칸으로 나눔). `estop_url`은 `IPONIC_ESTOP_URL`로 넘기면 됨 | 없음 |
| `IPONIC_ESTOP_PORT` | 비상정지 노드의 HTTP 포트(1 ~ 65535) | `8100` |
| `IPONIC_ESTOP_URL` | 브리지의 `estop_url`(예 `http://192.168.2.19:8100/estop`). `http://` · `https://`로 시작하고 빈칸이 없어야 함(틀리면 아무것도 띄우지 않고 끝남). `IPONIC_BRIDGE_ARGS`에 `estop_url:=`이 있으면 그 값이 이김 | 없음(넘기지 않음) |
| `FLEET_DS` · `FLEET_DOMAIN_ID` | `real`에서만. 값이 있을 때만 `net_ds.sh`로 넘어감 | `net_ds.sh` 기본 |

## 비상정지 노드

- 서비스 모드(`up`)에서만 띄웁니다. `tool …`과 DB 연결 대기(`check_db`) 중에는 띄우지 않습니다. 순서는 `check_db` → 비상정지 → 브리지입니다.
- 둘 중 하나가 끝나면 남은 하나도 끄고(TERM, 10초 뒤 KILL) 컨테이너가 끝납니다. 끝 코드는 먼저 끝난 쪽의 것이고, 비상정지가 먼저 끝났으면 로그에 `entrypoint: 비상정지가 끝나 브리지도 끕니다(코드 N)`가 남습니다.
- 정지 상태 파일은 호스트 `~/.ros/estop_state.json`입니다(컨테이너 안 `/run/iponic_ros`에 붙임). 호스트 실행 창 · 예전 주행 관제 컨테이너와 같은 파일이라 정지 상태가 이어집니다.
- **끌 때는 주행 관제를 먼저 끄고 브리지를 끕니다.** 브리지를 끄면 비상정지 노드도 같이 꺼집니다.

## local 한 바퀴

1. DB를 켭니다: `docker compose -f design/db/compose.yaml up -d`
2. `tools/run/bridge_docker.sh local tool setup_db`: DB 이름을 입력해야 진행합니다. 출력의 계정 번호 N과 상품 id를 적어 둡니다. **주문·운영 관제 PC에서는 치지 마세요**(아래 `real`).
3. `tools/run/bridge_docker.sh local up`(뒤에서 띄우려면 `up -d`, 로그는 `tools/run/bridge_docker.sh logs -f`). `up -d`는 컨테이너가 바로 멈춰도 성공(0)으로 끝나므로, `logs`에 `DB 연결됨, Hello · …` 줄이 나왔는지 꼭 확인하세요. 없고 `DB 연결 대기 중`만 나오면 1단계 DB부터 봅니다.
4. 호스트 `iponic_local` 터미널에서 내 노드를 띄웁니다.
5. 브라우저에서 `http://localhost:8000/customer/?account=N`, `http://localhost:8000/admin/?account=N`을 엽니다.
6. 끝나면 앞에서 띄웠으면 Ctrl+C, 뒤에서 띄웠으면 `tools/run/bridge_docker.sh down`.

닫힌 한 바퀴의 한계: `fake_fleet` · `central`로 도는 닫힌 한 바퀴는 호스트 빌드가 있는 PC(주문·운영 관제 PC 등)에서만 됩니다. 팀원은 자기 노드로 `Hello` ~ `ReportTrip`을 시험합니다.

## real

학원 망에서 켜면 진짜 브리지와 같은 이름의 서비스가 하나 더 생겨 주문 보고가 내 DB로 샐 수 있습니다. 통합 시험 때 주문·운영 관제 PC에서, 실가동 브리지를 끈 뒤에만 켜세요. 켜기 전에 한 번 `[y/N]`로 확인하고, (`--confirmed-real` 없이는) 터미널이 아니면 켜지 않습니다.

- 켜기: `tools/run/bridge_docker.sh real up`. 알림 줄의 서버 목록이 다른 장치와 같은지 보세요.
- 운영 화면에서 켜기: 운영 화면이 같은 경고를 확인 창으로 보이고, [계속]을 누르면 `real up -d --confirmed-real`로 부릅니다. 이 인자를 터미널에서 직접 쓰면 질문을 건너뛰니 실물 망에 붙는 것을 알고 쓰세요. 환경 변수로는 건너뛸 수 없습니다.
- 대체 서버 날(fleet PC 서버가 꺼져 주문·운영 관제 PC를 서버로 쓰는 날): `FLEET_DS=<주소>:11811 tools/run/bridge_docker.sh real up`
- 웹은 인증 없이 열립니다. 내 PC에서만 볼 때는 `IPONIC_WEB_HOST=127.0.0.1 tools/run/bridge_docker.sh real up`.
- `real`에서 `tool setup_db`는 거절됩니다(운영 DB 이름이 `ifp_test`라 지워질 수 있음).
- **주문·운영 관제 PC에서는 `local`이어도 `tool setup_db`를 치지 않습니다.** 같은 DB 서버의 `ifp_test`, 곧 운영 DB를 지웁니다. 지우기 전에 DB 이름을 묻는 것은 이 실수를 막는 마지막 확인입니다.

## 도구

`tools/run/bridge_docker.sh <local|real> tool <이름> [인자…]`로 정해진 시험 도구만 돌립니다.

| 도구 | 쓰는 것 | 비고 |
|---|---|---|
| `check_db` · `prepare_test_orders` | DB | |
| `setup_db` | DB | `local`에서만, 지우기 전에 DB 이름 입력 확인. `real`에서는 거절 |
| `order` · `ws_watch` · `abort_trip` | 웹 | 웹 주소를 넣어 줌 |
| `submit_trip` | ROS · DB | |
| `switch_roundtrip` | ROS · 웹 | 웹 주소를 넣어 줌 |

받지 않는 도구:
- `fake_fleet` · `board_trips_stub`: 같은 도메인에서 진짜 브리지 · 팀원 노드의 서비스를 가로챕니다.
- `clone_test_db`: 호스트 docker를 불러서 컨테이너 안에서는 안 됩니다. 호스트 가상환경에서 돌리세요.
- `common` · `trips` · `seed` · `switch_roundtrip_judge`: 직접 실행하는 도구가 아닙니다.

웹 도구는 `IPONIC_WEB_PORT`에 맞춰 주소를 스크립트가 넣어 줍니다. 직접 준 `--url`이 이깁니다.

## 문제 해결

- 도메인이 달라 안 보임: 알림 줄의 도메인과 호스트의 `echo $ROS_DOMAIN_ID`를 비교하세요. 설정을 바꿨으면 호스트에서 `ros2 daemon stop`.
- 목록은 보이는데 서비스 호출 · 토픽 데이터가 안 옴: 컨테이너는 `ipc: host`에 내 uid로 돕니다. `/dev/shm/fastrtps_*` 파일 주인이 다른 계정이면 `fastdds shm clean`. 공유 메모리 파일은 만든 계정만 쓸 수 있어 같은 uid여야 합니다.
- `check_db`가 "시험 DB 없음"이라 함: 비밀번호 · 계정 오류일 수도 있습니다. `setup_db`(지우는 명령)를 치기 전에 `~/.pgpass`를 먼저 확인하세요. DB 서버가 없다고 하면 호스트에서 `docker compose -f design/db/compose.yaml up -d`.
- 시험 모드 전환이 409 `NO_TEST_DB`: `IPONIC_DB_DSN_TEST`가 없습니다(알림 줄에 "시험 DB 없음").
- 웹 포트 사용 중: `IPONIC_WEB_PORT=8001 tools/run/bridge_docker.sh local up`. 브라우저 주소도 8001로 엽니다. 주문·운영 관제 PC에서는 쓰지 마세요(같은 운영 DB에 브리지가 하나 더 붙습니다).
- `.pgpass` 권한은 600이어야 합니다(호스트에서 쓸 때).
- `net_ds.sh` 실패 메시지는 `tools/net/net_ds.sh`의 규칙대로입니다. 메시지가 시키는 대로 도메인 · 서버 값을 고치세요.
- 터미널을 닫아 남은 `iponic-bridge-bridge-run-…` 컨테이너: `docker ps`로 보고 `docker rm -f <이름>`.
- 끄기가 15초를 넘고 `docker compose -p iponic-bridge ps -a`에 `Exited (137)`: 강제로 끈 것입니다. 로그 끝에 `브리지 끝`이 있는지 보세요.
- 접속 설정은 호출마다 `${XDG_RUNTIME_DIR:-/tmp}/iponic-bridge-<uid>.XXXXXXXX`에 새로 만들고 `down`이 지웁니다. 터미널을 닫아 남은 폴더는 지워도 됩니다.
- `up`과 `down`은 같은 `XDG_RUNTIME_DIR`의 셸에서 치세요(예: `up`은 ssh, `down`은 데스크톱 터미널이면 안 됨). 다르면 `down`이 그 접속 폴더를 못 찾아 남겨 둡니다. 안전한 쪽이니 `down` 뒤에 직접 지우면 됩니다. "접속 폴더를 쓰는 컨테이너가 아직 있어 남겨 둡니다"가 보여도 같습니다.
- `~/iponic_logs/comm`과 `~/.ros`는 `bridge_docker.sh`가 `up` 전에 내 계정으로 만듭니다(docker가 root로 만들지 않게).
- 비상정지 포트 사용 중(호스트 실행 창이나 예전 주행 관제 컨테이너의 비상정지가 떠 있음): 그쪽을 먼저 끄거나 `IPONIC_ESTOP_PORT`를 바꿉니다. 포트를 바꾸면 `IPONIC_ESTOP_URL`의 포트도 맞춥니다.

## 고칠 때

`bash docker/bridge/test_bridge_docker.sh`(docker 없이 돎). CI가 이미지를 빌드하지 않으므로 브리지 코드를 바꾼 PR은 PR 전에 `tools/run/bridge_docker.sh local up`으로 뜨는지 봅니다.

## 맨 끝

- 이미지를 팀 밖 저장소에 올리지 않습니다(실물 서버 주소가 이미지에 들어 있음).
- entrypoint의 local/real 검사는 `pane_env.sh`를 옮긴 것이라 pane_env.sh가 바뀌면 함께 봅니다.
- 5회차 결정 3을 브리지에 한해 바꿈(설계 검토 사항 Q-30).
