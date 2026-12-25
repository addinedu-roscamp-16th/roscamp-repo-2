"""운영 화면 판단(ops_core) 시험. ROS 없이 돈다.

설계: docs/superpowers/specs/2026-12-22-lan-container-operations-design.md 2장 · 4장
계획: docs/superpowers/plans/2026-12-22-ops-screen.md Task 4
"""
import json

import pytest
from fleet_launcher_core import Choice
from ops_core import (
    CENTRAL_NOT_RUNNING,
    FLEET_STOP_NO_ANSWER,
    REAL_WARNING,
    Action,
    BridgeState,
    CentralState,
    DbState,
    FleetState,
    Health,
    OpsState,
    blockers,
    choice_of,
    dock_taken,
    history_record,
    parse_action,
    request_refusal,
    same_net_reasons,
    start_notes,
    state_json,
)

DS = "192.168.0.252:11811"
DS2 = "10.0.0.5:11811"
MOCKS = {"pode1": "mock", "pode2": "mock", "pode3": "mock", "phody": "mock", "phony": "mock"}
ENV = {"IPONIC_DB_DSN": "service=ifp_test", "IPONIC_MY_DOMAIN": "45"}


def st(db_health=Health.RUNNING, db_ready=True, db_others=(),
       bridge_health=Health.STOPPED, net=None, external=(), port_busy=False, work_state=None,
       fleet_status="꺼짐", fleet_external=(), last_choice=None, ds_ok=True,
       central=Health.STOPPED, central_net=None, central_server=None, central_external=(),
       fleet_net=None, fleet_server=None, bridge_server=None, ds_locked=False, estop_busy=False):
    """기본: DB 켜짐 · 준비됨, 브리지 · central · 주행 관제 꺼짐, 포트 비었음 · 외부 없음, 서버 응답."""
    return OpsState(
        db=DbState(db_health, db_ready, tuple(db_others)),
        bridge=BridgeState(bridge_health, net, tuple(external), port_busy, work_state, bridge_server),
        fleet=FleetState(fleet_status, tuple(fleet_external), last_choice, fleet_net, fleet_server),
        ds_addr=DS, ds_ok=ds_ok, read_at=0.0,
        central=CentralState(central, central_net, central_server, tuple(central_external)),
        ds_locked=ds_locked, estop_port_busy=estop_busy)


# ---- 요청 검사 (설계 2장 "요청 위조 막기") ----

def test_request_refusal_get_ok():
    assert request_refusal("GET", "127.0.0.1:50001", None) is None


def test_request_refusal_get_localhost_ok():
    assert request_refusal("GET", "localhost:50001", None) is None


def test_request_refusal_bad_host():
    assert request_refusal("GET", "evil.example:50001", None) == "허용되지 않은 주소입니다"


def test_request_refusal_no_host():
    assert request_refusal("GET", None, None) == "허용되지 않은 주소입니다"


def test_request_refusal_other_port():
    assert request_refusal("GET", "127.0.0.1:8090", None) == "허용되지 않은 주소입니다"


def test_request_refusal_post_no_origin():
    assert request_refusal("POST", "localhost:50001", None) == "허용되지 않은 요청입니다"


def test_request_refusal_post_other_origin():
    assert request_refusal("POST", "localhost:50001", "http://evil.example") == "허용되지 않은 요청입니다"


def test_request_refusal_post_ok():
    assert request_refusal("POST", "localhost:50001", "http://localhost:50001") is None


def test_request_refusal_post_cross_local_origin_ok():
    assert request_refusal("POST", "127.0.0.1:50001", "http://localhost:50001") is None


# ---- 조작 해석 ----

def test_parse_action_db_stop():
    assert parse_action({"target": "db", "verb": "stop"}) == (Action("db", "stop"), None)


def test_parse_action_bridge_start_local():
    assert parse_action({"target": "bridge", "verb": "start", "net": "local"}) == \
        (Action("bridge", "start", "local"), None)


