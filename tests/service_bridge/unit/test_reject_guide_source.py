"""거절 안내 표(words.js REJECT_GUIDE)의 fleet 문장 조각이 fleet 소스에 그대로 있는지 (B-07 설계 4-3).

ROS · DB 없이 돈다. 사례 파일은 화면 시험(words.test.js)과 함께 쓴다.
"""
import json
import pathlib

REPO = pathlib.Path(__file__).resolve().parents[3]
CASES = REPO / "pc/service_bridge/service_bridge/web/static/test/reject_guide_cases.json"


def test_every_guide_fragment_is_still_in_its_fleet_source():
    for c in json.loads(CASES.read_text(encoding="utf-8")):
        src = (REPO / c["source"]).read_text(encoding="utf-8")
        want = c.get("source_text") or c["match"]
        assert want in src, f'{c["source"]}: "{want}" 없음 — fleet 문장이 바뀜, words.js 거절 안내 표를 고칠 것'


def test_every_sample_contains_its_match():
    for c in json.loads(CASES.read_text(encoding="utf-8")):
        assert c["match"] in c["sample"]
