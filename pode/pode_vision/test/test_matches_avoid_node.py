"""같은 입력이면 팀 avoid_node의 `detections_of`와 같은 답인지 본다(ROS 없이 돈다).

팀 코드는 이 저장소에 없다. `TEAM_REPO`가 가리키는 팀 저장소 클론에서 읽기만 하고, 없으면 건너뛴다.

    TEAM_REPO=<roscamp-repo-2 클론> python3 -m pytest pode/pode_vision/test/test_matches_avoid_node.py
"""

import math
import os
import random
import subprocess
import sys
import types

import pytest
from pode_vision import matching as M

REV = "015fd440e"
SOURCE = "pode/podeamr/podeamr/fusion.py"


@pytest.fixture(scope="module")
def team():
    repo = os.environ.get("TEAM_REPO")
    if not repo:
        pytest.skip("TEAM_REPO not set")
    text = subprocess.run(["git", "-C", repo, "show", f"{REV}:{SOURCE}"], check=True,
                          capture_output=True, text=True).stdout
    module = types.ModuleType("team_fusion")
    sys.modules["team_fusion"] = module     # dataclass가 모듈을 이름으로 찾는다
    exec(compile(text, SOURCE, "exec"), module.__dict__)
    yield module
    del sys.modules["team_fusion"]


def test_same_default_values(team):
    theirs, ours = team.FusionParams(), M.MatchParams()
    for name in M.MatchParams.__dataclass_fields__:
        assert getattr(ours, name) == getattr(theirs, name), name


def random_case(rng):
    """벽과 물체 몇 개, 빈 점, 상자 몇 개, 낡은 입력을 섞는다."""
    n = rng.choice([360, 720, 505])
    ranges = [rng.choice([math.inf, math.nan, 0.0, 2.0]) if rng.random() < 0.05
              else rng.uniform(0.9, 1.3) for _ in range(n)]
    for _ in range(rng.randrange(6)):
        at, r = rng.randrange(n), rng.uniform(0.04, 1.2)
        for k in range(rng.randrange(1, 40)):
            ranges[(at + k) % n] = r + rng.gauss(0, 0.01)
    if rng.random() < 0.05:
        ranges = []
    boxes = []
    for _ in range(rng.randrange(5)):
        a, b = sorted(rng.uniform(0, 640) for _ in range(2))
        boxes.append((a, 50.0, b, 300.0, rng.choice([0.5, 0.7, rng.random()]),
                      rng.choice(["person", "amr_pode", "cart", "chair"])))
    ages = [rng.choice([0.0, 0.05, 0.45, 0.55, 0.95, 1.05, None]) if rng.random() < 0.3 else 0.05
            for _ in range(2)]
    return (ranges, -math.pi, 2 * math.pi / n, 0.05, 40.0), boxes, ages, rng.uniform(-1.3, 1.3)


def test_same_detections_on_random_inputs(team):
    rng = random.Random(1217)
    kinds = set()
    for _ in range(3000):
        scan, boxes, (scan_age, image_age), lag = random_case(rng)
        now, stamp = 100.0, 50.0
        scan_at = None if scan_age is None else now - scan_age
        image_at = None if image_age is None else now - image_age
        theirs = team.Fusion().step(
            now, team.Scan(*scan, stamp), scan_at, image_at,
            team.YoloResult(stamp + lag, team.boxes_from_xyxy(
                [b[:4] for b in boxes], [b[4] for b in boxes], [b[5] for b in boxes], 640, 62.0)))
        ours = M.detect(now, M.Scan(*scan, stamp), scan_at, image_at,
                        M.Boxes(stamp + lag, 640, tuple(M.PixelBox(*b) for b in boxes)),
                        M.MatchParams())
        assert [(d.class_id, d.score, d.x, d.y) for d in ours] == [
            (d.class_id, d.score, pytest.approx(d.x, abs=1e-9), pytest.approx(d.y, abs=1e-9))
            for d in theirs.detections]
        kinds.update(d.class_id for d in ours)
    assert kinds == {"person", "robot", "object", "unknown", "camera_lost", "scan_lost"}