def test_parse_action_confirmed_true():
    assert parse_action({"target": "bridge", "verb": "stop", "confirmed": True}) == \
        (Action("bridge", "stop", None, True), None)


def test_parse_action_rejects_unknown():
    assert parse_action({"target": "fleet", "verb": "restart"})[1] == "허용되지 않은 조작입니다"


@pytest.mark.parametrize("body", [
    {"target": "db", "verb": "remove"},
    {"target": "db", "verb": "stop", "net": "local"},
    {"target": "bridge", "verb": "stop", "net": "real"},
    {"target": "bridge", "verb": "start", "net": "lan"},
    {"target": "db", "verb": "stop", "volume": True},
    {"target": "db"},
    [],
    "db stop",
])
def test_parse_action_rejects_shapes(body):
    assert parse_action(body) == (None, "허용되지 않은 조작입니다")


def test_parse_action_bridge_start_needs_net():
    assert parse_action({"target": "bridge", "verb": "start"})[1] == "망(local · real)을 고르세요"


def test_parse_action_confirmed_must_be_bool():
    assert parse_action({"target": "db", "verb": "stop", "confirmed": "yes"})[1] == "허용되지 않은 조작입니다"


# ---- 막는 조건: DB (설계 4-1 · 4-2) ----

def test_db_stop_ok_when_bridge_off():
    assert blockers(Action("db", "stop"), st(), ENV, True) == ([], None)


def test_db_stop_blocked_by_bridge():
    assert blockers(Action("db", "stop"), st(bridge_health=Health.RUNNING), ENV, True)[0] == \
        ["브리지가 DB를 쓰고 있습니다. 브리지를 먼저 끄세요"]


def test_db_stop_blocked_by_external_bridge():
    s = st(bridge_health=Health.EXTERNAL, external=("iponic-real",))
    assert blockers(Action("db", "stop"), s, ENV, True)[0] == ["브리지가 DB를 쓰고 있습니다. 브리지를 먼저 끄세요"]


def test_db_stop_blocked_when_bridge_unknown():
    assert blockers(Action("db", "stop"), st(bridge_health=Health.UNKNOWN), ENV, True)[0] == \
        ["브리지 상태를 확인하지 못해 DB를 끄지 않습니다"]


def test_db_stop_when_not_running():
    assert blockers(Action("db", "stop"), st(db_health=Health.STOPPED, db_ready=None), ENV, True)[0] == \
        ["DB가 켜져 있지 않습니다"]


def test_db_start_ok():
    s = st(db_health=Health.STOPPED, db_ready=None)
    assert blockers(Action("db", "start"), s, ENV, True) == ([], None)


def test_db_start_needs_secret():
    s = st(db_health=Health.STOPPED, db_ready=None)
    assert blockers(Action("db", "start"), s, ENV, False)[0] == \
        ["DB 비밀번호 파일이 없습니다. bash tools/db/setup_db_secrets.sh를 먼저 돌리세요"]


def test_db_start_blocked_by_other_volume_user():
    s = st(db_health=Health.STOPPED, db_ready=None, db_others=("old-pg",))
    assert blockers(Action("db", "start"), s, ENV, True)[0] == \
        ["볼륨 ifp_orderdb_data를 다른 컨테이너(old-pg)가 쓰고 있습니다"]


def test_db_start_when_running():
    assert blockers(Action("db", "start"), st(), ENV, True)[0] == ["DB가 이미 켜져 있습니다"]


def test_db_start_when_unknown():
    assert blockers(Action("db", "start"), st(db_health=Health.UNKNOWN, db_ready=None), ENV, True)[0] == \
        ["DB 상태를 확인하지 못했습니다"]


# ---- 막는 조건: 브리지 켜기 ----

def test_bridge_start_local_ok():
    assert blockers(Action("bridge", "start", "local"), st(), ENV, True) == ([], None)


def test_bridge_start_blocked_by_external():
    s = st(bridge_health=Health.EXTERNAL, external=("iponic-real",))
    assert blockers(Action("bridge", "start", "local"), s, ENV, True)[0] == \
        ["호스트에서 띄운 브리지가 돌고 있습니다(iponic-real). 그 세션을 먼저 끄세요"]


