"""실제 프로세스로 끝까지: 세우기 프로세스 + 가짜 로봇 중계 + 실물 회차의 상자 자세 재생."""
import json
import os
import signal
import subprocess
import sys
import threading
import time
from importlib.util import find_spec
from pathlib import Path

import pytest
from arm_stand_box import client
from arm_stand_box.settings import PACKAGE
from fake_relay import FakeRelay, Link, wait_until

pytestmark = pytest.mark.skipif(find_spec("torch") is None,
                                reason="torch is only in the stand_box venv")
REAL = json.loads((Path(__file__).parent / "data" / "real_steps.json").read_text(encoding="utf-8"))
SUCCESS = REAL["rl_episode_comp_20261214_172801_ep20s"]["steps"]
FAST = {"period_s = 1.0": "period_s = 0.01", "settle_s = 0.3": "settle_s = 0.01",
        "hold_s = 3.0": "hold_s = 0.3"}


@pytest.fixture
def setup(tmp_path):
    """setup(중계 옵션…) → (중계, 명령). 상자는 실물 성공 회차에서 본 자세를 걸음마다 따른다."""
    relays = []

    def make(*options, port=None, host="127.0.0.1", lying=False, profile_changes=()):
        relay = FakeRelay("--max-step-deg", "30", *options)
        relays.append(relay)
        poses = [{"pos_m": [v / 1000 for v in s["box_mm"]], "quat_wxyz": s["box_quat"]}
                 for s in SUCCESS]
        (tmp_path / "box.json").write_text(json.dumps(poses[:1] if lying else poses))
        text = (PACKAGE / "profiles" / "ep20s_b1.toml").read_text(encoding="utf-8")
        for old, new in {**FAST, **dict(profile_changes)}.items():
            assert old in text
            text = text.replace(old, new)
        (tmp_path / "fast.toml").write_text(text, encoding="utf-8")
        (tmp_path / "config.toml").write_text(f'''
profile = "{tmp_path}/fast.toml"
log_dir = "{tmp_path}/log"
[robot]
host = "{host}"
port = {port(relay) if port else relay.port}
timeout_s = 1.0
[box]
source = "replay"
replay_file = "{tmp_path}/box.json"
''', encoding="utf-8")
        return relay, client.worker_command(sys.executable, tmp_path / "config.toml")

    yield make
    for relay in relays:
        relay.close()


def go(command, at=None, act=None, reason=lambda: None, timeout_s=60):
    """at(사건)이 참인 첫 사건에서 act(프로세스)를 부른다."""
    events, processes, done = [], [], []

    def on_event(event):
        events.append(event)
        if at and not done and at(event):
            done.append(True)
            act(processes[0])

    result = client.run(command, on_event, reason, timeout_s, on_start=processes.append,
                        on_log=lambda line: print("worker:", line))
    assert processes[0].poll() is not None
    return result, events


def steps_sent(relay):
    return [v for kind, v in relay.state()["log"] if kind == "send"]


def second_step(event):
    return event["event"] == "step" and event["step"] == 1


def test_a_normal_run_repeats_the_real_success(setup, tmp_path):
    """실물 성공 회차의 상자 자세와 도착 관절각을 되풀이하면, 보내는 명령도 그때와 같고 상자가 선다."""
    ends = [None, None, *(s["q"] for s in SUCCESS)]          # 홈 · index 0은 명령대로, 그 뒤는 실물 기록
    (tmp_path / "ends.json").write_text(json.dumps(ends))
    relay, command = setup("--dry-run-deg-per-s", "400",
                           "--dry-run-ends", str(tmp_path / "ends.json"))
    result, events = go(command)
    assert result["success"] is True, result
    assert result["steps"] == 20 and 80 < result["tilt_deg"] < 100
    assert [e["phase"] for e in events if e["event"] == "phase"] == \
        ["DETECTING", "STANDING", "VERIFYING"]
    state = relay.state()
    assert state["moving"] is False and "stop" not in [kind for kind, _ in state["log"]]
    sent = steps_sent(relay)
    assert len(sent) == 3 + len(SUCCESS)
    for command_sent, real in zip(sent[3:], SUCCESS, strict=True):
        assert command_sent == pytest.approx(real["q_cmd"], abs=1e-3)
    rows = [json.loads(line) for line in next((tmp_path / "log").glob("*.jsonl")).open()]
    assert rows[0]["policy_sha256"] and rows[-1]["kind"] == "result"


def test_a_standing_box_lets_the_arm_go_home(setup, tmp_path):
    """실물 성공 회차의 끝 자세에서 정한 길로 HOME까지 간다."""
    ends = [None, None, *(s["q"] for s in SUCCESS)]
    (tmp_path / "ends.json").write_text(json.dumps(ends))
    relay, command = setup("--dry-run-deg-per-s", "400", "--dry-run-ends", str(tmp_path / "ends.json"))
    result, _ = go([*command, "--return-home"])
    assert result["success"] is True and result["home"] is True, result
    last, back_off, home = steps_sent(relay)[-3:]             # 마지막 걸음은 명령한 자리에 도착한다
    assert len(steps_sent(relay)) == 3 + len(SUCCESS) + 2
    assert [round(a - b, 3) for a, b in zip(back_off, last, strict=True)] == [0, 15, 0, -10, 0, 0]
    assert home == [0.0] * 6 and max(map(abs, relay.state()["angles"])) == 0
    rows = [json.loads(line) for line in next((tmp_path / "log").glob("*.jsonl")).open()]
    assert next(r for r in rows if r["kind"] == "return_home")["clear"] is True


