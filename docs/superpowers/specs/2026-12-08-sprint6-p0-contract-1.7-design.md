# 스프린트 6 P0 contract 1.7 · 원본 기록 설계 (짧은 설계)

- 상태: **승인 (2026-12-08 사용자). 3-5는 안 1로 정함.**
- 근거: `reports/스프린트_6회차/주문-운영-로드맵.md` v0.6 4-2 P0, 2-2, 5장 U-02(정함) · U-13(정함), fleet 개발 요청 8판 RQ-F8 · 4장
- 기준: `origin/dev` `2cfa08f` (contract 1.6, 인터페이스 명세 v0.10)
- 크기: 작음 (이름 · 문서만, 메시지 형 변경 없음)

## 1. 의도

- 6회차 다른 줄(B · C · E)이 쓸 **새 관리 명령 이름 둘**과 **새 사건 코드**를 한 번에 contract와 명세에 올립니다.
  - 줄마다 contract를 고치면 판 번호와 생성 코드가 부딪히므로(로드맵 4-1) 여기서 한 번만 고칩니다.
- 팀원이 옛 원본을 보고 다른 기준으로 구현하지 않게, 이미 정한 결정을 원본 문서에 먼저 적습니다(C-18 첫 조각).
- 12-09(화) 저녁에 판 번호를 팀원에게 알립니다.

**하지 않는 것:**
- 명령을 처리하는 코드는 넣지 않습니다. 주문 코어 · 브리지 · 웹 · DB는 각 줄의 PR에서 합니다.
  - `abort_trip`: 줄 B(C-04)
  - `manual_ship`: 줄 C(C-05)
- `.srv` · `.msg`는 바꾸지 않습니다.
- SB-03 원본은 고치지 않습니다. U-03이 아직 사용자 확정 전이라 C-04 PR에서 고칩니다.

## 2. 방법 (U-02: 개발자 강제 종료를 가르는 법)

| 안 | 내용 | 결과 |
|---|---|---|
| (A) `TripCommand`에 칸을 더함 | 같은 형을 쓰는 서비스 여섯이 함께 바뀜. fleet 노드 `_on_trip_command` · `manager.on_trip_command`도 칸을 넘기게 고쳐야 함. 구분은 보내는 쪽이 적는 `via`에 기댐 | 버림 |
| **(B) 명령을 따로 둠: `/fleet/abort_trip`** | 형은 `TripCommand` 그대로. fleet은 `TRIP_COMMANDS`에 이름 한 줄. 주문 코어는 명령 이름으로 갈림. 주소 자체가 달라 구분이 믿을 만함 | **고름 (2026-12-08 사용자)** |

(B)를 고른 까닭은 셋입니다.
- [수동 출고 완료]도 새 명령이라(`RobotCommand`이므로 `TRIP_COMMANDS`가 아니라 노드에서 따로 서비스를 엽니다) fleet 서비스 · 브리지 `COMMANDS` · `admin_action` CHECK는 어차피 6회차에 고칩니다.
- 박정욱 님 파일을 덜 건드립니다.
- 메시지 형이 바뀌지 않아 다시 빌드할 범위가 작습니다.

## 3. 바꾸는 것

### 3-1. contract 1.7 (`interfaces/fleet_interfaces/contract.yaml`)

| 키 | 이름 | 형 | 대상 | 표시 |
|---|---|---|---|---|
| `abort_trip` | `/fleet/abort_trip` | `TripCommand` | `trip_id` (`mark_missing`은 비움) | `not_in_fake: true` |
| `manual_ship` | `/fleet/manual_ship` | `RobotCommand` | `robot_id` = 출고 쪽에 있는 Pode 이름 (RQ-F8 "대상 Pode") | `not_in_fake: true` |

- `version: 1.7`과 변경 이력 한 줄을 씁니다: "구간 C 관리 명령 둘 추가, 형 변경 없음 — `fleet_interfaces`만 다시 빌드".
- 사유 코드 표(`reason_codes`)에 `event` 분류를 더하고 3-2의 새 사건 코드 넷을 넣습니다.
- 받아 거절하는 사유는 기존 코드를 씁니다. `manual_ship`은 `NOT_READY` · `ORDER_STATE`(RQ-F8)를, `abort_trip`은 `force_partial`과 같은 코드를 씁니다.

### 3-2. 새 사건 코드 (`FleetEvent.code` · `ReportEvent.code`)

| 코드 | 수준 | 내는 곳 | 뜻 · `detail` | 근거 |
|---|---|---|---|---|
| `MANUAL_SHIP_DONE` | INFO | fleet | [수동 출고 완료]로 Pode를 풀었음. Pode · 건 · 결과. 완료 때 한 번만 | RQ-F8 |
| `MODE_SWITCHED` | INFO | fleet | 모드 전환 리셋이 끝남. `detail="mode=TEST epoch=1 open_trips=3 offline=pode3"`(`키=값`을 빈칸으로 나눔) | RQ-F7, F-20 |
| `MODE_SWITCH_INCOMPLETE` | WARN | fleet | 정한 시간 안에 리셋을 끝내지 못함 | RQ-F7 |
| `RECOGNITION_SHORT` | WARN | fleet(주문 코어) | 이번 촬영에서 모자란 수. `detail`에 종류별 필요 · 모자람 | U-13 |

