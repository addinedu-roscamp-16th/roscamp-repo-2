# ---- 모드 전환 절차의 뼈대 (6회차 C-15 앞부분, 마감 설계 9-1 · 9-2, fleet 개발 요청 RQ-F7, ROS 의존 없음) ----
# 2026-12-10 사용자 결정: "절차만 만듭니다. 함수는 의사 코드(무엇을 한다)와 주석으로 기능을 안내합니다."
# - 몸통은 모두 NotImplementedError다. 아무도 부르지 않는다. C-15 나머지에서 채운다.
# - 이름은 모두 브리지 안쪽 이름이다. 모드 바꾸기 요청의 이름 · 경로는 아직 열려 있다(로드맵 U-05,
#   주문_흐름_1차_인터페이스.md 9장 F-15). 정해지면 웹 · 요청 쪽 이름만 붙이고 여기 이름은 바꾸지 않아도 된다.
# - 같은 전환을 가리는 방법은 fleet F-20(정함 2026-12-09)대로다. 전환 번호 칸은 없다. central은 새 /system/mode를
#   받으면 SYNCING으로 돌아가고, 그 뒤의 RUNNING을 이번 전환의 것으로 본다.
# - 마감(C-13, 7회차)이 끼는 곳은 "[마감 자리]" 주석으로 적었다. 6회차에는 마감 없이 전환한다(9-2).
#
# 절차 (순서대로):
#   1. begin_switch      요청 받음: 검사하고 전환 상태를 남김
#   2. pause_for_switch  서비스 정지(PAUSE)를 스스로 걸음
#   3. switch_waiting    진행 건(재배정 대기 제외)이 0이고 central이 정지를 반영할 때까지 기다림
#   4. [마감 자리] entry_close_slot   떠나는 DB의 진입 마감 (7회차)
#   5. switch_database   DB를 바꾸고 /system/mode를 냄 → central SYNCING 재진입, fleet 리셋 · 새 Hello
#   6. [마감 자리] exit_close_slot    돌아온 정상 DB의 해제 마감 (7회차)
#   7. switch_completed  같은 전환의 central RUNNING + fleet MODE_SWITCHED를 둘 다 받았는지
#   8. finish_switch     전환 상태를 비움. 작업 재개는 하지 않음(관리자 [작업 시작])
from dataclasses import dataclass

# ---- 전환 단계 (전환 상태 phase 값) ----
PAUSING = "PAUSING"        # 2. 정지를 걸고 central 반영을 기다림
WAITING = "WAITING"        # 3. 진행 건이 끝나기를 기다림
ENTRY_CLOSE = "ENTRY_CLOSE"  # 4. [마감 자리] 진입 마감 (6회차에는 거치지 않음)
SWITCHING = "SWITCHING"    # 5. DB를 바꾸고 새 모드를 냄
EXIT_CLOSE = "EXIT_CLOSE"  # 6. [마감 자리] 해제 마감 (6회차에는 거치지 않음)
CONFIRMING = "CONFIRMING"  # 7. 완료 판정을 기다림


@dataclass(frozen=True)
class SwitchState:
    """진행 중인 전환 하나 (마감 설계 9-1 ①: 마감이 읽을 수 있는 곳에 두는 전환 상태).

    phase: 위 단계 값. from_mode · to_mode: NORMAL · TEST.
    run_mode_before: 전환을 시작할 때의 작업 모드(RUN · PAUSE). 마감 C-1c의 run_mode_before와 같은 뜻이다.
        6회차에는 끝난 뒤 되돌리지 않는다(관리자 [작업 시작], RQ-F7 6번 · 9-2). 기록과 화면용으로 둔다.
    account_id: 요청한 관리자. started_at: 시작 시각(monotonic 초, 60초 완료 판정용).
    """

    phase: str
    from_mode: str
    to_mode: str
    run_mode_before: str
    account_id: int
    started_at: float


