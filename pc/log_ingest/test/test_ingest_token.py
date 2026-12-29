import threading
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from log_ingest.token import (JtiCache, TokenError, body_hash, check_body_hash,
                              check_token, make_token)

NOW = 1_765_000_000.0
STARTED = NOW - 100
BODY = b'{"v":1}\n'
priv = Ed25519PrivateKey.generate()
_keys = {"control": priv.public_key()}


def key_for(sub):
    try:
        return _keys[sub]
    except KeyError:
        raise TokenError("unknown_sub")


def reason_of(fn, *a, **kw):
    with pytest.raises(TokenError) as e:
        fn(*a, **kw)
    return e.value.reason


def raw(claims, key=priv, alg="EdDSA"):
    return jwt.encode(claims, key, algorithm=alg)


def base_claims(iat=int(NOW), **over):
    c = {"sub": "control", "iat": iat, "exp": iat + 60, "jti": "a" * 32,
         "bh": body_hash(BODY)}
    c.update(over)
    return c


def test_roundtrip():
    tok = make_token(priv, "control", BODY, NOW)
    c = check_token(tok, key_for, JtiCache(), STARTED, NOW)
    assert c.sub == "control" and c.exp - c.iat == 60 and len(c.jti) == 32
    check_body_hash(c, BODY)
    assert len(body_hash(BODY)) == 64


def test_body_hash_mismatch():
    c = check_token(make_token(priv, "control", BODY, NOW), key_for,
                    JtiCache(), STARTED, NOW)
    assert reason_of(check_body_hash, c, BODY + b"x") == "body_hash"


def test_wrong_signature():
    tok = make_token(Ed25519PrivateKey.generate(), "control", BODY, NOW)
    assert reason_of(check_token, tok, key_for, JtiCache(), STARTED, NOW) == "signature"


def test_unknown_sub():
    calls = []

    def kf(sub):
        calls.append(sub)
        return key_for(sub)

    tok = make_token(priv, "fleet", BODY, NOW)
    assert reason_of(check_token, tok, kf, JtiCache(), STARTED, NOW) == "unknown_sub"
    assert calls == ["fleet"]


def test_missing_claim():
    c = base_claims()
    del c["jti"]
    assert reason_of(check_token, raw(c), key_for, JtiCache(), STARTED, NOW) == "claims"


def test_ttl_over_60():
    c = base_claims()
    c["exp"] = c["iat"] + 61
    assert reason_of(check_token, raw(c), key_for, JtiCache(), STARTED, NOW) == "claims"


def test_alg_none_or_hs256():
    c = base_claims()
    none_tok = jwt.encode(c, None, algorithm="none")
    hs_tok = jwt.encode(c, "x" * 32, algorithm="HS256")
    for tok in (none_tok, hs_tok):
        assert reason_of(check_token, tok, key_for, JtiCache(), STARTED, NOW) == "signature"


def test_clock_skew_within_leeway():
    iat = int(NOW)
    check_token(raw(base_claims(iat)), key_for, JtiCache(), STARTED, iat - 9)


def test_clock_future():
    iat = int(NOW)
    assert reason_of(check_token, raw(base_claims(iat)), key_for, JtiCache(),
                     STARTED, iat - 11) == "clock"


def test_clock_expired():
    iat = int(NOW)
    assert reason_of(check_token, raw(base_claims(iat)), key_for, JtiCache(),
                     STARTED, iat + 60 + 11) == "clock"


def test_replay_same_jti():
    tok = make_token(priv, "control", BODY, NOW)
    cache = JtiCache()
    check_token(tok, key_for, cache, STARTED, NOW)
    assert reason_of(check_token, tok, key_for, cache, STARTED, NOW) == "replay"


def test_replay_between_exp_and_leeway():
    iat = int(NOW)
    tok = raw(base_claims(iat))
    cache = JtiCache()
    check_token(tok, key_for, cache, STARTED, iat + 60 + 5)
    assert reason_of(check_token, tok, key_for, cache, STARTED, iat + 60 + 9) == "replay"


def test_jti_concurrent():
    tok = make_token(priv, "control", BODY, NOW)
    cache = JtiCache()
    results = []
    barrier = threading.Barrier(8)

    def run():
        barrier.wait()
        try:
            check_token(tok, key_for, cache, STARTED, NOW)
            results.append("ok")
        except TokenError as e:
            results.append(e.reason)

    ts = [threading.Thread(target=run) for _ in range(8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert results.count("ok") == 1
    assert results.count("replay") == 7


def test_iat_before_start():
    iat = int(STARTED) - 5
    assert reason_of(check_token, raw(base_claims(iat)), key_for, JtiCache(),
                     STARTED, iat + 5) == "replay"


def test_iat_same_second_as_start():
    # iat는 초 단위. 서비스를 띄운 그 초에 만든 토큰은 받고, 앞 초에 만든 토큰은 replay
    t = int(NOW)
    started = t + 0.7
    c = check_token(raw(base_claims(t)), key_for, JtiCache(), started, t + 1)
    assert c.iat == t
    assert reason_of(check_token, raw(base_claims(t - 1, jti="b" * 32)), key_for,
                     JtiCache(), started, t + 1) == "replay"


def test_garbage_token():
    assert reason_of(check_token, "abc", key_for, JtiCache(), STARTED, NOW) == "format"


def test_jti_cache_prunes():
    cache = JtiCache()
    assert cache.seen_or_add("j", 100.0, 0.0) is False
    assert cache.seen_or_add("j", 100.0, 50.0) is True
    assert cache.seen_or_add("j", 200.0, 101.0) is False
