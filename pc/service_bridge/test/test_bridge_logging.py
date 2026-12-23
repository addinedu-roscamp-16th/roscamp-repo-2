"""브리지 로그 설정 (C-3): 시각 · 이름 형식, 파일 하나를 두 로거가 공유, 날짜 교체. ROS 없이 돈다."""
import logging
import logging.handlers
import re

import uvicorn
from fastapi import FastAPI
from service_bridge.logging_setup import setup_logging


def _flush():
    for h in logging.getLogger("service_bridge").handlers:
        if isinstance(h, logging.FileHandler):
            h.flush()


def _child(monkeypatch, name):
    """service_bridge 아래 자식 로거를 운영과 같이 부모 핸들러로 전달되게 해서 돌려준다.

    ROS를 불러온 환경에서는 pytest가 launch_testing 플러그인을 먼저 읽고, 그것이 부르는
    launch.logging이 기본 로거 클래스를 LaunchLogger(propagate=False)로 바꾼다. 그러면 시험에서
    새로 만든 자식 로거의 기록이 service_bridge 로거의 핸들러에 닿지 않아 파일이 비어 있게 된다.
    운영(service_bridge.main)은 launch를 읽지 않아 자식이 그대로 전달되므로, 시험에서도 맞춘다.
    """
    lg = logging.getLogger(name)
    monkeypatch.setattr(lg, "propagate", True)
    return lg


def _marked(name, attr):
    return [h for h in logging.getLogger(name).handlers if getattr(h, attr, False)]


def test_file_line_has_ms_and_name(tmp_path, monkeypatch):
    setup_logging(str(tmp_path))
    _child(monkeypatch, "service_bridge.x").info("hello")
    _flush()
    line = (tmp_path / "bridge.log").read_text().splitlines()[-1]
    assert re.fullmatch(
        r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3} \[INFO\] \[service_bridge\.x\] hello", line)


def test_twice_adds_each_handler_once(tmp_path):
    setup_logging(str(tmp_path))
    setup_logging(str(tmp_path))
    assert len(_marked("service_bridge", "_bridge_handler")) == 1
    assert len(_marked("service_bridge", "_bridge_file_handler")) == 1


def test_both_loggers_share_one_file_handler(tmp_path):
    setup_logging(str(tmp_path))
    a, = _marked("service_bridge", "_bridge_file_handler")
    b, = _marked("uvicorn.error", "_bridge_file_handler")
    assert a is b
    c, = _marked("service_bridge", "_bridge_handler")
    d, = _marked("uvicorn.error", "_bridge_handler")
    assert c is d
    for name in ("service_bridge", "uvicorn.error"):
        lg = logging.getLogger(name)
        assert lg.level == logging.INFO and lg.propagate is False


def test_env_dir_is_used(tmp_path, monkeypatch):
    d = tmp_path / "envdir"
    monkeypatch.setenv("IPONIC_BRIDGE_LOG_DIR", str(d))
    setup_logging()
    _child(monkeypatch, "service_bridge.x").info("env")
    _flush()
    assert "env" in (d / "bridge.log").read_text()


def test_bad_dir_warns_once_and_keeps_stderr(tmp_path, capsys):
    bad = tmp_path / "afile"
    bad.write_text("x")
    setup_logging(str(bad))
    setup_logging(str(bad))
    err = capsys.readouterr().err
    assert len([ln for ln in err.splitlines() if "로그 파일" in ln]) == 1
    assert _marked("service_bridge", "_bridge_file_handler") == []
    assert len(_marked("service_bridge", "_bridge_handler")) == 1


def test_uvicorn_error_goes_to_file(tmp_path):
    setup_logging(str(tmp_path))
    logging.getLogger("uvicorn.error").info("from uvicorn")
    _flush()
    assert "[uvicorn.error] from uvicorn" in (tmp_path / "bridge.log").read_text()


def test_db_driver_warnings_go_to_file(tmp_path, monkeypatch):
    """검토 12-18 경미 2: DB 연결 끊김 · 재연결 경고(psycopg.pool)도 bridge.log에 남는다. INFO는 남기지 않는다."""
    setup_logging(str(tmp_path))
    pool_log = _child(monkeypatch, "psycopg.pool")
    pool_log.warning("connection lost")
    pool_log.info("connection added")
    _flush()
    text = (tmp_path / "bridge.log").read_text()
    assert "[WARNING] [psycopg.pool] connection lost" in text
    assert "connection added" not in text


def test_uvicorn_config_keeps_file_handler(tmp_path):
    setup_logging(str(tmp_path))
    uvicorn.Config(FastAPI(), log_config=None, access_log=False)
    assert any(getattr(h, "_bridge_file_handler", False)
               for h in logging.getLogger("uvicorn.error").handlers)


def test_rotation_settings(tmp_path):
    setup_logging(str(tmp_path))
    h, = _marked("service_bridge", "_bridge_file_handler")
    assert isinstance(h, logging.handlers.TimedRotatingFileHandler)
    assert h.when == "MIDNIGHT" and h.backupCount == 14


def test_log_file_is_a_directory_warns_once(tmp_path, capsys):
    (tmp_path / "bridge.log").mkdir()
    setup_logging(str(tmp_path))
    setup_logging(str(tmp_path))
    err = capsys.readouterr().err
    assert len([ln for ln in err.splitlines() if "로그 파일" in ln]) == 1
    assert _marked("service_bridge", "_bridge_file_handler") == []
    assert _marked("uvicorn.error", "_bridge_file_handler") == []


def test_log_of_sees_only_records_made_while_capturing(caplog, log_of):
    """log_of는 잡기 시작한 뒤의 기록만 돌려준다(PR #111).

    ROS CI에서 test_web의 request_line 시험이 잡기 전에 보낸 `POST /api/orders` 줄까지 받아
    두 줄이 되며 실패했다(PR #109). 그 상황을 환경과 상관없이 만든다: 잡기 전에 caplog에
    기록 하나를 먼저 쌓고, 잡는 동안 낸 기록 하나만 돌아오는지 본다.
    """
    # 루트 로거 WARNING은 service_bridge 로거의 propagate 설정(ROS 여부로 다름)과 상관없이
    # caplog에 쌓인다. 그래서 "잡기 전 기록"을 어느 환경에서나 같게 만들 수 있다
    logging.getLogger().warning("before")
    assert [r.getMessage() for r in caplog.records] == ["before"]  # 전제: 먼저 쌓였음
    with log_of("service_bridge.http", logging.INFO) as cap:
        logging.getLogger("service_bridge.http").info("during")
    # 고치기 전에는 ["before", "during"]이 되어 실패했다
    assert [r.getMessage() for r in cap.records] == ["during"]
