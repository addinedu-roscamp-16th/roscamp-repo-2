"""운영 모드 전환 ① · ② · 취소 (7회차 C-15 TM-03, 설계 2장 · 3-3 (가) · (나) · (마) · (바)).

두 시험 DB(test_db = 정상, test_db2 = 시험)를 쓴다. ① · ② · 취소 시험(Two)은 ④(_do_switch)를 가짜로 바꿔 끼우고,
④ · ⑥ 시험(Rig)은 진짜 _do_switch에 닫기를 적기만 하는 묶음 · 손 시계 · 가짜 포트를 쓴다.
"""
import contextlib
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from functools import partial

import psycopg
import pytest
import service_bridge.core.run_mode as run_mode_mod
from conftest import _dsn
from service_bridge.core import mode_switch as ms
from service_bridge.core.admin_commands import AdminCommandIn, place_command, record_reply
from service_bridge.core.close import CloseOk, start_close
from service_bridge.core.db import DbBundle, DbHolder, make_pool
from service_bridge.core.estop import EStopView, record_estop
from service_bridge.core.mode_switch import (
    CONFIRMING,
    OLD_BUNDLE_DRAIN_SEC,
    SWITCHING,
    WAITING,
    ModeSwitcher,
    SwitchPorts,
    SwitchReply,
)
from service_bridge.core.reports import apply_report
from service_bridge.core.run_mode import read_run_mode
from service_bridge.core.types import PlaceError
from service_bridge.tools.seed import seed
from test_close import _run, _wait_lock_waiters
from test_reports import D, E, rep_for, trip_of

set_run_mode = partial(run_mode_mod.set_run_mode, estop=lambda: False)   # 정지가 없는 상태에서

UNREACHABLE = "postgresql://postgres:x@127.0.0.1:1/none"
LOGGER = "service_bridge.core.mode_switch"


def _key() -> str:
    return str(uuid.uuid4())


class Ports:
    """가짜 SwitchPorts: 부른 횟수를 세고 정지 반영 값을 바꿔 줄 수 있다."""

    def __init__(self, applied: bool = True):
        self.applied = applied
        self.calls: dict[str, int] = {}
        self.on_applied = None   # 정지 반영을 읽을 때 한 번 부를 함수(경합 시험)

    def _count(self, name):
        self.calls[name] = self.calls.get(name, 0) + 1

    def ports(self) -> SwitchPorts:
        def pause_applied():
            self._count("pause_applied")
            if self.on_applied is not None:
                fn, self.on_applied = self.on_applied, None
                fn()
            return self.applied
        return SwitchPorts(
            pause_applied=pause_applied,
            wake_run_mode=lambda: self._count("wake_run_mode"),
            stop_listener=lambda: self._count("stop_listener"),
            start_listener=lambda mode: self._count("start_listener"),
            reset_screens=lambda: self._count("reset_screens"),
            publish_mode=lambda: self._count("publish_mode"),
            arm_central=lambda t: self._count("arm_central"),
            central_resynced=lambda: False,
        )


class Two:
    """두 DB와 쥐개 · 전환기. start는 출발 모드."""

    def __init__(self, start, pool, pool2, conn, conn2, test_db, test_db2, seeded, seeded2,
                 applied=True, dsns=None):
        self.dsns = dsns if dsns is not None else {"NORMAL": _dsn(test_db), "TEST": _dsn(test_db2)}
        self.start = start
        self.other = "TEST" if start == "NORMAL" else "NORMAL"
        mine = pool if start == "NORMAL" else pool2
        self.holder = DbHolder.fixed(mine, mine, _dsn(test_db if start == "NORMAL" else test_db2),
                                     mode=start, dsns=self.dsns)
        self.conn = conn if start == "NORMAL" else conn2          # 출발 DB
        self.far = conn2 if start == "NORMAL" else conn           # 도착 DB
        self.admin = (seeded if start == "NORMAL" else seeded2)["accounts"]["admin"]
        self.fake = Ports(applied)
        self.sw = ModeSwitcher(self.holder, self.fake.ports())
        self.switched = 0

        def do_switch():
            self.switched += 1
        self.sw._do_switch = do_switch

    def begin(self, key=None, to=None, account=None, conn=None):
        return self.sw.begin(conn or self.conn, self.start, to or self.other,
                             account or self.admin, key or _key())


@pytest.fixture
def seeded2(conn2):
    return seed(conn2)


@pytest.fixture
def two(pool, pool2, conn, conn2, test_db, test_db2, seeded, seeded2):
    def make(start="NORMAL", **kw):
        return Two(start, pool, pool2, conn, conn2, test_db, test_db2, seeded, seeded2, **kw)
    return make


def _actions(conn):
    return conn.execute("SELECT action, result, request_id, account_id, payload FROM admin_action "
                        "ORDER BY action_id").fetchall()


# ==== ① 시작 ====

def test_begin_pauses_from_db_and_waits(two):
    t = two()
    key = _key()
    out = t.begin(key)
    assert isinstance(out, SwitchReply)
    assert (out.system_mode, out.changed, out.replayed) == ("NORMAL", True, False)
    assert out.switching == {"phase": "WAITING", "from": "NORMAL", "to": "TEST", "blocking": [],
                             "paused_applied": False, "cancellable": True, "missing": []}
    assert out.body() == {"system_mode": "NORMAL", "switching": out.switching, "changed": True}
    # 출발 DB만 정지, SERVICE_PAUSE 한 줄(요청 키, via mode_switch, switch {from, to})
    assert read_run_mode(t.conn) == "PAUSE"
    assert _actions(t.conn) == [("SERVICE_PAUSE", "LOCAL", key, t.admin,
                                 {"from": "RUN", "to": "PAUSE", "via": "mode_switch",
                                  "switch": {"from": "NORMAL", "to": "TEST"}})]
    assert read_run_mode(t.far) == "RUN" and _actions(t.far) == []
    st = t.sw.current()
    assert (st.phase, st.from_mode, st.to_mode, st.run_mode_before, st.account_id, st.request_id) == (
        WAITING, "NORMAL", "TEST", "RUN", t.admin, key)
    assert st.epoch_floor is None and st.confirm_started_at is None
    assert t.sw.is_switching() and t.sw.view() == out.switching
    assert t.fake.calls.get("wake_run_mode") == 1
    assert t.sw.version > 0
    assert (t.holder.current().gen, t.holder.current().mode) == (1, "NORMAL")


