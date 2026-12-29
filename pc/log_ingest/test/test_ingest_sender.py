"""보내는 도구 시험. 네트워크 없이 가짜 send로 돌린다."""
import fcntl
import hashlib
import json
import logging
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import jwt
import pytest

from log_ingest.keys import generate_keypair, load_public_key
from log_ingest.sender import (SenderConfig, State, StateError, http_send,
                               load_sender_config, main, next_delay,
                               run_forever, run_once)

GOOD = {"v": 1, "ts": "2026-12-10T03:00:00.123+00:00", "seq": 1, "host": "h",
        "node": "service_bridge", "boot_id": "abc123", "up_s": 1.5,
        "system_mode": "TEST", "kind": "srv", "side": "client",
        "name": "submit_trip", "target": "", "ref": "T1", "attempt": 1,
        "phase": "answer", "result": "OK", "reason": "", "ms": 12.345,
        "limit_ms": 3000}
HEADER = json.dumps({"v": 1, "seq": 0, "kind": "header", "host": "h",
                     "node": "n", "boot_id": "abc123",
                     "ts": "2026-12-10T03:00:00+00:00"}) + "\n"


def jl(i, ts=None):
    d = dict(GOOD, seq=i)
    if ts:
        d["ts"] = ts
    return json.dumps(d, separators=(",", ":")) + "\n"