def test_bridge_start_when_running():
    s = st(bridge_health=Health.RUNNING, net="local")
    assert blockers(Action("bridge", "start", "local"), s, ENV, True)[0] == ["브리지가 이미 켜져 있습니다"]


def test_bridge_start_when_unknown():
    s = st(bridge_health=Health.UNKNOWN)
    assert blockers(Action("bridge", "start", "local"), s, ENV, True)[0] == ["브리지 상태를 확인하지 못했습니다"]


def test_bridge_start_port_busy():
    assert blockers(Action("bridge", "start", "local"), st(port_busy=True), ENV, True)[0] == \
        ["웹 포트 8000을 다른 프로그램이 쓰고 있습니다"]


def test_bridge_start_port_unknown():
    assert blockers(Action("bridge", "start", "local"), st(port_busy=None), ENV, True)[0] == \
        ["웹 포트 8000을 확인하지 못했습니다"]


def test_bridge_start_needs_db():
    assert blockers(Action("bridge", "start", "local"), st(db_ready=False), ENV, True)[0] == \
        ["DB가 응답하지 않습니다. DB를 먼저 켜세요"]


def test_bridge_start_needs_dsn():
    assert blockers(Action("bridge", "start", "local"), st(), {"IPONIC_MY_DOMAIN": "45"}, True)[0] == \
        ["운영 화면을 띄운 셸에 IPONIC_DB_DSN이 없습니다"]


def test_bridge_local_needs_domain():
    env = {"IPONIC_DB_DSN": "service=ifp_test"}
    assert blockers(Action("bridge", "start", "local"), st(), env, True)[0] == \
        ["운영 화면을 띄운 셸에 IPONIC_MY_DOMAIN이 없습니다"]


def test_bridge_start_reports_all_reasons():
    reasons, question = blockers(Action("bridge", "start", "local"), st(port_busy=True, db_ready=False), {}, True)
    assert question is None
    assert reasons == ["웹 포트 8000을 다른 프로그램이 쓰고 있습니다",
                       "DB가 응답하지 않습니다. DB를 먼저 켜세요",
                       "운영 화면을 띄운 셸에 IPONIC_DB_DSN이 없습니다",
                       "운영 화면을 띄운 셸에 IPONIC_MY_DOMAIN이 없습니다"]


def test_bridge_real_does_not_need_domain():
    env = {"IPONIC_DB_DSN": "service=ifp_test"}
    assert blockers(Action("bridge", "start", "real", True, DS), st(), env, True) == ([], None)


def test_bridge_real_asks_once():
    expected = REAL_WARNING.format(domain="6", server=DS)
    assert blockers(Action("bridge", "start", "real", server=DS), st(), ENV, True) == ([], expected)
    assert blockers(Action("bridge", "start", "real", True, DS), st(), ENV, True) == ([], None)


def test_real_warning_text():
    text = REAL_WARNING.format(domain="43", server="10.0.0.5:11811")
    assert text.startswith("실물 망(도메인 43, 서버 10.0.0.5:11811)에 붙습니다.\n")
    assert "주문 보고가 이 PC의 DB로 갈 수 있습니다" in text


def test_bridge_real_warning_uses_env_domain():
    env = {**ENV, "FLEET_DOMAIN_ID": "43"}
    assert blockers(Action("bridge", "start", "real", server=DS), st(), env, True)[1] == \
        REAL_WARNING.format(domain="43", server=DS)


def test_bridge_real_no_question_when_blocked():
    reasons, question = blockers(Action("bridge", "start", "real", server=DS), st(port_busy=True), ENV, True)
    assert reasons and question is None


# ---- 막는 조건: 브리지 끄기 ----

def test_bridge_stop_blocked_when_running():
    s = st(bridge_health=Health.RUNNING, net="local", work_state={"run_mode": "RUN"})
    assert blockers(Action("bridge", "stop"), s, ENV, True)[0] == \
        ["서비스가 실행 중입니다(RUN). 관리자 화면에서 [서비스 정지]를 먼저 누르세요"]


