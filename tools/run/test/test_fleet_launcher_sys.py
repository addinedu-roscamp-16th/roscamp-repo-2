"""주행 관제 실행 창의 명령 실행(fleet_launcher_sys) 시험. 가짜 실행기 · 가짜 /proc로 ROS 없이 돈다.

설계: docs/superpowers/specs/2026-12-18-fleet-launcher-design.md
"""
import os
import subprocess
import time
from pathlib import Path

import pytest
from fleet_launcher_core import SESSION, Choice, Observation
from fleet_launcher_sys import CheckError, Probe, default_runner, local_blockers, observe, prechecks

NO_SESSION = (1, "", "can't find session: =iponic-fleet")
NO_SERVER = (1, "", "no server running on /tmp/tmux-1000/default")
FM = "/w/install/fleet_manager/lib/fleet_manager/fleet_manager_node"
TREE = [(200, 100, ["bash"]),
        (300, 200, ["/usr/bin/python3", "/opt/ros/jazzy/bin/ros2", "launch", "x"]),
        (400, 300, ["/usr/bin/python3", FM]),
        (500, 300, ["/w/install/estop/lib/estop/estop_node"]),
        (900, 800, ["bash"]),
        (910, 900, ["/usr/bin/python3", FM])]

def make_proc(root, pid, ppid, argv):
    d = root / str(pid)
    d.mkdir(parents=True)
    (d / "stat").write_text(f"{pid} (x) S {ppid} 1 1 0 -1\n")
    (d / "cmdline").write_bytes(b"".join(a.encode() + b"\0" for a in argv))

class FakeRun:
    def __init__(self, answers):           # {명령 앞부분 튜플: (rc, stdout, stderr) 또는 예외}
        self.answers, self.calls = answers, []

    def __call__(self, cmd, timeout):
        self.calls.append((cmd, timeout))
        keys = [k for k in self.answers if tuple(cmd[:len(k)]) == k]
        a = self.answers[max(keys, key=len)] if keys else (0, "", "")
        if isinstance(a, BaseException):
            raise a
        return subprocess.CompletedProcess(cmd, a[0], a[1], a[2])

def probe(tmp_path, overrides=None, tree=TREE):
    root = tmp_path / "proc"
    root.mkdir()
    for pid, ppid, argv in tree:
        make_proc(root, pid, ppid, argv)
    run = FakeRun({("tmux", "has-session"): (0, "", ""),
                   ("tmux", "list-panes", "-a"): (0, "200 iponic-fleet\n900 iponic-fake\n", ""),
                   ("tmux", "list-panes", "-s"): (0, "200\n", ""),
                   ("bash", "-c"): (0, "/service_bridge\n---SERVICES---\n", ""),
                   **(overrides or {})})
    return Probe(Path("/r"), run, proc_root=root), run

def test_observe_on(tmp_path):
    assert observe(probe(tmp_path)[0]) == Observation(True, True, True)

def test_observe_only_session_descendants(tmp_path):    # 다른 세션(900)의 관제는 세지 않음
    p, _ = probe(tmp_path, {("tmux", "list-panes", "-s"): (0, "900\n", "")})
    assert observe(p) == Observation(True, True, False)

def test_observe_no_session(tmp_path):
    p, run = probe(tmp_path, {("tmux", "has-session"): NO_SESSION})
    assert observe(p) == Observation(False, False, False)
    assert not any(c[0][:3] == ["tmux", "list-panes", "-s"] for c in run.calls)

def test_session_exists_socket_error_raises(tmp_path):
    p, _ = probe(tmp_path, {("tmux", "has-session"): (1, "", "error connecting to /tmp/tmux-1000/default (Permission denied)")})
    with pytest.raises(CheckError):
        p.session_exists()

def test_pane_sessions_no_server(tmp_path):
    p, _ = probe(tmp_path, {("tmux", "list-panes", "-a"): NO_SERVER})
    assert p.pane_sessions() == {}

def test_pane_sessions_other_error_raises(tmp_path):
    p, _ = probe(tmp_path, {("tmux", "list-panes", "-a"): (1, "", "unknown format")})
    with pytest.raises(CheckError):
        p.pane_sessions()

def test_local_blockers_names_other_session(tmp_path):
    p, _ = probe(tmp_path, {("tmux", "has-session"): NO_SESSION,
                            ("tmux", "list-panes", "-a"): (0, "900 iponic-fake\n", "")})
    b = local_blockers(p)
    assert any("iponic-fake" in x and "주행 관제" in x for x in b)
    assert any("프로세스 400" in x for x in b)              # 세션 밖(200은 창이 아님)

def test_local_blockers_port(tmp_path):
    p, _ = probe(tmp_path, {("tmux", "has-session"): NO_SESSION,
                            ("ss", "-ltnH"): (0, "LISTEN 0 5 0.0.0.0:8100 0.0.0.0:*\n", "")}, tree=[])
    assert local_blockers(p) == ["비상정지 포트 8100을 다른 프로그램이 쓰고 있습니다"]

def test_local_blockers_ss_error_blocks(tmp_path):
    p, _ = probe(tmp_path, {("tmux", "has-session"): NO_SESSION,
                            ("ss", "-ltnH"): (0, "", "Cannot open netlink socket: Permission denied")}, tree=[])
    b = local_blockers(p)
    assert len(b) == 1 and "확인하지 못했습니다" in b[0]

def test_prechecks_skips_network_when_local_blocked(tmp_path):
    p, run = probe(tmp_path, {("tmux", "has-session"): NO_SESSION})
    blockers, _ = prechecks(p, Choice(server="1.2.3.4:11811"), Path("/w"))
    assert blockers and not any(c[0][0] == "bash" for c in run.calls)

