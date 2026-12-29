"""운영 모드 맞추기(IR-73): /system/mode를 받기 전에는 아무것도 안 한다. 받으면 로봇마다 set_mode를 부르고,
다시 연결되면 다시 부르며, 모드가 다른 채 TRIES번 부르고도 다르면 그 Pode를 배정에서 뺀다. 팔은 배정에서 빼지
않고, 모드를 보고한 뒤 다르면 같은 규칙으로 작업대를 막는다(D-14 ③)."""
import uuid

from fleet_manager.mode_sync import ANSWER_S, NO_SERVER_S, RECONNECT_GAP_S, RETRY_S, TRIES, ModeSync

READY = lambda robot: True  # noqa: E731


def sync():
    return ModeSync(["pode1", "pode2"], ["arm_ship"])


def test_nothing_happens_before_the_system_mode_comes():
    s = sync()
    s.on_state("pode1", "UNKNOWN", "b1", 0.0)
    for t in range(0, 20):
        assert s.due(float(t), READY) == []
    assert s.changes() == []


def test_the_system_mode_is_sent_to_every_robot_heard_from():
    s = sync()
    s.on_state("pode1", "UNKNOWN", "b1", 0.0)
    s.on_state("arm_ship", "UNKNOWN", "a1", 0.0)
    assert s.on_system_mode("TEST")
    calls = s.due(0.1, READY)
    assert sorted(r for r, _ in calls) == ["arm_ship", "pode1"]
    assert len({rid for _, rid in calls}) == 2


def test_a_robot_that_takes_the_mode_is_not_asked_again():
    s = sync()
    s.on_system_mode("TEST")
    s.on_state("pode1", "UNKNOWN", "b1", 0.0)
    [(robot, rid)] = s.due(0.0, READY)
    s.on_answer(robot, rid)
    for t in range(1, 30):
        s.on_state("pode1", "TEST", "b1", t * 0.2)
        assert s.due(t * 0.2, READY) == []
    assert s.changes() == []


def test_no_second_call_while_the_answer_is_pending():
    s = sync()
    s.on_system_mode("TEST")
    s.on_state("pode1", "UNKNOWN", "b1", 0.0)
    assert len(s.due(0.0, READY)) == 1
    s.on_state("pode1", "UNKNOWN", "b1", 0.2)
    assert s.due(RETRY_S + 0.1, READY) == []


def test_a_robot_that_stays_in_another_mode_is_blocked_then_freed():
    s = sync()
    s.on_system_mode("TEST")
    t, asked = 0.0, 0
    while t < (TRIES + 2) * RETRY_S:
        s.on_state("pode1", "NORMAL", "b1", t)
        for robot, rid in s.due(t, READY):
            asked += 1
            s.on_answer(robot, rid)
        t += 0.2
    assert asked >= TRIES + 1
    [(robot, blocked, detail)] = s.changes()
    assert (robot, blocked) == ("pode1", True)
    assert "NORMAL" in detail and "TEST" in detail
    assert s.changes() == []
    s.on_state("pode1", "TEST", "b1", t)
    assert s.changes() == [("pode1", False, "")]


def test_it_is_not_blocked_before_the_tries_run_out():
    s = sync()
    s.on_system_mode("TEST")
    t = 0.0
    while t < TRIES * RETRY_S - 0.5:
        s.on_state("pode1", "NORMAL", "b1", t)
        for robot, rid in s.due(t, READY):
            s.on_answer(robot, rid)
        t += 0.2
    assert s.changes() == []


def test_a_robot_without_the_service_is_blocked_too():
    s = sync()
    s.on_system_mode("TEST")
    t = 0.0
    while t < (TRIES + 2) * RETRY_S:
        s.on_state("pode1", "", "b1", t)
        assert s.due(t, lambda robot: False) == []
        t += 0.2
    assert [(r, b) for r, b, _ in s.changes()] == [("pode1", True)]
    assert "pode1" in s.no_server


def test_an_arm_is_asked_but_never_blocked():
    s = sync()
    s.on_system_mode("TEST")
    t, asked = 0.0, 0
    while t < (TRIES + 2) * RETRY_S:
        s.on_state("arm_ship", "", "a1", t)
        asked += len(s.due(t, READY))
        t += 0.2
    assert asked >= TRIES + 1
    assert s.changes() == []
    assert s.arm_changes() == []  # 모드를 보고하기 전에는 담기 보류만 (D-14 ③)


