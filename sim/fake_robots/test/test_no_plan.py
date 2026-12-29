"""길 만들기 실패 고장(no_plan)과 재시도 흉내. ROS 없이 Motion 위에서 돈다."""
import math

import pytest
from fake_robots.motion import Motion
from fake_robots.nav_goal_drive import NavGoalDrive
from fake_robots.no_plan import BT_GIVE_UP_S, NoPlan
from fake_robots.scenario import ScenarioError, load_scenario, parse_scenario
from fake_robots.scenario_cfg import Fault
from fake_robots.world.free_space import FreeSpace
from fleet_core.fleet_map import load_fleet_map

SITE = load_fleet_map("v7")
RADIUS = 0.08
SPACE = FreeSpace(SITE, RADIUS)
DT = 0.05
P1, GOAL = SITE.node_pose("P-1"), SITE.node_pose("P-2")


class Rig:
    """노드의 _move_step에서 길 만들기 쪽만."""

    def __init__(self, retry, until=math.inf, own_cell=False):
        self.np, self.m, self.t = NoPlan(retry), Motion(*P1), 0.0
        self.fault, self.until = Fault(0.0, "pode1", "no_plan", own_cell=own_cell), until
        self.steps, self.lows = [], self.m.x
        self.goal()

    def goal(self):
        self.nav = NavGoalDrive(SPACE, RADIUS, GOAL, self.t, (self.m.x, self.m.y))
        self.m.clear_target()

    def run(self, seconds):
        end = self.t + seconds
        while self.t < end:
            self.t += DT
            if self.np.reports and (not self.steps or self.steps[-1] != self.np.reports):
                self.steps.append(self.np.reports)
            if self.np.holds(self.t, DT, self.nav, self.m):
                continue
            fault = self.fault if self.t < self.until else None
            if not self.np.active(fault, (self.m.x, self.m.y)):
                fault = None
            if self.nav.update(self.t, self.m, (), fault is not None) or (
                    self.nav.planned is not None and self.np.planned(
                        self.t, self.nav, self.m, self.nav.planned, fault)):
                return "NAV_ABORTED"
            if self.nav.arrived(self.m):
                return "ARRIVED"
            self.m.step(DT, 0.2)
        return None


def test_off_stands_blocked_and_aborts_like_the_behaviour_tree():
    rig = Rig(False)
    assert rig.run(BT_GIVE_UP_S - 1.0) is None
    assert rig.nav.blocked(rig.t) and rig.steps == []
    assert rig.run(3.0) == "NAV_ABORTED"


def test_off_keeps_counting_when_the_fleet_changes_the_goal():
    rig = Rig(False)
    rig.run(20.0)
    rig.goal()
    assert rig.run(8.0) == "NAV_ABORTED"


def test_on_drives_again_when_the_aisle_is_cleared():
    rig = Rig(True, until=8.0)
    assert rig.run(30.0) == "ARRIVED"
    assert "wait" in rig.steps and "backup" not in rig.steps


def test_on_leaves_a_blocked_own_cell_by_backing_up_once():
    rig = Rig(True, own_cell=True)
    assert rig.run(30.0) == "ARRIVED"
    assert rig.steps.count("backup") == 1 and "wait" not in rig.steps


def test_on_shows_blocked_after_three_waits_and_then_acts_like_off():
    rig = Rig(True)
    assert rig.run(20.0) is None
    assert rig.steps.count("wait") == 3 and rig.np.reports == "" and rig.nav.blocked(rig.t)
    rig.goal()
    assert rig.run(5.0) is None
    assert rig.run(BT_GIVE_UP_S) == "NAV_ABORTED" and rig.steps.count("wait") == 3


def test_a_way_blocked_by_another_robot_is_not_ended_by_this_fault():
    np, m = NoPlan(False), Motion(*P1)
    assert not any(np.planned(float(t), None, m, False, None) for t in range(60))


def test_the_scenario_reads_the_switch_and_refuses_bad_faults():
    base = {"robots": {"pode1": {"start": "P-1"}}, "map": "v7"}
    assert parse_scenario(base, SITE).plan_fail_retry is False
    assert parse_scenario({**base, "plan_fail_retry": True}, SITE).plan_fail_retry is True
    for fault in ({"type": "no_plan"}, {"type": "blocked", "duration_s": 1, "own_cell": True}):
        with pytest.raises(ScenarioError):
            parse_scenario({**base, "faults": [{"at_s": 0, "robot": "pode1", **fault}]}, SITE)


@pytest.mark.parametrize("name", ["clears", "clears_early", "stays", "stays_early", "own_cell"])
def test_the_scenario_pairs_differ_only_in_the_switch(name):
    from pathlib import Path
    folder = Path(__file__).resolve().parents[1] / "scenarios"
    on, off = (load_scenario(folder / f"no_plan_{name}_{sw}.yaml") for sw in ("on", "off"))
    assert on.plan_fail_retry and not off.plan_fail_retry
    assert (on.faults, on.orders, on.robots) == (off.faults, off.orders, off.robots)
