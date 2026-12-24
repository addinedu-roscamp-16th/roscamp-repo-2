# 운영 화면

관제 PC에서 주문 DB, 서비스 브리지, 주문 처리(central), 주행 관제 컨테이너를 켜고 끄는 화면입니다. 같은 화면에서 디스커버리 서버의 상태와 각 칸의 최근 로그, 조작 이력도 봅니다.

- 설계: `docs/superpowers/specs/2026-12-22-lan-container-operations-design.md` (v0.5), 주행 관제 · central 켜기 · 끄기는 `docs/superpowers/specs/2026-12-23-fleet-container-ops-design.md`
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
| 서비스 브리지 | 망(`local` · `real`)을 골라 켜기 · 끄기(`tools/run/bridge_docker.sh`) | DB 응답 없음, 포트 8000 사용 중, 호스트에서 띄운 브리지(tmux)가 돎, 서비스 실행 중(`RUN`)이면 끄기 막힘 |
| 주문 처리(central) | 망(`local` · `real`)을 골라 켜기 · 끄기(`tools/run/fleet_docker.sh`) | 이미 켜져 있음, 호스트에서 띄운 central이 돎, 브리지 · 주행 관제와 망 · 주소가 다름, `real`인데 다른 central이 망에 보임, 서비스 실행 중(`RUN`)이면 끄기 막힘 |
| 주행 관제 | 망과 장치(Pode1 · 2 · 3, Phody, Phony 각각 실물/목업)를 골라 켜기 · 끄기(`tools/run/fleet_docker.sh`) | 이미 켜져 있음, 호스트 실행 창 · tmuxp의 주행 관제 · 비상정지가 돎, 포트 8100 사용 중, `local`인데 실물 장치를 고름, 실물로 고른 Pode의 도킹이 이미 망에 보임(로봇이 PC 도킹 모드가 아님), 망 · 주소가 다름, 서비스 실행 중(`RUN`)이면 끄기 막힘 |
| 디스커버리 서버 | 상태만. 주소 입력 칸은 브리지(`real`) · central · 주행 관제가 함께 씀 | - |

- 막히면 까닭을 모두 보여 줍니다. 조작은 한 번에 하나만 받으며, 처리 중에 누르면 "처리 중입니다"가 나옵니다.
- `real` 브리지는 확인 창(실물 망에 붙는다는 경고)에서 [확인]을 누른 경우에만 `bridge_docker.sh real up -d --confirmed-real`로 켭니다.
- 주행 관제에서 실물 장치를 하나라도 고르면 확인 창(움직이는 장치 목록)에서 [확인]을 누른 경우에만 `fleet_docker.sh <망> up fleet -d … --confirmed-real-devices`로 켭니다.
- 브리지 · central · 주행 관제는 같은 망 · 같은 디스커버리 주소여야 합니다. 이미 켜진 것과 다르면 켜기를 막고, 켜진 `real`이 있으면 주소 칸을 잠급니다.
- 브리지가 응답하지 않을 때 브리지 · central · 주행 관제 끄기를 누르면 "그래도 끌까요?"를 한 번 묻습니다(운반 중인지 알 수 없기 때문).
- DB는 `stop`으로만 끕니다. 데이터 볼륨 `ifp_orderdb_data`는 지우지 않습니다.
- 조작 이력은 `~/.local/state/iponic/ops_history.jsonl`에 한 줄씩 남습니다(시각, 계정, 조작, 결과, 출력 마지막 20줄). 이름에 DSN · PASSWORD · SECRET · TOKEN이 든 환경 값은 `***`로 가립니다. 단, 스크립트가 환경 밖의 비밀(파일 내용 등)을 출력하면 그대로 남습니다.

## 운영 순서

- 켜기: DB → 브리지 → central → 주행 관제(모두 같은 망 · 같은 주소). central은 브리지를 찾을 때까지 기다리므로 먼저 켜도 동작은 하지만 화면 안내는 이 순서입니다.
- 끄기: 관리자 화면 [서비스 정지] → 주행 관제 → central → 브리지 → DB.
- 서비스 실행 중(`RUN`)에 주행 관제나 central을 끄면 운반 건이 보류로 돌아가거나 새 운반 건이 밀립니다. 그래서 `RUN`이면 끄기를 막습니다.
- 끄고 켜도 비상정지 상태(`~/.ros/estop_state.json`)와 통신 기록(`~/iponic_logs/comm`)은 호스트에 남습니다. 컨테이너 쪽 자세한 내용은 `docker/fleet/README.md`.

## 실물 Pode를 고를 때

주행 관제에서 Pode를 실물로 고르면 컨테이너가 그 Pode의 PC 도킹 노드와 영상 받기를 함께 띄웁니다. 켜기 전에 로봇을 `DOCK_STUB=1`로 시작하고(아니면 망 검사가 켜기를 막음), 로봇에서 `camera_tx.sh <관제 PC 주소>`(컨테이너가 도는 PC, 운영 화면을 브라우저로 연 PC가 아님)로 영상을 보내야 합니다. 자세한 것과 켠 뒤 확인은 `docker/fleet/README.md` "실물 Pode를 쓸 때"를 봅니다.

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
