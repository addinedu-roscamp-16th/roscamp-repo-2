"""운영 화면 판단(ops_core) 시험. ROS 없이 돈다.

설계: docs/superpowers/specs/2026-12-22-lan-container-operations-design.md 2장 · 4장
계획: docs/superpowers/plans/2026-12-22-ops-screen.md Task 4
"""
import json
from dataclasses import replace
from datetime import datetime

import pytest
from fleet_launcher_core import Choice
from ops_core import (
    CENTRAL_NOT_RUNNING,
    CONSENT_PHRASE,
    DEFAULT_SPOTS,
    ESTOP_EXTERNAL,
    ESTOP_FAULT,
    ESTOP_GONE,
    ESTOP_NOT_ON,
    ESTOP_NOT_READY,
    ESTOP_PORT_BAD,
    ESTOP_SEEN,
    ESTOP_START_S,
    ESTOP_URL_EMPTY,
    ESTOP_URL_LOCAL,
    FLEET_STILL_ON,
    FLEET_STOP_NO_ANSWER,
    REAL_WARNING,
    SPOT_YAW,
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
    blockers,
    bridge_notes,
    choice_of,
    dock_taken,
    estop_port,
    estop_readiness,
    estop_url_for,
    history_record,
    parse_action,
    pode_history_record,
    pode_ready,
    request_refusal,
    route_src,
    same_net_reasons,
    session_name,
    shell_has_estop_url,
    stand_text,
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
       fleet_net=None, fleet_server=None, bridge_server=None, ds_locked=False, estop_busy=False,
       estop=None, estop_external=(), estop_url=None, arm_ship=None, age_s=None, rl=None):
    """기본: DB 켜짐 · 준비됨, 브리지 · central · 주행 관제 꺼짐, 포트 비었음 · 외부 없음, 서버 응답."""
    return OpsState(
        db=DbState(db_health, db_ready, tuple(db_others)),
        bridge=BridgeState(bridge_health, net, tuple(external), port_busy, work_state, bridge_server,
                           estop, tuple(estop_external), estop_url, arm_ship, age_s),
        fleet=FleetState(fleet_status, tuple(fleet_external), last_choice, fleet_net, fleet_server, rl=rl),
        ds_addr=DS, ds_ok=ds_ok, read_at=0.0,
        central=CentralState(central, central_net, central_server, tuple(central_external)),
        ds_locked=ds_locked, estop_port_busy=estop_busy)


ESTOP_WS = {"estop": {"active": False}}   # 브리지가 비상정지 값을 받음 = 준비됨


def up(net="local", server=None, **kw):
    """주행 관제를 켤 수 있는 상태의 st() 인자: 같은 망의 브리지 켜짐 + 비상정지 준비됨."""
    return {"bridge_health": Health.RUNNING, "net": net, "bridge_server": server,
            "work_state": ESTOP_WS, **kw}


UP = up()
UP_REAL = up("real", DS)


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


def test_bridge_stop_paused_asks():
    s = st(bridge_health=Health.RUNNING, net="local", work_state={"run_mode": "PAUSE"})
    assert blockers(Action("bridge", "stop"), s, ENV, True) == ([], "브리지를 끕니다. 비상정지도 함께 꺼집니다")
    assert blockers(Action("bridge", "stop", None, True), s, ENV, True) == ([], None)


def test_bridge_stop_no_answer_asks():
    s = st(bridge_health=Health.RUNNING, net="local", work_state=None)
    assert blockers(Action("bridge", "stop"), s, ENV, True) == ([], "브리지가 응답하지 않습니다. 비상정지도 함께 꺼집니다. 그래도 끌까요?")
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
    assert set(rec) == {"at", "user", "target", "verb", "net", "server", "devices", "rl", "ok", "detail"}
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
    assert blockers(fstart(), st(**UP), ENV, True) == ([], None)


def test_fleet_start_local_real_device_blocked():
    assert blockers(fstart(real=("pode1",)), st(**UP), ENV, True) == \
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
    s = st(bridge_health=Health.RUNNING, net="real", bridge_server=DS, work_state=ESTOP_WS)
    assert blockers(fstart("real", server=DS2), s, ENV, True)[0] == \
        [f"이미 켜진 브리지(실물 망 {DS})와 망 · 주소가 다릅니다. 같은 망 · 주소로 켜세요"]


def test_fleet_start_blocked_by_other_net():
    s = st(bridge_health=Health.RUNNING, net="local", work_state=ESTOP_WS)
    assert blockers(fstart("real", server=DS2), s, ENV, True)[0] == \
        ["이미 켜진 브리지(개인 망)와 망 · 주소가 다릅니다. 같은 망 · 주소로 켜세요"]


def test_fleet_start_same_server_ok():
    s = st(bridge_health=Health.RUNNING, net="real", bridge_server=DS, work_state=ESTOP_WS)
    assert blockers(fstart("real", server=DS), s, ENV, True) == ([], None)


def test_fleet_start_needs_bridge_estop():
    assert blockers(fstart(), st(), ENV, True) == ([ESTOP_NOT_ON], None)
    starting = st(bridge_health=Health.RUNNING, net="local", work_state={"estop": {"active": None}}, age_s=10)
    assert blockers(fstart(), starting, ENV, True) == ([ESTOP_NOT_READY], None)
    silent = st(bridge_health=Health.RUNNING, net="local", work_state=None)
    assert blockers(fstart(), silent, ENV, True) == ([ESTOP_NOT_READY], None)
    off = st(bridge_health=Health.RUNNING, net="local", work_state={"estop": {"active": None}}, estop=False)
    assert blockers(fstart(), off, ENV, True) == ([ESTOP_NOT_ON], None)
    assert blockers(fstart(), st(**UP), ENV, True) == ([], None)


def test_fleet_start_refused_when_estop_process_gone_but_value_kept():
    s = st(**up(estop=False))
    assert blockers(fstart(), s, ENV, True) == ([ESTOP_NOT_ON], None)