class Fake:
    """받은 본문 · 토큰을 기록하고, 정해 둔 응답을 차례로 돌려준다(없으면 모두 받음)."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.bodies, self.tokens = [], []

    def __call__(self, body, token):
        self.bodies.append(body)
        self.tokens.append(token)
        if self.responses:
            r = self.responses.pop(0)
            return r(body) if callable(r) else r
        n = len(body.splitlines())
        return 200, {"inserted": n, "duplicate": 0, "rejected": []}

    def line_counts(self):
        return [len(b.splitlines()) for b in self.bodies]


@pytest.fixture
def env(tmp_path):
    priv, pub = tmp_path / "k.pem", tmp_path / "k.pub"
    generate_keypair(priv, pub)
    logs = tmp_path / "comm"
    logs.mkdir()
    st = tmp_path / "state" / "s.json"
    cfg = SenderConfig(server_url="http://127.0.0.1:9", sub="pc-a",
                       private_key=priv, comm_log_dir=logs, state_file=st)
    cfg.pub = pub
    return cfg


def write(cfg, name, n, start=1, header=True, mode="w"):
    with open(cfg.comm_log_dir / name, mode) as f:
        if header and mode == "w":
            f.write(HEADER)
        for i in range(start, start + n):
            f.write(jl(i))


def state_of(cfg):
    return State.load(cfg.state_file)


def offset_of(cfg, name):
    return state_of(cfg).files[name]["offset"]


def rejected(cfg):
    p = cfg.state_file.parent / "rejected.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def go(cfg, send, now=None, **kw):
    return run_once(cfg, State.load(cfg.state_file), send,
                    time.time() if now is None else now, **kw)


def start(cfg):
    """처음 켜기(기존 파일 표시)를 끝낸 상태 파일을 만든다."""
    assert go(cfg, Fake())


def test_first_run_skips_existing(env):
    write(env, "a.jsonl", 3)
    f = Fake()
    assert go(env, f)
    assert f.bodies == []
    write(env, "a.jsonl", 2, start=4, mode="a")
    assert go(env, f)
    assert f.line_counts() == [2]
    assert b'"seq":4' in f.bodies[0] and b'"seq":1,' not in f.bodies[0]


@pytest.mark.parametrize("missing", [True, False])
def test_initialization_waits_for_readable_log_dir(env, monkeypatch, missing):
    f = Fake()
    state = state_of(env)
    if missing:
        env.comm_log_dir.rmdir()
        assert not run_once(env, state, f, time.time())
        env.comm_log_dir.mkdir()
    else:
        iterdir = type(env.comm_log_dir).iterdir

        def denied(path):
            if path == env.comm_log_dir:
                raise PermissionError("기록 폴더를 읽을 수 없음")
            return iterdir(path)

        with monkeypatch.context() as m:
            m.setattr(type(env.comm_log_dir), "iterdir", denied)
            assert not run_once(env, state, f, time.time())
    assert not state.initialized
    assert not env.state_file.exists()

    write(env, "a.jsonl", 2)
    assert run_once(env, state, f, time.time())
    assert f.bodies == []
    write(env, "a.jsonl", 1, start=3, mode="a")
    assert go(env, f)
    assert f.line_counts() == [1]
    assert b'"seq":3' in f.bodies[0]


def test_new_file_after_start(env):
    write(env, "a.jsonl", 1)
    start(env)
    write(env, "b.jsonl", 3)
    f = Fake()
    assert go(env, f)
    assert f.line_counts() == [3]
    assert b"header" not in f.bodies[0]


def test_since_until_by_line_ts(env):
    with open(env.comm_log_dir / "a.jsonl", "w") as f:
        f.write(HEADER)
        for i, ts in enumerate(["2026-12-10T01:00:00+00:00",
                                "2026-12-10T02:00:00+00:00",
                                "2026-12-10T03:00:00+00:00",
                                "2026-12-10T04:00:00+00:00"], 1):
            f.write(jl(i, ts))
    env.since = datetime(2026, 12, 10, 2, tzinfo=timezone.utc)
    env.until = datetime(2026, 12, 10, 4, tzinfo=timezone.utc)
    f = Fake()
    assert go(env, f)
    assert f.line_counts() == [2]
    assert b'"seq":2' in f.bodies[0] and b'"seq":3' in f.bodies[0]
    assert offset_of(env, "a.jsonl") == (env.comm_log_dir / "a.jsonl").stat().st_size


def test_header_skipped(env):
    start(env)
    write(env, "a.jsonl", 2)
    f = Fake()
    assert go(env, f)
    assert b"header" not in f.bodies[0]
    assert offset_of(env, "a.jsonl") == (env.comm_log_dir / "a.jsonl").stat().st_size


def _unterminated(env, name="a.jsonl", n=0):
    write(env, name, n)
    with open(env.comm_log_dir / name, "a") as f:
        f.write('{"v":1,"seq":99')
    return env.comm_log_dir / name


def test_incomplete_line_waits(env):
    start(env)
    p = _unterminated(env)
    f = Fake()
    assert go(env, f, now=time.time())
    assert f.bodies == []
    assert offset_of(env, "a.jsonl") == len(HEADER)
    assert rejected(env) == []
    assert p.exists()


def test_incomplete_line_stale(env):
    start(env)
    p = _unterminated(env)
    old = time.time() - 360
    os.utime(p, (old, old))
    f = Fake()
    assert go(env, f, now=time.time())
    assert f.bodies == []
    assert offset_of(env, "a.jsonl") == p.stat().st_size
    r = rejected(env)
    assert len(r) == 1 and r[0]["reason"] == "incomplete_line"
    assert r[0]["file"] == "a.jsonl" and r[0]["offset"] == len(HEADER)
    assert r[0]["line"] == '{"v":1,"seq":99'


def test_good_and_incomplete_same_file(env):
    start(env)
    p = _unterminated(env, n=3)
    f = Fake()
    assert go(env, f, now=time.time())
    assert f.line_counts() == [3]
    good_end = p.stat().st_size - len('{"v":1,"seq":99')
    assert offset_of(env, "a.jsonl") == good_end
    old = time.time() - 360
    os.utime(p, (old, old))
    assert go(env, f, now=time.time())
    assert f.line_counts() == [3]
    assert offset_of(env, "a.jsonl") == p.stat().st_size
    assert [r["reason"] for r in rejected(env)] == ["incomplete_line"]


def test_batching(env):
    start(env)
    write(env, "a.jsonl", 2500)
    f = Fake()
    assert go(env, f)
    assert f.line_counts() == [1000, 1000, 500]
    assert all(len(b) <= 1_048_576 for b in f.bodies)


def test_batching_by_bytes(env):
    start(env)
    big = dict(GOOD, reason="x" * 200)
    with open(env.comm_log_dir / "a.jsonl", "w") as fh:
        fh.write(HEADER)
        for i in range(1, 6000):
            fh.write(json.dumps(dict(big, seq=i)) + "\n")
    f = Fake()
    assert go(env, f)
    assert len(f.bodies) >= 2
    assert all(len(b) <= 1_048_576 for b in f.bodies)
    assert sum(f.line_counts()) == 5999


def test_413_halves(env):
    start(env)
    write(env, "a.jsonl", 8)
    f = Fake((413, None))
    assert go(env, f)
    assert f.line_counts() == [8, 4, 4]
    assert offset_of(env, "a.jsonl") == (env.comm_log_dir / "a.jsonl").stat().st_size


def test_413_single_line_rejected(env):
    start(env)
    write(env, "a.jsonl", 2)
    f = Fake((413, None), (413, None))
    # 2줄 413 -> 반으로 -> 첫 줄 413 -> too_large, 나머지 1줄은 보냄
    assert go(env, f)
    r = rejected(env)
    assert [x["reason"] for x in r] == ["too_large"]
    assert offset_of(env, "a.jsonl") == (env.comm_log_dir / "a.jsonl").stat().st_size


def test_rejected_written_before_offset(env):
    start(env)
    write(env, "a.jsonl", 3)
    f = Fake((200, {"inserted": 2, "duplicate": 0,
                    "rejected": [{"line": 2, "reason": "fields"}]}))
    assert go(env, f)
    r = rejected(env)
    assert len(r) == 1 and r[0]["reason"] == "fields" and r[0]["file"] == "a.jsonl"
    assert '"seq":2' in r[0]["line"]
    assert r[0]["offset"] == len(HEADER) + len(jl(1))
    assert offset_of(env, "a.jsonl") == (env.comm_log_dir / "a.jsonl").stat().st_size


def test_rejected_write_fail_keeps_offset(env):
    start(env)
    write(env, "a.jsonl", 3)
    (env.state_file.parent / "rejected.jsonl").mkdir()
    before = offset_of(env, "a.jsonl") if "a.jsonl" in state_of(env).files else 0
    f = Fake((200, {"inserted": 2, "duplicate": 0,
                    "rejected": [{"line": 1, "reason": "fields"}]}))
    assert go(env, f) is False
    st = state_of(env)
    assert st.files.get("a.jsonl", {}).get("offset", 0) == before


def test_count_mismatch_keeps_offset(env):
    start(env)
    write(env, "a.jsonl", 3)
    f = Fake((200, {"inserted": 1, "duplicate": 0, "rejected": []}))
    assert go(env, f) is False
    assert state_of(env).files.get("a.jsonl", {}).get("offset", 0) == 0


def test_bad_200_body_keeps_offset(env):
    start(env)
    write(env, "a.jsonl", 3)
    assert go(env, Fake((200, None))) is False
    assert go(env, Fake((200, {"inserted": 3}))) is False
    assert state_of(env).files.get("a.jsonl", {}).get("offset", 0) == 0


def test_connection_error_then_recover(env):
    start(env)
    write(env, "a.jsonl", 3)
    assert go(env, Fake((0, None))) is False
    assert state_of(env).files.get("a.jsonl", {}).get("offset", 0) == 0
    f = Fake()
    assert go(env, f) is True
    assert f.line_counts() == [3]
    assert offset_of(env, "a.jsonl") == (env.comm_log_dir / "a.jsonl").stat().st_size


@pytest.mark.parametrize("status", [400, 401, 503])
def test_other_failures_keep_offset(env, status):
    start(env)
    write(env, "a.jsonl", 3)
    assert go(env, Fake((status, {"error": "x"}))) is False
    assert state_of(env).files.get("a.jsonl", {}).get("offset", 0) == 0


def test_401_clock_warns(env, caplog):
    start(env)
    write(env, "a.jsonl", 1)
    caplog.set_level(logging.INFO, logger="log_ingest.sender")
    r = (401, {"error": "token", "reason": "clock",
               "server_time": "2026-12-10T03:00:00+00:00"})
    assert go(env, Fake(r)) is False
    msgs = [x for x in caplog.records if x.levelno == logging.WARNING]
    assert any("2026-12-10T03:00:00+00:00" in x.getMessage() for x in msgs)


def test_replaced_same_name(env):
    write(env, "a.jsonl", 2)
    start(env)
    p = env.comm_log_dir / "a.jsonl"
    p.unlink()
    with open(p, "w") as fh:     # 첫 줄(머리)이 다르고 크기는 더 큼
        fh.write(HEADER.replace("abc123", "zzz999"))
        for i in range(1, 6):
            fh.write(jl(i))
    f = Fake()
    assert go(env, f)
    assert f.line_counts() == [5]


def test_replaced_same_head_smaller(env):
    write(env, "a.jsonl", 5)
    start(env)
    p = env.comm_log_dir / "a.jsonl"
    p.write_text(HEADER + jl(1))      # 같은 inode, 크기 < offset
    f = Fake()
    assert go(env, f)
    assert f.line_counts() == [1]


def test_next_delay():
    cfg = SenderConfig("u", "s", Path("k"), Path("d"), Path("s"))
    assert [next_delay(cfg, n) for n in (0, 1, 2, 3, 4, 5, 9)] == \
        [5, 10, 20, 40, 60, 300, 300]


def test_pause_after_failures(env, caplog):
    write(env, "a.jsonl", 1)
    start(env)
    write(env, "a.jsonl", 2, start=2, mode="a")
    caplog.set_level(logging.INFO, logger="log_ingest.sender")
    sleeps = []
    calls = {"n": 0}

    def send(body, token):
        calls["n"] += 1
        if calls["n"] <= 7:
            return 0, None
        return 200, {"inserted": 2, "duplicate": 0, "rejected": []}

    st = State.load(env.state_file)
    run_forever(env, st, send, sleep=sleeps.append, clock=time.time, cycles=8)
    assert sleeps == [10, 20, 40, 60, 300, 300, 300, 5]
    warns = [r for r in caplog.records
             if r.levelno == logging.WARNING and "연속 5번 실패" in r.getMessage()]
    infos = [r for r in caplog.records if r.levelno == logging.INFO
             and "다시 보내기 시작" in r.getMessage()]
    assert len(warns) == 1 and len(infos) == 1
    assert "5분" in warns[0].getMessage()
    # 쉬기 시작한 뒤(WARN 이후)로 WARNING 이상은 그 WARN 하나뿐, 다음 실패는 다시 적지 않음
    loud = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert loud[-1] is warns[0]


def test_run_forever_survives_unexpected_error(env, caplog):
    write(env, "a.jsonl", 1)
    start(env)
    write(env, "a.jsonl", 1, start=2, mode="a")
    caplog.set_level(logging.INFO, logger="log_ingest.sender")
    n = {"c": 0}

    def send(body, token):
        n["c"] += 1
        if n["c"] == 1:
            raise RuntimeError("secret-body-and-token")
        return 200, {"inserted": 1, "duplicate": 0, "rejected": []}

    sleeps = []
    run_forever(env, State.load(env.state_file), send, sleep=sleeps.append,
                cycles=2)
    assert sleeps == [10, 5]
    assert offset_of(env, "a.jsonl") == (env.comm_log_dir / "a.jsonl").stat().st_size
    errs = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(errs) == 1 and "secret" not in errs[0].getMessage()


def test_http_send_swallows_http_errors(monkeypatch):
    import http.client
    import urllib.request
    for exc in (http.client.IncompleteRead(b"x"), http.client.BadStatusLine("x"),
                http.client.LineTooLong("x"), ValueError("bad")):
        def boom(*a, _e=exc, **k):
            raise _e
        monkeypatch.setattr(urllib.request, "urlopen", boom)
        assert http_send("http://127.0.0.1:1")(b"x\n", "t") == (0, None)


def test_incomplete_line_mtime_race(env, monkeypatch):
    """stat 때는 오래된 파일이었는데 읽기 직전 쓰는 쪽이 반쪽 줄을 붙인 경우."""
    from log_ingest import sender
    write(env, "a.jsonl", 1)
    start(env)
    p = env.comm_log_dir / "a.jsonl"
    old = time.time() - 600
    os.utime(p, (old, old))
    real = sender._head_of

    def head_then_append(path):
        h = real(path)                      # stat 뒤, 읽기 앞
        with open(p, "a") as fh:
            fh.write('{"v":1,"seq":')
        return h
    monkeypatch.setattr(sender, "_head_of", head_then_append)
    before = offset_of(env, "a.jsonl")
    f = Fake()
    assert go(env, f, now=time.time())
    assert f.bodies == [] and rejected(env) == []
    assert offset_of(env, "a.jsonl") == before


def _once_env(env, n):
    write(env, "a.jsonl", n)
    toml = env.state_file.parent.parent / "sender.toml"
    toml.write_text(
        f'server_url = "http://127.0.0.1:9"\nsub = "pc-a"\n'
        f'private_key = "{env.private_key}"\n'
        f'comm_log_dir = "{env.comm_log_dir}"\n'
        f'state_file = "{env.state_file}"\n')
    return toml


def test_once_sends_all_batches(env):
    toml = _once_env(env, 2500)
    f = Fake()
    assert main(["--config", str(toml), "--once", "--from-start"], send=f) == 0
    assert f.line_counts() == [1000, 1000, 500]


def test_once_exit_code_on_failure(env):
    toml = _once_env(env, 2500)
    f = Fake(None, (503, {"error": "db"}))
    f.responses[0] = lambda body: (200, {"inserted": 1000, "duplicate": 0, "rejected": []})
    assert main(["--config", str(toml), "--once", "--from-start"], send=f) == 1
    assert f.line_counts() == [1000, 1000]
    assert offset_of(env, "a.jsonl") > 0


def test_corrupt_state_stops(env):
    toml = _once_env(env, 3)
    env.state_file.parent.mkdir(parents=True)
    env.state_file.write_text("{")
    f = Fake()
    assert main(["--config", str(toml), "--once"], send=f) == 2
    assert f.bodies == []


def test_state_bad_shape(env):
    env.state_file.parent.mkdir(parents=True)
    env.state_file.write_text(json.dumps({"initialized": True, "files": {"a": {"offset": "x"}}}))
    with pytest.raises(StateError):
        State.load(env.state_file)
    env.state_file.write_text("[]")
    with pytest.raises(StateError):
        State.load(env.state_file)


def test_second_instance_refused(env):
    toml = _once_env(env, 3)
    env.state_file.parent.mkdir(parents=True)
    fd = os.open(str(env.state_file) + ".lock", os.O_CREAT | os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        f = Fake()
        assert main(["--config", str(toml), "--once"], send=f) == 2
        assert f.bodies == []
    finally:
        os.close(fd)


def test_token_per_request(env):
    start(env)
    write(env, "a.jsonl", 2500)
    f = Fake()
    assert go(env, f)
    pub = load_public_key(env.pub)
    claims = [jwt.decode(t, pub, algorithms=["EdDSA"]) for t in f.tokens]
    assert len({c["jti"] for c in claims}) == 3
    for c, b in zip(claims, f.bodies):
        assert c["bh"] == hashlib.sha256(b).hexdigest() and c["sub"] == "pc-a"


def test_config_defaults_and_since(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('server_url = "http://x:8090/"\nsub = "s"\nprivate_key = "~/k.pem"\n'
                 'since = 2026-12-01T00:00:00+09:00\nuntil = "2026-12-02T00:00:00Z"\n')
    c = load_sender_config(p)
    assert c.server_url == "http://x:8090"
    assert c.comm_log_dir == Path("~/iponic_logs/comm").expanduser()
    assert c.state_file == Path("~/.local/state/iponic/log_ingest_sender.json").expanduser()
    assert c.private_key == Path("~/k.pem").expanduser()
    assert c.since.utcoffset() is not None and c.until.utcoffset() is not None
    assert (c.interval_s, c.pause_after_failures, c.pause_s) == (5.0, 5, 300.0)


def test_config_naive_since_rejected(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('server_url = "u"\nsub = "s"\nprivate_key = "k"\n'
                 'since = "2026-12-01T00:00:00"\n')
    with pytest.raises(ValueError):
        load_sender_config(p)
    p.write_text('server_url = "u"\nsub = "s"\nprivate_key = "k"\n'
                 'since = 2026-12-01T00:00:00\n')
    with pytest.raises(ValueError):
        load_sender_config(p)
    assert main(["--config", str(p), "--once"]) == 2


def test_http_send_closed_port():
    status, js = http_send("http://127.0.0.1:1", timeout_s=2)(b"x\n", "tok")
    assert status == 0 and js is None


def test_no_server_libs():
    root = Path(__file__).resolve().parents[1]
    code = ("import sys, log_ingest.sender; "
            "bad=[m for m in ('fastapi','psycopg','uvicorn') if m in sys.modules]; "
            "sys.exit(1 if bad else 0)")
    env = dict(os.environ, PYTHONPATH=str(root))
    r = subprocess.run([sys.executable, "-c", code], env=env,
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_config_private_key_default_and_required_fields(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('server_url = "http://x:8090"\nsub = "s"\n')
    c = load_sender_config(p)
    assert c.private_key == Path("~/.config/iponic/log_ingest/sender_key.pem").expanduser()
    p.write_text('sub = "s"\n')
    with pytest.raises(ValueError):
        load_sender_config(p)


# ---- 최종 검토 보강 ----
def _bad_line_case(env, bad: bytes, reason):
    start(env)
    write(env, "a.jsonl", 1)
    with open(env.comm_log_dir / "a.jsonl", "ab") as f:
        f.write(bad + b"\n")
        f.write(jl(3).encode())
    write(env, "b.jsonl", 1)
    f = Fake()
    assert go(env, f)
    sent = b"".join(f.bodies)
    assert b'"seq":1' in sent and b'"seq":3' in sent and bad not in sent
    r = rejected(env)
    assert [x["reason"] for x in r] == [reason] and r[0]["file"] == "a.jsonl"
    assert offset_of(env, "a.jsonl") == (env.comm_log_dir / "a.jsonl").stat().st_size
    assert offset_of(env, "b.jsonl") == (env.comm_log_dir / "b.jsonl").stat().st_size


def test_non_utf8_line_rejected_others_sent(env):
    _bad_line_case(env, b'{"seq":2,"x":"\xff\xfe"}', "utf8")


def test_too_long_line_rejected_others_sent(env):
    _bad_line_case(env, b"x" * 4097, "too_long")


def test_line_of_exactly_max_is_sent(env):
    start(env)
    with open(env.comm_log_dir / "a.jsonl", "wb") as f:
        f.write(b"y" * 4096 + b"\n")
    f = Fake()
    assert go(env, f)
    assert f.line_counts() == [1] and rejected(env) == []


def test_400_reason_logged(env, caplog):
    start(env)
    write(env, "a.jsonl", 1)
    with caplog.at_level(logging.WARNING, logger="log_ingest.sender"):
        assert go(env, Fake((400, {"error": "body", "reason": "utf8"}))) is False
    assert "status=400 reason=utf8" in caplog.text
    assert "Bearer" not in caplog.text


def test_http_send_ignores_proxy_env(monkeypatch):
    import http.server
    import threading
    got = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            got.append(self.path)
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"inserted":1,"duplicate":0,"rejected":[]}')

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)   # 임의 포트, 시험 안에서만
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.delenv("NO_PROXY", raising=False)
    try:
        st, js = http_send(f"http://localhost:{srv.server_port}")(b"x\n", "t")
    finally:
        srv.shutdown()
        srv.server_close()
    assert st == 200 and got == ["/v1/comm_log"]


def test_main_private_key_failures_exit_2(env, caplog):
    toml = _once_env(env, 1)
    # 파일 없음
    env.private_key.unlink()
    assert main(["--config", str(toml), "--once"], send=Fake()) == 2
    # Ed25519가 아님
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    env.private_key.write_bytes(ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()))
    assert main(["--config", str(toml), "--once"], send=Fake()) == 2
    # 암호가 걸린 키
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    env.private_key.write_bytes(Ed25519PrivateKey.generate().private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.BestAvailableEncryption(b"pw")))
    assert main(["--config", str(toml), "--once"], send=Fake()) == 2
    assert "Traceback" not in caplog.text


def test_initialize_logs_each_file(env, caplog):
    write(env, "a.jsonl", 2)
    with caplog.at_level(logging.INFO, logger="log_ingest.sender"):
        assert go(env, Fake())
    size = (env.comm_log_dir / "a.jsonl").stat().st_size
    assert any("a.jsonl" in m and str(size) in m for m in caplog.messages)
