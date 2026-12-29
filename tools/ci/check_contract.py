#!/usr/bin/env python3
"""contract.yaml 준수 검사 (정적 검사, ROS 없이 돔). 설명: docs/CI_안내.md

코드를 실행하지 않고 읽기만 해서, ROS 통신 이름 · 타입 · QoS의 원본인
interfaces/fleet_interfaces/contract.yaml과 어긋나는 곳을 찾는다.

등급
  심각  확실히 어긋남. 하나라도 있으면 종료 코드 1 (CI 실패)
  주의  어긋났을 수 있음(오탐 가능). 보여 주기만 함
  참고  W2. 보여 주기만 함
  준수  심각 · 주의가 하나도 없음

검사
  C1 심각  코드가 contract에서 찾는 키(contract.name("hello") 등)가 contract.yaml에 없음
  C2 심각  contract.yaml 자체가 틀림: 키 중복, 없는 QoS 프로필, QoS 값 오류(reliability · durability · depth),
           없는 fleet_interfaces 타입 파일
  C3 심각  (--base를 주었을 때) 인터페이스(.msg/.srv/.action, contract 내용)를 바꾼 PR에
           명세 · contract version이 같이 바뀌지 않음 (IR-90). 커밋된 것만 비교한다
  W0 주의  파이썬 문법 오류라 파일을 읽지 못함
  W1 주의  contract 키 없이 토픽 · 서비스 이름을 문자열로 직접 씀: create_publisher(T, "/이름", ...) 등
  W2 참고  contract에 있지만 코드에서 찾지 못한 키 (변수로 넘기면 안 보임. 실패 아님)

쓰는 법
  python3 tools/ci/check_contract.py                       # 지금 파일만 검사 (C1, C2, W1, W2)
  python3 tools/ci/check_contract.py --base origin/dev     # PR처럼 바뀐 파일도 비교 (C3 추가)
"""
from __future__ import annotations

import argparse
import ast
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
CONTRACT = "interfaces/fleet_interfaces/contract.yaml"
SPEC = "docs/설계/인터페이스_명세.md"
IFACE_DIR = "interfaces/fleet_interfaces"
IFACE_KINDS = ("msg", "srv", "action")
SECTIONS = ("topics", "services", "actions")
# QoS 프로필에 쓸 수 있는 값 (fleet_core.common.contract.to_ros_qos가 ROS 이름으로 바꿀 수 있는 것)
RELIABILITY = {"reliable", "best_effort", "system_default", "best_available"}
DURABILITY = {"volatile", "transient_local", "system_default", "best_available"}

# 검사할 코드 폴더. 시험 코드는 일부러 틀린 키를 쓰기도 하므로 뺀다.
SCAN_ROOTS = ("arm", "pc", "pode", "sim")
SKIP_PARTS = {"test", "tests", "build", "install", "log", "__pycache__"}
# Nav2 · 센서 · 하드웨어 표준 토픽을 쓰는 실물 패키지는 contract 대상이 아니다.
SKIP_PACKAGES = {"pode/podeamr"}
# contract 밖의 ROS 표준 이름 (W1에서 뺌)
STANDARD_NAMES = {
    "/clock", "clock", "/tf", "tf", "/tf_static", "tf_static", "/cmd_vel", "cmd_vel",
    "/odom", "odom", "/scan", "scan", "/map", "map", "/parameter_events", "/rosout",
}
LOOKUPS = ("name", "qos", "type")
# contract 객체로 보는 이름(소문자 비교). 그 밖에는 load_contract()를 받은 이름만
CONTRACT_NAMES = {"contract", "_contract", "contract_obj"}
CREATORS = {"create_publisher", "create_subscription", "create_client", "create_service"}
ACTION_CREATORS = {"ActionClient", "ActionServer"}


@dataclass(frozen=True)
class Finding:
    grade: str  # "심각" | "주의" | "참고"
    rule: str
    path: str
    line: int
    message: str


# ---------------------------------------------------------------- contract.yaml

def load_yaml(text: str) -> dict:
    data = yaml.safe_load(text)
    return data if isinstance(data, dict) else {}


def version_of(text: str) -> str | None:
    """version을 글자 그대로 읽는다. (YAML은 1.10을 숫자 1.1로 읽어 버린다)"""
    m = re.search(r"^version:\s*[\"']?([^\s\"'#]+)", text, re.M)
    return m.group(1) if m else None