def test_begin_from_paused_writes_nothing_but_waits(two):
    t = two()
    t.conn.execute("UPDATE run_state SET run_mode = 'PAUSE'")
    out = t.begin()
    assert isinstance(out, SwitchReply) and out.changed
    assert _actions(t.conn) == []            # 값이 바뀔 때만 씀(설계 3-3 (바), 6장 12)
    assert t.sw.current().run_mode_before == "PAUSE"


def test_begin_same_mode_is_unchanged(two):
    t = two()
    out = t.begin(to="NORMAL")
    assert out == SwitchReply("NORMAL", None, changed=False)
    assert out.body() == {"system_mode": "NORMAL", "switching": None, "changed": False}
    assert _actions(t.conn) == [] and read_run_mode(t.conn) == "RUN"
    assert t.sw.current() is None and t.fake.calls == {}


def test_same_mode_answers_before_no_test_db(two, test_db):
    # 같은 모드(P3)는 다른 거절보다 먼저(Ruling F11): 시험 DSN 없이 TEST로 켠 브리지도 TEST 요청은 바뀐 것 없음
    t = two("NORMAL", dsns={"NORMAL": _dsn(test_db)})
    t.holder = DbHolder.fixed(t.holder.current().bundle.bridge_pool, t.holder.current().bundle.web_pool,
                              _dsn(test_db), mode="TEST", dsns={"NORMAL": _dsn(test_db)})
    sw = ModeSwitcher(t.holder, SwitchPorts())
    assert sw.begin(t.conn, "TEST", "TEST", t.admin, _key()) == SwitchReply("TEST", None)


def test_begin_replay_and_conflicts(two):
    t = two()
    key = _key()
    first = t.begin(key)
    n = len(_actions(t.conn))
    again = t.begin(key)
    assert isinstance(again, SwitchReply) and again.replayed and again.changed
    assert again.switching == first.switching and again.body() == first.body()
    other = t.begin(_key())
    assert isinstance(other, PlaceError) and (other.status, other.code) == (409, "MODE_SWITCHING")
    back = t.begin(_key(), to="NORMAL")      # 반대 방향(같은 모드)도 전환 중이면 409가 먼저
    assert isinstance(back, PlaceError) and back.code == "MODE_SWITCHING"
    clash = t.begin(key, to="NORMAL")
    assert isinstance(clash, PlaceError) and (clash.status, clash.code) == (409, "IDEMPOTENCY_CONFLICT")
    clash2 = t.begin(key, account=t.admin + 1000)
    assert isinstance(clash2, PlaceError) and clash2.code == "IDEMPOTENCY_CONFLICT"
    assert len(_actions(t.conn)) == n and t.fake.calls.get("wake_run_mode") == 1
    assert t.sw.current().request_id == key


def test_begin_without_test_db_409(two, test_db):
    t = two(dsns={"NORMAL": _dsn(test_db)})
    out = t.begin()
    assert isinstance(out, PlaceError) and (out.status, out.code) == (409, "SWITCH_UNAVAILABLE")
    assert out.detail == {"reason": "NO_TEST_DB"}
    assert t.sw.current() is None and _actions(t.conn) == [] and read_run_mode(t.conn) == "RUN"


@pytest.mark.parametrize("which,reason", [("unreachable", "TEST_DB_UNREACHABLE"), ("same", "SAME_DB")])
def test_begin_unreachable_or_same_db_409(two, test_db, which, reason):
    test_dsn = UNREACHABLE if which == "unreachable" else _dsn(test_db)
    t = two(dsns={"NORMAL": _dsn(test_db), "TEST": test_dsn})
    out = t.begin()
    assert isinstance(out, PlaceError) and (out.status, out.code) == (409, "SWITCH_UNAVAILABLE")
    assert out.detail == {"reason": reason}
    assert t.sw.current() is None and _actions(t.conn) == [] and read_run_mode(t.conn) == "RUN"


def test_begin_while_closing_409(two):
    t = two()
    started = start_close(t.conn, t.admin, _key(), switching=False)
    assert isinstance(started, CloseOk)
    n = len(_actions(t.conn))
    out = t.begin()
    assert isinstance(out, PlaceError) and (out.status, out.code) == (409, "CLOSING")
    assert t.sw.current() is None and len(_actions(t.conn)) == n
    assert t.fake.calls.get("wake_run_mode") is None


class _FailCommit:
    """커밋 직전에 예외를 내는 연결(트랜잭션 끝에서 롤백 · 예외)."""

    def __init__(self, conn, sw):
        self._c, self._sw = conn, sw
        self.seen = "unset"

    def __getattr__(self, name):
        return getattr(self._c, name)

    @contextlib.contextmanager
    def transaction(self):
        with self._c.transaction():
            yield
            self.seen = self._sw.current()
            raise psycopg.OperationalError("커밋 실패 흉내")


