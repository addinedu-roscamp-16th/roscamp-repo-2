"""운영 화면 상태 읽기 · 명령 실행(ops_sys) 시험. 가짜 실행기 · 가짜 /proc로 ROS · docker 없이 돈다.

계획: docs/superpowers/plans/2026-12-22-ops-screen.md Task 5
"""
import json
import os
import subprocess
import time
from dataclasses import replace
from pathlib import Path

import ops_sys
import pytest
from fleet_launcher_core import ALWAYS_NODES, Choice, default_server
from fleet_launcher_sys import NET_ERROR
from ops_core import (
    BRIDGE_CONTAINER,
    CENTRAL_CONTAINER,
    ESTOP_SEEN,
    FLEET_CONTAINER,
    NO_SESSION,
    REAL_WARNING,
    Action,
    BridgeState,
    DbState,
    Health,
    PodeInput,
    PodeState,
    blockers,
    session_name,
)
from ops_sys import OpsProbe, is_bridge_argv

REPO = Path("/r")
LOCAL_URL = "http://127.0.0.1:8100/estop"
COMPOSE = ["docker", "compose", "-f", "/r/design/db/compose.yaml"]
SCRIPT = "/r/tools/run/bridge_docker.sh"
ENV = {"IPONIC_DB_DSN": "service=ifp_test", "IPONIC_MY_DOMAIN": "45"}
BRIDGE = ["/usr/bin/python3", "-m", "service_bridge.main"]
FM = "/w/install/fleet_manager/lib/fleet_manager/fleet_manager_node"
PG_LINE = json.dumps({"Service": "pg", "Name": "db-pg-1", "State": "running"})
NO_DAEMON = (1, "", "Cannot connect to the Docker daemon at unix:///var/run/docker.sock")
NO_OBJECT = (1, "", "error: no such object: iponic-bridge-bridge-1")
NO_SERVER = (1, "", "no server running on /tmp/tmux-1000/default")

BASE = {
    ("docker", "compose", "-f", "/r/design/db/compose.yaml", "ps"): (0, PG_LINE + "\n", ""),
    ("docker", "compose", "-f", "/r/design/db/compose.yaml", "exec"): (0, "accepting connections\n", ""),
    ("docker", "ps"): (0, "db-pg-1\n", ""),
    ("docker", "inspect"): NO_OBJECT,
    ("ss",): (0, "", ""),
    ("tmux", "has-session"): (1, "", "can't find session: =iponic-fleet"),
    ("tmux", "list-panes", "-a"): (0, "", ""),
}


def make_proc(root, pid, ppid, argv):
    d = root / str(pid)
    d.mkdir(parents=True)
    (d / "stat").write_text(f"{pid} (x) S {ppid} 1 1 0 -1\n")
    (d / "cmdline").write_bytes(b"".join(a.encode() + b"\0" for a in argv))


class FakeRun:
    """{명령 앞부분 튜플: (rc, stdout, stderr) 또는 예외}. 가장 긴 앞부분이 이김."""

    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def _answer(self, cmd):
        keys = [k for k in self.answers if tuple(cmd[:len(k)]) == k]
        a = self.answers[max(keys, key=len)] if keys else (0, "", "")
        if isinstance(a, BaseException):
            raise a
        return subprocess.CompletedProcess(cmd, a[0], a[1], a[2])

    def __call__(self, cmd, timeout):
        self.calls.append((cmd, timeout))
        return self._answer(cmd)


class FakeExec(FakeRun):
    def __call__(self, cmd, timeout, env):
        self.calls.append((cmd, timeout, dict(env)))
        return self._answer(cmd)


class Http:
    def __init__(self, answer=None):
        self.answer, self.urls = answer, []

    def __call__(self, url, timeout):
        self.urls.append(url)
        return self.answer


class Host:
    def __init__(self, ok=True):
        self.ok, self.addrs = ok, []

    def __call__(self, addr, timeout):
        self.addrs.append(addr)
        return self.ok


def make(tmp_path, overrides=None, tree=(), http=None, host=None, exec_answers=None, repo=REPO):
    root = tmp_path / "proc"
    root.mkdir()
    for pid, ppid, argv in tree:
        make_proc(root, pid, ppid, argv)
    overrides = overrides or {}
    # 짧은 앞부분으로 덮으면(예: ("docker",)) 그 아래 기본 답을 지워 덮은 답이 이기게 함
    base = {k: v for k, v in BASE.items() if not any(k[:len(o)] == o for o in overrides)}
    run = FakeRun({**base, **overrides})
    ex = FakeExec(exec_answers or {})
    p = OpsProbe(repo, run, proc_root=root, http_get=http or Http(), host_ok=host or Host(),
                 home=tmp_path / "home", exec_cmd=ex)
    p.clock = lambda: 100.0
    return p, run, ex


def docker_calls(run, ex):
    return [c[0] for c in run.calls + ex.calls if c[0][0] == "docker"]


# ---- argv ----

def test_is_bridge_argv():
    assert is_bridge_argv(BRIDGE)
    assert is_bridge_argv(["python3", "-u", "-m", "service_bridge.main", "--x"])
    assert not is_bridge_argv(["python3", "-m", "service_bridge.other"])
    assert not is_bridge_argv(["vim", "service_bridge/main.py"])
    assert not is_bridge_argv([])


def test_is_bridge_argv_only_python():
    assert not is_bridge_argv(["grep", "-m", "service_bridge.main"])


# ---- DB ----

def test_db_running_and_ready(tmp_path):
    s = make(tmp_path)[0].read_state(ENV)
    assert s.db == DbState(Health.RUNNING, True, ())
    assert s.read_at == 100.0


def test_db_running_not_ready(tmp_path):
    p, _, _ = make(tmp_path, {tuple(COMPOSE + ["exec"]): (1, "no response\n", "")})
    assert p.read_state(ENV).db == DbState(Health.RUNNING, False, ())


def test_db_ps_json_array_form(tmp_path):
    p, _, _ = make(tmp_path, {tuple(COMPOSE + ["ps"]): (0, "[" + PG_LINE + "]\n", "")})
    assert p.read_state(ENV).db.health is Health.RUNNING


def test_db_stopped_when_no_container(tmp_path):
    p, run, _ = make(tmp_path, {tuple(COMPOSE + ["ps"]): (0, "", ""), ("docker", "ps"): (0, "", "")})
    assert p.read_state(ENV).db == DbState(Health.STOPPED, None, ())
    assert not any(c[0][4:5] == ["exec"] for c in run.calls)   # 준비는 묻지 않음


def test_db_exited_is_stopped(tmp_path):
    line = json.dumps({"Service": "pg", "Name": "db-pg-1", "State": "exited"})
    p, _, _ = make(tmp_path, {tuple(COMPOSE + ["ps"]): (0, line + "\n", "")})
    assert p.read_state(ENV).db == DbState(Health.STOPPED, None, ())


def test_db_other_volume_user(tmp_path):
    p, _, _ = make(tmp_path, {tuple(COMPOSE + ["ps"]): (0, "", ""), ("docker", "ps"): (0, "old-pg\n", "")})
    assert p.read_state(ENV).db == DbState(Health.STOPPED, None, ("old-pg",))


def test_db_volume_check_failure_is_unknown(tmp_path):
    p, _, _ = make(tmp_path, {("docker", "ps"): NO_DAEMON})
    assert p.read_state(ENV).db.health is Health.UNKNOWN


def test_db_ps_not_json_is_unknown(tmp_path):
    p, _, _ = make(tmp_path, {tuple(COMPOSE + ["ps"]): (0, "NAME  STATE\n", "")})
    assert p.read_state(ENV).db.health is Health.UNKNOWN


def test_docker_failure_is_unknown(tmp_path):
    p, _, _ = make(tmp_path, {("docker",): NO_DAEMON})
    s = p.read_state(ENV)
    assert s.db.health is Health.UNKNOWN
    assert s.bridge.health is Health.UNKNOWN


def test_docker_timeout_is_unknown(tmp_path):
    p, _, _ = make(tmp_path, {("docker",): subprocess.TimeoutExpired("docker", 10)})
    s = p.read_state(ENV)
    assert s.db.health is Health.UNKNOWN and s.bridge.health is Health.UNKNOWN


# ---- 브리지 ----

def test_bridge_container_running_reads_net(tmp_path):
    env = "PATH=/usr/bin\nIPONIC_NET=real\nIPONIC_WEB_PORT=8000"
    p, _, _ = make(tmp_path, bridge_up(env))
    b = p.read_state(ENV).bridge
    assert (b.health, b.net, b.external) == (Health.RUNNING, "real", ())


def test_bridge_container_exited_is_stopped(tmp_path):
    p, _, _ = make(tmp_path, {box(BRIDGE_CONTAINER): up(0, "IPONIC_NET=local", status="exited")})
    assert p.read_state(ENV).bridge.health is Health.STOPPED


def test_bridge_no_such_object_is_stopped(tmp_path):
    b = make(tmp_path)[0].read_state(ENV).bridge
    assert b == BridgeState(Health.STOPPED, None, (), False, None)


def test_bridge_no_such_object_capitalized(tmp_path):
    p, _, _ = make(tmp_path, {("docker", "inspect"): (1, "", "Error: No such object: iponic-bridge-bridge-1")})
    assert p.read_state(ENV).bridge.health is Health.STOPPED