def test_bridge_stop_paused_ok():
    s = st(bridge_health=Health.RUNNING, net="local", work_state={"run_mode": "PAUSE"})
    assert blockers(Action("bridge", "stop"), s, ENV, True) == ([], None)


def test_bridge_stop_no_answer_asks():
    s = st(bridge_health=Health.RUNNING, net="local", work_state=None)
    assert blockers(Action("bridge", "stop"), s, ENV, True) == ([], "브리지가 응답하지 않습니다. 그래도 끌까요?")
    assert blockers(Action("bridge", "stop", None, True), s, ENV, True) == ([], None)


def test_bridge_stop_external_refused():
    s = st(bridge_health=Health.EXTERNAL, external=("iponic-real",))
    assert blockers(Action("bridge", "stop"), s, ENV, True)[0] == ["호스트에서 띄운 브리지는 운영 화면에서 끄지 않습니다"]


def test_bridge_stop_when_off():
    assert blockers(Action("bridge", "stop"), st(), ENV, True)[0] == ["브리지 컨테이너가 켜져 있지 않습니다"]


def test_bridge_stop_when_unknown():
    s = st(bridge_health=Health.UNKNOWN)
    assert blockers(Action("bridge", "stop"), s, ENV, True)[0] == ["브리지 상태를 확인하지 못했습니다"]


# ---- 이력 · 응답 ----

def test_history_record_has_no_env():
    rec = history_record(Action("bridge", "start", "local"), True, "ok", "ane", 0.0)
    assert set(rec) == {"at", "user", "target", "verb", "net", "server", "devices", "ok", "detail"}
    assert rec["target"] == "bridge" and rec["net"] == "local" and rec["ok"] is True


def test_state_json_roundtrips():
    s = st(last_choice=Choice(pode1_mock=False, server=DS), work_state={"run_mode": "PAUSE"})
    rec = state_json(s)
    json.loads(json.dumps(rec))
    assert rec["bridge"]["health"] == "꺼짐"
    assert rec["db"]["health"] == "켜짐"
    assert rec["fleet"]["last_choice"]["pode1_mock"] is False
    assert rec["ds"] == {"addr": DS, "ok": True, "locked": False}


def test_state_json_central_and_lock():
    rec = state_json(st(ds_locked=False))
    assert rec["central"]["health"] == "꺼짐"
    assert rec["ds"]["locked"] is False
    json.loads(json.dumps(rec))


# ---- 새 조작 해석: 주행 관제 · central ----

def fleet_body(**kw):
    body = {"target": "fleet", "verb": "start", "net": "real", "server": "10.0.0.5:11811",
            "devices": dict(MOCKS)}
    body.update(kw)
    return body


def test_parse_fleet_start():
    body = fleet_body()
    body["devices"]["pode1"] = "real"
    a, err = parse_action(body)
    assert err is None
    assert a == Action("fleet", "start", "real", False, "10.0.0.5:11811",
                       (("pode1", "real"), ("pode2", "mock"), ("pode3", "mock"),
                        ("phody", "mock"), ("phony", "mock")))


def test_parse_fleet_start_missing_device():
    devices = {k: v for k, v in MOCKS.items() if k != "phony"}
    assert parse_action(fleet_body(devices=devices)) == (None, "허용되지 않은 조작입니다")


def test_parse_fleet_start_bad_device_value():
    devices = {**MOCKS, "phody": "maybe"}
    assert parse_action(fleet_body(devices=devices)) == (None, "허용되지 않은 조작입니다")


def test_parse_fleet_start_needs_devices():
    body = fleet_body()
    del body["devices"]
    assert parse_action(body) == (None, "허용되지 않은 조작입니다")


@pytest.mark.parametrize("target", ["bridge", "central", "fleet"])
def test_parse_real_needs_server(target):
    body = {"target": target, "verb": "start", "net": "real"}
    if target == "fleet":
        body["devices"] = dict(MOCKS)
    assert parse_action(body) == (None, "디스커버리 서버 주소를 넣으세요(IP:포트)")


