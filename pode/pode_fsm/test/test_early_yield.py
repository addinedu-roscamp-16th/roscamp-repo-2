"""닿기 전 양보(early_yield, ROS 없음).

상대 로봇이 내 앞길 가까이에 있고 나에게 다가오면, 역할 · 우선순위로 낮은 쪽이 닿기 전에 선다.
청소 로봇은 운반 로봇에게 늘 양보한다. 상대가 앞길에서 비키면 다시 가고, 상한이 지나면 그냥 간다."""
from types import SimpleNamespace

from pode_fsm.commands import CancelNav, SendPath
from pode_fsm.core import BLOCKED, MOVING, RECOVERING, FsmParams, PodeFsm
from pode_fsm.geometry import Polyline
from pode_fsm.local_yield import (
    CLEAN_TASK,
    WAIT,
    Peer,
    approaching_peer,
    peers_from,
    yields_to,
    yields_to_role,
)
from pode_fsm.nav_goal import MODE_NAV_GOAL, CancelNavGoal, SendNavGoal
from pode_fsm.person_watch import PersonParams, Seen

Y = 0.30
START = (0.35, Y, 0.0)
TARGET = (1.85, Y, 0.0)
STILL = (0.0, 0.0)
DRIVING = (0.06, 0.0)


def no_obstacle(_points):
    return False


def of(cmds, kind):
    return [c for c in cmds if isinstance(c, kind)]


def ready(name="pode3", person=None, **params):
    params.setdefault("early_yield", True)
    fsm = PodeFsm(FsmParams(**params), robot_id=name, person=person)
    fsm.tick(0.0, START, STILL, no_obstacle)
    return fsm


def go(fsm, priority=-1, plan=True):
    cmds = fsm.move("g1", 0.0, "N_E", TARGET, [], START, mode=MODE_NAV_GOAL, priority=priority)
    if plan:
        fsm.nav_path([START[:2], TARGET[:2]])
    return cmds


def run(fsm, t0, t1, me, peer, mine=(-1, True), theirs=("pode1", -1, False), peers_every=2):
    """t0 ~ t1을 0.1 s마다 tick한다. me(t) · peer(t)는 (x, y). 상대 자리는 peers_every 걸음마다(0.2 s) 들어온다."""
    cmds, t, k = [], t0, 0
    name, prio, clean = theirs
    while t <= t1 + 1e-9:
        if k % peers_every == 0 and peer is not None:
            px, py = peer(t)
            fsm.see_peers(t, [Peer(fsm.robot_id, *me(t), mine[0], mine[1]),
                              Peer(name, px, py, prio, clean)])
        fsm.heartbeat(t)
        cmds += fsm.tick(t, (*me(t), 0.0), DRIVING, no_obstacle)
        t, k = round(t + 0.1, 6), k + 1
    return cmds


def driving(t):
    return (START[0] + 0.06 * t, Y)


def coming(x0=1.20, v=0.06, y=Y):
    return lambda t: (x0 - v * t, y)


def stopped_at(t_stop, t_go=float("inf")):
    """t_stop에 서고 t_go부터 다시 0.06 m/s로 간다."""
    return lambda t: (driving(min(t, t_stop))[0] + 0.06 * max(0.0, t - t_go), Y)


# ---- 순수 함수 ----
def test_cleaner_always_yields_to_transport_even_when_names_would_say_otherwise():
    transport = Peer("pode1", 0.0, 0.0, -1, False)
    cleaner = Peer("pode3", 0.0, 0.0, -1, True)
    assert not yields_to("pode3", -1, transport)  # 이름 순이면 청소 로봇이 높은 쪽이 된다
    assert yields_to_role("pode3", -1, True, transport)
    assert not yields_to_role("pode1", -1, False, cleaner)
    # 우선순위가 같아도, 청소 로봇 쪽 값이 더 커도 같다
    assert yields_to_role("pode3", 5, True, Peer("pode1", 0.0, 0.0, 5, False))
    assert yields_to_role("pode3", 9, True, Peer("pode1", 0.0, 0.0, 1, False))
    assert not yields_to_role("pode1", 1, False, Peer("pode3", 0.0, 0.0, 9, True))


