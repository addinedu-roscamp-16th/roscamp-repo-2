"""재시작 뒤 바구니 확인 대기 표시(C-01 F-18): 새 호출만 받지 않고 길 · 목표 · 점유는 그대로, 고장이 있으면 고장 사유가 먼저 보인다."""
from fleet_core.common.params import load_params
from fleet_core.manager import FleetManager
from test_manager import SITE, call, drive, make, report
from test_mode_block import moves_to, ticks


def test_a_pode_waiting_for_a_basket_check_is_not_called():
    core, _ = make({"r1": "P-1"})
    core.traffic.set_basket_check("r1", True)
    call(core, 1000)
    out = ticks(core)
    assert not moves_to(out, "r1") and core.robot_view("r1")["phase"] != "FILLING"


def test_another_pode_takes_the_call_meanwhile():
    core, _ = make({"r1": "P-1", "r2": "P-2"})
    core.traffic.set_basket_check("r1", True)
    call(core, 1000)
    drive(core, ("r1", "r2"), lambda: core.robot_view("r2")["phase"] == "FILLING")


def test_it_keeps_its_zones_and_goal():
    core, _ = make({"r1": "P-1"})
    call(core, 1000)
    out = []
    for _ in range(40):
        out += core.tick()
        if core.traffic.robot_view("r1")["goal_id"] is not None:
            break
    before = core.traffic.robot_view("r1")
    assert before["goal_id"] is not None
    core.traffic.set_basket_check("r1", True)
    ticks(core, 3)
    after = core.traffic.robot_view("r1")
    assert after["goal_id"] == before["goal_id"]
    assert after["held"] == before["held"]


def test_the_status_shows_basket_check_without_a_fault():
    core, _ = make({"r1": "P-1"})
    core.traffic.set_basket_check("r1", True)
    v = core.traffic.status_view("r1")
    assert (v["fault"], v["fault_reason"]) == ("NONE", "BASKET_CHECK")


def test_a_fault_hides_the_basket_check_reason():
    core, _ = make({"r1": "P-1"})
    core.traffic.set_basket_check("r1", True)
    core.traffic.on_robot_fault("r1", "ROBOT_ERROR")
    assert core.traffic.status_view("r1")["fault_reason"] == "ROBOT_ERROR"


def test_basket_check_refusal_reasons():
    core, _ = make({"r1": "P-1"})
    assert "not waiting" in core.traffic.basket_check_refusal("r1")
    core.traffic.set_basket_check("r1", True)
    assert core.traffic.basket_check_refusal("r1") == ""
    core.traffic.set_basket_check("r1", False)
    assert "not waiting" in core.traffic.basket_check_refusal("r1")
    core.traffic.set_basket_check("nobody", True)  # 모르는 로봇: 예외 없이 무시
    assert "not waiting" in core.traffic.basket_check_refusal("nobody")


def test_basket_check_refusal_while_moving():
    core, _ = make({"r1": "P-1"})
    call(core, 1000)
    for _ in range(40):
        core.tick()
        if core.traffic.robot_view("r1")["goal_id"] is not None:
            break
    core.traffic.set_basket_check("r1", True)
    assert core.traffic.basket_check_refusal("r1") == "r1 is moving"
    assert core.traffic.basket_check_moving is True
    core.traffic.set_basket_check("r1", False)
    assert "not waiting" in core.traffic.basket_check_refusal("r1")
    assert core.traffic.basket_check_moving is False  # 거절마다 새로 정한다


def test_basket_check_refusal_while_faulted():
    core, _ = make({"r1": "P-1"})
    core.traffic.set_basket_check("r1", True)
    core.traffic.on_robot_fault("r1", "ROBOT_ERROR")
    assert "clear it first" in core.traffic.basket_check_refusal("r1")


def test_basket_check_refusal_while_out_of_contact():
    """통신이 끊기면 멈춰 있는지 알 수 없어 풀지 않는다."""
    core, now = make({"r1": "P-1"})
    core.traffic.set_basket_check("r1", True)
    now[0] += core.params.comm_timeout_s + 1.0
    core.tick()
    assert "COMM_LOST" in core.traffic.basket_check_refusal("r1")


