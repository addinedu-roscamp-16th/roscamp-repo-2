"""운영 화면 HTTP(ops_web) 시험. 가짜 probe로 docker · tmux 없이 돈다.

계획: docs/superpowers/plans/2026-12-22-ops-screen.md Task 6
"""
import json
import re
import threading
import time
from pathlib import Path

import ops_web
import pytest
from fastapi.testclient import TestClient
from fleet_launcher_core import Choice
from ops_core import (
    CENTRAL_NOT_RUNNING,
    ESTOP_FAULT,
    REAL_WARNING,
    SPOTS,
    Action,
    BridgeState,
    CentralState,
    DbState,
    FleetState,
    Health,
    OpsState,
    PodeInput,
    PodeState,
)
from ops_web import create_app

DS = "192.168.0.252:11811"
ENV = {"IPONIC_DB_DSN": "service=ifp_test", "IPONIC_MY_DOMAIN": "45"}
ORIGIN = {"origin": "http://127.0.0.1:50001"}


def state(bridge_health=Health.STOPPED, work_state=None, net=None, server=None):
    return OpsState(DbState(Health.RUNNING, True),
                    BridgeState(bridge_health, net, (), False, work_state, server),
                    FleetState("꺼짐", (), None), DS, True, 1.0,
                    central=CentralState(Health.STOPPED, None, None, ()), estop_port_busy=False)


def fleet_up(net="real", server=DS):
    """주행 관제를 켤 수 있는 상태: 같은 망의 브리지 켜짐 + 비상정지 준비됨."""
    return state(Health.RUNNING, {"estop": {"active": False}}, net, server if net == "real" else None)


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
        self.pode = PodeState(None, None, False, None, ())
        self.pode_after = None      # run_action 뒤의 read_pode 값
        self.rows_before = []
        self.rows_after = []
        self.folder = None
        self.run_ok = True
        self.video_calls = []
        self.ip_calls = []
        self.saved = {"pc_ip": "", "podes": {
            k: {"host": "", "home": "", "spot": "P-1", "bag": True, "camera": True}
            for k in ("pode1", "pode2", "pode3")}}

    def read_pode(self):
        return self.pode

    def current_folder(self):
        return self.folder

    def pode_rows(self, folder):
        return [dict(r) for r in (self.rows_after if self.actions else self.rows_before)]

    def pode_saved(self):
        return self.saved

    def camera_ports(self):
        return {"pode1": 4000}

    def default_pc_ip(self, ip):
        self.ip_calls.append(ip)
        return "192.168.2.20"

    def video_seen(self, robots):
        self.video_calls.append(robots)
        return {k: True for k in robots}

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
        if self.pode_after is not None:
            self.pode = self.pode_after
        return self.run_ok, self.detail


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
    assert r.status_code == 200 and r.json() == {"confirm": "브리지가 응답하지 않습니다. 비상정지도 함께 꺼집니다. 그래도 끌까요?", "notes": []}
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
    p = FakeProbe(fleet_up())
    r = post(client(p, hist), REAL_FLEET)
    assert r.status_code == 200
    assert r.json()["confirm"].startswith("실물 장치를 움직입니다: Pode1")
    assert len(p.net_calls) == 1 and p.actions == []


def test_bridge_start_real_runs_network_check(hist):
    p = FakeProbe()
    p.net_reasons = ["망에 이미 비상정지가 있습니다"]
    r = post(client(p, hist), {"target": "bridge", "verb": "start", "net": "real", "server": DS})
    assert r.json() == {"blocked": ["망에 이미 비상정지가 있습니다"]}
    assert len(p.net_calls) == 1 and p.actions == []


def test_fleet_start_network_blocked(hist):
    p = FakeProbe(fleet_up())
    p.net_reasons = ["망에 이미 주행 관제가 있습니다"]
    r = post(client(p, hist), REAL_FLEET)
    assert r.json() == {"blocked": ["망에 이미 주행 관제가 있습니다"]}
    assert p.actions == []


def test_fleet_start_rechecks_state_after_network_check(hist):
    p = FakeProbe(fleet_up())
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
    p = FakeProbe(fleet_up())
    c = client(p, hist)
    post(c, REAL_FLEET)
    r = post(c, {**REAL_FLEET, "confirmed": True})
    assert r.status_code == 202
    wait_history(hist)
    assert len(p.net_calls) == 2 and len(p.actions) == 1