# ---- D-14 ③: 모드를 보고한 팔이 다르면 Pode와 같은 규칙으로 작업대를 막는다 ----
def keep_reporting(s, robot, mode, boot, t, until, ready=READY):
    while t < until:
        s.on_state(robot, mode, boot, t)
        for name, request_id in s.due(t, ready):
            s.on_answer(name, request_id)  # 답은 오지만 모드는 그대로
        t += 0.2
    return t


def test_an_arm_reporting_another_mode_blocks_its_workcell_and_frees_it_when_it_matches():
    s = sync()
    s.on_system_mode("TEST")
    t = keep_reporting(s, "arm_ship", "UNKNOWN", "a1", 0.0, (TRIES + 1) * RETRY_S)
    assert [(r, b) for r, b, _ in s.arm_changes()] == [("arm_ship", True)]
    assert s.changes() == []  # Pode 배정 제외로는 넘기지 않는다
    s.on_state("arm_ship", "TEST", "a1", t)
    assert s.arm_changes() == [("arm_ship", False, "")]


def test_an_arm_mode_block_says_what_it_reports():
    s = sync()
    s.on_system_mode("TEST")
    keep_reporting(s, "arm_ship", "UNKNOWN", "a1", 0.0, (TRIES + 1) * RETRY_S)
    [(_, _, why)] = s.arm_changes()
    assert why == "reports UNKNOWN, system TEST"


def test_an_arm_restarted_as_unknown_is_blocked_until_set_mode_brings_it_back():
    s = sync()
    s.on_system_mode("TEST")
    t = keep_reporting(s, "arm_ship", "TEST", "a1", 0.0, 1.0)
    assert s.arm_changes() == []
    t = keep_reporting(s, "arm_ship", "UNKNOWN", "a2", t, t + (TRIES + 1) * RETRY_S)
    assert [(r, b) for r, b, _ in s.arm_changes()] == [("arm_ship", True)]
    keep_reporting(s, "arm_ship", "TEST", "a2", t, t + 0.4)
    assert s.arm_changes() == [("arm_ship", False, "")]


def test_an_arm_restarted_without_a_mode_is_freed_until_it_reports_one():
    """막힌 팔이 재시작해 아직 모드를 보고하지 않으면 담기 보류만 남는다(모드 보고 전 규칙)."""
    s = sync()
    s.on_system_mode("TEST")
    t = keep_reporting(s, "arm_ship", "UNKNOWN", "a1", 0.0, (TRIES + 1) * RETRY_S)
    assert [(r, b) for r, b, _ in s.arm_changes()] == [("arm_ship", True)]
    t = keep_reporting(s, "arm_ship", "", "a2", t, t + (TRIES + 1) * RETRY_S)
    assert s.arm_changes() == [("arm_ship", False, "")]
    assert not s.settled("arm_ship")
    keep_reporting(s, "arm_ship", "UNKNOWN", "a2", t, t + (TRIES + 1) * RETRY_S)
    assert [(r, b) for r, b, _ in s.arm_changes()] == [("arm_ship", True)]


def test_an_arm_without_a_set_mode_server_is_blocked_like_a_pode():
    s = sync()
    s.on_system_mode("TEST")
    keep_reporting(s, "arm_ship", "UNKNOWN", "a1", 0.0, NO_SERVER_S + RETRY_S + 0.4,
                   ready=lambda r: False)
    assert [(r, b) for r, b, _ in s.arm_changes()] == [("arm_ship", True)]


def test_an_arm_is_never_blocked_before_the_system_mode_comes():
    s = sync()
    keep_reporting(s, "arm_ship", "UNKNOWN", "a1", 0.0, (TRIES + 2) * RETRY_S)
    assert s.arm_changes() == []


def test_a_reconnect_asks_again_even_when_the_mode_matches():
    s = sync()
    s.on_system_mode("TEST")
    s.on_state("pode1", "UNKNOWN", "b1", 0.0)
    [(robot, rid)] = s.due(0.0, READY)
    s.on_answer(robot, rid)
    s.on_state("pode1", "TEST", "b1", 0.2)
    gap = 0.2 + RECONNECT_GAP_S + 0.1
    s.on_state("pode1", "TEST", "b1", gap)
    assert [r for r, _ in s.due(gap, READY)] == ["pode1"]


