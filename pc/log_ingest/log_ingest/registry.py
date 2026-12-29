"""보내는 쪽 등록 목록(TOML). 파일 수정 시각이 바뀌면 다시 읽는다. ROS에 기대지 않는다.

형식:
    [senders.<sub>]
    public_key = "<공개키 PEM 경로>"   # 상대 경로면 이 파일이 있는 폴더 기준
"""
import threading
import tomllib
from pathlib import Path
from typing import Dict, Optional

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .keys import load_public_key
from .token import TokenError


class Registry:
    def __init__(self, path: Path):
        self._path = Path(path)
        self._lock = threading.Lock()
        self._mtime_ns: Optional[int] = None
        self._keys: Dict[str, Ed25519PublicKey] = {}
        self._error: Optional[str] = None  # 마지막 읽기가 실패했으면 그 까닭

    def _load(self) -> Dict[str, Ed25519PublicKey]:
        with open(self._path, "rb") as f:
            data = tomllib.load(f)
        senders = data["senders"]
        if not isinstance(senders, dict):
            raise ValueError("senders가 표가 아님")
        keys = {}
        for sub, entry in senders.items():
            key_path = Path(entry["public_key"])
            if not key_path.is_absolute():
                key_path = self._path.parent / key_path
            keys[sub] = load_public_key(key_path)
        return keys

    def key_for(self, sub: str) -> Ed25519PublicKey:
        with self._lock:
            try:
                mtime = self._path.stat().st_mtime_ns
            except OSError as e:
                self._fail(None, type(e).__name__)
            if mtime != self._mtime_ns or self._error is not None:
                try:
                    self._keys = self._load()
                except Exception as e:  # 어떤 읽기 실패든 앞 목록을 버린다
                    self._fail(mtime, type(e).__name__)
                self._mtime_ns = mtime
                self._error = None
            try:
                return self._keys[sub]
            except KeyError:
                raise TokenError("unknown_sub") from None

    def _fail(self, mtime, why: str):
        self._keys = {}
        self._mtime_ns = mtime
        self._error = why
        raise TokenError("registry", why) from None