def test_fleet_start_during_db_check_is_not_ready():
    s = st(bridge_health=Health.RUNNING, net="local", work_state=None, estop=False)
    assert blockers(fstart(), s, ENV, True) == ([ESTOP_NOT_READY], None)
    assert bridge_notes(s) == []


def test_fleet_start_bridge_unknown_is_not_ready():
    s = st(bridge_health=Health.UNKNOWN)
    assert blockers(fstart(), s, ENV, True) == ([ESTOP_NOT_READY], None)


def test_fleet_start_needs_domain_when_local():
    assert blockers(fstart(), st(**UP), {}, True)[0] == ["운영 화면을 띄운 셸에 IPONIC_MY_DOMAIN이 없습니다"]


def test_fleet_start_real_devices_asks():
    a = fstart("real", real=("pode1", "phony"), server=DS)
    assert blockers(a, st(**UP_REAL), ENV, True) == \
        ([], "실물 장치를 움직입니다: Pode1, 출고 팔(Phony). 계속할까요?")
    confirmed = Action(a.target, a.verb, a.net, True, a.server, a.devices)
    assert blockers(confirmed, st(**UP_REAL), ENV, True) == ([], None)


def test_fleet_start_real_device_names():
    a = fstart("real", real=("phody", "pode3"), server=DS)
    assert blockers(a, st(**UP_REAL), ENV, True)[1] == "실물 장치를 움직입니다: Pode3, 작업셀 팔(Phody). 계속할까요?"


def test_fleet_start_all_mock_no_question():
    assert blockers(fstart("real", server=DS), st(**UP_REAL), ENV, True) == ([], None)


def test_fleet_start_no_question_when_blocked():
    reasons, q = blockers(fstart("real", real=("pode1",), server=DS), st(), ENV, True)
    assert reasons == [ESTOP_NOT_ON] and q is None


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
    assert blockers(fstart(), st(**UP), env, True) == ([], None)
    assert blockers(cstart(), st(**UP), env, True) == ([], None)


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


# ---- Pode 연결 준비 (설계 2026-12-24 4-3 · 5-1 · 5-2 · 5-5) ----

def pin(host="pinky@192.168.2.11", home="", spot="P-2", bag=True, camera=True):
    return PodeInput(host, home, spot, bag, camera)


def pode_body(verb="start", pode=None, **kw):
    entry = {"host": "pinky@192.168.2.11", "home": "/home/pinky/ifp_it1218", "spot": "P-2",
             "bag": True, "camera": True}
    entry.update(pode or {})
    body = {"target": "pode", "verb": verb, "server": "192.168.2.252:11811",
            "pc_ip": "192.168.2.20", "memo": "it", "podes": {"pode1": entry}}
    body.update(kw)
    return body


def pact(verb="start", podes=None, confirmed=False, robot=None, server=DS):
    if verb in ("start", "check"):
        podes = podes or (("pode1", pin()),)
        return Action("pode", verb, confirmed=confirmed, server=server, podes=tuple(podes),
                      pc_ip="192.168.2.20")
    return Action("pode", verb, confirmed=confirmed, robot=robot)


READY = {"STEP": "status", "RESULT": "ok"}
WAIT = {"STEP": "ready", "RESULT": "run"}
ESTOP_FAIL = {"STEP": "status", "RESULT": "fail",
              "MSG": "비상정지를 따르지 않게 설정되어 있습니다"}


def pst(robots=(), phase="connecting", session="s20261224-153012", **kw):
    base = st(**kw)
    pode = PodeState(session, phase, True, None, tuple(robots))
    return OpsState(**{**base.__dict__, "pode": pode})


def test_spots():
    assert SPOTS == {"P-1": (0.12, 0.10), "P-2": (0.38, 0.10), "P-3": (0.64, 0.10)}
    assert SPOT_YAW == 1.5708
    assert DEFAULT_SPOTS == {"pode1": "P-2", "pode2": "P-1", "pode3": "P-3"}


def test_ops_state_pode_default_empty():
    assert st().pode == PodeState(None, None, False, None, ())


def test_parse_pode_start_ok():
    a, err = parse_action(pode_body())
    assert err is None
    assert a == Action("pode", "start", server="192.168.2.252:11811", pc_ip="192.168.2.20", memo="it",
                       podes=(("pode1", pin(home="/home/pinky/ifp_it1218")),))


def test_parse_pode_check_orders_podes_and_empty_memo():
    body = pode_body("check", memo="")
    body["podes"]["pode3"] = {**body["podes"]["pode1"], "spot": "P-3"}
    body["podes"] = {k: body["podes"][k] for k in ("pode3", "pode1")}
    a, err = parse_action(body)
    assert err is None and a.verb == "check" and a.memo is None
    assert [p for p, _ in a.podes] == ["pode1", "pode3"]


@pytest.mark.parametrize("home", ["~/x", "/a b", "/a;b", "rel/x", "/a$(x)", "/a\n", "/", 3, None])
def test_parse_pode_rejects_bad_home(home):
    a, why = parse_action(pode_body(pode={"home": home}))
    assert a is None and why


def test_parse_pode_empty_home_ok():
    assert parse_action(pode_body(pode={"home": ""}))[1] is None


@pytest.mark.parametrize("host", ["pinky@host", "pinky@1.2.3.4;x", "-o@1.2.3.4", "1.2.3.4",
                                  "pinky@1.2.3.4\n", "", None])
def test_parse_pode_rejects_bad_host(host):
    a, why = parse_action(pode_body(pode={"host": host}))
    assert a is None and why