def version_key(v: str | None) -> tuple:
    try:
        return tuple(int(x) for x in (v or "").split("."))
    except ValueError:
        return ()


def contract_keys(data: dict) -> list[tuple[str, dict]]:
    out = []
    for section in SECTIONS:
        for entry in data.get(section) or []:
            if isinstance(entry, dict) and "key" in entry:
                out.append((str(entry["key"]), entry))
    return out


def check_contract_file(repo: Path, data: dict) -> list[Finding]:
    found: list[Finding] = []
    raw_profiles = data.get("qos_profiles") or {}
    profiles = set(raw_profiles.keys())
    for name, prof in raw_profiles.items():
        if not isinstance(prof, dict):
            found.append(Finding("심각", "C2", CONTRACT, 0, f"QoS 프로필 `{name}`의 형식이 틀렸습니다"))
            continue
        rel, dur, depth = prof.get("reliability"), prof.get("durability"), prof.get("depth")
        if rel not in RELIABILITY:
            found.append(Finding("심각", "C2", CONTRACT, 0,
                                 f"QoS 프로필 `{name}`의 reliability `{rel}`는 쓸 수 없는 값입니다. "
                                 f"쓸 수 있는 값: {', '.join(sorted(RELIABILITY))}"))
        if dur not in DURABILITY:
            found.append(Finding("심각", "C2", CONTRACT, 0,
                                 f"QoS 프로필 `{name}`의 durability `{dur}`는 쓸 수 없는 값입니다. "
                                 f"쓸 수 있는 값: {', '.join(sorted(DURABILITY))}"))
        if isinstance(depth, bool) or not isinstance(depth, int) or depth < 1:
            found.append(Finding("심각", "C2", CONTRACT, 0,
                                 f"QoS 프로필 `{name}`의 depth `{depth}`는 1 이상의 정수여야 합니다"))
    seen: set[str] = set()
    for key, entry in contract_keys(data):
        if key in seen:
            found.append(Finding("심각", "C2", CONTRACT, 0, f"같은 키가 두 번 있습니다: `{key}`"))
        seen.add(key)
        qos = entry.get("qos")
        if qos is not None and qos not in profiles:
            found.append(Finding("심각", "C2", CONTRACT, 0,
                                 f"키 `{key}`의 QoS `{qos}`가 qos_profiles에 없습니다"))
        typ = str(entry.get("type", ""))
        parts = typ.split("/")
        if len(parts) == 3 and parts[0] == "fleet_interfaces" and parts[1] in IFACE_KINDS:
            if not (repo / IFACE_DIR / parts[1] / f"{parts[2]}.{parts[1]}").is_file():
                found.append(Finding("심각", "C2", CONTRACT, 0,
                                     f"키 `{key}`의 타입 `{typ}` 파일이 {IFACE_DIR}/{parts[1]}/에 없습니다"))
    return found


# ---------------------------------------------------------------- 코드 읽기

def python_files(repo: Path) -> list[Path]:
    files = []
    for root in SCAN_ROOTS:
        for p in sorted((repo / root).rglob("*.py")):
            rel = p.relative_to(repo).as_posix()
            if SKIP_PARTS & set(p.relative_to(repo).parts):
                continue
            if any(rel == pkg or rel.startswith(pkg + "/") for pkg in SKIP_PACKAGES):
                continue
            files.append(p)
    return files


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_dotted(node.value)}.{node.attr}"
    if isinstance(node, ast.Call):
        return _dotted(node.func) + "()"
    return "?"


def _last(name: str) -> str:
    return name.rsplit(".", 1)[-1]


def _first_str(call: ast.Call) -> ast.Constant | None:
    if call.args and isinstance(call.args[0], ast.Constant) and isinstance(call.args[0].value, str):
        return call.args[0]
    return None


