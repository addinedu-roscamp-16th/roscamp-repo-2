import json
import logging
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from log_ingest.keys import generate_keypair, load_private_key
from log_ingest.lines import MAX_BODY
from log_ingest.registry import Registry
from log_ingest.server import ServerConfig, create_app, load_server_config
from log_ingest.store import InsertResult, StoreUnavailable
from log_ingest.token import make_token

NOW = datetime(2026, 12, 10, 4, 0, tzinfo=timezone.utc).timestamp()
GOOD = {"v": 1, "ts": "2026-12-10T03:00:00.123+00:00", "seq": 1, "host": "h",
        "node": "service_bridge", "boot_id": "abc123", "up_s": 1.5,
        "system_mode": "TEST", "kind": "srv", "side": "client",
        "name": "submit_trip", "target": "", "ref": "T1", "attempt": 1,
        "phase": "answer", "result": "OK", "reason": "", "ms": 12.345,
        "limit_ms": 3000}


def lines(n, bad_at=()):
    out = []
    for i in range(n):
        d = dict(GOOD, seq=i + 1)
        if i in bad_at:
            del d["ms"]
        out.append(json.dumps(d))
    return ("\n".join(out) + "\n").encode()


class FakeStore:
    def __init__(self, fail=False, dup=()):
        self.fail = fail
        self.dup = set(dup)  # rows 안 0부터의 위치
        self.calls = []

    def insert(self, rows, sender):
        if self.fail:
            raise StoreUnavailable("down")
        self.calls.append((rows, sender))
        idx = list(range(len(rows)))
        return InsertResult(inserted=[i for i in idx if i not in self.dup],
                            duplicate=[i for i in idx if i in self.dup])

    def ping(self):
        return not self.fail


@pytest.fixture
def env(tmp_path):
    priv, pub = tmp_path / "k.pem", tmp_path / "k.pub"
    generate_keypair(priv, pub)
    reg = tmp_path / "senders.toml"
    reg.write_text('[senders.control]\npublic_key = "k.pub"\n')
    store = FakeStore()
    app = create_app(Registry(reg), store, started_at=NOW - 3600,
                     clock=lambda: NOW)
    return type("E", (), dict(client=TestClient(app), key=load_private_key(priv),
                              store=store, reg=reg, tmp=tmp_path))


def post(env, body, sub="control", token_now=NOW, token=None, auth=True,
         headers=None):
    if token is None:
        token = make_token(env.key, sub, body, token_now)
    h = {"Content-Type": "application/x-ndjson"}
    if auth:
        h["Authorization"] = f"Bearer {token}"
    h.update(headers or {})
    return env.client.post("/v1/comm_log", content=body, headers=h)


def test_ok(env):
    r = post(env, lines(3))
    assert r.status_code == 200
    assert r.json() == {"inserted": 3, "duplicate": 0, "rejected": []}
    assert env.store.calls[0][1] == "control"


def test_counts_sum(env):
    r = post(env, lines(3, bad_at=(1,)))
    j = r.json()
    assert j["rejected"] == [{"line": 2, "reason": "fields"}]
    assert j["inserted"] + j["duplicate"] + len(j["rejected"]) == 3
    assert len(env.store.calls[0][0]) == 2


def test_duplicate_and_store_reject_map_to_original_lines(env):
    class S(FakeStore):
        def insert(self, rows, sender):
            return InsertResult(inserted=[0], duplicate=[1], rejected=[(2, "range")])
    app = create_app(Registry(env.reg), S(), started_at=NOW - 3600, clock=lambda: NOW)
    env.client = TestClient(app)
    # 2번째 줄이 틀림 → 저장소에는 1 · 3 · 4번 줄이 가고, 저장소의 2번(0부터)은 원래 4번 줄
    r = post(env, lines(4, bad_at=(1,)))
    assert r.json() == {"inserted": 1, "duplicate": 1, "rejected": [
        {"line": 2, "reason": "fields"}, {"line": 4, "reason": "range"}]}


def test_no_auth_header(env):
    r = post(env, lines(1), auth=False)
    assert r.status_code == 401 and r.json() == {"error": "token", "reason": "format"}


def test_bad_auth_shape(env):
    r = post(env, lines(1), headers={"Authorization": "Basic abc"})
    assert r.status_code == 401 and r.json()["reason"] == "format"


def test_unknown_sub(env):
    r = post(env, lines(1), sub="nobody")
    assert r.status_code == 401 and r.json()["reason"] == "unknown_sub"