def test_begin_commit_failure_reverts_state(two):
    t = two()
    bad = _FailCommit(t.conn, t.sw)
    with pytest.raises(psycopg.OperationalError):
        t.begin(conn=bad)
    assert bad.seen is not None and bad.seen.phase == "PAUSING"   # 커밋 직전에는 세워져 있었음
    assert t.sw.current() is None
    assert read_run_mode(t.conn) == "RUN" and _actions(t.conn) == []
    assert t.fake.calls.get("wake_run_mode") is None
    # 되돌린 뒤 다시 시작할 수 있음
    assert isinstance(t.begin(), SwitchReply) and t.sw.current().phase == WAITING


class _PauseAfterLock:
    """7001 잠금을 쥔 직전 문장 뒤에서 멈추는 연결(잠금을 쥔 채 기다리기)."""

    def __init__(self, conn):
        self._c = conn
        self.held, self.go = threading.Event(), threading.Event()

    def __getattr__(self, name):
        return getattr(self._c, name)

    def execute(self, sql, *a, **kw):
        cur = self._c.execute(sql, *a, **kw)
        if "pg_advisory_xact_lock" in sql:
            self.held.set()
            assert self.go.wait(10)
        return cur


def test_close_and_switch_never_both_start(two, conn_factory):
    t = two()
    # 순서 1: 전환이 7001을 쥔 채 멈춤 → 마감 시작은 잠금을 기다림 → 전환 커밋 뒤 잠금 안에서 읽어 409 CLOSE_BLOCKED
    paused = _PauseAfterLock(conn_factory())
    out_sw: list = []
    out_close: list = []
    ts = _run(lambda: t.begin(conn=paused), out_sw)
    assert paused.held.wait(10)
    tc = _run(lambda: start_close(conn_factory(), t.admin, _key(), switching=t.sw.is_switching),
              out_close)
    _wait_lock_waiters(t.conn, 1)
    paused.go.set()
    ts.join(10)
    tc.join(10)
    assert not ts.is_alive() and not tc.is_alive()
    assert isinstance(out_sw[0], SwitchReply) and out_sw[0].changed
    assert isinstance(out_close[0], PlaceError) and (out_close[0].status, out_close[0].code) == (
        409, "CLOSE_BLOCKED")
    assert out_close[0].detail["reasons"] == [{"code": "MODE_SWITCHING"}]
    assert t.conn.execute("SELECT count(*) FROM stock_close").fetchone()[0] == 0
    assert isinstance(t.sw.cancel(t.admin, _key()), SwitchReply)

    # 순서 2: 마감이 7001을 쥔 채 멈춤 → 전환은 잠금을 기다림 → 마감 커밋 뒤 409 CLOSING
    held, go = threading.Event(), threading.Event()

    def switching():
        held.set()
        assert go.wait(10)
        return t.sw.is_switching()
    out_close2: list = []
    out_sw2: list = []
    tc2 = _run(lambda: start_close(conn_factory(), t.admin, _key(), switching=switching), out_close2)
    assert held.wait(10)
    ts2 = _run(lambda: t.begin(conn=conn_factory()), out_sw2)
    _wait_lock_waiters(t.conn, 1)
    go.set()
    tc2.join(10)
    ts2.join(10)
    assert not tc2.is_alive() and not ts2.is_alive()
    assert isinstance(out_close2[0], CloseOk)
    assert isinstance(out_sw2[0], PlaceError) and (out_sw2[0].status, out_sw2[0].code) == (409, "CLOSING")
    assert t.sw.current() is None


# ==== ② 기다림 ====

def _to(pool, trip, *steps):
    rep = rep_for(trip)
    for n, (status, kw) in enumerate(steps, 1):
        apply_report(pool, rep(n, status, **kw), D())


def test_waiting_shows_blocking_and_needs_pause_applied(two, pool, seeded):
    t = two()
    t.conn.execute("INSERT INTO bridge_session (node, epoch, boot_id) VALUES ('fleet', %s, 'b-test')", (E,))
    trip = trip_of(seeded, t.conn, {"mentos": 1})
    _to(pool, trip, ("ASSIGNED", {}))
    t.begin()
    v0 = t.sw.version
    t.sw.step()
    st = t.sw.current()
    assert st.phase == WAITING and [b.trip_id for b in st.blocking] == [trip]
    assert t.sw.view()["blocking"] == [{"trip_id": trip, "status": "ASSIGNED", "reason": None}]
    assert st.paused_applied and t.sw.version == v0 + 1 and t.switched == 0
    t.sw.step()
    assert t.sw.version == v0 + 1           # 바뀐 것이 없으면 version 그대로

    # 재배정 대기(로봇 없음 · 담은 수 0)는 막지 않는다. 그래도 정지 반영 전이면 머문다
    rep = rep_for(trip)
    for n, (status, kw) in enumerate((("FILLING", {}), ("HELD", {"reason": "ARM_FAULT"}),
                                      ("FILLING_PAUSE", {"reason": "ARM_FAULT", "robot_id": ""})), 2):
        apply_report(pool, rep(n, status, **kw), D())
    t.fake.applied = False
    t.sw.step()
    st = t.sw.current()
    assert (st.phase, st.blocking, st.paused_applied) == (WAITING, (), False)
    assert t.sw.view()["cancellable"] and t.switched == 0

    t.fake.applied = True
    t.sw.step()
    st = t.sw.current()
    assert st.phase == SWITCHING and t.switched == 1
    assert t.sw.view()["cancellable"] is False
    t.sw.step()                              # ② 밖에서는 이 Task의 step이 아무것도 하지 않음
    assert t.switched == 1


# ==== 취소 ====