class KeyUses(ast.NodeVisitor):
    """contract에서 키로 찾는 곳과, 이름을 글자 그대로 쓴 곳을 모은다."""

    def __init__(self) -> None:
        self.contract_vars: set[str] = set()   # load_contract()를 받은 이름(마지막 부분)
        self.aliases: set[str] = set()         # name = self.contract.name 같은 별명
        self.wrappers: dict[str, int] = {}     # def _qos(self, key): ... contract.qos(key) -> 키 인자 위치
        self.keys: list[tuple[str, int]] = []
        self.literals: list[tuple[str, str, int]] = []

    # 1차: 별명 · 감싼 함수 찾기
    def collect(self, tree: ast.AST) -> None:
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                if _last(_dotted(node.value.func)) in ("load_contract", "Contract"):
                    for t in node.targets:
                        self.contract_vars.add(_last(_dotted(t)))
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Attribute):
                if node.value.attr in LOOKUPS and self._is_contract(node.value.value):
                    for t in node.targets:
                        if isinstance(t, ast.Name):
                            self.aliases.add(t.id)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                params = [a.arg for a in node.args.args if a.arg not in ("self", "cls")]
                for sub in ast.walk(node):
                    if (isinstance(sub, ast.Call) and self._is_lookup(sub.func) and sub.args
                            and isinstance(sub.args[0], ast.Name) and sub.args[0].id in params):
                        self.wrappers[node.name] = params.index(sub.args[0].id)

    def _is_contract(self, node: ast.AST) -> bool:
        last = _last(_dotted(node))
        return last.lower() in CONTRACT_NAMES or last in self.contract_vars

    def _wrapper_key(self, node: ast.Call) -> ast.Constant | None:
        """감싼 함수 호출이면 키 인자를 돌려준다. self.f(...) 또는 f(...)만 인정(re.sub 같은 남의 함수 제외)."""
        func = node.func
        if isinstance(func, ast.Name):
            name = func.id
        elif (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name)
              and func.value.id in ("self", "cls")):
            name = func.attr
        else:
            return None
        idx = self.wrappers.get(name)
        if idx is None or idx >= len(node.args):
            return None
        arg = node.args[idx]
        return arg if isinstance(arg, ast.Constant) and isinstance(arg.value, str) else None

    def _is_lookup(self, func: ast.AST) -> bool:
        if isinstance(func, ast.Attribute) and func.attr in LOOKUPS:
            return self._is_contract(func.value)
        if isinstance(func, ast.Name):
            return func.id in self.aliases
        return False

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        arg = _first_str(node) if self._is_lookup(func) else self._wrapper_key(node)
        if arg is not None:
            self.keys.append((arg.value, node.lineno))
        name_node = None
        callee = _last(_dotted(func))
        if callee in CREATORS and len(node.args) >= 2:
            name_node = node.args[1]
        elif callee in ACTION_CREATORS and len(node.args) >= 3:
            name_node = node.args[2]
        if (isinstance(name_node, ast.Constant) and isinstance(name_node.value, str)
                and name_node.value not in STANDARD_NAMES):
            self.literals.append((callee, name_node.value, node.lineno))
        self.generic_visit(node)


def check_code(repo: Path, keys: set[str]) -> tuple[list[Finding], set[str]]:
    found: list[Finding] = []
    used: set[str] = set()
    for path in python_files(repo):
        rel = path.relative_to(repo).as_posix()
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        except SyntaxError as e:
            found.append(Finding("주의", "W0", rel, e.lineno or 0, f"파이썬 문법 오류라 읽지 못했습니다: {e.msg}"))
            continue
        v = KeyUses()
        v.collect(tree)
        v.visit(tree)
        for key, line in v.keys:
            used.add(key)
            if key not in keys:
                found.append(Finding("심각", "C1", rel, line,
                                     f"contract.yaml에 없는 키를 씁니다: `{key}`"))
        for callee, name, line in v.literals:
            found.append(Finding("주의", "W1", rel, line,
                                 f"{callee}에 이름을 키 없이 직접 씁니다: `{name}`. 다른 노드와 주고받는 이름이면 contract.yaml에 넣고 키로 찾으세요(IR-01)"))
    return found, used


# ---------------------------------------------------------------- PR 비교 (IR-90)

def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True,
                          capture_output=True, text=True).stdout


def _show(repo: Path, rev: str) -> str | None:
    try:
        return git(repo, "show", f"{rev}:{CONTRACT}")
    except subprocess.CalledProcessError:
        return None


