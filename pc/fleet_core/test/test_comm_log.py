# ---- comm_log 줄 만들기 시험 (스레드 · 파일 없이) ----
import os
from types import SimpleNamespace

import pytest

from fleet_core.common import comm_log
from fleet_core.common.comm_log import NULL_COMM_LOG, CommLog

FIELDS = ["v", "ts", "seq", "host", "node", "boot_id", "up_s", "system_mode", "kind", "side",
          "name", "target", "ref", "attempt", "phase", "result", "reason", "ms", "limit_ms"]


class FakeLogger:
    def __init__(self, sink):
        self._sink = sink

    def warning(self, msg):
        self._sink.append(msg)


class FakeNode:
    def __init__(self, params=None):
        self.params = dict(params or {})
        self.warnings = []
        self.declared = []

    def get_name(self):
        return "fake"

    def get_logger(self):
        return FakeLogger(self.warnings)

    def has_parameter(self, n):
        return n in self.params

    def declare_parameter(self, n, default):
        self.declared.append(n)
        self.params[n] = default

    def get_parameter(self, n):
        return SimpleNamespace(value=self.params[n])


class FakeFuture:
    def __init__(self):
        self._cbs = []
        self._res = None
        self._exc = None

    def add_done_callback(self, cb):
        self._cbs.append(cb)

    def cancelled(self):
        return False

    def result(self):
        if self._exc:
            raise self._exc
        return self._res

    def finish(self, resp):
        self._res = resp
        for cb in list(self._cbs):
            cb(self)

    def fail(self, exc):
        self._exc = exc
        for cb in list(self._cbs):
            cb(self)


class FakeClient:
    def __init__(self, ready):
        self.ready = ready

    def service_is_ready(self):
        return self.ready


class Clock:
    def __init__(self, wall=1765500000.0, mono=100.0):
        self._wall = wall
        self._mono = mono

    def wall(self):
        return self._wall

    def mono(self):
        return self._mono

    def move(self, dt):
        self._wall += dt
        self._mono += dt


def resp(**kw):
    return SimpleNamespace(**kw)


@pytest.fixture
def env():
    clk = Clock()
    out = []
    node = FakeNode()
    log = CommLog(node, mode=lambda: "TEST", boot_id="b1", wall=clk.wall, mono=clk.mono,
                  sink=out, thread=False)
    return SimpleNamespace(clk=clk, out=out, node=node, log=log)


def send(e, name="report_trip", dt=10.0, **kw):
    e.clk.move(dt)
    f = FakeFuture()
    e.log.sent(f, name, **kw)
    return f


def test_header_first(env, monkeypatch):
    assert env.out[0]["kind"] == "header"
    assert env.out[0]["v"] == 1
    assert env.out[0]["seq"] == 0
    assert env.out[0]["node"] == "fake"
    assert env.out[0]["boot_id"] == "b1"
    assert env.out[0]["ros_domain_id"] == os.environ.get("ROS_DOMAIN_ID", "")
    assert env.out[0]["discovery_server"] == os.environ.get("ROS_DISCOVERY_SERVER", "")
    monkeypatch.setenv("ROS_DOMAIN_ID", "45")
    monkeypatch.delenv("ROS_DISCOVERY_SERVER", raising=False)
    out = []
    CommLog(FakeNode(), mode=lambda: "TEST", boot_id="b2", sink=out, thread=False)
    assert out[0]["ros_domain_id"] == "45"
    assert out[0]["discovery_server"] == ""


def test_answer_ok_line(env):
    env.clk._mono += 10.0   # 보낼 때 벽시계는 1765500000.0 그대로, mono만 110.0
    f = send(env, dt=0.0, ref="T1#1.2", limit_ms=3000)
    env.clk._mono += 0.25
    f.finish(resp(accepted=True, reason=""))
    assert len(env.out) == 2
    line = env.out[1]
    assert list(line) == FIELDS
    assert line["seq"] == 1
    assert line["kind"] == "srv"
    assert line["side"] == "client"
    assert line["phase"] == "answer"
    assert line["result"] == "OK"
    assert line["attempt"] == 1
    assert line["ms"] == 250.0
    assert line["limit_ms"] == 3000
    assert line["system_mode"] == "TEST"
    assert line["up_s"] == 10.0
    assert line["ts"] == "2025-12-12T00:40:00.000+00:00"


