"""운영 화면 HTTP(ops_web) 시험. 가짜 probe로 docker · tmux 없이 돈다.

계획: docs/superpowers/plans/2026-12-22-ops-screen.md Task 6
"""
import json
import re
import threading
import time

import ops_web
import pytest
from fastapi.testclient import TestClient
from ops_core import (
    CENTRAL_NOT_RUNNING,
    REAL_WARNING,
    Action,
    BridgeState,
    CentralState,
    DbState,
    FleetState,
    Health,
    OpsState,
)
from ops_web import create_app

DS = "192.168.0.252:11811"
ENV = {"IPONIC_DB_DSN": "service=ifp_test", "IPONIC_MY_DOMAIN": "45"}
ORIGIN = {"origin": "http://127.0.0.1:50001"}


def state(bridge_health=Health.STOPPED, work_state=None):
    return OpsState(DbState(Health.RUNNING, True), BridgeState(bridge_health, None, (), False, work_state),
                    FleetState("꺼짐", (), None), DS, True, 1.0,
                    central=CentralState(Health.STOPPED, None, None, ()), estop_port_busy=False)


class FakeProbe:
    def __init__(self, s=None, wait=None, detail="ok"):
        self.s = s or state()
        self.wait = wait            # threading.Event: 설정될 때까지 run_action이 기다림
        self.detail = detail
        self.actions = []
        self.done = threading.Event()
        self.net_reasons = []       # network_blockers가 돌려줄 까닭
        self.net_calls = []
        self.net_wait = None        # 설정될 때까지 network_blockers가 기다림
        self.server_up = True
        self.server_calls = []

    def read_state(self, env):
        return self.s

    def secrets_present(self):
        return True

    def server_ok(self, addr):
        self.server_calls.append(addr)
        return self.server_up

    def network_blockers(self, a, env):
        self.net_calls.append(a)
        if self.net_wait:
            self.net_wait.wait(5)
        return list(self.net_reasons)

    def logs(self, target):
        return f"{target} 로그"

    def run_action(self, a, env):
        self.actions.append(a)
        if self.wait:
            self.wait.wait(5)
        return True, self.detail


@pytest.fixture
def hist(tmp_path):
    return tmp_path / "state/iponic/ops_history.jsonl"


def client(probe, hist, env=ENV):
    app = create_app(probe, hist, env, user="ane", clock=lambda: 1797900000.0)
    return TestClient(app, base_url="http://127.0.0.1:50001")


def wait_history(hist, n=1):
    for _ in range(100):
        if hist.exists() and len(hist.read_text().splitlines()) >= n:
            return [json.loads(x) for x in hist.read_text().splitlines()]
        time.sleep(0.02)
    raise AssertionError("이력이 쓰이지 않음")


def post(c, body, **kw):
    return c.post("/api/action", json=body, headers=ORIGIN, **kw)


# ---- 요청 검사 ----

def test_state_ok(hist):
    r = client(FakeProbe(), hist).get("/api/state")
    assert r.status_code == 200
    body = r.json()
    assert body["busy"] is None and body["last"] is None and body["history"] == []
    assert body["db"]["health"] == "켜짐" and body["ds"] == {"addr": DS, "ok": True, "locked": False}


def test_bad_host_is_403(hist):
    r = client(FakeProbe(), hist).get("/api/state", headers={"host": "evil.example:50001"})
    assert r.status_code == 403 and r.json() == {"error": "허용되지 않은 주소입니다"}


def test_cross_origin_post_is_403(hist):
    p = FakeProbe()
    r = client(p, hist).post("/api/action", json={"target": "db", "verb": "stop"},
                             headers={"origin": "http://evil.example"})
    assert r.status_code == 403 and p.actions == []


def test_post_without_origin_is_403(hist):
    r = client(FakeProbe(), hist).post("/api/action", json={"target": "db", "verb": "stop"})
    assert r.status_code == 403


def test_api_docs_closed(hist):
    c = client(FakeProbe(), hist)
    assert c.get("/docs").status_code == 404 and c.get("/openapi.json").status_code == 404