def test_host_bridge_is_external(tmp_path):
    tree = [(200, 100, ["bash"]), (300, 200, BRIDGE)]
    p, _, _ = make(tmp_path, {("tmux", "list-panes", "-a"): (0, "200 iponic-real\n", "")}, tree=tree)
    b = p.read_state(ENV).bridge
    assert (b.health, b.external) == (Health.EXTERNAL, ("iponic-real",))


def test_container_bridge_process_not_external(tmp_path):
    tree = [(200, 100, ["bash"]), (700, 650, BRIDGE)]   # 컨테이너 안 프로세스: tmux 자손 아님
    p, _, _ = make(tmp_path, {("tmux", "list-panes", "-a"): (0, "200 iponic-fleet\n", ""),
                              **bridge_up("IPONIC_NET=local")}, tree=tree)
    b = p.read_state(ENV).bridge
    assert (b.health, b.external) == (Health.RUNNING, ())


def test_untracked_bridge_process_is_external_when_no_container(tmp_path):
    tree = [(700, 650, BRIDGE)]   # 컨테이너가 없는데 tmux 밖에서 도는 브리지
    p, _, _ = make(tmp_path, tree=tree)
    b = p.read_state(ENV).bridge
    assert (b.health, b.external) == (Health.EXTERNAL, ("프로세스 700",))


def test_tmux_failure_makes_bridge_unknown(tmp_path):
    p, _, _ = make(tmp_path, {("tmux",): (1, "", "error connecting (Permission denied)")})
    assert p.read_state(ENV).bridge.health is Health.UNKNOWN


def test_tmux_no_server_is_fine(tmp_path):
    p, _, _ = make(tmp_path, {("tmux",): NO_SERVER})
    assert p.read_state(ENV).bridge.health is Health.STOPPED


def test_bridge_port_busy(tmp_path):
    p, _, _ = make(tmp_path, {("ss",): (0, "LISTEN 0 2048 0.0.0.0:8000 0.0.0.0:*\n", "")})
    assert p.read_state(ENV).bridge.port_busy is True


def test_bridge_port_unknown(tmp_path):
    p, _, _ = make(tmp_path, {("ss",): (1, "", "ss: oops")})
    assert p.read_state(ENV).bridge.port_busy is None


def test_bridge_work_state(tmp_path):
    http = Http({"work_state": {"run_mode": "PAUSE"}, "orders": []})
    p, _, _ = make(tmp_path, http=http)
    assert p.read_state(ENV).bridge.work_state == {"run_mode": "PAUSE"}
    assert http.urls == ["http://127.0.0.1:8000/api/snapshot?view=admin"]


def test_bridge_no_http_answer(tmp_path):
    assert make(tmp_path, http=Http(None))[0].read_state(ENV).bridge.work_state is None


def test_bridge_http_without_work_state(tmp_path):
    assert make(tmp_path, http=Http({"x": 1}))[0].read_state(ENV).bridge.work_state is None


# ---- 주행 관제 ----

def test_fleet_off(tmp_path):
    f = make(tmp_path)[0].read_state(ENV).fleet
    assert (f.status, f.external) == ("꺼짐", ())


def test_fleet_host_session_is_external_not_on(tmp_path):
    # 호스트 실행 창이 띄운 주행 관제는 컨테이너가 아니므로 "켜짐"이 아니라 외부 실행
    tree = [(200, 100, ["bash"]), (400, 200, ["/usr/bin/python3", FM]), (500, 200, ["/w/estop_node"])]
    p, _, _ = make(tmp_path, {("tmux", "list-panes", "-a"): (0, "200 iponic-fleet\n", "")}, tree=tree)
    f = p.read_state(ENV).fleet
    assert (f.status, f.external) == ("외부 실행", ("iponic-fleet",))


def test_fleet_other_session_is_external(tmp_path):
    tree = [(900, 800, ["bash"]), (910, 900, ["/usr/bin/python3", FM])]
    p, _, _ = make(tmp_path, {("tmux", "list-panes", "-a"): (0, "900 iponic-fake\n", "")}, tree=tree)
    f = p.read_state(ENV).fleet
    assert (f.status, f.external) == ("외부 실행", ("iponic-fake",))


def test_fleet_check_error_is_unknown(tmp_path):
    p, _, _ = make(tmp_path, {("tmux",): (1, "", "error connecting to /tmp/tmux-1000/default (permission denied)")})
    assert p.read_state(ENV).fleet.status == "확인 불가"


def test_fleet_last_choice(tmp_path):
    path = tmp_path / "home/.config/iponic/fleet_launcher.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"pode": "real", "phody": "mock", "phony": "mock", "server": "10.0.0.5:11811"}))
    f = make(tmp_path)[0].read_state(ENV).fleet
    assert f.last_choice == Choice(False, False, False, True, True, "10.0.0.5:11811")


def test_fleet_no_saved_choice(tmp_path):
    assert make(tmp_path)[0].read_state(ENV).fleet.last_choice is None


# ---- 디스커버리 서버 ----

def test_ds_default_from_repo(tmp_path):
    repo = tmp_path / "repo"
    (repo / "tools/net").mkdir(parents=True)
    (repo / "tools/net/net_ds.sh").write_text("DS_FLEET=192.168.0.252:11811\n")
    host = Host(False)
    s = make(tmp_path, host=host, repo=repo)[0].read_state(ENV)
    assert (s.ds_addr, s.ds_ok, host.addrs) == ("192.168.0.252:11811", False, ["192.168.0.252:11811"])


def test_ds_uses_saved_server_for_host_check(tmp_path):
    path = tmp_path / "home/.config/iponic/fleet_launcher.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"server": "10.0.0.5:11811"}))
    host = Host(True)
    s = make(tmp_path, host=host)[0].read_state(ENV)
    assert (s.ds_addr, s.ds_ok, host.addrs) == ("10.0.0.5:11811", True, ["10.0.0.5:11811"])


def test_ds_unknown_address(tmp_path):
    host = Host(True)
    s = make(tmp_path, host=host)[0].read_state(ENV)   # /r 에는 net_ds.sh가 없음
    assert (s.ds_addr, s.ds_ok, host.addrs) == ("", None, [])


def test_real_warning_matches_script_defaults(tmp_path):
    repo = Path(__file__).resolve().parents[3]
    compose = ("docker", "compose", "-f", str(repo / "design/db/compose.yaml"))
    db_up = {compose + ("ps",): (0, PG_LINE + "\n", ""), compose + ("exec",): (0, "", "")}
    s = make(tmp_path, db_up, repo=repo)[0].read_state(ENV)
    question = blockers(Action("bridge", "start", "real", server=default_server(repo)), s, ENV, True)[1]
    assert question == REAL_WARNING.format(domain="6", server=default_server(repo))
    assert "도메인 6" in question and default_server(repo) and default_server(repo) in question
    env = {**ENV, "FLEET_DS": "10.0.0.5:11811", "FLEET_DOMAIN_ID": "43"}
    (tmp_path / "b").mkdir()
    s = make(tmp_path / "b", db_up, repo=repo)[0].read_state(env)
    assert blockers(Action("bridge", "start", "real", server="10.0.0.5:11811"), s, env, True)[1] == \
        REAL_WARNING.format(domain="43", server="10.0.0.5:11811")


# ---- 비밀번호 파일 ----

def test_secrets_present(tmp_path):
    repo = tmp_path / "repo"
    p = make(tmp_path, repo=repo)[0]
    assert p.secrets_present() is False
    (repo / "design/db/secrets").mkdir(parents=True)
    (repo / "design/db/secrets/postgres_password").write_text("x")
    assert p.secrets_present() is True


# ---- 실행 ----

def test_run_db_start(tmp_path):
    p, _, ex = make(tmp_path)
    assert p.run_action(Action("db", "start"), ENV)[0] is True
    assert ex.calls[0][:2] == (COMPOSE + ["up", "-d"], 120)


def test_run_db_stop_uses_stop_not_down(tmp_path):
    p, _, ex = make(tmp_path)
    p.run_action(Action("db", "stop"), ENV)
    assert [c[0] for c in ex.calls] == [COMPOSE + ["stop"]]


def test_run_bridge_start_stdin_devnull(tmp_path):
    p, _, ex = make(tmp_path, exec_answers={(SCRIPT,): (0, "켰습니다\n", "")})
    assert p.run_action(Action("bridge", "start", "local"), ENV) == (True, "켰습니다")
    cmd, timeout, env = ex.calls[0]
    assert cmd == [SCRIPT, "local", "up", "-d"] and timeout == 900
    assert env == {**ENV, "IPONIC_ESTOP_URL": LOCAL_URL}   # 비상정지 주소만 더함


