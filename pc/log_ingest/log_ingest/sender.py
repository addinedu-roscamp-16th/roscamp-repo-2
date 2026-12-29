"""보내는 도구 (CL-12 설계 4-6). comm_log jsonl을 따라가며 묶음으로 POST한다.

ROS · fastapi · psycopg · uvicorn에 기대지 않는다(fleet PC에는 apt 패키지만 있음).
실행: python3 -m log_ingest.sender --config <파일> [--once] [--from-start]
종료 코드: 0 정상, 1 --once에서 못 보낸 묶음이 남음, 2 설정 · 상태 · 잠금 오류.
토큰과 Authorization 머리는 로그에 남기지 않는다.
"""
import argparse
import fcntl
import hashlib
import http.client
import json
import logging
import os
import sys
import time
import tomllib
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, NamedTuple, Optional, Tuple

from log_ingest.keys import load_private_key
from log_ingest.lines import MAX_BODY, MAX_LINE, MAX_LINES
from log_ingest.token import make_token

log = logging.getLogger("log_ingest.sender")

Send = Callable[[bytes, str], Tuple[int, Optional[dict]]]

DEFAULT_PRIVATE_KEY = "~/.config/iponic/log_ingest/sender_key.pem"
DEFAULT_COMM_DIR = "~/iponic_logs/comm"
DEFAULT_STATE_FILE = "~/.local/state/iponic/log_ingest_sender.json"
MAX_DELAY_S = 60.0
HEAD_READ = 65536


@dataclass
class SenderConfig:
    server_url: str
    sub: str
    private_key: Path
    comm_log_dir: Path
    state_file: Path
    interval_s: float = 5.0
    pause_after_failures: int = 5
    pause_s: float = 300.0
    since: Optional[datetime] = None
    until: Optional[datetime] = None


def _aware(value, name: str) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            raise ValueError(f"{name}: ISO 8601 시각이 아님") from None
    if not isinstance(value, datetime):
        raise ValueError(f"{name}: 시각이 아님")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name}: 시간대(오프셋)가 필요함")
    return value


def load_sender_config(path: Path) -> SenderConfig:
    with open(path, "rb") as f:
        t = tomllib.load(f)
    for k in ("server_url", "sub"):
        if not isinstance(t.get(k), str) or not t[k]:
            raise ValueError(f"설정에 {k}가 없음")
    return SenderConfig(
        server_url=t["server_url"].rstrip("/"),
        sub=t["sub"],
        private_key=Path(t.get("private_key", DEFAULT_PRIVATE_KEY)).expanduser(),
        comm_log_dir=Path(t.get("comm_log_dir", DEFAULT_COMM_DIR)).expanduser(),
        state_file=Path(t.get("state_file", DEFAULT_STATE_FILE)).expanduser(),
        interval_s=float(t.get("interval_s", 5.0)),
        pause_after_failures=int(t.get("pause_after_failures", 5)),
        pause_s=float(t.get("pause_s", 300.0)),
        since=_aware(t.get("since"), "since"),
        until=_aware(t.get("until"), "until"))


# ---- 상태 파일 ----
class StateError(Exception):
    pass


def _entry_ok(e) -> bool:
    return (isinstance(e, dict) and isinstance(e.get("head"), str)
            and all(isinstance(e.get(k), int) and not isinstance(e.get(k), bool)
                    for k in ("dev", "ino", "offset")) and e["offset"] >= 0)


class State:
    def __init__(self, path: Path, initialized: bool = False,
                 files: Optional[Dict[str, dict]] = None):
        self.path = Path(path)
        self.initialized = initialized
        self.files: Dict[str, dict] = files if files is not None else {}
        self.last_failure = ""      # 계속 모드가 WARN에 적을 마지막 실패 사유
        self.quiet = False          # 쉬는 중이면 같은 실패를 다시 적지 않음(DEBUG)

    @classmethod
    def load(cls, path: Path) -> "State":
        path = Path(path)
        if not path.exists():
            return cls(path)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise StateError(f"상태 파일을 읽을 수 없음: {path} ({type(e).__name__})") from None
        if (not isinstance(data, dict) or not isinstance(data.get("initialized"), bool)
                or not isinstance(data.get("files"), dict)
                or not all(isinstance(k, str) and _entry_ok(v)
                           for k, v in data["files"].items())):
            raise StateError(f"상태 파일 모양이 틀림: {path}")
        return cls(path, data["initialized"], data["files"])

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        payload = json.dumps({"initialized": self.initialized, "files": self.files},
                             ensure_ascii=False, indent=1)
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)
        dfd = os.open(self.path.parent, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)