@pytest.mark.parametrize("body", [
    pode_body(pode={"spot": "P-4"}),
    pode_body(pode={"spot": ["P-1"]}),
    pode_body(pode={"yaw": 0}),
    pode_body(pode={"bag": "yes"}),
    pode_body(pode={"camera": 1}),
    pode_body(podes={}),
    pode_body(podes=[]),
    pode_body(podes={"pode4": {}}),
    pode_body(podes={"pode1": "pinky@1.2.3.4"}),
    pode_body(net="real"),
    pode_body(devices=dict(MOCKS)),
    pode_body(robot="pode1"),
    pode_body(memo="a b"),
    pode_body(memo="x" * 21),
    pode_body(memo=3),
    pode_body(pc_ip="1.2.3.4;x"),
    pode_body(pc_ip=""),
    pode_body(pode={"camera": False}, pc_ip=0),
    pode_body(pode={"camera": False}, pc_ip=False),
    pode_body(pode={"camera": False}, pc_ip=[]),
    pode_body(pode={"camera": False}, pc_ip=None),
    pode_body(pode={"camera": False}, pc_ip="host"),
    pode_body(confirmed="yes"),
    {"target": "pode", "verb": "remove"},
])
def test_parse_pode_rejects_unknown_spot_and_key(body):
    a, why = parse_action(body)
    assert a is None and why


def test_parse_pode_pc_ip_optional_without_camera():
    a, err = parse_action(pode_body(pode={"camera": False}, pc_ip=""))
    assert err is None and a.pc_ip is None
    body = pode_body(pode={"camera": False})
    del body["pc_ip"]
    a, err = parse_action(body)
    assert err is None and a.pc_ip is None


def test_parse_pode_requires_server_for_start_check():
    for verb in ("start", "check"):
        body = pode_body(verb)
        del body["server"]
        assert parse_action(body) == (None, "디스커버리 서버 주소를 넣으세요(IP:포트)")
    assert parse_action({"target": "pode", "verb": "restart", "robot": "pode2"}) == \
        (Action("pode", "restart", robot="pode2"), None)
    assert parse_action({"target": "pode", "verb": "stop", "confirmed": True}) == \
        (Action("pode", "stop", confirmed=True), None)
    for body in ({"target": "pode", "verb": "restart"},
                 {"target": "pode", "verb": "restart", "robot": "pode4"},
                 {"target": "pode", "verb": "restart", "robot": "pode1", "server": DS},
                 {"target": "pode", "verb": "stop", "robot": "pode1"},
                 {"target": "pode", "verb": "stop", "server": DS}):
        assert parse_action(body) == (None, "허용되지 않은 조작입니다")


def test_session_name():
    now = datetime(2026, 12, 24, 15, 30, 12).timestamp()
    assert session_name(now, "it") == "s20261224-153012_it"
    assert session_name(now, None) == "s20261224-153012"
    assert session_name(now, "") == "s20261224-153012"


@pytest.mark.parametrize("d, ready", [
    (READY, True),
    ({"STEP": "status", "RESULT": "skip"}, True),
    ({"STEP": "camera", "RESULT": "ok"}, True),
    ({"STEP": "camera", "RESULT": "skip"}, True),
    ({"STEP": "camera", "RESULT": "fail"}, True),
    ({"STEP": "watch", "RESULT": "ok"}, True),
    ({"STEP": "watch", "RESULT": "fail"}, False),
    ({"STEP": "status", "RESULT": "fail"}, False),
    ({"STEP": "status", "RESULT": "run"}, False),
    ({"STEP": "ready", "RESULT": "ok"}, False),
    ({"STEP": "stop", "RESULT": "ok"}, False),
    ({}, False),
])
def test_pode_ready(d, ready):
    assert pode_ready(d) is ready


@pytest.mark.parametrize("phase", ["checking", "connecting", "ready", "stopping", "failed", None])
def test_pode_start_blocked_when_session_exists(phase):
    for verb in ("start", "check"):
        assert blockers(pact(verb), pst(phase=phase), ENV, True) == (["지금 세션을 먼저 정지하세요"], None)


def test_pode_start_allowed_after_stopped_session():
    assert blockers(pact("check"), pst(phase="stopped"), ENV, True) == ([], None)


@pytest.mark.parametrize("kw", [{"fleet_status": "켜짐"}, {"fleet_status": "켜는 중"},
                                {"fleet_status": "외부 실행"}, {"fleet_external": ("iponic-fleet",)}])
def test_pode_start_blocked_when_fleet_on(kw):
    reasons, q = blockers(pact(), st(**kw), ENV, True)
    assert q is None
    assert reasons == ["로봇을 먼저 띄운 뒤 주행 관제를 켜야 합니다. 주행 관제를 끄고 연결하세요"]


def test_pode_start_blocked_when_fleet_unknown():
    assert blockers(pact(), st(fleet_status="확인 불가"), ENV, True)[0] == \
        ["주행 관제 상태를 확인하지 못했습니다"]


def test_pode_start_blocked_same_spot():
    podes = (("pode1", pin(spot="P-1")), ("pode2", pin(spot="P-1")))
    for verb in ("start", "check"):
        assert blockers(pact(verb, podes), st(), ENV, True)[0] == \
            ["Pode1, Pode2의 시작 자리가 같습니다(P-1). 자리를 다르게 고르세요"]


def test_pode_start_blocked_other_net():
    s = st(bridge_health=Health.RUNNING, net="local")
    assert blockers(pact(), s, ENV, True)[0] == \
        ["이미 켜진 브리지(개인 망)와 망 · 주소가 다릅니다. 같은 망 · 주소로 켜세요"]
    s = st(central=Health.RUNNING, central_net="real", central_server=DS2)
    assert blockers(pact(), s, ENV, True)[0] == \
        [f"이미 켜진 주문 처리(central)(실물 망 {DS2})와 망 · 주소가 다릅니다. 같은 망 · 주소로 켜세요"]


def test_pode_start_question_names_home():
    podes = (("pode1", pin(home="/home/pinky/ifp_it1218")), ("pode2", pin(spot="P-1")))
    assert blockers(pact(podes=podes), st(), ENV, True) == \
        ([], "실물 로봇을 띄웁니다: Pode1(시험판 /home/pinky/ifp_it1218), Pode2(정규판). 계속할까요?")
    assert blockers(pact(podes=podes, confirmed=True), st(), ENV, True) == ([], None)
    assert blockers(pact("check", podes), st(), ENV, True) == ([], None)


