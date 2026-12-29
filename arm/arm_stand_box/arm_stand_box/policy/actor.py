# ---- 정책 신경망 불러오기와 실행 ----
# 원본: RL 담당이 준 load_policy.py. 구조와 계산은 같고, 파일은 weights_only=True로만 읽는다.
#   MLP 44 → 256 → 256 → 256 → 12(ELU), 출력 = [alpha_raw 6, beta_raw 6]
#   행동 = Beta 평균 alpha / (alpha + beta)를 [-1, 1]로 옮긴 값(결정적)
import torch
import torch.nn as nn
import torch.nn.functional as F

from arm_stand_box.assets import model_path
from arm_stand_box.policy.action import ACTION_DIM
from arm_stand_box.policy.observation import OBS_DIM


class Actor(nn.Module):
    def __init__(self):
        super().__init__()
        self.mlp = nn.Sequential(
            nn.Linear(OBS_DIM, 256), nn.ELU(),
            nn.Linear(256, 256), nn.ELU(),
            nn.Linear(256, 256), nn.ELU(),
            nn.Linear(256, 2 * ACTION_DIM),
        )

    def forward(self, obs):
        out = self.mlp(obs).reshape(*obs.shape[:-1], 2, ACTION_DIM)
        alpha = F.softplus(out[..., 0, :]) + 1.0
        beta = F.softplus(out[..., 1, :]) + 1.0
        return alpha / (alpha + beta) * 2.0 - 1.0


def load_actor_file(path) -> Actor:
    checkpoint = torch.load(path, map_location="cpu", weights_only=True)
    actor = Actor()
    actor.load_state_dict(checkpoint["actor"])
    actor.eval()
    return actor


def load_actor(name: str) -> Actor:
    """assets/models/manifest.json에 있는 정책 이름으로 부른다."""
    return load_actor_file(model_path(name))


@torch.no_grad()
def act(actor: Actor, obs) -> torch.Tensor:
    """obs (44,) → 행동 (6,)."""
    return actor(torch.as_tensor(obs, dtype=torch.float32).unsqueeze(0))[0]