def test_start_notes_in_response(hist):
    p = FakeProbe(fleet_up("local"))
    r = post(client(p, hist), {"target": "fleet", "verb": "start", "net": "local",
                               "devices": {k: "mock" for k in ("pode1", "pode2", "pode3", "phody", "phony")}})
    assert r.status_code == 202
    assert r.json() == {"accepted": True, "notes": [CENTRAL_NOT_RUNNING]}


def test_notes_in_confirm_response(hist):
    r = post(client(FakeProbe(fleet_up()), hist), REAL_FLEET)
    assert r.json()["notes"] == [CENTRAL_NOT_RUNNING,
                                 "Pode1은 이 화면에서 연결하지 않았습니다. 따로 띄웠다면 무시하세요"]


def test_slow_network_check_keeps_lock(hist):
    ev = threading.Event()
    p = FakeProbe(fleet_up())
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


@pytest.mark.parametrize("path", ["/", "/static/ops.js", "/static/ops.css", "/static/index.html"])
def test_static_files_revalidated(hist, path):
    c = client(FakeProbe(), hist)
    first = c.get(path)
    assert first.status_code == 200 and first.headers["cache-control"] == "no-cache"
    if "etag" in first.headers and path != "/":
        again = c.get(path, headers={"if-none-match": first.headers["etag"]})
        assert again.status_code == 304 and again.headers["cache-control"] == "no-cache"


def test_page_words_no_internal_names(hist):
    html = client(FakeProbe(), hist).get("/").text
    visible = re.sub(r"<[^>]*>", " ", html)      # 화면에 보이는 글만(id · 속성 값은 뺌)
    assert "fleet_launcher.py" in visible        # 실행 명령은 그대로 보임
    plain = visible.replace("fleet_launcher.py", "").replace("ESTOP_REQUIRED=1", "")   # 환경변수 이름은 그대로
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


# ---- Pode 연결 준비 ----

PODE_BODY = {"target": "pode", "verb": "start", "server": DS, "pc_ip": "192.168.2.20", "memo": "it",
             "podes": {"pode1": {"host": "pinky@192.168.2.11", "home": "/home/pinky/ifp_it1218",
                                 "spot": "P-2", "bag": True, "camera": True},
                       "pode2": {"host": "pinky@192.168.2.12", "home": "", "spot": "P-1",
                                 "bag": True, "camera": False}}}
SESSION = "s20261224-153012_it"


def pode_state(**robots):
    return PodeState(SESSION, "connecting", True, "pode1", tuple(robots.items()))


def test_pode_start_accepted_writes_history(hist):
    p = FakeProbe()
    p.detail = "시작함"
    p.pode_after = pode_state(pode1={}, pode2={})
    c = client(p, hist)
    r = post(c, PODE_BODY)
    assert r.status_code == 200 and r.json()["confirm"].startswith("실물 로봇을 띄웁니다: Pode1(시험판")
    assert p.actions == [] and p.server_calls == [DS]
    r = post(c, {**PODE_BODY, "confirmed": True})
    assert r.status_code == 202
    row = wait_history(hist)[-1]
    assert (row["target"], row["verb"], row["result"]) == ("pode", "start", "시작함")
    assert row["session"] == SESSION and row["server"] == DS
    assert row["podes"]["pode1"]["home"] == "/home/pinky/ifp_it1218"
    assert row["podes"]["pode2"]["home"] == "정규판"
    assert p.actions[0].podes[0] == ("pode1", PodeInput("pinky@192.168.2.11", "/home/pinky/ifp_it1218",
                                                        "P-2", True, True))


@pytest.mark.parametrize("verb", ["start", "check"])
def test_pode_start_server_down_blocked(hist, verb):
    p = FakeProbe()
    p.server_up = False
    r = post(client(p, hist), {**PODE_BODY, "verb": verb, "confirmed": True})
    assert r.json() == {"blocked": [f"디스커버리 서버 PC({DS})가 응답하지 않습니다"]}
    assert p.server_calls == [DS] and p.actions == []


