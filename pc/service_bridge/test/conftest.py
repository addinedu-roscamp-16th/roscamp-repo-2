"""브리지 시험 틀: 틀 DB를 한 번 만들고 시험마다 새 DB를 복사한다 (design/db 시험과 같은 방식)."""
import contextlib
import json
import logging
import os
import pathlib
import sys
import uuid

import psycopg
import pytest

# rclpy 시험은 이 컴퓨터 안에서만 찾는다 (개인 도메인은 시험마다 rclpy.init에서 줌)
os.environ["ROS_AUTOMATIC_DISCOVERY_RANGE"] = "LOCALHOST"

ROOT = pathlib.Path(__file__).resolve().parents[1]
REPO = ROOT.parents[1]
DB_DIR = REPO / "design" / "db"
sys.path.insert(0, str(ROOT))

from service_bridge.core.db import make_pool  # noqa: E402
from service_bridge.tools.seed import seed  # noqa: E402

DSN = os.environ.get("IFP_PG_DSN")
if not DSN:
    # conftest를 읽는 중이라 pytest.exit는 종료 코드 4가 됨. 안내만 찍고 코드 2로 끝낸다
    sys.stderr.write("IFP_PG_DSN이 없습니다. tools/db/setup_db_secrets.sh 뒤 IFP_PG_DSN=service=ifp_test_admin\n")
    raise SystemExit(2)
TEMPLATE = "sb_tmpl"


def _dsn(dbname: str) -> str:
    return psycopg.conninfo.make_conninfo(DSN, dbname=dbname)


@pytest.fixture(scope="session")
def template_db() -> str:
    with psycopg.connect(DSN, autocommit=True) as c:
        c.execute(f"DROP DATABASE IF EXISTS {TEMPLATE} WITH (FORCE)")
        c.execute(f"CREATE DATABASE {TEMPLATE}")
    with psycopg.connect(_dsn(TEMPLATE), autocommit=True) as c:
        for name in ("order_db.sql", "order_db_extra.sql"):
            c.execute((DB_DIR / name).read_text(encoding="utf-8"))
    return TEMPLATE


def _copy_db(template_db):
    name = f"t_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(DSN, autocommit=True) as c:
        c.execute(f"CREATE DATABASE {name} TEMPLATE {template_db}")
    yield name
    with psycopg.connect(DSN, autocommit=True) as c:
        c.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


@pytest.fixture
def test_db(template_db):
    yield from _copy_db(template_db)


@pytest.fixture
def test_db2(template_db):
    """둘째 시험 DB(같은 틀에서 따로 복사). 모드별 DB 두 개를 흉내 낸다 (TM-04)."""
    yield from _copy_db(template_db)


@pytest.fixture
def pool(test_db):
    p = make_pool(_dsn(test_db))
    yield p
    p.close()


@pytest.fixture
def pool2(test_db2):
    p = make_pool(_dsn(test_db2))
    yield p
    p.close()


@pytest.fixture
def conn2(test_db2):
    with psycopg.connect(_dsn(test_db2), autocommit=True) as c:
        yield c


@pytest.fixture
def conn(test_db):
    with psycopg.connect(_dsn(test_db), autocommit=True) as c:
        yield c


@pytest.fixture
def conn_factory(test_db):
    """같은 시험 DB에 연결을 더 연다(autocommit). 시험이 끝나면 모두 닫는다."""
    opened = []

    def make() -> psycopg.Connection:
        c = psycopg.connect(_dsn(test_db), autocommit=True)
        opened.append(c)
        return c
    yield make
    for c in opened:
        c.close()


@pytest.fixture
def seeded(conn):
    """USER 계정 하나와 시험 상품 다섯 개(재고 20, seed.PRODUCTS). setup_db와 같은 seed."""
    return seed(conn)


@pytest.fixture
def log_of(caplog):
    """로거 하나의 기록을 환경과 상관없이 한 번씩 caplog에 모은다.

    ROS를 불러온 환경에서는 service_bridge 로거의 propagate가 꺼져 caplog가 기록을 못 받고,
    아닌 환경에서 핸들러를 로거에 직접 달면 위로도 전해져 같은 기록이 두 번 잡힌다.
    그래서 잡는 동안만 핸들러를 직접 달고 propagate를 끈다.

    잡기 시작할 때 caplog를 비운다. caplog는 시험 하나가 도는 동안의 기록을 모두 모으므로,
    비우지 않으면 `with log_of(...)` 앞에서 낸 기록도 결과에 섞인다. 예: test_web의 request_line
    시험은 잡기 전에 `_held()`로 `POST /api/orders`를 보내는데, ROS CI(ros 작업)에서는 그 요청 줄이
    caplog에 먼저 쌓여 `line, = _http_lines(cap)`가 두 줄을 받고 실패했다(PR #109 · #111).
    """
    @contextlib.contextmanager
    def capture(name: str, level: int):
        log = logging.getLogger(name)
        old_propagate, old_level = log.propagate, log.level
        log.addHandler(caplog.handler)
        log.propagate = False
        log.setLevel(level)
        # 이 시험에서 앞서 쌓인 기록을 지운다. 이 뒤로 caplog.records에는 잡는 동안의 기록만 남는다.
        # 실패 보고의 "Captured log call"은 pytest가 따로 모으므로 지운 기록도 그대로 나온다
        caplog.clear()
        try:
            yield caplog
        finally:
            log.removeHandler(caplog.handler)
            log.propagate = old_propagate
            log.setLevel(old_level)
    return capture


