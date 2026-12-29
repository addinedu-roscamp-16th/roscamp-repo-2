# ---- 시험 DB 확인 도구: DB 없이 연결 함수를 바꿔 끼워 시험 ----
import psycopg
import pytest

from service_bridge.tools import check_db


class _Conn:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql):
        assert sql == "select 1"


def _connects(*outcomes):
    """차례대로 오류를 던지거나(예외 객체) 붙는(None) 가짜 connect"""
    calls = list(outcomes)

    def connect(dsn, connect_timeout):
        outcome = calls.pop(0)
        if outcome is not None:
            raise outcome
        return _Conn()
    return connect, calls


class _Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


REFUSED = psycopg.OperationalError(
    'connection failed: connection to server at "127.0.0.1", port 55432 failed: '
    'FATAL:  database "ifp_test" does not exist')
STARTING = psycopg.OperationalError("connection failed: FATAL:  the database system is starting up")
NO_SERVER = psycopg.OperationalError(
    "connection failed: Connection refused\n\tIs the server running on that host?")


def run(connect, wait=15.0):
    clock = _Clock()
    return check_db.check("service=x", wait, connect=connect, clock=clock, sleep=clock.sleep), clock


def test_a_reachable_db_passes():
    connect, _ = _connects(None)
    (result, _) = run(connect)
    assert result == (True, False, "")


def test_a_missing_db_fails_at_once_without_waiting():
    connect, left = _connects(REFUSED, None)
    (ok, refused, error), clock = run(connect)
    assert (ok, refused) == (False, True)
    assert "does not exist" in error
    assert clock.t == 0.0 and left == [None], "서버가 답한 거절은 다시 해 보지 않는다"


def test_a_starting_server_is_retried_until_it_answers():
    connect, left = _connects(NO_SERVER, STARTING, None)
    (result, clock) = run(connect)
    assert result == (True, False, "")
    assert clock.t == 2.0 and left == []


def test_no_server_gives_up_after_the_wait():
    connect, _ = _connects(*[NO_SERVER] * 10)
    (ok, refused, error), clock = run(connect, wait=3.0)
    assert (ok, refused) == (False, False)
    assert "Is the server running" in error and "\n" not in error
    assert clock.t == 3.0


@pytest.mark.parametrize("outcome, hint, code", [
    (None, None, 0),
    (REFUSED, check_db.HINT_SETUP, 1),
    (NO_SERVER, check_db.HINT_SERVER, 1),
])
def test_main_prints_what_to_do(monkeypatch, capsys, outcome, hint, code):
    monkeypatch.setenv("IPONIC_DB_DSN", "service=x")
    monkeypatch.setattr(check_db.psycopg, "connect", _connects(outcome)[0])
    assert check_db.main(["--wait", "0"]) == code
    err = capsys.readouterr().err
    assert (hint in err) if hint else err == ""
