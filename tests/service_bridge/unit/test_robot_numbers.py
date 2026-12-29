import json
import math
import pathlib
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "pc/service_bridge"))   # CI 단계에 PYTHONPATH가 없음(계획 판단 9)

from service_bridge.core.types import finite_or_none  # noqa: E402


@pytest.mark.parametrize("v,want", [(1.5, 1.5), (0, 0.0), (-3.25, -3.25),
                                    (math.nan, None), (math.inf, None), (-math.inf, None)])
def test_finite_or_none(v, want):
    got = finite_or_none(v)
    assert got == want and (got is None or type(got) is float)


def test_cleaned_row_serializes_strict():
    row = {k: finite_or_none(v) for k, v in {"battery": math.inf, "x": math.nan, "y": 1.0, "yaw": -math.inf}.items()}
    assert json.loads(json.dumps(row, allow_nan=False)) == {"battery": None, "x": None, "y": 1.0, "yaw": None}