def test_a_box_that_stays_down_fails(setup):
    _, command = setup("--dry-run-deg-per-s", "400", lying=True,
                       profile_changes={"steps = 20": "steps = 2"}.items())
    result, _ = go(command)
    assert (result["reason"], result["code"]) == ("STAND_FAILED", "not_standing")


@pytest.mark.parametrize("phase", ["start", "steps"])
def test_stopping_while_the_arm_moves(setup, phase):
    """느린 가짜 로봇이 움직이는 중에 멈춘다: 시작 자세로 가는 동안과 정책 걸음 동안."""
    relay, command = setup("--dry-run-deg-per-s", "40")
    pressed = []

    def press(_):
        threading.Timer(1.0 if phase == "start" else 0.1, lambda: pressed.append(time.monotonic())
                        ).start()

    def at(event):
        return event.get("phase") == "DETECTING" if phase == "start" else event["event"] == "step"

    result, _ = go(command, at, press, lambda: bool(pressed))
    took = time.monotonic() - pressed[0]
    assert (result["reason"], result["code"]) == ("STOPPED", "stop_requested")
    assert result["stop_confirmed"] is True
    state = relay.state()
    assert state["moving"] is False and state["log"][-1][0] == "stop"
    goal = steps_sent(relay)[-1]
    assert max(abs(a - b) for a, b in zip(state["angles"], goal, strict=True)) > 1, \
        "stopped on the way, not at the goal"
    assert took < 1.5


def test_a_cut_network_stops_both_sides(setup):
    links = []

    def through_link(relay):
        links.append(Link(relay.port))
        return links[0].port

    relay, command = setup("--dry-run-deg-per-s", "40", port=through_link)
    result, _ = go(command, second_step, lambda _: threading.Timer(0.1, links[0].cut).start())
    assert (result["reason"], result["code"]) == ("ARM_FAULT", "robot_link")
    assert result["stop_confirmed"] is False
    state = relay.state()
    assert state["moving"] is False and state["log"][-1][0] == "stop"
    assert any("client gone: stop()" in line for line in relay.output)
    links[0].close()


def test_a_frozen_relay_ends_the_run_in_time(setup):
    relay, command = setup("--dry-run-deg-per-s", "400")
    result, _ = go(command, second_step, lambda _: relay.freeze())
    assert (result["reason"], result["code"]) == ("ARM_FAULT", "robot_link")
    assert result["stop_confirmed"] is False
    relay.thaw()
    assert relay.state()["moving"] is False


def test_a_killed_relay_is_a_fault(setup):
    relay, command = setup("--dry-run-deg-per-s", "400")
    result, _ = go(command, second_step, lambda _: relay.close())
    assert (result["reason"], result["code"]) == ("ARM_FAULT", "robot_link")


def test_a_killed_worker_leaves_a_stopped_robot(setup):
    relay, command = setup("--dry-run-deg-per-s", "40")
    result, _ = go(command, second_step,
                   lambda p: threading.Timer(0.1, p.send_signal, [signal.SIGKILL]).start())
    assert (result["reason"], result["code"]) == ("ARM_FAULT", "worker_died")
    assert result["detail"]["exit_code"] == -signal.SIGKILL
    state = relay.state()
    assert state["moving"] is False and state["log"][-1][0] == "stop"


def test_a_frozen_worker_is_killed_and_the_robot_stops(setup, monkeypatch):
    monkeypatch.setattr(client, "STOP_GRACE_S", 1.0)
    relay, command = setup("--dry-run-deg-per-s", "40")
    frozen = []

    def freeze(process):
        process.send_signal(signal.SIGSTOP)
        frozen.append(True)

    result, _ = go(command, second_step, freeze, lambda: bool(frozen))
    assert (result["reason"], result["code"]) == ("ARM_FAULT", "worker_killed")
    assert relay.state()["moving"] is False


def test_a_killed_caller_stops_the_robot_and_the_worker(setup, tmp_path):
    """Phony 노드처럼 부르는 쪽이 갑자기 죽어도 세우기 프로세스가 로봇을 멈추고 스스로 끝난다."""
    relay, command = setup("--dry-run-deg-per-s", "40")
    caller = tmp_path / "caller.py"
    caller.write_text(f'''
from arm_stand_box import client
client.run({command!r}, lambda e: print(e["event"], flush=True), lambda: False, 60,
           on_start=lambda p: print("pid", p.pid, flush=True))
''')
    parent = subprocess.Popen([sys.executable, str(caller)], stdout=subprocess.PIPE, text=True,
                              env={**os.environ, "PYTHONPATH": str(PACKAGE.parent)})
    worker_pid = int(parent.stdout.readline().split()[1])
    while parent.stdout.readline().strip() != "step":
        assert parent.poll() is None
    parent.kill()
    parent.wait()
    wait_until(lambda: not Path(f"/proc/{worker_pid}/cmdline").exists()
               or not Path(f"/proc/{worker_pid}/cmdline").read_bytes())
    state = relay.state()
    assert state["moving"] is False and state["log"][-1][0] == "stop"


