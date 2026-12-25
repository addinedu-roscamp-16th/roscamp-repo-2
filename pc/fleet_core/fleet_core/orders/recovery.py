# ---- 로봇에서 떨어진 보류와 복구 (C-01 ② · C-02) ----
"""주문 코어의 복구 쪽 몫. OrderOrchestrator가 OrderRecovery를 물려받는다.

로봇에서 떨어진 보류(설계 5-1): 주문이 Pode 기록(`rec.order`)에 묶여 있지 않은 보류다. 치움 ·
격리가 담은 것이 있는 주문을 Pode에서 떼며 만든 `ROBOT_FAULT` 보류와, 재시작 · 모드 전환 뒤
되살린 보류가 있다. 떼어 낸 뒤에도 끝 보고를 수량으로 만들 수 있게 품목별 수를 `_DetachedHold`로
둔다(`OrderOrchestrator._detached`). 로봇에 묶인 보류는 지금처럼 `_holds[oid] = (robot, reason)`다.
흐름은 같은 폴더의 pseudocode.md에 있다.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from fleet_core.common.commands import (
    FORCE_UNKNOWN_ORDER,
    FORCED_PARTIAL,
    HELD,
    HOLD_ESTOP,
    PARTIAL,
    REJECT_ORDER_STATE,
    SHIPPED,
    TRIP_FILLING_PAUSE,
    TRIP_RECEIVED,
    ArmDropCmd,
    ArmResetCmd,
    EventOut,
    ReleaseCmd,
    ReportOrderCmd,
)

# 브리지 ReportTrip 답 가운데 보고가 DB에 들어간 것(DUPLICATE는 답을 잃고 다시 보낸 경우). 설계 5-1
_TAKEN = ("APPLIED", "DUPLICATE")
# RL 세우기 건의 보고 robot과 RL 보류(`_DetachedHold.robot`)의 이름: 출고 팔(RL 계획 2)
RL_ARM = "arm_ship"


@dataclass
class _DetachedHold:
    """로봇에서 떨어진 보류 한 건(설계 5-1). 주문 id는 `_detached`의 열쇠다."""
    robot: str                 # 원래 Pode(없으면 ""). 보고의 robot과 확인 대기 대상에만 씀
    reason: str                # 보류 사유(ROBOT_FAULT, 되살린 것은 목록의 reason 그대로)
    items: dict[str, int]
    placed: dict[str, int]
    missing: dict[str, int]    # 확정된 뺀 수([보충 불가])
    uncertain: dict[str, int] = field(default_factory=dict)
    pending: str = ""          # 버튼이 낸 보고의 상태(SHIPPED · PARTIAL · RECEIVED), 답을 기다리는 동안


def _count(placed, *more) -> int:
    """모든 dict의 값 합. 담은 수 판단은 늘 `_count(placed, progress, uncertain)`로 센다(설계 5-1)."""
    return sum(sum(d.values()) for d in (placed, *more))


class OrderRecovery:
    """OrderOrchestrator의 복구 쪽 입력을 모으는 믹스인.

    쓰는 OrderOrchestrator 칸: `_detached` · `_revived` · `_final` · `_carry_missing` · `_holds` ·
    `_parked` · `_lost` · `_last_final` · `_board` · `_robots` · `_out` · `shipped`, 함수
    `_remaining_of` · `_report_received` · `_match_calls`, RL 세우기 `_stand` · `_stand_items` ·
    `_stand_paused`.
    """

    # ---- 재시작 · 모드 전환 복구 입력 (설계 4-1, 5-2 2 · 3번) ----
    def on_recover(self, board_ids, trips) -> None:
        """재시작 · 모드 전환 뒤 브리지 열린 운반 건 목록으로 주문 쪽 기록을 되살린다(설계 5-2 2번).

        board_ids: 판정용 주문판의 주문 id(frozenset). trips: OpenTripIn 묶음.
        HELD는 사유와 상관없이 되살린 보류(`_detached` + `_revived`, Pode 기록에 묶지 않음),
        로봇 없는 FILLING_PAUSE는 재배정 대기(`_parked` + `_revived`), RECEIVED는 뺀 수만 이어 간다.
        그 밖은 브리지 Hello가 바꿨어야 하므로 WARN만 낸다. 버튼 보고의 답을 기다리는 보류(pending)는
        덮어쓰지 않는다(답이 와야 풀림). F-1: board_ids에 있고 trips에 없는 id는 끝난 것으로 본다.
        낼 수 있는 출력: EventOut(WARN, INPUT_REJECTED), DispatchCmd, CancelDispatchCmd(_match_calls).
        """
        from fleet_core.orders.orchestrator import _Bound  # orchestrator가 이 모듈을 가져다 씀

        for t in trips:
            tid = t.trip_id
            old = self._detached.get(tid)
            if old is not None and old.pending:
                self._out.append(EventOut(
                    "WARN", "INPUT_REJECTED",
                    f"recover: {tid} {t.status} skipped, its {old.pending} report waits for an answer",
                    t.robot_id, tid))
                continue
            if t.status == HELD:
                self._detached[tid] = _DetachedHold(t.robot_id, t.reason, dict(t.items),
                                                    dict(t.placed), dict(t.missing))
                self._revived.add(tid)
            elif t.status == TRIP_FILLING_PAUSE and t.robot_id == "":
                self._parked[tid] = _Bound(tid, dict(t.items), dict(t.placed), dict(t.missing),
                                           {}, False)
                self._revived.add(tid)
            elif t.status == TRIP_RECEIVED:
                if t.missing:
                    self._carry_missing[tid] = dict(t.missing)
            else:
                self._out.append(EventOut(
                    "WARN", "INPUT_REJECTED",
                    f"recover: {tid} {t.status} skipped, the bridge should have changed it",
                    t.robot_id, tid))
        # F-1: 판정용 주문판에 있고 목록에 없으면 이미 끝난 건. 주문판에 없던 id는 새 주문이라 두지 않음
        self._final |= set(board_ids) - {t.trip_id for t in trips}
        self._match_calls()

    def on_reset(self) -> None:
        """모드 전환 리셋(설계 5-2 3번). 주문 쪽 기록을 비우고 Pode 기록은 둔다.

        로봇마다 묶인 주문 · held · asked · 정지 표시(estop_caught)를 비우고 담는 중(FILLING)이면 쉼으로
        돌린다. basket · bound · SWAPPING · outbound_goal · `_manual` · `_board`는 둔다. 새 DB 목록은
        뒤이은 on_recover가 다시 채운다.
        팔 작업도 버린다(최종 리뷰 I1). 로봇마다:
        - 담기를 묻는 중 · 일시 중지 · [복구] 대기(asked fill · paused · resume_wait): ArmDropCmd로 팔 목표를
          취소하고 그 늦은 결과를 버리게 한다. 리셋 뒤에는 그 담기 결과를 받을 주문이 없다.
        - 위 로봇과 held · FILLING이던 로봇: ArmResetCmd로 팔 쪽 막힘 · 재시도 수 · 교환 고장 표시
          (swap_failed)를 지운다. 안 지우면 되살린 뒤의 새 담기가 끝없이 ArmDeclined로 거절된다.
          swap_failed가 지워지는 것은 [강제 출고]의 교환 고장 갈래와 같다. 그래서 교환 실패로 보류됐던
          Pode는 리셋 뒤 팔이 교환을 다시 시도한다.
        - 교환 중(asked swap): asked를 그대로 두어 교환 결과를 기다린다. 지우고 다시 물으면 팔이 이미
          교환 중이라 ArmDeclined가 되풀이된다.
        RL 세우기도 비운다(작업 · 다시 보내기 · 멈춘 건, 바구니는 "모름"). 리셋 전 작업의 늦은 결과는
        시도 번호가 달라 버려진다.
        낼 수 있는 출력: ArmDropCmd, ArmResetCmd, DispatchCmd, CancelDispatchCmd(_match_calls).
        """
        from fleet_core.orders.orchestrator import ASK_SWAP, FILLING

        self._holds.clear()
        self._detached.clear()
        self._revived.clear()
        self._parked.clear()
        self._final.clear()
        self._last_final.clear()
        self._carry_missing.clear()
        self._lost.clear()
        self._stand.reset()
        self._stand_items.clear()
        self._stand_paused.clear()
        for robot, rec in self._robots.items():
            drop = rec.asked not in ("", ASK_SWAP)
            if drop:
                b = rec.order
                self._out.append(ArmDropCmd(robot, False, b.order_id if b else "", rec.bound))
            if drop or rec.held or rec.stage == FILLING:
                self._out.append(ArmResetCmd(robot))
            rec.order = None
            rec.held = ""
            rec.estop_caught = False  # 정지 판단은 리셋 전에 끝난다(ES-04)
            if rec.asked != ASK_SWAP:
                rec.asked = ""
            if rec.stage == FILLING:
                rec.stage = ""
        self._match_calls()

    def _like_revived(self, order_id: str) -> bool:
        """되살린 보류처럼 다루는 떨어진 보류인지: 되살린 보류(`_revived`)거나 ESTOP 보류(R2-09)거나
        RL 보류(robot `RL_ARM`, RL 계획 2).

        쓰는 곳은 셋뿐이다: `has_revived_hold`, `_detached_applied`의 LATE_REPORT 규칙(보류 유지),
        `on_order_board`의 정리 제외(keep). 그 밖에 `_revived`를 보는 곳은 되살린 보류만의 규칙이다.
        RL 보류를 넣는 까닭: 답이 승인되기 전에 풀거나 주문판이 한 번 비어 와서 지우면, 브리지 DB는 아직
        보류인데 다음 RL 건(S-7)이나 같은 건이 출고 팔에 다시 실린다. `has_revived_hold`는 Pode 이름으로만
        불리므로 RL 보류(robot `RL_ARM`)에는 영향이 없다.
        """
        h = self._detached.get(order_id)
        return order_id in self._revived or (h is not None and h.reason == HOLD_ESTOP) or (
            h is not None and h.robot == RL_ARM)

    def has_revived_hold(self, robot: str) -> bool:
        """robot이 원래 Pode인 되살린 보류 · ESTOP 보류가 남아 있는지(조회, 기록하지 않음). [다시 투입] 검사용.

        정지에 걸려 아직 판단 전(팔 답을 기다리며 주문이 묶임)인 로봇도 참이다. 판단 전에 다시 넣으면
        묶인 주문이 보고 없이 버려지므로 판단(ESTOP 보류)을 기다리게 한다(ES-04).
        """
        rec = self._robots.get(robot)
        # 판단 전의 뜻은 주문 코어의 _undecided와 같다: 주문 없는 교환 · 담기 답을 기다려도 판단 전
        # (TT-120 검토 3-2). 다시 넣으면 늦은 팔 답이 보통 길로 가 ARM_FAULT가 되거나 바구니를 덮는다
        if rec is not None and self._undecided(rec):
            return True
        return any(h.robot == robot for tid, h in self._detached.items() if self._like_revived(tid))

    def on_basket_checked(self, robot: str, basket: str) -> None:
        """확인 대기 Pode의 [다시 투입]에서 관리자가 확인한 바구니(설계 5-5 6번).

        아는 로봇이고 basket이 EMPTY · NONE이면 기록한다. 그 밖은 무시(매니저가 먼저 거절).
        NONE이면 다음 step이 빈 바구니를 받으러 간다.
        낼 수 있는 출력: ReleaseCmd. 확인 대기(`_checking`)였고 주문 쪽 일이 없으며 바구니가 EMPTY인
        Pode는 스테이션 붙잡기를 푼다. 작업대 · 출고대에서 정지 판단(`_judge_estop`)을 받은 Pode는 교통 층이
        그 자리에 붙잡아 두므로, 풀지 않으면 [다시 투입](EMPTY) 뒤에도 새 호출을 받지 못하고 도크를 막는다
        (ES-09). NONE이면 풀지 않는다: 다음 step의 빈 바구니 받기(이름을 댄 출고 호출)가 붙잡기를 풀고,
        출고대에 선 채라면 도크를 떠났다 다시 들어오지 않고 그 자리에서 교환한다.
        """
        from fleet_core.orders.orchestrator import EMPTY, NONE

        rec = self._robots.get(robot)
        if rec is not None and basket in (EMPTY, NONE):
            rec.basket = basket
            rec.estop_caught = False  # 관리자가 확인한 Pode는 정지 판단을 마침(ES-04)
            checking = robot in self._checking
            self._checking.discard(robot)  # 확인이 끝났으니 빈 바구니도 받으러 갈 수 있다(ES-09)
            idle = (rec.order is None and rec.stage == "" and rec.outbound_goal is None
                    and not rec.asked and robot not in self._manual)
            if checking and idle and basket == EMPTY:
                self._out.append(ReleaseCmd(robot))

    # ---- 떨어진 보류의 버튼 (설계 5-1 표, 5-2 4 · 9번) ----
    def _detached_command(self, command: str, trip_id: str) -> tuple[bool, str, str]:
        """떨어진 보류(`_detached`)에 온 관리자 버튼. command는 force_ship · force_partial · requeue_trip.

        보고만 낸다: Pode · 팔 명령(`_finish_fill` · `_start_outbound` · ArmResetCmd · ReleaseCmd ·
        DispatchCmd)은 내지 않는다(설계 5-1). 주문 코어는 보류 직전 상태를 모르므로 담은 수(담은 수 +
        uncertain)만 본다(4-2). 단 ESTOP 보류는 확정된 담은 수(placed)만 센다(R2-09). 그래서 담은
        수가 0인 ESTOP 보류의 force_ship은 "담은 것이 없음"으로 거절된다(Q6 결정 12-17).
        보고의 답이 오기 전(`pending`)에는 다시 받지 않는다.
        돌려주는 값: (받아들였는지, 거절 코드, 까닭). 낼 수 있는 출력: ReportOrderCmd, ReportTripCmd.
        """
        h = self._detached[trip_id]
        if h.pending:
            return False, REJECT_ORDER_STATE, f"{trip_id}: {h.pending} 보고의 답을 기다리는 중"
        # ESTOP 보류는 확정된 담은 수만 센다(R2-09). 그 밖은 uncertain까지 센다(4-2)
        n = _count(h.placed) if h.reason == HOLD_ESTOP else _count(h.placed, h.uncertain)
        if command == "requeue_trip":
            if n:
                return False, REJECT_ORDER_STATE, f"{trip_id}: 담은 것이 있어 접수됨으로 되돌리지 않음"
            self._report_received(trip_id, h.missing)
            h.pending = TRIP_RECEIVED
            return True, "", ""
        if not n:
            return False, REJECT_ORDER_STATE, f"{trip_id}: 담은 것이 없음"
        rest = self._remaining_of(h.items, h.placed)
        if command == "force_partial":
            status, end_reason = PARTIAL, FORCED_PARTIAL
        else:
            status, end_reason = (PARTIAL if rest else SHIPPED), ""
        self._out.append(ReportOrderCmd(trip_id, h.robot, status, dict(h.placed), rest, command,
                                        end_reason=end_reason))
        h.pending = status
        return True, "", ""

    def _requeue_unknown(self, trip_id: str) -> tuple[bool, str, str]:
        """`_detached`에 없는 건의 requeue_trip 거절. 주문 코어가 아는 건이면 ORDER_STATE."""
        known = (trip_id in self._holds or trip_id in self._parked
                 or any(o.order_id == trip_id for o in self._board)
                 or any(r.order is not None and r.order.order_id == trip_id
                        for r in self._robots.values()))
        if known:
            return False, REJECT_ORDER_STATE, f"{trip_id}: 로봇에서 떨어진 보류가 아님"
        return False, FORCE_UNKNOWN_ORDER, f"{trip_id}: 모르는 주문"

    def _detached_applied(self, order_id: str, result: str) -> bool:
        """버튼이 낸 보고의 답(설계 5-1 "풀리는 때", 5-2 6번). 기다리던 보고면 처리하고 True.

        되살린 보류(`_revived`)와 ESTOP 보류(`_like_revived`, R2-09)는 APPLIED · DUPLICATE일 때만 풀고,
        그 밖(LATE_REPORT · 빈 값)이면 보류를 두고 다시 누를 수 있게 한다(`_final`에 넣지 않음).
        치움 · 격리 보류는 어느 답이든 푼다.
        낼 수 있는 출력: DispatchCmd, CancelDispatchCmd(_match_calls).
        """
        h = self._detached.get(order_id)
        if h is None or not h.pending:
            return False
        if self._like_revived(order_id) and result not in _TAKEN:
            h.pending = ""
            return True
        del self._detached[order_id]
        self._revived.discard(order_id)
        if h.pending == TRIP_RECEIVED:
            # 다시 묶일 때 확정된 뺀 수를 이어 간다(_bind가 꺼냄)
            if h.missing:
                self._carry_missing[order_id] = dict(h.missing)
        else:
            self._final.add(order_id)
            if h.pending in (SHIPPED, PARTIAL):
                self.shipped += 1
        self._match_calls()
        return True
