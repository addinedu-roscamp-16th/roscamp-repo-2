# 운영 화면

관제 PC에서 주문 DB, 서비스 브리지, 주문 처리(central), 주행 관제 컨테이너를 켜고 끄고, 실물 Pode를 SSH로 연결하는 화면입니다. 같은 화면에서 디스커버리 서버의 상태와 각 칸의 최근 로그, 조작 이력도 봅니다.

- 설계: `docs/superpowers/specs/2026-12-22-lan-container-operations-design.md` (v0.5), 주행 관제 · central 켜기 · 끄기는 `docs/superpowers/specs/2026-12-23-fleet-container-ops-design.md`, Pode 연결 준비는 `docs/superpowers/specs/2026-12-24-pode-connect-design.md`
- 계획: `docs/superpowers/plans/2026-12-22-ops-screen.md`
- 쓰는 법(순서 · 화면 캡처 · 막힐 때): `docs/운영_화면_사용_안내.md`

## 띄우기

관제 PC의 저장소 뿌리에서 띄웁니다. 브리지에 넘길 환경 값은 운영 화면을 띄운 셸의 값을 그대로 씁니다.

```bash
cd <저장소 뿌리>
export IPONIC_DB_DSN=service=ifp_test IPONIC_DB_DSN_TEST=service=ifp_mode_test IPONIC_MY_DOMAIN=<개인 도메인>
~/venv/iponic/bin/python tools/ops/ops_web.py
```

- 띄운 셸을 닫아도 계속 돌게 하려면 tmux 세션 `iponic-ops` 안에서 띄우는 것을 권합니다(`tmux new -s iponic-ops`).
- 주소는 `http://127.0.0.1:50001` 하나로 고정입니다. 다른 프로그램이 포트 50001을 쓰고 있으면 "포트 50001을 다른 프로그램이 쓰고 있습니다"를 내고 끝납니다(종료 코드 1).
- 실물 망(`real`)에서 디스커버리 서버 주소나 도메인을 바꾸려면 `FLEET_DS`, `FLEET_DOMAIN_ID`도 같은 셸에 둡니다. 없으면 `tools/net/net_ds.sh` 기본값과 도메인 6을 씁니다.

## 다른 PC에서 보기

운영 화면은 이 PC(`127.0.0.1`)에서만 열립니다. 다른 PC에서는 SSH 포트 전달로 엽니다.

```bash
ssh -N -L 50001:127.0.0.1:50001 <계정>@<관제 PC>
```

그다음 그 PC의 브라우저에서 `http://127.0.0.1:50001`을 엽니다.

## 할 수 있는 것

| 칸 | 조작 | 막는 조건(예) |
|---|---|---|
| 주문 DB | 켜기(`docker compose up -d`) · 끄기(`stop`) | 브리지가 DB를 쓰는 중이면 끄기 막힘. 비밀번호 파일이 없으면 켜기 막힘 |
| 서비스 브리지 | 망(`local` · `real`)을 골라 켜기 · 끄기(`tools/run/bridge_docker.sh`) | DB 응답 없음, 포트 8000 · 비상정지 포트(`IPONIC_ESTOP_PORT`, 기본 8100) 사용 중, 호스트에서 띄운 브리지(tmux) · 비상정지가 돎, `real`인데 망에 비상정지(`/estop`)가 보임, 서비스 실행 중(`RUN`)이거나 주행 관제가 켜져 있거나(상태를 모름 포함)면 끄기 막힘. 켜면 비상정지도 함께 뜸 |
| 주문 처리(central) | 망(`local` · `real`)을 골라 켜기 · 끄기(`tools/run/fleet_docker.sh`) | 이미 켜져 있음, 호스트에서 띄운 central이 돎, 브리지 · 주행 관제와 망 · 주소가 다름, `real`인데 다른 central이 망에 보임, 서비스 실행 중(`RUN`)이면 끄기 막힘 |
| 주행 관제 | 망과 장치(Pode1 · 2 · 3, Phody, Phony 각각 실물/목업), 고래밥(RL) 처리(끔/목업/실물)를 골라 켜기 · 끄기(`tools/run/fleet_docker.sh`) | 이미 켜져 있음, 고래밥(RL)을 켰는데 Phony 실물, `local`에서 고래밥 실물, 호스트 실행 창 · tmuxp의 주행 관제가 돎, 브리지의 비상정지가 `준비됨`이 아님, `local`인데 실물 장치를 고름, 실물로 고른 Pode의 도킹이 이미 망에 보임(로봇이 PC 도킹 모드가 아님), 망 · 주소가 다름, 서비스 실행 중(`RUN`)이면 끄기 막힘 |
| Pode 연결 준비 | 확인 · 연결 · 다시 시작 · 정지(`tools/ops/pode_connect.sh`, 늘 실물 망) | 아래 "Pode 연결 검사 목록" |
| 디스커버리 서버 | 상태만. 주소 입력 칸은 브리지(`real`) · central · 주행 관제 · Pode 연결이 함께 씀 | - |

