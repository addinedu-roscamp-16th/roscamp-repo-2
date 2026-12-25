"""이름, 타입, QoS의 기준은 계약 파일 하나다."""
import re
from pathlib import Path

import pytest
from fleet_core.common.contract import ContractError, load_contract

ROOT = Path(__file__).parents[3]
CONTRACT = ROOT / "interfaces" / "fleet_interfaces" / "contract.yaml"


@pytest.fixture(scope="module")
def contract():
    return load_contract(CONTRACT)


def test_force_ship_rejections_use_contract_codes(contract):
    """강제 출고 거절 사유는 계약의 request_rejected 코드만 쓴다."""
    from fleet_core.common import commands
    codes = {getattr(commands, n) for n in dir(commands) if n.startswith("FORCE_")}
    assert codes and codes <= set(contract.reason_codes["request_rejected"])


def test_clear_and_reinstate_rejections_use_contract_codes(contract):
    from fleet_core.common import commands
    codes = {getattr(commands, n) for n in dir(commands) if n.startswith("REJECT_")}
    assert codes and codes <= set(contract.reason_codes["request_rejected"])


def test_topic_name_is_built_from_key_and_placeholder(contract):
    assert contract.name("robot_state", pode="pode2") == "/pode2/state"
    assert contract.name("order_board") == "/central/orders"
    assert contract.name("swap_basket", arm="arm_ship") == "/arm_ship/swap_basket"


def test_qos_lookup_returns_the_profile_of_the_entry(contract):
    qos = contract.qos("robot_state")
    assert (qos.reliability, qos.durability, qos.depth) == ("best_effort", "volatile", 5)
    assert contract.qos("zones").durability == "transient_local"


def test_the_heartbeat_is_reliable_with_depth_one(contract):
    """빠짐 자체가 정지 조건이라 재전송이 필요하고 최신 하나만 다시 보낸다. 상태는 best_effort다."""
    qos = contract.qos("heartbeat")
    assert (qos.reliability, qos.durability, qos.depth) == ("reliable", "volatile", 1)
    assert contract.qos("robot_state").reliability == "best_effort"


def test_unknown_key_is_an_error_not_a_guess(contract):
    with pytest.raises(ContractError):
        contract.name("no_such_key")


def test_missing_placeholder_is_an_error(contract):
    with pytest.raises(ContractError):
        contract.name("robot_state")


def test_expand_lists_every_instance_with_type_and_kind(contract):
    entries = {e.name: e for e in contract.expanded()}
    assert entries["/pode3/move_to"].kind == "action"
    assert entries["/pode3/move_to"].type == "fleet_interfaces/action/MoveTo"
    assert entries["/pode3/state"].qos.reliability == "best_effort"
    assert entries["/workcell/fill_basket"].type == "fleet_interfaces/action/FillBasket"
    assert "/arm_ship/swap_basket" in entries
    assert "/arm_left/swap_basket" not in entries


def test_expand_skips_real_only_entries_when_asked(contract):
    with_real = {e.name for e in contract.expanded(include_real_only=True)}
    without = {e.name for e in contract.expanded(include_real_only=False)}
    assert "/pode1/navigate_to_pose" in with_real
    assert "/pode1/navigate_to_pose" not in without


def test_entry_with_undefined_qos_profile_is_rejected(tmp_path):
    bad = tmp_path / "contract.yaml"
    bad.write_text(
        'placeholders: {}\nqos_profiles: {}\n'
        'topics:\n  - {key: a, name: /a, type: x/msg/A, qos: NOPE}\n',
        encoding="utf-8",
    )
    with pytest.raises(ContractError):
        load_contract(bad)


# ---- 계약 0.6: 팀 레포 지시서와 글자 하나까지 같다 ----
SRV = CONTRACT.parent / "srv"
# 요청 칸은 0.6 그대로, 1.3에서 응답에 reason만 더함
REPORT_ORDER_0_6 = """string STATUS_SHIPPED="SHIPPED"
string STATUS_PARTIAL="PARTIAL"
string STATUS_HELD="HELD"
string STATUS_CANCELED="CANCELED"
string HOLD_ROBOT_FAULT="ROBOT_FAULT"
string HOLD_ARM_FAULT="ARM_FAULT"
string order_id
string robot_id
string status
string hold_reason
OrderItem[] placed
OrderItem[] missing
string detail
---
string REASON_NOT_READY="NOT_READY"     # central 준비 중(RUNNING 전). fleet이 다시 보냄
string REASON_ORDER_STATE="ORDER_STATE" # 끝 상태도 HELD도 아님. 다시 보내지 않음
bool accepted
string reason                           # accepted=false일 때만
"""