def test_pode_restart_rules():
    a = pact("restart", robot="pode1")
    robots = (("pode1", WAIT),)
    assert blockers(a, pst(robots), ENV, True) == ([], None)
    assert blockers(a, st(), ENV, True)[0] == ["지금 세션이 없습니다"]
    assert blockers(a, pst(robots, phase="stopped"), ENV, True)[0] == ["지금 세션이 없습니다"]
    assert blockers(pact("restart", robot="pode2"), pst(robots), ENV, True)[0] == \
        ["Pode2는 지금 세션에 없습니다"]
    assert blockers(a, pst(robots, fleet_status="켜짐"), ENV, True)[0] == \
        ["로봇을 먼저 띄운 뒤 주행 관제를 켜야 합니다. 주행 관제를 끄고 다시 시작하세요"]


def test_pode_stop_rules():
    a = pact("stop")
    paused = {"bridge_health": Health.RUNNING, "net": "real", "work_state": {"run_mode": "PAUSE"}}
    assert blockers(a, pst(**paused), ENV, True) == ([], None)
    assert blockers(a, pst(phase="stopped", **paused), ENV, True) == ([], None)
    assert blockers(a, st(**paused), ENV, True) == (["지금 세션이 없습니다"], None)
    running = {**paused, "work_state": {"run_mode": "RUN"}}
    assert blockers(a, pst(**running), ENV, True)[0] == \
        ["서비스가 실행 중입니다(RUN). 관리자 화면에서 [서비스 정지]를 먼저 누르세요"]
    assert blockers(a, pst(), ENV, True) == ([], FLEET_STOP_NO_ANSWER)
    assert blockers(pact("stop", confirmed=True), pst(), ENV, True) == ([], None)
    lost = "주행 관제가 켜져 있습니다. 로봇을 내리면 주행 관제가 로봇을 잃습니다. 그래도 내릴까요?"
    assert blockers(a, pst(fleet_status="켜짐", **paused), ENV, True) == ([], lost)
    assert blockers(a, pst(fleet_external=("iponic-fleet",), **paused), ENV, True) == ([], lost)
    assert blockers(a, pst(fleet_status="켜짐"), ENV, True) == ([], f"{FLEET_STOP_NO_ANSWER}\n{lost}")


REAL12 = ("pode1", "pode2")
ASK1 = "실물 장치를 움직입니다: Pode1. 계속할까요?"


def test_fleet_start_blocked_no_ready_pode():
    s = pst((("pode1", WAIT), ("pode2", {})), **UP_REAL)
    devices = fstart(real=REAL12).devices
    for consent in (None, CONSENT_PHRASE):
        a = Action("fleet", "start", "real", consent is not None, DS, devices, consent=consent)
        assert blockers(a, s, ENV, True) == \
            (["준비된 Pode가 없습니다. Pode 연결이 끝난 뒤 켜세요"], None)


STALE_CONSENT = ("Pode 연결이 멈춰 표시된 준비 상태는 마지막으로 확인한 것이며, 더는 지켜보지 않습니다. "
                 "실패한 Pode는 [다시 시작]하거나 주행 관제에서 목업으로 고르세요.")


def dead(robots, phase):
    """연결 스크립트가 죽은 세션."""
    s = pst(robots, phase=phase, **UP_REAL)
    return replace(s, pode=replace(s.pode, runner_alive=False))


@pytest.mark.parametrize("phase", ["failed", "ready", "connecting", "checking"])
def test_fleet_start_stale_with_one_ready_asks_consent(phase):
    s = dead((("pode1", READY), ("pode2", WAIT)), phase)
    text = (f"Pode2 READY 기다리는 중\n\n{STALE_CONSENT}\n\n{GUIDE}\n\n"
            "실물 장치를 움직입니다: Pode1, Pode2")
    a = fstart("real", real=REAL12, server=DS)
    assert blockers(a, s, ENV, True) == ([], {"text": text, "phrase": CONSENT_PHRASE})
    ok = Action(a.target, a.verb, a.net, True, a.server, a.devices, consent=CONSENT_PHRASE)
    assert blockers(ok, s, ENV, True) == ([], None)
    assert state_json(s)["pode"]["stale"] is True
    # 목업으로만 고르면 Pode 규칙이 없다
    assert blockers(fstart("real", server=DS), s, ENV, True) == ([], None)


@pytest.mark.parametrize("phase", ["failed", "ready"])
def test_fleet_start_stale_all_ready_asks_consent(phase):
    s = dead((("pode1", READY),), phase)
    text = f"{STALE_CONSENT}\n\n실물 장치를 움직입니다: Pode1"
    assert blockers(fstart("real", real=("pode1",), server=DS), s, ENV, True) == \
        ([], {"text": text, "phrase": CONSENT_PHRASE})


def test_fleet_start_stale_all_ready_confirmed_without_phrase_still_asks():
    s = dead((("pode1", READY),), "ready")
    a = fstart("real", real=("pode1",), server=DS)
    confirmed = Action(a.target, a.verb, a.net, True, a.server, a.devices)
    assert blockers(confirmed, s, ENV, True) == blockers(a, s, ENV, True)
    assert blockers(confirmed, s, ENV, True)[1]["phrase"] == CONSENT_PHRASE


def test_fleet_start_stale_without_phase_asks_consent():
    # 첫 phase를 쓰기 전에 죽은 스크립트(만든 지 60초 넘음)
    s = dead((("pode1", READY),), None)
    s = replace(s, read_at=1000.0, pode=replace(s.pode, created=939.0))
    q = blockers(fstart("real", real=("pode1",), server=DS), s, ENV, True)[1]
    assert q["text"] == f"{STALE_CONSENT}\n\n실물 장치를 움직입니다: Pode1"
    young = replace(s, pode=replace(s.pode, created=940.0))
    assert blockers(fstart("real", real=("pode1",), server=DS), young, ENV, True) == ([], ASK1)


def test_fleet_start_stale_with_none_ready_blocked():
    s = dead((("pode1", WAIT), ("pode2", ESTOP_FAIL)), "failed")
    assert blockers(fstart("real", real=REAL12, server=DS), s, ENV, True) == \
        (["준비된 Pode가 없습니다. Pode 연결이 끝난 뒤 켜세요"], None)