def test_default_exec_uses_devnull_and_env(tmp_path, monkeypatch):
    seen = {}

    def fake_run(cmd, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    p = OpsProbe(REPO, FakeRun(BASE), proc_root=tmp_path, home=tmp_path)
    p.run_action(Action("bridge", "start", "local"), ENV)
    assert seen["stdin"] is subprocess.DEVNULL and seen["env"] == {**ENV, "IPONIC_ESTOP_URL": LOCAL_URL}
    assert seen["timeout"] == 900 and seen["cwd"] == REPO


def test_run_bridge_real_adds_flag(tmp_path):
    p, _, ex = make(tmp_path)
    p.run_action(Action("bridge", "start", "real", True), ENV)
    assert ex.calls[0][0] == [SCRIPT, "real", "up", "-d", "--confirmed-real"]


def test_run_bridge_real_unconfirmed_refused(tmp_path):
    p, _, ex = make(tmp_path)
    assert p.run_action(Action("bridge", "start", "real", False), ENV) == \
        (False, "실물 망 확인이 없어 켜지 않습니다")
    assert ex.calls == []


def test_run_bridge_local_never_flag(tmp_path):
    p, _, ex = make(tmp_path)
    p.run_action(Action("bridge", "start", "local", True), ENV)
    assert "--confirmed-real" not in ex.calls[0][0]


def test_run_bridge_stop(tmp_path):
    p, _, ex = make(tmp_path)
    p.run_action(Action("bridge", "stop", None, True), ENV)
    assert ex.calls[0][0] == [SCRIPT, "down"]


def test_run_failure_keeps_last_20_lines(tmp_path):
    out = "".join(f"줄 {i}\n" for i in range(30))
    p, _, _ = make(tmp_path, exec_answers={(SCRIPT,): (1, out, "실패했습니다\n")})
    ok, detail = p.run_action(Action("bridge", "start", "local"), ENV)
    lines = detail.splitlines()
    assert ok is False and len(lines) == 20 and lines[-1] == "실패했습니다" and lines[0] == "줄 11"


def test_run_timeout(tmp_path):
    p, _, _ = make(tmp_path, exec_answers={(SCRIPT,): subprocess.TimeoutExpired(SCRIPT, 900)})
    assert p.run_action(Action("bridge", "start", "local"), ENV) == \
        (False, "900초 안에 끝나지 않았습니다")


def test_run_unknown_action_refused(tmp_path):
    p, _, ex = make(tmp_path)
    assert p.run_action(Action("fleet", "start"), ENV)[0] is False
    assert ex.calls == []


def test_no_down_v_anywhere(tmp_path):
    p, run, ex = make(tmp_path)
    p.read_state(ENV)
    for a in (Action("db", "start"), Action("db", "stop"), Action("bridge", "start", "local"),
              Action("bridge", "start", "real", True), Action("bridge", "stop", None, True)):
        p.run_action(a, ENV)
    for kind in ("db", "bridge", "fleet"):
        p.logs(kind)
    calls = docker_calls(run, ex) + [c[0] for c in ex.calls]
    assert all("-v" not in c and "rm" not in c and "volume" not in c[:3] for c in calls)
    assert not any("down" in c for c in calls if c[:2] == ["docker", "compose"])


# ---- 로그 ----

def test_logs_db(tmp_path):
    p, run, _ = make(tmp_path, {tuple(COMPOSE + ["logs"]): (0, "pg | ready\n", "")})
    assert p.logs("db") == "pg | ready\n"
    assert run.calls[-1][0] == COMPOSE + ["logs", "--tail", "200", "pg"]


def test_logs_bridge_merges_streams(tmp_path):
    p, run, _ = make(tmp_path, {("bash", "-c"): (0, "INFO 시작\n", "")})
    assert p.logs("bridge") == "INFO 시작\n"
    assert run.calls[-1][0] == ["bash", "-c", "docker logs --tail 200 iponic-bridge-bridge-1 2>&1"]


def test_logs_fleet(tmp_path):
    p, run, _ = make(tmp_path, {("bash", "-c"): (0, "fleet 켜짐\n", "")})
    assert p.logs("fleet") == "fleet 켜짐\n"
    assert run.calls[-1][0] == ["bash", "-c", "docker logs --tail 200 iponic-fleet-fleet-1 2>&1"]


def test_logs_failure_is_text(tmp_path):
    p, _, _ = make(tmp_path, {("bash", "-c"): (1, "", "Error: No such container: iponic-fleet-fleet-1")})
    assert p.logs("fleet").startswith("로그를 읽지 못했습니다(")


def test_logs_timeout_is_text(tmp_path):
    p, _, _ = make(tmp_path, {tuple(COMPOSE + ["logs"]): subprocess.TimeoutExpired("docker", 10)})
    assert p.logs("db").startswith("로그를 읽지 못했습니다(")


def test_logs_unknown_target_is_text(tmp_path):
    assert make(tmp_path)[0].logs("nope").startswith("로그를 읽지 못했습니다(")


# ---- 주행 관제 · central 컨테이너 ----

FD = "/r/tools/run/fleet_docker.sh"
INSPECT_FMT = ("{{.State.Status}}|{{.State.Pid}}|{{.State.StartedAt}}|"
               "{{range .Config.Env}}{{println .}}{{end}}")
ESTOP = "/w/install/estop/lib/estop/estop_node"
CENTRAL = "/w/install/central/lib/central/central"
SERVER = "10.0.0.5:11811"
STARTED_90 = "1970-01-01T00:01:30.123456789Z"   # 시험 시계 100초 기준 10초 전
DEVS = (("pode1", "real"), ("pode2", "mock"), ("pode3", "mock"), ("phody", "real"), ("phony", "mock"))


def sub(tmp_path, name):
    d = tmp_path / name
    d.mkdir()
    return d


def box(name):
    return ("docker", "inspect", "-f", INSPECT_FMT, name)


def up(pid, env, status="running", started=STARTED_90):
    return (0, f"{status}|{pid}|{started}|{env}\n\n", "")


FLEET_ENV = (f"IPONIC_NET=real\nIPONIC_FLEET_DS={SERVER}\nIPONIC_FAKE_ROBOTS=pode2 pode3\n"
             "IPONIC_FAKE_ARMS=arm_ship")
FLEET_TREE = [(700, 650, ["sleep"]), (710, 700, ["/usr/bin/python3", FM]), (720, 700, [ESTOP])]


def fleet_up(env=FLEET_ENV, started=STARTED_90):
    return {box(FLEET_CONTAINER): up(700, env, started=started)}


def test_fleet_container_on(tmp_path):
    p, _, _ = make(tmp_path, fleet_up(), tree=FLEET_TREE)
    f = p.read_state(ENV).fleet
    assert (f.status, f.net, f.server, f.external) == ("켜짐", "real", SERVER, ())
    assert f.running == Choice(False, True, True, False, True, SERVER)


def test_fleet_container_starting(tmp_path):
    p, _, _ = make(tmp_path, fleet_up(), tree=[(700, 650, ["sleep"]), (720, 700, [ESTOP])])
    assert p.read_state(ENV).fleet.status == "켜는 중"


def test_fleet_container_fault_when_old_and_half(tmp_path):
    p, _, _ = make(tmp_path, fleet_up(started="1970-01-01T00:00:00Z"),
                   tree=[(700, 650, ["sleep"]), (720, 700, [ESTOP])])
    assert p.read_state(ENV).fleet.status == "이상"


def test_fleet_container_local_net_has_no_server(tmp_path):
    env = "IPONIC_NET=local\nIPONIC_FAKE_ROBOTS=none\nIPONIC_FAKE_ARMS=none"
    p, _, _ = make(tmp_path, fleet_up(env), tree=FLEET_TREE)
    f = p.read_state(ENV).fleet
    assert (f.net, f.server, f.running) == ("local", None, Choice(False, False, False, False, False, ""))


def test_fleet_container_without_net_is_unknown(tmp_path):
    p, _, _ = make(tmp_path, fleet_up("PATH=/usr/bin"), tree=FLEET_TREE)
    assert p.read_state(ENV).fleet.status == "확인 불가"


def test_fleet_container_bad_server_is_none(tmp_path):
    env = "IPONIC_NET=real\nIPONIC_FLEET_DS=not-an-address\nIPONIC_FAKE_ROBOTS=none\nIPONIC_FAKE_ARMS=none"
    p, _, _ = make(tmp_path, fleet_up(env), tree=FLEET_TREE)
    assert p.read_state(ENV).fleet.server is None


def test_fleet_container_exited_is_off(tmp_path):
    p, _, _ = make(tmp_path, {box(FLEET_CONTAINER): up(0, FLEET_ENV, status="exited")})
    f = p.read_state(ENV).fleet
    assert (f.status, f.external) == ("꺼짐", ())


def test_fleet_inspect_failure_is_unknown(tmp_path):
    p, _, _ = make(tmp_path, {box(FLEET_CONTAINER): NO_DAEMON})
    assert p.read_state(ENV).fleet.status == "확인 불가"


def test_host_launcher_fleet_is_external(tmp_path):
    tree = [(200, 100, ["bash"]), (400, 200, ["/usr/bin/python3", FM])]
    p, _, _ = make(tmp_path, {("tmux", "list-panes", "-a"): (0, "200 iponic-fleet\n", "")}, tree=tree)
    f = p.read_state(ENV).fleet
    assert (f.status, f.external) == ("외부 실행", ("iponic-fleet",))


def test_host_fleet_without_tmux_is_external(tmp_path):
    p, _, _ = make(tmp_path, tree=[(400, 1, ["/usr/bin/python3", FM])])
    f = p.read_state(ENV).fleet
    assert (f.status, f.external) == ("외부 실행", ("프로세스 400",))


def test_container_fleet_not_external(tmp_path):
    p, _, _ = make(tmp_path, {**fleet_up(), ("tmux", "list-panes", "-a"): (0, "200 iponic-fleet\n", "")},
                   tree=[(200, 100, ["bash"]), *FLEET_TREE])
    assert p.read_state(ENV).fleet.external == ()


def test_host_fleet_beside_container_is_external(tmp_path):
    tree = [(200, 100, ["bash"]), (400, 200, ["/usr/bin/python3", FM]), *FLEET_TREE]
    p, _, _ = make(tmp_path, {**fleet_up(), ("tmux", "list-panes", "-a"): (0, "200 iponic-fleet\n", "")},
                   tree=tree)
    f = p.read_state(ENV).fleet
    assert (f.status, f.external) == ("켜짐", ("iponic-fleet",))


def test_central_container_and_external(tmp_path):
    env = f"IPONIC_NET=real\nIPONIC_FLEET_DS={SERVER}"
    tree = [(200, 100, ["bash"]), (300, 200, ["/usr/bin/python3", CENTRAL]),
            (800, 750, ["sleep"]), (810, 800, ["/usr/bin/python3", CENTRAL])]
    p, _, _ = make(tmp_path, {box(CENTRAL_CONTAINER): up(800, env),
                              ("tmux", "list-panes", "-a"): (0, "200 iponic-local\n", "")}, tree=tree)
    c = p.read_state(ENV).central
    assert (c.health, c.net, c.server, c.external) == (Health.RUNNING, "real", SERVER, ("iponic-local",))


def test_central_external_only(tmp_path):
    p, _, _ = make(tmp_path, tree=[(300, 1, ["/usr/bin/python3", CENTRAL])])
    c = p.read_state(ENV).central
    assert (c.health, c.external) == (Health.EXTERNAL, ("프로세스 300",))


def test_central_not_matching_unrelated_processes(tmp_path):
    tree = [(300, 1, ["vim", "central"]), (310, 1, ["python3", "central.py"]),
            (320, 1, ["grep", "central"]), (330, 1, ["ros2", "run", "central", "central"])]
    c = make(tmp_path, tree=tree)[0].read_state(ENV).central
    assert (c.health, c.external) == (Health.STOPPED, ())


def test_central_off_and_unknown(tmp_path):
    assert make(tmp_path)[0].read_state(ENV).central.health is Health.STOPPED
    p, _, _ = make(sub(tmp_path, "u"), {box(CENTRAL_CONTAINER): NO_DAEMON})
    assert p.read_state(ENV).central.health is Health.UNKNOWN


def test_central_running_without_net_is_unknown(tmp_path):
    p, _, _ = make(tmp_path, {box(CENTRAL_CONTAINER): up(800, "PATH=/x")})
    assert p.read_state(ENV).central.health is Health.UNKNOWN


def test_bridge_server_read(tmp_path):
    p, _, _ = make(tmp_path, bridge_up(f"IPONIC_NET=real\nIPONIC_FLEET_DS= {SERVER} "))
    b = p.read_state(ENV).bridge
    assert (b.net, b.server) == ("real", SERVER)


def test_estop_port_busy(tmp_path):
    busy = {("ss",): (0, "LISTEN 0 5 0.0.0.0:8100 0.0.0.0:*\n", "")}
    assert make(tmp_path, busy)[0].read_state(ENV).estop_port_busy is True
    assert make(sub(tmp_path, "b"), {("ss",): (1, "", "oops")})[0].read_state(ENV).estop_port_busy is None


def test_ds_locked_by_running_real_bridge(tmp_path):
    p, _, _ = make(tmp_path, bridge_up(f"IPONIC_NET=real\nIPONIC_FLEET_DS={SERVER}"), host=Host(True))
    s = p.read_state(ENV)
    assert (s.ds_addr, s.ds_locked, s.ds_ok) == (SERVER, True, True)


def test_ds_locked_by_real_fleet_first_of_many(tmp_path):
    other = "10.0.0.9:11811"
    cen = f"IPONIC_NET=real\nIPONIC_FLEET_DS={other}"
    p, _, _ = make(tmp_path, {**fleet_up(), box(CENTRAL_CONTAINER): up(800, cen)}, tree=FLEET_TREE)
    s = p.read_state(ENV)
    assert (s.ds_addr, s.ds_locked) == (other, True)   # 브리지 → central → 주행 관제 순


def test_ds_local_containers_do_not_lock(tmp_path):
    env = "IPONIC_NET=local\nIPONIC_FAKE_ROBOTS=none\nIPONIC_FAKE_ARMS=none"
    s = make(tmp_path, fleet_up(env), tree=FLEET_TREE)[0].read_state(ENV)
    assert s.ds_locked is False


def test_ds_from_saved_settings(tmp_path):
    path = tmp_path / "home/.config/iponic/fleet_launcher.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"server": "10.0.0.7:11811"}))
    s = make(tmp_path)[0].read_state(ENV)
    assert (s.ds_addr, s.ds_locked) == ("10.0.0.7:11811", False)


def test_ds_ignores_shell_fleet_ds(tmp_path):
    s = make(tmp_path)[0].read_state({**ENV, "FLEET_DS": "10.0.0.5:11811"})
    assert s.ds_addr == ""   # 주소는 화면 칸 · 저장값이 정함(셸 값은 명령에 덮어씀)


def test_host_ok_pings_host_only(monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, b"", b"")
    monkeypatch.setattr(ops_sys.subprocess, "run", fake_run)
    assert ops_sys._host_ok("192.168.2.252:11811", 1.0) is True
    assert calls == [["ping", "-c", "1", "-W", "1", "192.168.2.252"]]   # 포트는 쓰지 않음(서버는 UDP)


def test_host_ok_no_answer(monkeypatch):
    monkeypatch.setattr(ops_sys.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, b"", b""))
    assert ops_sys._host_ok("10.0.0.5:11811", 1.0) is False


