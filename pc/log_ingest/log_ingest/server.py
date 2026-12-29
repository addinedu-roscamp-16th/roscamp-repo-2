"""받는 서비스: POST /v1/comm_log, GET /v1/health. ROS에 기대지 않는다.

처리 순서: 머리 → 토큰 → 본문 읽기(상한) → bh 대조 → 줄 나누기 → 줄 검사 → 넣기.
토큰 · Authorization 머리 · 본문은 로그와 응답에 남기지 않는다.
"""
import argparse
import ipaddress
import logging
import socket
import sys
import time
import tomllib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from .lines import MAX_BODY, BodyError, check_line, split_body
from .registry import Registry
from .store import Store, StoreUnavailable
from .token import JtiCache, TokenError, check_body_hash, check_token

log = logging.getLogger("log_ingest.server")

DEFAULT_CONFIG = "/etc/iponic/log_ingest/server.toml"


class _TooLarge(Exception):
    pass


async def _read_body(request: Request) -> bytes:
    """본문을 읽으며 바이트를 센다. 상한을 넘으면 _TooLarge."""
    length = request.headers.get("content-length")
    if length is not None and length.isdigit() and int(length) > MAX_BODY:
        raise _TooLarge()
    chunks, total = [], 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_BODY:
            raise _TooLarge()
        chunks.append(chunk)
    return b"".join(chunks)


def _bearer(request: Request) -> Optional[str]:
    auth = request.headers.get("authorization", "")
    scheme, _, token = auth.partition(" ")
    if scheme.lower() != "bearer" or not token.strip() or " " in token.strip():
        return None
    return token.strip()


def create_app(registry, store, *, started_at: float,
               clock: Callable[[], float] = time.time) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    jti_cache = JtiCache()

    def done(status: int, payload: dict, sub: str = "-", lines: int = 0,
             inserted: int = 0, duplicate: int = 0, rejected: int = 0):
        why = payload.get("reason") if status == 401 else None
        log.info("POST /v1/comm_log sub=%s lines=%d inserted=%d duplicate=%d "
                 "rejected=%d status=%d%s", sub, lines, inserted, duplicate,
                 rejected, status, f" reason={why}" if isinstance(why, str) else "")
        return JSONResponse(payload, status_code=status)

    @app.post("/v1/comm_log")
    async def comm_log(request: Request):
        now = clock()
        token = _bearer(request)
        if token is None:
            return done(401, {"error": "token", "reason": "format"})
        try:
            claims = check_token(token, registry.key_for, jti_cache,
                                 started_at, now)
        except TokenError as e:
            payload = {"error": "token", "reason": e.reason}
            if e.reason == "clock":
                payload["server_time"] = datetime.fromtimestamp(
                    now, timezone.utc).isoformat()
            return done(401, payload)
        sub = claims.sub
        try:
            body = await _read_body(request)
        except _TooLarge:
            return done(413, {"error": "too_large"}, sub)
        try:
            check_body_hash(claims, body)
        except TokenError as e:
            return done(401, {"error": "token", "reason": e.reason}, sub)
        try:
            raw_lines = split_body(body)
        except BodyError as e:
            return done(400, {"error": "body", "reason": e.reason}, sub)

        now_dt = datetime.fromtimestamp(now, timezone.utc)
        rows, row_line = [], []  # row_line[k] = rows[k]의 본문 줄 번호(1부터)
        rejected = []
        for n, raw in enumerate(raw_lines, start=1):
            row, why = check_line(raw, now_dt)
            if why is not None:
                rejected.append((n, why))
            else:
                rows.append(row)
                row_line.append(n)
        total = len(raw_lines)

        inserted = duplicate = 0
        if rows:
            try:
                res = await run_in_threadpool(store.insert, rows, sub)
            except StoreUnavailable:
                return done(503, {"error": "db"}, sub, total)
            inserted, duplicate = len(res.inserted), len(res.duplicate)
            rejected += [(row_line[i], why) for i, why in res.rejected]
        rejected.sort()
        return done(200, {
            "inserted": inserted, "duplicate": duplicate,
            "rejected": [{"line": n, "reason": w} for n, w in rejected]},
            sub, total, inserted, duplicate, len(rejected))

    @app.get("/v1/health")
    async def health():
        return {"ok": True, "db": bool(await run_in_threadpool(store.ping))}

    return app


@dataclass
class ServerConfig:
    listen: list[str]
    registry: Path
    port: int = 8090
    pg_service: str = "ifp_log_ingest"


def load_server_config(path: Path) -> ServerConfig:
    path = Path(path)
    with open(path, "rb") as f:
        data = tomllib.load(f)
    listen = data.get("listen", ["127.0.0.1"])
    if (not isinstance(listen, list) or not listen
            or not all(isinstance(a, str) for a in listen)):
        raise ValueError("listen은 주소 문자열 목록이어야 함")
    for a in listen:
        # 호스트 이름 · 줄여 쓴 꼴("0", "0x0")은 받지 않고 IP 글자만 받는다.
        try:
            ip = ipaddress.ip_address(a)
        except ValueError:
            raise ValueError(f"listen은 IP 주소 글자여야 함: {a!r}") from None
        if ip.is_unspecified:
            raise ValueError(f"listen에 모든 주소({a})를 쓸 수 없음")
    if "registry" not in data:
        raise ValueError("registry가 없음")
    registry = Path(data["registry"])
    if not registry.is_absolute():
        registry = path.parent / registry
    return ServerConfig(listen=list(listen), registry=registry,
                        port=int(data.get("port", 8090)),
                        pg_service=str(data.get("pg_service", "ifp_log_ingest")))


def _make_sockets(listen: list[str], port: int) -> list[socket.socket]:
    socks = []
    try:
        for addr in listen:
            family, _, _, _, sockaddr = socket.getaddrinfo(
                addr, port, type=socket.SOCK_STREAM,
                flags=socket.AI_NUMERICHOST)[0]
            s = socket.socket(family, socket.SOCK_STREAM)
            socks.append(s)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if family == socket.AF_INET6:
                s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            s.bind(sockaddr)
            s.listen(128)
    except Exception:
        for s in socks:
            s.close()
        raise
    return socks


def main(argv: list[str] | None = None) -> int:
    import uvicorn
    ap = argparse.ArgumentParser(prog="log_ingest.server")
    ap.add_argument("--config", type=Path, default=Path(DEFAULT_CONFIG))
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        cfg = load_server_config(args.config)
        socks = _make_sockets(cfg.listen, cfg.port)
    except (OSError, ValueError, tomllib.TOMLDecodeError) as e:
        print(f"오류: {e}", file=sys.stderr)
        return 1
    app = create_app(Registry(cfg.registry), Store(f"service={cfg.pg_service}"),
                     started_at=time.time())
    config = uvicorn.Config(app, workers=1, access_log=False, log_level="info")
    uvicorn.Server(config).run(sockets=socks)
    return 0


if __name__ == "__main__":
    sys.exit(main())