def test_fleet_start_no_stale_line_while_runner_alive():
    s = pst((("pode1", READY), ("pode2", WAIT)), phase="failed", **UP_REAL)
    assert state_json(s)["pode"]["stale"] is False
    q = blockers(fstart("real", real=REAL12, server=DS), s, ENV, True)[1]
    assert q["phrase"] == CONSENT_PHRASE and STALE_CONSENT not in q["text"]


def test_fleet_start_stopped_session_never_stale():
    s = dead((("pode1", READY),), "stopped")
    assert state_json(s)["pode"]["stale"] is False
    assert blockers(fstart("real", real=("pode1",), server=DS), s, ENV, True) == ([], ASK1)


def test_fleet_start_no_pode_block_after_stopped_session():
    s = pst((("pode1", {"STEP": "stop", "RESULT": "ok"}),), phase="stopped", **UP_REAL)
    a = fstart("real", real=("pode1",), server=DS)
    assert blockers(a, s, ENV, True) == ([], ASK1)


def test_fleet_start_ready_count_only_real_podes():
    # 준비된 Pode가 목업으로 고른 것뿐이면 0대
    s = pst((("pode1", READY), ("pode2", WAIT)), **UP_REAL)
    assert blockers(fstart("real", real=("pode2",), server=DS), s, ENV, True) == \
        (["준비된 Pode가 없습니다. Pode 연결이 끝난 뒤 켜세요"], None)


def test_fleet_start_no_pode_rules_without_real_pode_in_session():
    s = pst((("pode1", WAIT), ("pode2", ESTOP_FAIL)), **UP_REAL)
    assert blockers(fstart("real", server=DS), s, ENV, True) == ([], None)
    assert blockers(fstart("real", real=("pode3",), server=DS), s, ENV, True) == \
        ([], "실물 장치를 움직입니다: Pode3. 계속할까요?")


def test_fleet_start_mock_choice_clears_consent():
    s = pst((("pode1", READY), ("pode2", WAIT)), **UP_REAL)
    assert blockers(fstart("real", real=("pode1",), server=DS), s, ENV, True) == ([], ASK1)
    q = blockers(fstart("real", real=REAL12, server=DS), s, ENV, True)[1]
    assert q["phrase"] == CONSENT_PHRASE and "Pode2 READY 기다리는 중" in q["text"]


def test_fleet_start_consent_lists_only_real_podes():
    s = pst((("pode1", READY), ("pode2", WAIT), ("pode3", ESTOP_FAIL)), **UP_REAL)
    q = blockers(fstart("real", real=("pode1", "pode3", "phony"), server=DS), s, ENV, True)[1]
    assert q["text"] == (f"Pode3 비상정지 설정 확인에서 멈춤\n\n{GUIDE}\n\n"
                         "실물 장치를 움직입니다: Pode1, Pode3, 출고 팔(Phony)")


GUIDE = ("준비 안 된 Pode는 주행 관제가 위치를 받지 못해 바구니 확인 대기에 걸리거나, "
         "비상정지를 따르지 않을 수 있습니다. 도킹 실패가 발생할 수 있습니다. "
         "준비된 Pode로만 운영하려면 나머지를 주행 관제에서 목업으로 고르세요.")


@pytest.mark.parametrize("state, line", [
    (WAIT, "Pode2 READY 기다리는 중"),
    (ESTOP_FAIL, "Pode2 비상정지 설정 확인에서 멈춤"),
    ({}, "Pode2 아직 시작하지 않음"),
    ({"STEP": "stop", "RESULT": "run"}, "Pode2 정지 중"),
])
def test_fleet_start_consent_when_some_not_ready(state, line):
    s = pst((("pode1", READY), ("pode2", state)), **UP_REAL)
    expected = {"text": f"{line}\n\n{GUIDE}\n\n실물 장치를 움직입니다: Pode1, Pode2",
                "phrase": "준비 안 된 Pode 확인"}
    a = fstart("real", real=REAL12, server=DS)
    assert blockers(a, s, ENV, True) == ([], expected)
    confirmed = Action(a.target, a.verb, a.net, True, a.server, a.devices)
    assert blockers(confirmed, s, ENV, True) == ([], expected)


def test_fleet_start_consent_when_stopping():
    s = pst((("pode1", READY),), phase="stopping", **UP_REAL)
    assert blockers(fstart("real", real=("pode1",), server=DS), s, ENV, True)[0] == \
        ["준비된 Pode가 없습니다. Pode 연결이 끝난 뒤 켜세요"]


@pytest.mark.parametrize("consent, ok", [
    ("준비 안 된 Pode 확인", True), ("준비 안 된 Pode 확인 ", False), (" 준비 안 된 Pode 확인", False),
    ("준비 안된 Pode 확인", False), ("", False),
])
def test_fleet_start_consent_accepted(consent, ok):
    s = pst((("pode1", READY), ("pode2", WAIT)), **up("real", "10.0.0.5:11811"))
    body = fleet_body(consent=consent)
    body["devices"].update(pode1="real", pode2="real")
    a, err = parse_action(body)
    assert err is None and a.consent == consent and a.confirmed is ok
    reasons, question = blockers(a, s, ENV, True)
    assert reasons == []
    assert (question is None) if ok else question["phrase"] == CONSENT_PHRASE


def test_fleet_start_all_ready_no_consent():
    s = pst((("pode1", READY), ("pode2", {"STEP": "camera", "RESULT": "fail"})), phase="ready", **UP_REAL)
    assert blockers(fstart("real", real=("pode1",), server=DS), s, ENV, True) == \
        ([], "실물 장치를 움직입니다: Pode1. 계속할까요?")


