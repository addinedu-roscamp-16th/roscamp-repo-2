"""fleet 거절 사유 → contract → 관리자 화면 글 (이음매 시험, 2026-12-11).

fleet이 관리 명령을 거절할 때 내는 코드가 contract request_rejected에 있고, 그 코드마다 화면 글
(web/static/common/words.js REJECT_REASON_TEXT)이 있어야 화면에 코드만 보이지 않는다.
세 곳은 다른 담당 · 다른 묶음에서 바뀌므로 글로 읽어 대조한다(fleet_core를 불러오지 않음).
"""
import re
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[3]
CONTRACT = REPO / "interfaces/fleet_interfaces/contract.yaml"
COMMANDS = REPO / "pc/fleet_core/fleet_core/common/commands.py"
WORDS = REPO / "pc/service_bridge/service_bridge/web/static/common/words.js"


def contract_rejects() -> set[str]:
    data = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))
    return set(data["reason_codes"]["request_rejected"])


def screen_texts() -> set[str]:
    text = WORDS.read_text(encoding="utf-8")
    start = text.index("REJECT_REASON_TEXT = {")
    block = text[start:text.index("};", start)]
    # 한 줄에 여러 쌍이 있다: KEY: "글" 꼴을 모두 찾는다
    return set(re.findall(r'\b([A-Z][A-Z_]+):\s*"', block))


def test_every_contract_reject_code_has_a_screen_text():
    missing = contract_rejects() - screen_texts()
    assert not missing, f"화면 글이 없는 거절 코드: {sorted(missing)}"


def test_every_fleet_core_reject_constant_is_a_contract_code():
    # 주문 코어 · 관리 명령 거절 상수(REJECT_* · FORCE_*)는 contract request_rejected 코드로 낸다
    text = COMMANDS.read_text(encoding="utf-8")
    codes = set(re.findall(r'^(?:REJECT|FORCE)_[A-Z_]+ = "([A-Z_]+)"', text, re.M))
    assert codes, "commands.py에서 거절 상수를 찾지 못함"
    assert codes <= contract_rejects(), f"contract에 없는 거절 코드: {sorted(codes - contract_rejects())}"