def current_switch():
    """지금 진행 중인 전환 상태를 돌려준다. 없으면 None. (마감 설계 9-1 ①)

    의사 코드:
        return 브리지가 들고 있는 전환 상태 (없으면 None)

    - 읽는 쪽: [마감 자리] 마감 시작(C-13)은 이 값이 None이 아니면 거절한다. 반대로 begin_switch는 마감 중이면
      거절한다. 거절 코드는 그때 명세에 먼저 적는다(IR-91).
    - 웹 work_state의 "전환 중" 표시와 [작업 시작] 끄기(RQ-F7 6번)도 이 값을 읽는다.
    - 둘 자리(브리지 프로세스 안 · DB)는 C-15 나머지 구현 때 정한다. DB에 두면 스키마가 바뀌므로 7회차 DB 층
      고침(마감 설계 9-4)과 함께 본다. 브리지가 다시 켜지면 전환 상태를 잃는지도 그때 적는다.
    """
    raise NotImplementedError("C-15 나머지: 전환 상태 자리")


def begin_switch(conn, to_mode: str, account_id: int):
    """1. 전환 요청을 받는다. 받으면 SwitchState(phase=PAUSING)를 남긴다.

    의사 코드:
        if to_mode가 NORMAL · TEST가 아님 → 거절
        if to_mode == 지금 모드 → 거절 (같은 모드)
        if current_switch() is not None → 거절 (이미 전환 중)
        # [마감 자리 C-13] if 진행 중 마감이 있음(stock_close.status = 'IN_PROGRESS') → 거절
        run_mode_before = read_run_mode(conn)
        전환 상태 = SwitchState(PAUSING, 지금 모드, to_mode, run_mode_before, account_id, 지금)
        admin_action에 기록 한 줄 (action 값은 요청 이름과 함께 정함, U-05)

    - 요청 경로 · 같은 키 처리(IR-50)는 U-05가 정해지면 붙인다. 로드맵 U-05의 권장안은 관리 명령
      (POST /api/admin/commands/{command})에 넣는 것이지만 **아직 정하지 않았다(U-05 열림)**. 정해진 것으로 읽지 않는다.
    """
    raise NotImplementedError("C-15 나머지: 전환 요청 받기")


def pause_for_switch(conn, account_id: int):
    """2. 전환이 스스로 서비스 정지를 건다. (마감 C-1a (가)와 같은 꼴)

    의사 코드:
        run_state를 PAUSE로 쓰고 admin_action SERVICE_PAUSE 한 줄(payload.via = 전환)
            (run_mode.set_run_mode의 쓰기 부분을 바깥 트랜잭션에서 부를 수 있게 나눠 씀)
        RunModeSender를 깨워 central에 바로 보냄
        phase = WAITING
    """
    raise NotImplementedError("C-15 나머지: 정지 걸기")


def switch_waiting(conn, central_view: str, applied: bool):
    """3. 아직 기다려야 하는 운반 건 목록을 돌려준다. 빈 목록이면 다음 단계로 간다.

    의사 코드:
        waiting = [b for b in blocking_trips(conn) if not b.reassign_wait]
            # 재배정 대기는 진행 건에서 뺀다(U-12 정함 2026-12-08). 옛 DB에 남고, 돌아오면 목록으로 되살린다
        정지 반영 = applied and central_view == "RUNNING"
            # applied = RunModeSync.is_applied(지금 boot_id, "PAUSE").
            # is_applied만으로는 central이 정지 주문판을 냈다는 뜻이 아니다. SYNCING에서도 반영되기 때문이다.
            # 같은 boot_id의 RUNNING이 함께여야 한다(C-15 앞부분 설계 3장)
        if waiting이 비고 정지 반영 → phase = SWITCHING (6회차) 또는 ENTRY_CLOSE (7회차, 아래 자리)
        return waiting

    - 화면 "진행 주문 n건 대기"는 len(waiting)과 각 건의 상태 · 사유(HELD 사유 등)를 보여 준다.
    - LATE_REPORT로 남은 HELD 건(Q-29)도 waiting에 남아 전환을 막는다. 화면에서 그 건과 사유를 보여 주고,
      정리 방법은 7회차 마감 전에 Q-29에서 정한다.
    - 시간 제한은 없다. 끝내려면 관리자가 전환을 취소한다(취소 절차는 C-15 나머지에서 정함).
    """
    raise NotImplementedError("C-15 나머지: 진행 건 기다리기")


