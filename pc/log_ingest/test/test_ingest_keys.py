import hashlib
import subprocess

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from log_ingest.keys import (fingerprint, generate_keypair, load_private_key,
                             load_public_key)


def test_generate_modes_and_fingerprint(tmp_path):
    fp = generate_keypair(tmp_path / "k" / "a.pem", tmp_path / "k" / "a.pub.pem")
    assert len(fp) == 16 and all(c in "0123456789abcdef" for c in fp)
    assert oct((tmp_path / "k").stat().st_mode & 0o777) == "0o700"
    assert oct((tmp_path / "k" / "a.pem").stat().st_mode & 0o777) == "0o600"
    assert oct((tmp_path / "k" / "a.pub.pem").stat().st_mode & 0o777) == "0o644"
    assert fingerprint(load_public_key(tmp_path / "k" / "a.pub.pem")) == fp
    load_private_key(tmp_path / "k" / "a.pem")


def test_no_overwrite(tmp_path):
    generate_keypair(tmp_path / "a.pem", tmp_path / "a.pub.pem")
    with pytest.raises(FileExistsError):
        generate_keypair(tmp_path / "a.pem", tmp_path / "a.pub.pem")


def test_openssl_key_same_fingerprint(tmp_path):
    priv, pub = tmp_path / "o.pem", tmp_path / "o.pub.pem"
    subprocess.run(["openssl", "genpkey", "-algorithm", "ed25519", "-out", str(priv)],
                   check=True)
    subprocess.run(["openssl", "pkey", "-in", str(priv), "-pubout", "-out", str(pub)],
                   check=True)
    der = subprocess.run(["openssl", "pkey", "-pubin", "-in", str(pub), "-outform", "DER"],
                         check=True, capture_output=True).stdout
    assert fingerprint(load_public_key(pub)) == hashlib.sha256(der).hexdigest()[:16]
    load_private_key(priv)


def test_rejects_non_ed25519(tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    p = tmp_path / "r.pub.pem"
    p.write_bytes(key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    with pytest.raises(ValueError):
        load_public_key(p)