def test_same_role_falls_back_to_priority_then_name():
    assert yields_to_role("pode2", 1, False, Peer("pode1", 0.0, 0.0, 2, False))
    assert not yields_to_role("pode1", 2, False, Peer("pode2", 0.0, 0.0, 1, False))
    assert yields_to_role("pode1", -1, False, Peer("pode2", 0.0, 0.0, -1, False))


def test_peers_from_marks_the_cleaner_by_task_type():
    rows = [SimpleNamespace(robot_id="pode3", x=0.1, y=0.2, priority=0, kind="POD",
                            task_type=CLEAN_TASK),
            SimpleNamespace(robot_id="pode1", x=0.3, y=0.4, priority=2, kind="POD",
                            task_type="WAIT"),
            SimpleNamespace(robot_id="arm_left", x=0.0, y=0.0, priority=-1, kind="ARM",
                            task_type="")]
    assert peers_from(rows) == [Peer("pode3", 0.1, 0.2, 0, True), Peer("pode1", 0.3, 0.4, 2, False)]


LINE = Polyline([(0.0, 0.0), (2.0, 0.0)])


def pick(peer, earlier, here=(0.5, 0.0), me="pode3", cleaner=True):
    return approaching_peer(LINE, here[0], here, me, -1, cleaner, [peer], {peer.name: earlier},
                            0.20, 0.60, 0.02)


def test_approaching_peer_on_the_way_ahead_is_picked():
    p = Peer("pode1", 0.95, 0.05, 2, False)
    assert pick(p, (1.00, 0.05)) == p


def test_peer_that_does_not_come_closer_is_not_picked():
    p = Peer("pode1", 0.95, 0.05, 2, False)
    assert pick(p, (0.95, 0.05)) is None  # 서 있음
    assert pick(p, (0.96, 0.05)) is None  # 1 cm는 다가옴이 아니다(0.02 m 넘게)
    assert pick(p, (0.90, 0.05)) is None  # 멀어짐


def test_peer_off_the_corridor_beyond_reach_or_behind_is_not_picked():
    assert pick(Peer("pode1", 0.95, 0.25, 2, False), (1.00, 0.25)) is None  # 옆 0.25 m
    assert pick(Peer("pode1", 1.20, 0.0, 2, False), (1.30, 0.0)) is None  # 길 따라 0.70 m
    assert pick(Peer("pode1", 0.35, 0.0, 2, False), (0.30, 0.0)) is None  # 뒤에서 옴
    assert pick(Peer("pode1", 0.5, 0.15, 2, False), (0.5, 0.25)) is None  # 바로 옆


def test_the_higher_side_does_not_pick():
    cleaner = Peer("pode3", 0.95, 0.0, 0, True)
    assert pick(cleaner, (1.00, 0.0), me="pode1", cleaner=False) is None


# ---- 상태 기계: Nav2 목표 ----
def test_cleaner_stops_before_contact_and_reports_a_yield_wait():
    fsm = ready("pode3")
    go(fsm)
    cmds = run(fsm, 0.0, 3.0, driving, coming())
    assert of(cmds, CancelNavGoal)
    assert fsm.state() == RECOVERING and fsm.local_yield_step() == WAIT
    logs = fsm.take_peer_logs()
    assert len(logs) == 1 and logs[0].startswith("PEER_STOP peer=pode1")
    gap = float(logs[0].split("gap=")[1])
    assert 0.45 < gap <= 0.62  # 몸 둘(0.17 m)보다 한참 먼 곳에서 선다


def test_transport_keeps_driving_when_the_cleaner_comes():
    fsm = ready("pode1")
    go(fsm, priority=2)
    cmds = run(fsm, 0.0, 3.0, driving, coming(), mine=(2, False), theirs=("pode3", 0, True))
    assert not of(cmds, CancelNavGoal) and fsm.state() == MOVING
    assert not fsm.take_peer_logs()