def entry_close_slot(conn):
    """4. [마감 자리 C-13] 떠나는 DB의 진입 마감. 6회차에는 이 단계를 거치지 않는다(9-2).

    의사 코드 (7회차):
        if 정상 → 시험:
            정상 DB에서 TEST_ENTRY 마감을 시작 · 확정한다(stock_close.close_kind = 'TEST_ENTRY')
            그 실사 수량으로 시험 DB 재고를 만든다([DB] 5절)
        phase = SWITCHING

    - 6회차 한계(9-2): 시험 진입 전 정상 DB 재고와 실물이 어긋나도 사람이 맞춘다. 시험 DB 재고는 시험 DB를 만들 때 넣는다.
    """
    raise NotImplementedError("C-13: 진입 마감 자리")


def switch_database(to_mode: str):
    """5. DB를 바꾸고 새 모드를 낸다. phase = CONFIRMING (7회차에는 해제 마감 자리를 거침)

    의사 코드:
        브리지 DB 풀을 to_mode의 DB로 바꾼다(지금은 켤 때 매개변수 mode와 DSN으로 한 번 정함)
        /system/mode에 to_mode를 낸다
            → central은 SYNCING으로 돌아가 목록을 다시 받고(C-15 나머지), 작업 모드는 새 DB의 run_state로 보낸다
            → fleet은 배정을 닫고 주문 코어를 비운 뒤 새 boot_id로 Hello를 다시 한다(RQ-F7 2 · 3번, 새 세대 번호)
        이번 전환을 가릴 기준 시각을 남긴다(F-20: 새 /system/mode 직전 몇 초 안의 SYNCING도 이번 것으로 셈)

    - 새 DB의 작업 모드를 무엇으로 시작할지(정지로 맞출지)는 C-15 나머지 설계에서 확인한다.
    """
    raise NotImplementedError("C-15 나머지: DB 바꾸기 · 모드 내기")


def exit_close_slot(conn):
    """6. [마감 자리 C-13] 시험 → 정상으로 돌아올 때의 해제 마감. 6회차에는 거치지 않는다(9-2).

    의사 코드 (7회차):
        if 시험 → 정상:
            정상 DB를 OPS_RESUME 마감 진행 중(배정 보류)으로 켠다(stock_close.close_kind = 'OPS_RESUME')
            실사 · 확정은 마감 절차가 이어 받는다
        phase = CONFIRMING

    - 6회차 한계(9-2): 시험 모드를 풀면 정상 운영이 배정 보류 없이 켜진다. 시험 중 실물이 바뀌었으면 사람이 확인한 뒤
      [작업 시작]을 누른다.
    """
    raise NotImplementedError("C-13: 해제 마감 자리")


def switch_completed(central_state_after_switch: str | None, mode_switched_epoch: int | None,
                     hello_epoch: int | None) -> bool:
    """7. 전환 완료 판정 (RQ-F7 6번). 둘 다 받으면 True.

    의사 코드:
        central_ok = 이번 전환 뒤 SYNCING을 거친 central이 RUNNING임 (F-20)
        fleet_ok = /bridge/report_event로 받은 MODE_SWITCHED(INFO) detail의 epoch == 새 Hello에서 준 세대 번호
                   (detail은 "mode=TEST epoch=5 open_trips=3 offline=pode2"처럼 키=값)

    - MODE_SWITCHED는 ReportEvent로 받는다(받을 때까지 fleet이 다시 보냄). /central/events는 기록용이라(명세 3.5,
      IR-11 · IR-55) 이 판정에 쓰지 않는다(사용자 결정 2026-12-11). fleet_events.apply_event가 받는 자리다.
        return central_ok and fleet_ok

    - 60초 안에 빠진 것이 있으면 화면에 무엇이 빠졌는지 보인다. MODE_SWITCH_INCOMPLETE(WARN)는 알림으로 보인다.
    - 그 전까지 관리자 화면은 [작업 시작]을 꺼 둔다.
    """
    raise NotImplementedError("C-15 나머지: 완료 판정")


def finish_switch():
    """8. 전환을 끝낸다.

    의사 코드:
        전환 상태 = None
        작업 모드를 이 절차가 RUN으로 바꾸지 않는다: 관리자가 확인한 뒤 [작업 시작]을 누른다
            (RQ-F7 6번 · 마감 설계 9-2). run_mode_before는 기록에만 쓴다.
            (새 DB가 어떤 작업 모드로 시작하는지는 5단계 switch_database에서 확인한다)
    """
    raise NotImplementedError("C-15 나머지: 전환 끝내기")