- 막히면 까닭을 모두 보여 줍니다. 조작은 한 번에 하나만 받으며, 처리 중에 누르면 "처리 중입니다"가 나옵니다.
- `real` 브리지는 확인 창(실물 망에 붙는다는 경고)에서 [확인]을 누른 경우에만 `bridge_docker.sh real up -d --confirmed-real`로 켭니다.
- 주행 관제에서 실물 장치를 하나라도 고르면 확인 창(움직이는 장치 목록)에서 [확인]을 누른 경우에만 `fleet_docker.sh <망> up fleet -d … --confirmed-real-devices`로 켭니다.
- 고래밥(RL) 처리는 `--rl off|mock|real`로 넘깁니다. 끔이 아니면 화면이 출고 팔(Phony)을 목업으로 잠그고 서버도 Phony 실물을 거절합니다(출고 자리의 실물 팔 하나를 세우기가 씀). 실물이면 "세우기 노드는 따로 켜야 하고, 출고 팔 바구니 교환은 사람이 합니다"를 확인받습니다. 설계 `docs/superpowers/specs/2026-12-25-ops-rl-and-map-design.md`.
- Pode 연결 준비의 시작 자리 지도 바탕은 관리자 지도(`service_bridge` `web/static/admin/map.js`)의 입체 바탕 · 팔 자리 판을 복사한 것입니다(`ops.js` `mapTerrain` · `mapStation`, `ops.css` `.map-*`). 관리자 지도 모양이 바뀌면 같이 고칩니다.
- 브리지 · central · 주행 관제는 같은 망 · 같은 디스커버리 주소여야 합니다. 이미 켜진 것과 다르면 켜기를 막고, 켜진 `real`이 있으면 주소 칸을 잠급니다.
- 비상정지는 브리지 컨테이너에서 뜹니다(TT-185). 브리지 칸에 비상정지 상태(`준비됨` · `준비 중` · `꺼짐` · `확인 못 함`)와 알림(비상정지 꺼짐, [비상정지] 주소 없음 · 이 PC 안 주소)을 보이고, 고래밥(RL) `실물`로 켠 주행 관제 칸에는 세우기 노드 연결을 보입니다(설계 `docs/superpowers/specs/2026-12-28-estop-with-bridge-design.md`).
- [비상정지] 주소는 운영 화면이 브리지를 켤 때 `IPONIC_ESTOP_URL`로 넘깁니다(`real`은 디스커버리 서버로 나가는 이 PC 주소, `local`은 `127.0.0.1`). 셸의 `IPONIC_BRIDGE_ARGS`에 `estop_url:=`이 있으면 그 값이 우선이고, 셸의 `IPONIC_ESTOP_URL`은 쓰지 않습니다.
- `real` 브리지 켜기는 주행 관제 이미지로 망 검사를 먼저 하므로, 그 이미지가 없으면 처음에는 이미지를 만드느라 오래 걸립니다.
- 브리지 끄기는 "비상정지도 함께 꺼집니다"를 확인받습니다.
- 브리지가 응답하지 않을 때 브리지 · central · 주행 관제 끄기를 누르면 "그래도 끌까요?"를 한 번 묻습니다(운반 중인지 알 수 없기 때문).
- DB는 `stop`으로만 끕니다. 데이터 볼륨 `ifp_orderdb_data`는 지우지 않습니다.
- Pode 정지 · 확인은 끝날 때까지 기다리고(각 240초 제한), 연결 · 다시 시작은 스크립트를 뒤에 띄우고 바로 돌아옵니다. 정지가 240초를 넘으면 정지를 확인하지 못한 것이니 세션 · 로그를 보고 다시 누릅니다(이미 정지에 성공한 Pode는 건너뜀). 정지는 세션 전체이며 Pode 하나만 정지하는 조작은 없습니다.
- 조작 이력은 `~/.local/state/iponic/ops_history.jsonl`에 한 줄씩 남습니다(시각, 계정, 조작, 결과, 출력 마지막 20줄). 이름에 DSN · PASSWORD · SECRET · TOKEN이 든 환경 값은 `***`로 가립니다. 단, 스크립트가 환경 밖의 비밀(파일 내용 등)을 출력하면 그대로 남습니다.