def test_host_ok_no_ping_program(monkeypatch):
    def missing(cmd, **kw):
        raise FileNotFoundError("ping")
    monkeypatch.setattr(ops_sys.subprocess, "run", missing)
    assert ops_sys._host_ok("10.0.0.5:11811", 1.0) is False


def test_host_ok_outer_timeout(monkeypatch):
    seen = {}

    def fake_run(cmd, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(cmd, 0, b"", b"")
    monkeypatch.setattr(ops_sys.subprocess, "run", fake_run)
    ops_sys._host_ok("10.0.0.5:11811", 1.0)
    assert seen["timeout"] == 3.0   # ping -W 1 위에 겹친 바깥 제한


def test_host_ok_timeout(monkeypatch):
    def slow(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))
    monkeypatch.setattr(ops_sys.subprocess, "run", slow)
    assert ops_sys._host_ok("10.0.0.5:11811", 1.0) is False


@pytest.mark.parametrize("addr", ["", "11811", ":11811", "-c:11811"])
def test_host_ok_bad_addr_no_ping(monkeypatch, addr):
    monkeypatch.setattr(ops_sys.subprocess, "run", lambda *a, **k: pytest.fail("ping을 부르면 안 됨"))
    assert ops_sys._host_ok(addr, 1.0) is False


def test_server_ok(tmp_path):
    host = Host(True)
    p, _, _ = make(tmp_path, host=host)
    assert p.server_ok(SERVER) is True and host.addrs == [SERVER]


# ---- 망 검사 ----

REAL_FLEET = Action("fleet", "start", "real", True, SERVER, DEVS)
CHECK = (FD, "real", "check")


def test_network_blockers_fleet_seen(tmp_path):
    out = "/fleet_manager\n---SERVICES---\n/x/_action/send_goal\n"
    p, _, ex = make(tmp_path, exec_answers={CHECK: (0, out, "")})
    assert ALWAYS_NODES["/fleet_manager"] in p.network_blockers(REAL_FLEET, ENV)
    cmd, timeout, env = ex.calls[0]
    assert (cmd, timeout, env) == ([FD, "real", "check"], 900, {**ENV, "FLEET_DS": SERVER})


def test_network_blockers_fleet_clear(tmp_path):
    out = "/other\n---SERVICES---\n"
    p, _, _ = make(tmp_path, exec_answers={CHECK: (0, out, "")})
    assert p.network_blockers(REAL_FLEET, ENV) == []


def test_network_blockers_real_pode_dock_seen(tmp_path):
    # DEVS: pode1 실물. 로봇이 PC 도킹 모드가 아니면 /pode1/dock이 이미 보임 → 막음
    out = "/pode1/x\n---SERVICES---\n/pode1/dock/_action/send_goal\n/pode1/move_to/_action/send_goal\n"
    p, _, _ = make(tmp_path, exec_answers={CHECK: (0, out, "")})
    r = p.network_blockers(REAL_FLEET, ENV)
    assert len(r) == 1 and "Pode1" in r[0] and "PC 도킹 모드" in r[0]


def test_network_blockers_real_pode_dock_stub_ok(tmp_path):
    out = "/pode1/x\n---SERVICES---\n/pode1/dock_fsm/_action/send_goal\n/pode1/move_to/_action/send_goal\n"
    p, _, _ = make(tmp_path, exec_answers={CHECK: (0, out, "")})
    assert p.network_blockers(REAL_FLEET, ENV) == []


