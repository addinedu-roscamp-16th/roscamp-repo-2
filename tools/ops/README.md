# 운영 화면

관제 PC에서 주문 DB와 서비스 브리지 컨테이너를 켜고 끄는 화면입니다. 같은 화면에서 브리지, DB, 주행 관제, 주문 처리(central), 디스커버리 서버의 상태와 최근 로그, 조작 이력도 봅니다.

- 설계: `docs/superpowers/specs/2026-12-22-lan-container-operations-design.md` (v0.3)
- 계획: `docs/superpowers/plans/2026-12-22-ops-screen.md`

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
| 주행 관제 · 주문 처리(central) · 디스커버리 서버 | 상태만 | - |

- 막히면 까닭을 모두 보여 줍니다. 조작은 한 번에 하나만 받으며, 처리 중에 누르면 "처리 중입니다"가 나옵니다.
- `real` 브리지는 확인 창(실물 망에 붙는다는 경고)에서 [확인]을 누른 경우에만 `bridge_docker.sh real up -d --confirmed-real`로 켭니다.
- 브리지가 응답하지 않을 때 끄기를 누르면 "그래도 끌까요?"를 한 번 묻습니다.
- DB는 `stop`으로만 끕니다. 데이터 볼륨 `ifp_orderdb_data`는 지우지 않습니다.
- 조작 이력은 `~/.local/state/iponic/ops_history.jsonl`에 한 줄씩 남습니다(시각, 계정, 조작, 결과, 출력 마지막 20줄). 이름에 DSN · PASSWORD · SECRET · TOKEN이 든 환경 값은 `***`로 가립니다. 단, 스크립트가 환경 밖의 비밀(파일 내용 등)을 출력하면 그대로 남습니다.

## 한계 (이번 판)

- 주행 관제는 켜고 끄지 않습니다. 관제 PC의 주행 관제 실행 창(`python3 tools/run/fleet_launcher.py`)에서 합니다. 화면에 보이는 "마지막으로 고른 값"은 실행 창이 저장한 값이라 실제로 돌고 있는 값과 다를 수 있습니다.
- LAN에서 바로 열리지 않습니다(SSH 포트 전달만).
- 운영 화면을 다시 켜면 "처리 중" 표시는 사라집니다. 상태는 다시 읽어 맞춥니다.

## 시험

```bash
PYTHONPATH=tools/ops:tools/run ~/venv/iponic/bin/python -m pytest tools/ops/test -q
```

ROS 없이 돕니다(CI pytest 작업의 "운영 화면 판단" 단계).