## Pode 연결 검사 목록

| 조작 | 막는 것 | 확인 질문 |
|---|---|---|
| 연결 · 확인 | 세션이 남아 있음, 주행 관제가 켜져 있거나 상태를 모름, 자리 겹침, 주소 · HOME · PC 주소 · 메모 모양, 디스커버리 서버 주소 · ping, 켜진 브리지 · central과 망 · 주소가 다름 | 연결만: 띄울 Pode와 정규판 · 시험판 |
| 다시 시작 | 세션이 없거나 그 Pode가 세션에 없음, 주행 관제가 켜져 있거나 상태를 모름 | - |
| 정지 | 세션이 없음, 서비스 실행 중(`RUN`) | 브리지 응답 없음, 주행 관제가 켜져 있음 |
| 주행 관제 켜기(지금 세션에 있고 실물로 고른 Pode만) | 세션이 있는데 준비된 Pode가 0대 | 준비된 Pode가 있는데 준비 안 된 Pode가 남았거나 세션 상태가 낡으면(모두 준비됨이어도) 문구 `준비 안 된 Pode 확인` 입력(실물 장치 확인을 겸함). 낡음: 스크립트가 돌지 않고 멈춤 · 확인 중 · 진행 중 · 준비됨, 또는 60초 넘게 단계 없음(정지 중 · 정지됨 제외). 세션에 없는 실물 Pode는 알림만(요청이 받아들여진 뒤) |

- `[영상 확인]`(주행 관제 칸)은 주행 관제 컨테이너 안에서 실물 Pode의 `/podeN/camera/image_raw`를 한 번 받아 봅니다.

## Pode 연결 스크립트

화면이 부르는 `tools/ops/pode_connect.sh`는 터미널에서도 그대로 쓸 수 있습니다. 화면의 막는 조건 · 확인 질문은 거치지 않으므로 주행 관제가 꺼져 있는지 직접 확인합니다.

```bash
bash tools/ops/pode_connect.sh check   <세션 폴더>          # 띄우지 않고 SSH · 배포판 · 겹침만
bash tools/ops/pode_connect.sh start   <세션 폴더>          # 한 대씩 띄우고 지켜봄(끝나지 않음)
bash tools/ops/pode_connect.sh stop    <세션 폴더>          # 연결 스크립트를 끝내고 모두 내림
bash tools/ops/pode_connect.sh restart <세션 폴더> pode2    # 그 Pode를 1단계부터 다시
```

종료 코드는 0 성공, 1 실패, 2 쓰는 법 · 입력 오류, 3 다른 연결 · 정지가 진행 중입니다.

세션 폴더는 `~/.local/state/iponic/pode_connect/<세션 이름>/`입니다(화면의 [확인]은 `…/pode_connect/check/`). `current` 링크가 지금 세션을 가리키고, 정지가 성공하면 화면이 지웁니다.

| 파일 | 내용 |
|---|---|
| `session.env` | 입력. `KEY=값` 줄(`SESSION`, `SERVER`, `PC_IP`, `PODES`, `PODEn_HOST` · `HOME` · `X` · `Y` · `YAW` · `BAG` · `CAMERA` · `PORT`). `source`하지 않고 허용한 키 · 글자만 읽음 |
| `session.state` | `PHASE`, `WAITING`, `AT` |
| `podeN.state` | `STEP`, `RESULT`, `AT`, `MSG`, `HOME`, `BAG_PATH`, `BAG_SIZE`, `ROBOT_STATE`, `STARTED`(bag · 시작 단계에 들어간 적이 있다는 뜻. 시작에 성공했다는 뜻이 아님) |
| `run.log` | 스크립트 출력 전체 |
| `runner.pid` · `lock` | 도는 스크립트의 PID와 잠금(`flock`) |

터미널에서 손으로 쓸 때는 지난 세션의 `session.env`를 새 폴더에 복사해 `SESSION` 등을 고쳐 씁니다. 화면에 상태를 보이려면 화면의 [연결]을 씁니다.

| 환경 값(초) | 처음 값 | 뜻 |
|---|---|---|
| `PC_READY_TIMEOUT` | 600 | READY를 기다리는 제한 |
| `PC_POLL_S` | 5 | 다시 확인하는 간격 |
| `PC_LOCALIZE_S` | 90 | 위치 잡기(`LOCALIZING`) 제한, 상태를 못 읽었을 때 다시 읽는 제한 |
| `PC_WATCH_S` | 15 | 준비된 Pode를 지켜보는 간격 |
| `PC_CAMERA_WAIT_S` | 3 | 송출을 띄운 뒤 살아 있는지 보기 전 대기 |
| `PC_SSH_TIMEOUT` | 60 | SSH 명령 하나의 제한 |
| `PC_STOP_WAIT_S` | 25 | `stop.sh` 뒤 남은 것을 정리하기 전 대기 |
| `PC_START_WAIT_S` | 60 | 정지할 때 로봇의 `start.sh`가 끝나기를 기다리는 제한 |

