"""central 시험 틀: 통신 로그를 시험마다 임시 폴더에 쓴다."""
import json
import pathlib

import pytest


@pytest.fixture(autouse=True)
def comm_dir(tmp_path, monkeypatch):
    """통신 로그는 시험마다 임시 폴더에 쓴다 (~/iponic_logs/comm을 어지럽히지 않게).
    CommLog는 만들 때 DEFAULT_DIR을 읽으므로 노드를 만들기 전에 바꿔 둔다."""
    from fleet_core.common import comm_log
    d = str(tmp_path / "comm")
    monkeypatch.setattr(comm_log, "DEFAULT_DIR", d)
    return d


def comm_lines(comm_dir) -> list[dict]:
    """comm_dir 안 모든 jsonl의 호출 줄 (머리 줄 제외)."""
    out = []
    for f in sorted(pathlib.Path(comm_dir).glob("*.jsonl")):
        for raw in f.read_text(encoding="utf-8").splitlines():
            line = json.loads(raw)
            if line.get("kind") != "header":
                out.append(line)
    return out