def test_network_blockers_central_seen(tmp_path):
    out = "/central\n---SERVICES---\n"
    p, _, _ = make(tmp_path, exec_answers={CHECK: (0, out, "")})
    r = p.network_blockers(Action("central", "start", "real", True, SERVER), ENV)
    assert len(r) == 1 and "central" in r[0] and "먼저 그쪽을 끄세요" in r[0]


def test_network_blockers_local_skipped(tmp_path):
    p, _, ex = make(tmp_path)
    assert p.network_blockers(Action("fleet", "start", "local", True, None, DEVS), ENV) == []
    assert p.network_blockers(Action("bridge", "start", "local", True), ENV) == []
    assert p.network_blockers(Action("bridge", "stop", None, True), ENV) == []
    assert p.network_blockers(Action("fleet", "stop"), ENV) == []
    assert ex.calls == []


def test_network_blockers_check_failure(tmp_path):
    p, _, _ = make(tmp_path, exec_answers={CHECK: (1, "", "entrypoint: 망이 없습니다\n")})
    assert p.network_blockers(REAL_FLEET, ENV) == [NET_ERROR.format("entrypoint: 망이 없습니다")]


def test_network_blockers_missing_split_is_failure(tmp_path):
    p, _, _ = make(tmp_path, exec_answers={CHECK: (0, "/fleet_manager\n", "")})
    r = p.network_blockers(REAL_FLEET, ENV)
    assert len(r) == 1 and r[0].startswith("망의 노드 목록을 읽지 못했습니다(")


def test_network_blockers_timeout_and_oserror_do_not_raise(tmp_path):
    p, _, _ = make(tmp_path, exec_answers={CHECK: subprocess.TimeoutExpired("x", 900)})
    r = p.network_blockers(REAL_FLEET, ENV)
    assert len(r) == 1 and r[0].startswith("망의 노드 목록을 읽지 못했습니다(")
    p, _, _ = make(sub(tmp_path, "o"), exec_answers={CHECK: OSError("no docker")})
    assert "no docker" in p.network_blockers(REAL_FLEET, ENV)[0]


# ---- 새 조작 실행 ----

def test_run_fleet_start_command(tmp_path):
    p, _, ex = make(tmp_path, exec_answers={(FD,): (0, "켰습니다\n", "")})
    assert p.run_action(REAL_FLEET, {**ENV, "FLEET_DS": "9.9.9.9:1"}) == (True, "켰습니다")
    cmd, timeout, env = ex.calls[0]
    assert cmd == [FD, "real", "up", "fleet", "-d", "--fake-robots", "pode2 pode3",
                   "--fake-arms", "arm_ship", "--rl", "off", "--confirmed-real-devices"]
    assert timeout == 900 and env == {**ENV, "FLEET_DS": SERVER}


def test_run_fleet_start_all_mock_no_flag(tmp_path):
    p, _, ex = make(tmp_path)
    p.run_action(Action("fleet", "start", "real", True, SERVER, tuple((k, "mock") for k, _ in DEVS)), ENV)
    assert ex.calls[0][0] == [FD, "real", "up", "fleet", "-d", "--fake-robots", "pode1 pode2 pode3",
                              "--fake-arms", "arm_left arm_right arm_ship", "--rl", "off"]


def test_run_fleet_start_real_unconfirmed_refused(tmp_path):
    p, _, ex = make(tmp_path)
    ok, text = p.run_action(Action("fleet", "start", "real", False, SERVER, DEVS), ENV)
    assert (ok, text) == (False, "실물 장치 확인이 없어 켜지 않습니다") and ex.calls == []


def test_run_fleet_start_local_has_no_fleet_ds(tmp_path):
    p, _, ex = make(tmp_path)
    p.run_action(Action("fleet", "start", "local", False, None, tuple((k, "mock") for k, _ in DEVS)), ENV)
    assert ex.calls[0][0][:4] == [FD, "local", "up", "fleet"] and ex.calls[0][2] == ENV


def test_run_fleet_start_saves_settings(tmp_path):
    p, _, _ = make(tmp_path)
    p.run_action(REAL_FLEET, ENV)
    saved = json.loads((tmp_path / "home/.config/iponic/fleet_launcher.json").read_text())
    assert saved == {"pode1": "real", "pode2": "mock", "pode3": "mock", "phody": "real",
                     "phony": "mock", "server": SERVER}


def test_run_fleet_start_failure_does_not_save(tmp_path):
    p, _, _ = make(tmp_path, exec_answers={(FD,): (1, "", "실패\n")})
    assert p.run_action(REAL_FLEET, ENV)[0] is False
    assert not (tmp_path / "home/.config/iponic/fleet_launcher.json").exists()


def test_run_fleet_local_start_keeps_saved_server(tmp_path):
    path = tmp_path / "home/.config/iponic/fleet_launcher.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"server": SERVER}))
    p, _, _ = make(tmp_path)
    p.run_action(Action("fleet", "start", "local", False, None, tuple((k, "mock") for k, _ in DEVS)), ENV)
    assert json.loads(path.read_text())["server"] == SERVER


def test_run_central_start_and_stop(tmp_path):
    p, _, ex = make(tmp_path)
    p.run_action(Action("central", "start", "local"), ENV)
    p.run_action(Action("central", "start", "real", True, SERVER), ENV)
    p.run_action(Action("central", "stop", None, True), ENV)
    p.run_action(Action("fleet", "stop", None, True), ENV)
    assert [c[0] for c in ex.calls] == [[FD, "local", "up", "central", "-d"],
                                        [FD, "real", "up", "central", "-d"],
                                        [FD, "down", "central"], [FD, "down", "fleet"]]
    assert ex.calls[0][2] == ENV and ex.calls[1][2] == {**ENV, "FLEET_DS": SERVER}
    assert ex.calls[2][2] == ENV and ex.calls[2][1] == 900


def test_run_bridge_real_passes_server(tmp_path):
    p, _, ex = make(tmp_path)
    p.run_action(Action("bridge", "start", "real", True, SERVER), {**ENV, "FLEET_DS": "9.9.9.9:1"})
    assert ex.calls[0][2] == {**ENV, "FLEET_DS": SERVER}


def test_run_does_not_mutate_caller_env(tmp_path):
    p, _, _ = make(tmp_path)
    env = dict(ENV)
    p.run_action(REAL_FLEET, env)
    assert env == ENV


def test_logs_central(tmp_path):
    p, run, _ = make(tmp_path, {("bash", "-c"): (0, "central 시작\n", "")})
    assert p.logs("central") == "central 시작\n"
    assert run.calls[-1][0] == ["bash", "-c", "docker logs --tail 200 iponic-fleet-central-1 2>&1"]


# ---- Pode 연결 준비(설계 2026-12-24 4-3 · 4-4 · 5-4) ----

PODE_SERVER = "192.168.2.252:11811"
ROOT = Path(__file__).resolve().parents[3]
NOW = 1_800_000_000.0


def pode_repo(tmp_path):
    repo = tmp_path / "repo"
    (repo / "config").mkdir(parents=True)
    (repo / "config/robots.yaml").write_text((ROOT / "config/robots.yaml").read_text())
    return repo


def make_pode(tmp_path, **kw):
    p, run, ex = make(tmp_path, repo=pode_repo(tmp_path), **kw)
    p.clock = lambda: NOW
    return p, run, ex


def inp(host="pinky@192.168.2.11", home="", spot="P-2", bag=True, camera=True):
    return PodeInput(host, home, spot, bag, camera)


def pode_action(verb="start", memo="it", pc_ip="192.168.2.20", podes=None, **kw):
    podes = podes or (("pode1", inp(home="/home/pinky/ifp_it1218")),
                      ("pode2", inp("pinky@192.168.2.12", spot="P-1", bag=False, camera=False)))
    return Action("pode", verb, confirmed=True, server=PODE_SERVER, podes=podes, pc_ip=pc_ip,
                  memo=memo, **kw)


def base_dir(p):
    return p.home / ".local/state/iponic/pode_connect"


def env_file(folder):
    return dict(x.split("=", 1) for x in (folder / "session.env").read_text().splitlines())


def test_write_session_env(tmp_path):
    p, _, _ = make_pode(tmp_path)
    folder = p.write_session(pode_action(), NOW)
    name = session_name(NOW, "it")
    assert folder == base_dir(p) / name
    assert env_file(folder) == {
        "SESSION": name, "SERVER": PODE_SERVER, "PC_IP": "192.168.2.20", "PODES": "pode1,pode2",
        "PODE1_HOST": "pinky@192.168.2.11", "PODE1_HOME": "/home/pinky/ifp_it1218",
        "PODE1_X": "0.38", "PODE1_Y": "0.10", "PODE1_YAW": "1.5708",
        "PODE1_BAG": "1", "PODE1_CAMERA": "1", "PODE1_PORT": "4000",
        "PODE2_HOST": "pinky@192.168.2.12", "PODE2_HOME": "",
        "PODE2_X": "0.12", "PODE2_Y": "0.10", "PODE2_YAW": "1.5708",
        "PODE2_BAG": "0", "PODE2_CAMERA": "0", "PODE2_PORT": "4001"}
    assert (base_dir(p) / "current").resolve() == folder
    saved = p.pode_saved()
    assert saved["pc_ip"] == "192.168.2.20"
    assert saved["podes"]["pode1"]["host"] == "pinky@192.168.2.11"
    assert saved["podes"]["pode1"]["home"] == "/home/pinky/ifp_it1218"
    assert saved["podes"]["pode2"]["bag"] is False


