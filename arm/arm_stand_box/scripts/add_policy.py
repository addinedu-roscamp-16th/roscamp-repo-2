#!/usr/bin/env python3
"""재학습한 정책을 더한다(개발용): 원본 체크포인트에서 actor만 뽑아 assets/models/에 넣고 manifest.json에 적는다.

  python scripts/add_policy.py --name <이름> --source <원본.pt>
관측 44개 · 행동 6개 · 신경망 모양이 지금과 같은 정책만 된다. 같은 이름은 --replace가 있어야 덮어쓴다.
"""
import argparse
import hashlib
import json
from pathlib import Path

import torch
from arm_stand_box.assets import ASSETS
from arm_stand_box.policy.actor import act, load_actor_file


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def add_policy(name, source, models=ASSETS / "models", replace=False):
    manifest_path = models / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if name in manifest and not replace:
        raise SystemExit(f"{name} is already in manifest.json (use --replace)")
    original = load_actor_file(source)                       # 모양이 다르면 여기서 멈춘다
    out = models / f"{name}_actor.pt"
    checkpoint = torch.load(source, map_location="cpu", weights_only=True)
    torch.save({"actor": checkpoint["actor"]}, out)
    obs = torch.randn(100, 44, generator=torch.Generator().manual_seed(0))
    if not all(torch.equal(act(original, o), act(load_actor_file(out), o)) for o in obs):
        raise SystemExit("the extracted actor does not match the source")
    manifest[name] = {"file": out.name, "sha256": sha256(out), "source": Path(source).name,
                      "source_sha256": sha256(source), "iteration": checkpoint.get("iteration")}
    manifest_path.write_text(json.dumps(manifest, indent=1, ensure_ascii=False) + "\n",
                             encoding="utf-8")
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--replace", action="store_true")
    a = ap.parse_args()
    print("추가:", add_policy(a.name, a.source, replace=a.replace))