def test_a_new_boot_id_asks_again():
    s = sync()
    s.on_system_mode("TEST")
    s.on_state("pode1", "UNKNOWN", "b1", 0.0)
    [(robot, rid)] = s.due(0.0, READY)
    s.on_answer(robot, rid)
    s.on_state("pode1", "TEST", "b1", 0.2)
    s.on_state("pode1", "TEST", "b2", 0.4)
    assert [r for r, _ in s.due(0.4, READY)] == ["pode1"]


def test_a_lost_robot_is_not_asked_until_it_comes_back():
    s = sync()
    s.on_state("pode1", "UNKNOWN", "b1", 0.0)
    s.on_system_mode("TEST")
    assert s.due(RECONNECT_GAP_S + 1.0, READY) == []


def test_an_unanswered_call_is_sent_again_with_the_same_uuid():
    """IR-20: request_id는 UUID 문자열이고, 응답이 없으면 같은 번호로 다시 보낸다."""
    s = sync()
    s.on_system_mode("TEST")
    t, asked = 0.0, []
    while t < 10.0:
        s.on_state("pode1", "UNKNOWN", "b1", t)
        asked += s.due(t, READY)
        t += 0.2
    assert len(asked) >= 2
    [rid] = {rid for _, rid in asked}
    assert str(uuid.UUID(rid)) == rid


def test_an_answered_call_gets_a_new_id_next_time():
    s = sync()
    s.on_system_mode("TEST")
    s.on_state("pode1", "UNKNOWN", "b1", 0.0)
    [(robot, first)] = s.due(0.0, READY)
    s.on_answer(robot, first)
    s.on_state("pode1", "UNKNOWN", "b1", RETRY_S)
    [(_, again)] = s.due(RETRY_S, READY)
    assert again != first


def test_a_new_system_mode_gets_a_new_id_even_without_an_answer():
    s = sync()
    s.on_system_mode("TEST")
    s.on_state("pode1", "UNKNOWN", "b1", 0.0)
    [(_, first)] = s.due(0.0, READY)
    s.on_system_mode("NORMAL")
    t = ANSWER_S + 0.1
    s.on_state("pode1", "UNKNOWN", "b1", t)
    [(_, again)] = s.due(t, READY)
    assert again != first


def test_no_answer_still_blocks_two_seconds_after_the_second_call():
    """응답이 없어도 두 번째로 부른 뒤 RETRY_S가 지나면 뺀다(응답 기한 ANSWER_S를 기다리지 않음)."""
    s = sync()
    s.on_system_mode("TEST")
    t, calls, blocked_at = 0.0, [], None
    while t < 15.0 and blocked_at is None:
        s.on_state("pode1", "UNKNOWN", "b1", t)
        calls += [t for _ in s.due(t, READY)]
        if s.changes():
            blocked_at = t
        t = round(t + 0.1, 6)
    assert len(calls) >= TRIES and blocked_at is not None
    assert blocked_at - calls[TRIES - 1] <= RETRY_S + 0.15


def test_a_new_system_mode_asks_everyone_again():
    s = sync()
    s.on_system_mode("TEST")
    s.on_state("pode1", "UNKNOWN", "b1", 0.0)
    [(robot, rid)] = s.due(0.0, READY)
    s.on_answer(robot, rid)
    s.on_state("pode1", "TEST", "b1", 0.2)
    assert not s.on_system_mode("TEST")
    assert s.on_system_mode("NORMAL")
    assert [r for r, _ in s.due(0.4, READY)] == ["pode1"]


def test_a_pode_without_the_service_is_not_blocked_before_ir32_wait():
    """IR-32: 서비스는 5초 이상 기다린다. 부르지도 못한 채 그보다 일찍 빼지 않는다."""
    s = sync()
    s.on_system_mode("TEST")
    t = 0.0
    while t < NO_SERVER_S - 0.2:
        s.on_state("pode1", "", "b1", t)
        s.due(t, lambda robot: False)
        t += 0.2
    assert s.changes() == []