- `RECOGNITION_SHORT`는 이 문서에서 붙인 이름입니다(내 판단). U-13은 뜻만 정했습니다.
- 이미 fleet이 내는 사건 코드(`SWAP_FAILED` · `ROBOT_BATTERY_LOW` 등)를 모두 표에 올리는 일은 C-09a(알림 받기)에서 합니다. 여기서는 새로 생기는 것만 올립니다.

### 3-3. 인터페이스 명세 (`docs/설계/인터페이스_명세.md`, v0.10 → v0.11)

- 2.2 사유 코드 표에 "사건 코드" 줄을 둡니다. 이 문서에서 붙인 이름 목록에 `RECOGNITION_SHORT`를 더합니다.
- 3.3 구간 C 표에 `/fleet/abort_trip` · `/fleet/manual_ship` 두 줄을 넣습니다.
- 4.4 `TripCommand` · `RobotCommand` 머리 주석의 명령 목록에 `abort_trip` · `manual_ship`을 더합니다.
  - `abort_trip` = 개발자 강제 종료(`abort_trip.py`). 0개면 취소(`OPERATOR_ABORT`), 1개 이상이면 `force_partial`과 같음.
  - `force_partial` 등 관리자 버튼의 0개는 재배정 대기(U-02).
- 3.1 `POST /api/admin/commands/{command}`의 "지금 받는 명령" 칸은 고치지 않습니다. 브리지가 실제로 받기 시작하는 PR(줄 B · C)에서 고칩니다.
- 머리 상태 줄에 "contract 1.7"을 적고 변경 이력 한 줄을 더합니다.

### 3-4. 통신 규칙 (`docs/설계/통신_규칙.md`)

- 새 규칙은 없습니다. 관리 명령은 IR-20 · IR-21(같은 `request_id`는 한 번)을 그대로 따릅니다.
- 변경 이력에 "contract 1.7: 관리 명령 둘, 규칙 변경 없음" 한 줄만 적습니다(인터페이스 변경 커밋에서 함께 고치는 규칙).

### 3-5. fleet 노드 한 줄 (제안, 박정욱 님 파일)

- `pc/fleet_manager/fleet_manager/fleet_manager_node.py:110` `TRIP_COMMANDS`에 `"abort_trip"`을 더하면 fleet이 서비스를 엽니다. 주문 코어가 처리하기 전까지는 `FORCE_NOT_IMPLEMENTED`로 답합니다(`orchestrator.py:459-460`, 지금 동작).
- **안 1 (정함 2026-12-08):** 이 PR에서 주문·운영 관제 담당이 한 줄을 더하고 박정욱 님께 리뷰를 부탁합니다. 12-09에 들어가 박정욱 님의 RQ-F2 · F8(12-10 ~)보다 먼저 병합되므로 충돌이 없습니다.
- 안 2: 박정욱 님이 RQ-F8에서 `manual_ship`을 열 때 같이 더합니다. 그 전에는 `abort_trip`을 실물로 시험할 수 없습니다.
- `manual_ship` 서비스 열기와 처리는 RQ-F8(박정욱 님) 그대로입니다.

### 3-6. 원본 기록 (C-18 첫 조각)

| 문서 | 고칠 것 |
|---|---|
| `docs/설계/설계_검토_사항.md` | Q-11: 열림 → 결정(2026-12-07). 지금 코드 그대로, 출고를 기다리는 건은 보류하지 않고 [수동 출고 완료]로 끝냄. Q-27: H-6(2026-12-07)과 U-02(2026-12-08)로 다시 씀. 관리자 버튼 0개는 재배정 대기, `abort_trip`만 취소. Q-04: 상태는 열림 그대로, "fleet 개발 요청 F-14에서 토의 중" 한 줄 |
| `docs/설계/백엔드_검토_목록.md` | Q-11 · Q-27 상태 줄 |
| `design/db/order_db_extra.sql` 등 DB | 고치지 않음. `admin_action`의 `ABORT_TRIP` · `MANUAL_SHIP`은 줄 B · C의 PR에서 브리지와 함께 넣음 |

## 4. 시험

- `scripts/check_interfaces.py --mode fake`가 통과해야 합니다. 새 두 이름은 `not_in_fake`이므로 건너뜁니다.
- 안 1이면 fleet 노드를 켜서 `ros2 service list`에 `/fleet/abort_trip`이 보이는지 확인합니다. 부르면 `NOT_IMPLEMENTED`로 답해야 합니다.
- 기존 시험(브리지 · fleet · 가짜 시나리오)이 그대로 통과해야 합니다. 형이 바뀌지 않았으므로 달라질 것이 없어야 합니다.

## 5. 정할 것과 내 판단

- **사용자가 정한 것:** 3-5 fleet 노드 한 줄은 안 1(이 PR에서 더하고 박정욱 님께 알리고 리뷰를 부탁함, 2026-12-08).
- **내 판단(고칠 수 있음):**
  - 이름 `abort_trip` · `manual_ship` · `RECOGNITION_SHORT`
  - 사건 코드는 contract `reason_codes.event`와 명세 2.2에 함께 둠
  - 명세 3.1 "지금 받는 명령" 칸은 구현 PR에서 고침
  - DB `admin_action` 값은 구현 PR로 미룸
