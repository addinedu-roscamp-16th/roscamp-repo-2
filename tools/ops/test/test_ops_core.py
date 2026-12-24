"""운영 화면 판단(ops_core) 시험. ROS 없이 돈다.

설계: docs/superpowers/specs/2026-12-22-lan-container-operations-design.md 2장 · 4장
계획: docs/superpowers/plans/2026-12-22-ops-screen.md Task 4
"""
import json

import pytest
from fleet_launcher_core import Choice
from ops_core import (
    REAL_WARNING,
    Action,
    BridgeState,
    DbState,
    FleetState,
    Health,
    OpsState,
    blockers,
    history_record,
    parse_action,
    request_refusal,
    state_json,
)

DS = "192.168.0.252:11811"
ENV = {"IPONIC_DB_DSN": "service=ifp_test", "IPONIC_MY_DOMAIN": "45"}


def st(db_health=Health.RUNNING, db_ready=True, db_others=(),
       bridge_health=Health.STOPPED, net=None, external=(), port_busy=False, work_state=None,
       fleet_status="꺼짐", fleet_external=(), last_choice=None, ds_ok=True):
    """기본: DB 켜짐 · 준비됨, 브리지 꺼짐 · 포트 비었음 · 외부 없음, 주행 관제 꺼짐, 서버 응답."""
    return OpsState(
        db=DbState(db_health, db_ready, tuple(db_others)),
        bridge=BridgeState(bridge_health, net, tuple(external), port_busy, work_state),
        fleet=FleetState(fleet_status, tuple(fleet_external), last_choice),
        ds_addr=DS, ds_ok=ds_ok, read_at=0.0)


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
    assert parse_action({"target": "fleet", "verb": "start"})[1] == "허용되지 않은 조작입니다"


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


def test_bridge_real_needs_ds():
    assert blockers(Action("bridge", "start", "real"), st(ds_ok=False), ENV, True)[0] == \
        ["디스커버리 서버(192.168.0.252:11811)가 응답하지 않습니다"]


def test_bridge_real_does_not_need_domain():
    env = {"IPONIC_DB_DSN": "service=ifp_test"}
    assert blockers(Action("bridge", "start", "real", True), st(), env, True) == ([], None)


def test_bridge_real_asks_once():
    expected = REAL_WARNING.format(domain="6", server=DS)
    assert blockers(Action("bridge", "start", "real"), st(), ENV, True) == ([], expected)
    assert blockers(Action("bridge", "start", "real", True), st(), ENV, True) == ([], None)


def test_real_warning_text():
    text = REAL_WARNING.format(domain="43", server="10.0.0.5:11811")
    assert text.startswith("실물 망(도메인 43, 서버 10.0.0.5:11811)에 붙습니다.\n")
    assert "주문 보고가 이 PC의 DB로 갈 수 있습니다" in text


def test_bridge_real_warning_uses_env_domain():
    env = {**ENV, "FLEET_DOMAIN_ID": "43"}
    assert blockers(Action("bridge", "start", "real"), st(), env, True)[1] == \
        REAL_WARNING.format(domain="43", server=DS)


def test_bridge_real_no_question_when_blocked():
    reasons, question = blockers(Action("bridge", "start", "real"), st(ds_ok=False), ENV, True)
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
    assert set(rec) == {"at", "user", "target", "verb", "net", "ok", "detail"}
    assert rec["target"] == "bridge" and rec["net"] == "local" and rec["ok"] is True


def test_state_json_roundtrips():
    s = st(last_choice=Choice(pode_mock=False, server=DS), work_state={"run_mode": "PAUSE"})
    rec = state_json(s)
    json.loads(json.dumps(rec))
    assert rec["bridge"]["health"] == "꺼짐"
    assert rec["db"]["health"] == "켜짐"
    assert rec["fleet"]["last_choice"]["pode_mock"] is False
    assert rec["ds"] == {"addr": DS, "ok": True}