def test_write_session_without_pc_ip(tmp_path):
    p, _, _ = make_pode(tmp_path)
    folder = p.write_session(pode_action(pc_ip=None, memo=None), NOW)
    assert env_file(folder)["PC_IP"] == ""


def test_write_session_replaces_current_and_keeps_unselected_saved(tmp_path):
    p, _, _ = make_pode(tmp_path)
    p.write_session(pode_action(), NOW)
    second = p.write_session(pode_action(podes=(("pode3", inp("pinky@192.168.2.13")),)), NOW + 5)
    assert (base_dir(p) / "current").resolve() == second
    assert p.pode_saved()["podes"]["pode1"]["home"] == "/home/pinky/ifp_it1218"
    assert p.pode_saved()["podes"]["pode3"]["host"] == "pinky@192.168.2.13"


def test_write_session_check_no_current(tmp_path):
    p, _, _ = make_pode(tmp_path)
    folder = p.write_session(pode_action("check"), NOW)
    assert folder == base_dir(p) / "check"
    assert not (base_dir(p) / "current").is_symlink()
    assert not (p.home / ".local/state/iponic/pode_connect.json").exists()
    (folder / "pode1.state").write_text("STEP=ssh\n")
    p.write_session(pode_action("check"), NOW)
    assert not (folder / "pode1.state").exists()   # 지난 확인 결과는 남기지 않음


def test_pode_saved_defaults_and_broken_file(tmp_path):
    p, _, _ = make_pode(tmp_path)
    empty = p.pode_saved()
    assert empty["pc_ip"] == ""
    assert empty["podes"]["pode1"] == {"host": "", "home": "", "spot": "P-2", "bag": True,
                                       "camera": True}
    assert [v["spot"] for v in empty["podes"].values()] == ["P-2", "P-1", "P-3"]
    path = p.home / ".local/state/iponic/pode_connect.json"
    path.parent.mkdir(parents=True)
    for text in ("{", "[1]", '{"podes": {"pode1": {"spot": "P-9", "bag": "no"}}, "pc_ip": 3}'):
        path.write_text(text)
        assert p.pode_saved() == empty


def session(p, states=None, podes="pode1,pode2", phase="connecting", pid=None):
    folder = base_dir(p) / "s1"
    folder.mkdir(parents=True)
    (folder / "session.env").write_text(f"SESSION=s1\nPODES={podes}\n")
    if phase:
        (folder / "session.state").write_text(f"PHASE={phase}\nWAITING=pode2\nAT=1\n")
    for pode, text in (states or {}).items():
        (folder / f"{pode}.state").write_text(text)
    if pid is not None:
        (folder / "runner.pid").write_text(f"{pid}\n")
    (base_dir(p) / "current").symlink_to(folder)
    return folder


def test_read_pode_none(tmp_path):
    p, _, _ = make_pode(tmp_path)
    assert p.read_pode() == PodeState(None, None, False, None, ())
    assert p.read_state(ENV).pode == p.read_pode()


def test_read_pode_dangling_current(tmp_path):
    p, _, _ = make_pode(tmp_path)
    base_dir(p).mkdir(parents=True)
    (base_dir(p) / "current").symlink_to(base_dir(p) / "gone")
    assert p.read_pode().session is None


def test_read_pode_states(tmp_path):
    p, _, _ = make_pode(tmp_path, tree=[(77, 1, ["bash"])])
    session(p, {"pode1": "STEP=status\nRESULT=ok\nMSG=a=b\n", "pode2": "STEP=ssh\nRESULT=run\n"},
            pid=77)
    s = p.read_pode()
    assert (s.session, s.phase, s.runner_alive, s.waiting) == ("s1", "connecting", True, "pode2")
    assert s.robots == (("pode1", {"STEP": "status", "RESULT": "ok", "MSG": "a=b"}),
                        ("pode2", {"STEP": "ssh", "RESULT": "run"}))
    assert p.read_state(ENV).pode == s


def test_read_pode_includes_pode_without_state_file(tmp_path):
    p, _, _ = make_pode(tmp_path)
    session(p, {"pode1": "STEP=ssh\n"}, podes="pode1,pode2,pode3", phase=None)
    s = p.read_pode()
    assert s.phase is None and s.waiting is None
    assert s.robots == (("pode1", {"STEP": "ssh"}), ("pode2", {}), ("pode3", {}))


@pytest.mark.parametrize("pid", [None, 999, "x", ""])
def test_read_pode_runner_dead(tmp_path, pid):
    p, _, _ = make_pode(tmp_path)
    session(p, pid=pid)
    assert p.read_pode().runner_alive is False


def test_read_pode_ignores_partial(tmp_path):
    p, _, _ = make_pode(tmp_path)
    folder = session(p, {"pode1": "STEP=ssh\n"})
    for name in ("pode1.state.tmp", "pode1.state.a1B2c3", "pode2.state.tmp", "session.state.tmp"):
        (folder / name).write_text("STEP=watch\nPHASE=ready\n")
    s = p.read_pode()
    assert s.phase == "connecting"
    assert s.robots == (("pode1", {"STEP": "ssh"}), ("pode2", {}))


@pytest.mark.parametrize("entered", ["", "/home/pinky/ifp_it1218"])
def test_read_pode_keeps_entered_home_apart_from_robot_home(tmp_path, entered):
    """상태 파일의 HOME은 로봇의 $HOME이라 판(정규 · 시험)은 세션에 넣은 값으로 본다."""
    p, _, _ = make_pode(tmp_path)
    folder = session(p, {"pode1": "STEP=ssh\nHOME=/home/pinky\n"})
    with open(folder / "session.env", "a", encoding="utf-8") as f:
        f.write(f"PODE1_HOME={entered}\nPODE2_HOME={entered}\n")
    robots = dict(p.read_pode().robots)
    assert robots["pode1"] == {"STEP": "ssh", "HOME": "/home/pinky", "home_input": entered}
    assert robots["pode2"] == {"home_input": entered}   # 상태 파일이 아직 없어도


def test_read_pode_created_is_session_env_time(tmp_path):
    p, _, _ = make_pode(tmp_path)
    folder = session(p, phase=None)
    os.utime(folder / "session.env", (1000.0, 1000.0))
    assert p.read_pode().created == 1000.0


def test_camera_ports(tmp_path):
    p, _, _ = make(tmp_path, repo=ROOT)
    assert p.camera_ports() == {"pode1": 4000, "pode2": 4001, "pode3": 4002}


def test_camera_ports_missing_file(tmp_path):
    assert make(tmp_path, repo=tmp_path / "none")[0].camera_ports() == {}


def test_default_pc_ip(tmp_path):
    key = ("ip", "route", "get", "192.168.2.11")
    out = "192.168.2.11 dev wlp2s0 src 192.168.2.20 uid 1000 \n    cache \n"
    assert make_pode(tmp_path, overrides={key: (0, out, "")})[0].default_pc_ip("192.168.2.11") == "192.168.2.20"


@pytest.mark.parametrize("answer", [(2, "", "unreachable"), (0, "local 1.2.3.4 dev lo\n", ""),
                                    OSError("no ip"), subprocess.TimeoutExpired("ip", 10)])
def test_default_pc_ip_failure(tmp_path, answer):
    p, _, _ = make_pode(tmp_path, overrides={("ip",): answer})
    assert p.default_pc_ip("192.168.2.11") is None


def test_default_pc_ip_rejects_non_address(tmp_path):
    p, run, _ = make_pode(tmp_path)
    assert p.default_pc_ip("-help") is None
    assert run.calls == []


def script_of(p):
    return str(p.repo / "tools/ops/pode_connect.sh")


def test_run_action_pode_start_detached(tmp_path):
    p, _, ex = make_pode(tmp_path)
    env = {"HOME": "/home/op", "PC_POLL_S": "0", "PC_WATCH_ONCE": "1"}
    assert p.run_action(pode_action(), env) == (True, "시작함")
    (cmd, timeout, sent), = ex.calls
    folder = (base_dir(p) / "current").resolve()
    assert cmd[cmd.index("setsid"):] == ["setsid", "-f", "bash", script_of(p), "start", str(folder)]
    assert str(folder / "run.log") in cmd
    assert timeout <= 10
    assert sent == {"HOME": "/home/op"}
    assert env["PC_POLL_S"] == "0"


def test_run_action_pode_start_unconfirmed_refused(tmp_path):
    p, _, ex = make_pode(tmp_path)
    ok, _ = p.run_action(replace(pode_action(), confirmed=False), {})
    assert not ok and ex.calls == []
    assert not (base_dir(p) / "current").is_symlink()


def test_run_action_pode_start_launch_failure_removes_current(tmp_path):
    p, _, _ = make_pode(tmp_path, exec_answers={("bash",): (1, "", "setsid: not found")})
    ok, detail = p.run_action(pode_action(), {})
    assert not ok and "setsid: not found" in detail
    assert not (base_dir(p) / "current").is_symlink()