def test_prechecks_network_timeout_blocks(tmp_path):
    p, run = probe(tmp_path, {("tmux", "has-session"): NO_SESSION,
                              ("bash", "-c"): subprocess.TimeoutExpired("bash", 15)}, tree=[])
    blockers, _ = prechecks(p, Choice(server="1.2.3.4:11811"), Path("/w"))
    assert blockers == ["망의 노드 목록을 15초 안에 읽지 못했습니다. 디스커버리 서버 주소와 망을 확인하세요"]
    cmd, timeout = [c for c in run.calls if c[0][0] == "bash"][0]
    assert timeout == 15
    for part in ("FLEET_DS=1.2.3.4:11811", "FLEET_DOMAIN_ID=6", "FLEET_LOCAL=0", "--no-daemon",
                 "--include-hidden-services"):
        assert part in cmd[2]

def test_prechecks_clean_rechecks_local(tmp_path):
    p, run = probe(tmp_path, {("tmux", "has-session"): NO_SESSION}, tree=[])
    assert prechecks(p, Choice(server="1.2.3.4:11811"), Path("/w")) == ([], [])
    assert sum(c[0][:2] == ["tmux", "has-session"] for c in run.calls) == 2

def test_prechecks_session_exists(tmp_path):
    p, _ = probe(tmp_path)
    blockers, _ = prechecks(p, Choice(server="1.2.3.4:11811"), Path("/w"))
    assert blockers == ["이미 실행 중입니다"]

def test_network_parses_two_lists(tmp_path):
    p, _ = probe(tmp_path, {("bash", "-c"): (0, "/a\n/b\n---SERVICES---\n/p/_action/send_goal\n", "")})
    assert p.network(Path("/w"), "1.2.3.4:11811") == ({"/a", "/b"}, {"/p/_action/send_goal"})

def test_start_targets_new_pane(tmp_path):
    p, run = probe(tmp_path, {("tmux", "new-session"): (0, "%7\n", "")})
    p.start("echo 1")
    cmds = [c[0] for c in run.calls]
    new = cmds[0]
    assert new[:2] == ["tmux", "new-session"] and new[-1] == "bash"
    for part in (["-d"], ["-P"], ["-F", "#{pane_id}"], ["-s", SESSION], ["-n", "fleet"], ["-c", "/r"]):
        assert any(new[i:i + len(part)] == part for i in range(len(new)))
    assert cmds[1:] == [["tmux", "send-keys", "-t", "%7", "-l", "echo 1"],
                        ["tmux", "send-keys", "-t", "%7", "Enter"]]

def test_start_failure_raises(tmp_path):
    p, _ = probe(tmp_path, {("tmux", "new-session"): (1, "", "duplicate session: iponic-fleet")})
    with pytest.raises(RuntimeError, match="duplicate"):
        p.start("echo 1")

def test_stop_calls_stop_script(tmp_path):
    p, run = probe(tmp_path)
    p.stop()
    assert run.calls[-1] == (["/r/tools/run/stop_1cha.sh", SESSION], 60)

def test_default_runner_strips_tmux_env(monkeypatch):
    monkeypatch.setenv("TMUX_SOCKET", "other")
    monkeypatch.setenv("TMUX", "/tmp/tmux-1000/other,1,0")
    r = default_runner(["bash", "-c", 'echo "[${TMUX_SOCKET:-}][${TMUX:-}]"'], 5)
    assert r.returncode == 0 and r.stdout == "[][]\n"

def test_default_runner_timeout_kills_group(tmp_path):
    f = tmp_path / "pid"
    with pytest.raises(subprocess.TimeoutExpired):
        default_runner(["bash", "-c", f"sleep 30 & echo $! > {f}; wait"], 1)
    pid = int(f.read_text())
    for _ in range(20):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    else:
        pytest.fail("검사 셸 아래 자식이 남음")

def test_observe_reads_session_age(tmp_path):
    p, run = probe(tmp_path, {("tmux", "display-message"): (0, "1000\n", "")})
    p.clock = lambda: 1012.0
    assert observe(p) == Observation(True, True, True, age_s=12.0)
    # tmux 3.4: display-message는 창 대상이라 "=세션:"이어야 값이 나온다("=세션"은 빈 글)
    assert ["tmux", "display-message", "-p", "-t", f"={SESSION}:", "#{session_created}"] in [c[0] for c in run.calls]

def test_prechecks_network_command_error_says_why(tmp_path):   # 시간 초과와 명령 오류를 가름
    p, _ = probe(tmp_path, {("tmux", "has-session"): NO_SESSION,
                            ("bash", "-c"): (1, "", "line 1\nsetup.bash: No such file\n")}, tree=[])
    blockers, _ = prechecks(p, Choice(server="1.2.3.4:11811"), Path("/w"))
    assert len(blockers) == 1 and "15초" not in blockers[0]
    assert "setup.bash: No such file" in blockers[0] and "디스커버리 서버 주소" in blockers[0]

def test_network_reads_nodes_and_services_together(tmp_path):   # 두 목록을 함께 읽어 시간 여유
    p, run = probe(tmp_path)
    p.network(Path("/w"), "1.2.3.4:11811")
    script = [c for c in run.calls if c[0][0] == "bash"][0][0][2]
    assert "ros2 node list" in script and "&" in script.split("ros2 node list")[1].split("ros2 service list")[0]
    assert "wait" in script

def test_start_send_failure_removes_session(tmp_path):   # 반쯤 만든 세션을 남기지 않음
    p, run = probe(tmp_path, {("tmux", "new-session"): (0, "%7\n", ""),
                              ("tmux", "send-keys"): (1, "", "no space")})
    with pytest.raises(RuntimeError, match="no space"):
        p.start("echo 1")
    assert run.calls[-1][0] == ["tmux", "kill-session", "-t", f"={SESSION}"]