@pytest.mark.parametrize("start", ["NORMAL", "TEST"])
def test_cancel_in_waiting_both_directions(two, start, log_of):
    t = two(start, applied=False)   # 정지 반영 전이라 ②에 머묾
    t.begin()
    t.sw.step()
    gen_mode = (t.holder.current().gen, t.holder.current().mode)
    v = t.sw.version
    key = _key()
    with log_of(LOGGER, 20) as cap:
        out = t.sw.cancel(t.admin, key)
    assert out == SwitchReply(start, None, canceled=True)
    assert out.body() == {"system_mode": start, "switching": None, "canceled": True}
    assert t.sw.current() is None and not t.sw.is_switching() and t.sw.view() is None
    assert t.sw.version == v + 1
    assert read_run_mode(t.conn) == "PAUSE"                  # 출발 DB 정지 그대로(되돌리지 않음)
    assert read_run_mode(t.far) == "RUN" and _actions(t.far) == []
    assert len(_actions(t.conn)) == 1                         # 취소는 DB에 쓰지 않음
    assert (t.holder.current().gen, t.holder.current().mode) == gen_mode == (1, start)
    assert t.fake.calls.get("publish_mode") is None and t.switched == 0
    assert any(f"전환 취소 {start}→{t.other} account={t.admin}" in r.getMessage() for r in cap.records)
    # 같은 키는 처음 답, 다른 계정이 같은 키면 충돌, 새 키는 전환 없음
    assert t.sw.cancel(t.admin, key) == replace(out, replayed=True)
    clash = t.sw.cancel(t.admin + 1000, key)
    assert isinstance(clash, PlaceError) and clash.code == "IDEMPOTENCY_CONFLICT"
    none = t.sw.cancel(t.admin, _key())
    assert isinstance(none, PlaceError) and (none.status, none.code) == (409, "NOT_SWITCHING")
    # 취소 뒤 다시 시작할 수 있음
    assert isinstance(t.begin(), SwitchReply) and t.sw.current().phase == WAITING


def test_cancel_outside_waiting(two):
    t = two()
    none = t.sw.cancel(t.admin, _key())
    assert isinstance(none, PlaceError) and (none.status, none.code) == (409, "NOT_SWITCHING")
    key = _key()
    t.begin(key)
    clash = t.sw.cancel(t.admin, key)                      # 전환 요청의 키로 취소하면 다른 본문
    assert isinstance(clash, PlaceError) and clash.code == "IDEMPOTENCY_CONFLICT"
    t.sw.step()
    assert t.sw.current().phase == SWITCHING
    out = t.sw.cancel(t.admin, _key())
    assert isinstance(out, PlaceError) and (out.status, out.code) == (409, "NOT_CANCELLABLE")
    t.sw._state = replace(t.sw._state, phase=CONFIRMING)
    out = t.sw.cancel(t.admin, _key())
    assert isinstance(out, PlaceError) and (out.status, out.code) == (409, "NOT_CANCELLABLE")
    assert t.sw.current().phase == CONFIRMING


def test_cancel_record_kept_and_canceled_switch_key_conflicts(two):
    # Task 5 검토 S1: 새 전환이 시작돼도 마지막 취소 기록을 남기고, 취소된 전환의 키로 다시 오면 충돌
    t = two(applied=False)
    k1, ck = _key(), _key()
    t.begin(k1)
    canceled = t.sw.cancel(t.admin, ck)
    assert isinstance(canceled, SwitchReply) and canceled.canceled
    # 출발 DB는 이미 PAUSE라 다시 시작해도 정지 쓰기가 없어 DB 키 충돌이 나지 않는다: 메모리로 막는다
    again = t.begin(k1)
    assert isinstance(again, PlaceError) and (again.status, again.code) == (409, "IDEMPOTENCY_CONFLICT")
    by_cancel = t.sw.cancel(t.admin, k1)
    assert isinstance(by_cancel, PlaceError) and by_cancel.code == "IDEMPOTENCY_CONFLICT"
    assert t.sw.current() is None
    # 새 전환을 시작해도 마지막 취소 기록은 남는다
    k2 = _key()
    assert isinstance(t.begin(k2), SwitchReply) and t.sw.current().request_id == k2
    assert t.sw.cancel(t.admin, ck) == replace(canceled, replayed=True)
    clash = t.sw.cancel(t.admin + 1000, ck)
    assert isinstance(clash, PlaceError) and clash.code == "IDEMPOTENCY_CONFLICT"
    for key in (ck, k1):
        out = t.begin(key)
        assert isinstance(out, PlaceError) and out.code == "IDEMPOTENCY_CONFLICT"
    assert t.sw.current().request_id == k2 and t.sw.current().phase == WAITING


def _bundle2(t, pool2) -> DbBundle:
    return DbBundle(t.dsns["TEST"], pool2, pool2)


def test_begin_after_mode_moved_is_unchanged(two, pool2):
    # Task 5 검토 S2: 웹이 읽은 출발 모드가 그 사이 바뀌었으면(전환이 끝남) P3대로 바뀐 것 없음(SAME_DB 아님)
    t = two()
    t.holder.swap("TEST", _bundle2(t, pool2))
    out = t.begin()
    assert out == SwitchReply("TEST", None, changed=False)
    assert t.sw.current() is None and _actions(t.conn) == [] and read_run_mode(t.conn) == "RUN"


def test_begin_mode_moved_while_checking_db_is_unchanged(two, pool2, monkeypatch):
    # 같은 DB 검사(잠금 밖) 동안 다른 전환이 끝남: 잠금 안에서 다시 보고 바뀐 것 없음
    t = two()
    real = ms.same_database

    def swap_then_check(a, b, timeout):
        res = real(a, b, timeout)
        t.holder.swap("TEST", _bundle2(t, pool2))
        return res
    monkeypatch.setattr(ms, "same_database", swap_then_check)
    out = t.begin()
    assert out == SwitchReply("TEST", None, changed=False)
    assert t.sw.current() is None and _actions(t.conn) == [] and read_run_mode(t.conn) == "RUN"
    assert t.fake.calls.get("wake_run_mode") is None


