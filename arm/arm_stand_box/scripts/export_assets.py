#!/usr/bin/env python3
"""실물 RL 작업 폴더에서 실행에 필요한 것만 뽑아 arm_stand_box/assets/에 넣는다(개발용).

정책 파일에서는 actor만 꺼낸다(critic · optimizer는 학습용). 값은 바꾸지 않는다.
  python scripts/export_assets.py --real ~/jetcobot_rl_real --policy ep20s=<원본.pt> \
      --model <kinematic_model.json> --stereo <카메라 보정.npz>
"""
import argparse
import hashlib
import json
import shutil
from pathlib import Path

import torch

ASSETS = Path(__file__).resolve().parents[1] / "arm_stand_box" / "assets"


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write(relative, data):
    (ASSETS / relative).write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n",
                                   encoding="utf-8")


ap = argparse.ArgumentParser()
ap.add_argument("--real", type=Path, required=True)
ap.add_argument("--policy", action="append", required=True, metavar="이름=파일")
ap.add_argument("--model", type=Path, required=True)
ap.add_argument("--stereo", type=Path, required=True)
a = ap.parse_args()

manifest = {}
for item in a.policy:
    name, source = item.split("=", 1)
    out = ASSETS / "models" / f"{name}_actor.pt"
    checkpoint = torch.load(source, map_location="cpu", weights_only=True)
    torch.save({"actor": checkpoint["actor"]}, out)
    manifest[name] = {"file": out.name, "sha256": sha256(out), "source": Path(source).name,
                      "source_sha256": sha256(source), "iteration": checkpoint["iteration"]}
write("models/manifest.json", manifest)

model = json.loads(a.model.read_text())
joints = {j["name"]: j for j in model["joints"]}
write("kinematics/jetcobot_arm.json", {
    "source": a.model.name, "source_sha256": sha256(a.model),
    "arm_lower_rad": model["arm_lower_rad"], "arm_upper_rad": model["arm_upper_rad"],
    "chain": [{k: joints[n][k] for k in ("name", "kind", "axis", "parent_frame", "child_frame")
               if k in joints[n]} for n in ["g_base_to_joint1", *model["arm_names"]]]})

registration = json.loads((a.real / "registration/registration_fixed_20261210.json").read_text())
write("calibration/registration.json", {
    "source": "registration_fixed_20261210.json", "created": registration["time"],
    "T_base_floor_mm": registration["T_base_floor_mm"],
    "T_box_marker_mm": registration["T_box_marker_mm"]})
for source, name in (("tracking_error_model_fit_20261210_v2.json", "servo_comp_v2.json"),
                     ("j3_comp_model_20261210.json", "servo_comp_j3.json")):
    shutil.copyfile(a.real / "logs" / source, ASSETS / "calibration" / name)
shutil.copyfile(a.stereo, ASSETS / "calibration" / "stereo_1280.npz")