def test_order_report_keeps_the_team_0_6_text():
    assert (SRV / "ReportOrder.srv").read_text(encoding="utf-8") == REPORT_ORDER_0_6


# ---- 계약 0.9: 인터페이스 명세 v0.2 ----
def test_the_contract_is_version_1_12():
    import yaml
    # 따옴표로 써야 글자 "1.12"로 읽힌다
    assert yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))["version"] == "1.12"


# ---- 계약 1.7: 개발자 강제 종료 · 수동 출고 완료 명령, 사건 코드 ----
def test_contract_1_7_adds_two_admin_commands_left_out_of_the_fake_check(contract):
    fake = {e.name for e in contract.expanded(include_real_only=False)}
    real = {e.name for e in contract.expanded(include_real_only=True)}
    for name in ("/fleet/abort_trip", "/fleet/manual_ship"):
        assert name in real and name not in fake


def test_contract_1_7_lists_the_new_event_codes(contract):
    assert contract.reason_codes["event"][:4] == [
        "MANUAL_SHIP_DONE", "MODE_SWITCHED", "MODE_SWITCH_INCOMPLETE", "RECOGNITION_SHORT"]


# ---- 계약 1.9: C-09a 알림 코드, 복구 막힘, 브리지 답 사유 ----
def test_contract_1_9_lists_the_alert_codes_and_the_bridge_replies(contract):
    assert contract.reason_codes["event"][4:] == [
        "SWAP_FAILED", "FILL_FAILED", "ROBOT_ISOLATED", "ARM_STATE_LOST", "COMM_LOST", "ARM_ERROR",
        "ROBOT_MODE_MISMATCH", "RECOVERY_BLOCKED", "ARM_RESTARTED"]  # ARM_RESTARTED는 1.12
    assert contract.reason_codes["bridge_reply"] == ["DB_ERROR", "UNKNOWN_NODE"]


# ---- 계약 1.10: 비상정지 (7회차 ES-01) ----
def test_contract_1_10_adds_the_safety_names_left_out_of_the_fake_check(contract):
    fake = {e.name for e in contract.expanded(include_real_only=False)}
    real = {e.name for e in contract.expanded(include_real_only=True)}
    for name in ("/safety/estop", "/safety/release", "/safety/set_lock"):
        assert name in real and name not in fake
    assert contract.entries["estop"].type == "fleet_interfaces/msg/EStop"
    assert contract.entries["estop"].qos_name == "LATCHED"
    assert contract.entries["estop_release"].type == "fleet_interfaces/srv/EStopRelease"
    assert contract.entries["estop_set_lock"].type == "fleet_interfaces/srv/SetLock"


def test_contract_1_10_estop_reason_rejects_and_holds(contract):
    assert "ESTOP" in contract.reason_codes["request_rejected"]
    assert "ESTOP" in contract.reason_codes["hold"]
    from fleet_core.common import commands
    from fleet_core.traffic import mission
    assert commands.HOLD_ESTOP in contract.reason_codes["hold"]
    assert commands.RESULT_ESTOP == mission.ROBOT_ESTOP == "ESTOP"


def test_contract_1_10_estop_values_in_the_message_files():
    pkg = CONTRACT.parent
    estop = (pkg / "msg/EStop.msg").read_text(encoding="utf-8")
    for line in ('string SOURCE_ADMIN="ADMIN"', 'string SOURCE_TABLET="TABLET"', 'string SOURCE_BOOT="BOOT"',
                 "bool active", "string source", "builtin_interfaces/Time stamp"):
        assert line in estop
    release = (pkg / "srv/EStopRelease.srv").read_text(encoding="utf-8")
    request, response = re.split(r"^---$", release, flags=re.M)
    assert "string request_id" in request and "builtin_interfaces/Time stamp" in request
    for line in ("bool accepted", "string reason", "string request_id", "string detail"):
        assert line in response
    for state in ("msg/RobotState.msg", "msg/ArmState.msg"):
        assert 'string STATE_ESTOP="ESTOP"' in (pkg / state).read_text(encoding="utf-8")
    for action in ("MoveTo", "Retreat", "FillBasket", "SwapBasket", "StandBox"):
        assert 'string REASON_ESTOP="ESTOP"' in (pkg / f"action/{action}.action").read_text(encoding="utf-8")
    from fleet_core.common.commands import RESULT_ESTOP
    for action in ("MoveTo", "Retreat", "FillBasket", "SwapBasket"):
        assert f'string REASON_ESTOP="{RESULT_ESTOP}"' in (pkg / f"action/{action}.action").read_text(encoding="utf-8")
    # Dock 결과에는 사유 칸을 더하지 않음(12-15 결정)
    dock_result = re.split(r"^---$", (pkg / "action/Dock.action").read_text(encoding="utf-8"), flags=re.M)[1]
    assert "reason" not in dock_result