def test_begin_refuses_connection_in_transaction(two):
    # Task 5 검토 S3: 열린 트랜잭션이 있는 연결은 프로그래밍 오류(7001이 첫 문장이 아니게 됨)
    t = two()
    with t.conn.transaction():
        t.conn.execute("SELECT 1")
        with pytest.raises(RuntimeError, match="트랜잭션"):
            t.begin()
    assert t.sw.current() is None and _actions(t.conn) == []


def test_cancel_race_with_last_check(two):
    # 훅 안(마지막 검사 뒤, 전환 잠금 안)에서 다른 스레드가 취소 → 넘어가기가 이기고 취소는 409
    t = two()
    t.begin()
    out: list = []
    threads: list = []

    def hook():
        threads.append(_run(lambda: t.sw.cancel(t.admin, _key()), out))
        threads[0].join(0.2)                 # 취소는 전환 잠금에서 기다린다
        assert threads[0].is_alive()
    t.sw.last_check_hook = hook
    t.sw.step()
    threads[0].join(10)
    assert isinstance(out[0], PlaceError) and (out[0].status, out[0].code) == (409, "NOT_CANCELLABLE")
    assert t.switched == 1 and t.sw.current().phase == SWITCHING


def test_cancel_before_last_check_wins(two):
    # 첫 읽기(잠금 밖) 동안 취소가 먼저 잡음 → 타이머는 상태가 없어진 것을 보고 멈춤
    t = two()
    t.begin()
    out: list = []
    hooked: list = []
    t.fake.on_applied = lambda: out.append(t.sw.cancel(t.admin, _key()))
    t.sw.last_check_hook = lambda: hooked.append(1)
    t.sw.step()
    assert isinstance(out[0], SwitchReply) and out[0].canceled
    assert t.switched == 0 and hooked == [] and t.sw.current() is None


def test_ports_default_to_nothing():
    p = SwitchPorts()
    assert p.pause_applied() is False and p.central_resynced() is False
    for fn, args in ((p.wake_run_mode, ()), (p.stop_listener, ()), (p.start_listener, ("TEST",)),
                     (p.reset_screens, ()), (p.publish_mode, ()), (p.arm_central, (1.0,))):
        assert fn(*args) is None


# ==== ④ 바꾸기 · ⑥ 완료 판정 (Task 6) ====

@dataclass(frozen=True)
class _Bundle(DbBundle):
    """닫기를 적기만 하는 묶음: 시험 풀(고정물)을 닫지 않는다."""
    closed: list = field(default_factory=list, compare=False, repr=False)

    def close(self, timeout: float = 5.0) -> None:
        self.closed.append((self.dsn, timeout))


class Rig:
    """진짜 _do_switch를 쓰는 두 DB 전환기. 쥐개의 묶음은 _Bundle(닫기 기록만), 시계는 손으로 돌림.
    fail: None · "open"(도착 묶음 열기 예외) · "same"(도착 묶음이 출발과 같은 DB) · "stop_listener" ·
    "start_listener"(웹 함수 예외) · "publish_mode"(발행 예외).
    real_start: 출발 묶음만 진짜 풀(make_pool)로 연다(옛 묶음이 정말 닫히는지 보는 시험)."""

    def __init__(self, start, pool, pool2, conn, conn2, test_db, test_db2, seeded, seeded2,
                 real_start=False):
        self.dsns = {"NORMAL": _dsn(test_db), "TEST": _dsn(test_db2)}
        self.pools = {self.dsns["NORMAL"]: pool, self.dsns["TEST"]: pool2}
        self.conns = {"NORMAL": conn, "TEST": conn2}
        self.admin = seeded["accounts"]["admin"]
        assert seeded2["accounts"]["admin"] == self.admin   # 복제한 두 DB는 계정이 같음(3-5)
        self.closed: list = []
        self.opened: list = []
        self.fail = None
        self.calls: list = []
        self.on: dict[str, Callable] = {}   # 이름 → 기록 뒤에 부를 함수(시험이 끼워 넣음)
        self.listen: list = []
        self.armed: list = []
        self.resynced = True
        self.clock = [1000.0]

        def opener(dsn):
            if self.fail == "open":
                raise psycopg.OperationalError("열기 실패 흉내")
            if self.fail == "same":
                dsn = self.holder.current().bundle.dsn
            if real_start and not self.opened:
                b = DbBundle(dsn, make_pool(dsn), make_pool(dsn))
                self.opened.append(b)
                return b
            b = _Bundle(dsn, self.pools[dsn], self.pools[dsn], self.closed)
            self.opened.append(b)
            return b
        self.holder = DbHolder(self.dsns, opener=opener)
        self.holder.start(start)

        def call(name):
            def fn(*a):
                self.calls.append(name)
                if name in self.on:
                    self.on[name]()
                if self.fail == name:
                    raise (TimeoutError() if name == "stop_listener" else RuntimeError("웹 실패 흉내"))
            return fn
        start_listener = call("start_listener")
        self.ports = SwitchPorts(
            pause_applied=lambda: True,
            wake_run_mode=lambda: None,
            stop_listener=call("stop_listener"),
            start_listener=lambda dsn: (self.listen.append(dsn), start_listener()),
            reset_screens=call("reset_screens"),
            publish_mode=self._publish,
            arm_central=lambda t: (self.calls.append("arm_central"), self.armed.append(t)),
            central_resynced=lambda: bool(self.armed) and self.resynced,
            forget_backoff=call("forget_backoff"),
        )
        self.sw = ModeSwitcher(self.holder, self.ports, clock=lambda: self.clock[0])

    def _publish(self):
        if self.fail == "publish_mode":
            self.calls.append("publish_mode_failed")
            raise RuntimeError("발행 실패 흉내")
        self.calls.append(("publish_mode", self.holder.current().mode))

    @property
    def mode(self):
        return self.holder.current().mode

    def other(self):
        return "TEST" if self.mode == "NORMAL" else "NORMAL"

    def go(self, key=None):
        """지금 모드에서 반대로 전환을 시작하고 ② → ④ (→ ⑥)까지 한 번 step."""
        frm = self.mode
        out = self.sw.begin(self.conns[frm], frm, self.other(), self.admin, key or _key())
        assert isinstance(out, SwitchReply) and out.changed
        self.calls.clear()
        self.sw.step()
        return self.sw.current()


