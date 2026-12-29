# 7회차 비상정지(B안) 설계안

- **판** v0.3 (2026-12-17) · **상태** 2차 토의 사용자 결정 반영(12-16), 구현 계획 반영(12-17), 구현 중. 사용자 결정은 12-1에 모았습니다.
- **작성일** 2026-12-15 · **고친 날** 2026-12-17 · **코드 기준** v0.1은 브랜치 `feat/sprint7-close` `b39bf2e`(팀 `dev` `09ab5dd` + 마감 C-13, PR 전). v0.2는 여기에 PR #73 `feat/e-stop-contract` `66b4002`(contract 1.10, `bfe781a` · `b5281f4` 위에 12-16 보탬), 본 checkout `feat/sprint7-close` `a7a79b0`, [시험 모드 설계](2026-12-16-sprint7-test-mode-design.md) v0.4(브랜치 `feat/sprint7-test-mode` `b2ea30b`)를 더합니다. **줄 번호는 v0.1 기준(`b39bf2e`)이고, 2차 토의가 준 곳만 새로 적었습니다**(`a7a79b0` · 시험 모드 작업 트리 기준). fleet · 로봇 쪽 줄 번호는 [fleet 개발 요청 AI용](../../../참고사항/스프린트_7회차/개발요청_fleet_7회차_2026-12-15_AI용.md)(`1cd3b4e` 기준)을 따르고, 여기서 다시 확인한 것만 이 커밋 줄로 적습니다.
- **대상** [7회차 주문·운영 로드맵](../../../reports/스프린트_7회차/주문-운영-로드맵.md) v0.7 1-2절 ES-01 ~ ES-10. 개발 12-14 ~ 18, 예행 12-17, 5차 연동 시험 12-18(연장 시 12-19). contract 1.10은 PR #73(검토 중)입니다. PR 순서 · 일정은 9장입니다.
- **적용 기준** 로드맵 v0.7 0장 결정(B안, U7-03 · U7-04, F-41 · F-42 · F-43, contract 1.10, 팔), 개발 요청 문서 세 개의 2장 "비상정지 공통 규칙" v4와 회신 절의 결정(F-41 ~ F-49 · H-12 ~ H-15 · S-4 ~ S-6), [7회차 마감 설계](2026-12-15-sprint7-closing-design.md) v0.5 부록 A. 비상정지 시나리오 (제안) v3(Confluence 13139970, P-01 ~ P-14)는 열어 보지 못해 저장소 사본(요청 문서 2장, [비상정지 순서도](../../../design/diagrams/비상정지_순서도.drawio) v1.5, [관리자 스토리보드](../../../design/diagrams/관리자_스토리보드.drawio) 9번 탭)으로 확인했습니다.
- **토의 기록** [1차 토의](../../../reports/스프린트_7회차/토의_비상정지_설계_2026-12-15.md)(U-01 ~ U-09), [2차 토의](../../../참고사항/스프린트_7회차/토의_비상정지_설계_2차_2026-12-16.md)(codex 2차 검토 R2-01 ~ R2-14, 사용자 결정 1 ~ 5). 이 문서에서 "결정 1 ~ 5"는 2차 토의 5장의 사용자 결정(12-16)입니다.
- **원칙** 이미 있는 장치(PAUSE, 로봇에서 떨어진 보류, 관리 명령 outbox, `admin_action`, F-18 바구니 확인 대기, 배정 닫힘 게이트)로 정합니다. 새 장치가 꼭 필요한 곳은 12장에 가장 작은 안으로 올렸습니다.
- **담당 표기** "주문·운영 관제 담당"은 주문 코어(`orders/orchestrator.py` · `report_queue.py`) · central · 서비스 브리지 · 웹 · 주문 DB와 estop 노드를 맡습니다. "Pode 주행 관제(fleet) 담당 박정욱 님"은 `pc/fleet_manager` · `pc/fleet_core`(주문 코어 제외) · `pode/` · `sim/`의 주인입니다. 팔은 Phody 신초희 님, Phony 채정민 님입니다.

## 1. 범위와 논의 상태