def test_parse_real_bad_server_shape():
    assert parse_action({"target": "central", "verb": "start", "net": "real", "server": "abc"})[1] == \
        "디스커버리 서버 주소는 IP:포트 모양이어야 합니다"


def test_parse_local_rejects_server():
    body = {"target": "central", "verb": "start", "net": "local", "server": DS}
    assert parse_action(body) == (None, "허용되지 않은 조작입니다")


def test_parse_central_rejects_devices():
    body = {"target": "central", "verb": "start", "net": "real", "server": DS, "devices": dict(MOCKS)}
    assert parse_action(body) == (None, "허용되지 않은 조작입니다")


def test_parse_stop_rejects_extra_fields():
    assert parse_action({"target": "fleet", "verb": "stop", "server": DS})[1] == "허용되지 않은 조작입니다"
    assert parse_action({"target": "central", "verb": "stop", "devices": dict(MOCKS)})[1] == \
        "허용되지 않은 조작입니다"


def test_parse_central_start_and_stop():
    assert parse_action({"target": "central", "verb": "start", "net": "local"}) == \
        (Action("central", "start", "local"), None)
    assert parse_action({"target": "fleet", "verb": "stop", "confirmed": True}) == \
        (Action("fleet", "stop", None, True), None)


def test_choice_of():
    a, _ = parse_action(fleet_body(devices={**MOCKS, "phony": "real"}))
    c = choice_of(a)
    assert c == Choice(phony_mock=False, server="10.0.0.5:11811")
    assert choice_of(Action("fleet", "start", "local", devices=tuple(MOCKS.items()))) == Choice()


# ---- 막는 조건: 주행 관제 켜기 ----

def fstart(net="local", real=(), server=None):
    devices = tuple((k, "real" if k in real else "mock") for k in MOCKS)
    return Action("fleet", "start", net, False, server, devices)


def test_fleet_start_ok_local():
    assert blockers(fstart(), st(), ENV, True) == ([], None)


def test_fleet_start_local_real_device_blocked():
    assert blockers(fstart(real=("pode1",)), st(), ENV, True) == \
        (["개인 망(local)에서는 실물 장치를 쓸 수 없습니다(Pode1)"], None)


def test_fleet_start_blocked_by_external():
    s = st(fleet_external=("iponic-fleet",), central=Health.RUNNING)
    assert blockers(fstart(), s, ENV, True)[0] == \
        ["호스트에서 띄운 주행 관제가 돌고 있습니다(iponic-fleet). 그 세션을 먼저 끄세요"]


def test_fleet_start_blocked_by_external_status():
    assert blockers(fstart(), st(fleet_status="외부 실행"), ENV, True)[0] == \
        ["호스트에서 띄운 주행 관제가 돌고 있습니다(외부 실행). 그 세션을 먼저 끄세요"]


@pytest.mark.parametrize("status", ["켜짐", "켜는 중", "끄는 중", "이상"])
def test_fleet_start_blocked_when_running(status):
    assert blockers(fstart(), st(fleet_status=status), ENV, True)[0] == ["주행 관제가 이미 켜져 있습니다"]


def test_fleet_start_blocked_when_unknown():
    assert blockers(fstart(), st(fleet_status="확인 불가"), ENV, True)[0] == \
        ["주행 관제 상태를 확인하지 못했습니다"]


def test_fleet_start_blocked_by_other_server():
    s = st(bridge_health=Health.RUNNING, net="real", bridge_server=DS)
    assert blockers(fstart("real", server=DS2), s, ENV, True)[0] == \
        [f"이미 켜진 브리지(실물 망 {DS})와 망 · 주소가 다릅니다. 같은 망 · 주소로 켜세요"]


def test_fleet_start_blocked_by_other_net():
    s = st(bridge_health=Health.RUNNING, net="local")
    assert blockers(fstart("real", server=DS2), s, ENV, True)[0] == \
        ["이미 켜진 브리지(개인 망)와 망 · 주소가 다릅니다. 같은 망 · 주소로 켜세요"]


