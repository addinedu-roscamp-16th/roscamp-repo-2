"""브리지 Python 로그 설정 (C-3): stderr + 날짜별 파일. rclpy를 쓰지 않는다(ROS 없는 pytest에서도 돎).

형식: `2026-12-17 19:43:02.123 [INFO] [service_bridge.x] 내용`.
파일 `<폴더>/bridge.log`, 자정에 교체하고 지난 파일은 `bridge.log.YYYY-MM-DD`로 14개 보관한다.
폴더는 인자 > 환경 변수 `IPONIC_BRIDGE_LOG_DIR` > `~/iponic_logs/bridge` 순서로 고른다.
"""
import logging
import logging.handlers
import os
import sys

ENV_DIR = "IPONIC_BRIDGE_LOG_DIR"
DEFAULT_DIR = "~/iponic_logs/bridge"
LOG_NAME = "bridge.log"
BACKUP_COUNT = 14
FORMAT = "%(asctime)s.%(msecs)03d [%(levelname)s] [%(name)s] %(message)s"
DATEFMT = "%Y-%m-%d %H:%M:%S"
# 로거와 파일에 남길 가장 낮은 단계. psycopg는 DB 연결 끊김 · 재연결 경고만(INFO는 연결마다 나와 많음,
# 검토 12-18 경미 2)
LOGGER_LEVELS = {"service_bridge": logging.INFO, "uvicorn.error": logging.INFO, "psycopg": logging.WARNING}
LOGGER_NAMES = tuple(LOGGER_LEVELS)

# 핸들러는 모듈에 한 객체씩. 파일 핸들러가 로거마다 따로면 자정 교체 뒤 한쪽이 옛 파일에 계속 쓴다
_stderr_handler: logging.Handler | None = None
_file_handler: logging.Handler | None = None
_warned = False


def _warn(msg: str) -> None:
    sys.stderr.write(f"[WARNING] 브리지 로그 파일을 쓰지 못함, stderr로만 남김: {msg}\n")


def _make_file_handler(log_dir: str) -> logging.Handler | None:
    global _warned
    try:
        d = os.path.expanduser(log_dir)
        os.makedirs(d, exist_ok=True)
        h = logging.handlers.TimedRotatingFileHandler(
            os.path.join(d, LOG_NAME), when="midnight", backupCount=BACKUP_COUNT,
            encoding="utf-8")
    except OSError as e:
        if not _warned:
            _warned = True
            _warn(repr(e))
        return None
    h.setFormatter(logging.Formatter(FORMAT, DATEFMT))
    h._bridge_file_handler = True
    return h


def setup_logging(log_dir: str | None = None) -> None:
    """`service_bridge` · `uvicorn.error`는 INFO, `psycopg`는 WARNING부터 stderr와 파일에 내보낸다(여러 번 불려도
    핸들러는 하나씩)."""
    global _stderr_handler, _file_handler
    if _stderr_handler is None:
        h = logging.StreamHandler()
        h.setFormatter(logging.Formatter(FORMAT, DATEFMT))
        h._bridge_handler = True
        _stderr_handler = h
    if _file_handler is None and not _warned:
        _file_handler = _make_file_handler(
            log_dir or os.environ.get(ENV_DIR) or DEFAULT_DIR)
    for name in LOGGER_NAMES:
        lg = logging.getLogger(name)
        lg.setLevel(LOGGER_LEVELS[name])
        lg.propagate = False
        for h in (_stderr_handler, _file_handler):
            if h is not None and h not in lg.handlers:
                lg.addHandler(h)


def _reset_for_tests() -> None:
    """표시 핸들러를 두 로거에서 떼고 닫는다. 모듈 상태도 비운다 (시험 정리용)."""
    global _stderr_handler, _file_handler, _warned
    for name in LOGGER_NAMES:
        lg = logging.getLogger(name)
        for h in list(lg.handlers):
            if getattr(h, "_bridge_handler", False) or getattr(h, "_bridge_file_handler", False):
                lg.removeHandler(h)
                h.close()
    for h in (_stderr_handler, _file_handler):
        if h is not None:
            h.close()
    _stderr_handler = _file_handler = None
    _warned = False