def test_pode_check_runs_without_question(hist):
    p = FakeProbe()
    assert post(client(p, hist), {**PODE_BODY, "verb": "check"}).status_code == 202
    row = wait_history(hist)[-1]
    assert row["result"] == "확인됨" and row["session"] is None and p.server_calls == [DS]


def test_pode_restart_history_names_robot(hist):
    p = FakeProbe(state())
    p.s = OpsState(p.s.db, p.s.bridge, p.s.fleet, DS, True, 1.0, central=p.s.central,
                   estop_port_busy=False, pode=pode_state(pode2={"STEP": "ssh", "RESULT": "fail"}))
    p.pode = p.s.pode
    assert post(client(p, hist), {"target": "pode", "verb": "restart", "robot": "pode2"}).status_code == 202
    row = wait_history(hist)[-1]
    assert (row["verb"], row["robot"], row["session"]) == ("restart", "pode2", SESSION)
    assert p.server_calls == []


def test_pode_stop_history_has_bag(hist, tmp_path):
    p = FakeProbe()
    p.pode = pode_state(pode1={})
    p.pode_after = PodeState(None, None, False, None, ())   # 정지에 성공하면 current가 없어짐
    p.s = OpsState(p.s.db, p.s.bridge, p.s.fleet, DS, True, 1.0, central=p.s.central,
                   estop_port_busy=False, pode=p.pode)
    p.folder = tmp_path
    p.rows_before = [{"pode": "pode1", "STEP": "camera", "RESULT": "ok"}]
    p.rows_after = [{"pode": "pode1", "STEP": "stop", "RESULT": "ok", "BAG_PATH": "/home/pinky/bags/s",
                     "BAG_SIZE": "85M"}]
    c = client(p, hist)
    r = post(c, {"target": "pode", "verb": "stop", "confirmed": True})
    assert r.status_code == 202
    row = wait_history(hist)[-1]
    assert (row["verb"], row["result"], row["session"]) == ("stop", "정지됨", SESSION)
    assert row["podes"]["pode1"] == {"step": "준비됨", "bag_path": "/home/pinky/bags/s", "bag_size": "85M"}


def test_logs_pode(hist):
    r = client(FakeProbe(), hist).get("/api/logs/pode")
    assert r.status_code == 200 and r.json() == {"text": "pode 로그"}


def test_state_has_pode(hist):
    p = FakeProbe()
    body = client(p, hist).get("/api/state").json()
    assert body["pode"] == {"session": None, "phase": None, "runner_alive": False, "waiting": None,
                            "robots": {}, "stale": False}
    assert body["pode_saved"] == p.saved and body["camera_ports"] == {"pode1": 4000}
    assert body["pc_ip_default"] is None and p.ip_calls == []


def test_state_pc_ip_default_from_saved_or_typed_host(hist):
    p = FakeProbe()
    c = client(p, hist)
    assert c.get("/api/state?host=pinky@192.168.2.13").json()["pc_ip_default"] == "192.168.2.20"
    p.saved["podes"]["pode2"]["host"] = "pinky@192.168.2.12"
    assert c.get("/api/state").json()["pc_ip_default"] == "192.168.2.20"
    assert p.ip_calls == ["192.168.2.13", "192.168.2.12"]


@pytest.mark.parametrize("phase, alive, age, stale", [
    (None, False, 61, True),     # phase를 쓰기 전에 죽은 스크립트
    (None, False, 60, False),    # 방금 띄움: 시작하는 중
    (None, True, 600, False),
    ("connecting", False, 1, True),
    ("ready", False, 1, True),
    ("failed", False, 600, True),
    ("failed", True, 600, False),
    ("stopped", False, 600, False),
    ("connecting", True, 600, False)])
def test_state_pode_stale(hist, phase, alive, age, stale):
    p = FakeProbe()
    p.s = OpsState(p.s.db, p.s.bridge, p.s.fleet, DS, True, 1000.0, central=p.s.central,
                   estop_port_busy=False,
                   pode=PodeState(SESSION, phase, alive, None, (("pode1", {}),), created=1000.0 - age))
    assert client(p, hist).get("/api/state").json()["pode"]["stale"] is stale