def test_fleet_start_same_server_ok():
    s = st(bridge_health=Health.RUNNING, net="real", bridge_server=DS)
    assert blockers(fstart("real", server=DS), s, ENV, True) == ([], None)


def test_fleet_start_estop_port_busy():
    assert blockers(fstart(), st(estop_busy=True), ENV, True)[0] == \
        ["비상정지 포트 8100을 다른 프로그램이 쓰고 있습니다"]


def test_fleet_start_estop_port_unknown():
    assert blockers(fstart(), st(estop_busy=None), ENV, True)[0] == \
        ["비상정지 포트 8100을 확인하지 못했습니다"]


def test_fleet_start_needs_domain_when_local():
    assert blockers(fstart(), st(), {}, True)[0] == ["운영 화면을 띄운 셸에 IPONIC_MY_DOMAIN이 없습니다"]


def test_fleet_start_real_devices_asks():
    a = fstart("real", real=("pode1", "phony"), server=DS)
    assert blockers(a, st(), ENV, True) == \
        ([], "실물 장치를 움직입니다: Pode1, 출고 팔(Phony). 계속할까요?")
    confirmed = Action(a.target, a.verb, a.net, True, a.server, a.devices)
    assert blockers(confirmed, st(), ENV, True) == ([], None)


def test_fleet_start_real_device_names():
    a = fstart("real", real=("phody", "pode3"), server=DS)
    assert blockers(a, st(), ENV, True)[1] == "실물 장치를 움직입니다: Pode3, 작업셀 팔(Phody). 계속할까요?"


def test_fleet_start_all_mock_no_question():
    assert blockers(fstart("real", server=DS), st(), ENV, True) == ([], None)


def test_fleet_start_no_question_when_blocked():
    reasons, q = blockers(fstart("real", real=("pode1",), server=DS), st(estop_busy=True), ENV, True)
    assert reasons and q is None


# ---- 막는 조건: central 켜기 ----

def cstart(net="local", server=None):
    return Action("central", "start", net, False, server)


def test_central_start_ok():
    assert blockers(cstart(), st(), ENV, True) == ([], None)


def test_central_start_blocked_by_external():
    s = st(central=Health.EXTERNAL, central_external=("iponic-local",))
    assert blockers(cstart(), s, ENV, True)[0] == \
        ["호스트에서 띄운 주문 처리(central)가 돌고 있습니다(iponic-local). 그 세션을 먼저 끄세요"]


def test_central_start_blocked_when_running():
    assert blockers(cstart(), st(central=Health.RUNNING, central_net="local"), ENV, True)[0] == \
        ["주문 처리(central)가 이미 켜져 있습니다"]


def test_central_start_blocked_when_unknown():
    assert blockers(cstart(), st(central=Health.UNKNOWN), ENV, True)[0] == \
        ["주문 처리(central) 상태를 확인하지 못했습니다"]


def test_central_start_needs_domain_when_local():
    assert blockers(cstart(), st(), {}, True)[0] == ["운영 화면을 띄운 셸에 IPONIC_MY_DOMAIN이 없습니다"]


def test_central_start_blocked_by_fleet_net():
    s = st(fleet_status="켜짐", fleet_net="real", fleet_server=DS)
    assert blockers(cstart(), s, ENV, True)[0] == \
        [f"이미 켜진 주행 관제(실물 망 {DS})와 망 · 주소가 다릅니다. 같은 망 · 주소로 켜세요"]


def test_bridge_start_blocked_by_other_server():
    s = st(fleet_status="켜는 중", fleet_net="real", fleet_server=DS)
    a = Action("bridge", "start", "real", True, DS2)
    assert blockers(a, s, ENV, True)[0] == \
        [f"이미 켜진 주행 관제(실물 망 {DS})와 망 · 주소가 다릅니다. 같은 망 · 주소로 켜세요"]