@pytest.mark.parametrize("body", [
    {"target": "fleet", "verb": "stop", "consent": CONSENT_PHRASE},
    {"target": "central", "verb": "start", "net": "local", "consent": CONSENT_PHRASE},
    {"target": "bridge", "verb": "start", "net": "local", "consent": CONSENT_PHRASE},
    {"target": "db", "verb": "stop", "consent": CONSENT_PHRASE},
    {"target": "pode", "verb": "stop", "consent": CONSENT_PHRASE},
    pode_body(consent=CONSENT_PHRASE),
    fleet_body(consent=True),
    fleet_body(consent=None),
    fleet_body(podes={}),
    fleet_body(robot="pode1"),
])
def test_parse_consent_only_fleet_start(body):
    assert parse_action(body) == (None, "허용되지 않은 조작입니다")


def test_fleet_start_note_unconnected_real():
    a = fstart("real", real=("pode2", "pode3", "phony"), server=DS)
    s = pst((("pode2", READY),), central=Health.RUNNING, **UP_REAL)
    note = "Pode3은 이 화면에서 연결하지 않았습니다. 따로 띄웠다면 무시하세요"
    assert start_notes(a, s) == [note]
    assert blockers(a, s, ENV, True)[0] == []
    # 세션에 있는 Pode는 연결 중 · 실패여도 알림 대상이 아니다(동의가 맡음)
    waiting = pst((("pode2", WAIT), ("pode3", {})), central=Health.RUNNING)
    assert start_notes(a, waiting) == []
    stopped = pst((("pode2", READY),), phase="stopped", central=Health.RUNNING)
    assert len(start_notes(a, stopped)) == 2
    assert start_notes(a, st(central=Health.RUNNING)) == \
        ["Pode2는 이 화면에서 연결하지 않았습니다. 따로 띄웠다면 무시하세요", note]
    assert start_notes(fstart(), st(central=Health.RUNNING)) == []


def test_pode_history_rows():
    podes = (("pode1", pin(home="/home/pinky/ifp_it1218")), ("pode2", pin(spot="P-1", bag=False)))
    rec = pode_history_record("start", "s1", podes, True, "시작함", "ane", 0.0, server=DS)
    assert (rec["target"], rec["verb"], rec["session"], rec["server"], rec["ok"], rec["result"]) == \
        ("pode", "start", "s1", DS, True, "시작함")
    assert rec["podes"]["pode1"] == {"host": "pinky@192.168.2.11", "home": "/home/pinky/ifp_it1218",
                                     "spot": "P-2", "bag": True, "camera": True}
    assert rec["podes"]["pode2"]["home"] == "정규판" and rec["podes"]["pode2"]["bag"] is False
    robots = (("pode1", {**READY, "BAG_PATH": "/h/bags/s1", "BAG_SIZE": "85MB"}), ("pode2", WAIT))
    rec = pode_history_record("stop", "s1", robots, False, "남은 프로세스", "ane", 0.0)
    assert rec["result"] == "정지 실패" and rec["detail"] == "남은 프로세스"
    assert rec["podes"]["pode1"] == {"step": "준비됨", "bag_path": "/h/bags/s1", "bag_size": "85MB"}
    assert rec["podes"]["pode2"] == {"step": "READY 기다리는 중", "bag_path": "", "bag_size": ""}
    json.loads(json.dumps(rec))


def test_state_json_pode():
    rec = state_json(pst((("pode1", READY),), phase="ready"))["pode"]
    json.loads(json.dumps(rec))
    assert rec == {"session": "s20261224-153012", "phase": "ready", "runner_alive": True, "waiting": None,
                   "robots": {"pode1": {**READY, "ready": True}}, "stale": False}


# ---- 고래밥(RL) 처리 (설계 2026-12-25-ops-rl-and-map 4-1 · 4-2) ----

RL_PHONY = "고래밥(RL) 처리를 켜면 출고 팔(Phony)은 목업만 씁니다"
RL_NOTE = "고래밥 실물 세우기: 세우기 노드는 따로 켜야 하고, 출고 팔 바구니 교환은 사람이 합니다"


def test_parse_fleet_rl_default_off():
    a, err = parse_action(fleet_body())
    assert err is None and a.rl == "off"


@pytest.mark.parametrize("rl", ["off", "mock", "real"])
def test_parse_fleet_rl_values(rl):
    a, err = parse_action(fleet_body(rl=rl))
    assert err is None and a.rl == rl


@pytest.mark.parametrize("rl", ["on", "", None, 1, True])
def test_parse_fleet_rl_bad_value(rl):
    assert parse_action(fleet_body(rl=rl)) == (None, "허용되지 않은 조작입니다")


@pytest.mark.parametrize("body", [
    {"target": "bridge", "verb": "start", "net": "local", "rl": "mock"},
    {"target": "central", "verb": "start", "net": "local", "rl": "off"},
    {"target": "fleet", "verb": "stop", "rl": "off"},
    {"target": "db", "verb": "start", "rl": "off"},
])
def test_parse_rl_only_for_fleet_start(body):
    assert parse_action(body) == (None, "허용되지 않은 조작입니다")


@pytest.mark.parametrize("rl", ["mock", "real"])
def test_parse_fleet_rl_refuses_real_phony(rl):
    assert parse_action(fleet_body(rl=rl, devices={**MOCKS, "phony": "real"})) == (None, RL_PHONY)


def test_parse_fleet_rl_off_allows_real_phony():
    a, err = parse_action(fleet_body(rl="off", devices={**MOCKS, "phony": "real"}))
    assert err is None and a.rl == "off"


def rlstart(rl, net="real", real=()):
    a = fstart(net, real=real, server=DS if net == "real" else None)
    return replace(a, rl=rl)


def test_fleet_start_local_rl_real_blocked():
    assert blockers(rlstart("real", "local"), st(**UP), ENV, True) == \
        (["개인 망(local)에서는 고래밥 실물 세우기를 쓸 수 없습니다"], None)


def test_fleet_start_local_rl_mock_ok():
    assert blockers(rlstart("mock", "local"), st(**UP), ENV, True) == ([], None)


