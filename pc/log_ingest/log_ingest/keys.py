"""Ed25519 키 쌍 만들기 · 읽기 · 지문. CLI: python3 -m log_ingest.keys ..."""
import argparse
import hashlib
import os
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey, Ed25519PublicKey)


def fingerprint(public_key: Ed25519PublicKey) -> str:
    der = public_key.public_bytes(serialization.Encoding.DER,
                                  serialization.PublicFormat.SubjectPublicKeyInfo)
    return hashlib.sha256(der).hexdigest()[:16]


def load_private_key(path: Path) -> Ed25519PrivateKey:
    key = serialization.load_pem_private_key(Path(path).read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError("Ed25519 개인키가 아님")
    return key


def load_public_key(path: Path) -> Ed25519PublicKey:
    key = serialization.load_pem_public_key(Path(path).read_bytes())
    if not isinstance(key, Ed25519PublicKey):
        raise ValueError("Ed25519 공개키가 아님")
    return key


def _write_new(path: Path, data: bytes, mode: int) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.chmod(path, mode)


def generate_keypair(private_path: Path, public_path: Path) -> str:
    private_path, public_path = Path(private_path), Path(public_path)
    for p in (private_path, public_path):
        if p.exists():
            raise FileExistsError(str(p))
        if not p.parent.exists():
            p.parent.mkdir(parents=True, mode=0o700)
    key = Ed25519PrivateKey.generate()
    pub = key.public_key()
    _write_new(private_path, key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()), 0o600)
    _write_new(public_path, pub.public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo), 0o644)
    return fingerprint(pub)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="log_ingest.keys")
    sub = ap.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("new", help="키 쌍을 만들고 지문을 출력")
    n.add_argument("--private", required=True, type=Path)
    n.add_argument("--public", required=True, type=Path)
    f = sub.add_parser("fingerprint", help="공개키의 지문을 출력")
    f.add_argument("public_key", type=Path)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "new":
            print(generate_keypair(args.private, args.public))
        else:
            print(fingerprint(load_public_key(args.public_key)))
    except (FileExistsError, ValueError, OSError) as e:
        print(f"오류: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
