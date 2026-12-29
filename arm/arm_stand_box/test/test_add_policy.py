"""재학습한 정책 더하기: 새 이름으로 들어가고, 있는 이름은 지키고, 모양이 다르면 거절한다."""
import json
import shutil
import sys
from importlib.util import find_spec
from pathlib import Path

import pytest
from arm_stand_box import assets

HAS_TORCH = find_spec("torch") is not None
pytestmark = pytest.mark.skipif(not HAS_TORCH, reason="torch is only in the stand_box venv")
if HAS_TORCH:
    import torch
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    from add_policy import add_policy


@pytest.fixture
def models(tmp_path):
    shutil.copytree(assets.ASSETS / "models", tmp_path / "models")
    return tmp_path / "models"


def test_a_new_policy_is_added_without_training_data(models, tmp_path, monkeypatch):
    actor = torch.load(models / "ep20s_actor.pt", weights_only=True)["actor"]
    source = tmp_path / "new.pt"
    torch.save({"actor": {k: v + 0.01 for k, v in actor.items()}, "critic": actor,
                "optimizer": {}, "iteration": 7}, source)
    out = add_policy("new", source, models)
    assert set(torch.load(out, weights_only=True)) == {"actor"}
    manifest = json.loads((models / "manifest.json").read_text())
    assert set(manifest) == {"ep20s", "new"} and manifest["new"]["iteration"] == 7
    monkeypatch.setattr(assets, "MANIFEST", manifest)
    monkeypatch.setattr(assets, "ASSETS", models.parent)
    assert assets.model_path("new") == out
    with pytest.raises(SystemExit, match="already"):
        add_policy("new", source, models)


def test_a_policy_of_another_shape_is_refused(models, tmp_path):
    source = tmp_path / "odd.pt"
    torch.save({"actor": {"mlp.0.weight": torch.zeros(256, 31)}}, source)
    with pytest.raises(RuntimeError):
        add_policy("odd", source, models)
    assert not (models / "odd_actor.pt").exists()