# ---- 조작 ----

def test_unknown_action_is_400(hist):
    r = post(client(FakeProbe(), hist), {"target": "fleet", "verb": "restart"})
    assert r.status_code == 400 and r.json() == {"error": "허용되지 않은 조작입니다"}


def test_not_json_is_400(hist):
    r = client(FakeProbe(), hist).post("/api/action", content=b"db stop", headers=ORIGIN)
    assert r.status_code == 400


def test_blocked_returns_reasons(hist):
    p = FakeProbe(state(bridge_health=Health.RUNNING, work_state={"run_mode": "PAUSE"}))
    r = post(client(p, hist), {"target": "db", "verb": "stop"})
    assert r.status_code == 200
    assert r.json() == {"blocked": ["브리지가 DB를 쓰고 있습니다. 브리지를 먼저 끄세요"]}
    assert p.actions == [] and not hist.exists()


def test_confirm_then_accept(hist):
    p = FakeProbe(state(bridge_health=Health.RUNNING, work_state=None))
    c = client(p, hist)
    r = post(c, {"target": "bridge", "verb": "stop"})
    assert r.status_code == 200 and r.json() == {"confirm": "브리지가 응답하지 않습니다. 그래도 끌까요?", "notes": []}
    assert p.actions == []
    r = post(c, {"target": "bridge", "verb": "stop", "confirmed": True})
    assert r.status_code == 202 and r.json() == {"accepted": True, "notes": []}
    wait_history(hist)
    assert p.actions == [Action("bridge", "stop", None, True)]


def test_real_start_asks_then_runs(hist):
    p = FakeProbe()
    c = client(p, hist)
    r = post(c, {"target": "bridge", "verb": "start", "net": "real", "server": DS})
    assert r.json() == {"confirm": REAL_WARNING.format(domain="6", server=DS), "notes": []}
    assert p.actions == []
    r = post(c, {"target": "bridge", "verb": "start", "net": "real", "server": DS, "confirmed": True})
    assert r.status_code == 202
    wait_history(hist)
    assert p.actions == [Action("bridge", "start", "real", True, DS)]


def test_second_action_while_busy_is_409(hist):
    ev = threading.Event()
    p = FakeProbe(wait=ev)
    c = client(p, hist)
    assert post(c, {"target": "db", "verb": "stop"}).status_code == 202
    r = post(c, {"target": "db", "verb": "stop"})
    assert r.status_code == 409 and r.json() == {"error": "처리 중입니다"}
    ev.set()
    rows = wait_history(hist)
    assert len(rows) == 1 and rows[0]["target"] == "db" and rows[0]["ok"] is True
    for _ in range(100):            # 이력을 쓴 뒤 잠금을 풂
        if c.get("/api/state").json()["busy"] is None:
            break
        time.sleep(0.02)
    assert post(c, {"target": "db", "verb": "stop"}).status_code == 202


def test_state_answers_while_busy(hist):
    ev = threading.Event()
    c = client(FakeProbe(wait=ev), hist)
    post(c, {"target": "db", "verb": "stop"})
    r = c.get("/api/state")
    ev.set()
    assert r.status_code == 200
    assert r.json()["busy"] == {"target": "db", "verb": "stop", "since": 1797900000.0}


def test_run_action_exception_releases_lock(hist):
    class Boom(FakeProbe):
        def run_action(self, a, env):
            raise RuntimeError("터짐")

    c = client(Boom(), hist)
    assert post(c, {"target": "db", "verb": "stop"}).status_code == 202
    rows = wait_history(hist)
    assert rows[0]["ok"] is False and "터짐" in rows[0]["detail"]
    assert c.get("/api/state").json()["busy"] is None


# ---- 주행 관제 · central ----

REAL_FLEET = {"target": "fleet", "verb": "start", "net": "real", "server": DS,
              "devices": {"pode1": "real", "pode2": "mock", "pode3": "mock", "phody": "mock", "phony": "mock"}}