# ---- 계약 1.11: RL 상품 StandBox 적재(설계 6판) ----
def test_contract_1_11_opens_stand_box_and_stand_state_in_the_fake_system(contract):
    assert contract.name("stand_state", arm="arm_ship") == "/arm_ship/stand_state"
    assert contract.type("stand_state") == "fleet_interfaces/msg/ArmState"
    assert contract.entries["stand_state"].qos_name == "STATE"
    fake = {e.name for e in contract.expanded(include_real_only=False)}
    real = {e.name for e in contract.expanded(include_real_only=True)}
    for name in ("/arm_ship/stand_box", "/arm_ship/stand_state"):
        assert name in fake
    for arm in ("arm_left", "arm_right"):
        assert f"/{arm}/stand_box" not in real and f"/{arm}/stand_state" not in real
    assert "/fleet/rl_basket_ready" in real and "/fleet/rl_basket_ready" not in fake
    assert contract.type("rl_basket_ready") == "fleet_interfaces/srv/RobotCommand"


def test_contract_1_11_stand_box_action_fields_and_values():
    goal, result, feedback = re.split(r"^---$", (CONTRACT.parent / "action/StandBox.action").read_text(
        encoding="utf-8"), flags=re.M)
    for line in ("string request_id", "string order_id", "string kind"):
        assert line in goal
    reasons = re.findall(r'^string REASON_(\w+)="(\w+)"', result, flags=re.M)
    assert all(name == value for name, value in reasons)
    assert [v for _, v in reasons] == ["CANCELED", "NOT_READY", "UNKNOWN_TARGET", "MODE_MISMATCH", "LOCK_RELEASED",
                                       "RECOGNITION_ERROR", "STAND_FAILED", "PICK_FAILED", "ARM_FAULT", "ESTOP"]
    assert re.findall(r'^string BOX_\w+="(\w+)"', result, flags=re.M) == ["PLATE", "GRIPPER", "BASKET", "UNKNOWN"]
    for line in ("bool success", "string reason", "string box_at", "bool home_pending"):
        assert re.search(rf"^{line}\b", result, flags=re.M)
    assert re.findall(r'^string PHASE_\w+="(\w+)"', feedback, flags=re.M) == [
        "DETECTING", "STANDING", "VERIFYING", "PICKING", "LOADING", "RETURNING"]
    assert re.search(r"^string phase\b", feedback, flags=re.M)


def test_contract_1_11_keeps_the_reason_table(contract):
    """STAND_FAILED는 액션 결과에만 있고, 운반 건 사유 표에는 더하지 않는다(관제가 PICK_FAILED로 바꿈)."""
    assert all("STAND_FAILED" not in codes for codes in contract.reason_codes.values())


def test_every_bridge_alert_code_is_in_the_contract(contract):
    """브리지가 관리자 알림으로 띄우는 fleet 사건 코드는 모두 contract 사건 코드 표에 있다."""
    alerts = ROOT / "pc/service_bridge/service_bridge/core/fleet_events.py"
    text = alerts.read_text(encoding="utf-8")
    start = text.index("ALERT_CODES = frozenset({")
    block = text[start:text.index("})", start)]
    codes = set(re.findall(r'"([A-Z_]+)"', block))
    assert codes and codes <= set(contract.reason_codes["event"])