def test_request_ids_differ_after_a_fleet_restart():
    """로봇은 같은 request_id에 옛 답만 돌려준다. 관제가 다시 켜져도 id가 겹치지 않아야 새 모드가 반영된다."""
    first = []
    for _ in range(2):
        s = sync()
        s.on_system_mode("TEST")
        s.on_state("pode1", "UNKNOWN", "b1", 0.0)
        [(_, rid)] = s.due(0.0, READY)
        first.append(rid)
    assert first[0] != first[1]


def test_an_expired_call_is_reported_once_for_cleanup():
    s = sync()
    s.on_system_mode("TEST")
    s.on_state("pode1", "UNKNOWN", "b1", 0.0)
    assert len(s.due(0.0, READY)) == 1
    s.on_state("pode1", "UNKNOWN", "b1", 0.2)
    s.due(0.2, READY)
    assert s.expired == []
    t = ANSWER_S + 0.1
    s.on_state("pode1", "UNKNOWN", "b1", t)
    s.due(t, READY)
    assert s.expired == ["pode1"]
    s.due(t + 0.1, READY)
    assert s.expired == []


def test_an_old_no_server_time_does_not_block_later():
    """모드가 맞는 동안 서버가 없던 시각은 남기지 않는다. 나중에 서버가 사라지면 그때부터 5초를 기다린다."""
    s = sync()
    s.on_system_mode("TEST")
    no = lambda robot: False  # noqa: E731
    t = 0.0
    while t < 10.0:
        s.on_state("pode1", "TEST", "b1", t)
        s.due(t, no)
        t += 0.2
    end = t + NO_SERVER_S - 0.4
    while t < end:
        s.on_state("pode1", "NORMAL", "b1", t)
        s.due(t, no)
        t += 0.2
    assert s.changes() == []


def _no_server_run(s, start, end, step, boot=lambda t: "b1", mode="NORMAL"):
    t = start
    while t < end:
        s.on_state("pode1", mode, boot(t), t)
        s.due(t, lambda robot: False)
        t += step
    return t


def test_short_gaps_do_not_restart_the_no_server_wait():
    """같은 boot_id로 1.5초를 조금 넘게 끊겨 들어와도 서버 없음 5초는 이어서 센다."""
    s = sync()
    s.on_system_mode("TEST")
    _no_server_run(s, 0.0, NO_SERVER_S + 2.0, RECONNECT_GAP_S + 0.1)
    assert s.changes() == [("pode1", True, "reports NORMAL, system TEST")]


def test_a_reboot_restarts_the_no_server_wait():
    """boot_id가 바뀌면 새 프로그램이라 서버 없음 5초를 처음부터 센다."""
    s = sync()
    s.on_system_mode("TEST")
    t = _no_server_run(s, 0.0, NO_SERVER_S - 1.0, 0.2)
    t = _no_server_run(s, t, t + NO_SERVER_S - 0.6, 0.2, boot=lambda _: "b2")
    assert s.changes() == []
    _no_server_run(s, t, t + RETRY_S + 0.5, 0.2, boot=lambda _: "b2")  # 판단은 부르는 차례마다
    assert s.changes() == [("pode1", True, "reports NORMAL, system TEST")]


def _two_refused_calls(s):
    """모드가 다른 Pode에 두 번 부르고 두 번 다 거절 답을 받는다. 두 번째 호출 시각을 돌려준다."""
    s.on_system_mode("TEST")
    s.on_state("pode1", "UNKNOWN", "b1", 0.0)
    [(robot, rid)] = s.due(0.0, READY)
    s.on_answer(robot, rid)
    s.on_state("pode1", "UNKNOWN", "b1", RETRY_S)
    [(robot, rid)] = s.due(RETRY_S, READY)
    s.on_answer(robot, rid)
    return RETRY_S


def test_a_short_gap_after_the_second_call_still_waits_two_seconds():
    s = sync()
    second = _two_refused_calls(s)
    back = second + RECONNECT_GAP_S + 0.1  # 다시 연결로 보는 끊김
    s.on_state("pode1", "UNKNOWN", "b1", back)
    s.due(back, READY)
    assert back < second + RETRY_S and s.changes() == []
    t = second + RETRY_S
    s.on_state("pode1", "UNKNOWN", "b1", t)
    s.due(t, READY)
    assert s.changes() == [("pode1", True, "reports UNKNOWN, system TEST")]