# ---- 보내기 ----
def http_send(server_url: str, timeout_s: float = 10.0) -> Send:
    url = server_url.rstrip("/") + "/v1/comm_log"
    # 환경 변수의 프록시를 따르지 않는다(토큰과 본문이 프록시로 새지 않게)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def send(body: bytes, token: str) -> Tuple[int, Optional[dict]]:
        req = urllib.request.Request(url, data=body, method="POST", headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/x-ndjson"})
        try:
            with opener.open(req, timeout=timeout_s) as r:
                status, raw = r.status, r.read()
        except urllib.error.HTTPError as e:
            status, raw = e.code, e.read()
        except (urllib.error.URLError, OSError, http.client.HTTPException,
                ValueError):                         # 시간 초과 · 연결 거부 · 끊긴 응답 포함
            return 0, None
        try:
            js = json.loads(raw)
        except ValueError:
            return status, None
        return status, js if isinstance(js, dict) else None

    return send


def next_delay(cfg: SenderConfig, failures: int) -> float:
    if failures <= 0:
        return cfg.interval_s
    if failures >= cfg.pause_after_failures:
        return cfg.pause_s
    return min(cfg.interval_s * 2 ** failures, MAX_DELAY_S)


# ---- 줄 읽기 ----
class _Line(NamedTuple):
    start: int
    end: int
    data: bytes


def _head_of(path: Path) -> str:
    """첫 줄 바이트의 SHA-256. 첫 줄이 아직 끝나지 않았으면 빈 글자."""
    with open(path, "rb") as f:
        first = f.read(HEAD_READ)
    i = first.find(b"\n")
    return hashlib.sha256(first[:i + 1]).hexdigest() if i >= 0 else ""


def _last_line_end(path: Path, size: int) -> int:
    """마지막 완성 줄 끝(바이트 위치). 줄바꿈이 없으면 0."""
    with open(path, "rb") as f:
        pos = size
        while pos > 0:
            n = min(65536, pos)
            pos -= n
            f.seek(pos)
            i = f.read(n).rfind(b"\n")
            if i >= 0:
                return pos + i + 1
    return 0


def _is_header(raw: bytes) -> bool:
    if b'"header"' not in raw:
        return False
    try:
        d = json.loads(raw)
    except ValueError:
        return False
    return isinstance(d, dict) and d.get("kind") == "header" and d.get("seq") == 0


def _in_range(raw: bytes, cfg: SenderConfig) -> bool:
    """since · until 밖이면 False. ts를 못 읽는 줄은 보내서 받는 쪽이 거절하게 한다."""
    if cfg.since is None and cfg.until is None:
        return True
    try:
        ts = datetime.fromisoformat(json.loads(raw)["ts"])
    except (ValueError, KeyError, TypeError):
        return True
    if ts.tzinfo is None:
        return True
    return ((cfg.since is None or ts >= cfg.since)
            and (cfg.until is None or ts < cfg.until))


def _bad_reason(raw: bytes) -> Optional[str]:
    """보내면 안 되는 끝난 줄이면 사유(too_long · utf8), 아니면 None."""
    if len(raw) - 1 > MAX_LINE:
        return "too_long"
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        return "utf8"
    return None


def _collect(f, offset: int, cfg: SenderConfig, now: float, stale_s: float):
    """offset부터 보낼 줄을 묶는다.

    (줄들, 소화한 끝 위치, 오래된 끝 줄 또는 None, 문제 줄 또는 None).
    문제 줄(한 줄 한도 초과 · UTF-8 아님)은 받는 쪽에서 본문 전체가 400이 되므로 보내지 않는다.
    앞에 보낼 줄이 있으면 그 줄들까지만 묶어 돌려주고, 문제 줄은 다음 호출에서 단독으로 돌려준다.
    """
    f.seek(offset)
    pos = end = offset
    lines: List[_Line] = []
    bad = None
    total = 0
    inc = None
    while len(lines) < MAX_LINES:
        raw = f.readline()
        if not raw:
            break
        if not raw.endswith(b"\n"):
            # 끝 줄을 만난 이 순간의 mtime으로 판단(읽기 전 stat은 낡을 수 있음)
            if os.fstat(f.fileno()).st_mtime < now - stale_s:   # 노드가 죽어 끊긴 줄
                inc = _Line(pos, pos + len(raw), raw)
            break
        if lines and total + len(raw) > MAX_BODY:
            break
        nxt = pos + len(raw)
        why = _bad_reason(raw)
        if why:
            if not lines:       # 앞 줄이 있으면 그것을 먼저 보내고 다음 호출에서 처리
                bad = (_Line(pos, nxt, raw), why)
                end = nxt
            break
        if not (_is_header(raw) or not _in_range(raw, cfg)):
            lines.append(_Line(pos, nxt, raw))
            total += len(raw)
        pos = end = nxt
    return lines, end, inc, bad


# ---- 한 주기 ----
class _Ctx:
    def __init__(self, cfg, state, send, key):
        self.cfg, self.state, self.send, self.key = cfg, state, send, key
        self.rejected_path = cfg.state_file.parent / "rejected.jsonl"


def _flog(state: State, level: int, msg: str, *args) -> None:
    """실패 로그. 쉬는 중이면 같은 실패를 다시 적지 않는다(DEBUG)."""
    log.log(logging.DEBUG if state.quiet else level, msg, *args)


def _fail(ctx: _Ctx, why: str) -> bool:
    ctx.state.last_failure = why
    return False


def _write_rejected(ctx: _Ctx, records: List[dict]) -> None:
    """거절 내역을 쓰고 fsync까지 한 뒤에야 위치를 넘긴다. 실패하면 OSError."""
    ctx.rejected_path.parent.mkdir(parents=True, exist_ok=True)
    with open(ctx.rejected_path, "a", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


def _record(name: str, ln: _Line, reason: str) -> dict:
    return {"file": name, "offset": ln.start, "reason": reason,
            "line": ln.data.decode("utf-8", errors="replace").rstrip("\n")}


def _advance(ctx: _Ctx, name: str, offset: int) -> None:
    ctx.state.files[name]["offset"] = offset
    ctx.state.save()


def _valid_200(js, n: int) -> bool:
    if not isinstance(js, dict):
        return False
    ins, dup, rej = js.get("inserted"), js.get("duplicate"), js.get("rejected")
    if not all(isinstance(v, int) and not isinstance(v, bool) for v in (ins, dup)):
        return False
    if not isinstance(rej, list):
        return False
    for r in rej:
        if not (isinstance(r, dict) and isinstance(r.get("line"), int)
                and not isinstance(r["line"], bool) and 1 <= r["line"] <= n):
            return False
    return ins + dup + len(rej) == n


def _post(ctx: _Ctx, name: str, lines: List[_Line], end_offset: int) -> bool:
    body = b"".join(ln.data for ln in lines)
    token = make_token(ctx.key, ctx.cfg.sub, body, time.time())
    status, js = ctx.send(body, token)
    if status == 200:
        if not _valid_200(js, len(lines)):
            _flog(ctx.state, logging.ERROR,
                  "%s: 200 응답의 모양이나 건수가 맞지 않음(보낸 줄 %d), 위치를 넘기지 않음",
                  name, len(lines))
            return _fail(ctx, "200 응답 건수 불일치")
        recs = [_record(name, lines[r["line"] - 1], str(r.get("reason", "")))
                for r in js["rejected"]]
        if recs:
            _write_rejected(ctx, recs)
            for r in recs:
                log.warning("%s: 받는 쪽이 줄을 거절함 offset=%d reason=%s",
                            name, r["offset"], r["reason"])
        _advance(ctx, name, end_offset)
        return True
    if status == 413:
        if len(lines) == 1:
            _write_rejected(ctx, [_record(name, lines[0], "too_large")])
            log.warning("%s: 한 줄이 너무 커서 거절됨 offset=%d", name, lines[0].start)
            _advance(ctx, name, end_offset)
            return True
        h = len(lines) // 2
        return (_post(ctx, name, lines[:h], lines[h - 1].end)
                and _post(ctx, name, lines[h:], end_offset))
    if status == 401:
        reason = js.get("reason") if isinstance(js, dict) else None
        if reason == "clock":
            _flog(ctx.state, logging.WARNING, "서버가 시계 차이로 거절함(서버 시각 %s)",
                  js.get("server_time", "알 수 없음"))
        else:
            _flog(ctx.state, logging.WARNING, "서버가 토큰을 거절함 reason=%s", reason)
        return _fail(ctx, f"401 {reason}")
    why = js.get("reason") if status == 400 and isinstance(js, dict) else None
    if isinstance(why, str):
        _flog(ctx.state, logging.WARNING, "보내기 실패 status=%s reason=%s", status, why[:50])
    else:
        _flog(ctx.state, logging.WARNING, "보내기 실패 status=%s", status)
    return _fail(ctx, "연결 실패" if status == 0 else f"HTTP {status}")


def _process_file(ctx: _Ctx, path: Path, now: float, stale_s: float) -> bool:
    name = path.name
    st = os.stat(path)
    head = _head_of(path)
    e = ctx.state.files.get(name)
    if e is not None and e["head"] == "" and head != "":
        e["head"] = head                    # 첫 줄이 끝난 것뿐, 같은 파일
    if (e is None or e["dev"] != st.st_dev or e["ino"] != st.st_ino
            or e["head"] != head or st.st_size < e["offset"]):
        if e is not None:
            log.info("%s: 다른 파일로 보고 처음부터 읽음", name)
        e = ctx.state.files[name] = {"dev": st.st_dev, "ino": st.st_ino,
                                     "head": head, "offset": 0}
    with open(path, "rb") as f:
        while True:
            lines, end, inc, bad = _collect(f, e["offset"], ctx.cfg, now, stale_s)
            if bad:
                ln, why = bad
                _write_rejected(ctx, [_record(name, ln, why)])
                log.warning("%s: 문제 줄을 보내지 않음 offset=%d reason=%s",
                            name, ln.start, why)
                _advance(ctx, name, ln.end)
                continue
            if lines:
                if not _post(ctx, name, lines, end):
                    return False
            elif end != e["offset"]:
                _advance(ctx, name, end)
            if inc:
                _write_rejected(ctx, [_record(name, inc, "incomplete_line")])
                log.warning("%s: 끊긴 줄을 보내지 않음 offset=%d", name, inc.start)
                _advance(ctx, name, inc.end)
                continue
            if not lines:
                return True


def _initialize(cfg: SenderConfig, state: State, files: List[Path]) -> None:
    """처음 켜기: since가 없으면 이미 있는 줄을 보냄으로 표시한다(검토 1).

    files는 run_once가 폴더를 읽는 데 성공한 목록이다. 폴더가 없거나 읽히지 않으면
    run_once가 여기 오기 전에 실패로 끝나므로 initialized가 켜지지 않는다. 그래서
    나중에 보이는 옛 파일을 새 파일로 알고 통째로 보내는 일이 없다.
    새 상태를 먼저 디스크에 저장하고, 성공한 뒤에만 실행 중인 상태에 옮긴다
    (저장이 실패하면 메모리 상태도 처음 켜기 전 그대로).
    """
    initial = State(state.path, initialized=True, files=state.files.copy())
    if cfg.since is None:
        for p in files:
            st = os.stat(p)
            off = _last_line_end(p, st.st_size)
            initial.files[p.name] = {"dev": st.st_dev, "ino": st.st_ino,
                                     "head": _head_of(p), "offset": off}
            log.info("처음 켬: %s의 기존 줄은 보내지 않음(바이트 %d까지)", p.name, off)
    initial.save()
    state.files = initial.files
    state.initialized = True


def _files(cfg: SenderConfig) -> List[Path]:
    """보낼 대상: comm_log_dir 바로 아래의 *.jsonl 파일, 이름 순.

    폴더가 없거나 권한이 없으면 OSError를 그대로 올린다. run_once가 그 주기를 실패로 세고
    (연속 5번이면 5분 쉬기), --once는 종료 코드 1. 빈 폴더는 정상(보낼 것 없음).
    """
    return sorted(p for p in cfg.comm_log_dir.iterdir()
                  if p.name.endswith(".jsonl") and p.is_file())


def run_once(cfg: SenderConfig, state: State, send: Send, now: float,
             *, stale_s: float = 300.0) -> bool:
    """모든 파일의 보낼 줄을 끝까지 보냈으면 True. 하나라도 못 보내면 False."""
    try:
        ctx = _Ctx(cfg, state, send, load_private_key(cfg.private_key))
        files = _files(cfg)
        if not state.initialized:
            _initialize(cfg, state, files)
        for p in files:
            if not _process_file(ctx, p, now, stale_s):
                return False
        return True
    except (OSError, ValueError) as e:
        _flog(state, logging.ERROR, "주기 실패: %s: %s", type(e).__name__, e)
        state.last_failure = type(e).__name__
        return False


def run_forever(cfg: SenderConfig, state: State, send: Send, *,
                sleep: Callable[[float], None] = time.sleep,
                clock: Callable[[], float] = time.time,
                cycles: Optional[int] = None) -> None:
    failures = 0
    n = 0
    while cycles is None or n < cycles:
        n += 1
        state.quiet = failures >= cfg.pause_after_failures
        try:
            ok = run_once(cfg, state, send, clock())
        except Exception as e:      # 예상 못 한 오류도 루프를 끝내지 않음(위치는 그대로)
            state.last_failure = type(e).__name__
            _flog(state, logging.ERROR, "주기 중 예상 못 한 오류: %s", type(e).__name__)
            ok = False
        if ok:
            if failures >= cfg.pause_after_failures:
                log.info("보내기가 다시 됨, 다시 보내기 시작(실패 %d번 뒤)", failures)
            failures = 0
        else:
            failures += 1
            if failures == cfg.pause_after_failures:
                log.warning("연속 %d번 실패, %g분 뒤 다시 시도 (마지막 사유: %s)",
                            failures, cfg.pause_s / 60, state.last_failure)
        sleep(next_delay(cfg, failures))


# ---- 실행 ----
def main(argv: Optional[List[str]] = None, *, send: Optional[Send] = None) -> int:
    ap = argparse.ArgumentParser(prog="log_ingest.sender")
    ap.add_argument("--config", required=True, type=Path)
    ap.add_argument("--once", action="store_true",
                    help="보낼 줄을 끝까지 보내고 끝(못 보내면 종료 코드 1)")
    ap.add_argument("--from-start", action="store_true",
                    help="상태를 무시하고 처음부터(since가 있으면 그 범위 안에서)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        cfg = load_sender_config(args.config)
        cfg.state_file.parent.mkdir(parents=True, exist_ok=True)
        lock = open(str(cfg.state_file) + ".lock", "a")
    except (OSError, ValueError) as e:
        log.error("설정 오류: %s", e)
        return 2
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        log.error("같은 상태 파일을 쓰는 다른 보내는 도구가 실행 중: %s", cfg.state_file)
        return 2
    try:
        try:
            if args.from_start:
                state = State(cfg.state_file, initialized=True)
            else:
                state = State.load(cfg.state_file)
        except StateError as e:
            log.error("%s", e)
            return 2
        try:
            load_private_key(cfg.private_key)       # 미리 읽어 문제를 한 줄로 알림
        except (OSError, ValueError, TypeError) as e:
            log.error("개인키를 읽을 수 없음: %s (%s)", cfg.private_key, type(e).__name__)
            return 2
        send = send or http_send(cfg.server_url)
        if args.once:
            return 0 if run_once(cfg, state, send, time.time()) else 1
        try:
            run_forever(cfg, state, send)
        except KeyboardInterrupt:
            pass
        return 0
    finally:
        lock.close()


if __name__ == "__main__":
    sys.exit(main())
