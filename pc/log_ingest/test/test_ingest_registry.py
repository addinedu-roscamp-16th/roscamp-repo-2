import os

import pytest

from log_ingest.keys import fingerprint, generate_keypair, load_public_key
from log_ingest.registry import Registry
from log_ingest.token import TokenError


def _key(tmp_path, name):
    pub = tmp_path / f"{name}.pub.pem"
    generate_keypair(tmp_path / f"{name}.pem", pub)
    return pub


def _write(path, senders, bump=0):
    text = "".join(f'[senders.{s}]\npublic_key = "{p}"\n' for s, p in senders.items())
    path.write_text(text)
    t = 1_700_000_000_000_000_000 + bump * 1_000_000_000
    os.utime(path, ns=(t, t + 1_000_000))


def _reason(reg, sub):
    with pytest.raises(TokenError) as e:
        reg.key_for(sub)
    return e.value.reason


def test_reads_and_returns_key(tmp_path):
    pub = _key(tmp_path, "control")
    _write(tmp_path / "r.toml", {"control": pub})
    key = Registry(tmp_path / "r.toml").key_for("control")
    assert fingerprint(key) == fingerprint(load_public_key(pub))


def test_unknown_sub(tmp_path):
    _write(tmp_path / "r.toml", {"control": _key(tmp_path, "control")})
    assert _reason(Registry(tmp_path / "r.toml"), "nobody") == "unknown_sub"


def test_reload_on_change(tmp_path):
    c, f = _key(tmp_path, "control"), _key(tmp_path, "fleet")
    p = tmp_path / "r.toml"
    _write(p, {"control": c})
    reg = Registry(p)
    assert _reason(reg, "fleet") == "unknown_sub"
    _write(p, {"control": c, "fleet": f}, bump=1)
    assert fingerprint(reg.key_for("fleet")) == fingerprint(load_public_key(f))


def test_removed_key_rejected(tmp_path):
    c, f = _key(tmp_path, "control"), _key(tmp_path, "fleet")
    p = tmp_path / "r.toml"
    _write(p, {"control": c, "fleet": f})
    reg = Registry(p)
    reg.key_for("control")
    _write(p, {"fleet": f}, bump=1)
    assert _reason(reg, "control") == "unknown_sub"


def test_broken_toml_rejects_all(tmp_path):
    c = _key(tmp_path, "control")
    p = tmp_path / "r.toml"
    _write(p, {"control": c})
    reg = Registry(p)
    reg.key_for("control")
    p.write_text("[[[")
    os.utime(p, ns=(1_800_000_000_000_000_000,) * 2)
    assert _reason(reg, "control") == "registry"
    assert _reason(reg, "control") == "registry"  # 계속 거절


def test_missing_key_file_rejects_all(tmp_path):
    c = _key(tmp_path, "control")
    p = tmp_path / "r.toml"
    _write(p, {"control": c})
    reg = Registry(p)
    reg.key_for("control")
    _write(p, {"control": c, "fleet": tmp_path / "없음.pem"}, bump=1)
    assert _reason(reg, "control") == "registry"


def test_missing_registry_file_and_no_senders(tmp_path):
    p = tmp_path / "r.toml"
    assert _reason(Registry(p), "control") == "registry"
    p.write_text("x = 1\n")
    assert _reason(Registry(p), "control") == "registry"


def test_non_ed25519_key_rejected(tmp_path):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    rsa_pub = tmp_path / "rsa.pub.pem"
    rsa_pub.write_bytes(rsa.generate_private_key(65537, 2048).public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    p = tmp_path / "r.toml"
    _write(p, {"control": rsa_pub})
    assert _reason(Registry(p), "control") == "registry"


def test_recovers_after_fix(tmp_path):
    c = _key(tmp_path, "control")
    p = tmp_path / "r.toml"
    p.write_text("[[[")
    reg = Registry(p)
    assert _reason(reg, "control") == "registry"
    _write(p, {"control": c}, bump=1)
    reg.key_for("control")


def test_retries_even_if_mtime_unchanged_after_failure(tmp_path):
    # 키 파일이 없어서 실패한 뒤, 등록 파일은 그대로 두고 키 파일만 만들어도 다음 부름에서 회복
    p = tmp_path / "r.toml"
    pub = tmp_path / "late.pub.pem"
    _write(p, {"control": pub})
    reg = Registry(p)
    assert _reason(reg, "control") == "registry"
    generate_keypair(tmp_path / "late.pem", pub)
    reg.key_for("control")