def check_diff(repo: Path, base: str, head: str) -> list[Finding]:
    try:
        merge_base = git(repo, "merge-base", base, head).strip()
        changed = set(git(repo, "-c", "core.quotepath=false", "diff", "--name-only",
                          merge_base, head).splitlines())
    except subprocess.CalledProcessError as e:
        return [Finding("심각", "C3", CONTRACT, 0,
                        f"기준 `{base}`와 `{head}`를 비교하지 못했습니다: {(e.stderr or '').strip()}")]
    iface = sorted(p for p in changed
                   if any(p.startswith(f"{IFACE_DIR}/{k}/") and p.endswith(f".{k}")
                          for k in IFACE_KINDS))
    if not iface and CONTRACT not in changed:
        return []
    old_text, new_text = _show(repo, merge_base), _show(repo, head)
    if new_text is None:
        return [Finding("심각", "C3", CONTRACT, 0, f"`{head}`에 {CONTRACT}이 없습니다")]
    old = load_yaml(old_text) if old_text else {}
    new = load_yaml(new_text)
    body_changed = ({k: v for k, v in old.items() if k != "version"}
                    != {k: v for k, v in new.items() if k != "version"})
    if not iface and not body_changed:
        return []  # 주석 · 빈 줄만 바뀜
    found: list[Finding] = []
    what = ", ".join(iface + ([CONTRACT] if body_changed else []))
    if SPEC not in changed:
        found.append(Finding("심각", "C3", SPEC, 0,
                             f"인터페이스가 바뀌었는데({what}) 명세가 그대로입니다. {SPEC}도 같이 고치세요(IR-90)"))
    old_v, new_v = version_of(old_text or ""), version_of(new_text)
    if iface and CONTRACT not in changed:
        found.append(Finding("심각", "C3", CONTRACT, 0,
                             f"인터페이스 파일이 바뀌었는데({', '.join(iface)}) contract.yaml이 그대로입니다. "
                             "바뀐 항목과 version을 contract.yaml에 반영하세요(IR-90)"))
    elif old_text is not None and not version_key(new_v) > version_key(old_v):
        found.append(Finding("심각", "C3", CONTRACT, 0,
                             f"contract 내용이 바뀌었는데 version이 올라가지 않았습니다({old_v} → {new_v}). "
                             "version을 올리고(예: 1.0 → 1.1) 변경 이력 주석을 적으세요(IR-90)"))
    return found


# ---------------------------------------------------------------- 출력

def report(findings: list[Finding], unused: list[str], used_count: int, key_count: int) -> int:
    serious = [f for f in findings if f.grade == "심각"]
    warns = [f for f in findings if f.grade == "주의"]
    in_actions = os.environ.get("GITHUB_ACTIONS") == "true"
    for f in serious + warns:
        where = f"{f.path}:{f.line}" if f.line else f.path
        print(f"[{f.grade}] {f.rule} {where}  {f.message}")
        if in_actions:
            kind = "error" if f.grade == "심각" else "warning"
            loc = f"file={f.path}" + (f",line={f.line}" if f.line else "")
            print(f"::{kind} {loc},title=contract 준수 {f.rule} ({f.grade})::{f.message}")
    grade = "심각" if serious else ("주의" if warns else "준수")
    summary = (f"contract 준수 검사: {grade} (심각 {len(serious)} · 주의 {len(warns)}) — "
               f"contract 키 {key_count}개 중 코드에서 찾은 키 {used_count}개")
    print(summary)
    if unused:
        print(f"[참고] W2 코드에서 찾지 못한 contract 키 {len(unused)}개(변수로 넘기면 안 보임, 실패 아님): "
              + ", ".join(unused))
    step = os.environ.get("GITHUB_STEP_SUMMARY")
    if step:
        with open(step, "a", encoding="utf-8") as fh:
            fh.write(f"### {summary}\n\n")
            if serious or warns:
                fh.write("| 등급 | 검사 | 위치 | 내용 |\n|---|---|---|---|\n")
                for f in serious + warns:
                    fh.write(f"| {f.grade} | {f.rule} | `{f.path}:{f.line}` | {f.message} |\n")
            fh.write("\n")
    return 1 if serious else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", type=Path, default=REPO, help="저장소 폴더 (기본: 이 파일 기준)")
    ap.add_argument("--base", help="비교할 기준 커밋 · 브랜치 (예: origin/dev). 주면 C3도 검사")
    ap.add_argument("--head", default="HEAD", help="비교할 대상 (기본 HEAD)")
    args = ap.parse_args(argv)
    repo = args.repo.resolve()

    try:
        data = load_yaml((repo / CONTRACT).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as e:
        return report([Finding("심각", "C2", CONTRACT, 0, f"contract.yaml을 읽지 못했습니다: {e}")], [], 0, 0)
    keys = {k for k, _ in contract_keys(data)}
    findings = check_contract_file(repo, data)
    code, used = check_code(repo, keys)
    findings += code
    if args.base:
        findings += check_diff(repo, args.base, args.head)
    unused = sorted(keys - used)
    return report(findings, unused, len(used & keys), len(keys))


if __name__ == "__main__":
    sys.exit(main())
