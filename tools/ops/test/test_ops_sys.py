"""운영 화면 상태 읽기 · 명령 실행(ops_sys) 시험. 가짜 실행기 · 가짜 /proc로 ROS · docker 없이 돈다.

계획: docs/superpowers/plans/2026-12-22-ops-screen.md Task 5
"""
import json
import subprocess
from pathlib import Path

from fleet_launcher_core import Choice, default_server
from ops_core import REAL_WARNING, Action, BridgeState, DbState, Health, blockers
from ops_sys import OpsProbe, is_bridge_argv

REPO = Path("/r")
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


class Tcp:
    def __init__(self, ok=True):
        self.ok, self.addrs = ok, []

    def __call__(self, addr, timeout):
        self.addrs.append(addr)
        return self.ok


def make(tmp_path, overrides=None, tree=(), http=None, tcp=None, exec_answers=None, repo=REPO):
    root = tmp_path / "proc"
    root.mkdir()
    for pid, ppid, argv in tree:
        make_proc(root, pid, ppid, argv)
    overrides = overrides or {}
    # 짧은 앞부분으로 덮으면(예: ("docker",)) 그 아래 기본 답을 지워 덮은 답이 이기게 함
    base = {k: v for k, v in BASE.items() if not any(k[:len(o)] == o for o in overrides)}
    run = FakeRun({**base, **overrides})
    ex = FakeExec(exec_answers or {})
    p = OpsProbe(repo, run, proc_root=root, http_get=http or Http(), tcp_ok=tcp or Tcp(),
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
    out = "running|PATH=/usr/bin\nIPONIC_NET=real\nIPONIC_WEB_PORT=8000\n\n"
    p, _, _ = make(tmp_path, {("docker", "inspect"): (0, out, "")})
    b = p.read_state(ENV).bridge
    assert (b.health, b.net, b.external) == (Health.RUNNING, "real", ())


def test_bridge_container_exited_is_stopped(tmp_path):
    p, _, _ = make(tmp_path, {("docker", "inspect"): (0, "exited|IPONIC_NET=local\n", "")})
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
                              ("docker", "inspect"): (0, "running|IPONIC_NET=local\n", "")}, tree=tree)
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


def test_fleet_on(tmp_path):
    tree = [(200, 100, ["bash"]), (400, 200, ["/usr/bin/python3", FM]), (500, 200, ["/w/estop_node"])]
    p, _, _ = make(tmp_path, {("tmux", "has-session"): (0, "", ""),
                              ("tmux", "list-panes", "-a"): (0, "200 iponic-fleet\n", ""),
                              ("tmux", "list-panes", "-s"): (0, "200\n", "")}, tree=tree)
    f = p.read_state(ENV).fleet
    assert (f.status, f.external) == ("켜짐", ())


def test_fleet_other_session_is_external(tmp_path):
    tree = [(900, 800, ["bash"]), (910, 900, ["/usr/bin/python3", FM])]
    p, _, _ = make(tmp_path, {("tmux", "list-panes", "-a"): (0, "900 iponic-fake\n", "")}, tree=tree)
    f = p.read_state(ENV).fleet
    assert (f.status, f.external) == ("꺼짐", ("iponic-fake",))


def test_fleet_check_error_is_unknown(tmp_path):
    p, _, _ = make(tmp_path, {("tmux",): (1, "", "error connecting to /tmp/tmux-1000/default (permission denied)")})
    assert p.read_state(ENV).fleet.status == "확인 불가"


def test_fleet_last_choice(tmp_path):
    path = tmp_path / "home/.config/iponic/fleet_launcher.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"pode": "real", "phody": "mock", "phony": "mock", "server": "10.0.0.5:11811"}))
    f = make(tmp_path)[0].read_state(ENV).fleet
    assert f.last_choice == Choice(False, True, True, "10.0.0.5:11811")


def test_fleet_no_saved_choice(tmp_path):
    assert make(tmp_path)[0].read_state(ENV).fleet.last_choice is None


# ---- 디스커버리 서버 ----

def test_ds_default_from_repo(tmp_path):
    repo = tmp_path / "repo"
    (repo / "tools/net").mkdir(parents=True)
    (repo / "tools/net/net_ds.sh").write_text("DS_FLEET=192.168.0.252:11811\n")
    tcp = Tcp(False)
    s = make(tmp_path, tcp=tcp, repo=repo)[0].read_state(ENV)
    assert (s.ds_addr, s.ds_ok, tcp.addrs) == ("192.168.0.252:11811", False, ["192.168.0.252:11811"])


def test_ds_uses_env_override(tmp_path):
    tcp = Tcp(True)
    s = make(tmp_path, tcp=tcp)[0].read_state({**ENV, "FLEET_DS": "10.0.0.5:11811"})
    assert (s.ds_addr, s.ds_ok, tcp.addrs) == ("10.0.0.5:11811", True, ["10.0.0.5:11811"])


def test_ds_unknown_address(tmp_path):
    tcp = Tcp(True)
    s = make(tmp_path, tcp=tcp)[0].read_state(ENV)   # /r 에는 net_ds.sh가 없음
    assert (s.ds_addr, s.ds_ok, tcp.addrs) == ("", None, [])


def test_real_warning_matches_script_defaults(tmp_path):
    repo = Path(__file__).resolve().parents[3]
    compose = ("docker", "compose", "-f", str(repo / "design/db/compose.yaml"))
    db_up = {compose + ("ps",): (0, PG_LINE + "\n", ""), compose + ("exec",): (0, "", "")}
    s = make(tmp_path, db_up, repo=repo)[0].read_state(ENV)
    question = blockers(Action("bridge", "start", "real"), s, ENV, True)[1]
    assert question == REAL_WARNING.format(domain="6", server=default_server(repo))
    assert "도메인 6" in question and default_server(repo) and default_server(repo) in question
    env = {**ENV, "FLEET_DS": "10.0.0.5:11811", "FLEET_DOMAIN_ID": "43"}
    (tmp_path / "b").mkdir()
    s = make(tmp_path / "b", db_up, repo=repo)[0].read_state(env)
    assert blockers(Action("bridge", "start", "real"), s, env, True)[1] == \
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
    assert env == ENV   # 값을 더하거나 빼지 않음


def test_default_exec_uses_devnull_and_env(tmp_path, monkeypatch):
    seen = {}

    def fake_run(cmd, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    p = OpsProbe(REPO, FakeRun(BASE), proc_root=tmp_path, home=tmp_path)
    p.run_action(Action("bridge", "start", "local"), ENV)
    assert seen["stdin"] is subprocess.DEVNULL and seen["env"] == ENV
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
    p, run, _ = make(tmp_path, {("tmux", "capture-pane"): (0, "fleet 켜짐\n", "")})
    assert p.logs("fleet") == "fleet 켜짐\n"
    assert run.calls[-1][0] == ["tmux", "capture-pane", "-p", "-t", "=iponic-fleet", "-S", "-200"]


def test_logs_failure_is_text(tmp_path):
    p, _, _ = make(tmp_path, {("tmux", "capture-pane"): (1, "", "can't find session: =iponic-fleet")})
    assert p.logs("fleet").startswith("로그를 읽지 못했습니다(")


def test_logs_timeout_is_text(tmp_path):
    p, _, _ = make(tmp_path, {tuple(COMPOSE + ["logs"]): subprocess.TimeoutExpired("docker", 10)})
    assert p.logs("db").startswith("로그를 읽지 못했습니다(")


def test_logs_unknown_target_is_text(tmp_path):
    assert make(tmp_path)[0].logs("central").startswith("로그를 읽지 못했습니다(")