@pytest.fixture(autouse=True)
def bridge_log_dir(tmp_path, monkeypatch):
    """브리지 로그 파일은 시험마다 임시 폴더에 쓴다 (~/iponic_logs/bridge를 어지럽히지 않게).
    끝나면 로그 설정과 관련 로거 상태를 되돌려 다음 시험이 새 파일을 쓰게 한다."""
    from service_bridge import logging_setup
    d = tmp_path / "bridge_logs"
    monkeypatch.setenv(logging_setup.ENV_DIR, str(d))
    names = ("service_bridge", "uvicorn.error", "uvicorn.access", "psycopg")
    saved = {n: (logging.getLogger(n).level, logging.getLogger(n).propagate,
                 logging.getLogger(n).disabled) for n in names}
    yield d
    logging_setup._reset_for_tests()
    for n, (level, propagate, disabled) in saved.items():
        lg = logging.getLogger(n)
        lg.setLevel(level)
        lg.propagate = propagate
        lg.disabled = disabled


@pytest.fixture(autouse=True)
def comm_dir(tmp_path, monkeypatch):
    """통신 로그는 시험마다 임시 폴더에 쓴다 (~/iponic_logs/comm을 어지럽히지 않게).
    CommLog는 만들 때 DEFAULT_DIR을 읽으므로 노드를 만들기 전에 바꿔 둔다."""
    from fleet_core.common import comm_log
    d = str(tmp_path / "comm")
    monkeypatch.setattr(comm_log, "DEFAULT_DIR", d)
    return d


def comm_lines(comm_dir) -> list[dict]:
    """comm_dir 안 모든 jsonl의 호출 줄 (머리 줄 제외)."""
    out = []
    for f in sorted(pathlib.Path(comm_dir).glob("*.jsonl")):
        for raw in f.read_text(encoding="utf-8").splitlines():
            line = json.loads(raw)
            if line.get("kind") != "header":
                out.append(line)
    return out


def revived_hold(conn, trip_id: str, held_from: str, placed: int, reason: str = "FLEET_RESTART",
                 number: tuple[int, int] = (1, 3)) -> None:
    """이미 만든 운반 건을 로봇에서 떨어진 보류로 만든다(fleet 세션 epoch 2, 이력 held_from → HELD).

    number=(1, 3)이면 옛 번호라 revived, (2, 1)이면 되살린 것이 아님(ROBOT_FAULT 사유로만 떨어짐).
    """
    conn.execute("INSERT INTO bridge_session (node, epoch, boot_id) VALUES ('fleet', 2, 'b') "
                 "ON CONFLICT (node) DO UPDATE SET epoch = 2, boot_id = 'b'")
    conn.execute("UPDATE trip SET status = 'HELD', robot_id = 'pode2', report_epoch = %s, "
                 "report_n = %s WHERE trip_id = %s", (*number, trip_id))
    order_id = conn.execute("SELECT order_id FROM trip WHERE trip_id = %s", (trip_id,)).fetchone()[0]
    conn.execute("INSERT INTO status_history (order_id, trip_id, from_status, to_status, reason, "
                 "actor) VALUES (%s, %s, %s, 'HELD', %s, 'SYSTEM')",
                 (order_id, trip_id, held_from, reason))
    conn.execute("UPDATE trip_item SET qty_ordered = GREATEST(qty_ordered, %s), qty_placed = %s "
                 "WHERE trip_id = %s", (placed, placed, trip_id))


def admin_action_count(conn, action: str, via: str | None = None) -> int:
    """admin_action에서 action(과 payload의 via) 줄 수. 비상정지 · 작업 모드 시험이 함께 씀."""
    sql = "select count(*) from admin_action where action = %s"
    args = [action]
    if via:
        sql += " and payload->>'via' = %s"
        args.append(via)
    return conn.execute(sql, args).fetchone()[0]