def test_same_net_reasons_one_per_container():
    s = st(bridge_health=Health.RUNNING, net="local", central=Health.RUNNING, central_net="local",
           fleet_status="켜짐", fleet_net="local")
    r = same_net_reasons("bridge", "real", DS, s)
    assert r == ["이미 켜진 주문 처리(central)(개인 망)와 망 · 주소가 다릅니다. 같은 망 · 주소로 켜세요",
                 "이미 켜진 주행 관제(개인 망)와 망 · 주소가 다릅니다. 같은 망 · 주소로 켜세요"]


def test_same_net_ignores_stopped_and_unknown_net():
    s = st(bridge_health=Health.EXTERNAL, central=Health.RUNNING, central_net=None,
           fleet_status="꺼짐", fleet_net="real")
    assert same_net_reasons("fleet", "local", None, s) == []


# ---- 막는 조건: 주행 관제 · central 끄기 ----

def test_fleet_stop_blocked_when_run():
    s = st(bridge_health=Health.RUNNING, work_state={"run_mode": "RUN"}, fleet_status="켜짐")
    assert blockers(Action("fleet", "stop"), s, ENV, True)[0] == \
        ["서비스가 실행 중입니다(RUN). 관리자 화면에서 [서비스 정지]를 먼저 누르세요"]


def test_central_stop_paused_ok():
    s = st(central=Health.RUNNING, central_net="local", work_state={"run_mode": "PAUSE"})
    assert blockers(Action("central", "stop"), s, ENV, True) == ([], None)


def test_central_stop_blocked_when_run():
    s = st(central=Health.RUNNING, work_state={"run_mode": "RUN"})
    assert blockers(Action("central", "stop"), s, ENV, True)[0] == \
        ["서비스가 실행 중입니다(RUN). 관리자 화면에서 [서비스 정지]를 먼저 누르세요"]


def test_fleet_stop_no_answer_asks():
    s = st(fleet_status="켜짐", work_state=None)
    assert blockers(Action("fleet", "stop"), s, ENV, True) == ([], FLEET_STOP_NO_ANSWER)
    assert blockers(Action("fleet", "stop", None, True), s, ENV, True) == ([], None)


def test_central_stop_no_answer_asks():
    s = st(central=Health.RUNNING)
    assert blockers(Action("central", "stop"), s, ENV, True) == ([], FLEET_STOP_NO_ANSWER)


def test_fleet_stop_external_refused():
    s = st(fleet_status="외부 실행", fleet_external=("iponic-fleet",))
    assert blockers(Action("fleet", "stop"), s, ENV, True)[0] == \
        ["호스트에서 띄운 주행 관제는 운영 화면에서 끄지 않습니다"]


def test_fleet_stop_container_with_external_allowed():
    s = st(fleet_status="켜짐", fleet_external=("iponic-fleet",), work_state={"run_mode": "PAUSE"})
    assert blockers(Action("fleet", "stop"), s, ENV, True) == ([], None)
    s = st(fleet_status="켜짐", fleet_external=("tmux",))
    assert blockers(Action("fleet", "stop"), s, ENV, True) == ([], FLEET_STOP_NO_ANSWER)


@pytest.mark.parametrize("target", ["bridge", "fleet", "central"])
@pytest.mark.parametrize("value", ["6", "abc", "102", "-1", "0006"])
def test_local_start_bad_domain(target, value):
    a = {"bridge": Action("bridge", "start", "local"), "fleet": fstart(), "central": cstart()}[target]
    r = blockers(a, st(), {**ENV, "IPONIC_MY_DOMAIN": value}, True)[0]
    assert "운영 화면을 띄운 셸의 IPONIC_MY_DOMAIN은 0 ~ 101의 정수이고 6이 아니어야 합니다" in r


@pytest.mark.parametrize("value", ["047", "0", "000", "101"])
def test_local_start_domain_ok(value):
    env = {**ENV, "IPONIC_MY_DOMAIN": value}
    assert blockers(fstart(), st(), env, True) == ([], None)
    assert blockers(cstart(), st(), env, True) == ([], None)