def test_run_action_pode_detach_really_returns_and_logs(tmp_path):
    """가짜 스크립트를 진짜 실행기로: 곧바로 돌아오고 출력은 run.log에 덧붙는다."""
    p, _, _ = make_pode(tmp_path)
    script = p.repo / "tools/ops/pode_connect.sh"
    script.parent.mkdir(parents=True)
    script.write_text('echo "got $1 ${3-}"; echo err >&2; sleep 5\n')
    p.exec_cmd = p._default_exec
    folder = session(p)
    (folder / "run.log").write_text("old\n")
    began = time.monotonic()
    assert p.run_action(Action("pode", "restart", robot="pode2"), {"PATH": "/usr/bin:/bin"}) == (True, "시작함")
    assert time.monotonic() - began < 3
    deadline = time.monotonic() + 3
    while "err" not in (folder / "run.log").read_text() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert (folder / "run.log").read_text() == "old\ngot restart pode2\nerr\n"


def test_run_action_pode_restart_without_session(tmp_path):
    p, _, ex = make_pode(tmp_path)
    assert p.run_action(Action("pode", "restart", robot="pode1"), {}) == (False, NO_SESSION)
    assert p.run_action(Action("pode", "stop", confirmed=True), {}) == (False, NO_SESSION)
    assert ex.calls == []


def test_run_action_pode_check_waits(tmp_path):
    p, _, ex = make_pode(tmp_path, exec_answers={("bash",): (1, "pode1 STEP=ssh RESULT=fail\n", "")})
    ok, detail = p.run_action(pode_action("check"), {})
    assert (ok, detail) == (False, "pode1 STEP=ssh RESULT=fail")
    (cmd, timeout, _), = ex.calls
    check = base_dir(p) / "check"
    assert cmd == ["bash", script_of(p), "check", str(check)] and timeout == 240
    assert "STEP=ssh" in p.logs("pode")


STOPPED = ("STEP=stop\nRESULT=ok\nBAG_PATH=/home/pinky/bags/s1\nBAG_SIZE=85M\n")


def test_run_action_pode_stop_waits_and_clears_current(tmp_path):
    p, _, ex = make_pode(tmp_path, exec_answers={("bash",): (0, "stop done\n", "")})
    folder = session(p, {"pode1": STOPPED})
    assert p.current_folder() == folder
    ok, detail = p.run_action(Action("pode", "stop", confirmed=True), {})
    assert ok
    assert "pode1 STEP=stop RESULT=ok BAG_PATH=/home/pinky/bags/s1 BAG_SIZE=85M" in detail
    assert ex.calls[0][:2] == (["bash", script_of(p), "stop", str(folder)], 240)
    assert not (base_dir(p) / "current").is_symlink() and folder.is_dir()
    assert p.current_folder() is None
    assert p.read_pode().session is None
    assert p.pode_rows(folder) == [
        {"pode": "pode1", "STEP": "stop", "RESULT": "ok", "BAG_PATH": "/home/pinky/bags/s1",
         "BAG_SIZE": "85M"},
        {"pode": "pode2"}]
    assert "stop done" in p.logs("pode")


@pytest.mark.parametrize("answer", [(1, "남은 프로세스\n", ""), (3, "", "다른 연결 · 정지가 진행 중"),
                                    subprocess.TimeoutExpired("bash", 240), OSError("no bash")])
def test_run_action_pode_stop_failure_keeps_current(tmp_path, answer):
    p, _, _ = make_pode(tmp_path, exec_answers={("bash",): answer})
    folder = session(p, {"pode1": STOPPED}, phase="failed")
    ok, detail = p.run_action(Action("pode", "stop", confirmed=True), {})
    assert not ok and detail
    assert (base_dir(p) / "current").resolve() == folder
    assert p.read_pode().session == "s1"


def test_logs_pode_tail(tmp_path):
    p, _, _ = make_pode(tmp_path)
    assert p.logs("pode") == ""
    folder = session(p)
    (folder / "run.log").write_text("".join(f"줄{i}\n" for i in range(300)))
    lines = p.logs("pode").splitlines()
    assert lines[0] == "줄100" and lines[-1] == "줄299"


def running_fleet():
    return {("docker", "inspect"): (0, "running|10|2026-12-24T00:00:00Z|IPONIC_NET=real\n", "")}


def test_video_seen_fleet_off_none(tmp_path):
    p, _, ex = make_pode(tmp_path)
    assert p.video_seen(["pode1", "pode2"]) == {"pode1": None, "pode2": None}
    assert ex.calls == []


@pytest.mark.parametrize("rc,seen", [(0, True), (124, False), (1, None)])
def test_video_seen_ok_and_timeout(tmp_path, rc, seen):
    p, _, ex = make_pode(tmp_path, overrides=running_fleet(),
                         exec_answers={("docker", "exec"): (rc, "", "")})
    assert p.video_seen(["pode1"]) == {"pode1": seen}
    (cmd, _, _), = ex.calls
    assert cmd[:5] == ["docker", "exec", FLEET_CONTAINER, "bash", "-c"]
    assert ("timeout 5 ros2 topic echo --once --no-arr /pode1/camera/image_raw "
            "sensor_msgs/msg/Image") in cmd[5]


def test_video_seen_exec_error_and_unknown_name(tmp_path):
    p, _, ex = make_pode(tmp_path, overrides=running_fleet(),
                         exec_answers={("docker", "exec"): subprocess.TimeoutExpired("docker", 20)})
    assert p.video_seen(["pode1", "x;rm"]) == {"pode1": None, "x;rm": None}
    assert len(ex.calls) == 1


def test_pode_check_timeout_is_longer_than_scripts_ssh_limit():
    assert ops_sys.PODE_CHECK_TIMEOUT_S == 240


@pytest.mark.parametrize("verb", ["check", "stop"])
@pytest.mark.parametrize("out,err", [
    ("pode1 STEP=ssh RESULT=ok\n", "경고 줄\n"),
    ("pode1 STEP=ssh RESULT=ok\n".encode(), "경고 줄\n".encode()),
    ("pode1 STEP=ssh RESULT=ok\n".encode() + b"\xed\x95", None),   # 글자 중간에서 끊김
    (None, None),
])
def test_pode_timeout_keeps_partial_output(tmp_path, verb, out, err):
    timeout = subprocess.TimeoutExpired("bash", 240, output=out, stderr=err)
    p, _, _ = make_pode(tmp_path, exec_answers={("bash",): timeout})
    if verb == "stop":
        folder = session(p)
        a = Action("pode", "stop", confirmed=True)
    else:
        folder = base_dir(p) / "check"
        a = pode_action("check")
    ok, detail = p.run_action(a, {})
    log = (folder / "run.log").read_text()
    assert not ok
    assert "240초 안에 끝나지 않았습니다" in detail and "240초 안에 끝나지 않았습니다" in log
    for part, text in ((out, "pode1 STEP=ssh RESULT=ok"), (err, "경고 줄")):
        if part is not None:
            assert text in detail and text in log


# ---- 고래밥(RL) 처리 (설계 2026-12-25-ops-rl-and-map) ----

def test_fleet_container_rl_from_env(tmp_path):
    p, _, _ = make(tmp_path, fleet_up(FLEET_ENV + "\nIPONIC_RL=real"), tree=FLEET_TREE)
    assert p.read_state(ENV).fleet.rl == "real"


@pytest.mark.parametrize("extra", ["", "\nIPONIC_RL=", "\nIPONIC_RL=bogus"])
def test_fleet_container_rl_missing_is_off(tmp_path, extra):
    # 이 기능 전 이미지 · 빈 값 · 모르는 값은 끔으로 본다
    p, _, _ = make(tmp_path, fleet_up(FLEET_ENV + extra), tree=FLEET_TREE)
    assert p.read_state(ENV).fleet.rl == "off"


def test_fleet_off_has_no_rl(tmp_path):
    p, _, _ = make(tmp_path)
    assert p.read_state(ENV).fleet.rl is None


@pytest.mark.parametrize("rl", ["off", "mock", "real"])
def test_run_fleet_start_passes_rl(tmp_path, rl):
    p, _, ex = make(tmp_path)
    devs = tuple((k, "mock") for k, _ in DEVS)
    p.run_action(Action("fleet", "start", "real", True, SERVER, devs, rl=rl), ENV)
    assert ex.calls[0][0][-2:] == ["--rl", rl]


def test_run_fleet_start_rl_real_unconfirmed_refused(tmp_path):
    p, _, ex = make(tmp_path)
    devs = tuple((k, "mock") for k, _ in DEVS)
    ok, text = p.run_action(Action("fleet", "start", "real", False, SERVER, devs, rl="real"), ENV)
    assert (ok, text) == (False, "고래밥 실물 세우기 확인이 없어 켜지 않습니다") and ex.calls == []


# ---- 브리지 컨테이너의 비상정지 ----

def bridge_up(env="IPONIC_NET=local", started=STARTED_90):
    return {box(BRIDGE_CONTAINER): up(600, env, started=started)}


def panes(text):
    return {("tmux", "list-panes", "-a"): (0, text, "")}


def test_bridge_estop_seen_in_container(tmp_path):
    tree = [(600, 550, ["tini"]), (610, 600, BRIDGE), (620, 600, ["/usr/bin/python3", ESTOP])]
    p, _, _ = make(tmp_path, bridge_up(), tree=tree)
    b = p.read_state(ENV).bridge
    assert (b.health, b.estop, b.estop_external) == (Health.RUNNING, True, ())