@pytest.fixture
def rig(pool, pool2, conn, conn2, test_db, test_db2, seeded, seeded2):
    made = []

    def make(start="NORMAL", **kw):
        r = Rig(start, pool, pool2, conn, conn2, test_db, test_db2, seeded, seeded2, **kw)
        made.append(r)
        return r
    yield make
    for r in made:   # real_start의 진짜 풀(이미 닫혔으면 아무것도 하지 않음)
        for b in r.opened:
            if not isinstance(b, _Bundle):
                b.close(1.0)


def _session(conn):
    return conn.execute("SELECT epoch, boot_id FROM bridge_session WHERE node = 'fleet'").fetchone()


ORDER = ["stop_listener", "start_listener", "reset_screens", "arm_central", "publish_mode"]


def _order(calls):
    return [c if isinstance(c, str) else c[0] for c in calls if (c if isinstance(c, str) else c[0]) in ORDER]


def test_round_trip_normal_test_normal(rig, log_of):
    r = rig()
    key = _key()
    with log_of(LOGGER, 20) as cap:
        st = r.go(key)
        assert st.phase == CONFIRMING and st.epoch_floor == 1          # 두 DB 줄 없음 → 0 + 1
        assert st.confirm_started_at == 1000.0 and r.armed == [1000.0]
        assert _order(r.calls) == ORDER
        assert ("publish_mode", "TEST") in r.calls                      # 바꾼 뒤 낸다
        assert r.calls.index("forget_backoff") > r.calls.index("stop_listener")
        assert r.listen == [r.dsns["TEST"]]
        assert (r.holder.current().gen, r.mode) == (2, "TEST")
        assert r.sw.view()["phase"] == CONFIRMING and r.sw.view()["cancellable"] is False
        # 도착 DB: 정지 + SERVICE_PAUSE(요청 키, via mode_switch) + 세대 1
        far = r.conns["TEST"]
        assert read_run_mode(far) == "PAUSE"
        assert _actions(far) == [("SERVICE_PAUSE", "LOCAL", key, r.admin,
                                  {"from": "RUN", "to": "PAUSE", "via": "mode_switch",
                                   "switch": {"from": "NORMAL", "to": "TEST"}})]
        assert _session(far) == (1, "")
        r.sw.step()
        assert r.sw.current().phase == CONFIRMING                       # fleet 신호 전
        r.sw.on_mode_switched("TEST", 2)
        r.sw.step()
        assert r.sw.current() is None and not r.sw.is_switching()
    assert any("전환 끝 NORMAL→TEST E=1" in m.getMessage() for m in cap.records)

    # 되돌아오기: 출발(시험) 세대 1, 도착(정상) 줄 없음 → 2
    r.clock[0] = 2000.0
    key2 = _key()
    st = r.go(key2)
    assert st.phase == CONFIRMING and st.epoch_floor == 2 and r.armed[-1] == 2000.0
    assert _order(r.calls) == ORDER and ("publish_mode", "NORMAL") in r.calls
    assert (r.holder.current().gen, r.mode) == (3, "NORMAL")
    assert _session(r.conns["NORMAL"]) == (2, "")
    r.sw.on_mode_switched("NORMAL", 3)
    r.sw.step()
    assert r.sw.current() is None
    # 두 DB 모두 정지(P2), 끝나도 작업 모드는 정지 그대로
    assert read_run_mode(r.conns["NORMAL"]) == "PAUSE" and read_run_mode(r.conns["TEST"]) == "PAUSE"


@pytest.mark.parametrize("far_row", [True, False])
def test_epoch_bumped_to_max_plus_one(rig, far_row):
    r = rig()
    r.conns["NORMAL"].execute(
        "INSERT INTO bridge_session (node, epoch, boot_id) VALUES ('fleet', 7, 'b-old')")
    if far_row:
        r.conns["TEST"].execute(
            "INSERT INTO bridge_session (node, epoch, boot_id) VALUES ('fleet', 3, 'b-far')")
    st = r.go()
    assert st.phase == CONFIRMING and st.epoch_floor == 8
    assert _session(r.conns["TEST"]) == (8, "")
    assert _session(r.conns["NORMAL"]) == (7, "b-old")           # 출발 DB는 그대로


def test_stale_report_after_swap_is_late(rig, seeded, seeded2):
    # (A2 앞부분) 두 DB 모두 세대 5, 같은 운반 건 번호로 시작 → 전환 뒤 옛 세대 보고는 새 DB에서 늦은 보고
    r = rig()
    for c in r.conns.values():
        c.execute("INSERT INTO bridge_session (node, epoch, boot_id) VALUES ('fleet', 5, 'b-same')")
    trip = trip_of(seeded, r.conns["NORMAL"], {"mentos": 1})
    assert trip_of(seeded2, r.conns["TEST"], {"mentos": 1}) == trip
    before = r.conns["TEST"].execute(
        "SELECT status, report_epoch, report_n FROM trip WHERE trip_id = %s", (trip,)).fetchone()
    st = r.go()
    assert st.epoch_floor == 6
    rep = rep_for(trip)(1, "ASSIGNED", epoch=5)
    out = apply_report(r.holder.current().bundle.bridge_pool, rep, D())
    assert (out.accepted, out.result, out.reason) == (True, "LATE_REPORT", "STALE_EPOCH")
    assert r.conns["TEST"].execute(
        "SELECT status, report_epoch, report_n FROM trip WHERE trip_id = %s", (trip,)).fetchone() == before