def test_fleet_start_rl_real_asks():
    assert blockers(rlstart("real"), st(**UP_REAL), ENV, True) == ([], f"{RL_NOTE}. 계속할까요?")
    assert blockers(replace(rlstart("real"), confirmed=True), st(**UP_REAL), ENV, True) == ([], None)


def test_fleet_start_rl_real_with_real_devices_asks_both():
    q = blockers(rlstart("real", real=("pode1",)), st(**UP_REAL), ENV, True)[1]
    assert q == f"실물 장치를 움직입니다: Pode1.\n{RL_NOTE}. 계속할까요?"


def test_fleet_start_rl_mock_no_question():
    assert blockers(rlstart("mock"), st(**UP_REAL), ENV, True) == ([], None)


def test_fleet_start_rl_real_consent_text_has_note():
    s = dead((("pode1", READY),), "ready")
    q = blockers(rlstart("real", real=("pode1",)), s, ENV, True)[1]
    assert q["text"] == f"{STALE_CONSENT}\n\n실물 장치를 움직입니다: Pode1\n{RL_NOTE}"


def test_history_record_rl():
    a, _ = parse_action(fleet_body(rl="mock"))
    assert history_record(a, True, "ok", "ane", 0.0)["rl"] == "mock"
    assert history_record(Action("fleet", "stop"), True, "ok", "ane", 0.0)["rl"] is None


def test_state_json_fleet_rl():
    s = st()
    s = replace(s, fleet=replace(s.fleet, rl="real"))
    assert state_json(s)["fleet"]["rl"] == "real"
    assert state_json(st())["fleet"]["rl"] is None


# ---- 비상정지를 브리지와 함께(설계 2026-12-28-estop-with-bridge) ----

def test_estop_strings():
    assert ESTOP_URL_EMPTY == "관리자 화면 [비상정지] 주소가 없습니다. 브리지를 운영 화면에서 다시 켜세요"
    assert ESTOP_URL_LOCAL == "[비상정지] 주소가 이 PC 안 주소입니다. 다른 PC의 관리자 화면에서는 동작하지 않습니다"
    assert ESTOP_EXTERNAL.format(where="x") == "호스트에서 띄운 비상정지가 돌고 있습니다(x). 그 세션을 먼저 끄세요"
    assert ESTOP_SEEN == "망에 이미 비상정지가 떠 있습니다(다른 PC일 수 있음). 먼저 그쪽을 끄세요"
    assert ESTOP_NOT_ON == "비상정지가 켜져 있지 않습니다. 브리지를 먼저 켜세요"
    assert ESTOP_NOT_READY == "비상정지가 아직 준비되지 않았습니다. 잠시 뒤 다시 누르세요"
    assert FLEET_STILL_ON == "주행 관제가 켜져 있습니다. 주행 관제를 먼저 끄세요"
    assert ESTOP_GONE == ("비상정지가 꺼졌습니다. 관리자 화면 [비상정지]가 동작하지 않습니다. "
                          "주행 관제를 끄고 브리지부터 다시 켜세요")
    assert ESTOP_FAULT == "비상정지가 꺼져 있습니다(이상)"
    assert ESTOP_PORT_BAD == "운영 화면을 띄운 셸의 IPONIC_ESTOP_PORT는 1 ~ 65535의 정수여야 합니다"
    assert ESTOP_START_S == 30


def test_estop_url_for_local():
    assert estop_url_for("local", None, 8100) == "http://127.0.0.1:8100/estop"


def test_estop_url_for_real():
    assert estop_url_for("real", "192.168.2.19", 8101) == "http://192.168.2.19:8101/estop"


def test_estop_url_for_real_no_src():
    assert estop_url_for("real", None, 8100) is None


def test_route_src():
    text = "192.168.2.19 dev wlp2s0 src 192.168.2.10 uid 1000 \n    cache"
    assert route_src(text) == "192.168.2.10"
    assert route_src("") is None


def test_shell_has_estop_url():
    assert shell_has_estop_url({"IPONIC_BRIDGE_ARGS": "-p estop_url:=http://x:8100/estop"}) is True
    assert shell_has_estop_url({"IPONIC_BRIDGE_ARGS": "-p a:=1"}) is False
    assert shell_has_estop_url({"IPONIC_ESTOP_URL": "http://x:8100/estop"}) is False


@pytest.mark.parametrize("env, port", [
    ({}, 8100), ({"IPONIC_ESTOP_PORT": ""}, 8100), ({"IPONIC_ESTOP_PORT": "8101"}, 8101),
    ({"IPONIC_ESTOP_PORT": "0"}, None), ({"IPONIC_ESTOP_PORT": "abc"}, None),
    ({"IPONIC_ESTOP_PORT": "70000"}, None)])
def test_estop_port(env, port):
    assert estop_port(env) == port


BSTART = Action("bridge", "start", "local")


def test_bridge_start_blocked_by_host_estop():
    assert blockers(BSTART, st(estop_external=("fleet-run",)), ENV, True) == \
        (["호스트에서 띄운 비상정지가 돌고 있습니다(fleet-run). 그 세션을 먼저 끄세요"], None)


def test_bridge_start_estop_port_busy():
    assert blockers(BSTART, st(estop_busy=True), ENV, True) == \
        (["비상정지 포트 8100을 다른 프로그램이 쓰고 있습니다"], None)


def test_bridge_start_estop_port_unknown():
    assert blockers(BSTART, st(estop_busy=None), ENV, True) == (["비상정지 포트 8100을 확인하지 못했습니다"], None)


def test_bridge_start_bad_estop_port():
    env = {**ENV, "IPONIC_ESTOP_PORT": "abc"}
    assert blockers(BSTART, st(), env, True) == ([ESTOP_PORT_BAD], None)


def test_bridge_start_estop_port_8101():
    env = {**ENV, "IPONIC_ESTOP_PORT": "8101"}
    assert blockers(BSTART, st(estop_busy=True), env, True) == \
        (["비상정지 포트 8101을 다른 프로그램이 쓰고 있습니다"], None)


BSTOP = Action("bridge", "stop")


