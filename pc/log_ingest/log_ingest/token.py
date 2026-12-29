"""요청 토큰(EdDSA JWT) 만들기와 검사. ROS에 기대지 않는다."""
import hashlib
import math
import secrets
import threading
from dataclasses import dataclass
from typing import Callable, Dict

import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey, Ed25519PublicKey)

TTL_S = 60
LEEWAY_S = 10
_REQUIRED = ("sub", "iat", "exp", "jti", "bh")


class TokenError(Exception):
    """reason: format | unknown_sub | registry | signature | claims | clock | replay | body_hash"""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason


@dataclass(frozen=True)
class Claims:
    sub: str
    iat: int
    exp: int
    jti: str
    bh: str


def body_hash(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def make_token(private_key: Ed25519PrivateKey, sub: str, body: bytes,
               now: float) -> str:
    iat = int(now)
    claims = {
        "sub": sub,
        "iat": iat,
        "exp": iat + TTL_S,
        "jti": secrets.token_hex(16),
        "bh": body_hash(body),
    }
    return jwt.encode(claims, private_key, algorithm="EdDSA")


class JtiCache:
    """이미 본 jti를 기억한다. 확인과 넣기를 잠금 하나 안에서 한다."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._seen: Dict[str, float] = {}

    def seen_or_add(self, jti: str, keep_until: float, now: float) -> bool:
        with self._lock:
            for k in [k for k, until in self._seen.items() if until < now]:
                del self._seen[k]
            if jti in self._seen:
                return True
            self._seen[jti] = keep_until
            return False


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def check_token(token: str, key_for: Callable[[str], Ed25519PublicKey],
                jti_cache: JtiCache, started_at: float, now: float) -> Claims:
    # 1) 형식: 서명 확인 없이 sub만 읽는다.
    try:
        unverified = jwt.decode(token, options={"verify_signature": False})
    except jwt.PyJWTError as e:
        raise TokenError("format", type(e).__name__) from None
    sub = unverified.get("sub") if isinstance(unverified, dict) else None
    if not isinstance(sub, str) or not sub:
        raise TokenError("format", "sub 없음")

    # 2) 공개키: 등록부 오류(TokenError)는 그대로 올린다.
    key = key_for(sub)

    # 3) 서명과 필수 칸. 시각 검사는 now로 직접 한다.
    try:
        data = jwt.decode(
            token, key, algorithms=["EdDSA"],
            options={"require": list(_REQUIRED), "verify_exp": False,
                     "verify_iat": False, "verify_nbf": False})
    except jwt.MissingRequiredClaimError as e:
        raise TokenError("claims", str(e)) from None
    except jwt.PyJWTError as e:
        raise TokenError("signature", type(e).__name__) from None

    iat, exp, jti, bh = data["iat"], data["exp"], data["jti"], data["bh"]
    if not (_is_int(iat) and _is_int(exp) and isinstance(jti, str)
            and isinstance(bh, str) and isinstance(data["sub"], str)):
        raise TokenError("claims", "칸 형식")
    if exp - iat > TTL_S:
        raise TokenError("claims", "수명 초과")

    # 4) 시각
    if now < iat - LEEWAY_S or now > exp + LEEWAY_S:
        raise TokenError("clock")
    # iat는 초 단위라 시작 시각도 초로 내려 비교한다(띄운 그 초에 만든 토큰은 받음)
    if iat < math.floor(started_at):
        raise TokenError("replay", "서비스 시작 전 발급")

    # 5) 재사용
    if jti_cache.seen_or_add(jti, exp + LEEWAY_S, now):
        raise TokenError("replay", "jti 재사용")
    return Claims(sub=data["sub"], iat=iat, exp=exp, jti=jti, bh=bh)


def check_body_hash(claims: Claims, body: bytes) -> None:
    if not secrets.compare_digest(claims.bh, body_hash(body)):
        raise TokenError("body_hash")
