# ---- 팔 작업(채우기, 교환) 실행과 재시도, 시간 초과 처리 ----
from __future__ import annotations

from dataclasses import dataclass, field

from fleet_core.arm.fill_outcome import ABORT, HOLD, PAUSE, RETRY, next_after_fill
from fleet_core.common.commands import (
    FILL,
    REJECT_NOT_READY,
    REJECT_UNKNOWN_TARGET,
    RESULT_ESTOP,
    RESUME_REFILL,
    RESUME_SET_PAUSE_OFF,
    SWAP,
    ArmDeclined,
    ArmDropCmd,
    ArmFailedCmd,
    ArmFault,
    ArmFillCmd,
    ArmFillPaused,
    ArmFillPlaced,
    ArmFillProgress,
    ArmFillResult,
    ArmFillResumed,
    ArmLate,
    ArmLost,
    ArmResetCmd,
    ArmStationBlocked,
    ArmStopCmd,
    ArmSwapCmd,
    ArmSwapResult,
    CancelCmd,
    EventOut,
    FillCmd,
    SwapCmd,
)

# ---- 작업 상수와 작업, 로봇 기록 ----
STOP = "STOP"
CANCELED = "CANCELED"
ARM_ERROR = "ERROR"
ARM_PAUSED = "PAUSED"

_CODES = {FILL: ("FILL_RETRY", "FILL_FAILED"), SWAP: ("SWAP_RETRY", "SWAP_FAILED")}


@dataclass
class _Job:
    server: str
    goal_id: int
    kind: str
    sent_at: float
    canceled_at: float | None = None
    timed_out: bool = False
    order_id: str = ""
    items: dict[str, int] = field(default_factory=dict)
    placed_total: int = 0  # 마지막 feedback의 담은 수
    placed: dict[str, int] = field(default_factory=dict)  # 마지막 feedback의 종류별 담은 수 (목표로 자름)
    warned: set[str] = field(default_factory=set)  # 이 목표에서 낸 경고 코드 (목표마다 한 번)
    phases: dict[str, str] = field(default_factory=dict)  # 팔 -> 마지막 진행 단계
    unlocked_holding: str = ""  # 쥔 채 락이 풀린 팔: 목표가 끝나면 보류
    paused_s: float = 0.0  # 작업대 팔이 PAUSED였던 누적 시간 (담기 시간 초과에서 뺌)
    paused_since: float | None = None
    held: bool = False  # 노드가 팔의 모드 보고를 기다리며 아직 보내지 않음: 시간 초과를 세지 않는다 (RQ-F2)


# 목표 items 앞에서부터 n개
def first_items(items: dict[str, int], n: int) -> dict[str, int]:
    out = {}
    for item, count in items.items():
        take = min(count, n)
        if take <= 0:
            break
        out[item] = take
        n -= take
    return out


@dataclass
class _Robot:
    name: str
    job: _Job | None = None
    retry_at: float = 0.0
    attempts: int = 0
    last: tuple[_Job, str] | None = None
    blocked: str = ""  # 담기 일시 중지 · 보류 뒤 주문 쪽이 초기화할 때까지 새 목표를 막는 사유
    swap_failed: bool = False  # 교환이 ArmFault(SWAP)로 끝남. 리셋까지 남음
    manual: bool = False  # 수동 출고 중: 새 교환 없음, 교환 결과는 버림 (RQ-F8)
    lost_swap: tuple[str, int] | None = None  # 결과 없이 놓은 교환 목표 (서버, 번호)