def test_switch_off_changes_nothing():
    fsm = ready("pode3", early_yield=False)
    go(fsm)
    cmds = run(fsm, 0.0, 3.0, driving, coming())
    assert not of(cmds, CancelNavGoal) and fsm.state() == MOVING


def test_standing_peer_on_the_way_does_not_stop_me():
    fsm = ready("pode3")
    go(fsm)
    cmds = run(fsm, 0.0, 3.0, driving, lambda t: (1.20, Y))
    assert not of(cmds, CancelNavGoal) and fsm.state() == MOVING


def test_without_a_nav2_path_it_does_not_judge():
    fsm = ready("pode3")
    go(fsm, plan=False)
    cmds = run(fsm, 0.0, 3.0, driving, coming())
    assert not of(cmds, CancelNavGoal)


def stop_then(fsm, peer_after, t1, nav=True):
    """3 s까지 마주 와서 서고, 3.1 s부터 t1까지 둔다. 다시 보내면 그 다음 걸음부터 0.06 m/s로 간다."""
    if nav:
        go(fsm)
    else:
        fsm.move("g1", 0.0, "N_E", TARGET, [START[:2], TARGET[:2]], START, priority=-1)
    first = run(fsm, 0.0, 3.0, driving, coming())
    assert fsm.state() == RECOVERING
    t_stop = fsm._peer_hold.since
    fsm.take_peer_logs()
    cmds, t, t_go = [], 3.1, float("inf")
    while t <= t1 + 1e-9:
        step = run(fsm, t, t, stopped_at(t_stop, t_go), peer_after, peers_every=1)
        if t_go == float("inf") and (of(step, SendNavGoal) or of(step, SendPath)):
            t_go = t
        cmds += step
        t = round(t + 0.1, 6)
    return first, cmds, t_stop, t_go


def test_goes_again_when_the_peer_leaves_the_way():
    fsm = ready("pode3")
    _, cmds, _, _ = stop_then(fsm, lambda t: (1.20, 0.70), 6.0)
    assert len(of(cmds, SendNavGoal)) == 1
    assert fsm.state() == MOVING
    [log] = fsm.take_peer_logs()
    assert log.startswith("PEER_GO why=clear peer=pode1")


def test_goes_after_the_limit_and_does_not_stop_again_for_the_same_peer():
    fsm = ready("pode3")
    end = 10.0
    _, cmds, t_stop, t_go = stop_then(fsm, lambda t: (1.02, Y), end)  # 선 자리 앞 0.54 m에 머문다
    sends = of(cmds, SendNavGoal)
    assert len(sends) == 1 and fsm.state() == MOVING
    logs = fsm.take_peer_logs()
    assert logs and logs[0].startswith("PEER_GO why=limit")
    # 상대가 앞길에 남아 다시 다가와도 그 상대 때문에 또 서지는 않는다
    more = run(fsm, end + 0.1, end + 1.9, stopped_at(t_stop, t_go),
               coming(x0=1.02 + 0.06 * (end + 0.1)))
    assert not of(more, CancelNavGoal)


def test_goes_when_peer_news_stops():
    fsm = ready("pode3")
    go(fsm)
    run(fsm, 0.0, 3.0, driving, coming())
    assert fsm.state() == RECOVERING
    t = 3.1
    cmds = []
    while t <= 7.0:
        fsm.heartbeat(t)
        cmds += fsm.tick(t, (*driving(3.0), 0.0), STILL, no_obstacle)
        t = round(t + 0.1, 6)
    assert of(cmds, SendNavGoal) and fsm.state() == MOVING
    assert any("why=lost" in log for log in fsm.take_peer_logs())