def test_fleet_start_real_runs_network_check_then_asks(hist):
    p = FakeProbe()
    r = post(client(p, hist), REAL_FLEET)
    assert r.status_code == 200
    assert r.json()["confirm"].startswith("실물 장치를 움직입니다: Pode1")
    assert len(p.net_calls) == 1 and p.actions == []


def test_fleet_start_network_blocked(hist):
    p = FakeProbe()
    p.net_reasons = ["망에 이미 주행 관제가 있습니다"]
    r = post(client(p, hist), REAL_FLEET)
    assert r.json() == {"blocked": ["망에 이미 주행 관제가 있습니다"]}
    assert p.actions == []


def test_fleet_start_rechecks_state_after_network_check(hist):
    p = FakeProbe()
    ext = OpsState(p.s.db, p.s.bridge, FleetState("외부 실행", ("tmux",), None), DS, True, 1.0,
                   central=p.s.central, estop_port_busy=False)
    reads = []

    def read_state(env):
        reads.append(1)
        return p.s if len(reads) == 1 else ext

    p.read_state = read_state
    r = post(client(p, hist), REAL_FLEET)
    assert r.json() == {"blocked": ["호스트에서 띄운 주행 관제가 돌고 있습니다(tmux). 그 세션을 먼저 끄세요"]}
    assert len(p.net_calls) == 1 and p.actions == [] and len(reads) == 2


def test_real_server_unreachable_blocked(hist):
    p = FakeProbe()
    p.server_up = False
    r = post(client(p, hist), {"target": "central", "verb": "start", "net": "real", "server": "10.0.0.5:11811"})
    assert r.json() == {"blocked": ["디스커버리 서버 PC(10.0.0.5:11811)가 응답하지 않습니다"]}
    assert p.server_calls == ["10.0.0.5:11811"] and p.net_calls == [] and p.actions == []


def test_local_start_skips_server_check(hist):
    p = FakeProbe()
    r = post(client(p, hist), {"target": "central", "verb": "start", "net": "local"})
    assert r.status_code == 202 and p.server_calls == []
    wait_history(hist)
    assert p.actions == [Action("central", "start", "local")]


def test_network_check_runs_again_when_confirmed(hist):
    p = FakeProbe()
    c = client(p, hist)
    post(c, REAL_FLEET)
    r = post(c, {**REAL_FLEET, "confirmed": True})
    assert r.status_code == 202
    wait_history(hist)
    assert len(p.net_calls) == 2 and len(p.actions) == 1


def test_start_notes_in_response(hist):
    p = FakeProbe()
    r = post(client(p, hist), {"target": "fleet", "verb": "start", "net": "local",
                               "devices": {k: "mock" for k in ("pode1", "pode2", "pode3", "phody", "phony")}})
    assert r.status_code == 202
    assert r.json() == {"accepted": True, "notes": [CENTRAL_NOT_RUNNING]}


def test_notes_in_confirm_response(hist):
    r = post(client(FakeProbe(), hist), REAL_FLEET)
    assert r.json()["notes"] == [CENTRAL_NOT_RUNNING,
                                 "Pode1은 이 화면에서 연결하지 않았습니다. 따로 띄웠다면 무시하세요"]


def test_slow_network_check_keeps_lock(hist):
    ev = threading.Event()
    p = FakeProbe()
    p.net_wait = ev
    c = client(p, hist)
    result = {}
    t = threading.Thread(target=lambda: result.update(r=post(c, REAL_FLEET)))
    t.start()
    for _ in range(100):
        if p.net_calls:
            break
        time.sleep(0.02)
    r = post(c, {"target": "db", "verb": "stop"})
    assert r.status_code == 409
    busy = c.get("/api/state").json()["busy"]
    assert busy and busy["target"] == "fleet"
    ev.set()
    t.join(5)
    assert result["r"].status_code == 200
    assert c.get("/api/state").json()["busy"] is None


# ---- 이력 ----