def test_rejected_reason_truncated(env):
    f = send(env)
    f.finish(resp(accepted=False, reason="x" * 300))
    assert env.out[1]["result"] == "REJECTED"
    assert len(env.out[1]["reason"]) == 200


def test_response_without_accepted_is_ok(env):
    f = send(env)
    f.finish(resp())
    assert env.out[1]["result"] == "OK"
    assert env.out[1]["reason"] == ""


def test_exception_is_error(env):
    f = send(env)
    f.fail(RuntimeError("gone"))
    assert env.out[1]["result"] == "ERROR"
    assert "gone" in env.out[1]["reason"]


def test_dropped_then_late_answer_writes_once(env):
    f = send(env, dt=0.0)
    env.clk.move(2.0)
    env.log.dropped(f, "TIMEOUT")
    assert env.out[1]["phase"] == "drop"
    assert env.out[1]["result"] == "TIMEOUT"
    assert env.out[1]["ms"] == 2000.0
    f.finish(resp(accepted=True, reason=""))
    assert len(env.out) == 2


def test_answer_then_dropped_writes_once(env):
    f = send(env)
    f.finish(resp(accepted=True, reason=""))
    env.log.dropped(f, "TIMEOUT")
    assert len(env.out) == 2


def test_attempt_counts_until_answer(env):
    def attempts():
        return [ln["attempt"] for ln in env.out[1:]]

    for result in ("TIMEOUT", "TIMEOUT", "OK"):
        f = send(env, "set_run_mode")
        if result == "TIMEOUT":
            env.log.dropped(f, "TIMEOUT")
        else:
            f.finish(resp(accepted=True, reason=""))
    assert attempts() == [1, 2, 3]
    f = send(env, "set_run_mode")
    f.finish(resp(accepted=True, reason=""))
    assert attempts()[-1] == 1
    f = send(env, "set_run_mode", ref="other")
    env.log.dropped(f, "TIMEOUT")
    assert attempts()[-1] == 1


def test_ready_logs_only_on_false_transition(env):
    c = FakeClient(True)
    got = []
    for r in (True, False, False, True, False):
        c.ready = r
        got.append(env.log.ready(c, "submit_trip"))
    assert got == [True, False, False, True, False]
    lines = env.out[1:]
    assert len(lines) == 2
    for ln in lines:
        assert ln["result"] == "NOT_READY"
        assert ln["phase"] == "ready"
        assert ln["ms"] is None
        assert ln["attempt"] is None


def test_sweep_marks_lost_after_limit(env):
    send(env, dt=0.0, limit_ms=3000)
    env.clk.move(119)
    assert env.log.sweep() == 0
    env.clk.move(2)
    assert env.log.sweep() == 1
    assert env.out[1]["result"] == "LOST"
    assert env.out[1]["ms"] is None
    assert env.log._open == {}
    n = len(env.out)
    send(env, dt=0.0, limit_ms=20000)
    env.clk.move(121)
    assert env.log.sweep() == 0
    env.clk.move(80)
    assert env.log.sweep() == 1
    assert len(env.out) == n + 1
    assert env.log._open == {}


def test_disabled_ready_passes_through():
    node = FakeNode({"comm_log": False, "comm_log_dir": "/tmp/x"})
    out = []
    log = CommLog(node, mode=lambda: "TEST", boot_id="b1", sink=out, thread=False)
    assert log.enabled is False
    assert out == []
    assert log.ready(FakeClient(True), "x") is True
    assert log.ready(FakeClient(False), "x") is False
    f = FakeFuture()
    log.sent(f, "x")
    log.dropped(f, "TIMEOUT")
    assert log.sweep() == 0
    log.close()
    assert out == []
    assert node.warnings == ["comm log off (comm_log=false)"]


def test_existing_params_not_redeclared():
    node = FakeNode({"comm_log": True, "comm_log_dir": "~/somewhere"})
    log = CommLog(node, mode=lambda: "TEST", boot_id="b1", sink=[], thread=False)
    assert node.declared == []
    assert log.enabled is True