def test_stall_backup_uses_the_role_when_switched_on():
    on = ready("pode3")
    off = ready("pode3", early_yield=False)
    transport = Peer("pode1", 1.0, Y, -1, False)
    for fsm in (on, off):
        fsm.see_peers(0.0, [Peer("pode3", 0.9, Y, -1, True), transport])
    assert on._peer_yields(transport)
    assert not off._peer_yields(transport)  # 꺼져 있으면 지금처럼 이름 순


# ---- 상태 기계: 고정 경로 ----
def test_fixed_path_stops_with_cancel_and_resends_the_rest():
    fsm = ready("pode3")
    first, more, _, _ = stop_then(fsm, lambda t: (1.20, 0.70), 6.0, nav=False)
    assert of(first, CancelNav)
    assert of(more, SendPath) and fsm.state() == MOVING


# ---- Codex 검토(12-18) 뒤 고침 ----
def test_a_person_on_the_way_when_the_peer_clears_takes_over_without_a_resend():
    """상대가 비켜 다시 가려는 걸음에 길 위에 사람이 있으면, 다시 보내지 않고 사람 앞 기다리기가 잇는다."""
    fsm = ready("pode3", person=PersonParams(enabled=True))
    go(fsm)
    run(fsm, 0.0, 3.0, driving, coming())
    assert fsm.state() == RECOVERING
    here = driving(fsm._peer_hold.since)
    person = [Seen("person", here[0] + 0.40, Y)]
    cmds, t = [], 3.1
    while t <= 5.0 + 1e-9:
        fsm.see(t, person)
        cmds += run(fsm, t, t, lambda _t: here, lambda _t: (1.20, 0.70), peers_every=1)
        t = round(t + 0.1, 6)
    assert not of(cmds, SendNavGoal)
    assert fsm._peer_hold is None and fsm._hold is not None and fsm.state() == BLOCKED
    assert any(log.startswith("PEER_GO why=clear") for log in fsm.take_peer_logs())
    assert any(log.startswith("VISION_STOP kind=person") for log in fsm.take_person_logs())


def test_the_cleaner_stays_a_cleaner_when_its_row_loses_the_task():
    """관제는 지도 밖 · OUT_OF_SERVICE인 청소 로봇의 task_type을 비운다. 한 번 청소 로봇이면 그대로 청소 로봇으로 본다."""
    fsm = ready("pode3")
    fsm.see_peers(0.0, [Peer("pode3", *START[:2], -1, True), Peer("pode1", 1.5, Y, -1, False)])
    go(fsm)
    cmds = run(fsm, 0.0, 3.0, driving, coming(), mine=(-1, False))
    assert of(cmds, CancelNavGoal) and fsm.state() == RECOVERING  # 이름 순이면 pode3는 서지 않는다


def test_the_transport_does_not_yield_to_a_cleaner_whose_row_lost_the_task():
    fsm = ready("pode1")
    fsm.see_peers(0.0, [Peer("pode1", *START[:2], -1, False), Peer("pode3", 1.5, Y, -1, True)])
    go(fsm)
    cmds = run(fsm, 0.0, 3.0, driving, coming(), mine=(-1, False), theirs=("pode3", -1, False))
    assert not of(cmds, CancelNavGoal) and fsm.state() == MOVING  # 이름 순이면 pode1이 선다
    assert not fsm._peer_yields(Peer("pode3", 1.0, Y, -1, False))


def test_a_peer_just_seen_is_not_judged_before_a_full_window():
    """처음 보인 상대는 early_yield_window_s(1 s)만큼 자리가 쌓여야 다가옴을 잰다."""
    fsm = ready("pode3")
    go(fsm)
    fast = coming(x0=1.27, v=0.15)  # 2.0 s에 0.97, 0.1 s에 0.015 m씩 다가온다
    early = run(fsm, 2.0, 2.5, driving, fast, peers_every=1)
    assert not of(early, CancelNavGoal) and fsm.state() == MOVING
    later = run(fsm, 2.6, 3.4, driving, fast, peers_every=1)
    assert of(later, CancelNavGoal) and fsm.state() == RECOVERING