def test_completion_ignores_old_signals(rig):
    # (Review Focus 3) E 이하 세대 · 다른 모드 · T 전에 받은 신호는 세지 않음
    r = rig()
    st = r.go()
    e, t = st.epoch_floor, st.confirm_started_at
    v = r.sw.version
    r.sw.on_mode_switched("TEST", e)            # 올린 세대와 같음(앞 전환의 늦은 신호)
    r.sw.on_mode_switched("TEST", e - 1)
    r.sw.on_mode_switched("NORMAL", e + 1)      # 다른 모드
    r.clock[0] = t - 0.5
    r.sw.on_mode_switched("TEST", e + 1)        # T 전
    r.clock[0] = t + 1
    assert r.sw.current().fleet_done is False and r.sw.version == v
    r.sw.step()
    assert r.sw.current().phase == CONFIRMING
    r.sw.on_mode_switched("TEST", e + 1)
    assert r.sw.current().fleet_done is True and r.sw.version == v + 1
    r.sw.on_mode_switched("TEST", e + 1)        # 같은 신호를 다시 받아도 그대로
    assert r.sw.version == v + 1
    r.sw.step()
    assert r.sw.current() is None
    r.sw.on_mode_switched("TEST", e + 2)        # 전환이 없을 때는 아무것도 하지 않음
    assert r.sw.current() is None


def test_missing_after_60s(rig):
    r = rig()
    r.resynced = False
    st = r.go()
    t = st.confirm_started_at
    v = r.sw.version
    r.clock[0] = t + 59
    r.sw.step()
    assert r.sw.current().missing == () and r.sw.version == v
    r.clock[0] = t + 60
    r.sw.step()
    assert r.sw.current().missing == ("central", "fleet") and r.sw.version == v + 1
    assert r.sw.view()["missing"] == ["central", "fleet"]
    r.sw.step()
    assert r.sw.version == v + 1                 # 바뀐 것이 없으면 그대로
    r.resynced = True
    r.sw.step()
    assert r.sw.current().missing == ("fleet",) and r.sw.version == v + 2
    r.sw.on_mode_switched("TEST", st.epoch_floor + 1)
    r.sw.step()
    assert r.sw.current() is None


def _drop_run_state(r):
    r.conns["TEST"].execute("DELETE FROM run_state")


@pytest.mark.parametrize("how", ["open", "same", "run_state", "stop_listener", "start_listener",
                                 "publish_mode"])
def test_switch_failure_stays_and_marks_bridge(rig, how, log_of):
    # (Review Focus 2) ④ 어느 자리든 예외 → SWITCHING에 머묾, missing ["bridge"], /system/mode 안 냄
    r = rig()
    if how == "run_state":
        _drop_run_state(r)
    else:
        r.fail = how
    frm_bundle = r.holder.current().bundle
    with log_of(LOGGER, 40) as cap:
        st = r.go()
    assert st.phase == SWITCHING and st.missing == ("bridge",)
    assert r.sw.view()["missing"] == ["bridge"] and r.sw.view()["cancellable"] is False
    assert r.sw.is_switching()
    assert not any(isinstance(c, tuple) and c[0] == "publish_mode" for c in r.calls)
    if how == "publish_mode":       # ⑥까지 갔다가 발행에서 실패: T는 이미 넘겼음
        assert r.calls[-1] == "publish_mode_failed" and r.armed == [1000.0]
        assert st.epoch_floor == 1
    else:
        assert r.armed == []
    assert any(rec.levelname == "ERROR" for rec in cap.records)
    swapped = how in ("start_listener", "publish_mode")
    assert (r.holder.current().gen, r.mode) == ((2, "TEST") if swapped else (1, "NORMAL"))
    if how == "open":
        assert r.closed == [] and r.holder.current().bundle is frm_bundle
    elif not swapped:
        assert r.closed == [(r.opened[-1].dsn, OLD_BUNDLE_DRAIN_SEC)]   # 바꾸기 전: 새 묶음을 닫음
        assert r.holder.current().bundle is frm_bundle
    else:
        deadline = time.monotonic() + OLD_BUNDLE_DRAIN_SEC + 5  # 바꾼 뒤: 옛 묶음을 기다렸다 닫음
        while not r.closed and time.monotonic() < deadline:
            time.sleep(0.02)
        assert r.closed == [(frm_bundle.dsn, OLD_BUNDLE_DRAIN_SEC)]
    # 취소는 받지 않음
    out = r.sw.cancel(r.admin, _key())
    assert isinstance(out, PlaceError) and (out.status, out.code) == (409, "NOT_CANCELLABLE")
    # (Ruling F13) 실패 상태에서 step은 ④를 다시 하지 않음
    n_open, n_calls, v = len(r.opened), len(r.calls), r.sw.version
    r.clock[0] += 120
    r.sw.step()
    r.sw.step()
    assert (len(r.opened), len(r.calls), r.sw.version) == (n_open, n_calls, v)
    assert r.sw.current().phase == SWITCHING and r.sw.current().missing == ("bridge",)
    # (Ruling F13) 그 상태에서 [작업 시작]은 409 MODE_SWITCHING, 정지는 받음
    c = r.conns[r.mode]
    run = set_run_mode(c, "RUN", r.admin, _key(), switching=r.sw.is_switching)
    assert isinstance(run, PlaceError) and (run.status, run.code) == (409, "MODE_SWITCHING")
    assert not isinstance(set_run_mode(c, "PAUSE", r.admin, _key(), switching=r.sw.is_switching),
                          PlaceError)