@pytest.mark.parametrize("status", ["켜짐", "켜는 중"])
def test_bridge_stop_blocked_when_fleet_on(status):
    s = st(bridge_health=Health.RUNNING, net="local", work_state=ESTOP_WS, fleet_status=status)
    assert blockers(BSTOP, s, ENV, True) == ([FLEET_STILL_ON], None)


def test_bridge_stop_blocked_when_fleet_unknown():
    s = st(bridge_health=Health.RUNNING, net="local", work_state=ESTOP_WS, fleet_status="확인 불가")
    assert blockers(BSTOP, s, ENV, True) == (["주행 관제 상태를 확인하지 못해 브리지를 끄지 않습니다"], None)


def test_bridge_stop_ok_when_fleet_off():
    s = st(bridge_health=Health.RUNNING, net="local", work_state=ESTOP_WS)
    assert blockers(BSTOP, s, ENV, True) == ([], "브리지를 끕니다. 비상정지도 함께 꺼집니다")


@pytest.mark.parametrize("kw, expected", [
    ({"bridge_health": Health.STOPPED}, None),
    ({"work_state": None}, "확인 못 함"),
    ({"work_state": {"estop": {"active": True}}}, "준비됨"),
    ({"work_state": {"estop": {"active": False}}}, "준비됨"),
    ({"work_state": {"estop": {"active": None}}, "age_s": 10}, "준비 중"),
    ({"work_state": {"estop": {"active": None}}, "age_s": 31}, "꺼짐"),
    ({"work_state": {"estop": {"active": None}}, "estop": False}, "꺼짐"),
    # 브리지는 마지막 값을 계속 들고 있으므로, 프로세스가 없으면 값이 있어도 꺼짐
    ({"work_state": {"estop": {"active": True}}, "estop": False}, "꺼짐"),
    ({"work_state": {"estop": {"active": False}}, "estop": False}, "꺼짐"),
    # DB 확인(check_db) 중: 브리지가 아직 안 떠 있어 프로세스가 없어도 꺼짐으로 보지 않음(설계 5-1)
    ({"work_state": None, "estop": False}, "확인 못 함")])
def test_estop_readiness_cases(kw, expected):
    assert estop_readiness(st(**{"bridge_health": Health.RUNNING, **kw}).bridge) == expected


NULL_WS = {"estop": {"active": None}}


def test_bridge_notes_fault():
    old = st(bridge_health=Health.RUNNING, work_state=NULL_WS, age_s=31)
    assert bridge_notes(old) == [ESTOP_FAULT]
    assert bridge_notes(st(bridge_health=Health.RUNNING, work_state=NULL_WS, age_s=10)) == []


@pytest.mark.parametrize("status", ["켜짐", "켜는 중", "끄는 중", "이상"])
def test_bridge_notes_estop_gone(status):
    assert bridge_notes(st(fleet_status=status)) == [ESTOP_GONE]


def test_bridge_notes_no_gone_when_fleet_off():
    assert bridge_notes(st()) == []


def test_bridge_notes_url_empty():
    kw = {"bridge_health": Health.RUNNING, "net": "local", "work_state": ESTOP_WS}
    assert bridge_notes(st(estop_url="", **kw)) == [ESTOP_URL_EMPTY]
    assert bridge_notes(st(estop_url=None, **kw)) == []


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1"])
def test_bridge_notes_url_local(host):
    kw = {"bridge_health": Health.RUNNING, "work_state": ESTOP_WS, "estop_url": f"http://{host}:8100/estop"}
    assert bridge_notes(st(net="real", **kw)) == [ESTOP_URL_LOCAL]
    assert bridge_notes(st(net="local", **kw)) == []


def test_bridge_notes_order():
    s = st(bridge_health=Health.RUNNING, net="real", work_state=NULL_WS, age_s=31, estop_url="")
    assert bridge_notes(s) == [ESTOP_FAULT, ESTOP_URL_EMPTY]


@pytest.mark.parametrize("value", ["x", [1], True, 3])
def test_estop_readiness_malformed_estop(value):
    b = st(bridge_health=Health.RUNNING, work_state={"estop": value}, age_s=10).bridge
    assert estop_readiness(b) == "준비 중"


def test_bridge_notes_malformed_url():
    s = st(bridge_health=Health.RUNNING, net="real", work_state=ESTOP_WS, estop_url="http://[x")
    assert bridge_notes(s) == []


ARM = {"fault": "", "fsm_state": "BUSY"}


def test_stand_text_hidden():
    assert stand_text(st(rl="real", arm_ship=ARM, work_state=ESTOP_WS)) is None
    assert stand_text(st(fleet_status="켜짐", rl="mock", arm_ship=ARM, work_state=ESTOP_WS)) is None


@pytest.mark.parametrize("work_state, arm_ship, text", [
    (None, ARM, "세우기 노드 상태 모름"),
    (ESTOP_WS, None, "세우기 노드 상태 모름"),
    (ESTOP_WS, {"fault": "COMM_LOST", "fsm_state": "IDLE"}, "세우기 노드 연결 안 됨"),
    (ESTOP_WS, ARM, "세우기 노드 연결됨(BUSY)")])
def test_stand_text_real(work_state, arm_ship, text):
    s = st(fleet_status="켜짐", rl="real", work_state=work_state, arm_ship=arm_ship)
    assert stand_text(s) == text


def test_state_json_has_bridge_notes_and_stand():
    s = st(bridge_health=Health.RUNNING, net="local", work_state=ESTOP_WS, estop_url="",
           fleet_status="켜짐", rl="real", arm_ship=ARM, age_s=5.0)
    rec = state_json(s)
    json.loads(json.dumps(rec))
    assert rec["bridge"]["notes"] == [ESTOP_URL_EMPTY]
    assert rec["bridge"]["estop_ready"] == "준비됨"
    assert rec["fleet"]["stand"] == "세우기 노드 연결됨(BUSY)"
    off = state_json(st())
    assert off["bridge"]["notes"] == [] and off["bridge"]["estop_ready"] is None
    assert off["fleet"]["stand"] is None
