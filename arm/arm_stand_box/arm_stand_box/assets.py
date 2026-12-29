# ---- 패키지에 든 가중치 · 보정 파일 찾기와 SHA-256 대조 ----
import hashlib
import json
from pathlib import Path

ASSETS = Path(__file__).resolve().parent / "assets"
MANIFEST = json.loads((ASSETS / "models" / "manifest.json").read_text(encoding="utf-8"))


def load_json(relative: str) -> dict:
    return json.loads((ASSETS / relative).read_text(encoding="utf-8"))


def model_path(name: str) -> Path:
    """목록에 있는 정책 파일의 경로. 내용이 목록의 SHA-256과 다르면 쓰지 않는다."""
    if name not in MANIFEST:
        raise ValueError(f"unknown policy {name!r}, known: {sorted(MANIFEST)}")
    path = ASSETS / "models" / MANIFEST[name]["file"]
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != MANIFEST[name]["sha256"]:
        raise ValueError(f"{path.name}: sha256 {digest} does not match manifest.json")
    return path