# ---- 계약 1.6: nav_goal 구간에서 로봇이 따라가는 길 ----
def test_contract_1_6_has_the_move_plan_topic(contract):
    assert contract.name("move_plan", pode="pode2") == "/pode2/move_plan"
    assert contract.type("move_plan") == "fleet_interfaces/msg/MovePlan"
    qos = contract.qos("move_plan")
    assert (qos.reliability, qos.durability) == ("reliable", "volatile")
    fake = {e.name for e in contract.expanded(include_real_only=False)}
    real = {e.name for e in contract.expanded(include_real_only=True)}
    assert "/pode1/move_plan" in real and "/pode1/move_plan" not in fake


def test_report_order_answer_has_a_reason():
    text = (SRV / "ReportOrder.srv").read_text(encoding="utf-8")
    answer = text.split("---", 1)[1]
    assert "string reason" in answer
    assert "REASON_NOT_READY" in answer and "REASON_ORDER_STATE" in answer


def test_contract_0_9_names_the_arms_like_the_spec(contract):
    assert contract.placeholders["arm"] == ["arm_left", "arm_right", "arm_ship"]
    assert contract.name("swap_basket", arm="arm_ship") == "/arm_ship/swap_basket"
    names = {e.name for e in contract.expanded()}
    assert {"/arm_left/state", "/arm_right/state", "/arm_ship/state"} <= names
    # 명세 v0.2 (11-24): Phony도 락 해제 · 잠금 대상이다
    assert "/arm_ship/set_lock" in names and "/arm_ship/fault_resolved" not in names
    assert {"/arm_ship/set_mode", "/arm_ship/force", "/pode1/charge_end"} <= names


SPEC_NAMES = {
    "system_mode": ("/system/mode", "msg/SystemMode"),
    "close_state": ("/bridge/close_state", "msg/CloseState"),
    "submit_trip": ("/central/submit_trip", "srv/SubmitTrip"),
    "cancel_order": ("/central/cancel_order", "srv/CancelOrder"),
    "set_run_mode": ("/central/set_run_mode", "srv/SetRunMode"),
    "set_assign_hold": ("/central/set_assign_hold", "srv/SetAssignHold"),
    "get_close_state": ("/bridge/get_close_state", "srv/GetCloseState"),
    "hello": ("/bridge/hello", "srv/Hello"),
    "list_open_trips": ("/bridge/list_open_trips", "srv/ListOpenTrips"),
    "report_trip": ("/bridge/report_trip", "srv/ReportTrip"),
    "report_command": ("/bridge/report_command", "srv/ReportCommand"),
    "report_event": ("/bridge/report_event", "srv/ReportEvent"),
    "check_stock": ("/bridge/check_stock", "srv/CheckStock"),
    "set_lock": ("/fleet/set_lock", "srv/SetLock"),
    "fault_resolved": ("/fleet/fault_resolved", "srv/RobotCommand"),
    "resume_arm": ("/fleet/resume_arm", "srv/RobotCommand"),
    "charge_end": ("/fleet/charge_end", "srv/RobotCommand"),
    "force_input": ("/fleet/force_input", "srv/ForceInput"),
    "resume_fill": ("/fleet/resume_fill", "srv/TripCommand"),
    "force_ship": ("/fleet/force_ship", "srv/TripCommand"),
    "force_partial": ("/fleet/force_partial", "srv/TripCommand"),
    "return_to_shelf": ("/fleet/return_to_shelf", "srv/TripCommand"),
    "resume_held": ("/fleet/resume_held", "srv/TripCommand"),
    "requeue_trip": ("/fleet/requeue_trip", "srv/TripCommand"),
    "abort_trip": ("/fleet/abort_trip", "srv/TripCommand"),
    "manual_ship": ("/fleet/manual_ship", "srv/RobotCommand"),
}


@pytest.mark.parametrize("key", sorted(SPEC_NAMES))
def test_contract_0_7_has_every_spec_name_with_its_type(contract, key):
    name, kind = SPEC_NAMES[key]
    assert contract.name(key) == name
    assert contract.type(key) == f"fleet_interfaces/{kind}"


def test_every_type_the_contract_names_is_built():
    cmake = (CONTRACT.parent / "CMakeLists.txt").read_text(encoding="utf-8")
    data = load_contract(CONTRACT)
    for entry in data.entries.values():
        package, kind, name = entry.type.split("/")
        if package == "fleet_interfaces":
            assert f'"{kind}/{name}.{kind}"' in cmake, entry.type
            assert (CONTRACT.parent / kind / f"{name}.{kind}").exists(), entry.type
    assert "ForceShip" not in cmake