def _report(s, boot, t0, t1):
    """t0부터 t1까지 0.5 s마다 상태를 넣는다 (다시 연결로 보지 않게)."""
    t = t0
    while t < t1:
        s.on_state("pode1", "UNKNOWN", boot, t)
        t += 0.5
    s.on_state("pode1", "UNKNOWN", boot, t1)


def test_a_reboot_after_the_second_call_starts_over():
    """boot_id가 바뀌면 새 프로그램이라 호출 횟수를 처음부터 센다."""
    s = sync()
    second = _two_refused_calls(s)
    t = second + 0.5
    s.on_state("pode1", "UNKNOWN", "b2", t)
    [(robot, rid)] = s.due(t, READY)
    s.on_answer(robot, rid)
    # 새 프로그램의 두 번째 호출 전에는 빼지 않는다
    _report(s, "b2", t, t + RETRY_S - 0.1)
    assert s.due(t + RETRY_S - 0.1, READY) == [] and s.changes() == []
    t2 = t + RETRY_S
    _report(s, "b2", t + RETRY_S - 0.1, t2)
    [(robot, rid)] = s.due(t2, READY)
    s.on_answer(robot, rid)
    _report(s, "b2", t2, t2 + RETRY_S - 0.1)
    s.due(t2 + RETRY_S - 0.1, READY)
    assert s.changes() == []
    _report(s, "b2", t2 + RETRY_S - 0.1, t2 + RETRY_S)
    s.due(t2 + RETRY_S, READY)
    assert s.changes() == [("pode1", True, "reports UNKNOWN, system TEST")]


# ---- RQ-F2: 시스템 모드를 받기 전에는 아무 로봇도 맞지 않은 것으로 보고, Pode 목표 보류를 바뀐 것만 알린다 ----
def test_no_robot_is_settled_before_the_system_mode_comes():
    s = sync()
    s.on_state("pode1", "TEST", "b1", 0.0)
    assert not s.settled("pode1") and not s.settled("arm_ship")
    assert s.settled("nobody"), "a name the sync does not know never holds goals"
    s.on_system_mode("TEST")
    assert s.settled("pode1") and not s.settled("pode2")


def test_mode_waits_go_out_once_per_change_and_only_for_podes():
    s = sync()
    assert s.wait_changes() == [("pode1", True), ("pode2", True)]
    assert s.wait_changes() == []
    s.on_system_mode("TEST")
    s.on_state("pode1", "TEST", "b1", 0.0)
    assert s.wait_changes() == [("pode1", False)]
    s.on_state("pode1", "UNKNOWN", "b2", 0.1)  # 재시작해 모드를 잃었다
    s.on_state("pode2", "TEST", "b1", 0.1)
    assert s.wait_changes() == [("pode1", True), ("pode2", False)]


def test_every_pode_is_settled_only_when_each_one_reports_the_mode_and_is_still_heard():
    """RQ-F2 배정 열기: 모든 Pode가 상태를 보내며 시스템 모드를 보고해야 한다. 팔은 세지 않는다."""
    sync = ModeSync(["pode1", "pode2"], ["arm_left"])
    assert not sync.pods_settled(0.0), "no system mode yet"
    sync.on_system_mode("TEST")
    sync.on_state("pode1", "TEST", "b1", 0.0)
    assert not sync.pods_settled(0.0), "pode2 has not been heard"
    sync.on_state("pode2", "UNKNOWN", "b2", 0.1)
    assert not sync.pods_settled(0.1), "pode2 reports another mode"
    sync.on_state("pode2", "TEST", "b2", 0.2)
    assert sync.pods_settled(0.2), "the arm does not count"
    assert not sync.pods_settled(0.1 + RECONNECT_GAP_S + 0.05), "pode1 went quiet"


def test_switch_gaps_name_unmatched_and_offline_robots():
    s = sync()                                   # pode1 · pode2 · arm_ship
    s.on_system_mode("TEST")
    s.on_state("pode1", "NORMAL", "b1", 10.0)
    s.on_state("arm_ship", "", "a1", 10.0)       # 모드를 보고하지 않는 팔은 세지 않음
    assert s.switch_gaps(10.5) == (["pode1"], ["pode2"])
    s.on_state("pode1", "TEST", "b1", 11.0)
    assert s.switch_gaps(11.0) == ([], ["pode2"])
    assert s.switch_gaps(11.0 + RECONNECT_GAP_S + 0.1) == ([], ["arm_ship", "pode1", "pode2"])
