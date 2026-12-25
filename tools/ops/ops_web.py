"""운영 화면 HTTP: 상태 · 로그 · 조작(잠금 하나, 뒤에서 실행) · 이력.

띄우기: `~/venv/iponic/bin/python tools/ops/ops_web.py` (127.0.0.1:50001 고정)
설계: docs/superpowers/specs/2026-12-22-lan-container-operations-design.md 2장
계획: docs/superpowers/plans/2026-12-22-ops-screen.md Task 6
"""
from __future__ import annotations

import getpass
import json
import os
import socket
import sys
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

sys.path.insert(0, str(Path(__file__).resolve().parent))   # 스크립트로 띄워도 ops_* 를 찾게

from ops_core import (  # noqa: E402
    OPS_HOST,
    OPS_PORT,
    Action,
    blockers,
    history_record,
    parse_action,
    request_refusal,
    start_notes,
    state_json,
)
from ops_sys import OpsProbe  # noqa: E402

STATIC_DIR = Path(__file__).resolve().parent / "static"
HISTORY_REL = ".local/state/iponic/ops_history.jsonl"   # 홈 기준
HISTORY_SHOWN = 20
LOG_TARGETS = ("db", "bridge", "fleet", "central")
BUSY = "처리 중입니다"
PORT_BUSY = f"포트 {OPS_PORT}을 다른 프로그램이 쓰고 있습니다"
SERVER_DOWN = "디스커버리 서버 PC({addr})가 응답하지 않습니다"
SECRET_WORDS = ("DSN", "PASSWORD", "SECRET", "TOKEN")


def _secret_values(env: Mapping[str, str]) -> list[str]:
    """이력에 남기지 않을 환경 값(이름에 DSN · PASSWORD 등이 든 것). 긴 것부터 가린다."""
    vals = {v for k, v in env.items() if any(w in k.upper() for w in SECRET_WORDS) and len(v) >= 4}
    return sorted(vals, key=len, reverse=True)


def _mask(text: str, secrets: list[str]) -> str:
    for v in secrets:
        text = text.replace(v, "***")
    return text


def _read_history(path: Path) -> list[dict]:
    """이력 줄(오래된 것 먼저). 파일이 없거나 깨진 줄은 건너뛴다."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _append_history(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def create_app(probe: OpsProbe, history: Path, env: Mapping[str, str],
               user: str | None = None, clock: Callable[[], float] = time.time) -> FastAPI:
    user = user or getpass.getuser()
    secrets = _secret_values(env)
    lock = threading.Lock()
    busy: dict = {}   # 잠금을 쥔 동안만 {"target","verb","since"}. 메모리뿐(다시 켜면 사라짐)

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        why = request_refusal(request.method, request.headers.get("host"), request.headers.get("origin"))
        if why:
            return JSONResponse({"error": why}, status_code=403)
        return await call_next(request)

    @app.get("/")
    def index():
        page = STATIC_DIR / "index.html"
        if not page.is_file():
            return JSONResponse({"error": "화면 파일이 없습니다"}, status_code=404)
        return FileResponse(page)

    app.mount("/static", StaticFiles(directory=STATIC_DIR, check_dir=False), name="static")

    @app.get("/api/state")
    def get_state():
        body = state_json(probe.read_state(env))
        rows = _read_history(history)
        body["busy"] = dict(busy) or None
        body["last"] = rows[-1] if rows else None
        body["history"] = rows[::-1][:HISTORY_SHOWN]
        return body

    @app.get("/api/logs/{target}")
    def get_logs(target: str):
        if target not in LOG_TARGETS:
            return JSONResponse({"error": "모르는 대상입니다"}, status_code=404)
        return {"text": probe.logs(target)}

    def worker(a: Action) -> None:
        try:
            try:
                ok, detail = probe.run_action(a, env)
            except Exception as e:   # noqa: BLE001 — 실패도 이력에 남기고 잠금을 푼다
                ok, detail = False, f"실행 중 오류({e})"
            try:
                _append_history(history, history_record(a, ok, _mask(detail, secrets), user, clock()))
            except OSError as e:
                print(f"이력을 쓰지 못했습니다({e})", file=sys.stderr)
        finally:
            busy.clear()
            lock.release()

    def decide(a: Action) -> tuple[int, dict]:
        if not lock.acquire(blocking=False):
            return 409, {"error": BUSY}
        # 판단 중(망 검사는 이미지를 처음 지을 때 오래 걸림)에도 화면이 "처리 중"으로 보게 함
        busy.update(target=a.target, verb=a.verb, since=clock())
        started = False
        try:
            # 화면이 본 오래된 상태가 아니라, 잠금을 잡은 뒤 새로 읽은 상태로 판단
            s = probe.read_state(env)
            reasons, question = blockers(a, s, env, probe.secrets_present())
            if not reasons and a.net == "real" and not probe.server_ok(a.server):
                reasons = [SERVER_DOWN.format(addr=a.server)]
            if not reasons and a.target in ("fleet", "central") and a.verb == "start":
                reasons = probe.network_blockers(a, env)
                if not reasons:
                    # 망 검사가 오래 걸린 사이 바뀌었을 수 있어 상태를 다시 읽어 확인(설계 7장)
                    s = probe.read_state(env)
                    reasons, question = blockers(a, s, env, probe.secrets_present())
            notes = start_notes(a, s)
            if reasons:
                return 200, {"blocked": reasons}
            if question:
                return 200, {"confirm": question, "notes": notes}
            threading.Thread(target=worker, args=(a,), daemon=True).start()
            started = True
            return 202, {"accepted": True, "notes": notes}
        finally:
            if not started:
                busy.clear()
                lock.release()

    @app.post("/api/action")
    async def post_action(request: Request):
        try:
            body = await request.json()
        except ValueError:
            body = None
        a, why = parse_action(body)
        if a is None:
            return JSONResponse({"error": why}, status_code=400)
        code, out = await run_in_threadpool(decide, a)
        return JSONResponse(out, status_code=code)

    return app


def port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
        except OSError:
            return False
    return True


def main() -> None:
    if not port_free(OPS_HOST, OPS_PORT):
        print(PORT_BUSY, file=sys.stderr)
        raise SystemExit(1)
    repo = Path(__file__).resolve().parents[2]
    app = create_app(OpsProbe(repo), Path.home() / HISTORY_REL, dict(os.environ))
    uvicorn.run(app, host=OPS_HOST, port=OPS_PORT)


if __name__ == "__main__":
    main()
