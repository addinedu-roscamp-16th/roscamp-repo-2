# 운영 화면: 고래밥(RL) 운영 켜기 · 관리자 지도 그림 맞추기 설계

- **판:** v0.1 · 2026-12-25(금)
- **근거:** 사용자 요청 12-25("지도 이미지 변경 적용", "고래밥(RL) 상품 처리 실행 조건 추가"), [고래밥 운영 실행 안내](../../RL_운영_실행_안내.md) v0.1 1 · 2장, [운영 화면 Pode 연결 준비 설계](2026-12-24-pode-connect-design.md), [주행 관제 컨테이너 설계](2026-12-23-fleet-container-ops-design.md) 5장, PR #116(TT-123 관리자 지도)
- **읽는 사람:** 운영 화면(`tools/ops`) · 주행 관제 컨테이너(`docker/fleet`)를 고치거나 검토하는 사람

## 1. 왜

- 관리자 지도는 #116에서 입체 바탕(바닥 · 벽 · 선반 두께)과 Phony · Phody 자리 판으로 바뀌었다. 운영 화면의 시작 자리 지도는 아직 평면 점유 지도라서, 두 화면의 경기장 모양이 다르게 보인다.
- 운영 화면의 주행 관제 켜기는 늘 일반 운영(`stand_enabled: false`)이다. 고래밥(RL) 운영은 안내서대로 손으로 설정 파일을 복사하고 launch 인자를 바꿔야 한다.
- 출고 자리의 실물 팔은 하나다. 출고 교환(Phony)과 고래밥 세우기 가운데 한쪽만 실물로 쓸 수 있다. RL을 켜면 출고 교환은 목업(가짜 출고 팔, 사람이 바구니 교환)이다(사용자 12-25).

## 2. 목표 · 비목표

- 목표
  - 운영 화면 시작 자리 지도를 관리자 지도와 같은 바탕(입체 바탕 · 자리 판 · `viewBox 0 -18 264 146`)으로 그린다. 시작 자리 화살표 · Pode 이름은 그대로 위에 얹는다.
  - 주행 관제 켜기에 **고래밥(RL) 처리: 끔 / 목업 / 실물**을 더한다. 끔이 아니면 출고 팔(Phony)은 목업으로 고정한다(화면 · 서버 · 스크립트 세 곳에서 막음).
- 비목표
  - 팔 자리 상태등: 운영 화면은 팔 상태를 받지 않는다. 자리 판은 상태 글 없이 그린다.
  - 실물 세우기 노드(`arm_stand_box`) 켜기: 운영 화면 밖에서 켠다. 확인창에서 알린다.
  - 운영 전환 조건 T-1 ~ T-4 검사: 켜진 동안은 RL 선택이 잠기고, 바꾸려면 끄고 켠다. 조건은 안내서대로 사람이 지킨다.
  - 주행 관제 실행 창(`tools/run/fleet_launcher.py`, tkinter): 바꾸지 않는다. 저장 파일(`fleet_launcher.json`) 모양도 그대로 둔다.
  - 설정 파일 원본(`fleet_params*.yaml`) 수정.

## 3. 방법(고른 것과 버린 것)

| 항목 | 고른 것 | 버린 것 |
|---|---|---|
| 지도 바탕 | 관리자 `map.js`의 `terrain` · `station` · `cobot`과 CSS를 `ops.js` · `ops.css`로 복사(지금 좌표 상수도 "관리자 지도와 같음" 복사본) | 운영 화면이 브리지의 `map.js`를 불러 씀: 운영 화면이 브리지 정적 폴더 구조와 `words.js`에 묶임 |
| RL 설정 파일 | 컨테이너 entrypoint가 이미지 안의 `fleet_params.yaml`을 `/tmp/home/fleet_params_rl.yaml`로 복사해 `stand_enabled: true`로 바꾼 뒤 `params_file:=`로 넘김. 바뀐 줄이 정확히 한 줄인지 확인하고 아니면 끝냄 | 저장소에 RL 설정 파일을 하나 더 둠: 원본이 바뀔 때 따라가지 않음(안내서 1장 "복사본을 다시 만듭니다") |
| RL 값 전달 | 화면 `rl` → `ops_core.Action.rl` → `fleet_docker.sh --rl <off\|mock\|real>` → 환경 값 `IPONIC_RL` → entrypoint → launch 인자 | `Choice`(실행 창과 공유)에 칸 더하기: 실행 창 · 저장 파일까지 바뀜 |

## 4. 동작

### 4-1. RL 선택

