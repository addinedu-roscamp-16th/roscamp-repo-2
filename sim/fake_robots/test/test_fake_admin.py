"""가짜 로봇 쪽 관리 명령 판단: 강제 입력, 장애 처리 완료, 팔 락 (IR-21 · IR-61 · IR-63)."""
import json
from pathlib import Path

import pytest

pytest.importorskip("fleet_interfaces.srv")

from fake_robots.fake_admin import (  # noqa: E402
    PAIR_ARM_KEYS,
    PODE_KEYS,
    SHIP_ARM_KEYS,
    FakeAdmin,
)
from fleet_interfaces.srv import ForceInput  # noqa: E402
from pode_fsm import admin as pode_admin  # noqa: E402


# 웹 · 서버와 같이 보는 강제 입력 사례 파일(명세 4.4 끝 "강제 입력 키" 표)
CASES = (Path(__file__).parents[3] / "pc" / "service_bridge" / "service_bridge" / "web" / "static"
         / "test" / "force_keys_cases.json")
TABLES = {"pode1": PODE_KEYS, "pode2": PODE_KEYS, "pode3": PODE_KEYS,
          "arm_left": PAIR_ARM_KEYS, "arm_right": PAIR_ARM_KEYS, "arm_ship": SHIP_ARM_KEYS}


def admin(mode="TEST"):
    a = FakeAdmin("arm_left", "boot-1")
    a.mode = mode
    return a


def test_force_needs_the_test_mode_and_lists_the_forced_key():
    a = admin("NORMAL")
    assert a.force("f1", "arm_left", "CONDITION", "battery", "20", 0.0).reason == \
        "NOT_TEST_MODE"
    a.mode = "TEST"
    assert a.force("f2", "arm_left", "CONDITION", "battery", "20", 0.0).accepted
    assert a.force("f3", "arm_left", "STATE", "PAUSED", "1", 0.0).accepted
    assert a.forced == ["battery", "PAUSED"]
    assert a.forced_values == {"battery": "20", "PAUSED": "1"}
    assert a.force("f4", "arm_left", "CLEAR", "battery", "", 0.0).accepted
    assert a.forced == ["PAUSED"]
    assert a.force("f5", "arm_left", "CLEAR", "", "", 0.0).accepted
    assert a.forced == []


def test_force_refuses_another_robot_and_an_unknown_kind():
    a = admin()
    assert a.force("f1", "pode1", "CONDITION", "x", "1", 0.0).reason == "UNKNOWN_TARGET"
    assert a.force("f2", "arm_left", "TOGGLE", "x", "1", 0.0).reason == "NOT_FOUND"


def test_the_same_request_id_is_applied_once():
    a = admin()
    a.force("same", "arm_left", "CONDITION", "battery", "20", 0.0)
    a.force("f2", "arm_left", "CLEAR", "", "", 1.0)
    assert a.force("same", "arm_left", "CONDITION", "battery", "20", 2.0).accepted
    assert a.forced == []  # 다시 반영하지 않는다


def test_fault_resolved_clears_the_latch_once():
    a = admin()
    cleared = []
    assert a.fault_resolved("r1", "arm_left", 0.0, lambda: cleared.append(1)).accepted
    assert a.fault_resolved("r1", "arm_left", 1.0, lambda: cleared.append(1)).accepted
    assert cleared == [1]
    assert a.fault_resolved("r2", "arm_right", 1.0).reason == "UNKNOWN_TARGET"


def test_an_arm_holding_an_item_releases_only_with_confirm_drop():
    a = admin()
    reply = a.set_lock_held("l1", "arm_left", False, False, True, True, 0.0)
    assert reply.reason == "HOLDING_ITEM" and a.lock
    assert a.set_lock_held("l2", "arm_left", False, True, True, True, 0.0).accepted
    assert not a.lock
    # 잠그기는 쥔 상품과 상관없다
    assert a.set_lock_held("l3", "arm_left", True, False, True, True, 0.0).accepted and a.lock


def test_a_release_while_moving_is_not_stopped():
    a = admin()
    assert a.set_lock_held("l1", "arm_left", False, False, False, False, 0.0).reason == \
        "NOT_STOPPED"


def test_the_force_kinds_match_the_interface():
    r = ForceInput.Request
    assert (r.KIND_CONDITION, r.KIND_STATE, r.KIND_CLEAR) == (
        pode_admin.FORCE_CONDITION, pode_admin.FORCE_STATE, pode_admin.FORCE_CLEAR)


# ---- 키 표가 있는 강제 입력 (요청서 2-1 · 2-2, RQ-F4) ----

def keyed(keys, mode="TEST", **kw):
    a = FakeAdmin("pode1", "boot-1", keys=keys, **kw)
    a.mode = mode
    return a