def test_params_declared_with_defaults_read_at_construction(monkeypatch):
    monkeypatch.setattr(comm_log, "DEFAULT_DIR", "/tmp/patched_dir")
    node = FakeNode()
    CommLog(node, mode=lambda: "TEST", boot_id="b1", sink=[], thread=False)
    assert sorted(node.declared) == ["comm_log", "comm_log_dir"]
    assert node.params["comm_log_dir"] == "/tmp/patched_dir"


def test_default_boot_id_is_unique_12_hex():
    a = CommLog(FakeNode(), mode=lambda: "TEST", sink=[], thread=False)
    b = CommLog(FakeNode(), mode=lambda: "TEST", sink=[], thread=False)
    assert a.boot_id != b.boot_id
    assert len(a.boot_id) == 12
    int(a.boot_id, 16)


def test_null_comm_log():
    assert NULL_COMM_LOG.ready(FakeClient(False), "x") is False
    assert NULL_COMM_LOG.ready(FakeClient(True), "x") is True
    f = FakeFuture()
    NULL_COMM_LOG.sent(f, "x", target="t", ref="r", limit_ms=1)
    NULL_COMM_LOG.dropped(f, "TIMEOUT")
    assert NULL_COMM_LOG.sweep() == 0
    NULL_COMM_LOG.close()


# ---- Task 2: 쓰기 스레드 · 파일 · 상한 ----
import json
import socket
import threading
import time


def _wait(cond, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.005)
    return cond()


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return [json.loads(x) for x in f.read().splitlines() if x.endswith("}")]
    except FileNotFoundError:
        return []


def _threaded(tmp_path, params=None, **kw):
    node = FakeNode({"comm_log_dir": str(tmp_path / "logs"), **(params or {})})
    return node, CommLog(node, mode=lambda: "TEST", boot_id="b1", **kw)


def test_file_written_and_dir_created(tmp_path):
    node = FakeNode({"comm_log_dir": str(tmp_path / "a" / "b")})
    log = CommLog(node, mode=lambda: "TEST", boot_id="b1")
    try:
        f = FakeFuture()
        log.sent(f, "report_trip")
        f.finish(resp(accepted=True))
    finally:
        log.close()
    assert log.path == str(tmp_path / "a" / "b" / f"{socket.gethostname()}_fake_b1.jsonl")
    lines = _read(log.path)
    assert [x["kind"] for x in lines] == ["header", "srv"]