def test_the_total_time_limit_stops_the_robot(setup):
    relay, command = setup("--dry-run-deg-per-s", "20")
    result, _ = go(command, timeout_s=5)
    assert (result["reason"], result["code"]) == ("ARM_FAULT", "timeout")
    assert relay.state()["moving"] is False


# ---- 실물 로봇을 막는 장치 ----
class RealLooking:
    """자기가 실물이라고 답하는 중계. 받은 명령을 모두 적는다."""

    def __init__(self):
        import socket
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        self.commands = []
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        conn, _ = self.server.accept()
        stream = conn.makefile("rwb")
        for line in stream:
            request = json.loads(line)
            self.commands.append(request["cmd"])
            answer = {"ok": True, "id": request["id"], "dry_run": False, "max_step_deg": 30}
            stream.write((json.dumps(answer) + "\n").encode())
            stream.flush()


def test_a_real_robot_is_refused_before_any_command(setup):
    real = RealLooking()
    _, command = setup(port=lambda _: real.port)
    result, _ = go(command)
    assert (result["reason"], result["code"]) == ("NOT_READY", "real_robot_not_allowed")
    assert real.commands == ["ping"]


def test_pick_load_without_its_settings_moves_nothing(setup):
    """--pick-load인데 설정 [pick]의 영점 · 녹화 자세가 없으면 중계에 붙기 전에 끝낸다."""
    relay, command = setup()
    result, _ = go([*command, "--pick-load"])
    assert result["reason"] == "NOT_READY" and result["code"].startswith("pick_load_not_ready")
    assert not result["moved"] and relay.state()["log"] == []


def test_a_stood_box_goes_on_to_the_pick_through_the_real_relay_code(setup, tmp_path):
    """세운 뒤 HOME 없이 집기로 넘어가 상자 위까지 가고 그리퍼를 닫는다(가짜 로봇 중계 = 실물 중계 코드).

    가짜 로봇의 그리퍼는 명령값(닫기 20)을 그대로 돌려주므로 상자를 쥔 값이 나오지 않는다 → 빈손으로 보고 멈춘다.
    """
    import numpy as np
    from arm_stand_box.motion import pick_geom as pg
    from arm_stand_box.settings import PickParams
    ends = [None, None, *(s["q"] for s in SUCCESS)]          # 세우기는 실물 성공 회차대로, 그 뒤는 명령대로
    (tmp_path / "ends.json").write_text(json.dumps(ends))
    relay, command = setup("--dry-run-deg-per-s", "400", "--dry-run-ends", str(tmp_path / "ends.json"))
    zero = [-0.46, -4.86, 1.68, -0.06, 0.0, 0.0]
    last = SUCCESS[-1]["box_mm"]
    plan = pg.plan_grasp(pg.Frame(zero), last[0], last[1], 0.9, PickParams())
    up = plan["lift"] + [0, 25, 0, -20, 0, 0]
    place = np.array([95, *up[1:]]) + [0, -5, 0, 0, 0, 0]
    poses = {"carry": [up.tolist(), [95, *up[1:]]], "place": place.tolist(),
             "exit": [(place + [0, 10, 0, 0, 0, 0]).tolist()], "home_path": []}
    (tmp_path / "poses.json").write_text(json.dumps(poses))
    with open(tmp_path / "config.toml", "a", encoding="utf-8") as f:
        f.write(f'[pick]\nzero_offset_deg = {zero}\nposes_file = "{tmp_path}/poses.json"\n'
                "measure_s = 0.2\nmeasure_min_frames = 2\n")
    result, events = go([*command, "--pick-load"], timeout_s=120)
    phases = [e["phase"] for e in events if e["event"] == "phase"]
    assert phases[:4] == ["DETECTING", "STANDING", "VERIFYING", "PICKING"] and "LOADING" not in phases
    assert result["picked"] and (result["reason"], result["code"], result["box_at"]) == \
        ("PICK_FAILED", "grip_failed", "PLATE"), result
    log = relay.state()["log"]
    grips = [v for kind, v in log if kind == "gripper"]
    assert grips[-2:] == [100, 20]                       # 상자 위로 가기 전에 열고, 내려가서 닫음
    assert result["stop_sent"] and result["stop_confirmed"]


def test_no_host_means_no_connection(setup):
    _, command = setup(host="")
    result, _ = go(command)
    assert (result["reason"], result["code"]) == ("NOT_READY", "robot_host_not_set")


def test_a_relay_with_a_smaller_step_limit_is_refused(setup):
    relay, command = setup("--max-step-deg", "15")
    result, _ = go(command)
    assert result["code"] == "relay_max_step_too_small" and relay.state()["log"] == []
