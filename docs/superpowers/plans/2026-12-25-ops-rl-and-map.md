# 운영 화면 RL 켜기 · 지도 바탕 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

> **상태 (2026-12-28):** PR #128(068e3ffc)로 구현 · 병합했습니다. 체크박스는 갱신하지 않았습니다. RL 설정 파일은 구현에서 `/tmp/fleet_params_rl.yaml`로 바꿨습니다(`/tmp/home`은 쓸 수 없음, `docker/fleet/entrypoint.sh`).

**Goal:** 운영 화면에서 주행 관제를 고래밥(RL) 끔 / 목업 / 실물로 켜고, 시작 자리 지도를 관리자 지도 바탕으로 그린다.

**Architecture:** 화면 `rl` → `ops_core.Action.rl` → `fleet_docker.sh --rl` → `IPONIC_RL` → entrypoint가 RL 설정 파일과 launch 인자(`params_file`, `fake_stand_box`)를 만든다. 지도는 관리자 `map.js`의 바탕 함수 복사.

**Tech Stack:** Python 3(FastAPI, pytest), bash, ROS 2 launch(Python), 순수 JS · SVG

**Spec:** `docs/superpowers/specs/2026-12-25-ops-rl-and-map-design.md`

## Global Constraints

- RL 값은 `off` · `mock` · `real` 셋. 끔이 아니면 Phony는 목업(`arm_ship`이 가짜 팔에 있음).
- 거절 글: "고래밥(RL) 처리를 켜면 출고 팔(Phony)은 목업만 씁니다"
- RL 설정 파일: `/tmp/home/fleet_params_rl.yaml`, 원본 `$repo/pc/fleet_core/fleet_core/data/fleet_params.yaml`의 `^stand_enabled: false` 한 줄만 `true`로.
- RL 실물이면 `fake_stand_box:=false`. `estop_it.launch.py` 기본 `fake_stand_box` = `true`.
- 화면 글에 내부 이름을 새로 쓰지 않는다("고래밥", "출고 팔(Phony)").
- 실행 창(`fleet_launcher.py`) · `Choice` · 저장 파일은 바꾸지 않는다.

## Review Focus

- RL 실물 + 개인 망(local): 서버가 거절해야 함("실물은 실물 망에서만") → Task 2 시험
- 켜진 컨테이너에 `IPONIC_RL`이 없음(이 PR 전 이미지): 끔으로 보임 → Task 2 시험
- 원본 설정에 `stand_enabled` 줄이 없거나 둘: entrypoint가 끝냄 → Task 1 시험
- RL이 끔이 아닌데 화면 잠금을 건너뛴 요청(Phony real): 서버 거절 → Task 2 시험
- 지도 이미지 못 읽음: 화살표는 남음 → Task 3 손 확인

---

### Task 1: 컨테이너 줄 (launch · entrypoint · compose · fleet_docker.sh)

**Files:** `bringup/iponic_bringup/launch/estop_it.launch.py`, `docker/fleet/entrypoint.sh`, `docker/fleet/compose.yaml`, `tools/run/fleet_docker.sh`; 시험 `pc/estop/test/test_launch_estop_it.py`, `docker/fleet/test_fleet_docker.sh`

**Interfaces:** Produces `fleet_docker.sh … up fleet --rl <off|mock|real>` (기본 off, 한 번만), 환경 `IPONIC_RL`; entrypoint `ep_rl_params <repo> <out>`(설정 파일 만들기, 실패 1), `ep_fleet_args`가 RL이면 `params_file:=…`, 실물이면 `fake_stand_box:=false` 줄을 더함.

- [ ] 시험 먼저: estop_it `include_arguments`에 `fake_stand_box`(기본 "true", 받은 값 통과); fleet_docker `--rl` 해석(off/mock/real, 틀린 값 · 두 번 · central에서 거절), `--rl mock` + `--fake-arms none` 오류, `IPONIC_RL` export; entrypoint `ep_fleet_args`(RL mock/real/off 줄), `ep_rl_params`(한 줄 바뀜, 줄 없음 · 둘이면 1), 틀린 `IPONIC_RL` 거절.
- [ ] 실패 확인 → 구현 → 통과(`bash docker/fleet/test_fleet_docker.sh`, `python3 -m pytest pc/estop/test/test_launch_estop_it.py`).
- [ ] 커밋

### Task 2: 운영 화면 서버 (ops_core · ops_sys)

**Files:** `tools/ops/ops_core.py`, `tools/ops/ops_sys.py`; 시험 `tools/ops/test/test_ops_core.py`, `test_ops_sys.py`

**Interfaces:** `Action.rl: str = "off"`; 요청 칸 `rl`(주행 관제 켜기에서만, 없으면 off); `FleetState.rl: str | None`(컨테이너 `IPONIC_RL`, 없거나 빈 값이면 "off"); `_command`가 `--rl <값>`을 붙임; 이력 `rl`.

- [ ] 시험 먼저: 해석(off/mock/real, 틀린 값, 다른 대상에서 거절, RL+Phony real 거절), local+RL real 막음, RL real 확인 질문 줄(단독 · 실물 장치 질문과 함께 · 동의 글에), `--rl` 인자, `IPONIC_RL` 읽기, 이력 칸, state JSON에 `rl`.
- [ ] 실패 확인 → 구현 → 통과(`python3 -m pytest tools/ops/test`).
- [ ] 커밋

### Task 3: 화면 (index.html · ops.js · ops.css)

- [ ] RL 칸(`#fleet-rl`, 끔/목업/실물), 끔이 아니면 `#dev-phony` 목업 · 잠금, `startExtra`에 `rl`, 켜진 동안 도는 값으로 잠금, 실행 줄 · 이력 글.
- [ ] 지도: `viewBox 0 -18 264 146`, `terrain` · `station`(상태등 없음) · `cobot` 복사, CSS 복사.
- [ ] `node --check tools/ops/static/ops.js`, ops_web 띄워 화면 확인(스크린샷), 커밋.

### Task 4: 문서

- [ ] `tools/ops/README.md`, `docs/운영_화면_사용_안내.md`, `docs/RL_운영_실행_안내.md`, `docker/fleet/README.md`, 컨테이너 설계 5장 판 올림. 커밋.
