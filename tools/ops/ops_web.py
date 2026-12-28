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
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "run"))   # fleet_launcher_core

from fleet_launcher_core import PODES  # noqa: E402
from ops_core import (  # noqa: E402
    OPS_HOST,
    OPS_PORT,
    Action,
    blockers,
    history_record,
    parse_action,
    pode_history_record,
    request_refusal,
    start_notes,
    state_json,
)
from ops_sys import OpsProbe  # noqa: E402

STATIC_DIR = Path(__file__).resolve().parent / "static"
HISTORY_REL = ".local/state/iponic/ops_history.jsonl"   # 홈 기준
HISTORY_SHOWN = 20
LOG_TARGETS = ("db", "bridge", "fleet", "central", "pode")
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


def _pode_before_stop(probe: OpsProbe) -> tuple[Path | None, str | None, list[dict]]:
    """정지 전의 (세션 폴더, 세션 이름, Pode별 상태). 정지에 성공하면 current가 없어져 뒤에는 알 수 없다."""
    try:
        folder = probe.current_folder()
        if folder is None:
            return None, None, []
        return folder, probe.read_pode().session, probe.pode_rows(folder)
    except Exception as e:   # noqa: BLE001 — 이력 때문에 정지를 못 하면 안 됨
        print(f"Pode 상태를 읽지 못했습니다({e})", file=sys.stderr)
        return None, None, []


def _pode_history(probe: OpsProbe, a: Action, before: tuple[Path | None, str | None, list[dict]],
                  ok: bool, detail: str, user: str, now: float) -> dict:
    """Pode 조작의 이력 한 줄(설계 5-5).

    정지 줄은 정지 전의 단계(준비됨 · 어디서 멈춤)에 정지 뒤의 bag 경로 · 크기를 담는다.
    """
    if a.verb == "stop":
        folder, session, pre = before
        stage = {r["pode"]: {k: r.get(k, "") for k in ("STEP", "RESULT", "MSG")} for r in pre}
        post = probe.pode_rows(folder) if folder else []
        rows = [(r["pode"], {**r, **stage.get(r["pode"], {})}) for r in post]
    else:
        session = None if a.verb == "check" else probe.read_pode().session
        rows = a.podes or ()
    row = pode_history_record(a.verb, session, rows, ok, detail, user, now, server=a.server)
    if a.robot:
        row["robot"] = a.robot
    return row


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
        response = await call_next(request)
        # 갱신 뒤 브라우저가 옛 화면 파일을 섞어 쓰지 않게, 쓸 때마다 서버에 다시 묻게 한다
        if request.url.path == "/" or request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    @app.get("/")
    def index():
        page = STATIC_DIR / "index.html"
        if not page.is_file():
            return JSONResponse({"error": "화면 파일이 없습니다"}, status_code=404)
        return FileResponse(page)

    app.mount("/static", StaticFiles(directory=STATIC_DIR, check_dir=False), name="static")

    @app.get("/api/state")
    def get_state(host: str = ""):
        body = state_json(probe.read_state(env))
        saved = probe.pode_saved()
        # 영상 받을 PC의 처음 값: 저장한 첫 로봇 주소, 없으면 화면에 넣은 주소(host)로 가는 경로의 내 주소
        robot = next((v["host"] for v in saved["podes"].values() if v["host"]), host).rsplit("@", 1)[-1]
        body["pode_saved"] = saved
        body["camera_ports"] = probe.camera_ports()
        body["pc_ip_default"] = probe.default_pc_ip(robot) if robot else None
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

    @app.get("/api/video")
    def get_video():
        running = probe.read_state(env).fleet.running
        mocks = running.mocks() if running else {}
        return probe.video_seen([p for p in PODES if mocks.get(p) is False])

    def worker(a: Action) -> None:
        try:
            before = _pode_before_stop(probe) if a.target == "pode" and a.verb == "stop" else (None, None, [])
            try:
                ok, detail = probe.run_action(a, env)
            except Exception as e:   # noqa: BLE001 — 실패도 이력에 남기고 잠금을 푼다
                ok, detail = False, f"실행 중 오류({e})"
            try:
                detail = _mask(detail, secrets)
                if a.target == "pode":
                    row = _pode_history(probe, a, before, ok, detail, user, clock())
                else:
                    row = history_record(a, ok, detail, user, clock())
                _append_history(history, row)
            except Exception as e:   # noqa: BLE001 — 이력을 못 써도 잠금은 풂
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
            real = a.net == "real" or (a.target == "pode" and a.verb in ("start", "check"))
            if not reasons and real and not probe.server_ok(a.server):
                reasons = [SERVER_DOWN.format(addr=a.server)]
            if not reasons and a.target in ("bridge", "fleet", "central") and a.verb == "start":
                reasons = probe.network_blockers(a, env)
                if not reasons:
                    # 망 검사가 오래 걸린 사이 바뀌었을 수 있어 상태를 다시 읽어 확인(설계 7장)
                    s = probe.read_state(env)
                    reasons, question = blockers(a, s, env, probe.secrets_present())
            notes = start_notes(a, s)
            if reasons:
                return 200, {"blocked": reasons}
            if question:
                # dict면 주행 관제 켜기의 문구 동의(경고창 + 입력), 글이면 예 · 아니오 확인
                key = "consent" if isinstance(question, dict) else "confirm"
                return 200, {key: question, "notes": notes}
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