# ---- ArmJobs 생성과 실행 모드 처리 ----
class ArmJobs:
    def __init__(self, stations, params, robots, clock, next_goal_id=None):
        self.params = params
        self._stations = stations
        self._clock = clock
        self._next_goal_id = next_goal_id or self._own_goal_id
        self._goal_seq = 0
        self._robots = {name: _Robot(name) for name in robots}
        self._out: list = []
        self._run_mode: str | None = None
        self._cleared_jobs: dict[str, tuple[int, float]] = {}
        # 팔 이름 -> 그 팔이 일하는 스테이션 서버, ERROR를 보고 있는 팔
        self._server_of = {arm: s.server for s in stations.values() for arm in s.arms}
        self._arm_errors: set[str] = set()
        self._arm_paused: set[str] = set()
        self._arm_unlocked: set[str] = set()  # 락이 풀렸다고 보고한 팔
        # 상태가 끊긴 팔, 팔별 boot_id · 쥐고 있음, 작업대 막힘 사유, 재시작으로 버린 목표
        self._arm_unknown: set[str] = set()
        self._arm_mode_off: set[str] = set()  # 시스템 모드와 다른 모드를 보고한 팔 (D-14 ③)
        self._boot: dict[str, str] = {}
        self._holding: dict[str, bool] = {}
        self._held_goal: dict[str, int] = {}  # 팔 -> holding=true를 마지막으로 본 담기 목표
        self._station_block: dict[str, str] = {}
        self._dropped_goals: set[int] = set()
        # 팔 재시작으로 목표가 사라진 작업대 서버 -> 그 담기를 하던 로봇 ([복구] 대기)
        self._resume_wait: dict[str, str] = {}

    # 서비스 정지(PAUSE) 때 팔에는 신호 없음. 담기를 시작한 운반 건은 끝까지
    def on_run_mode(self, run_mode) -> None:
        if run_mode == STOP and self._run_mode != STOP:
            for r in self._robots.values():
                if r.job and r.job.canceled_at is None:
                    self._cancel(r)
        self._run_mode = run_mode

    # ---- 팔 결과 보고 받기 ----
    def on_fill_result(self, goal_id, success, placed, missing, reason="",
                       placed_confirmed=None, uncertain=None) -> None:
        if goal_id in self._dropped_goals:
            self._dropped_goals.discard(goal_id)
            self._event("WARN", "ARM_LATE_RESULT",
                        f"goal {goal_id} reported placed {placed} after the arm restarted: "
                        "dropped, the trip goes on from the last feedback")
            return
        self._forget_cleared_job(goal_id)
        r = self._unexpired_owner(goal_id, FILL)
        if r is None:
            self._out.append(ArmLate(goal_id, FILL, placed=placed,
                                     uncertain=dict(uncertain) if uncertain else None))
            self._update_stations()
            return
        job = r.job
        r.last, r.job = (job, reason), None
        # 확인된 수를 안 주면 placed가 확인된 수다(0.6 호환)
        confirmed = placed if placed_confirmed is None else placed_confirmed
        self._out.append(ArmFillResult(r.name, success, placed, reason, dict(missing),
                                       dict(confirmed), dict(uncertain or {}),
                                       held=bool(job.unlocked_holding)))
        if reason == RESULT_ESTOP:
            # 비상정지로 멈춘 담기: 고장도 재시도도 아니다. 주문 쪽이 보류로 돌린다 (ES-09)
            r.last = None
            self._update_stations()
            return
        uncertain = dict(uncertain or {})
        if not success or job.unlocked_holding or any(c > 0 for c in uncertain.values()):
            self._judge_fill(r, job, reason, uncertain)
        self._update_stations()

    def on_swap_result(self, goal_id, success, took_full, put_empty_done, reason="") -> None:
        self._forget_cleared_job(goal_id)
        r = self._unexpired_owner(goal_id, SWAP)
        for lost in self._robots.values():
            if lost.lost_swap and lost.lost_swap[1] == goal_id:
                lost.lost_swap = None  # 놓은 목표가 끝났다
        if r is None:
            self._out.append(ArmLate(goal_id, SWAP, took_full=took_full,
                                     put_empty_done=put_empty_done))
            return
        if r.manual:
            # 수동 출고 중: 끝난 주문 · 새 배정의 바구니를 덮어쓰지 않게 주문 쪽에 넘기지 않는다
            r.job = r.last = None
            self._event("WARN", "ARM_LATE_RESULT",
                        f"goal {goal_id} swap result (took_full {took_full}, put_empty_done "
                        f"{put_empty_done}, {reason or 'no reason'}) during manual ship: dropped",
                        r.name)
            return
        r.last, r.job = (r.job, reason), None
        self._out.append(ArmSwapResult(r.name, took_full, put_empty_done, reason))

    # ---- 팔 상태: ERROR로 바뀔 때만 한 번 반응한다 ----
    # ---- 팔 상태 끊김: 상태 모름, 그 작업대 배차를 막음 (팔 관제 합의 ⑥, 담기는 그대로) ----
    def on_arm_state_lost(self, arm) -> None:
        if arm not in self._server_of or arm in self._arm_unknown:
            return
        self._arm_unknown.add(arm)
        self._event("WARN", "ARM_STATE_LOST",
                    f"{arm} state unknown: no state within the comm timeout, dispatch blocked", arm)
        self._update_stations()

    # ---- 팔 모드가 시스템 모드와 다름: 그 작업대 배차를 막음 (D-14 ③ · ④, 담기는 그대로) ----
    def on_arm_mode_blocked(self, arm, blocked, detail="") -> None:
        if arm not in self._server_of or (arm in self._arm_mode_off) == blocked:
            return
        if blocked:
            self._arm_mode_off.add(arm)
            self._event("WARN", "ROBOT_MODE_MISMATCH",
                        f"{detail}; no new trips until it matches", arm)
        else:
            self._arm_mode_off.discard(arm)
            self._event("INFO", "ROBOT_MODE_MATCHED", "takes new trips again", arm)
        self._update_stations()

    # ---- 담기 진행: 종류별 담은 수가 바뀌면 진행 보고 (팔 관제 합의 ⑫, contract 1.5) ----
    #   placed: 이 목표에서 두 팔이 담은 종류별 누적 (Phody가 셈, 0인 종류는 빠짐, 합 = placed_total)
    #   - 값이 있음: 그대로 쓰되 목표로 자름. 자른 것이 있거나 합이 placed_total과 다르면 WARN
    #   - {} (1.5 빌드인데 Phody가 아직 채우지 않음): 옛 방식으로 앞에서부터 채우고 WARN (합이 0이면 경고 없음)
    #     → Phody가 채우는 것을 함께 시험한 뒤 이 대체 경로는 지움 (계획 D2, 6회차)
    #   - None (옛 입력 기록 재생 · 4인자 호출): 옛 방식, 경고 없음
    #   옛 방식(goal items 앞 종류부터 placed_total만큼)은 담는 순서가 목표 순서와 다르면 틀린다.
    #   Phody는 팔에 가까운 것부터 담으므로(Phody 담당 답 K-S, 2026-12-04) {멘토스 2, 초코바 1}에서 초코바를 먼저 담으면
    #   "멘토스 1"로 잘못 기록하고, 재시작 뒤 [복구]가 담은 초코바를 다시 보낸다
    def on_fill_feedback(self, goal_id, arm, phase, placed_total, placed=None) -> None:
        r = self._job_owner(goal_id, FILL)
        if r is None:
            return
        job = r.job
        if phase:
            job.phases[arm] = phase
        job.placed_total = placed_total  # placed 값이 있으면 비교용, 없으면 first_items로 kept를 만듦
        if placed:
            # 목표에 없는 종류 · 요청 수 초과는 목표로 자르고 경고 (사용자 결정 D1)
            # 보류 대안(ERROR + 보류)은 계획 D1 참고
            kept = {item: min(count, placed[item]) for item, count in job.items.items()
                    if placed.get(item, 0) > 0}
            if kept != placed or sum(kept.values()) != placed_total:
                self._warn_once(job, "FILL_PLACED_ADJUSTED",
                                f"{job.server} goal {job.goal_id}: placed {placed} "
                                f"(total {placed_total}) clipped to {kept}", arm)
        else:
            kept = first_items(job.items, placed_total)
            if placed is not None and placed_total > 0:
                self._warn_once(job, "FILL_PLACED_KINDS_MISSING",
                                f"{job.server} goal {job.goal_id}: no placed kinds, "
                                f"total {placed_total} filled in goal order {kept}", arm)
        # 값이 바뀔 때만 보고한다(phase만 바뀐 feedback은 보고 없음).
        # 주문 코어는 ArmFillProgress를 더하지 않고 덮어쓰므로 누적 값을 그대로 넘긴다
        if kept != job.placed:
            job.placed = kept
            self._out.append(ArmFillProgress(r.name, dict(kept)))

    # ---- 같은 경고는 목표마다 한 번만: feedback은 담을 때마다 오므로 그대로 내면 사건 로그가 넘친다 ----
    def _warn_once(self, job, code, detail, arm) -> None:
        if code not in job.warned:
            job.warned.add(code)
            self._event("WARN", code, detail, arm)

    # ---- 관리자 [복구] (팔 관제 합의 ⑧ · ⑪) ----
    def on_resume_arm(self, target) -> tuple[str, str]:
        servers = set(self._server_of.values())
        server = target if target in servers else self._server_of.get(target)
        if server is None:
            return "", "NOT_FOUND"
        robot = self._resume_wait.pop(server, None)
        if robot is not None:
            # 재시작으로 사라진 목표: 주문 쪽이 남은 상품으로 새 목표를 다시 요청한다
            self._out.append(ArmFillResumed(robot))
            # 다시 켜진 팔이 PAUSED면 멈춤도 함께 푼다: 안 풀면 새 목표가 막힘(B-01)에 걸린다
            paused = self._paused_arms(server)
            note = f", {', '.join(paused)} PAUSED: set_pause(false) to both arms" if paused else ""
            self._event("INFO", "FILL_RESUMED",
                        f"{server} lost its goal in the restart: sending the rest as a new goal{note}",
                        robot)
            return (RESUME_SET_PAUSE_OFF if paused else RESUME_REFILL), ""
        r = self._fill_owner(server)
        if r is None:
            # 담기 없는 채우기 작업대의 PAUSED 팔도 푼다: 풀리면 막힘(B-01)도 풀린다 (1-3 ①)
            paused = self._paused_arms(server)
            if not paused:
                return "", "ORDER_STATE"
            self._event("INFO", "ARM_RESUMED",
                        f"{server}: no fill, {', '.join(paused)} PAUSED: "
                        "set_pause(false) to both arms", paused[0])
            return RESUME_SET_PAUSE_OFF, ""
        self._event("INFO", "FILL_RESUMED",
                    f"{server} goal {r.job.goal_id}: set_pause(false) to both arms", r.name)
        return RESUME_SET_PAUSE_OFF, ""

    # ---- 상태판 팔 줄: (진행 단계, 담는 운반 건) ----
    def arm_task(self, arm) -> tuple[str, str]:
        server = self._server_of.get(arm)
        r = next((r for r in self._robots.values() if r.job and r.job.server == server), None)
        if r is None:
            return "", ""
        return r.job.phases.get(arm, ""), r.job.order_id

    def on_arm_state(self, arm, state, detail="", holding=False, boot_id="", lock=True) -> None:
        server = self._server_of.get(arm)
        if server is None:
            return
        if arm in self._arm_unknown:
            self._arm_unknown.discard(arm)
            self._event("INFO", "ARM_STATE_BACK", f"{arm} state back: {state}", arm)
        before, held_before = self._boot.get(arm, ""), self._holding.get(arm, False)
        if boot_id:
            self._boot[arm] = boot_id
        self._holding[arm] = holding
        if lock:
            self._arm_unlocked.discard(arm)
        else:
            self._arm_unlocked.add(arm)
        # 직전 상태의 holding은 같은 담기 목표 안에서 본 것만 쓴다
        owner = self._fill_owner(server)
        goal = owner.job.goal_id if owner is not None else None
        held_in_goal = held_before and goal is not None and self._held_goal.get(arm) == goal
        if holding and goal is not None:
            self._held_goal[arm] = goal
        if before and boot_id and boot_id != before:
            self._on_arm_restart(arm, server, held_before)
        if state == ARM_PAUSED:
            self._arm_paused.add(arm)
        else:
            self._arm_paused.discard(arm)
        self._update_pause(server)
        if state == ARM_ERROR:
            self._on_arm_error(arm, server, detail, holding)
        else:
            self._arm_errors.discard(arm)
            # 그리퍼를 연 뒤의 상태만 받아도 같은 목표의 직전 상태에서 쥐고 있었으면 같다
            if not lock and (holding or held_in_goal):
                self._on_lock_released_holding(arm, server)
        self._update_stations()

    # ---- ERROR는 복구할 수 없는 고장: 하던 작업을 포기하고 보류 ----
    def _on_arm_error(self, arm, server, detail, holding) -> None:
        if arm in self._arm_errors:
            return
        self._arm_errors.add(arm)
        held = " holding an item" if holding else ""
        r = next((r for r in self._robots.values() if r.job and r.job.server == server), None)
        waiting = self._resume_wait.pop(server, None)
        if waiting is not None:
            # [복구]를 기다리던 담기: 담은 수는 이미 주문에 있다
            reason = f"{arm} ERROR {detail} while {server} waits for [복구]"
            self._out.append(ArmFault(waiting, FILL, server, reason))
            self._event("ERROR", "ARM_ERROR", f"{reason}{held}, {waiting} held", arm)
            return
        if r is None:
            self._event("ERROR", "ARM_ERROR",
                        f"{arm} ERROR {detail}{held}, no job running, dispatch blocked", arm)
            return
        if r.manual:
            # 수동 출고 중 취소한 교환: 결과 · 취소 확인이나 팔 재시작까지 기다린다
            self._event("ERROR", "ARM_ERROR",
                        f"{arm} ERROR {detail} during {server} goal {r.job.goal_id}{held}, "
                        "manual ship waits for its result", arm)
            return
        job, r.job = r.job, None
        self._note_lost(r, job)
        reason = f"{arm} ERROR {detail} during {server} goal {job.goal_id}"
        # 결과를 잃은 작업으로 남겨, 나중에 온 결과는 늦은 결과로 한 번만 처리된다
        self._out.append(ArmLost(r.name, job.goal_id, job.server, job.kind))
        self._fault(r, job.kind, job.server, reason)
        self._event("ERROR", "ARM_ERROR", f"{reason}{held}, {r.name} job given up", arm)

    # ---- 담기 중 쥔 채 락 해제: 담기는 PAUSED로 [복구]를 기다리고, 목표가 끝나면 보류 (팔 관제 합의 ⑤) ----
    def _on_lock_released_holding(self, arm, server) -> None:
        r = self._fill_owner(server)
        if r is None or r.job.unlocked_holding:
            return  # 취소를 기다리는 중이어도 표시해 결과가 오면 보류한다
        r.job.unlocked_holding = arm
        self._event("WARN", "ARM_LOCK_RELEASED",
                    f"{arm} lock released holding an item during {server} goal {r.job.goal_id}: "
                    "the fill waits for [복구], held when the goal ends", arm)

    # ---- 팔 재시작([초기화]): 담기는 [복구] 대기, 쥐고 있었으면 보류 (팔 관제 합의 ⑪) ----
    def _on_arm_restart(self, arm, server, held_before) -> None:
        # 재시작한 팔이나 같은 작업대의 다른 팔이 쥐고 있던 상품은 행방을 모른다
        for lost in self._robots.values():
            if lost.lost_swap and lost.lost_swap[0] == server:
                lost.lost_swap = None  # 재시작으로 놓은 목표도 사라졌다
        manual = next((r for r in self._robots.values()
                       if r.manual and r.job and r.job.server == server), None)
        if manual is not None:
            # 재시작으로 교환 목표가 사라졌다: 수동 출고 Pode를 풀 수 있다
            goal, manual.job = manual.job.goal_id, None
            self._event("WARN", "ARM_RESTARTED",
                        f"{arm} restarted during {server} goal {goal}: goal gone, "
                        "manual ship goes on", arm)
            return
        held = held_before or any(self._holding.get(a, False)
                                  for a in self._arms_of(server) if a != arm)
        waiting = self._resume_wait.get(server)
        if waiting is not None:
            if held:
                del self._resume_wait[server]
                reason = f"{arm} restarted holding an item while {server} waits for [복구]"
                self._out.append(ArmFault(waiting, FILL, server, reason))
                self._event("ERROR", "ARM_RESTARTED", f"{reason}, item unaccounted, held", arm)
            return
        r = self._fill_owner(server)
        if r is None or r.job.canceled_at is not None:
            self._event("INFO", "ARM_RESTARTED", f"{arm} restarted, no fill running", arm)
            return
        job, r.job, r.last = r.job, None, None
        held = held or bool(job.unlocked_holding)
        # 마지막 진행 보고와 같은 값(종류별). 이 값을 주문에 더하고 [복구]는 남은 것만 다시 보낸다
        placed = dict(job.placed)
        self._dropped_goals.add(job.goal_id)
        # 담은 수는 바로 주문에 더한다(치움 · 격리 · 고장에도 빠지지 않게)
        self._out.append(ArmFillPlaced(r.name, placed, held=held))
        if held:
            reason = (f"{arm} restarted holding an item during {server} goal {job.goal_id}, "
                      f"placed {placed}")
            self._out.append(ArmFault(r.name, FILL, job.server, reason))
            self._event("ERROR", "ARM_RESTARTED", f"{reason}, item unaccounted, held", arm)
            return
        self._resume_wait[server] = r.name
        self._event("WARN", "ARM_RESTARTED",
                    f"{arm} restarted during {server} goal {job.goal_id}, placed {placed}: "
                    "waits for [복구]", arm)

    # ---- 작업대 팔 하나라도 PAUSED인 동안 담기 시간을 멈추고, 벗어나면 이어 셈 ----
    def _update_pause(self, server) -> None:
        r = self._fill_owner(server)
        if r is None:
            return
        job, now = r.job, self._clock()
        paused = any(a in self._arm_paused for a in self._arms_of(server))
        if paused and job.paused_since is None:
            job.paused_since = now
        elif not paused and job.paused_since is not None:
            job.paused_s += now - job.paused_since
            job.paused_since = None

    def _arms_of(self, server) -> tuple[str, ...]:
        return tuple(a for a, s in self._server_of.items() if s == server)

    def _fill_owner(self, server) -> _Robot | None:
        return next((r for r in self._robots.values()
                     if r.job and r.job.kind == FILL and r.job.server == server), None)

    def _paused_arms(self, server) -> list[str]:
        # 채우기 작업대의 PAUSED 팔. 상태가 끊긴 팔은 마지막 보고가 PAUSED여도 지금 상태를 모르므로 뺀다
        return [a for s in self._stations.values() if s.action == FILL and s.server == server
                for a in s.arms if a in self._arm_paused and a not in self._arm_unknown]

    # ---- 팔이 ERROR · 상태 모름 · 모드 다름이면 그 작업대 배차 · 새 목표를 막음 (팔 관제 합의 ④ · ⑥, D-14 ③) ----
    # 담기가 없는 작업대의 PAUSED 팔도 막는다: 팔이 새 담기를 버린다. 담는 중 PAUSED는 [복구]를 기다림
    def _block_of(self, station) -> str:
        why = [f"{a} ERROR" for a in station.arms if a in self._arm_errors]
        why += [f"{a} state unknown" for a in station.arms if a in self._arm_unknown]
        why += [f"{a} MODE_MISMATCH" for a in station.arms if a in self._arm_mode_off]
        if self._fill_owner(station.server) is None:
            why += [f"{a} PAUSED" for a in station.arms if a in self._arm_paused]
        return ", ".join(why)

    def _update_stations(self) -> None:
        for s in self._stations.values():
            if s.action != FILL:
                continue
            why = self._block_of(s)
            if self._station_block.get(s.id, "") != why:
                self._station_block[s.id] = why
                self._out.append(ArmStationBlocked(s.id, why))

    # ---- 시간 초과 점검 ----
    def check_timeouts(self, now: float) -> None:
        for r in self._robots.values():
            job = r.job
            if not job or job.held or r.manual:
                continue  # 노드가 들고 있는 목표, 수동 출고 중 교환은 시간으로 끝내지 않는다
            limit = (self.params.fill_timeout_s if job.kind == FILL
                     else self.params.swap_timeout_by_arm.get(job.server,
                                                              self.params.swap_timeout_s))
            settle = self.params.robot_timeout_settle_s
            if job.canceled_at is None and self._run_time(job, now) > limit:
                # IR-62: 실패가 아니라 결과 모름. 작업과 로봇은 쥔 채 취소하고 결과를 기다린다
                self._cancel(r)
                job.timed_out = True
                self._event("WARN", "ROBOT_TIMEOUT",
                            f"{job.server} goal {job.goal_id} has no result after {limit:.0f} s: "
                            f"result unknown, canceled, settles within {settle:.0f} s", r.name)
                continue
            if self._expired(job, now):
                self._give_up(r, job)
        self._update_stations()

    # 보낸 뒤 흐른 시간에서 PAUSED였던 시간을 뺌
    def _run_time(self, job: _Job, now: float) -> float:
        paused = job.paused_s + (now - job.paused_since if job.paused_since is not None else 0.0)
        return now - job.sent_at - paused

    # ---- 취소한 작업의 기다림: 시간 초과는 robot_timeout_settle_s, 정지 취소는 arm_cancel_wait_s ----
    def _wait_of(self, job: _Job) -> float:
        p = self.params
        return p.robot_timeout_settle_s if job.timed_out else p.arm_cancel_wait_s

    def _expired(self, job: _Job, now: float) -> bool:
        return job.canceled_at is not None and now - job.canceled_at >= self._wait_of(job)

    def _give_up(self, r: _Robot, job: _Job) -> None:
        r.job = None
        self._note_lost(r, job)
        reason = f"{job.server} goal {job.goal_id} never reported"
        self._out.append(ArmLost(r.name, job.goal_id, job.server, job.kind))
        self._fault(r, job.kind, job.server, reason)
        self._event("ERROR", "ARM_NO_RESULT", f"{reason} within {self._wait_of(job):.0f} s",
                    r.name)

    # ---- 결과의 주인: 기다림이 이미 끝난 작업이면 먼저 포기하고, 결과는 늦은 것이 된다 ----
    def _unexpired_owner(self, goal_id: int, kind: str) -> _Robot | None:
        r = self._job_owner(goal_id, kind)
        if r is not None and not r.manual and self._expired(r.job, self._clock()):
            self._give_up(r, r.job)
            return None
        return r

    # ---- 팔 명령 처리 ----
    def on_command(self, command) -> None:
        r = self._robots.get(command.robot)
        if r is None:
            return
        match command:
            case ArmFillCmd():
                self._start(r, FILL, command)
            case ArmSwapCmd():
                self._start(r, SWAP, command)
            case ArmStopCmd():
                if r.job and r.job.canceled_at is None:
                    self._cancel(r)
            case ArmDropCmd():
                self._drop(r, command)
                self._forget_resume(r.name)
            case ArmFailedCmd():
                self._attempt_failed(r)
            case ArmResetCmd():
                self._forget_resume(r.name)
                if command.forget:
                    self._robots[r.name] = _Robot(r.name)
                else:
                    r.attempts, r.blocked, r.swap_failed = 0, "", False
        self._update_stations()

    # 결과 없이 놓은 교환 목표: 수동 출고가 그 끝을 기다린다.
    # 노드가 들고 있던 목표는 팔에 간 적이 없어 결과가 올 수 없으니 남기지 않는다 (RQ-F2)
    @staticmethod
    def _note_lost(r: _Robot, job: _Job) -> None:
        if job.kind == SWAP and not job.held:
            r.lost_swap = (job.server, job.goal_id)

    # ---- 팔 고장 보고: 교환 고장은 수동 출고 조건으로 남김 ----
    def _fault(self, r: _Robot, kind: str, server: str, reason: str) -> None:
        if kind == SWAP:
            r.swap_failed = True
        self._out.append(ArmFault(r.name, kind, server, reason))

    # ---- 수동 출고 (RQ-F8): 판단, 교환 멈춤, 끝 ----
    def manual_ship_refusal(self, robot) -> tuple[str, str]:
        """(거절 코드, 까닭). 받으면 둘 다 빈 값. 위치는 FleetManager가 본다."""
        r = self._robots.get(robot)
        if r is None:
            return REJECT_UNKNOWN_TARGET, f"{robot!r} is not a transport robot"
        if r.manual:
            return REJECT_NOT_READY, f"{robot} is already in a manual ship"
        arms = [a for s in self._stations.values() if s.action == SWAP for a in s.arms]
        if r.swap_failed or any(a in self._arm_errors or a in self._arm_unlocked for a in arms):
            return "", ""
        return REJECT_NOT_READY, (f"{', '.join(arms)} can still move: not ERROR, lock held, "
                                  f"no failed swap of {robot}")

    def stop_swap(self, robot) -> None:
        """새 교환과 재시도를 막고, 진행 중 교환은 취소해 결과 · 취소 확인 · 팔 재시작을 기다린다."""
        r = self._robots[robot]
        r.manual, r.last = True, None
        if r.job and r.job.kind == SWAP and r.job.canceled_at is None:
            self._cancel(r)
        if r.lost_swap:
            self._out.append(CancelCmd(*r.lost_swap))

    def in_manual_ship(self, robot) -> bool:
        r = self._robots.get(robot)
        return r is not None and r.manual

    def swap_running(self, robot) -> bool:
        r = self._robots.get(robot)
        return r is not None and (r.lost_swap is not None
                                  or (r.job is not None and r.job.kind == SWAP))

    def end_manual_ship(self, robot) -> None:
        r = self._robots.get(robot)
        if r is not None:
            r.manual = False

    # ---- 출력과 조회 ----
    def take_output(self) -> list:
        out, self._out = self._out, []
        return out

    def sent_at(self, robot) -> float | None:
        r = self._robots.get(robot)
        return r.job.sent_at if r and r.job else None

    def attempts(self, robot) -> int:
        r = self._robots.get(robot)
        return r.attempts if r else 0

    def _own_goal_id(self) -> int:
        self._goal_seq += 1
        return self._goal_seq

    def _event(self, level, code, detail, robot="", trip_id="") -> None:
        # trip_id: 운반 건을 아는 사건만. ReportEvent로 관리자 알림을 운반 건과 잇는다 (C-09a)
        self._out.append(EventOut(level, code, detail, robot, trip_id))

    # ---- 작업 시작과 목표 허용 판단 ----
    def _start(self, r: _Robot, kind: str, command) -> None:
        server = self._stations[command.station_id].server
        if r.job or not self._goal_allowed(r, server):
            self._out.append(ArmDeclined(r.name))
            return
        goal_id = self._next_goal_id()
        if kind == SWAP:
            r.lost_swap = None  # 팔이 새 교환을 받으면 놓은 목표는 끝난 것
        r.job, r.last = _Job(server, goal_id, kind, self._clock(), order_id=command.order_id,
                             items=dict(command.items) if kind == FILL else {}), None
        if kind == FILL:
            self._update_pause(server)
        if kind == FILL:
            self._out.append(FillCmd(goal_id, r.name, command.station_id, command.order_id,
                                     command.items))
        else:
            self._out.append(SwapCmd(server, goal_id, r.name, command.station_id,
                                     command.order_id, take_full=command.take_full,
                                     put_empty=command.put_empty))

    # 그 로봇이 맡던 [복구] 대기를 지움 (치움 · 격리 · 다시 투입)
    def _forget_resume(self, robot) -> None:
        for server, owner in list(self._resume_wait.items()):
            if owner == robot:
                del self._resume_wait[server]

    def _goal_allowed(self, r: _Robot, server: str) -> bool:
        if r.manual or server in self._resume_wait:
            return False
        if any(self._station_block.get(s.id) for s in self._stations.values()
               if s.server == server):
            return False
        now = self._clock()
        cleared = self._cleared_jobs.get(server)
        if cleared and now >= cleared[1]:
            del self._cleared_jobs[server]
            cleared = None
        return not cleared and now >= r.retry_at and not r.blocked

    def holds(self, goal_id: int) -> bool:
        """이 담기 · 교환 목표를 아직 맡고 있는지. 포기하거나 잊은 목표는 보내지 않는다."""
        return any(self._job_owner(goal_id, kind) is not None for kind in (FILL, SWAP))

    def hold_goal(self, goal_id: int, held: bool) -> None:
        """노드가 목표를 들고 있는 동안은 시간 초과를 세지 않고, 보낼 때 시계를 새로 시작한다 (RQ-F2)."""
        for r in self._robots.values():
            job = r.job
            if job and job.goal_id == goal_id and job.held != held:
                job.held = held
                if not held:
                    # 보낸 때부터 센다. 들고 있던 동안의 PAUSED 시간도 버린다
                    now = self._clock()
                    job.sent_at, job.paused_s = now, 0.0
                    if job.paused_since is not None:
                        job.paused_since = now

    def _job_owner(self, goal_id: int, kind: str) -> _Robot | None:
        for r in self._robots.values():
            if r.job and r.job.goal_id == goal_id and r.job.kind == kind:
                return r
        return None

    def _forget_cleared_job(self, goal_id: int) -> None:
        for server, (cleared_goal, _) in list(self._cleared_jobs.items()):
            if cleared_goal == goal_id:
                del self._cleared_jobs[server]

    # ---- 작업 취소와 버리기 ----
    def _cancel(self, r: _Robot) -> None:
        r.job.canceled_at = self._clock()
        self._out.append(CancelCmd(r.job.server, r.job.goal_id))

    def _drop(self, r: _Robot, command: ArmDropCmd) -> None:
        job = r.job
        if job is None:
            return
        self._out.append(CancelCmd(job.server, job.goal_id))
        self._cleared_jobs[job.server] = (
            job.goal_id, self._clock() + self.params.arm_cancel_wait_s)
        self._out.append(ArmLost(r.name, job.goal_id, job.server, job.kind, cleared=True,
                                 isolated=command.isolated, order_id=command.order_id,
                                 bound=command.bound))
        r.job = None

    # ---- 담기 실패의 다음 처리 (팔 관제 합의 ①): 재시도는 NOT_READY만 ----
    def _judge_fill(self, r: _Robot, job: _Job, reason: str, uncertain: dict) -> None:
        # 쥔 채 락이 풀렸으면 uncertain이 비어 있어도 보류한다(안전장치)
        held = any(count > 0 for count in uncertain.values()) or bool(job.unlocked_holding)
        if reason == CANCELED and job.canceled_at is not None and not job.timed_out and not held:
            return  # 관제가 멈춘 목표
        then = next_after_fill(reason, uncertain, job.timed_out)
        # 강제 종료는 쥔 채 락 해제보다도 먼저 본다(쥔 것은 못 담음, D-05a)
        if job.unlocked_holding and then != ABORT:
            then = HOLD
        if then == RETRY:
            return  # 주문 쪽 ArmFailedCmd로 센다
        if then == ABORT:
            # 결과만 넘긴다. r.last를 비워 주문 쪽 ArmFailedCmd가 재시도로 이어지지 않게 한다
            r.last = None
            note = f", uncertain {uncertain}" if any(c > 0 for c in uncertain.values()) else ""
            if job.unlocked_holding:
                note += f", {job.unlocked_holding} lock released holding an item"
            self._event("WARN", "FILL_ABORTED", f"{job.server}: operator abort{note}", r.name)
            return
        r.last, r.blocked = None, reason or then
        why = "result unknown after the timeout" if job.timed_out else reason or "no reason"
        detail = f"{job.server}: {why}"
        if then == PAUSE:
            self._out.append(ArmFillPaused(r.name, job.server, reason, detail))
            self._event("WARN", "FILL_PAUSED", f"{detail}, waits for the operator", r.name)
            return
        if held:
            detail += f", uncertain {uncertain}"
        if job.unlocked_holding:
            detail += f", {job.unlocked_holding} lock released holding an item"
        self._out.append(ArmFault(r.name, FILL, job.server, detail))
        self._event("ERROR", "FILL_FAILED", f"{detail}, held without a retry", r.name,
                    job.order_id)

    # ---- 실패한 시도의 재시도 또는 팔 고장 보고 ----
    def _attempt_failed(self, r: _Robot) -> None:
        if r.last is None:
            return
        (job, reason), r.last = r.last, None
        if reason == CANCELED and job.canceled_at is not None and not job.timed_out:
            return
        retry_code, failed_code = _CODES[job.kind]
        r.attempts += 1
        r.retry_at = self._clock() + self.params.arm_retry_wait_s
        if r.attempts > self.params.move_retry_limit:
            detail = f"{job.server}: {reason}"
            self._fault(r, job.kind, job.server, detail)
            self._event("ERROR", failed_code, detail, r.name, job.order_id)
        else:
            self._event("WARN", retry_code,
                        f"{job.server} attempt {r.attempts} failed: {reason}", r.name)