def test_history_written_without_secrets(hist):
    p = FakeProbe(detail="접속 service=ifp_test 로 켰습니다")
    c = client(p, hist)
    post(c, {"target": "db", "verb": "stop"})
    wait_history(hist)
    text = hist.read_text()
    assert "service=" not in text and "***" in text
    assert (hist.parent.stat().st_mode & 0o777) == 0o700


def test_history_in_state_newest_first(hist):
    hist.parent.mkdir(parents=True)
    rows = [{"at": f"t{i}", "user": "ane", "target": "db", "verb": "stop", "net": None, "ok": True,
             "detail": ""} for i in range(25)]
    hist.write_text("\n".join(json.dumps(r) for r in rows[:10]) + "\n깨진 줄\n"
                    + "\n".join(json.dumps(r) for r in rows[10:]) + "\n")
    body = client(FakeProbe(), hist).get("/api/state").json()
    assert [r["at"] for r in body["history"]] == [f"t{i}" for i in range(24, 4, -1)]
    assert body["last"]["at"] == "t24"


# ---- 로그 · 화면 ----

def test_logs(hist):
    r = client(FakeProbe(), hist).get("/api/logs/bridge")
    assert r.status_code == 200 and r.json() == {"text": "bridge 로그"}


def test_logs_unknown_target_404(hist):
    assert client(FakeProbe(), hist).get("/api/logs/estop").status_code == 404


def test_logs_central(hist):
    r = client(FakeProbe(), hist).get("/api/logs/central")
    assert r.status_code == 200 and r.json() == {"text": "central 로그"}


def test_index_served(hist, tmp_path, monkeypatch):
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<h1>운영 화면</h1>")
    monkeypatch.setattr(ops_web, "STATIC_DIR", static)
    r = client(FakeProbe(), hist).get("/")
    assert r.status_code == 200 and "운영 화면" in r.text


def test_real_static_files_served(hist):
    c = client(FakeProbe(), hist)
    page = c.get("/")
    assert page.status_code == 200 and "/static/ops.js" in page.text and "/static/ops.css" in page.text
    assert c.get("/static/ops.js").status_code == 200
    assert c.get("/static/ops.css").status_code == 200


def test_page_words_no_internal_names(hist):
    html = client(FakeProbe(), hist).get("/").text
    visible = re.sub(r"<[^>]*>", " ", html)      # 화면에 보이는 글만(id · 속성 값은 뺌)
    assert "fleet_launcher.py" in visible        # 실행 명령은 그대로 보임
    plain = visible.replace("fleet_launcher.py", "")
    assert "fleet" not in plain.lower() and "estop" not in plain.lower()


def test_page_has_central_and_fleet_controls(hist):
    html = client(FakeProbe(), hist).get("/").text
    visible = " ".join(re.sub(r"<[^>]*>", " ", html).split())
    for word in ("Pode1", "Pode2", "Pode3", "작업셀 팔(Phody)", "출고 팔(Phony)", "실행", "정지", "목업", "실물"):
        assert word in visible, word
    for aid in ("central:start", "central:stop", "fleet:start", "fleet:stop"):
        assert f'data-action="{aid}"' in html
    for log in ("central", "fleet"):
        assert f'data-log="{log}"' in html
    assert 'id="ds-addr"' in html


# ---- main ----

def test_main_port_busy_exits_1(monkeypatch, capsys):
    monkeypatch.setattr(ops_web, "port_free", lambda host, port: False)
    monkeypatch.setattr(ops_web.uvicorn, "run", lambda *a, **k: pytest.fail("띄우면 안 됨"))
    with pytest.raises(SystemExit) as e:
        ops_web.main()
    assert e.value.code == 1
    assert "포트 50001을 다른 프로그램이 쓰고 있습니다" in capsys.readouterr().err


def test_main_binds_loopback_50001(monkeypatch):
    seen = {}
    monkeypatch.setattr(ops_web, "port_free", lambda host, port: True)
    monkeypatch.setattr(ops_web.uvicorn, "run", lambda app, **k: seen.update(k))
    ops_web.main()
    assert seen["host"] == "127.0.0.1" and seen["port"] == 50001