def test_clock(env):
    r = post(env, lines(1), token_now=NOW - 90)
    j = r.json()
    assert r.status_code == 401 and j["reason"] == "clock"
    assert datetime.fromisoformat(j["server_time"]).timestamp() == NOW


def test_replay(env):
    body = lines(1)
    tok = make_token(env.key, "control", body, NOW)
    assert post(env, body, token=tok).status_code == 200
    r = post(env, body, token=tok)
    assert r.status_code == 401 and r.json()["reason"] == "replay"


def test_body_hash(env):
    tok = make_token(env.key, "control", lines(1), NOW)
    r = post(env, lines(2), token=tok)
    assert r.status_code == 401 and r.json()["reason"] == "body_hash"


def test_too_large_with_length(env):
    r = post(env, b"x" * (MAX_BODY + 1))
    assert r.status_code == 413 and r.json() == {"error": "too_large"}


def test_too_large_chunked(env):
    def gen2():
        yield b"x" * MAX_BODY
        yield b"x"
    tok = make_token(env.key, "control", b"x" * (MAX_BODY + 1), NOW)
    r = env.client.post("/v1/comm_log", content=gen2(), headers={
        "Authorization": f"Bearer {tok}", "Content-Type": "application/x-ndjson"})
    assert r.status_code == 413
    assert "content-length" not in r.request.headers


def test_exact_max_body_not_413(env):
    r = post(env, b"x" * MAX_BODY)
    assert r.status_code == 400  # no_newline, 크기는 통과


def test_body_errors(env):
    assert post(env, lines(1)[:-1]).json() == {"error": "body", "reason": "no_newline"}
    assert post(env, b"").json() == {"error": "body", "reason": "empty"}
    r = post(env, lines(1001))
    assert r.status_code == 400 and r.json()["reason"] == "too_many_lines"


def test_db_down(env):
    env.store.fail = True
    r = post(env, lines(1))
    assert r.status_code == 503 and r.json() == {"error": "db"}


def test_registry_broken(env):
    env.reg.write_text("깨진 [[[")
    r = post(env, lines(1))
    assert r.status_code == 401 and r.json()["reason"] == "registry"


def test_health(env):
    assert env.client.get("/v1/health").json() == {"ok": True, "db": True}
    env.store.fail = True
    assert env.client.get("/v1/health").json() == {"ok": True, "db": False}


def test_no_token_in_logs(env, caplog):
    caplog.set_level(logging.DEBUG)
    body = lines(1)
    tok = make_token(env.key, "control", body, NOW)
    post(env, body, token=tok)
    post(env, body, token=tok)
    post(env, lines(1), auth=False)
    env.store.fail = True
    post(env, lines(1))
    text = caplog.text
    assert tok not in text and "Bearer" not in text
    assert "control" in text  # 요청 한 줄 로그가 있음


def test_config_rejects_any_addr(tmp_path):
    bads = ('["0.0.0.0"]', '["127.0.0.1", "::"]', '["0"]', '["0.0"]', '["0x0"]',
            '["::0"]', '["0:0:0:0:0:0:0:0"]', '["localhost"]', '[""]')
    for bad in bads:
        p = tmp_path / "s.toml"
        p.write_text(f'listen = {bad}\nregistry = "r.toml"\n')
        with pytest.raises(ValueError):
            load_server_config(p)


def test_config_defaults(tmp_path):
    p = tmp_path / "s.toml"
    p.write_text('listen = ["127.0.0.1"]\nregistry = "/x/r.toml"\n')
    cfg = load_server_config(p)
    assert cfg == ServerConfig(listen=["127.0.0.1"], port=8090,
                               registry=cfg.registry, pg_service="ifp_log_ingest")
    assert str(cfg.registry) == "/x/r.toml"


def test_config_accepts_ip_literals(tmp_path):
    p = tmp_path / "s.toml"
    p.write_text('listen = ["127.0.0.1", "::1"]\nregistry = "r.toml"\n')
    assert load_server_config(p).listen == ["127.0.0.1", "::1"]


def test_401_reason_in_log(env, caplog):
    caplog.set_level(logging.INFO)
    body = lines(1)
    tok = make_token(env.key, "control", body, NOW)
    post(env, body, token=tok)
    post(env, body, token=tok)          # 같은 jti
    assert "status=401 reason=replay" in caplog.text
    assert tok not in caplog.text