def test_old_bundle_closed_after_drain(rig):
    r = rig()
    old = r.holder.current().bundle
    t0 = time.monotonic()
    r.go()
    time.sleep(0.5)
    assert r.closed == []                       # 기다리는 동안은 닫지 않음
    deadline = time.monotonic() + OLD_BUNDLE_DRAIN_SEC + 5
    while not r.closed and time.monotonic() < deadline:
        time.sleep(0.02)
    assert r.closed == [(old.dsn, OLD_BUNDLE_DRAIN_SEC)] and OLD_BUNDLE_DRAIN_SEC == 5.0
    assert time.monotonic() - t0 >= OLD_BUNDLE_DRAIN_SEC


def test_old_pool_still_lends_during_drain(rig):
    # 진짜 풀: 바꾼 직후에도 옛 묶음에서 연결을 빌려 출발 DB에 쓸 수 있고(늦은 답 · 요청), 기다린 뒤에야 닫힘.
    # psycopg_pool의 close(timeout)는 부르는 즉시 빌리기를 막으므로 기다림은 닫기 전에 해야 한다
    r = rig(real_start=True)
    old = r.holder.current().bundle
    assert not isinstance(old, _Bundle)
    t0 = time.monotonic()
    r.go()
    assert r.mode == "TEST" and r.sw.current().phase == CONFIRMING
    for p in (old.bridge_pool, old.web_pool):
        assert p.closed is False
        with p.connection(timeout=1.0) as c:
            assert c.execute("SELECT current_database()").fetchone() == r.conns["NORMAL"].execute(
                "SELECT current_database()").fetchone()   # 출발(정상) DB
    time.sleep(2.0)
    with old.bridge_pool.connection(timeout=1.0) as c:     # 2초 뒤(fleet 응답 한도)에도 빌림
        c.execute("SELECT 1")
    deadline = time.monotonic() + OLD_BUNDLE_DRAIN_SEC + 5
    while not old.bridge_pool.closed and time.monotonic() < deadline:
        time.sleep(0.05)
    assert old.bridge_pool.closed and old.web_pool.closed
    assert time.monotonic() - t0 >= OLD_BUNDLE_DRAIN_SEC


def test_estop_during_switch_no_dup_rows(rig, conn, conn2, seeded):
    r = rig()                                          # NORMAL(conn) → TEST(conn2), 두 DB 모두 seed RUN
    admin = seeded["accounts"]["admin"]
    view = EStopView(True, "ADMIN", (300, 0))

    def tick(snap):                                    # RunModeSender._tick의 정지 기록과 같음(새 연결, 자기 트랜잭션)
        with snap.bundle.bridge_pool.connection() as c:
            record_estop(c, view)
    tick(r.holder.current())                           # 출발 DB에 정지 기록
    with r.holder.current().bundle.bridge_pool.connection() as c:   # 출발 DB에 해제 접수(답은 바꾼 뒤에 옴)
        rel = place_command(c, AdminCommandIn("estop_release", _key(), admin, ""), estop=lambda: view)
    grabbed, swapped, done = threading.Event(), threading.Event(), []

    def gap_tick():                                    # 바꾸기 직전에 옛 묶음을 잡은 틱
        snap = r.holder.current()
        grabbed.set()
        swapped.wait(5)
        tick(snap)                                     # 바꾼 뒤에 옛 DB에 씀
        with snap.bundle.bridge_pool.connection() as c:
            done.append(record_reply(c, rel.request_id, True, "", ""))   # 옛 DB에 늦은 해제 답
    gap = threading.Thread(target=gap_tick)
    r.on["stop_listener"] = lambda: (gap.start(), grabbed.wait(5))
    r.go()                                             # ① 정지(이미 PAUSE라 줄 없음) → ④ 도착 DB 정지 → 바꿈
    tick(r.holder.current())                           # 바꾼 뒤 틱: 도착 DB
    swapped.set()
    gap.join(5)
    assert not gap.is_alive() and len(done) == 1       # 교착 없음, 옛 DB 답 기록됨

    def rows(c, action, via=None):
        q = "select count(*) from admin_action where action=%s" + (" and payload->>'via'=%s" if via else "")
        return c.execute(q, (action, via) if via else (action,)).fetchone()[0]
    # 출발 DB: 정지 기록이 먼저 PAUSE를 써서 ①의 via=mode_switch 줄은 없음. 옛 묶음 틱은 줄을 겹치지 않음
    assert (rows(conn, "ESTOP"), rows(conn, "SERVICE_PAUSE", "estop"),
            rows(conn, "SERVICE_PAUSE", "mode_switch")) == (1, 1, 0)
    assert conn.execute("select result, final_result from admin_action where request_id=%s",
                        (rel.request_id,)).fetchone() == ("ACCEPTED", "ACCEPTED")
    # 도착 DB: ④가 먼저 PAUSE(via=mode_switch)를 커밋한 뒤 틱 → ESTOP 줄 하나, via=estop 줄 없음, 해제 줄 없음
    assert (rows(conn2, "ESTOP"), rows(conn2, "SERVICE_PAUSE", "mode_switch"),
            rows(conn2, "SERVICE_PAUSE", "estop")) == (1, 1, 0)
    assert rows(conn2, "ESTOP_RELEASE") == 0 and read_run_mode(conn2) == "PAUSE"