표의 시간은 기본 값입니다. SSH로 물어보는 시간이 더해지므로 지켜보기가 꼭 15초마다 갱신되지는 않습니다. 운영 화면은 `PC_`로 시작하는 환경 값을 스크립트에 넘기지 않으므로 화면에서는 늘 처음 값입니다.

## 운영 순서

- 켜기: DB → 브리지 → central → 로봇 전원 → Pode 전부 연결(준비됨) → 작업 공간 비우기 · 서비스 정지 확인 → 주행 관제 → 관리자 화면 [비상정지] → 정지 표시와 장치의 실제 정지 확인(확인 못 하면 여기서 멈춤) → [비상정지 해제] → Pode 상태 · 영상 확인 → [작업 시작]. 컨테이너는 모두 같은 망 · 같은 주소. central은 브리지를 찾을 때까지 기다리므로 먼저 켜도 동작은 하지만 화면 안내는 이 순서입니다.
- 끄기: 관리자 화면 [서비스 정지] → 배정된 운반 완료 · 실제 정지 확인 → 주행 관제 정지 → Pode 세션 정지 성공 확인 → 로봇 전원 끄기 → central → 브리지 → DB.
- [다시 시작] · 주행 관제 재시작 · 시험에서도 주행 관제를 켤 때는 위의 비상정지 순서를 그대로 따릅니다.
- 브리지를 켜면 비상정지도 같이 켜지고, 주행 관제를 껐다 켜도 비상정지는 그대로입니다. 끌 때는 주행 관제를 먼저 끕니다. 터미널의 `bridge_docker.sh down`은 이 순서를 검사하지 않습니다.
- [비상정지] 주소는 운영 화면이 넘기므로 `IPONIC_BRIDGE_ARGS`는 다른 주소를 쓸 때만 둡니다(사용 안내 1절).
- 서비스 실행 중(`RUN`)에 주행 관제나 central을 끄면 운반 건이 보류로 돌아가거나 새 운반 건이 밀립니다. 그래서 `RUN`이면 끄기를 막습니다.
- 끄고 켜도 비상정지 상태(`~/.ros/estop_state.json`)와 통신 기록(`~/iponic_logs/comm`)은 호스트에 남습니다. 컨테이너 쪽 자세한 내용은 `docker/fleet/README.md`.

## 실물 Pode를 고를 때

주행 관제에서 Pode를 실물로 고르면 컨테이너가 그 Pode의 PC 도킹 노드와 영상 받기를 함께 띄웁니다. 로봇은 `DOCK_STUB=1`로 떠 있어야 하고(아니면 망 검사가 켜기를 막음) 영상을 관제 PC(컨테이너가 도는 PC, 운영 화면을 브라우저로 연 PC가 아님)로 보내야 합니다. 둘 다 "Pode 연결 준비"가 해 줍니다. 자세한 것과 켠 뒤 확인은 `docker/fleet/README.md` "실물 Pode를 쓸 때"를 봅니다.

## tmuxp · 실행 창과 섞지 않기

- tmuxp 세션(`iponic-local` 등)은 브리지 · central · 주행 관제를 한 세션에 띄웁니다. 그것이 도는 동안 운영 화면은 셋 모두 "외부 실행"으로 보고 켜기를 막습니다. 섞어 쓰지 않습니다.
- 실행 창(`python3 tools/run/fleet_launcher.py`)으로 띄운 주행 관제도 "외부 실행"이라 운영 화면이 끄지 않습니다. 반대로 컨테이너 주행 관제가 돌면 실행 창의 실행 전 검사가 막습니다.

## 한계 (이번 판)

- LAN에서 바로 열리지 않습니다(SSH 포트 전달만).
- 운영 화면을 다시 켜면 "처리 중" 표시는 사라집니다. 상태는 다시 읽어 맞춥니다.

## 시험

```bash
PYTHONPATH=tools/ops:tools/run ~/venv/iponic/bin/python -m pytest tools/ops/test -q
```

ROS 없이 돕니다(CI pytest 작업의 "운영 화면 판단" 단계).

```bash
bash tools/ops/test/test_pode_connect.sh
```

연결 스크립트 시험입니다. 가짜 `ssh`를 써서 로봇 없이 돕니다.