def test_central_stop_external_refused():
    s = st(central=Health.EXTERNAL)
    assert blockers(Action("central", "stop"), s, ENV, True)[0] == \
        ["호스트에서 띄운 주문 처리(central)는 운영 화면에서 끄지 않습니다"]


def test_fleet_stop_when_off():
    assert blockers(Action("fleet", "stop"), st(), ENV, True)[0] == ["주행 관제 컨테이너가 켜져 있지 않습니다"]


def test_central_stop_when_off_and_unknown():
    assert blockers(Action("central", "stop"), st(), ENV, True)[0] == \
        ["주문 처리(central) 컨테이너가 켜져 있지 않습니다"]
    assert blockers(Action("central", "stop"), st(central=Health.UNKNOWN), ENV, True)[0] == \
        ["주문 처리(central) 상태를 확인하지 못했습니다"]


def test_fleet_stop_when_unknown():
    assert blockers(Action("fleet", "stop"), st(fleet_status="확인 불가"), ENV, True)[0] == \
        ["주행 관제 상태를 확인하지 못했습니다"]


# ---- 알림 · 이력 ----

def test_start_notes_central_not_running():
    assert start_notes(fstart(), st(central=Health.STOPPED)) == [CENTRAL_NOT_RUNNING]
    assert start_notes(fstart(), st(central=Health.RUNNING)) == []
    assert start_notes(cstart(), st()) == []


def test_history_record_server_and_devices():
    a = fstart("real", real=("phony",), server=DS)
    rec = history_record(a, True, "ok", "ane", 0.0)
    assert rec["server"] == DS and rec["devices"]["phony"] == "real" and len(rec["devices"]) == 5
    assert history_record(Action("db", "stop"), True, "ok", "ane", 0.0)["devices"] is None
    json.dumps(rec)


def test_fleet_start_blocked_when_fault():
    assert blockers(fstart(), st(fleet_status="이상"), ENV, True)[0] == ["주행 관제가 이미 켜져 있습니다"]


def test_fleet_stop_allowed_when_fault():
    s = st(fleet_status="이상", work_state={"run_mode": "PAUSE"})
    assert blockers(Action("fleet", "stop"), s, ENV, True) == ([], None)


@pytest.mark.parametrize("status", ["이상", "끄는 중"])
def test_same_net_counts_fault_and_stopping_fleet(status):
    s = st(fleet_status=status, fleet_net="local")
    assert len(same_net_reasons("bridge", "real", DS, s)) == 1


# ---- 실물 Pode의 도킹이 이미 망에 보임(로봇이 PC 도킹 모드가 아님) ----

def _goals(*names):
    return {f"{n}/_action/send_goal" for n in names}


def test_dock_taken_real_pode_with_dock_seen():
    r = dock_taken(_goals("/pode1/dock", "/pode1/move_to"), Choice(pode1_mock=False))
    assert len(r) == 1
    assert "Pode1" in r[0] and "PC 도킹 모드" in r[0] and "DOCK_STUB=1" in r[0]


def test_dock_taken_ignores_dock_fsm_and_mock_pode():
    # PC 도킹 모드 로봇은 도킹 서버가 /podeN/dock_fsm으로 비켜 있음
    assert dock_taken(_goals("/pode1/dock_fsm", "/pode1/move_to"), Choice(pode1_mock=False)) == []
    # 목업 Pode의 겹침은 network_verdict가 따로 막음
    assert dock_taken(_goals("/pode2/dock"), Choice(pode1_mock=False)) == []
    assert dock_taken(set(), Choice(pode1_mock=False, pode2_mock=False, pode3_mock=False)) == []


def test_dock_taken_lists_each_real_pode_in_order():
    c = Choice(pode1_mock=False, pode2_mock=False, pode3_mock=False)
    r = dock_taken(_goals("/pode3/dock", "/pode1/dock"), c)
    assert [x.split("의 ")[0] for x in r] == ["Pode1", "Pode3"]