def test_reason_code_table_has_the_spec_codes(contract):
    codes = {c for group in contract.reason_codes.values() for c in group}
    assert {"NOT_FOUND", "LOCK_RELEASED", "HOLDING_ITEM", "MODE_MISMATCH", "NOT_READY",
            "ROBOT_TIMEOUT", "PICK_FAILED", "FLEET_RESTART", "NOTHING_TO_FILL",
            "FORCED_PARTIAL", "LATE_REPORT", "NOT_IMPLEMENTED", "NAV_UNAVAILABLE",
            "HEARTBEAT_LOST", "OPERATOR_ABORT", "INVALID_REQUEST", "STALE_EPOCH",
            "BASKET_CHECK", "RECOVERY_BLOCKED", "DB_ERROR"} <= codes
    assert len(codes) == 56  # 1.12 ARM_RESTARTED


def test_entries_no_fake_node_opens_are_left_out_of_the_fake_check(contract):
    fake = {e.name for e in contract.expanded(include_real_only=False)}
    real = {e.name for e in contract.expanded(include_real_only=True)}
    assert "/bridge/hello" in real and "/bridge/hello" not in fake
    assert "/system/mode" in real and "/system/mode" not in fake
    assert "/arm_left/state" in fake and "/fleet/force_ship" in fake


# ---- 계약 0.8: 로봇 운영 모드 (SetMode, IR-73) ----
def test_every_robot_has_a_set_mode_service(contract):
    robots = ("pode1", "pode2", "pode3", "arm_left", "arm_right", "arm_ship")
    assert contract.placeholders["robot"] == list(robots)
    assert contract.name("robot_set_mode", robot="pode2") == "/pode2/set_mode"
    assert contract.type("robot_set_mode") == "fleet_interfaces/srv/SetMode"


# ---- 계약 0.7: 주문 흐름 1차 (SubmitTrip · Hello · ReportTrip · SystemMode) ----
def test_order_flow_names_are_in_the_contract():
    contract = load_contract(CONTRACT)
    assert contract.name("submit_trip") == "/central/submit_trip"
    assert contract.name("hello") == "/bridge/hello"
    assert contract.name("report_trip") == "/bridge/report_trip"
    assert contract.name("system_mode") == "/system/mode"
    assert contract.qos("system_mode").durability == "transient_local"


def test_every_bridge_alert_code_is_emitted_by_the_fleet_at_warn_or_above():
    """이음매 시험(2026-12-11): 브리지가 알림으로 기다리는 코드를 fleet이 실제로 WARN · ERROR로 낸다.

    fleet은 WARN 이상만 ReportEvent로 보내므로(MODE_SWITCHED만 예외), INFO로만 내거나 아예 안 내는
    알림 코드는 화면에 뜨지 않는다. 코드는 글자 그대로 또는 같은 글자를 담은 상수로 낸다.
    """
    alerts = ROOT / "pc/service_bridge/service_bridge/core/fleet_events.py"
    text = alerts.read_text(encoding="utf-8")
    start = text.index("ALERT_CODES = frozenset({")
    codes = set(re.findall(r'"([A-Z_]+)"', text[start:text.index("})", start)]))
    sources = "\n".join(p.read_text(encoding="utf-8") for d in ("pc/fleet_core/fleet_core",
                                                                "pc/fleet_manager/fleet_manager")
                        for p in sorted((ROOT / d).rglob("*.py")))
    consts: dict[str, set[str]] = {}
    for name, value in re.findall(r'^\s*([A-Z_]+) = "([A-Z_]+)"', sources, re.M):
        consts.setdefault(value, set()).add(name)
    # arm/jobs.py는 담기 · 교환 실패 코드를 표(_CODES)에서 꺼내 failed_code로 ERROR를 낸다
    indirect = {"SWAP_FAILED": r'"ERROR", failed_code\b', "FILL_FAILED": r'"ERROR", failed_code\b'}
    missing = []
    for code in sorted(codes):
        names = "|".join(re.escape(n) for n in {f'"{code}"', *consts.get(code, ())})
        found = re.search(rf'"(?:WARN|ERROR)",\s*(?:{names})(?![A-Z_])', sources) or (
            code in indirect and re.search(rf'\b{code}\b', sources) and re.search(indirect[code], sources))
        if not found:
            missing.append(code)
    assert not missing, f"fleet이 WARN 이상으로 내지 않는 알림 코드: {missing}"