def test_api_video(hist):
    p = FakeProbe()
    c = client(p, hist)
    assert c.get("/api/video").json() == {}
    running = Choice(pode1_mock=False, pode2_mock=True, pode3_mock=False, phody_mock=False,
                     phony_mock=True, server=DS)
    p.s = OpsState(p.s.db, p.s.bridge, FleetState("켜짐", (), None, "real", DS, running), DS, True, 1.0,
                   central=p.s.central, estop_port_busy=False)
    assert c.get("/api/video").json() == {"pode1": True, "pode3": True}
    assert p.video_calls == [[], ["pode1", "pode3"]]


def test_fleet_start_consent_flow(hist):
    p = FakeProbe(fleet_up())
    p.s = OpsState(p.s.db, p.s.bridge, p.s.fleet, DS, True, 1.0, central=p.s.central, estop_port_busy=False,
                   pode=pode_state(pode1={"STEP": "camera", "RESULT": "ok"},
                                   pode2={"STEP": "ready", "RESULT": "run"}))
    body = {**REAL_FLEET, "devices": {**REAL_FLEET["devices"], "pode2": "real"}}
    c = client(p, hist)
    r = post(c, body)
    assert r.status_code == 200 and set(r.json()) == {"consent", "notes"}
    consent = r.json()["consent"]
    assert consent["phrase"] == "준비 안 된 Pode 확인" and "Pode2 READY 기다리는 중" in consent["text"]
    assert post(c, {**body, "consent": "다른 말"}).json()["consent"]["phrase"] == consent["phrase"]
    assert p.actions == []
    assert post(c, {**body, "consent": consent["phrase"]}).status_code == 202
    wait_history(hist)
    assert p.actions[0].confirmed is True


def test_page_has_pode_card(hist):
    html = client(FakeProbe(), hist).get("/").text
    visible = " ".join(re.sub(r"<[^>]*>", " ", html).split())
    assert visible.index("Pode 연결 준비") < visible.index("주행 관제")
    for word in ("확인", "연결", "정지", "영상 받을 PC", "메모", "DOCK_STUB=1", "ESTOP_REQUIRED=1",
                 "CLEANER=0", "MPPI=0", "영상 확인"):
        assert word in visible, word
    for aid in ("pode:check", "pode:start", "pode:stop"):
        assert f'data-action="{aid}"' in html
    assert 'data-log="pode"' in html
    assert re.search(r'<input[^>]*id="consent-input"[^>]*autocomplete="off"', html)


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


def test_imports_without_pythonpath():
    """`python tools/ops/ops_web.py`처럼 PYTHONPATH 없이도 모듈을 다 찾는다(12-24 실행 실패 재발 막기)."""
    import os
    import subprocess
    import sys as _sys
    from pathlib import Path as _Path

    web = _Path(__file__).resolve().parents[1] / "ops_web.py"
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    code = ("import runpy, sys; sys.argv=['ops_web.py']; "
            f"runpy.run_path({str(web)!r}, run_name='not_main')")
    r = subprocess.run([_sys.executable, "-c", code], env=env, cwd="/",
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr


# ---- 시작 자리 지도 ----

OPS_STATIC = Path(ops_web.__file__).resolve().parent / "static"


def test_estop_fault_text_matches_core():
    js = (OPS_STATIC / "ops.js").read_text(encoding="utf-8")
    assert f'const ESTOP_FAULT = "{ESTOP_FAULT}";' in js


def test_spot_map_coordinates_match_core():
    js = (OPS_STATIC / "ops.js").read_text(encoding="utf-8")
    block = re.search(r"const SPOTS = \{(.*?)\};", js, re.S).group(1)
    spots = {name: (float(x), float(y))
             for name, x, y in re.findall(r'"(P-\d)": \[([\d.]+), ([\d.]+)\]', block)}
    assert spots == SPOTS


def test_arena_image_is_served(hist):
    original = OPS_STATIC.parents[2] / "pc/service_bridge/service_bridge/web/static/img/arena_v7_a1.png"
    r = client(FakeProbe(), hist).get("/static/img/arena_v7_a1.png")
    assert r.status_code == 200 and r.content == original.read_bytes()