def test_an_isolated_pode_without_a_note_does_not_show_basket_check():
    """운행 제외(OUT_OF_SERVICE)면 메모가 비어도 BASKET_CHECK를 보이지 않는다."""
    core, _ = make({"r1": "P-1"})
    core.traffic.set_basket_check("r1", True)
    assert core.confirm_clear("r1", core.zones.held_by("r1"), "") is not None
    v = core.traffic.status_view("r1")
    assert (v["fault"], v["fault_reason"]) == ("OUT_OF_SERVICE", "")


def test_basket_check_refusal_before_the_pode_is_on_the_map():
    """보고가 없거나 LOCALIZING뿐이라 지도에 없는 Pode는 위치를 모르므로 풀지 않는다(F-18)."""
    core = FleetManager(SITE, load_params(), ["r1", "r2"], lambda: 0.0)
    report(core, "r2", "P-2", state="LOCALIZING")
    for robot in ("r1", "r2"):
        core.traffic.set_basket_check(robot, True)
        assert core.traffic.basket_check_refusal(robot) == (
            f"{robot} is not on the map yet, wait until it reports")
        assert core.traffic.basket_check_moving is False


def test_basket_check_refusal_while_it_reports_driving():
    """fleet goal이 없어도 Pode가 MOVING 등 주행 중이라 보고하면 움직이는 중으로 거절한다."""
    core, _ = make({"r1": "P-1"})
    core.traffic.set_basket_check("r1", True)
    report(core, "r1", "P-1", state="MOVING")
    assert core.traffic._robots["r1"].goal is None
    assert core.traffic.basket_check_refusal("r1") == "r1 is moving"
    assert core.traffic.basket_check_moving is True


# ---- 재시작 · 모드 전환 복구 중에는 대기 자리 밖 Pode를 그 자리에 둔다 (C-01 F-18 보완, 2026-12-11 점검 A) ----
# 재시작한 fleet은 작업대 · 출고대에 선 Pode를 단계 IDLE로 보고 대기 자리로 돌려보냈다. 배정이 닫혀 있어도,
# 바구니 확인 대기가 걸려도 그랬다. 팔이 움직이거나 사람이 바구니를 만지는 중에 떠나지 않게 한다.
def test_an_idle_pode_at_the_work_station_goes_to_park_when_dispatch_is_open():
    core, _ = make({"r1": "W"})
    assert moves_to(ticks(core, 10), "r1")  # 지금까지 동작(배정 열림 · 확인 대기 아님)


def test_it_stays_at_the_work_station_while_dispatch_is_closed_for_recovery():
    core, _ = make({"r1": "W"})
    core.set_dispatch_gate({"mode", "recovery"})
    assert not moves_to(ticks(core), "r1")
    assert core.traffic.robot_view("r1")["node"] == "W"


def test_it_stays_while_waiting_for_a_basket_check_after_dispatch_opens():
    core, _ = make({"r1": "W"})
    core.set_dispatch_gate({"recovery"})
    out = ticks(core, 5)
    core.traffic.set_basket_check("r1", True)
    core.set_dispatch_gate(set())
    out += ticks(core)
    assert not moves_to(out, "r1")
    assert core.traffic.robot_view("r1")["node"] == "W"


def test_it_heads_for_park_once_the_basket_check_is_cleared():
    core, _ = make({"r1": "W"})
    core.set_dispatch_gate({"recovery"})
    core.traffic.set_basket_check("r1", True)
    core.set_dispatch_gate(set())
    ticks(core, 5)
    core.traffic.set_basket_check("r1", False)
    assert moves_to(ticks(core, 10), "r1")


def test_a_pode_at_a_rest_spot_is_untouched_while_dispatch_is_closed():
    core, _ = make({"r1": "P-1"})
    core.set_dispatch_gate({"recovery"})
    assert not moves_to(ticks(core), "r1")
    assert core.robot_view("r1")["phase"] == "PARKED"