def test_a_keyed_admin_refuses_an_unknown_key_or_value_and_keeps_forced():
    a = keyed(PODE_KEYS)
    assert a.force("f1", "pode1", "CONDITION", "nav_fail", "2", 0.0).accepted
    for rid, kind, key, value in (("f2", "CONDITION", "battery", "20"),
                                  ("f3", "CONDITION", "nav_fail", "0"),
                                  ("f4", "CONDITION", "nav_fail", "two"),
                                  ("f8", "CONDITION", "nav_fail", "²"),
                                  ("f5", "STATE", "nav_fail", "2"),
                                  ("f6", "CONDITION", "ERROR", "x"),
                                  ("f7", "TOGGLE", "ERROR", "x")):
        assert a.force(rid, "pode1", kind, key, value, 0.0).reason == "NOT_FOUND", key
    assert a.forced_values == {"nav_fail": "2"}


def test_the_order_of_checks_is_target_then_mode_then_key():
    a = keyed(PODE_KEYS, mode="NORMAL")
    assert a.force("f1", "pode2", "CONDITION", "bogus", "", 0.0).reason == "UNKNOWN_TARGET"
    assert a.force("f2", "pode1", "CONDITION", "bogus", "", 0.0).reason == "NOT_TEST_MODE"


def test_clear_needs_no_key_check_and_an_empty_key_clears_all():
    a = keyed(PODE_KEYS)
    a.force("f1", "pode1", "CONDITION", "nav_fail", "1", 0.0)
    a.force("f2", "pode1", "STATE", "ERROR", "test", 0.0)
    assert a.force("f3", "pode1", "CLEAR", "never_set", "", 0.0).accepted
    assert a.force("f4", "pode1", "CLEAR", "", "", 0.0).accepted
    assert a.forced == []


def test_normal_mode_clears_the_forced_values_once_per_request_id():
    a = keyed(PODE_KEYS)
    a.force("f1", "pode1", "STATE", "ERROR", "x", 0.0)
    assert a.set_mode("m1", "NORMAL", 0.0).accepted and a.forced == []
    a.mode = "TEST"
    a.force("f2", "pode1", "STATE", "ERROR", "x", 1.0)
    assert a.set_mode("m1", "NORMAL", 2.0).accepted
    assert a.forced == ["ERROR"], "the same request_id does not clear again"
    assert a.set_mode("m2", "TEST", 3.0).accepted and a.forced == ["ERROR"]


def test_nav_fail_counts_down_and_clears_itself():
    a = keyed(PODE_KEYS)
    a.force("f1", "pode1", "CONDITION", "nav_fail", "2", 0.0)
    assert a.take_nav_fail() and a.forced_values == {"nav_fail": "1"}
    assert a.take_nav_fail() and a.forced == []
    assert not a.take_nav_fail()


def test_the_test_mode_check_and_the_hook_can_be_given():
    seen = []
    both = [False]
    a = keyed(PAIR_ARM_KEYS, testing=lambda: both[0],
              on_force=lambda *args: seen.append(args))
    assert a.force("f1", "pode1", "STATE", "ERROR", "r", 0.0).reason == "NOT_TEST_MODE"
    both[0] = True
    assert a.force("f2", "pode1", "STATE", "ERROR", "r", 0.0).accepted
    assert a.force("f3", "pode1", "CLEAR", "ERROR", "", 0.0).accepted
    assert seen == [("STATE", "ERROR", "r"), ("CLEAR", "ERROR", "")]
    s = keyed(SHIP_ARM_KEYS)
    assert s.force("s1", "pode1", "CONDITION", "swap_fail", "TAKE_FULL", 0.0).accepted
    assert s.force("s2", "pode1", "CONDITION", "swap_fail", "BOTH", 0.0).reason == "NOT_FOUND"


# ---- 사례 파일과 가짜 쪽 키 표 비교 ----

def allowed(rule, value):
    """사례 파일의 값 규칙. 서버 core/admin_commands.py _value_ok와 같은 뜻."""
    if rule == "any":
        return True
    if rule == "empty":
        return value == ""
    if rule == "int>=1":
        return value.isascii() and value.isdigit() and int(value) >= 1
    assert rule.startswith("one_of:"), f"unknown rule {rule}"
    return value in rule.removeprefix("one_of:").split(",")


def test_the_fake_key_tables_match_the_shared_cases_file():
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    wanted = {robot: {} for robot in TABLES}
    for row in cases:
        for robot in row["robots"]:
            wanted[robot][(row["kind"], row["key"])] = row["rule"]
    values = {"", "x", "0", "1", "3", "mnms"}
    for rules in wanted.values():
        for rule in rules.values():
            values.update(rule.partition(":")[2].split(","))
    for robot, table in TABLES.items():
        assert {(kind, key) for key, (kind, _) in table.items()} == set(wanted[robot]), robot
        for (kind, key), rule in wanted[robot].items():
            for value in sorted(values):
                a = FakeAdmin(robot, "boot-1", keys=table)
                a.mode = "TEST"
                assert a.force("f", robot, kind, key, value, 0.0).accepted == \
                    allowed(rule, value), (robot, kind, key, value)