| 항목 | 상태 | 이 설계의 안 |
|---|---|---|
| 범위 B안(정지 + 정리) | **결정(12-15, 로드맵 0장)** | 정지 → 진행 중 운반 건 `HELD(ESTOP)` → 관리자가 기존 버튼으로 정리 → 해제 → PAUSE 유지 → [작업 시작]. P-12의 "해제 때 자동으로 접수됨으로 되돌림"보다 우선 |
| [비상정지] 길(U7-04) · 락 길(U7-03) | **[비상정지] 길 결정(12-15). 락 길은 조건부(결정 1, 12-16)** | 버튼은 브리지를 거치지 않고 estop 노드 HTTP를 직접 부름. 해제 · 락은 브리지가 권한을 확인한 뒤 estop 노드 서비스를 부름(2장). 락 길 · `LOCK_RELEASED` 해제 거절 · F-36 ① · 시험 6은 한 묶음으로, 시험 5가 예행에서 통과하고 시간이 남을 때만 넣음. 못 넣으면 묶음째 8회차(9장) |
| contract 1.10(ES-01) | **PR #73 `feat/e-stop-contract`(검토 중)** | 3장은 PR #73(`66b4002`)을 따름. 해제 `EStopRelease`, 거절 순서 대상 → `ESTOP` → `MODE_MISMATCH` · `NOT_TEST_MODE`, `EStop.stamp` 단조 증가, `Dock` 사유 칸 없음, `PICK_FAILED` 주석 |
| 정지 때 작업 모드 기록 | **정함(D-02, PR #73에 1차 권고대로)** | 브리지가 정지 값을 보면 `write_run_mode`로 PAUSE를 쓰고 `admin_action` 줄을 남김. 계정 없는 줄은 좁힌 CHECK로만 허용(4-5) |
| `HELD(ESTOP)`의 정리 버튼 | **로드맵 1-2 표는 "구현 검토안" → 12장 D-03** | 치움 · 격리 보류(`ROBOT_FAULT`)와 같은 "로봇에서 떨어진 보류"로 다룸. 확정 `placed`만 셈(5장, 1차 U-03) |
| 마감과의 관계(부록 A) | **되살림 확정(사용자 결정 12-16), 고침 위치는 결정 3 → 12장 D-01** | `_finish` 고침 전부를 `feat/e-stop-bridge-web`에(8-1) |
| 팔 실물(ES-07) | **결정(12-15)** | 이번 회차는 협의 · 착수, 5차 시험 대상은 Pode 3대와 가짜 팔. 팔 락은 이번 회차에 다루지 않음(H-14 · S-6 · F-43) |
| 하지 않는 것 | **결정(로드맵 1-2 9번 탭 범위)** | 태블릿 화면, 해제 체크리스트(P-09), 1초 안 응답 없는 로봇 경고(P-14), 비상정지 신호 끊김 감지, 실물 `pode_dock`, 팔 락 서버 |

설계 검토 사항 v1.24에서 비상정지에 닿는 항목은 Q-29(결정, 결론 4 "비상정지도 같은 원칙")뿐입니다. 열린 Q-28(도킹 실패 격리)은 비상정지 중 온 Dock 실패를 세지 않으므로(RQ-F11) 건드리지 않고, Q-08(알림 화면 방식)은 비상정지를 알림 줄이 아닌 `work_state`로 보이므로 닿지 않습니다.

## 2. 구성과 메시지 흐름

| 구성 | 프로세스 · 파일 (제안) | 담당 |
|---|---|---|
| estop 노드 | 새 패키지 `pc/estop`(ament_python), 실행 파일 `estop_node`. central · fleet과 별도 프로세스(P-01). 상태 파일(`~/.ros/estop_state.json`, 실행 인자로 바꿈) | 주문·운영 관제 |
| 비상정지 대역 | 같은 패키지 `estop_stub`: `active=false`만 한 번 내는 LATCHED 발행기(F-42 (다)). estop 노드와 한 실행에 함께 띄우지 않음 | 주문·운영 관제 |
| 브리지 | `/safety/estop` 구독, 정지 기록 · [작업 시작] 거절, 해제 · 락 명령 outbox(4장) | 주문·운영 관제 |
| 주문 코어 | `HELD(ESTOP)` 만들기(5장) | 주문·운영 관제 |
| fleet 노드 · 교통 층 | `/safety/estop` 구독, 새 goal 막기, `ESTOP` 결과 분류, 해제 뒤 F-18(ES-09) | 구현 주문·운영 관제, 리뷰 박정욱 님(F-41) |
| central | 바꾸지 않음. 브리지가 보내는 PAUSE(`SetRunMode`)와 `HELD` 보고를 지금처럼 받음 | — |
| 로봇 | `pode_fsm` · 가짜 Pode · Gazebo 도킹 대역(ES-06, 박정욱 님), 가짜 팔 둘(ES-08, 구현 주문·운영 관제 · 리뷰 박정욱 님), Phody · Phony 실물(ES-07, 다음 회차 확인) | 7장 |

**정지.**
1. 관리자가 어느 관리자 화면에서든 위쪽 [비상정지]를 누릅니다. 확인 창은 없습니다(스토리보드 9번 탭 장면 1). 브라우저가 estop 노드의 `POST /estop`(본문 `{"source": "ADMIN"}`)을 직접 부릅니다. 주소는 브리지 ROS 매개변수 `estop_url`(예 `-p estop_url:=http://<PC>:8100/estop`, 사용자 결정 4 12-17)을 관리자 스냅샷 칸 `estop_url`로 내려 받습니다. estop 노드는 다른 출처의 화면이 부르므로 CORS 답 머리를 냅니다. 이 HTTP는 **정지만** 받습니다(해제 · 락 길은 HTTP로 열지 않음).
2. estop 노드는 상태 파일에 `active=true` · `source` · `stamp`(앞 값보다 큼, 3장)를 먼저 쓰고(P-03) `/safety/estop`을 냅니다(P-02 QoS = contract `LATCHED`). 파일은 원자적으로 저장하고(임시 파일 → 이름 바꾸기), 켜질 때 읽지 못하면 `BOOT` 정지로 시작합니다(1차 C1). 이미 `active=true`면 파일 · 발행을 바꾸지 않고 200으로 답합니다. HTTP 200은 "정지 요청을 받음"일 뿐 "로봇이 멈춤"이 아닙니다. 로봇이 멈췄는지는 판의 로봇 줄로 따로 봅니다(6장).
3. 로봇은 스스로 멈추고 `ESTOP`을 보고하고 유지합니다(요청 문서 2-2 규칙 1 ~ 3, 7장). fleet은 새 goal을 막고 Pode goal을 거둡니다(ES-09). 주문 코어는 Pode에 묶인 주문을 `HELD(ESTOP)`으로 보고합니다(5장). 브리지는 `run_state`를 PAUSE로 쓰고 central에 보냅니다(4-1).
4. 화면은 WS `work_state.estop`으로 정지를 보고 비상조치 판을 엽니다(6장).

**락(P-08, U7-03). 결정 1의 조건부 묶음이라 넣을 때만 있습니다.** 비상조치 판 [락 해제] · [락 잠금] → `POST /api/admin/commands/estop_lock_release` · `estop_lock_engage` → 브리지가 `admin_action` `LOCK_RELEASE` · `LOCK_ENGAGE`(SENT)를 커밋 → `CommandSender`가 estop 노드 `/safety/set_lock`(`SetLock`, 같은 `request_id`)을 부름 → estop 노드는 **자기 값이 정지 중일 때만** 로봇 `/{robot}/set_lock`을 직접 부르고 로봇의 답을 그대로 돌려줌(fleet을 거치지 않음) → 브리지가 답을 최종 결과로 적음(4-3). 로봇은 `lock` 칸으로 상태를 알리고, fleet이 그 값을 따라 `_released`를 맞춥니다(F-36 ①).

**해제(P-05).** [비상정지 해제] → `POST /api/admin/commands/estop_release` → 브리지가 로그인한 관리자를 확인하고 `run_state` 행 잠금 아래 PAUSE와 `ESTOP_RELEASE`(SENT, 접수 때 본 정지 `stamp`를 `payload.stamp`에 고정)를 함께 커밋 → `CommandSender`가 `/safety/release`(`EStopRelease`, 그 `stamp`)를 부름 → estop 노드는 지금 정지의 `stamp`와 같을 때만 파일에 `active=false`를 쓰고 냄 → 로봇은 움직이지 않고 쉼 상태로(정리할 것이 있으면 ERROR, 규칙 6) → fleet은 막음을 유지한 채 F-18 조건의 Pode에 바구니 확인 대기를 켬.

**해제 뒤 PAUSE로 남는 까닭.** 세 겹입니다. ① 정지 동안 브리지는 PAUSE를 쓰고 새 RUN을 거절합니다(4-2). 해제 트랜잭션도 PAUSE를 다시 씁니다. ② fleet의 막음은 해제 뒤 주문판이 **PAUSE → RUN으로 바뀔 때만** 풀립니다(F-42). central이 1초마다 다시 내는 같은 RUN으로는 풀리지 않습니다. 정지 중 fleet이 다시 켜지면 LATCHED `true`를 다시 받아 막힙니다. 해제 뒤 [작업 시작] 전에 fleet이 다시 켜지면 막지 않지만, 주문판이 PAUSE이고 보류는 떨어진 보류라 움직이지 않습니다(7장 규칙 1, 이 안전은 8-1의 종료 판정이 RUN 되돌림을 막는다는 전제 위에 있음). ③ 로봇은 해제 뒤 멈추기 전 일을 스스로 잇지 않습니다(규칙 6). 그래서 관리자가 [작업 시작]을 누르기 전에는 아무것도 움직이지 않습니다(P-11).

**하나씩 꺼졌을 때(1차 C1).** 정지 길은 화면 → estop 노드 → 로봇 · fleet · 브리지이므로, 다른 프로세스가 꺼져도 정지는 이렇게 됩니다. 12-17 예행에서 손 시험으로 확인합니다(9장).

| 꺼진 것 | [비상정지] | 그 동안 못 하는 것 |
|---|---|---|
| 브리지 | 열려 있던 화면은 estop 노드를 직접 부르므로 됨([비상정지]는 WS 끊김 · 계정 유무와 상관없이 켜 둠). 새로 연 화면은 주소를 스냅샷으로만 받으므로 못 씀(한계 14) | 정지 기록, [작업 시작] 거절, 해제 · 락 명령, 판의 표시 |
| central | 됨. 정지 길에 central이 없음 | PAUSE 전달(브리지가 돌아온 central에 다시 보냄) |
| fleet | 됨. 로봇은 `/safety/estop`을 직접 받아 스스로 멈춤 | 판의 로봇 줄 · 락 표시(한계 4) |
| estop 노드 | 안 됨(한계 2) | 이미 정지한 로봇은 마지막 값을 지키고, 새로 켜진 로봇은 값을 몰라 정지 |

## 3. contract 1.10 (ES-01)

원본은 PR #73(`feat/e-stop-contract`, `66b4002`)의 `interfaces/fleet_interfaces/contract.yaml`과 msg · srv · action 파일입니다. 아래 표는 그 PR 상태를 옮긴 것이고, 어긋나면 PR이 맞습니다. v0.1과 달라진 곳은 셋입니다: 해제 서비스 타입(`RobotCommand` → `EStopRelease`), `/safety/estop`의 `not_in_fake`, `StandBox`의 `REASON_ESTOP`(R2-01 · R2-02).

| 무엇 | 1.10 내용 |
|---|---|
| 새 메시지 `msg/EStop.msg` | `string SOURCE_ADMIN="ADMIN"` · `SOURCE_TABLET="TABLET"` · `SOURCE_BOOT="BOOT"`(저장한 값을 읽지 못해(없음 · 깨짐) 정지로 시작함), `bool active`, `string source`, `builtin_interfaces/Time stamp`(값이 마지막으로 바뀐 시각. 다시 켜져 다시 낼 때도 저장한 같은 값. 해제 요청이 이 값으로 정지를 가리킴) |
| `EStop.stamp` 단조 증가 | 값이 바뀔 때마다 앞 값보다 큼(시계가 같거나 뒤로 가면 앞 값 + 1 ns). 그래서 정지마다 `stamp`가 다름. 저장한 값을 읽지 못한 `BOOT` 시작은 앞 값을 모르므로 지금 시각(R2-13, 결정 4). 규칙은 contract 주석에 있고, estop 노드의 + 1 ns 코드와 `test_stamp_unique_on_clock_back`은 `feat/e-stop-node` |
| 새 토픽 | `{key: estop, name: "/safety/estop", type: fleet_interfaces/msg/EStop, qos: LATCHED, not_in_fake: true}`. 가짜 묶음에는 estop 노드가 없어 `not_in_fake`이고, 대역(`estop_stub`)은 ES-10 실행 · F-42 (다)에서 띄움 |
| 새 서비스 (서버 estop 노드) | `{key: estop_release, name: "/safety/release", type: fleet_interfaces/srv/EStopRelease, not_in_fake: true}`, `{key: estop_set_lock, name: "/safety/set_lock", type: fleet_interfaces/srv/SetLock, not_in_fake: true}`. contract 구역 주석 "안전 (브리지 → estop 노드 → 로봇, 서버는 estop 노드)"(IR-02) |
| 새 서비스 타입 `srv/EStopRelease.srv` | 요청 `request_id` · `stamp`(풀려는 정지의 `EStop.stamp`, 브리지가 받은 `/safety/estop` 값), 답은 관리 명령 공통 네 칸(`accepted` · `reason` · `request_id` · `detail`). estop 노드는 지금 값이 `active=true`이고 `stamp`가 같을 때만 풂(`active=false`를 저장한 뒤 냄). 이미 풀렸거나 그 뒤 새 정지가 있으면 `INVALID_REQUEST`(새 사유 코드 없음). 같은 `request_id`는 처음 답(IR-20 · IR-21). 앞 정지의 해제 요청이 다시 와도 새 정지는 풀리지 않음 |
| `SetLock.srv` 주석 | 비상정지 중에는 브리지 → estop 노드(`/safety/set_lock`) → 로봇(`/{robot}/set_lock`), fleet을 거치지 않음. estop 노드는 정지 중이 아니면 `INVALID_REQUEST`, 로봇 답을 그대로 돌려줌(무응답은 `ROBOT_TIMEOUT`). 로봇은 정지 중에도 받되 움직임이 따르면 `ESTOP`으로 거절 |
| 상태 값 | `RobotState.msg` · `ArmState.msg`에 `string STATE_ESTOP="ESTOP"`. 주석: 값 모름도 정지, 팔은 서보 · 그리퍼 힘을 유지(풀면 팔과 쥔 상품이 떨어짐), 해제 뒤 스스로 움직이지 않음. `EStop.msg` 주석: 같은 값을 다시 받으면 아무것도 바꾸지 않음 |
| 사유 코드 표 | `request_rejected`와 `hold`에 `ESTOP`. 결과 사유 상수 `REASON_ESTOP="ESTOP"`을 `MoveTo` · `Retreat` · `FillBasket` · `SwapBasket` · `StandBox`에 더함 |
| 거절 순서 | 대상 확인(`UNKNOWN_TARGET`) → `ESTOP` → `MODE_MISMATCH` · `NOT_TEST_MODE`. 강제 입력(`ForceInput`)은 `CLEAR`까지 `ESTOP`. contract `request_rejected` 주석 · `ForceInput.srv` 응답 주석과 IR-72에 있음. fleet 쪽 구현은 `feat/e-stop-core-fleet`, 안전 토픽 · 서비스가 실제로 열렸는지는 ES-10에서 따로 확인(`not_in_fake`라 fake 모드 검사가 건너뜀) |
| `Dock` | 결과에 사유 칸을 더하지 않음(12-15 정함). 로봇은 `success=false`만 내고, fleet은 막음 중 온 Dock 실패를 세지 않는 것으로 가름 |
| 주석 | `FillBasket.action`의 `PICK_FAILED`를 "세 번 집지 못해 건너뛴 품목이 있으면 목표 끝에 실패로 보냄, 팔은 멈추지 않고 남은 품목을 담음"(Phody, 12-10 회신, codex M1)으로, 명세 4.6절의 같은 줄도 함께. `arm/phody/INTERFACES.md`는 신초희 님께 알리기만 함 |
| 판 번호 | `version: "1.10"`을 **따옴표로** 씀(따옴표가 없으면 YAML이 수 1.1로 읽어 1.1판과 같아짐). `pc/fleet_core/test/test_contract.py`의 판 시험을 `"1.10"`으로, 사유 수 단언을 새 수(`len(codes) == 55`)로 고침. 새 msg · srv는 `CMakeLists.txt`에 등록. PR 단계는 빌드와 정적 contract 검사만, 그래프 검사(`check_interfaces.py`)는 실제 노드가 붙는 ES-10에서 |
| 넣지 않음 | `SetLock`에 정지 `stamp` 칸(R2-12, 5:0). 1.11 후보로만 적음. 1차 토의 5장에서 넣지 않기로 한 것: `RobotStatus.charging`, `Dock` 사유 칸, 생존 신호 · 끊김 코드(P-07) · P-09 · P-14 코드, 비상정지 알림 · 사건 코드와 `fault_reason` `ESTOP`, `NOT_ESTOP`(웹 HTTP 코드라 명세 3.1에만), 작업 모드 순번 · `board_seq`, `ReportTrip` `uncertain` · `RobotStatus.holding`, 팔 서보 풀기 칸, `/fleet/resume_move`. 조건부였던 `robot_state`의 `ESTOP` detail은 PR #73에 들어가지 않음 |

**같은 PR에서 고친 문서(IR-01 · 공통 규칙).** 명세 v0.22(`b5281f4`): 머리 기준 판, 2.1 `HELD` 사유, 2.2 요청 거절 · 보류 · 결과 사유 줄, 3.6절 "안전 신호"(세 이름), 4장 `EStop` 정의와 `STATE_ESTOP` · 결과 사유, 4.6 `PICK_FAILED` 줄, 8장 이력. 통신 규칙 v1.16: IR-72와 이력. contract 변경 이력 1.10 줄. 12-16 보탬(`66b4002`, 판 번호 1.10 그대로): `EStop.stamp` 주석, 거절 순서를 contract · 명세 · IR-72 · 개발 요청 6개에. 웹 HTTP · WS(명세 3.1)는 ROS 인터페이스가 아니므로 `feat/e-stop-bridge-web`에서 고칩니다(IR-91).

**PR.** #73 `feat/e-stop-contract`(팀 `dev` 기준): `bfe781a` contract 1.10 · `b5281f4` 명세 v0.22 · `f6e699a` 개발 요청 3판과 1차 토의 · `66b4002` 12-16 보탬. 12-16 기준 리뷰 · 승인이 없어 보탠 줄을 모아 박정욱 님께 다시 검토를 요청합니다. 시험 모드 PR은 1.10을 쓰지 않아 병합 순서와 무관합니다. 시험 5 전에는 #73 병합과 모든 시험 PC의 1.10 다시 빌드가 있어야 합니다(9장). 7회차에 다른 contract 변경이 생기면 이 판에 모읍니다.

## 4. 브리지 · DB (ES-04)

### 4-1. 정지 기록: PAUSE를 쓰는 길 하나

브리지 노드는 `/safety/estop`을 구독해 메모리에 `estop`(`None` = 모름, `True`, `False`)과 `source` · `stamp`를 둡니다. 메모리 값을 먼저 바꾸고 DB를 씁니다(부록 A 1번). DB 쓰기는 1초 확인(지금 `RunModeSender._tick`, `ros/run_mode_sender.py:62-76`)에 붙여 **값이 `True`인 동안 매번** 봅니다.

- `run_state FOR UPDATE`를 잡은 **뒤 메모리 값을 다시 읽고**(`record_estop`에 읽는 함수를 넘김), 그때도 정지일 때만 씁니다. 잠금을 기다리는 사이 해제와 [작업 시작]의 RUN이 커밋되었으면 PAUSE로 되돌리지 않고, 그사이 새 정지가 왔으면 새 `stamp`로 씁니다. 해제 접수(4-3) · 마감 종료와 같은 "잠금 뒤 읽기" 순서입니다(시험 `test_release_while_waiting_for_lock_writes_no_pause` · `test_newer_stop_while_waiting_for_lock_uses_new_stamp`, 12-17 검토 의견 1).
- `run_mode`가 PAUSE가 아니면 기존 `write_run_mode(conn, "PAUSE", None, "estop")`(`core/run_mode.py:42-61`)로 씁니다. 이 함수가 바뀔 때만 `SERVICE_PAUSE` 줄(`payload.via = "estop"`)을 남깁니다. 따로 쓰는 길을 만들지 않습니다.
- 같은 트랜잭션에서 `payload.stamp`가 지금 `stamp`인 `ESTOP` 줄이 없으면 하나 씁니다(`result LOCAL`, `payload {source, stamp}`). 브리지나 estop 노드가 다시 켜져도 파일의 같은 `stamp`가 다시 오므로 줄이 겹치지 않습니다. `stamp`는 정지마다 다르므로(3장) **정지 전이당 `ESTOP` 줄이 하나**입니다. 누를 때마다가 아닙니다(시험 `test_estop_audit_row_per_transition`).
- 그다음 `RunModeSender`를 깨워 central에 PAUSE를 보냅니다(지금 길 그대로).
- 값을 **모를 때**는 쓰지 않습니다. 로봇과 fleet은 모름을 정지로 다루므로(규칙 1, F-42) 브리지가 켜질 때마다 서비스를 세울 까닭이 없습니다. 모름의 효과는 [작업 시작] 거절뿐입니다(4-2).
- 값을 매초 보는 까닭: DB가 잠깐 실패해도 다음 초에 다시 쓰고, 마감 종료 같은 다른 트랜잭션이 정지 중 RUN을 커밋해도 1초 안에 PAUSE로 되돌립니다(부록 A의 경합 처리와 같은 효과).

**정지 중 모드 전환과 겹칠 때(G-1).** `_tick`은 틱마다 지금 DB 묶음을 한 번만 읽고(`self._db.current()`, `run_mode_sender.py:68-72`) 그 묶음에 씁니다. 전환 ④는 도착 DB `_pause_and_bump`(`mode_switch.py:417-432`)에서 PAUSE를 커밋한 **뒤** 묶음을 바꿉니다(`:394`). 바꾸기 전에 옛 묶음을 잡은 틱은 바꾼 뒤에도 옛 DB에 쓰고(줄은 DB마다 stamp당 하나), 출발 DB에서 정지 기록이 먼저 PAUSE를 쓰면 전환 ①(`_begin_tx` `:241-262`)의 `via=mode_switch` 줄이 생략됩니다(같은 값이라 줄을 쓰지 않음, `run_mode.py:42-61`). 정지 기록은 새 연결의 자기 트랜잭션으로 커밋해 마감 ACK(`stock_close`)와 잇지 않습니다. 감사 줄의 `via`만 다르고 결과는 같습니다. 도착 DB의 `ESTOP` 줄은 겹치지 않아야 합니다(시험 `test_estop_during_switch_no_dup_rows`). 줄 번호는 `a7a79b0` 이후 작업 트리 기준입니다.

**계정이 없는 문제(12장 D-02, 정함).** [비상정지]는 브리지를 거치지 않으므로(U7-04) 누가 눌렀는지 브리지는 모릅니다. 그런데 `admin_action.account_id`는 NOT NULL입니다(`design/db/order_db.sql:113`, `order_db.dbml:143`). 한편 `run_state`의 약속은 "바꿀 때마다 `SERVICE_PAUSE` · `SERVICE_RESUME` 한 줄"이고(`order_db.dbml:224`), 마감의 `release_acked_at` 판정도 이 줄의 번호에 기댑니다(마감 설계 3장). 부록 A 1번은 "줄을 쓰지 않음"으로 피했지만 그러면 이 약속이 깨집니다. 그래서 ES-04 마이그레이션에서 `account_id`의 NOT NULL을 풀고, 계정 없는 줄은 `request_id` 없음 · `LOCAL` · (`ESTOP`이거나 `via`가 `estop`인 `SERVICE_PAUSE`)에만 허용하는 좁힌 CHECK를 둡니다(식은 4-5, R2-03). `SERVICE_PAUSE` 전체를 열지 않고, `via`가 빠진 줄도 거절합니다. 이 줄들은 `request_id`가 없어 같은 키 재전송 판정에 걸리지 않습니다.

### 4-2. [작업 시작] 거절

`POST /api/admin/run_mode`(`web/app.py:570-599`) → `set_run_mode` → `_set`(`core/run_mode.py:83-113`)에 브리지 메모리 값을 넘깁니다. 순서는 `run_state FOR UPDATE` → 같은 키 재전송(처음 답) → **`mode == "RUN"`이고 값이 `True` 또는 `None`이면 409 `ESTOP`**(`detail.estop`: `ACTIVE` · `UNKNOWN`) → 마감 중 409 `CLOSING`(`:90-91`) → 쓰기. 안전 사유를 마감보다 먼저 보는 것은 contract의 `ESTOP` 먼저와 같은 뜻입니다. PAUSE 요청은 정지 중에도 기존 규칙대로 받습니다. 기존 마감 · 모드 전환 중 차단 조건은 그대로 두고 그 앞에 `ESTOP` 검사만 더합니다(codex M2. `app.py:570` · `run_mode.py:83-113`은 `a7a79b0`에서도 같은 줄). 화면은 같은 조건에서 [작업 시작]을 끕니다. 주문 접수의 503 `SERVICE_PAUSED`는 PAUSE로 이미 걸립니다.

### 4-3. 해제 · 락 명령: 관리 명령 outbox 재사용

새 길을 만들지 않고 관리 명령 표 `COMMANDS`(`core/admin_commands.py:40-51`)와 `CommandSender`(`ros/command_sender.py`)를 씁니다.

| HTTP 명령 | contract 키 | `admin_action.action` | 대상 · 본문 | 브리지 거절(기존 거절에 더함) |
|---|---|---|---|---|
| `estop_release` | `estop_release` | `ESTOP_RELEASE` | 대상 없음, `{account_id}`. 브리지가 접수 때 메모리의 정지 `stamp`를 `payload.stamp`에 고정 | 409 `ESTOP`(`detail.estop=UNKNOWN`, 브리지 값이 모름), 409 `NOT_ESTOP`(브리지 값이 `False`), 409 `LOCK_RELEASED`(결정 1 묶음을 넣을 때만, 판정은 아래) |
| `estop_lock_release` · `estop_lock_engage` | `estop_set_lock` | `LOCK_RELEASE` · `LOCK_ENGAGE` | `robot_id`, `confirm`(→ `confirm_drop`) | 409 `NOT_ESTOP`(브리지 값이 `False`). 대상은 Pode 셋만(이번 회차). **결정 1 묶음을 넣을 때만 있음** |

- `CommandSpec`에 두 칸을 더합니다: 대상 칸이 없을 수 있음(`target_field=None`), 그리고 **답이 곧 최종 결과**(`final_on_reply`). estop 노드는 답을 돌려주고 `ReportCommand`를 보내지 않으므로, 답을 받으면 `result`와 함께 `final_result`도 적습니다(`ACCEPTED` · `REJECTED`, 로봇이 답하지 않아 estop 노드가 `ROBOT_TIMEOUT`이면 `UNCONFIRMED`). 다섯 번 보내도 답이 없으면 지금처럼 `UNCONFIRMED`와 `COMMAND_UNCONFIRMED` 알림입니다.
- 해제 트랜잭션은 `run_state FOR UPDATE` → 같은 키 → 거절 검사 → 그 정지의 PAUSE · `ESTOP` 줄을 (아직 없으면) 씀(4-1과 같은 길, 첫 틱이 늦어도 기록이 빠지지 않게) → `ESTOP_RELEASE` 줄 → 커밋 → `CommandSender` 깨움. DB가 먼저이고 estop 노드 호출은 커밋 뒤입니다(부록 A 2번).
- **해제는 접수 때 고정한 `stamp`에 묶습니다(R2-01).** `CommandSender`는 처음 보낼 때와 다시 보낼 때 모두 `payload.stamp`만 씁니다. 그사이 브리지 메모리 값이 바뀌어도 따라가지 않습니다(시험 `test_release_resend_uses_stored_stamp`). 그래서 앞 정지의 해제 재전송이 새 정지를 풀지 못합니다(`test_release_bound_to_stamp`).
- 답이 `INVALID_REQUEST`이고 브리지 값이 이미 `False`이거나 다른 `stamp`이면 최종 결과는 `REJECTED`입니다. 화면은 이 결과를 "해제 실패"로 보이지 않고 지금 값(해제됨 / 정지 중)으로 보입니다(6장).
- estop 노드는 같은 `request_id`가 다시 오면 처음 답을 돌려줍니다(IR-20 · IR-21). 해제는 지금 값이 정지이고 `stamp`가 같을 때만 받고, 이미 풀렸거나 새 정지면 `INVALID_REQUEST`입니다(3장). v0.1의 "이미 풀렸으면 받음"은 지웠습니다. 처음 답을 파일에 남기지 않으므로, 해제 답이 사라진 뒤 estop 노드가 다시 켜지면 같은 키가 `INVALID_REQUEST`로 거절될 수 있습니다(한계 12). `test_release_replay_after_restart`가 실패할 때만 마지막 키 한 건을 저장합니다. 정지 중이 아닐 때의 `set_lock`은 `accepted=false`, `reason=INVALID_REQUEST`, `detail="not in estop"`(D-05). 모르는 로봇은 `UNKNOWN_TARGET`.
- **`LOCK_RELEASED`(결정 1 · 2, 묶음을 넣을 때만).** 이번 정지 중 estop 노드 기록에 [락 해제]가 있었거나 [락 잠금] 확인을 받지 못한 Pode가 있으면, 또는 브리지가 본 `/fleet/robots`에서 로봇이 보고한 `lock=false`인 Pode가 있으면 해제를 409 `LOCK_RELEASED`로 거절합니다(A′). 로봇은 `lock`을 상태에 실어 보내고(Pode `RobotState.lock`, `pode_fsm/node.py:712`, Phody `ArmState.lock` `fleet_link.py:460`), `adapters.py:104 · :117`은 상태가 있으면 그 값을 그대로 주므로, 정지 전에 개발 도구로 푼 Pode와 fleet 재시작 뒤의 Pode도 잡힙니다. `adapters.py`는 고치지 않습니다. 통신이 끊긴 Pode는 상태가 없어 `lock=True`로 채워지므로(`adapters.py:96-105`) 잡히지 않습니다(한계 11). 묶음을 넣지 않으면 `LOCK_RELEASED` 거절과 판정 코드가 없고, 락 판정은 모두 한계 11의 사람 확인입니다.
- **estop 노드 기록(1차 쟁점 B, 묶음을 넣을 때만).** estop 노드는 [락 해제] 요청을 로봇에 보내는 순간 그 Pode를 "풀림"에 넣고, [락 잠금]이 `accepted`로 돌아올 때만 뺍니다. 답이 없거나 처리 중이면 풀림으로 셉니다. "풀림"이 남아 있으면 estop 노드가 해제를 기존 사유 `LOCK_RELEASED`로 거절하고, 브리지는 그 답을 최종 `REJECTED`로 적습니다. 이것은 접수 뒤에 걸리는 뒷받침이고, 결정 2의 접수 때 409는 위 줄대로입니다. 브리지가 접수 때 estop 노드 기록을 어떻게 읽을지(estop 노드에 묻기, 또는 브리지의 이번 정지 `LOCK_*` 줄로 보기)는 결정 1 묶음을 넣기로 할 때 정합니다. estop 노드는 락 명령과 해제를 하나씩 차례로 처리하고, 락 처리 중에 온 해제는 거절합니다. 브리지가 접수 때 내는 409 `LOCK_RELEASED`는 로봇 보고 `lock=false` 쪽입니다. "풀림"에 든 Pode가 꺼지면 다시 켠 뒤 [락 잠금]을 누르거나 [치움]으로 뺍니다. 정지 중 [치움]이 `NOT_STOPPED`로 거절되지 않는지는 `feat/e-stop-core-fleet` 시험으로 확인합니다(가설).
- 권한은 기존 `ADMIN_ROLES`(ADMIN · DEV)입니다. P-05의 "로그인한 관리자"는 지금 화면의 계정 확인(`current_account`) 그대로입니다. 관리 명령의 관리자 확인은 본문 `account_id`의 역할만 봅니다(한계 16, codex I1).

### 4-4. 잠금 순서

| 트랜잭션 | 잡는 순서 | 7001 |
|---|---|---|
| 정지 기록(4-1) | `run_state` | 잡지 않음 |
| 작업 모드 API | `run_state` → 같은 키 → 비상정지 · 마감 검사 | 잡지 않음 |
| 해제 · 락 명령 | `run_state`(해제만) → 같은 키 → `admin_action` 쓰기 | 잡지 않음 |
| 마감 시작 · 확정 · 취소 | 7001 배타 → `stock_close` → `run_state` | 잡음 |

비상정지 쪽은 `run_state` 하나만 잡으므로 마감과 교착하지 않습니다. 마감 종료가 `run_state`를 쥔 동안 온 정지 기록은 기다렸다가 종료 커밋 뒤에 PAUSE를 씁니다. 마감 검사는 잠금을 얻은 뒤 별도 SELECT로 읽는다는 마감 설계 3장의 세 조건을 그대로 따릅니다.

### 4-5. 마이그레이션과 새 DB 스키마

- **파일** `design/db/migrate/2026-12-16-es04-estop.sql`(`feat/e-stop-bridge-web`). 차례는 `2026-12-16-c13-close.sql` → es04 → C-14이고, PC마다 정상 · `_test` DB 둘에 돌립니다. es04는 함수를 다시 만들지 않습니다(다시 만들면 C-14의 DEFINER가 풀림, codex I4). 두 번 돌려도 되게 씁니다(`DROP CONSTRAINT IF EXISTS` 뒤 다시 만들기). 배포 순서는 DB → 브리지 → fleet입니다. fleet이 먼저 `HELD(ESTOP)`을 보내면 CHECK에 걸려 `DB_ERROR`로 다시 보내기만 합니다.
- **내용** ① `ck_status_history_reason`에 `ESTOP`(15개). ② D-02: `admin_action.account_id` NOT NULL 풀기와 좁힌 CHECK(R2-03). 꼴은 `CHECK (account_id IS NOT NULL OR (request_id IS NULL AND result='LOCAL' AND ((action='ESTOP' AND payload ? 'stamp') OR (action='SERVICE_PAUSE' AND payload->>'via'='estop'))) IS TRUE)`입니다(2차 토의 ① 식). `IS TRUE`로 `payload`에 `via`가 없어 NULL이 되는 줄도 거절합니다. ③ `admin_action.action` CHECK는 고치지 않습니다. `ESTOP` · `ESTOP_RELEASE` · `LOCK_RELEASE` · `LOCK_ENGAGE`는 이미 있습니다(`2026-12-16-c13-close.sql:15-25`). C-14 · TM-06 마이그레이션이 이 CHECK를 다시 만들면 c13의 `CLOSE_COUNTING` · `ALERT_RESOLVE`와 위 넷을 모두 담아야 합니다.
- **새 DB용** `order_db_extra.sql:38-42` CHECK, `order_db.dbml`(`status_history.reason` 주석, `admin_action.account_id`) → `tools/gen_sql.sh`로 `order_db.sql`. 정상 DB와 시험 DB(`_test`) 모두에 적용합니다(TM-07 `setup_db`는 새 스키마로 만듦). `design/db/README.md`의 마이그레이션 차례에 한 줄을 더합니다.
- **브리지 상수** `TRIP_REASONS`(`core/transitions.py:13-17`)에 `ESTOP`, 주석 "같은 14개"를 15개로. 전이 표는 고치지 않습니다(`X → HELD`, `HELD → HELD` 사유 바꿈, `HELD →` 정리 결과는 이미 허용).
- **C-14 허용 시험** 브리지 계정의 `run_state` 갱신(비상정지 PAUSE 포함)과 계정 없는 `admin_action` 줄 쓰기를 넣습니다(로드맵 1-4).

## 5. 주문 정리 (ES-04 주문 코어 · ES-05)

### 5-1. `HELD(ESTOP)` 만들기: 떨어진 보류 하나로

주문 코어에는 이미 "로봇에서 떨어진 보류"(`_DetachedHold`, `orders/recovery.py:33-42`)가 있고, 치움(`on_robot_removed`, `orchestrator.py:893-943`) · 격리(`_judge_isolated`, `:612-658`) · 재시작 복구가 이 길로 보류를 만듭니다. 비상정지도 이 길을 쓰고, 되살린 보류의 규칙을 그대로 씁니다(12장 D-03, codex I3). 브리지가 `LATE_REPORT`로 거절한 건은 Q-29대로 다룹니다(5-2 마지막 줄).

1. fleet 노드가 `active=true`를 받으면 매니저 입력 `set_estop(on)`이 기록 · 재생되고(`_input`), 주문 코어에는 배정 닫힘 게이트 `GATE_ESTOP`(`common/commands.py:240-243` 옆, `on_dispatch_gate`, `orchestrator.py:223-229`)와 입력 `on_estop()`이 갑니다. 게이트는 새 묶기 · 작업대 호출을 닫습니다. `_recovering()`에는 넣지 않아 관리자 버튼이 `NOT_READY`가 되지 않습니다. 값을 아직 모르는 동안은 새 goal만 내지 않고 첫 `false`에서 풉니다(7장 규칙 1 · 2, 1차 쟁점 D. v0.1의 "값 모름 포함"을 바꿈).
2. `on_estop()`은 Pode 기록에 묶인 주문(`rec.order`)마다, 격리 뒤 판단과 같은 기다림(팔 답 · 잃은 결과)을 거친 뒤 판단합니다. 팔이 `ESTOP`으로 끝낸 담기 · 교환 결과의 확인된 수(`placed` · `uncertain`, 교환 단계)를 먼저 넣기 위해서입니다. 팔 결과를 끝내 받지 못한 건은 "거짓 출고 없음"만 지킵니다(시험 `test_on_estop_arm_result_lost`).
3. 판단은 담은 수와 상관없이 같습니다: 진행 수를 담은 수로 옮기고 `_DetachedHold(robot, "ESTOP", …)`에 둔 뒤 `HELD`(사유 `ESTOP`)를 한 번 보고합니다. 로봇에 묶인 보류(`_holds`, `ARM_FAULT`)도 같은 길로 사유만 `ESTOP`으로 바꿉니다(격리 설계 5-2 7번과 같은 꼴, `held_from`은 HELD → HELD 줄을 건너뛰므로 보류 전 상태가 남음). Pode 기록은 `_judge_isolated`의 꼬리처럼 비우고 `basket = NONE`(바구니 상태 모름)으로 둡니다. 격리 표시는 남기지 않습니다.
4. 건드리지 않는 것: 이미 격리된 Pode(격리 판단이 먼저, `ROBOT_FAULT`), 이미 떨어진 보류, 로봇 없는 재배정 대기(`_parked`), 접수됨, 수동 출고 승인 대기(`_manual`).
5. 이 판단 뒤에는 Pode에 묶인 주문이 없으므로, 정지 중 관리자 버튼이 로봇 명령(`_finish_fill` · `ArmResetCmd` 등)을 낼 길이 없습니다. 떨어진 보류의 버튼은 보고만 냅니다(`_detached_command`, `recovery.py:159-187`).

정지 직전 상태는 DB `status_history`의 `held_from`(C-01 ④), 담은 수는 `trip_item.qty_placed`, 로봇은 보고의 `robot_id`와 `_DetachedHold.robot`에 남습니다. 로드맵 ES-04의 "정지 직전 상태 · 담은 수 · 주문이 묶인 로봇 보존"은 이 셋으로 채웁니다.

### 5-2. 정리 기준

브리지 `hold_buttons`(`core/hold_buttons.py:33-43`)와 화면 `holdButtons`(`static/admin/state.js:194`)가 같은 표를 쓰고, 사례 파일 `web/static/test/hold_buttons_cases.json`이 둘을 함께 시험합니다. 바꾸는 것은 `ROBOT_FAULT`를 보는 두 분기에 `ESTOP`을 더하는 것입니다(codex I2). 단 담은 수 0의 [강제 출고 처리] 분기는 `ESTOP`을 빼고 `ROBOT_FAULT`만 둡니다(Q6 결정 12-17): 떨어진 보류 조건 `v.revived or v.hold_reason in ("ROBOT_FAULT", "ESTOP")`(`hold_buttons.py:35`, `state.js:195`)과 담은 수 0에 [강제 출고 처리]를 함께 보이는 분기(`hold_buttons.py:40`, `state.js:200`). `hold_buttons_cases.json`에 `ESTOP` 줄을 더합니다.

**`ESTOP` 보류는 확정 `placed`만 셉니다(1차 U-03 · 2차 쟁점 A, 5:0).** 주문 코어의 떨어진 보류 수 세기(`recovery.py:170`의 `_count(h.placed, h.uncertain)`)를 `ESTOP` 보류에서만 `placed`로 바꿉니다. 비상정지 때 팔은 쥔 채 멈추므로 쥔 상품은 바구니 밖이기 때문입니다. `ROBOT_FAULT` 보류는 바꾸지 않습니다. 수량 · 교환 단계가 미확정인 건을 보류로 남기는 안(R2-07)은 받지 않았습니다. 남은 보류는 `v_close_blocking`(`order_db_extra.sql:158-161`)으로 마감 · 전환을 막고 [중단]도 받지 않아 시험이 스스로 막히기 때문입니다. 대신 담은 수 0개 줄의 확인 창에 "되돌리기 전에 바구니가 비었는지 현장에서 확인하세요."를 두고(2차 토의 ②는 모든 비상정지 보류 확인 창에 같은 문구를 권함), 수량 미확정 건은 현장에서 확인합니다(한계 10). 시험 5는 수량이 확인된 건만 판정에 씁니다(9장).

| 정지 직전 상태(`held_from`) | 담은 수(`qty_placed` 합) | 보이는 버튼 | 결과 |
|---|---|---|---|
| 운반 중 | 1 이상 | [강제 출고 처리](`force_ship`) | `SHIPPED` 또는 `PARTIAL`, 재고 차감 한 번 |
| 운반 중 | 0 | [접수됨으로 되돌림](`requeue_trip`) | `RECEIVED`, PAUSE 동안 새 배정 없음 |
| 배정됨 · 담는 중 · 담기 일시 중지 | 0 | `ESTOP` 보류는 [접수됨으로 되돌림]만(`ROBOT_FAULT` 보류는 [강제 출고 처리]도 보임) | `ESTOP` 보류는 확정 `placed`만 셈(쥔 상품 `uncertain`은 세지 않음). fleet이 확정 `placed`만 세어 `ORDER_STATE`로 거절하므로 화면에서 숨김(Q6 결정 12-17). 확인 창 문구는 위 |
| 담는 중 · 담기 일시 중지 | 1 이상 | [강제 출고 처리] · [일부 출고 강제 처리](`force_partial`) | `PARTIAL`(또는 다 담았으면 `SHIPPED`), 담은 수만 재고에 반영 |
| 답을 기다리는 버튼 보고가 있음, 또는 브리지가 `LATE_REPORT`로 거절 | — | 보류 유지, 막는 까닭 표시 | Q-29 결정(결론 4)대로 알림을 보고 사람이 정리 |

**[중단]은 출구가 아닙니다(R2-05).** `abort_trip`은 분리된 `HELD(ESTOP)`을 받지 않습니다. 떨어진 보류로 가는 길은 `force_partial` · `requeue_trip`뿐이고(`orchestrator.py:725`), 나머지는 `FORCE_NOT_HELD`(`:731`)입니다. 코드는 바꾸지 않고 위 정리 버튼이 출구입니다. 시험 → 정상 전환의 [중단]이 이 건을 거절할 때 까닭을 화면 말로 보이는 일은 화면 PR `feat/e-stop-bridge-web` 몫입니다(시험 모드 PR에 없었음, 시험 `test_abort_trip_on_estop_hold_is_explained`). `abort_trip` 확장은 8회차입니다.

로드맵 1-2 표와 다른 곳은 셋입니다. ① "운반 중 · 출고 대기, Pode에 묶임 → [수동 출고 완료]" 줄은 쓰지 않습니다. 정지 때 모든 주문이 Pode에서 떨어지므로 그 건은 [강제 출고 처리]로 같은 DB 결과(출고, 차감 한 번)를 얻고, Pode는 [다시 투입]으로 돌립니다. [수동 출고 완료](`on_manual_ship`, `orchestrator.py:992-1030`)는 묶인 주문이 있어야 하므로 정지 뒤에는 대상이 없습니다. ② 담는 중 줄에 [강제 출고 처리]가 함께 보입니다(치움 · 격리 보류와 같은 줄). ③ 로드맵 1-2 마지막 줄("수량 · 교환 단계 미확정이면 보류 유지")은 따르지 않고 위 "확정 `placed`만"으로 바꿉니다. 로드맵 줄은 수정 단계에서 이에 맞춥니다(1차 U-03). ① · ②는 D-03에서 확인받습니다.

### 5-3. 정지 중 · 해제 뒤 화면과 서버가 막는 것

| 조작 | 비상정지 중 | 해제 뒤(PAUSE) |
|---|---|---|
| [작업 시작] | 꺼짐, 서버 409 `ESTOP` | 켜짐. 앞서 받은 409 `ESTOP` 글(비상정지 중 · 모름)은 해제 값을 받으면 지움, 다른 오류 글은 그대로(12-17 검토 의견 2) |
| 보류 정리 버튼(5-2) | 켜짐(보고만, 로봇은 움직이지 않음) | 켜짐 |
| [담기 재개] · [보충 불가] | 재배정 대기 건만 대상(로봇 명령 없음). 작업대 대기 건은 이미 `HELD(ESTOP)` | 켜짐 |
| [복구] · [장애 처리 완료] | 화면에서 끔. 로봇도 `ESTOP`으로 거절(규칙 3, Phody H-15) | 켜짐(H-15 정리 순서) |
| [락 해제] · [락 잠금] (결정 1 묶음을 넣을 때만) | 비상조치 판에서만, Pode만 | 없음(서버 409 `NOT_ESTOP`, estop 노드도 거절) |
| [다시 투입] | 비상조치 판에 두지 않음. `HELD(ESTOP)`이 남은 Pode는 서버가 거절(R2-09) | 바구니 확인 대기 Pode에 켜짐. `HELD(ESTOP)`이 남은 Pode는 서버가 거절(R2-09) |
| 마감 · 재고 반출 · 모드 전환 · 시험 화면 | 막지 않음. 마감 종료는 8-1, 전환은 8-2, 강제 입력은 fleet과 로봇이 `ESTOP`으로 거절(대상 → `ESTOP` → `NOT_TEST_MODE`, 3장) | 그대로 |

**[다시 투입] 서버 거절(R2-09, 결정 5).** fleet의 [다시 투입] 검사 `has_revived_hold`는 되살린 보류만 셉니다(`recovery.py:142-144`). 이를 넓혀 새 `HELD(ESTOP)`(떨어진 보류)이 남은 Pode도 거절하게 하는 한 줄을 `feat/e-stop-core-fleet`에 넣습니다(`recovery.py:142`, 시험 `test_reinstate_refused_with_estop_hold`). 박정욱 님 파일 쪽 검사라 12-2에서 협의합니다.

## 6. 관리자 화면 (ES-05)

- **위쪽 [비상정지].** `static/admin/index.html:23`의 꺼진 버튼을 켭니다. 모든 관리자 화면이 같은 머리를 씁니다. 누르면 확인 없이 2장 1번. 버튼은 WS 끊김 · 계정 유무와 상관없이 켜 둡니다(1차 C1, 이미 받은 주소로 부름). estop 노드가 답하지 않으면 "비상정지 신호를 보내지 못했습니다. 다시 누르고, 그래도 안 되면 Pode는 전원을 끄세요. 팔은 전원을 끄지 말고 작업 구역에서 물러나세요."를 빨간 줄로 띄웁니다(1차 쟁점 G: 팔 전원을 끄면 서보 힘이 빠져 팔과 쥔 상품이 떨어짐, `hardware_bridge.py:102-107`). `estop_url`이 비면 버튼을 켜 두고 누를 때 "비상정지 장치 주소가 설정되지 않았습니다."를 띄웁니다.
- **위쪽 배지.** 마감 보완 PR 1이 `runModeBadge`를 조각 목록(작업 모드 → 마감 → ③ 빈 자리)으로 바꿉니다([마감 보완 설계](2026-12-16-sprint7-closing-followup-design.md) 4-3). 이 설계는 배지 조각을 정하지 않습니다(비상조치 판이 현황 맨 위에 늘 열림). `feat/e-stop-bridge-web`이 "비상정지" 조각을 더하기로 하면 ③ 자리에 넣습니다(12-16 보탬).
- **비상조치 판.** `work_state.estop.active`가 `false`가 아니면 현황 맨 위에 엽니다. 이번 회차 화면은 현황 한 쪽뿐이라 "다른 화면으로 나갈 수 없음"(장면 2)은 두지 않고, 판을 접을 수 없게만 합니다.
  - 머리: "비상정지 중 · 누른 곳: 관리자 화면 · 14:32:05"(`TABLET`은 "태블릿", `BOOT`는 "정지 상태로 시작함"), 값을 모를 때는 "비상정지 상태를 확인하는 중입니다".
  - 로봇 줄(WS `robots`에 `lock` 칸을 더함, contract 변경 없음): 이름 · 상태(`ESTOP`은 "비상정지") · "락 잠김/락 풀림"(연결이 끊긴 로봇 줄에는 락 글을 붙이지 않음. 끊긴 로봇은 `lock=True`로 채워 오므로 확인한 값처럼 보이기 때문, 한계 11 · 12-17 검토 의견 3). 상태 칸이 로봇이 멈췄는지 확인하는 곳입니다(누름의 성공은 "정지 요청을 받음"일 뿐, 2장). Pode 줄에만 [락 해제] · [락 잠금](확인 창, 결정 1 묶음을 넣을 때만). [락 해제] 확인 창에 "출고 팔이 Pode 위에 있으면 Pode를 움직이지 마세요."(1차 쟁점 G). 양팔 줄 안내: "비상정지 중에는 팔 락을 풀 수 없습니다. 해제한 뒤 장애 처리로 정리합니다."(H-14). 출고 팔 줄 안내: "팔은 힘을 유지한 채 멈춰 있음. 바구니만 정리. 팔이 Pode 위에 있으면 Pode를 움직이지 않음"(S-6 정한 글). 이 줄 끝에 "해제 뒤 출고 팔이 고장으로 남으면 락을 풀었다가 다시 잠가야 대기로 돌아옵니다. 비상정지 중에 락을 바꿨어도 해제 뒤 한 번 더 합니다."를 붙입니다(12-16 PR #75 검토). Phony는 요청 문서 2장 4번 규칙대로 비상정지 중의 락 해제 → 잠금으로 `ERROR`를 지우지 않기 때문입니다(`swap_node.py` `_on_set_lock`은 상태가 `ERROR`일 때만 IDLE로 되돌리고, 비상정지 중 상태는 `ESTOP`).
  - 정리할 운반 건: `HELD`이고 `hold_reason`이 `ESTOP`인 건을 주문 진행 칸과 같은 카드 · 버튼(5-2)으로 모아 보임. 담은 수 0개 줄의 확인 창에 "되돌리기 전에 바구니가 비었는지 현장에서 확인하세요."(5-2).
  - [비상정지 해제]: 정지 중일 때 켬. 결정 1 묶음을 넣었으면 락이 풀린 Pode(로봇이 보고한 `lock=false`)가 있을 때 끄고, 버튼 아래 "락을 푼 Pode가 있습니다. 먼저 [락 잠금]을 누르세요."를 둠. 묶음을 넣지 않았으면 락 조건으로 끄지 않음(한계 11). 확인 창: "비상정지를 해제합니다. 해제해도 서비스는 정지 상태로 남고, 위쪽 [작업 시작]을 눌러야 배정이 다시 시작됩니다."
  - 해제 거절 문구는 "해제 실패"로 읽히지 않게 지금 값을 말합니다. 해제 요청이 거절됐는데 이미 해제된 값이면 "비상정지는 이미 해제되어 있습니다.", 그사이 새 비상정지가 있었으면 "새 비상정지가 있었습니다. 지금 상태를 확인하고 다시 해제하세요.", 값을 모를 때(409 `ESTOP` `UNKNOWN`)는 "비상정지 상태를 아직 확인하지 못해 해제할 수 없습니다."(4-3).
- **해제 뒤.** 판을 닫고 알림 줄 대신 위쪽에 "비상정지를 해제했습니다. 서비스는 정지 상태입니다. 정리가 끝나면 [작업 시작]을 누르세요."(장면 6). 남은 `HELD(ESTOP)`은 주문 진행 칸에서 계속 정리합니다.
- **해제 뒤 출고 팔 `ERROR`(12-16 PR #75 검토에서 약속).** Phony는 해제 때 정리할 것이 있으면 `ERROR`(`detail=ARM_FAULT`)로 남습니다. 경우는 비상정지 순간 교환 중, 바구니를 쥠, 비상정지 전부터 `ERROR`, 비상정지 중 노드를 다시 켬입니다(요청 문서 2장 6번, 시험 표 "`ESTOP` 중 노드 다시 켬"). 이 `ERROR`는 락 해제 → 바구니 정리 → 잠금(SH-F10)으로만 풀립니다.
  - **화면:** 출고 팔 로봇 카드가 고장(`ERROR`)이면 이유와 상관없이 안내 줄 "바구니를 정리한 뒤 출고 팔 락을 풀었다가 다시 잠그면 대기로 돌아옵니다."를 둡니다. 비상정지 뒤에만 띄우지 않는 것은 평소 고장의 복귀 절차도 같기 때문입니다.
  - **지금 막힌 곳:** 관리자 화면에는 팔 락 버튼이 없습니다(5차 시험 뒤에 정할 일, H-15 팔 [복구]와 같은 잔여). 그래서 안내 줄은 절차만 알리고, 락은 지금처럼 `/fleet/set_lock` 명령줄로 바꿉니다.
  - **확인 범위:** 5차 시험의 가짜 출고 팔은 락 서버가 없어(F-43) 해제 뒤 `ERROR` 복귀는 확인하지 못합니다. 이번 회차는 안내 글이 나오는 것만 자동 시험으로 봅니다.
- **손으로 옮긴 Pode(F-42 (나) 운영 절차, 결정 1 묶음을 넣을 때만).** 정지 중 [락 해제] → 손으로 옮김 → [락 잠금] → [비상정지 해제] → 위치 다시 넣기(TM-10 도구, 박정욱 님) → 로봇 카드의 [다시 투입](바구니 빔 · 없음). 판에 "락을 푼 Pode는 옮긴 뒤 [락 잠금], 해제 뒤 위치를 다시 넣고 [다시 투입]하세요."를 둡니다. [다시 투입]은 기존 `reinstatable`(`state.js:160`) 그대로입니다. F-18 조건 밖에서 락을 풀고 옮긴 Pode는 운영 절차로 다룹니다(1차 쟁점 C): 위치를 다시 넣기 전에는 [작업 시작]을 누르지 않고, 다시 켠 Pode는 위치를 넣고 [다시 투입], 다시 켜지 않을 Pode는 [치움](한계 15).
- **팔 [복구] 버튼(H-15 숙제).** 지금 팔 줄에는 ERROR일 때 [장애 처리 완료]만 있습니다(`state.js:147-148`). 해제 뒤 정리에 쓰도록 양팔 줄에 [복구](`/fleet/resume_arm`, contract 1.0부터 있음)를 더하는 일은 ES-05 잔여로 미룹니다(1차 2장 9번). 비상조치 판 다듬기와 스토리보드 9번 탭 고침도 미룹니다.
- **글 규칙.** 화면에 "estop 노드", "ESTOP", "HELD", "PAUSE", "fleet" 같은 내부 이름을 쓰지 않습니다. 각각 "비상정지 장치", "비상정지", "주문 처리 보류", "서비스 정지", "관제"로 씁니다. 409 `ESTOP` 문구는 "비상정지 중이라 작업을 시작할 수 없습니다. 먼저 비상정지를 해제하세요."(`UNKNOWN`이면 "비상정지 상태를 아직 확인하지 못해 작업을 시작할 수 없습니다."), 409 `NOT_ESTOP`은 "비상정지 중에만 할 수 있습니다."(해제에서는 위 "이미 해제되어 있습니다." 문구)

**스토리보드 9번 탭과 다른 점.** 화면은 이 문서를 따르고, 탭은 12-18 5차 시험 뒤 주문·운영 관제 담당이 고칩니다.

| 장면 | 스토리보드 | 7회차 동작 |
|---|---|---|
| 2 · 3 | 화면 고정, 응답 없는 로봇 경고(P-14), 팔 [락 해제] | 판만 접히지 않음, 경고 없음, 팔 락 없음(H-14 · S-6 · F-43) |
| 2 ~ 5 | 체크리스트 6항목, 다 채워야 해제 켜짐(P-09) | 체크리스트 없음. 결정 1 묶음을 넣으면 Pode 락 잠김만 해제 조건(D-04), 넣지 않으면 조건 없음(한계 11) |
| 4 | 출고 대기 #1025 [수동 출고 완료] | [강제 출고 처리] 뒤 Pode [다시 투입](5-2 ①) |
| 5 | 해제 때 "Pode 위치를 다시 설정"(P-10) | 자동 위치 설정 없음. 사람이 위치를 다시 넣고 [다시 투입] |
| 6 | 담는 중이던 주문은 해제 때 접수됨으로 되돌림(P-12) | 해제와 상관없이 관리자가 정리 버튼으로(B안) |

## 7. 로봇 쪽 규칙과 담당 (ES-06 ~ ES-10)

규칙 원문은 요청 문서 2-2(v4) 하나이고, 아래는 누가 어디를 고치는지만 적습니다. 원칙은 "비상정지 중 로봇은 스스로 움직이지 않는다"입니다.

| 일감 | 대상 | 지킬 규칙 | 담당 | 끝 모습(12-17 예행 전) |
|---|---|---|---|---|
| ES-06 | `pode_fsm` · 가짜 Pode · Gazebo 도킹 대역 | 1 ~ 7 전부. 물러나기도 `ESTOP`(모드 거절과 다름), `RETREAT_REASONS`에 `ESTOP`, 움직이기 직전 다시 검사, `ESTOP` 중 `set_lock` 받기 | 박정욱 님(RQ-F10) | 가짜 Pode 12-16 저녁, `pode_fsm` · 대역 12-17 오전 |
| ES-08 | 가짜 양팔(`fake_workcell_node.py`) · 가짜 출고 팔(`fake_arm_node.py`) | 1 · 2 · 3 · 5 · 6(락 서버 없음, F-43). 노드 파라미터 `estop_required`(처음 기본 false). 가짜 팔 정지는 `cancel_seconds` 지연을 거치지 않음 | 구현 주문·운영 관제, 리뷰 박정욱 님(`ci-ros`) | `feat/e-stop-core-fleet` 뒤 PR(결정 5). 못 들어오면 시험 5에 "가짜 팔 미검증" |
| ES-09 | fleet 노드 · 매니저 · 교통 층 · 팔 작업 | F-42 (가) (나): 새 goal 막기, Pode goal 거두고 경로 버림, 쥔 팔 goal 버림, `ESTOP` 결과를 재시도 · 격리 · `ARM_FAULT` · 자동 출고로 세지 않음, 막음은 해제 뒤 PAUSE → RUN에서만 풂(모드 전환 리셋으로 풀지 않음, 재시작 · 세부는 아래 막음 · 풂 규칙), 해제 때 F-18 조건만으로 확인 대기. 아래 F-42 문구 두 줄 · R2-09 한 줄 · 거절 순서. F-36 ①은 결정 1 묶음(넣기로 할 때 이 PR에 더함) | 구현 주문·운영 관제, 리뷰 박정욱 님(`ci-ros`) | `feat/e-stop-core-fleet`, 시험 모드 병합 뒤 시작, 예행 1 ~ 4 직후 올림 |
| ES-04(주문 코어) | `orders/orchestrator.py` · `recovery.py` | 5-1 | 주문·운영 관제(자기 파일) | ES-09와 같은 PR(`feat/e-stop-core-fleet`) |
| ES-07 | Phody `FleetLink` · Phony `swap_node.py` | 1 ~ 7, Phody는 정지 중 [장애 처리 완료] 거절 · 락 해제 거절(H-14 · H-15), Phony는 락을 표시로 처리(S-6). 끊김(H-12 · S-4)은 다음 회차 | 신초희 님 · 채정민 님 | 1.10 판으로 무동작 구독 · 거절 확인(Phony 12-17 목표). Phody는 RQ-H8 단위 시험(해제 직후 스스로 움직이지 않음 포함), Phony는 RQ-S5 무동작 확인(codex M3). 실물은 다음 회차 |
| ES-10 | 5차 통합 실행 명령 | 실제 estop 노드를 먼저, 브리지 · central · fleet 하나씩, 로봇은 `estop_required:=true`, 대역 · 가짜 central 없음. 안전 토픽 · 서비스(`/safety/*`, `not_in_fake`)가 열렸는지 따로 확인 | 구현 주문·운영 관제, 확인 박정욱 님 | `feat/e-stop-node`, 12-17 예행 전 |

**`feat/e-stop-core-fleet` 범위(결정 5).** `GATE_ESTOP` · `on_estop`과 아래 한 줄 셋(R2-04 · R2-09 · R2-10)만 담고 예행 1 ~ 4 직후 올립니다. 가짜 팔(ES-08)은 뒤 PR입니다. 락 길 · `LOCK_RELEASED` · F-36 ①은 결정 1의 조건부 묶음입니다. 리뷰 분량을 줄여 시험 5를 살리려는 것입니다.

- **F-42 문구 두 줄(R2-04 · R2-10).** ① 모드 전환 완료 판정에서만 `GATE_ESTOP`을 뺍니다. 판정은 게이트의 모든 까닭을 보므로(fleet `fleet_manager/mode_switch.py:154`) `_switch.check`에 넘기는 인자에서만 빼고, 배정은 `GATE_ESTOP`으로 닫힌 채입니다. 그러지 않으면 전환 완료와 [작업 시작]이 서로 기다립니다. ② 비상정지가 모드 전환과 겹치면 출발 모드 주문판에서 본 PAUSE 관측을 버립니다. `_reset_for_switch`는 `GATE_RECOVERY`만 더하고 `core.reset_orders()`가 보관 판 · 보류를 비우므로(`recovery.py:119-126`), 막음 표시는 남기되 "해제 뒤 PAUSE를 봄"은 도착 모드 판에서 다시 봐야 합니다(`_reset_for_switch`에 한 줄, 단위 시험 필수, `test_estop_gate_survives_switch`). 박정욱 님께 알립니다.
- **R2-09 한 줄.** `HELD(ESTOP)`이 남은 Pode의 [다시 투입] 거절(5-3).
- **거절 순서.** fleet의 업무 목표 · 관리 명령 · 강제 입력 거절을 대상 → `ESTOP` → `MODE_MISMATCH` · `NOT_TEST_MODE` 순서로(3장, R2-02). 움직임을 일으키는 명령은 fleet과 로봇 양쪽에서 `ESTOP`을 먼저 봅니다(codex I1).
- **정지 중 fleet `set_lock`.** 정지 중 fleet의 `/fleet/set_lock`(개발 도구 길)을 어떻게 다룰지는 박정욱 님과 협의합니다(12-2).

**fleet 막음 · 풂 규칙(1차 쟁점 D, 5:0, 2차 U-07 유지, 사용자 확정 12-16: 값을 모를 때는 새 goal만 막고, 하던 운반을 보류로 돌리는 `on_estop`은 `active=true`를 받았을 때만).** F-42 문구를 고치는 것이라 박정욱 님께 알립니다. fleet에 `estop_required`를 따로 둘 필요가 없습니다.

1. fleet은 이 프로세스에서 `active=true`를 받은 뒤에만 배정을 막습니다. 본 적이 없으면 막지 않습니다(가짜 central은 RUN으로 시작 `fake_central_node.py:50`, 영속 주문 DB에 RUN이 남은 채 켜는 경우, 평소 fleet 재시작).
2. 값을 아직 모르는 동안은 새 goal만 내지 않고 첫 `false`에서 풉니다(로봇이 `ESTOP`으로 거절하는 goal을 되풀이하지 않게).
3. 해제(`active=false`)를 받은 **뒤에 새로 받은** 주문판에서 PAUSE를 보고, 그다음 RUN이 오면 막음을 풉니다. 해제 전에 캐시된 판은 세지 않습니다(전환과 겹치면 위 F-42 문구 ②).
4. `active=true`를 다시 받을 때마다 "해제 뒤 PAUSE를 봄" 표시를 지웁니다.
5. 막음 표시는 노드에 두어 모드 전환 리셋이 지우지 않습니다.
6. 막음과 별개로 로봇 상태 `ESTOP`은 배정 자격에서 빼고, 결과 사유 `ESTOP`은 실패로 세지 않습니다. `Dock` 실패가 fleet의 `true`보다 먼저 오는 순서를 위해 "그 로봇의 마지막 상태가 `ESTOP`"도 셈 제외 조건에 넣습니다(가설). 정지가 시작될 때 열려 있던 Dock 목표는 `on_estop`에서 "정지에 걸린 목표"로 표시하고, 그 실패는 해제 직후에 와도 `_dock_failed`(`results.py:87-88`)로 세지 않습니다(시간 창 없음, 12-16 박정욱 님 PR #73 회신). `feat/e-stop-core-fleet`의 `on_estop` 몫입니다.
7. RUN → RUN으로 막음이 풀리지 않는 것은 안전한 쪽의 실패라 운영 절차([서비스 정지] → [작업 시작])로 둡니다.

**해제 뒤 다시 투입 판정(1차 쟁점 C, 2차 U-06 유지).** 해제 때 F-18 대상은 **지금 위치**와 관련 보류(`_DetachedHold.robot`)로 정합니다. F-18의 위치는 fleet이 켜진 뒤 첫 위치라(`fleet_manager_node.py:1309`) 그대로 쓰지 않습니다. 위치가 없거나 오래됐으면 기존 확인 대기입니다. F-18 조건 밖에서 락을 풀고 옮긴 Pode는 운영 절차(6장)와 한계 15로 둡니다. 해제 때 운반 Pode 전부를 확인 대기로 두는 안은 D-06(8회차 후보)입니다.

**F-36 ①(결정 1 묶음을 넣을 때만).** 로봇 `lock` 보고를 따라 `_released`를 맞추는 일은 비상정지 밖의 락 결과 확인(IR-62)과 재부팅 판정도 바꿉니다. 순서가 뒤바뀌는 시험을 더하고 박정욱 님 리뷰의 첫 항목으로 둡니다(1차 6장 5).

ES-10은 새 실행 파일 하나로 둡니다(이름은 구현 계획에서, 예: `bringup/iponic_bringup/launch/estop_it.launch.py`). `gz.launch.py`는 가짜 central을 늘 띄우고 로봇 전원 IDLE을 본 뒤에야 fleet을 붙이므로(요청 문서 6장) 그대로 쓰지 않습니다. 실물 `pode_dock`은 띄우지 않습니다(`dock_node_robots` 비움). 기본값이 false라 실물 실행에서 인자를 빠뜨리면 로봇이 정지를 무시하므로, ES-10 실행 명령은 `estop_required:=true`를 명시하고 노드는 켜질 때 그 값을 로그에 남깁니다(1차 6장 3). `estop_required` 기본값은 첫 병합 때 false로 두고, `fakes.launch.py` · `gz.launch.py` · `tools/sim/run_scenarios.sh`가 대역을 고를 수 있게 된 뒤 true로 바꿉니다(F-42 (다)). 대역을 켜는 인자는 이 셋에 주문·운영 관제 담당이 더하고 박정욱 님이 리뷰합니다.

## 8. 마감 · 모드 전환과의 관계

### 8-1. 마감(부록 A) — 되살림, `feat/e-stop-bridge-web`에 전부(D-01, 결정 3)

지금 마감 종료는 시작 전 작업 모드로 되돌립니다(`core/close.py:159-186`, R2-06). 마감 도중 정지가 있었고 시작 전이 RUN이었다면 두 가지가 생깁니다. ① 정지 중에 확정 · 취소하면 RUN이 커밋됩니다. 4-1의 매초 확인이 1초 안에 PAUSE로 되돌리지만 그 사이 central에 RUN이 갈 수 있습니다(로봇은 스스로 `ESTOP`이라 움직이지 않음). ② 해제한 **뒤**에 확정 · 취소하면 정지 기록이 더는 쓰지 않으므로 RUN이 남습니다. 이때 fleet은 PAUSE → RUN 변화를 보지 못해 막음이 풀리지 않고, 화면은 "실행 중"인데 아무것도 배정되지 않습니다. 관리자가 [서비스 정지] → [작업 시작]을 눌러야 풀립니다.

부록 A의 세 짝 가운데 1번(정지 값을 받으면 PAUSE)과 2번(해제는 PAUSE와 `ESTOP_RELEASE`를 커밋한 뒤 보냄, 정지 중 RUN 거절)은 이 설계의 4-1 · 4-2 · 4-3에 이미 들어 있습니다. 남는 것은 3번(종료 판정) 하나이고, 되살립니다(1차 U-01 5:0, 2차 유지).

- **고침.** `_finish`가 `run_state FOR UPDATE` 뒤에 지금 값을 먼저 보고 기록을 나중에 읽어, 다음 중 하나면 시작 전 모드와 관계없이 PAUSE를 둡니다: 브리지 정지 값이 `True` 또는 `None`, 이 마감의 `CLOSE_START`보다 번호가 큰 `ESTOP` 또는 `ESTOP_RELEASE` 줄이 있음. D-02로 `ESTOP` 줄이 생기므로 "마감 중 눌렀다 해제한 경우"도 `ESTOP_RELEASE`만이 아니라 `ESTOP` 줄로도 잡힙니다. `run_mode_after` · `release_acked_at`은 실제로 쓴 값을 적습니다(약 20줄 + 자동 시험 3건, 시험 `test_close_finish_keeps_pause_after_release` 포함).
- **위치(결정 3 (나)).** 고침 전부를 `feat/e-stop-bridge-web`에, 4-1 정지 기록 · 마이그레이션 · 브리지 정지 값과 같은 PR에 넣습니다. 두 판정 모두 그 PR이 있어야 작동하고 그 전에는 위험도 없습니다. 마감 보완(시험 모드 끝 새 브랜치)은 `_finish`를 건드리지 않아 충돌 걱정이 거의 없고, **마감 보완 브랜치에는 비상정지 일이 없습니다.** 시험 5는 그 PR이 있어야 돌므로 "시험 5 전에 들어옴"이 저절로 지켜집니다.
- 시험 모드의 양쪽 정지 · 전환 취소 규칙은 마감 종료에 걸리지 않으므로 이 고침이 따로 필요합니다(2차 U-01).
- 마감 설계 6장의 사례 7(마감 도중 비상정지 후 확정 · 취소)과 자동 시험, 7장 한계 4 · 5를 함께 되살리고, 한계 5("비상정지 PAUSE에 줄 없음")는 D-02 결과에 맞춰 고칩니다.

### 8-2. 시험 모드 · 모드 전환(TM-03)

[시험 모드 설계](2026-12-16-sprint7-test-mode-design.md) v0.4 결정 7(사용자 결정 12-16)을 따릅니다. 새 규칙을 두지 않습니다.

- **정지 중 전환은 막지 않습니다.** `HELD(ESTOP)`은 진행 건이라 전환 ②의 막는 건으로 보이고, 전환은 정리될 때까지 기다리며(U-12 · Q-29 결론 3처럼 까닭만 보임) 취소할 수 있습니다.
- **완료 판정에서만 `GATE_ESTOP`을 뺍니다**(R2-04, 7장 F-42 문구 ①). fleet `MODE_SWITCHED`는 배정 문이 모두 열려야 나오므로, 빼지 않으면 전환 완료와 [작업 시작]이 서로 기다립니다. 배정은 `GATE_ESTOP`으로 닫힌 채입니다(시험 `test_switch_completes_during_estop`). 시험 모드 v0.4 5장의 "정지 중 전환" 시험 기대(정지 중 전환 → 해제 → `MODE_SWITCHED`)는 "해제 전 완료 확인"으로 고쳐야 합니다(그 문서 몫). 정지 중 전환 시험은 이 한 줄이 들어온 뒤에만 합니다.
- **`HELD(ESTOP)`의 출구는 정리 버튼입니다**(5-2). [중단]은 받지 않으므로, 정리 버튼으로 안 되면 시험 모드 6장 15의 손 정리 SQL로 풉니다.
- **복제 정리 한 줄(R2-12 ㉮).** 시험 DB 복제(`clone_test_db`)의 정리에 `UPDATE admin_action SET final_result='UNCONFIRMED' WHERE result='SENT' AND final_result IS NULL`을 더합니다. 낡은 `SENT` 행은 15초 창(`admin_commands.py:59`) 밖이라 `command_sender.py:188-193`에서 닫히지만, 덤프 15초 안의 행이 복제 DB에서 다시 보내질 수 있기 때문입니다. 복제 정리 코드는 시험 모드에서 아직 바뀌는 중이라 시험 모드 병합 뒤 `feat/e-stop-bridge-web`에 넣습니다(시험 `test_clone_closes_pending_safety_commands`).
- **전환 순간 메모리에 쥔 답 기록(R2-12 ㉯).** 시험 모드 Task 6 검토에서 확인된 소실이고, 시험 모드의 "옛 묶음을 5초 기다린 뒤 닫기" 고침(Task 7 뒤)의 몫입니다. 고친 뒤 위 시험으로 확인합니다.
- 전환 중 정지가 오면 4-1이 "지금 쓰는 DB"에 PAUSE를 씁니다(겹칠 때의 감사 줄은 4-1 G-1). 전환한 DB는 PAUSE로 시작하므로(TM-03) 결과가 같습니다. fleet의 막음은 모드 전환 리셋으로 풀리지 않고(ES-09, F-42 문구 ②), 로봇은 정지 중에도 `set_mode`를 받습니다(규칙 3). 전환 완료 뒤 [작업 시작]은 정지 값으로도 막힙니다. 마이그레이션은 정상 · 시험 DB 둘 다에 적용합니다(4-5).
- 12-18 시험 순서는 전환(1 ~ 4)을 비상정지(5 · 6)보다 앞에 둡니다(9장).

## 9. 작업 순서와 완료 기준

PR 순서와 일정은 2차 토의 3장을 따릅니다. 확정된 것(다시 묻지 않음): 시험 모드 PR(C-13 포함)을 `dev`에 merge commit으로 먼저 넣고, 마감 보완은 시험 모드 끝에서 새 브랜치로 합니다. 모두 merge commit이고, `feat/e-stop-*`는 #73 병합 뒤 `dev` 기준입니다.

| 차례 | PR | 묶음 | 조건 · 리뷰 |
|---|---|---|---|
| 1 | 시험 모드(C-13 포함) | TM | 사용자 결정 |
| 아무 때 | #73 `feat/e-stop-contract` | contract 1.10 · 명세 v0.22 · 통신 규칙 v1.16(ES-01, 3장) | 시험 모드는 1.10을 쓰지 않아 순서 무관. 시험 5 전에는 병합 + 모든 시험 PC 1.10 다시 빌드 |
| 2 | 마감 보완 PR 1 `feat/sprint7-close-followup`, PR 2 `feat/sprint7-stock-ledger` | PR 1 마감 화면 · 배지 · 실사 중 반출 막기, PR 2 재고 이력(AW-07). [마감 보완 설계](2026-12-16-sprint7-closing-followup-design.md) | 시험 모드 끝에서 새 브랜치. 비상정지 일 없음(결정 3). PR 1은 12-17 예행 전(마감 화면 토의 결정 5), PR 2는 뒤라도 됨 |
| 3 | `feat/e-stop-node` | `pc/estop`: estop 노드 · 대역 · 시험(ES-03), ES-10 실행 파일, + 1 ns 코드와 `test_stamp_unique_on_clock_back`(결정 4) | #73 뒤. 새 패키지라 시험 모드와 겹치지 않아 12-17 틈에. 실행 파일은 박정욱 님 확인 |
| 4 | `feat/e-stop-core-fleet` | 주문 코어 ES-04(`on_estop`) + ES-09(`GATE_ESTOP`, 한 줄 셋 R2-04 · R2-09 · R2-10, 거절 순서), 7장 | **시험 모드 병합 뒤 시작**(R2-04 한 줄이 시험 모드가 만진 같은 함수). 예행 1 ~ 4 직후 바로 올림. 박정욱 님 리뷰 · `ci-ros`(병목) |
| 5 | `feat/e-stop-bridge-web` | 마이그레이션 `c13` → `es04` → C-14, 브리지 정지 기록 · [작업 시작] 409 · 해제 outbox, `_finish` 종료 판정(8-1), 복제 정리 한 줄(8-2), 비상조치 판 최소(ES-05), 명세 3.1. 깨지는 `test_run_mode.py` · `test_central_restart.sh` S5를 함께 고침 | 시험 모드 끝 브랜치 위(`RunModeSender`가 DB 쥐개를 씀). 4와 병렬. 주문·운영 관제 자체 리뷰 |
| 뒤 | 가짜 팔 ES-08 | `fake_workcell_node.py` · `fake_arm_node.py` | 4 뒤(결정 5). 박정욱 님 리뷰. 못 들어오면 시험 5에 "가짜 팔 미검증" |
| 조건부 | 결정 1 묶음 | 락 길(`estop_lock_*`, 정지 중 [락 해제] · [락 잠금]) · `LOCK_RELEASED` 해제 거절(A′, 4-3) · F-36 ① · 시험 6 | 시험 5가 예행에서 통과하고 시간이 남을 때만. F-36 ①은 4에 더함. 못 넣으면 묶음째 8회차, 시험 6은 미검증 |

v0.1의 "PR 3을 한 PR로 묶어 리뷰 횟수를 줄임"은 결정 5로 바꿨습니다. 리뷰 분량을 줄여 시험 5를 살릴 확률을 높이려고 나눠 올립니다.

**일정**

| 때 | 할 일 | 비고 |
|---|---|---|
| 12-16 밤 | 21:00 시험 모드 판단 A. 5장 결정 뒤 설계 v0.2(문서만) | |
| 12-17 오전 | 시험 모드 화면 · 전환 확인, 병합 뒤 마감 보완 PR 1(배지 등, 예행 전) | 판단 A가 실패면 시험 모드 v0.4 재시작 대안(무재시작 전환은 미검증) |
| 12-17 오후 | 예행 1 → 2 → 3 → 4. 틈에 `feat/e-stop-node` | |
| 예행 1 ~ 4 직후 ~ 저녁 | `feat/e-stop-core-fleet` PR(바로 올림) → 박정욱 님 리뷰. 마감 보완 PR 2(재고 이력), `feat/e-stop-bridge-web`(정지 기록, [작업 시작] 409, 해제 outbox, 비상조치 판 최소, 깨지는 시험 함께) | 리뷰가 12-18 오전으로 밀리면 시험 5는 미검증이 될 공산이 큼 |
| 12-17 안 | 1.10 통합판(가짜 Pode 3 + 가짜 팔 + 실제 estop 노드)에서 시험 5 예행, 손 정리 SQL · 끝 확인 스크립트 한 번. 손 시험(1차 C1): 화면을 열어 둔 채 브리지 · central · fleet을 하나씩 끄고 [비상정지](2장 표) | 예행 근거가 있을 때만 12-18에 5. 결정 1 묶음은 여기서 시험 5가 통과하고 시간이 남을 때만 |
| 12-18 오전 | 결함 수정만(새 기능 안 얹음). 손 정리 SQL을 한 번 써 봄 | |
| 12-18 시험 | 1 → 2 → 3 → 4 → 5 → 6 → (선택) 정지 중 전환 | 정지 중 전환은 ES-09 `GATE_ESTOP` 제외가 들어온 뒤에만 |

12-18까지 #73 병합과 모든 PC의 1.10 다시 빌드가 되면 1.10 한 판으로 1 ~ 6을 돌립니다. 안 되면 시험 1 ~ 4만 1.9로 돌리고 5 · 6은 미검증입니다. 이 판단의 기준 시점은 12-17 비상정지 예행입니다(결정 5). 넘치면 비상정지 안에서는 팔 [복구] 버튼 → 비상조치 판 다듬기 순으로 뺍니다.

**시험 5 진입 조건(모두 갖출 때만).**
1. #73 `dev` 병합 + 시험 PC 전부 1.10 다시 빌드(PC별 점검표). 1.10을 받지 않은 실물 노드는 5차 망에서 뺌.
2. 시험 모드 1 ~ 4 결과가 적힘.
3. 자동 시험 초록: R2-01 · R2-04 · R2-06 · R2-10 · R2-13, 정지 기록 · [작업 시작] 거절(10장).
4. ES-10 실행 파일로 **실제** estop 노드 + 가짜 Pode 3 + 가짜 팔(`estop_required:=true`). 정지를 누르지 않은 대조 실행에서는 움직임(원래 안 움직이는 가짜의 "위치 변화 없음" 거짓 통과를 막음).
5. 1초 측정법 합의(HTTP 받은 시각 → 위치 변화 0.01 m 이하, `ros2 bag`으로 기록). 정상 DB에서만.
6. 8-1 `_finish` 고침이 들어와 있음(`feat/e-stop-bridge-web`).

**시험 6 조건.** 결정 1 묶음을 넣었고, 시험 5 통과, 4-3 `LOCK_RELEASED` 판정 자동 시험 초록, F-18 대상 Pode를 지정. 판정은 락 전달 · `lock` 반영 · 배정 막힘까지이고 손 이동 · 위치 재입력은 미검증입니다. 결과에 "가짜는 fleet 방어까지만"을 적습니다(한계 7). 묶음을 넣으면 예행에서 손 시험 "[락 해제]한 Pode를 끔 → 해제 거절 → 정리 → 해제"도 한 번 합니다(1차 쟁점 B). 묶음을 넣지 않으면 시험 6은 미검증입니다.

**판정 말.** 5차 환경에서 돌려 기록 = 통과, 돌렸는데 틀림 = 미통과, 자동 시험만 = 자동 확인, 못 돌림 = 미검증(이유 한 줄).

| 연동 시험(로드맵 4-3) | 완료 판정 |
|---|---|
| 5. [비상정지] → 운반 건 정리 → [비상정지 해제] → [작업 시작] | 누른 시각(HTTP를 받은 시각)부터 1초 안에 Pode 3대 · 가짜 팔이 **실제로** 멈춤(가짜 Pode는 위치 변화 0.01 m 이하, Gazebo는 실제 위치, `ESTOP` 보고 시각은 따로 적음). 가짜 팔이 들어오지 않았으면 그 칸은 "가짜 팔 미검증". fleet 새 goal 0, `GOAL_RETRY` · `ROBOT_ISOLATED` · `ARM_FAULT` · 자동 출고 0. 수량이 확인된 담은 수 0개 건과 1개 이상 건이 각각 `HELD`(이력 사유 `ESTOP`)로 남고 5-2 표대로 정리됨(`RECEIVED` · `PARTIAL` · `SHIPPED`, 재고는 출고한 수만 한 번). 정지 중 [작업 시작]은 화면에서 꺼지고 API는 409 `ESTOP`. 해제 뒤 PAUSE이고 `/fleet/robots` 위치 변화 없음. [작업 시작] 뒤 확인 대기가 아닌 Pode부터 배정, 확인 대기 Pode는 [다시 투입] 뒤. DB에 `ESTOP` · `SERVICE_PAUSE`(via `estop`) · `ESTOP_RELEASE` 줄이 정지 전이당 하나 |
| 6. (결정 1 묶음을 넣을 때만) 정지 중 [락 해제] → Pode를 손으로 옮김 → [락 잠금] → 위치 다시 넣기 → [다시 투입] | F-18 대상 Pode로 함. estop 노드를 거쳐 로봇 `lock` 칸이 바뀌고 화면에 보임, `LOCK_RELEASE` · `LOCK_ENGAGE` 줄의 최종 결과 `ACCEPTED`. 정지가 아닐 때 락 명령은 409 `NOT_ESTOP`. 락이 풀린 Pode가 있으면 해제가 409 `LOCK_RELEASED`(4-3 판정). 락이 풀린 Pode는 [다시 투입] 전까지 배정되지 않음. 손으로 옮기고 위치를 다시 넣는 확인은 실물일 때만 하고, 가짜 · Gazebo는 락 전달 · `lock` 반영 · 배정 막힘까지로 적음(요청 문서 6장 "시험 6 판정"). 결과에 "가짜는 fleet 방어까지만" |
| 마감 사례 7(D-01) | 마감 도중 정지 → 해제 → 확정 · 취소 뒤 PAUSE 유지. 자동 시험이 통과했으면 예행에서는 여유가 있을 때만 |

**시험 5 끝 확인(순서대로, 하나라도 틀리면 다음 시험을 시작하지 않음).** 스크립트 한 파일로 만들어 예행에서 한 번 돌립니다. 못 돌리면 손으로 하고 "스크립트 미검증"으로 적습니다.
1. `HELD(ESTOP)` 0건(`SELECT count(*) FROM trip WHERE status='HELD'` = 0). 남았으면 기존 정리 버튼, 안 되면 준비한 손 정리 SQL(실행 전후 건수 기록). 결과는 "미통과 아님, 손 정리 사용".
2. `run_mode` = PAUSE, `ESTOP` · `SERVICE_PAUSE(via=estop)` · `ESTOP_RELEASE` 줄이 정지 전이당 하나.
3. estop 상태 파일 `active=false`이고, 대역이 아닌 실제 노드였음(실행마다 대역 · 상태 파일을 한 줄 기록).
4. 미완료 `admin_action`(`result='SENT'`, `final_result` NULL) 0건.
5. Pode 락 전부 잠김, 격리 · 확인 대기 표시 없음.
6. 위 다섯을 적은 뒤에만 정상 복귀(시험 모드 1 ~ 4 상태로).
- (선택, 정지 중 전환을 했으면) 도착 DB `run_state` = PAUSE와 줄 수.

## 10. 자동 시험

| 층 | 시험 | 기대 |
|---|---|---|
| DB(`design/db/tests`) | 이력 사유 `ESTOP` 쓰기, D-02의 계정 없는 줄(4-5 좁힌 CHECK: `request_id` 없음 · `LOCAL` · `stamp` 있는 `ESTOP` 또는 `via=estop`인 `SERVICE_PAUSE`만 허용, `via` 없는 줄 · 다른 action은 거절), 마이그레이션 두 번 돌리기, c13 CHECK 값 유지 | 통과 · 거절이 표대로 |
| 브리지 core | 정지 기록: PAUSE 한 번 · `SERVICE_PAUSE` 한 줄, 같은 `stamp` 다시 받음에 줄 없음, 새 `stamp`에 `ESTOP` 한 줄, 이미 PAUSE면 `SERVICE_PAUSE` 없음 | 표대로 |
| 브리지 core | `set_run_mode`: RUN을 `True` · `None`에서 409 `ESTOP`, PAUSE는 받음, 같은 키 재전송은 `ESTOP` 검사보다 먼저 처음 답, 마감 중 RUN은 `ESTOP`이 먼저 | 표대로 |
| 브리지 core | `estop_release` 접수: 줄 · `payload.stamp` 고정 · 거절(`ESTOP` `UNKNOWN` · `NOT_ESTOP`, 묶음을 넣으면 `LOCK_RELEASED`) · 답이 곧 최종 결과 · `INVALID_REQUEST`에 브리지 값 `False` · 다른 `stamp`면 `REJECTED` · 다섯 번 무응답 `UNCONFIRMED`. `estop_lock_*`는 묶음을 넣을 때만 | 표대로 |
| 브리지 core | `hold_buttons_cases.json`에 `ESTOP` 사례(5-2 표 네 줄)를 더해 파이썬 · 화면이 같음 | 같음 |
| 브리지 core | `ReportTrip` `HELD`(사유 `ESTOP`) 반영, 정리 버튼 보고 반영 | 이력 사유 `ESTOP`, `held_from` 정지 직전 상태 |
| 브리지 core(D-01, `feat/e-stop-bridge-web`) | 마감 확정 · 취소가 정지 중 · 모름 · 마감 중 `ESTOP` · `ESTOP_RELEASE` 줄에서 PAUSE 유지(자동 시험 3건), 종료 직후 정지 경합에서 1초 안 PAUSE | 표대로 |
| 주문 코어 | `on_estop`: 담기 중 · 교환 중 · 운반 중 · 로봇에 묶인 `ARM_FAULT` 보류 → 모두 떨어진 `HELD(ESTOP)` 한 번, 팔 결과를 기다린 뒤 판단, 격리 Pode · 재배정 대기 · 접수됨은 그대로, 게이트 동안 묶기 0, 정리 버튼 셋의 수락 · 거절(`ESTOP` 보류는 확정 `placed`만 셈) | 표대로 |
| fleet | 요청 문서 RQ-F11 시험 표(U 다섯 줄 · S · M) 그대로, 거절 순서(대상 → `ESTOP` → `NOT_TEST_MODE`), (묶음을 넣으면) F-36 ① 락 따라가기 | 표대로 |
| estop 노드 | 파일 없음 · 깨짐 → `active=true` `BOOT`(지금 시각), 저장 값 다시 냄(같은 `stamp`), HTTP는 정지만, 해제는 같은 `stamp`만 · 같은 `request_id`는 처음 답, `set_lock`은 정지 중에만 로봇 답 그대로 · 모르는 로봇 `UNKNOWN_TARGET` · 로봇 무응답 `ROBOT_TIMEOUT` | 표대로 |
| 가짜 팔 | 규칙 1 · 2 · 3 · 5 · 6(요청 문서 RQ-F10 표 "가짜 팔" 칸), `estop_required=false`로 기존 시험 통과 | 표대로 |
| 화면(`static/test`) | 비상조치 판 보이기 · 해제 버튼 켜짐 조건 · 409 문구 · 해제 거절이 "해제 실패"로 보이지 않음 | 표대로 |
| 화면(`static/test`) | 출고 팔 카드: 상태 `ERROR`면 락 다시 잠그기 안내 줄이 있음, `IDLE` · `ESTOP`이면 없음. 비상조치 판 출고 팔 줄에 해제 뒤 안내가 붙음(6장) | 표대로 |

**v0.2에서 더한 시험(2차 토의).** 이름은 구현 계획에서 바뀔 수 있습니다. 시험 5 진입 조건 3(9장)의 자동 시험은 R2-01 · 04 · 06 · 10 · 13 줄입니다.

| 시험 | 층 · PR | 기대 | 근거 |
|---|---|---|---|
| `test_release_bound_to_stamp` | estop 노드 · `feat/e-stop-node` | 지금 정지의 `stamp`일 때만 풂. 이미 풀렸거나 새 정지면 `INVALID_REQUEST`, 앞 정지의 해제 재전송이 새 정지를 풀지 않음 | R2-01 |
| `test_release_resend_uses_stored_stamp` | 브리지 core · `feat/e-stop-bridge-web` | 다시 보낼 때 `payload.stamp`만 씀, 브리지 메모리 값이 바뀌어도 따라가지 않음 | R2-01 |
| `test_estop_audit_row_per_transition` | 브리지 core · `feat/e-stop-bridge-web` | 정지 전이당 `ESTOP` 줄 하나 | R2-03, 4-1 |
| `test_switch_completes_during_estop` | fleet · `feat/e-stop-core-fleet` | 정지 중 전환이 해제 전에 완료(`MODE_SWITCHED`), 배정은 `GATE_ESTOP`으로 닫힌 채 | R2-04 |
| `test_abort_trip_on_estop_hold_is_explained` | 화면 · `feat/e-stop-bridge-web` | 시험 → 정상 [중단]이 `HELD(ESTOP)`을 거절할 때 까닭을 화면 말로 보임 | R2-05 |
| `test_close_finish_keeps_pause_after_release` | 브리지 core · `feat/e-stop-bridge-web` | 마감 도중 정지 → 해제 → 확정 · 취소 뒤 PAUSE 유지(8-1 자동 시험 3건 가운데 하나) | R2-06, D-01 |
| `test_dock_failure_after_release_not_counted` | fleet · `feat/e-stop-core-fleet` | 정지 전에 보낸 Dock의 `success=false`가 정지 중 · 해제 직후에 와도 `DOCK_FAILED` 셈 0, 재시도 · 격리 없음 | 12-16 박정욱 님 회신 |
| `test_on_estop_arm_result_lost` | 주문 코어 · `feat/e-stop-core-fleet` | 팔 결과를 받지 못한 건에 거짓 출고 없음 | U-03 |
| `test_estop_gate_survives_switch` | fleet · `feat/e-stop-core-fleet` | 막음이 모드 전환 리셋으로 풀리지 않음, 출발 모드 판의 PAUSE 관측은 버림 | R2-10, U-07 |
| `test_reinstate_refused_with_estop_hold` | fleet · 주문 코어 · `feat/e-stop-core-fleet` | `HELD(ESTOP)`이 남은 Pode의 [다시 투입] 거절 | R2-09 |
| `test_clone_closes_pending_safety_commands` | 브리지 도구 · `feat/e-stop-bridge-web`(시험 모드 병합 뒤) | 복제 DB에 미완료 `SENT` 행이 남지 않음(`UNCONFIRMED`). 전환 순간 답 기록은 시험 모드 5초 대기 고침 뒤 확인 | R2-12 |
| `test_stamp_unique_on_clock_back` | estop 노드 · `feat/e-stop-node` | 시계가 같거나 뒤로 가도 새 `stamp`는 앞 값 + 1 ns 이상 | R2-13, 결정 4 |
| `test_release_replay_after_restart` | estop 노드 · `feat/e-stop-node` | 해제 답이 사라진 뒤 재시작해 같은 키가 와도 정지가 잘못 풀리지 않음. 실패하면 마지막 키 한 건 저장을 더함 | R2-13 |
| `test_estop_during_switch_no_dup_rows` | 브리지 core · `feat/e-stop-bridge-web` | 정지 중 전환에 도착 DB `ESTOP` 줄 겹침 없음, 교착 없음 | G-1, 4-1 |
| `test_release_while_waiting_for_lock_writes_no_pause` · `test_newer_stop_while_waiting_for_lock_uses_new_stamp` | 브리지 core · `feat/e-stop-bridge-web` | 정지 기록이 `run_state` 잠금을 기다리는 사이 해제 · RUN이 커밋되면 PAUSE로 되돌리지 않음, 새 정지가 오면 새 `stamp`로 씀 | 4-1, 12-17 검토 의견 1 |
| 화면 `estop: 해제를 받으면 작업 시작의 비상정지 오류 글을 지움, 다른 오류는 남김` · `estop: 출고 팔 고장 안내 줄 · 판의 로봇 줄 · 장애 처리 완료 끔`(끊긴 로봇 줄 락 글 없음) | 화면 · `feat/e-stop-bridge-web` | 해제 값을 받으면 409 `ESTOP` 글만 지움. 연결 끊긴 로봇 줄에 락 글 없음 | 6장, 12-17 검토 의견 2 · 3 |
| (결정 1 묶음을 넣으면) `test_release_blocked_when_lock_unobservable` | 브리지 · estop 노드 | 4-3 (A′) 판정대로: 이번 정지 중 [락 해제]가 있었거나 [락 잠금] 확인이 없는 Pode, 또는 로봇 보고 `lock=false`면 해제 409 `LOCK_RELEASED`. 통신 끊긴 Pode는 막지 않음(한계 11) | 결정 2 |

## 11. 알고도 두는 한계

| 번호 | 한계 | 드러나는 곳 · 처리 |
|---|---|---|
| 1 | 비상정지 신호 길만 끊긴 경우, 로봇 노드와 팔 제어기 사이가 끊긴 경우를 감지하지 않습니다(요청 문서 2-2 규칙 7). | 정지를 확인할 수 없는 장비에 사람이 다가가지 않음. 팔은 다음 회차(H-12 · S-4) |
| 2 | [비상정지]는 브라우저 → estop 노드 HTTP 한 길입니다. estop 노드가 죽어 있으면 누름이 실패합니다. | 화면이 실패를 빨간 줄로 알림. 이미 정지한 로봇은 마지막 값을 지키고, 새로 켜진 로봇은 값을 몰라 정지 |
| 3 | 누른 사람을 모릅니다. `ESTOP` 줄은 계정 없이 `source`만 남습니다(D-02). | 해제 · 락은 계정이 남음 |
| 4 | 비상조치 판의 로봇 상태 · 락은 fleet `/fleet/robots`를 거쳐 옵니다. fleet이 죽으면 판이 비고, 락 풀림 검사(D-04, 4-3 (A′)의 로봇 보고 쪽)도 마지막으로 본 값으로만 합니다. | 현장 확인. estop 노드가 로봇 상태를 모으지 않는 대가 |
| 5 | estop 노드나 대역이 없는 실행에서는 브리지 값이 늘 모름이라 [작업 시작]이 늘 거절됩니다. | 의도한 동작(F-42 (다)). 개발 실행은 대역을 고름 |
| 6 | 정지 때 Pode 기록의 바구니를 "모름"으로 둡니다. 정지 전 대기 자리에 있었고 해제 전에 보류를 다 정리한 Pode는 F-18 조건에 걸리지 않아, [작업 시작] 뒤 바구니 확인 없이 빈 바구니를 받으러 갈 수 있습니다. | 드문 경우(묶였지만 출발 전). 운영 절차로 해제 전 Pode 바구니를 눈으로 확인 |
| 7 | 가짜 Pode는 락이 풀려도 목표를 거절하지 않습니다(`pode_goals.py`). | fleet이 락 풀린 Pode를 자격에서 뺌(F-36 ①, 결정 1 묶음). 그래서 시험 6 통과는 현장 안전 확인이 아니라 "가짜는 fleet 방어까지만"으로 읽고 결과에 그렇게 적음 |
| 8 | 1초 판정은 가짜 · Gazebo의 위치 변화로 봅니다. 실물 팔 · 실물 `pode_dock`은 이번 회차에 재지 않습니다. | 결과에 실행 환경을 적고 실물은 미검증 |
| 9 | 4-1의 매초 확인과 마감 종료 사이에는 1초 이하의 RUN이 central에 갈 수 있습니다(D-01과 관계없이). | 로봇이 스스로 `ESTOP`을 지키고 fleet 막음은 PAUSE → RUN 변화를 해제 뒤에만 봄 |
| 10 | 쥔 상품(`uncertain`)의 행방은 사람이 확인해 버튼을 고릅니다. 시스템은 바구니 안인지 선반인지 모릅니다. `ESTOP` 보류는 확정 `placed`만 세므로 수량 미확정 건은 현장 확인입니다. | 5-2 셋째 줄과 확인 창 문구. 틀리면 다음 마감 · 수시 조정에서 드러남. 시험 5는 수량 확인된 건만 판정 |
| 11 | 해제 전 락 판정이 보지 못하는 Pode가 있습니다. 결정 1 묶음을 넣지 않으면 서버 판정이 없어, 정지 전에 개발 도구(`/fleet/set_lock`)로 락을 푼 Pode를 막지 않습니다. 넣어도 통신이 끊긴 Pode는 상태가 없어 `/fleet/robots`가 `lock=True`로 채우므로(`adapters.py:96-105`) 잡히지 않습니다. | 해제 전 사람이 현장에서 확인(운영 절차). `adapters.py`는 고치지 않음(결정 2) |
| 12 | estop 노드는 해제 처음 답을 저장하지 않습니다. 해제 답이 사라진 뒤 estop 노드가 다시 켜지면 같은 키가 `INVALID_REQUEST`로 거절되어 관리자가 한 번 더 누를 수 있습니다(안전한 쪽, 현장 혼란). | 화면은 지금 값으로 보이고 "해제 실패"로 읽히지 않는 문구(6장). `test_release_replay_after_restart`가 실패할 때만 마지막 키 한 건 저장 |
| 13 | 시험 DB 복제 · 모드 전환에 미완료 안전 명령이 남는 틈(R2-12). 덤프 15초 안의 `SENT` 행은 복제 정리 한 줄로 닫고, 전환 순간 메모리에 쥔 답 기록은 시험 모드의 5초 대기 고침(Task 7 뒤)으로 닫습니다. 두 고침이 들어오기 전에는 틈이 남습니다. | 8-2. 시험 5 끝 확인 4번(미완료 `admin_action` 0건). `SetLock.stamp`는 1.11 후보 |
| 14 | 브리지가 내려간 뒤 **새로 연** 관리자 화면은 estop 노드 주소를 받지 못해 [비상정지]를 쓸 수 없습니다(주소는 스냅샷으로만 옴, 1차 C1). | 열려 있던 화면은 계속 누를 수 있게 버튼을 늘 켜 둠(6장). 2장 "하나씩 꺼졌을 때" 표 |
| 15 | 해제 뒤 다시 투입 판정은 지금 위치 + 관련 보류만 봅니다. F-18 조건 밖에서 락을 풀고 옮긴 Pode는 자동으로 확인 대기가 되지 않습니다(1차 쟁점 C). | 운영 절차: 위치를 다시 넣기 전 [작업 시작] 금지, 다시 켠 Pode는 위치를 넣고 [다시 투입], 켜지 않을 Pode는 [치움](6장). 더 넓은 안은 D-06(8회차 후보) |
| 16 | 관리 명령(해제 · 락 포함)의 관리자 확인은 본문 `account_id`의 역할만 봅니다(codex I1). | 지금 화면의 계정 확인 그대로(4-3). 이번 회차 범위 밖 |
| 17 | 해제는 화면이 본 정지가 아니라 **접수 순간** 브리지 메모리의 정지 `stamp`에 묶입니다(4-3, 해제 본문은 `account_id`뿐). 관리자가 판을 보고 확인 창을 연 사이에 새 정지가 오면, 화면이 보지 못한 그 새 정지가 풀립니다(12-17 검토 의견 4). | 해제 뒤에도 작업 모드는 PAUSE로 남아 [작업 시작]을 누르기 전에는 배정이 다시 시작되지 않음(손 확인 5). 판 머리의 누른 곳 · 시각으로 새 정지를 볼 수 있음. 다음 판 후보: 해제 본문에 화면이 본 `stamp`를 받고 다르면 409로 거절(명세 · API 변경이라 이번에는 하지 않음) |

## 12. 사용자 결정과 담당자 협의

### 12-1. 사용자 결정

**v0.1의 D-01 ~ D-05와 1차 토의의 D-06.** v0.1의 "제안" 칸은 v0.1 그대로 두고, 지금 상태를 "결과" 칸에 적습니다.

| 번호 · 중요도 | 상황 | 제안(v0.1) | 결과(12-16) |
|---|---|---|---|
| D-01 · **H** 마감 부록 A 되살림 | 로드맵 v0.7 1-4: ES-04를 시작할 때 정함. 되살리지 않으면 해제 뒤 마감을 끝낸 경우 RUN이 남고 fleet 막음이 풀리지 않아 "실행 중인데 배정 없음"이 됩니다(8-1 ②). 부록 A 1 · 2번은 이 설계에 이미 들어 있습니다. | **되살림.** 남는 3번(종료 판정)만 `close.py` `_finish`에 넣고, 사례 7 · 자동 시험 · 한계 4 · 5를 되살립니다. 기록 비교에 `ESTOP` 줄도 씁니다(D-02를 받을 때). 되살리지 않으면 8-1 ②를 마감 설계 7장 한계로 적고 운영 절차([서비스 정지] → [작업 시작])로 둡니다 | **되살림 확정(사용자 결정 12-16).** 1차 U-01 5:0 · 2차 유지, 고침 위치는 결정 3 (나) `feat/e-stop-bridge-web`(8-1) |
| D-02 · **H** 정지 때 `admin_action` 줄 | `run_state`는 바뀔 때마다 `SERVICE_*` 줄을 남기는 약속이고 마감의 `release_acked_at`도 이 줄에 기댑니다. 그러나 누른 계정이 없고 `account_id`는 NOT NULL입니다. 부록 A 1번은 "줄 없음"이었습니다. | ES-04 마이그레이션에서 `account_id` NOT NULL을 풀고 `CHECK (account_id IS NOT NULL OR action IN ('ESTOP', 'SERVICE_PAUSE'))`. 브리지는 `write_run_mode(…, None, "estop")`과 `ESTOP` 줄(누름마다 한 번)을 씀. 다른 안: 줄 없이 `run_state`만 씀 | **PR #73으로 정해짐**(1차 U-02 좁힌 CHECK가 PR #73 문서에 들어감). CHECK는 R2-03대로 더 좁혀 `via` 누락도 거절(4-5), `ESTOP` 줄은 누름마다가 아니라 정지 전이당 한 줄(4-1) |
| D-03 · **M** `HELD(ESTOP)`의 정리 | 로드맵 1-2 표는 "구현 검토안"이고, [수동 출고 완료] 줄은 Pode에 묶인 주문을, 다른 줄은 떨어진 보류를 전제합니다. 어떤 건을 묶어 두고 어떤 건을 뗄지는 정하지 않았습니다. 쥔 상품만 있는 건은 1-2 표대로면 맞는 버튼이 없습니다. | 정지 때 Pode에 묶인 주문은 모두 떨어진 보류로 하고, 치움 · 격리 보류(`ROBOT_FAULT`)와 같은 버튼 줄을 씀(5-1 · 5-2). [수동 출고 완료] 줄은 [강제 출고 처리] + [다시 투입]으로 대신하고, 담는 중 줄에 [강제 출고 처리]가 함께 보임 | **확정(사용자 결정 12-16).** 1차 U-03 · 2차 쟁점 A(5:0) 권고를 5-2에 반영: 확정 `placed`만 셈, 0개 줄 확인 창 문구, 보류 유지(R2-07)는 받지 않음 |
| D-04 · **M** 해제 조건 | 체크리스트(P-09)는 이번 회차 범위 밖입니다. 그런데 락 명령은 정지 중에만 되므로, 락을 푼 채 해제하면 화면에서 다시 잠글 길이 없습니다(`/fleet/set_lock` 화면 길 없음). | 락이 풀렸다고 보고한 Pode가 있으면 [비상정지 해제]를 끄고 서버도 409 `LOCK_RELEASED`. 체크리스트의 나머지는 두지 않음 | **결정 1 · 2로 정해짐.** 락 길과 한 묶음으로 넣을 때만, 판정은 (A′)(4-3). 통신 끊긴 Pode는 한계 11 |
| D-05 · **L** 이름 셋 | 1.10에서 정할 작은 이름입니다. ① 해제 서비스 타입 ② `EStop.source`의 "저장 값 없이 켜짐" 값 ③ 정지 중이 아닐 때 `/safety/set_lock` 거절 사유 | ① `RobotCommand` 재사용(`robot_id` 비움). 새 `srv`를 원하면 `request_id`만 받는 `EStopRelease.srv` ② `BOOT` ③ 기존 `INVALID_REQUEST`. 웹은 그 전에 409 `NOT_ESTOP` | **PR #73으로 정해짐.** ①은 `EStopRelease.srv`(`request_id` + `stamp`, 해제를 그 정지에 묶음)로 바뀜, ② `BOOT`(저장한 값을 읽지 못함: 없음 · 깨짐), ③ `INVALID_REQUEST`(3장) |
| D-06 해제 때 다시 투입 범위(1차 토의에서 새로) | 해제 때 운반 Pode 전부를 바구니 확인 대기로 둘지(1차 쟁점 C ②안). | 이번 회차는 지금 위치 + 관련 보류로 판정(1차 U-06 5:0) | **8회차 후보**(1차 4:1, 2차 U-06 유지). 시험 6은 F-18 대상 Pode를 지정 |

**2차 토의 사용자 결정(2026-12-16).** 원문은 [2차 토의](../../../참고사항/스프린트_7회차/토의_비상정지_설계_2차_2026-12-16.md) 5장입니다.

| 번호 | 정한 것 | 이 문서 |
|---|---|---|
| 1 | **(가) 조건부 넣기.** 락 길(`estop_lock_*`, 정지 중 [락 해제] · [락 잠금]) · `LOCK_RELEASED` 해제 거절 · F-36 ① · 시험 6을 한 묶음으로, 시험 5가 예행에서 통과한 뒤 여유가 있을 때만 넣음. 못 넣으면 묶음째 8회차, 시험 6은 미검증. `feat/e-stop-core-fleet`의 락 몫(F-36 ①)은 묶음을 넣기로 한 때에 더함 | 1장 · 2장 락 · 4-3 · 5-3 · 6장 · 7장 · 9장 · 10장 · 한계 7 · 11 |
| 2 | **(A′)** 1번 묶음을 넣을 때만 서버 거절 409 `LOCK_RELEASED`. 판정 = estop 노드 기록(이번 정지 중 [락 해제]가 있었거나 [락 잠금] 확인을 못 받은 Pode) **또는** 브리지가 본 `/fleet/robots`의 로봇 보고 `lock=false`. `adapters.py`는 고치지 않음(박정욱 님 협의 없음). 통신이 끊긴 Pode는 한계 11 + 해제 전 현장 확인 | 4-3 · 6장 · 10장 · 한계 4 · 11 |
| 3 | **(나) `feat/e-stop-bridge-web`에 전부.** `_finish`(`close.py:159-186`) 행 잠금 뒤 `CLOSE_START` 뒤 `ESTOP` · `ESTOP_RELEASE` 줄이 있거나 브리지 정지 값이 `True` / `None`이면 PAUSE, 자동 시험 3건과 함께 4-1 정지 기록과 같은 PR에. 마감 보완 브랜치에는 비상정지 일이 없음 | 8-1 · 9장 · 10장 |
| 4 | **(가) PR #73 contract에 적음.** `EStop.stamp` 주석 "값이 바뀔 때마다 앞 값보다 큼(같거나 작으면 앞 값 + 1 ns), 저장한 값을 읽지 못한 BOOT 시작은 지금 시각"(`66b4002`, 판 1.10 그대로, 거절 순서 주석과 함께). estop 노드의 + 1 ns 코드와 `test_stamp_unique_on_clock_back`은 `feat/e-stop-node` | 3장 · 9장 · 10장 |
| 5 | **(가) 나눠 올림.** `feat/e-stop-core-fleet`은 `GATE_ESTOP` · `on_estop` · 한 줄 셋(R2-04 · R2-09 · R2-10)만, 예행 1 ~ 4 직후 올림. 가짜 팔(ES-08)은 뒤 PR(못 들어오면 시험 5에 "가짜 팔 미검증"). 12-18까지 #73 병합 · 1.10 다시 빌드가 안 되면 시험 1 ~ 4만(1.9), 5 · 6은 미검증. 기준 시점은 12-17 비상정지 예행 | 5-3 · 7장 · 9장 |

### 12-2. 담당자 협의 (재개 알림은 사용자가 직접 함)

| 상대 | 상황 | 제안 |
|---|---|---|
| 박정욱 님 · **H** | `feat/e-stop-core-fleet`이 fleet 노드 · 교통 층을 고치고, 주문 코어가 정지 때 모든 묶인 주문을 떼어 Pode 기록을 바구니 모름으로 둡니다(5-1). 해제 때 F-18 조건만 다시 씁니다. 가짜 팔(ES-08)은 뒤 PR입니다. | `feat/e-stop-core-fleet` 리뷰(예행 1 ~ 4 직후 ~ 12-17 저녁, Critical 시험 단언을 리뷰 요청에 붙임). 함께 알릴 것: ① F-42 문구 두 줄(전환 완료 판정에서만 `GATE_ESTOP` 제외, 전환과 겹치면 출발 모드 PAUSE 관측 버림, 7장) ② R2-09 한 줄(`HELD(ESTOP)`이 남은 Pode의 [다시 투입] 거절, 5-3) ③ 정지 중 fleet `/fleet/set_lock` 처리 ④ 거절 순서(대상 → `ESTOP` → `MODE_MISMATCH` · `NOT_TEST_MODE`, 3장). PR #73 다시 검토(12-16 보탬). ES-06에서 `ESTOP` 중 `set_lock` 받기와 가짜 Pode 락 동작 확인. ES-10 실행 파일 확인. 한계 6이 받아들일 만한지 의견. `adapters.py`는 결정 2로 고치지 않으므로 협의 대상이 아님 |
| 신초희 님 · 채정민 님 · **L** | 이름은 PR #73에서 정해졌습니다(3장). 새 결정은 없습니다. | PR #73의 이름 · 결과 사유 상수 · 거절 순서를 알림. 이번 회차 일은 요청 문서 RQ-H8 · RQ-S5 그대로. 신초희 님께 미리 알릴 것(1차 6장 1 · 2, 가설): 실물 Phody는 정지 명령을 앱 메인 루프에서만 꺼내고 Pi 정지를 최대 2.5초 기다려 1초를 넘길 수 있음(`sam_dual_yaw_moveit.py:2113-2144`), 해제 직후 `auto_reset_pending`(`sam_multi_real.py:1683` · `:1858-1862`)이나 미리 띄운 일꾼이 움직일 수 있어 RQ-H8 단위 시험에 넣어 달라고 요청. `arm/phody/INTERFACES.md`의 `PICK_FAILED` 줄 |

### 12-3. 출처끼리 어긋난 곳 (이 문서가 고르거나 바로잡은 것)

| 어긋남 | 이 문서 |
|---|---|
| 부록 A 1번 "기록 줄 없음" ↔ `run_state` 약속(줄 남김) · `account_id` NOT NULL | D-02 |
| 로드맵 ES-05 "`admin_action` `ESTOP` 값 사용" ↔ U7-04로 누름이 브리지를 지나지 않음 | 브리지가 신호를 보고 계정 없이 씀(D-02) |
| 로드맵 1-2 [수동 출고 완료] 줄 ↔ 떨어진 보류 줄 · `on_manual_ship`은 묶인 주문만 받음 | D-03 |
| 순서도 3번 탭 · 스토리보드 장면 5 · 6(해제 때 위치 다시 설정 · 접수됨 되돌림, P-10 · P-12), 0번 탭 "바퀴 모터 락" ↔ B안 · 2장 v4 규칙 4(Pode 락 = 목표 거절) | 로드맵 0장대로 B안 · v4를 따름(6장 표) |
| `EStop.source`는 `ADMIN` · `TABLET`뿐 ↔ 저장 값 없이 켜지면 정지로 시작 | `BOOT`(D-05, PR #73) |
| contract 판 `1.10`을 따옴표 없이 쓰면 YAML 수 1.1 | 따옴표로 씀(3장) |
| fleet 요청 문서의 `app.py:429-456`(작업 모드 API) | `b39bf2e`에서는 `app.py:570-599`(줄만 바뀜) |
| 로드맵 ES-04 "마감 중 판정은 마감 설계 3장" ↔ 마감 설계 v0.5는 부록 A로 옮김 | 8-1 · D-01 |
| 설계 v0.1 3장 ↔ PR #73(해제 서비스 타입, `/safety/estop` `not_in_fake`, `StandBox` `REASON_ESTOP`) | PR #73을 따름(3장) |
| 로드맵 1-2 마지막 줄 "수량 · 교환 단계 미확정이면 보류 유지" ↔ 1차 U-03 · 2차 쟁점 A(확정 `placed`만) | 5-2. 로드맵은 수정 단계에서 맞춤 |

Confluence 원문으로만 확인할 수 있는 것: P-04의 1초 측정 방법 세부, P-09 체크리스트 항목의 최종 글, P-14 경고 기준. 이 문서는 요청 문서 2장 v4의 "실제로 멈춘 시점" 문구를 따르고 P-09 · P-14는 범위 밖으로 둡니다.

## 판 기록

| 판 | 날짜 | 바뀐 것 |
|---|---|---|
| v0.1 | 2026-12-15 | 처음 씀(초안, codex 리뷰 전). 로드맵 v0.7 1-2 · 요청 문서 2장 v4 · 마감 설계 v0.5 부록 A · 코드 `b39bf2e` 기준. 구성 · 흐름, contract 1.10 변경분, 브리지 정지 기록(`write_run_mode` 재사용) · [작업 시작] 거절 · 해제 · 락 outbox, 마이그레이션, 떨어진 보류로 `HELD(ESTOP)`, 정리 표, 비상조치 화면, 로봇 쪽 담당, 마감 · 모드 전환, 작업 순서 · 연동 시험 5 · 6, 자동 시험, 한계, 사용자 결정 D-01 ~ D-05 |
| v0.2 | 2026-12-16 | 2차 토의 반영. 근거: codex 2차 검토(R2-01 ~ R2-14), 토의자 5명 2라운드, 사용자 결정 1 ~ 5(12-16). 기준에 PR #73 `66b4002` · 본 checkout `a7a79b0` · 시험 모드 설계 v0.4(`b2ea30b`)를 더함(줄 번호는 v0.1 기준, 2차 토의가 준 곳만 새로). 바꾼 절: 머리, 1장(락 길 조건부 · contract · D-02 · 부록 A 상태), 2장(락 조건부, 해제 `stamp`), 3장(PR #73에 맞춤: `EStopRelease`, `/safety/*` 셋 `not_in_fake`, `StandBox` `REASON_ESTOP`, `BOOT`, `stamp` 단조 증가, 거절 순서 대상 → `ESTOP` → `MODE_MISMATCH` · `NOT_TEST_MODE`, `SetLock.stamp` 1.11 후보), 4-1(정지 전이당 줄 하나, G-1, D-02 좁힌 CHECK), 4-3(`RobotCommand` · "이미 풀렸으면 수락" 지움, `payload.stamp` 고정, 409 `ESTOP` `UNKNOWN`, `REJECTED` 처리, `LOCK_RELEASED` (A′)), 4-5(CHECK 식, 마이그레이션 차례), 5-1(팔 결과 유실 시험), 5-2(확정 `placed`만, 확인 창 문구, [중단]은 출구 아님), 5-3([다시 투입] 서버 거절 R2-09, 락 조건부), 6장(해제 켜짐 조건 · 거절 문구), 7장(ES-08 · ES-09 · ES-10 줄, `feat/e-stop-core-fleet` 범위, F-42 문구 두 줄, 정지 중 `set_lock` 협의), 8-1(되살림 · 위치 결정 3), 8-2(시험 모드 v0.4 결정 7로 다시 씀, 복제 정리 한 줄), 9장(PR 순서 · 일정 · 시험 5 진입 조건 · 끝 확인 6항목 · 시험 6 조건 · 판정 말), 10장(시험 14건 더함), 11장(한계 7 · 10 고침, 11 ~ 13 더함), 12장(D-01 ~ D-06 결과, 2차 결정 1 ~ 5, 협의 목록, 어긋남 두 줄). 같은 날 1차 토의 I · M · 쟁점 반영(codex I1 ~ I4 · M1 ~ M3, C1, 쟁점 B · C · D · G, 2장 9번 미룸, 5장 넣지 않음, 6장 위험 1 · 2 · 3 · 5): 2장(원자 저장 · HTTP 200 뜻, fleet 재시작, 하나씩 꺼졌을 때 표), 3장(상태 값 주석, 넣지 않음 목록, 사유 수 · CMake · 그래프 검사, `PICK_FAILED`), 4-2(M2), 4-3(estop 노드 기록 규칙 · 차례 처리, 관리자 확인 한계), 4-5(es04 함수 다시 만들지 않음), 5-1(값 모름은 새 goal만 막음, 되살린 보류 규칙), 5-2(두 분기에 `ESTOP`), 6장([비상정지] 늘 켬 · 안내 문구, 로봇 줄 정지 확인, [락 해제] 확인 창, 운영 절차, 팔 [복구] 미룸), 7장(ES-07 · ES-08 · ES-10, 막음 · 풂 규칙 7개, 다시 투입 판정, F-36 ① 시험), 9장(손 시험 둘, `ros2 bag`), 11장(한계 14 ~ 16), 12-2(신초희 님 알림) 사용자 결정(12-16): 담은 수 0개 줄 확인 창 문구를 "되돌리기 전에 바구니가 비었는지 현장에서 확인하세요"로(담은 것 0의 강제 출고는 주문 코어가 거절하므로). 사용자 결정(12-16): D-01 부록 A 되살림 확정. 사용자 결정(12-16): D-03 확정(확정 `placed`만 셈), 1차 쟁점 D fleet 막음 · 풂 규칙 확정(값 모름은 새 goal만 막음, `on_estop`은 `active=true`일 때만). 박정욱 님 PR #73 회신(12-16): 정지 시작 때 열려 있던 Dock의 실패는 해제 직후에 와도 세지 않음(7장 규칙 6, 10장 시험). 마감 보완 설계 codex 검토 보탬(12-16, 사용자 승인): 9장 PR 표 · 일정표의 마감 보완을 PR 1(예행 전) · PR 2(재고 이력)로 나눠 적음, 6장 위쪽 배지 한 줄. PR #75(Phony 비상정지) 검토 보탬(12-16, 사용자 요청): 6장 비상조치 판 출고 팔 줄 안내 끝 문장(해제 뒤 락 해제 → 잠금 한 번 더), "해제 뒤 출고 팔 `ERROR`" 항목(카드가 고장이면 늘 안내 줄, 팔 락 버튼이 없어 락은 `/fleet/set_lock` 명령줄, 가짜 출고 팔은 락 서버가 없어(F-43) 복귀 미확인), 10장 화면 시험 한 줄. |
| v0.3 | 2026-12-17 | 구현 계획 반영: `estop_url` 매개변수(2장, 사용자 결정 4), G-1 순서(4-1, 코드대로), 해제 트랜잭션(4-3, 정지 기록을 같은 길로), 5-2 담은 수 0 줄의 `ESTOP` 보류에서 [강제 출고 처리]를 뺌(Q6), 시험 소속(5-2 · 10장 `test_abort_trip_on_estop_hold_is_explained`는 화면 · `feat/e-stop-bridge-web`). 같은 날 구현 검토 의견 반영(사용자 승인): 4-1 정지 기록은 `run_state` 잠금 뒤 값을 다시 읽음(의견 1), 6장 [작업 시작]의 비상정지 오류 글은 해제 값을 받으면 지움(의견 2) · 연결 끊긴 로봇 줄은 락 글 없음(의견 3), 10장 시험 두 줄, 11장 한계 17(해제가 접수 순간의 정지에 묶임, 의견 4) 더함 |