| 선택 | `stand_enabled` | 출고 팔(Phony) | launch 인자 |
|---|---|---|---|
| 끔(기본) | false(기본 설정) | 목업 · 실물 | 지금과 같음 |
| 목업 | true | 목업 고정 | `params_file:=/tmp/home/fleet_params_rl.yaml` (가짜 출고 팔이 교환 + 세우기, 안내서 2-2) |
| 실물 | true | 목업 고정 | 위 + `fake_stand_box:=false` (가짜 출고 팔은 교환만, 실물 세우기 노드가 `/arm_ship/stand_box`, 안내서 2-1) |

- 막는 곳
  - 화면: RL이 끔이 아니면 출고 팔 칸을 "목업"으로 바꾸고 잠근다.
  - 서버(`ops_core.parse_action`): `rl`은 주행 관제 켜기에서만 받고, 값은 `off · mock · real`, RL이 끔이 아닌데 Phony가 `real`이면 거절 글 "고래밥(RL) 처리를 켜면 출고 팔(Phony)은 목업만 씁니다".
  - 스크립트(`fleet_docker.sh`): `--rl mock|real`인데 가짜 팔에 `arm_ship`이 없으면 같은 뜻의 오류로 끝냄(호스트에서 직접 부를 때도 지킴).
  - entrypoint: `IPONIC_RL`이 `off · mock · real` · 빈 값이 아니면 끝냄. 빈 값은 끔.
- 확인 질문: RL 실물이면 켜기 전에 "고래밥 실물 세우기: 세우기 노드는 따로 켜야 하고, 출고 팔 바구니 교환은 사람이 합니다. 계속할까요?"를 묻는다(화면 글에는 노드 이름을 쓰지 않고, 켜는 법은 고래밥 운영 안내 2-1). 실물 장치 확인 질문 · Pode 문구 동의가 있으면 그 글에 이 줄을 더한다.
- 개인 망(local)에서도 RL 목업은 켤 수 있다. RL 실물은 실물 망(real)에서만(실물 장치 규칙과 같음).

### 4-2. 표시

- 켜진 주행 관제 카드의 실행 줄 끝에 ` · 고래밥 목업` / ` · 고래밥 실물`(끔이면 붙이지 않음). 값은 컨테이너 환경 `IPONIC_RL`에서 읽는다(`FleetState.rl`).
- 켜진 동안 RL 칸은 도는 값으로 잠근다. 꺼져 있으면 마지막으로 고른 값을 그대로 둔다(저장하지 않음, 새로 열면 끔).
- 조작 이력: 주행 관제 켜기 줄에 `rl` 칸을 남기고, 화면은 끔이 아닐 때 "고래밥 목업 · 실물"을 보인다.

### 4-3. 지도

- `viewBox 0 -18 264 146`. 바탕은 관리자 지도와 같은 `terrain`(점유 지도를 가면으로 써서 벽 윗면 · 옆면, 선반 사각형 79, 32, 95 × 46), Phony 자리 판(16, -13, 52 × 18, 팔 하나), Phody 자리 판(224, 46, 34 × 36, 팔 둘). 상태등은 그리지 않는다.
- 시작 자리 화살표와 이름의 좌표 변환은 그대로(지도 칸 = 228 × 128).
- 그림을 읽지 못하면 지금처럼 화살표만 남는다(바탕은 가면이 없으면 바닥만 보임).

## 5. 바뀌는 파일

- `tools/ops/static/index.html` · `ops.js` · `ops.css`: RL 칸, 출고 팔 잠금, 실행 줄 · 이력 글, 지도 바탕
- `tools/ops/ops_core.py`: `Action.rl`, 해석 · 거절, 확인 질문 줄, 이력 칸, `FleetState.rl`
- `tools/ops/ops_sys.py`: `--rl` 인자, 컨테이너 환경에서 `IPONIC_RL` 읽기
- `tools/run/fleet_docker.sh`: `--rl` 해석 · 검사, `IPONIC_RL` 내보내기
- `docker/fleet/compose.yaml`: `IPONIC_RL` 환경 값
- `docker/fleet/entrypoint.sh`: RL 설정 파일 만들기, launch 인자
- `bringup/iponic_bringup/launch/estop_it.launch.py`: `fake_stand_box` 인자를 `pc.launch.py`로 넘김(기본 `true`)
- 시험: `tools/ops/test/*`, `docker/fleet/test_fleet_docker.sh`, `pc/estop/test/test_launch_estop_it.py`
- 문서: `tools/ops/README.md`, `docs/운영_화면_사용_안내.md`, `docs/RL_운영_실행_안내.md`(운영 화면으로 켜는 법 한 절), `docker/fleet/README.md`, 주행 관제 컨테이너 설계 5장

## 6. 판 기록

| 날짜 | 판 | 내용 |
|---|---|---|
| 2026-12-25 | v0.1 | 처음 씀(사용자 승인: 지도 바탕 복사, RL 끔 / 목업 / 실물, RL이면 Phony 목업 고정) |