def test_dir_expanduser(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    log = CommLog(FakeNode({"comm_log_dir": "~/x"}), mode=lambda: "T", boot_id="b1")
    log.close()
    assert os.path.dirname(log.path) == str(tmp_path / "x")
    assert os.path.exists(log.path)


def test_queue_full_drops_and_warns(tmp_path, monkeypatch):
    monkeypatch.setattr(comm_log, "QUEUE_MAX", 2)
    gate = threading.Event()

    class Blocking:
        def __init__(self):
            self.got = []

        def append(self, x):
            gate.wait(5)
            self.got.append(x)

    sink = Blocking()
    node = FakeNode({"comm_log_dir": str(tmp_path)})
    log = CommLog(node, mode=lambda: "T", boot_id="b1", sink=sink)
    try:
        for i in range(6):
            f = FakeFuture()
            log.sent(f, "report_trip", ref=str(i))
            f.finish(resp(accepted=True))
        assert log.dropped_lines >= 3
        assert any("comm log queue full" in w for w in node.warnings)
        assert len([w for w in node.warnings if "queue full" in w]) == 1
    finally:
        gate.set()
        log.close()


def test_unwritable_dir_warns_once_and_keeps_running(tmp_path):
    blocker = tmp_path / "afile"
    blocker.write_text("x")
    node = FakeNode({"comm_log_dir": str(blocker)})
    log = CommLog(node, mode=lambda: "T", boot_id="b1")
    try:
        for i in range(10):
            f = FakeFuture()
            log.sent(f, "report_trip", ref=str(i))
            f.finish(resp(accepted=True))
        assert _wait(lambda: log.dropped_lines >= 11)
    finally:
        log.close()
    assert len([w for w in node.warnings if "comm log write failed" in w]) == 1


def test_seq_unique_under_threads(tmp_path):
    node, log = _threaded(tmp_path)

    def work(k):
        for i in range(500):
            f = FakeFuture()
            log.sent(f, "report_trip", ref=f"{k}-{i}")
            f.finish(resp(accepted=True))

    try:
        ts = [threading.Thread(target=work, args=(k,)) for k in range(8)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
    finally:
        log.close()
    lines = _read(log.path)
    assert log.dropped_lines == 0
    assert sorted(x["seq"] for x in lines if x["kind"] == "srv") == list(range(1, 4001))


def test_writer_sweeps_lost(tmp_path, monkeypatch):
    monkeypatch.setattr(comm_log, "SWEEP_S", 0.05)
    clk = Clock()
    node, log = _threaded(tmp_path, wall=clk.wall, mono=clk.mono)
    try:
        log.sent(FakeFuture(), "report_trip", limit_ms=3000)
        clk.move(comm_log.LOST_MIN_S + 1)
        assert _wait(lambda: any(x.get("result") == "LOST" for x in _read(log.path)), 1.0)
    finally:
        log.close()


def test_close_twice_ok(tmp_path):
    node, log = _threaded(tmp_path)
    log.close()
    log.close()


def test_mode_callable_runs_outside_lock(env):
    seen = []

    def mode():
        seen.append(env.log._lock.locked())
        return "M"

    env.log._mode = mode
    send(env)
    env.log.ready(FakeClient(False), "submit_trip")
    assert seen == [False, False]


def test_non_str_reason_still_logged(env):
    f = send(env)
    f.finish(resp(accepted=False, reason=12345))
    assert env.out[-1]["result"] == "REJECTED"
    assert env.out[-1]["reason"] == "12345"


def test_on_done_never_raises(env):
    class Bad:
        @property
        def accepted(self):
            raise RuntimeError("boom")

    f = send(env)
    f.finish(Bad())        # 부른 쪽으로 예외가 새면 이 줄에서 실패
    assert env.log.dropped_lines == 1      # 잃은 줄은 세어 둔다


def test_cancelled_future_is_error_cancelled(env):
    f = send(env)
    f.cancelled = lambda: True      # result()를 읽으면 안 된다
    f.result = lambda: (_ for _ in ()).throw(AssertionError("result() 읽음"))
    for cb in list(f._cbs):
        cb(f)
    assert (env.out[-1]["result"], env.out[-1]["reason"]) == ("ERROR", "cancelled")


def test_bad_line_dropped_alone_writer_survives(tmp_path):
    node, log = _threaded(tmp_path)
    try:
        f = FakeFuture()
        log.sent(f, "report_trip", ref="a")
        f.finish(resp(accepted=False, reason="bad \ud800 surrogate"))
        f = FakeFuture()
        log.sent(f, "report_trip", ref="ok")
        f.finish(resp(accepted=True))
        assert _wait(lambda: any(x.get("ref") == "ok" for x in _read(log.path)))
        assert log._writer.is_alive()
    finally:
        log.close()
    assert log.dropped_lines == 1
    assert not any(x.get("ref") == "a" for x in _read(log.path))
    assert len([w for w in node.warnings if "bad line" in w]) == 1


def test_sink_append_raising_once_keeps_writer(tmp_path):
    class Flaky:
        def __init__(self):
            self.got = []
            self.n = 0

        def append(self, x):
            self.n += 1
            if self.n == 1:
                raise RuntimeError("boom")
            self.got.append(x)

    sink = Flaky()
    log = CommLog(FakeNode({"comm_log_dir": str(tmp_path)}), mode=lambda: "T",
                  boot_id="b1", sink=sink)
    try:
        for i in range(3):
            f = FakeFuture()
            log.sent(f, "report_trip", ref=str(i))
            f.finish(resp(accepted=True))
        assert _wait(lambda: len(sink.got) >= 3)
        assert log._writer.is_alive()
    finally:
        log.close()