def test_bridge_estop_missing(tmp_path):
    p, _, _ = make(tmp_path, bridge_up(), tree=[(600, 550, ["tini"]), (610, 600, BRIDGE)])
    b = p.read_state(ENV).bridge
    assert b.estop is False and b.age_s == pytest.approx(9.876544)


def test_bridge_estop_unknown_without_container(tmp_path):
    b = make(tmp_path)[0].read_state(ENV).bridge
    assert (b.estop, b.age_s, b.estop_external) == (None, None, ())


def test_bridge_host_estop_is_external(tmp_path):
    tree = [(200, 100, ["bash"]), (500, 200, [ESTOP]), (600, 550, ["tini"])]
    p, _, _ = make(tmp_path, {**bridge_up(), **panes("200 iponic-real\n")}, tree=tree)
    b = p.read_state(ENV).bridge
    assert (b.estop, b.estop_external) == (False, ("iponic-real",))
    p, _, _ = make(sub(tmp_path, "off"), panes("200 iponic-real\n"), tree=tree)
    b = p.read_state(ENV).bridge
    assert (b.health, b.estop_external) == (Health.STOPPED, ("iponic-real",))


def test_bridge_inspect_failure_claims_no_external_estop(tmp_path):
    # 컨테이너를 못 읽으면 그 안의 비상정지를 외부로 세지 않음
    p, _, _ = make(tmp_path, {box(BRIDGE_CONTAINER): NO_DAEMON}, tree=[(620, 600, [ESTOP])])
    b = p.read_state(ENV).bridge
    assert (b.health, b.estop, b.estop_external) == (Health.UNKNOWN, None, ())


def test_bridge_snapshot_estop_url_and_arm_ship(tmp_path):
    http = Http({"work_state": {"run_mode": "RUN"}, "estop_url": "",
                 "robots": ["x", {"robot_id": "pode1"},
                            {"robot_id": "arm_ship", "fault": "COMM_LOST", "fsm_state": "IDLE"}]})
    b = make(tmp_path, http=http)[0].read_state(ENV).bridge
    assert b.estop_url == "" and b.arm_ship["fault"] == "COMM_LOST"
    b = make(sub(tmp_path, "none"), http=Http(None))[0].read_state(ENV).bridge
    assert (b.estop_url, b.arm_ship) == (None, None)


def test_bridge_snapshot_malformed_estop_url_and_robots(tmp_path):
    b = make(tmp_path, http=Http({"estop_url": 3, "robots": 5}))[0].read_state(ENV).bridge
    assert (b.estop_url, b.arm_ship) == (None, None)


def busy_on(port):
    return {("ss", "-ltnH", f"sport = :{port}"): (0, f"LISTEN 0 5 0.0.0.0:{port} 0.0.0.0:*\n", "")}


def test_estop_port_busy_checked_when_bridge_off(tmp_path):
    p, _, _ = make(tmp_path, {**busy_on(8100), **fleet_up()}, tree=FLEET_TREE)
    assert p.read_state(ENV).estop_port_busy is True   # 주행 관제 컨테이너는 8100을 쓰지 않음


def test_estop_port_busy_false_when_bridge_on(tmp_path):
    p, _, _ = make(tmp_path, {**busy_on(8100), **bridge_up()})
    assert p.read_state(ENV).estop_port_busy is False


def test_estop_port_busy_uses_shell_port(tmp_path):
    env = {**ENV, "IPONIC_ESTOP_PORT": "8101"}
    assert make(tmp_path, busy_on(8100))[0].read_state(env).estop_port_busy is False
    assert make(sub(tmp_path, "b"), busy_on(8101))[0].read_state(env).estop_port_busy is True


def test_estop_port_busy_bad_shell_port_not_probed(tmp_path):
    p, run, _ = make(tmp_path)
    assert p.read_state({**ENV, "IPONIC_ESTOP_PORT": "abc"}).estop_port_busy is None
    assert [c[0][-1] for c in run.calls if c[0][0] == "ss"] == ["sport = :8000"]


def test_fleet_on_without_estop_in_container(tmp_path):
    p, _, _ = make(tmp_path, fleet_up(), tree=[(700, 650, ["sleep"]), (710, 700, ["/usr/bin/python3", FM])])
    assert p.read_state(ENV).fleet.status == "켜짐"


def test_fleet_external_ignores_bridge_estop(tmp_path):
    p, _, _ = make(tmp_path, bridge_up(), tree=[(600, 550, ["tini"]), (620, 600, [ESTOP])])
    f = p.read_state(ENV).fleet
    assert (f.status, f.external) == ("꺼짐", ())


# ---- 브리지 켜기: 비상정지 주소 ----

ROUTE = ("ip", "route", "get", "192.168.2.19")
ROUTE_OK = {ROUTE: (0, "192.168.2.19 dev x src 192.168.2.10 uid 1000\n    cache\n", "")}
REAL_BRIDGE = Action("bridge", "start", "real", True, "192.168.2.19:11811")
OLD_URL = "http://old:8100/estop"


def start_env(tmp_path, a, env, answers=None):
    """브리지를 켤 때 실행에 넘긴 환경과 상태 읽기 실행기."""
    p, run, ex = make(tmp_path, answers)
    before = dict(env)
    assert p.run_action(a, env)[0] is True
    assert env == before   # 받은 환경은 고치지 않음
    return ex.calls[0][2], run


def ip_calls(run):
    return [c[0] for c in run.calls if c[0][0] == "ip"]


def test_bridge_start_env_real_estop_url(tmp_path):
    env, run = start_env(tmp_path, REAL_BRIDGE, ENV, ROUTE_OK)
    assert env["IPONIC_ESTOP_URL"] == "http://192.168.2.10:8100/estop"
    assert env["FLEET_DS"] == "192.168.2.19:11811" and ip_calls(run) == [list(ROUTE)]


def test_bridge_start_env_local_estop_url(tmp_path):
    env, run = start_env(tmp_path, Action("bridge", "start", "local"), ENV)
    assert env["IPONIC_ESTOP_URL"] == LOCAL_URL and ip_calls(run) == []


def test_bridge_start_env_shell_url_wins(tmp_path):
    shell = {**ENV, "IPONIC_BRIDGE_ARGS": "-p estop_url:=http://a/estop", "IPONIC_ESTOP_URL": OLD_URL}
    env, run = start_env(tmp_path, REAL_BRIDGE, shell, ROUTE_OK)
    assert "IPONIC_ESTOP_URL" not in env and ip_calls(run) == []
    assert env["IPONIC_BRIDGE_ARGS"] == "-p estop_url:=http://a/estop"


def test_bridge_start_env_route_fails(tmp_path):
    env, run = start_env(tmp_path, REAL_BRIDGE, {**ENV, "IPONIC_ESTOP_URL": OLD_URL},
                         {ROUTE: (2, "", "RTNETLINK answers: Network is unreachable\n")})
    assert "IPONIC_ESTOP_URL" not in env and len(ip_calls(run)) == 1


def test_bridge_start_env_route_command_missing(tmp_path):
    env, _ = start_env(tmp_path, REAL_BRIDGE, ENV, {ROUTE: FileNotFoundError("ip")})
    assert "IPONIC_ESTOP_URL" not in env


def test_bridge_start_env_empty_server(tmp_path):
    env, run = start_env(tmp_path, Action("bridge", "start", "real", True), ENV)
    assert "IPONIC_ESTOP_URL" not in env and ip_calls(run) == []


def test_bridge_start_env_shell_url_dropped(tmp_path):
    env, _ = start_env(tmp_path, REAL_BRIDGE, {**ENV, "IPONIC_ESTOP_URL": OLD_URL}, ROUTE_OK)
    assert env["IPONIC_ESTOP_URL"] == "http://192.168.2.10:8100/estop"


def test_bridge_start_env_estop_port_from_shell(tmp_path):
    env, _ = start_env(tmp_path, REAL_BRIDGE, {**ENV, "IPONIC_ESTOP_PORT": "8101"}, ROUTE_OK)
    assert env["IPONIC_ESTOP_URL"] == "http://192.168.2.10:8101/estop"


def test_bridge_start_env_bad_shell_port(tmp_path):
    env, _ = start_env(tmp_path, Action("bridge", "start", "local"),
                       {**ENV, "IPONIC_ESTOP_PORT": "x", "IPONIC_ESTOP_URL": OLD_URL})
    assert "IPONIC_ESTOP_URL" not in env


# ---- 망 검사: 비상정지 ----

def test_network_blockers_bridge_real_estop_seen(tmp_path):
    p, _, ex = make(tmp_path, exec_answers={CHECK: (0, "/estop\n---SERVICES---\n", "")})
    assert p.network_blockers(REAL_BRIDGE, ENV) == [ESTOP_SEEN]
    assert ex.calls[0][0] == [FD, "real", "check"]


def test_network_blockers_bridge_real_estop_not_seen(tmp_path):
    out = "/fleet_manager\n/central\n---SERVICES---\n"
    p, _, _ = make(tmp_path, exec_answers={CHECK: (0, out, "")})
    assert p.network_blockers(REAL_BRIDGE, ENV) == []


def test_network_blockers_fleet_allows_estop(tmp_path):
    p, _, _ = make(tmp_path, exec_answers={CHECK: (0, "/estop\n---SERVICES---\n", "")})
    assert p.network_blockers(REAL_FLEET, ENV) == []
