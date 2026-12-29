# ---- 개발자 강제 종료(abort_trip): 0개면 취소, 1개 이상이면 일부 출고, 사유 OPERATOR_ABORT. 재배정 대기 건은 취소 (로드맵 #7, D-05f · D-05f-3, C-04) ----
#     python3 pc/service_bridge/service_bridge/tools/abort_trip.py --account 3 [--url http://<브리지 PC>:8000]
#     python3 .../abort_trip.py --account 3 --trip T-… --stage plan --note "사유"   (묻지 않음)
#     python3 .../abort_trip.py --status <request_id>                                (결과만 다시 읽음)
# 브리지 웹 API만 부른다. 표준 라이브러리만 import하므로 브리지 venv · ROS 없이 `python3 <경로>`로 돈다.
# 종료 코드: 0 처리됨, 1 거절 · 보내지 않음 · 입력 오류, 2 사용법 오류, 3 결과 모름.
# 확인(눈으로 보았는지, 멈춘 단계, 사유)은 이 스크립트에만 있다. 웹은 confirm을 그대로 저장할 뿐이다.
from __future__ import annotations

import argparse
import http.client
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass

DEFAULT_URL = "http://localhost:8000"
STATEMENT = "팔 멈춤 · 작업 구역 빔 확인"
# 설계 4.3 표 순서. 값은 Phody 앱의 단계 이름을 따른다.
STAGES = (
    ("CAPTURE", "인식(캡처 · 물체 찾기)"),
    ("PLAN", "접근 계획(IK · 경로)"),
    ("FINE", "미세조정"),
    ("EXECUTE", "집기 실행(접근 · 하강 · 집기)"),
    ("TO_BASKET", "바구니로 이동"),
    ("PLACE", "바구니에 놓기"),
    ("RETURN", "복귀(놓은 뒤 · 실패 뒤)"),
    ("UNKNOWN", "모름"),
)
ARMS = ("arm_left", "arm_right")
FAULT_WORDS = {"NONE": "정상", "ERROR": "오류", "COMM_LOST": "통신 끊김",
               "OUT_OF_SERVICE": "운행 제외", "RECOVERING": "복구 중"}
RESEND_MAX = 5      # 같은 키로 다시 보내는 횟수 (처음 한 번은 따로)
NOTE_TRIES = 3
DB_ENDED = ("CANCELLED", "PARTIAL", "SHIPPED")   # 강제 종료가 DB에서 끝난 운반 건 상태


@dataclass
class Candidate:
    trip_id: str
    status: str
    pode: str
    arms: tuple          # ((팔 이름, fault), …) 이 운반 건과 이어진 팔 줄 전부 (WORK 두 팔이 같은 건을 가진다)
    placed: int
    ordered: int


# ---- HTTP ----
def http_json(method, url, body=None, headers=None, timeout=3.0):
    """(상태, 본문 JSON). 망 오류 · 시간 초과는 (0, None), HTTP 오류는 (상태, 본문 또는 None)."""
    data = json.dumps(body).encode() if body is not None else None
    h = {"Accept": "application/json", **(headers or {})}
    if data is not None:
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        try:
            raw = e.read()
        except (OSError, http.client.HTTPException):
            raw = b""
        status = e.code
    except (OSError, http.client.HTTPException, ValueError):
        return 0, None
    try:
        return status, json.loads(raw)
    except ValueError:
        return status, None


# ---- 목록 ----
def candidates(snapshot):
    """담는 중(FILLING) · 보류(HELD) · 재배정 대기(FILLING_PAUSE, 로봇 없음)이거나 팔 줄과 이어진 운반 건."""
    linked = {}
    for r in snapshot.get("robots", []):
        if r.get("robot_id") in ARMS and r.get("trip_id"):
            linked.setdefault(r["trip_id"], []).append((r["robot_id"], r.get("fault") or ""))
    out = []
    for t in snapshot.get("trips", []):
        arms = tuple(sorted(linked.get(t.get("trip_id"), ()), key=lambda a: ARMS.index(a[0])))
        parked = t.get("status") == "FILLING_PAUSE" and not t.get("robot_id")
        if t.get("status") not in ("FILLING", "HELD") and not parked and not arms:
            continue
        items = t.get("items") or []
        out.append(Candidate(
            trip_id=t["trip_id"], status=t.get("status", ""), pode=t.get("robot_id") or "",
            arms=arms,
            placed=sum(i.get("qty_placed", 0) for i in items),
            ordered=sum(i.get("qty_ordered", 0) for i in items)))
    return out


def arm_names(c):
    """confirm.arm에 기록하는 값: 이어진 팔 이름을 쉼표로 이은 문자열. 없으면 빈 문자열."""
    return ",".join(a for a, _ in c.arms)


def arm_text(c):
    if not c.arms:
        return "-"
    return ", ".join(f"{a}({FAULT_WORDS.get(f, f)})" for a, f in c.arms)


def valid_note(text):
    return len(text.strip()) >= 5


# ---- 확인 ----
def _ask(input_fn, prompt):
    """입력 끝(EOF, 터미널 없음)은 빈 입력으로 본다."""
    try:
        return input_fn(prompt)
    except EOFError:
        return ""


def _warn(c, out):
    if c.arms and all(f == "NONE" for _, f in c.arms):
        print("  앱이 살아 있으면 앱의 개발자 강제 종료를 쓰세요. fleet이 거절할 수 있습니다.", file=out)
    if not c.arms and c.status == "FILLING":
        print("  팔을 알 수 없습니다(fleet 상태가 브리지에 오지 않을 수 있음). 현장의 두 팔을 모두 확인하세요.", file=out)


def ask_confirm(c, input_fn, out):
    """안전 확인 · 단계 · 사유를 묻는다. confirm dict, 그만두면 None."""
    print(f"\n{c.trip_id} · {c.pode or '-'} · {arm_text(c)} 을 개발자 강제 종료(abort_trip)합니다.", file=out)
    # 보류 0개도 취소(Q-27, 2026-12-05, 연동 시험 R-2). 교환 중 보류만 개수와 상관없이 일부 출고
    zero = ("0개면 취소됩니다. 교환 중이던 건은 개수와 상관없이 일부 출고로 끝납니다"
            if c.status == "HELD" else "0개면 취소됩니다")
    if c.status == "FILLING_PAUSE":
        print("  재배정 대기 건은 취소됩니다.", file=out)
    else:
        print(f"  담은 것 {c.placed}개는 출고, 남은 {c.ordered - c.placed}개는 못 담음이 됩니다. ({zero}) 사유는 OPERATOR_ABORT.", file=out)
    _warn(c, out)
    print("  팔이 멈추고 작업 구역이 빈 것을 눈으로 확인한 뒤에만 계속하세요. (그만두려면 Enter)", file=out)
    print("어느 단계에서 멈춘 것으로 추측되나요?", file=out)
    for i in range(0, len(STAGES), 3):
        print("  " + "    ".join(f"{n}) {STAGES[n - 1][1]}" for n in range(i + 1, min(i + 3, len(STAGES)) + 1)), file=out)
    ans = _ask(input_fn, "번호: ").strip()
    if not ans:
        print("그만둡니다. 아무것도 보내지 않았습니다.", file=out)
        return None
    if not (ans.isdigit() and 1 <= int(ans) <= len(STAGES)):
        print(f"1-{len(STAGES)} 중에서 골라야 합니다. 아무것도 보내지 않았습니다.", file=out)
        return None
    stage = STAGES[int(ans) - 1][0]
    for _ in range(NOTE_TRIES):
        note = _ask(input_fn, "사유나 본 것을 적어 주세요 (5글자 이상): ")
        if not note:
            print("그만둡니다. 아무것도 보내지 않았습니다.", file=out)
            return None
        if valid_note(note):
            return {"method": "interactive", "stage": stage, "note": note.strip(),
                    "arm": arm_names(c), "statement": STATEMENT}
        print("  5글자 이상 적어 주세요.", file=out)
    print("설명이 모자라 아무것도 보내지 않았습니다.", file=out)
    return None


# ---- 보내기 · 결과 읽기 ----
def send(base, account, trip_id, confirm, key, sleep=time.sleep):
    body = {"account_id": account, "trip_id": trip_id, "via": "script", "confirm": confirm}
    status, resp = 0, None
    for n in range(RESEND_MAX + 1):
        if n:
            sleep(1.0)
        status, resp = http_json("POST", f"{base}/api/admin/commands/abort_trip", body,
                                 {"Idempotency-Key": key})
        if status not in (0, 503):
            break
    return status, resp


def _hint(request_id):
    return f"다시 확인: python3 {os.path.abspath(__file__)} --status {request_id}"


def wait_result(base, request_id, limit_s=45.0, step_s=1.0, sleep=time.sleep, clock=time.monotonic):
    """final_result가 찰 때까지 읽는다. (종료 코드, 보여 줄 한 줄)."""
    start = clock()
    seen = ""
    accepted = False
    last_ts = ""
    while True:
        status, body = http_json("GET", f"{base}/api/admin/commands/{request_id}")
        if status == 200 and body:
            seen = body.get("result", "") or seen
            final = body.get("final_result", "")
            if final == "ACCEPTED":
                # fleet이 받은 뒤 DB가 끝 상태이거나 운반 중(TRANSPORTING)으로 넘어갔는지로 본다. 1개 이상이면 HELD → TRANSPORTING
                # → … → PARTIAL로 가므로 진행 중 상태도 DB 반영됨이다. 상태가 비면 계속 기다린다.
                ts = body.get("trip_status") or ""
                if ts in DB_ENDED:
                    return 0, f"fleet이 받음 → 처리됨. 운반 건 상태 {ts}"
                if ts == "TRANSPORTING":
                    return 0, (f"fleet이 받음 → DB 반영됨(운반 중으로 넘어감). 지금 {ts}, 출고가 끝나면 PARTIAL. "
                               f"다시 확인: --status {request_id}")
                accepted = True
                last_ts = ts or last_ts
            if final == "REJECTED":
                detail = body.get("detail") or ""
                return 1, f"거절: {body.get('reason') or '-'}" + (f" · {detail}" if detail else "")
            if final in ("UNCONFIRMED", "TIMEOUT"):
                return 3, f"결과 모름({final}). request_id {request_id}. {_hint(request_id)}"
        if status == 404:
            code = (body or {}).get("code", "UNKNOWN_REQUEST") if isinstance(body, dict) else "UNKNOWN_REQUEST"
            return 1, f"브리지에 이 request_id가 없습니다({code}). 보내지지 않았습니다. request_id {request_id}"
        if clock() - start >= limit_s:
            break
        sleep(step_s)
    if accepted:
        return 3, (f"fleet은 받았으나 DB는 아직 {last_ts or 'HELD'}. 교환 중이던 건은 교환이 끝날 때까지 HELD일 수 있음 — "
                   "잠시 뒤 --status로 다시 확인. 계속 HELD면 알림(LATE_REPORT)을 확인(설계 검토 사항 Q-29). "
                   f"request_id {request_id}. {_hint(request_id)}")
    now = f"지금 상태 {seen}" if seen else "결과를 읽지 못했습니다"
    return 3, f"결과 모름: {now}. request_id {request_id}. {_hint(request_id)}"


# ---- main ----
def _parser():
    p = argparse.ArgumentParser(description="개발자 강제 종료: 담는 중 · 보류 · 재배정 대기 운반 건을 끝냄(0개 취소, 1개 이상 일부 출고, 사유 OPERATOR_ABORT)")
    p.add_argument("--url", help=f"브리지 웹 주소 (기본: IPONIC_WEB_URL, 없으면 {DEFAULT_URL})")
    p.add_argument("--account", help="관리자 계정 번호 (기본: IPONIC_ADMIN_ACCOUNT)")
    p.add_argument("--trip", help="운반 건 번호 (주면 고르기를 건너뜀)")
    p.add_argument("--stage", help="멈춘 단계 (" + " · ".join(s for s, _ in STAGES) + "). --trip과 함께 주면 묻지 않음")
    p.add_argument("--note", help="사유 (--stage 쓸 때, 5글자 이상)")
    p.add_argument("--status", metavar="REQUEST_ID", help="보내지 않고 결과만 다시 읽음")
    p.add_argument("--wait", type=float, default=45.0, help="결과를 기다리는 초 (기본 45)")
    return p


def _pick(cs, input_fn, out):
    print("진행 중인 운반 건 (담는 중 · 보류 · 재배정 대기):", file=out)
    for i, c in enumerate(cs, 1):
        print(f"  {i}) {c.trip_id}  {'재배정 대기' if c.status == 'FILLING_PAUSE' else '담는 중' if c.status == 'FILLING' else '담는 중 · 보류' if c.status == 'HELD' else c.status}  {c.pode or '-'}  {arm_text(c)}  담음 {c.placed} / 주문 {c.ordered}", file=out)
    if len(cs) == 1:
        ans = _ask(input_fn, "번호를 고르세요 [1-1] (Enter = 1): ").strip() or "1"
    else:
        ans = _ask(input_fn, f"번호를 고르세요 [1-{len(cs)}]: ").strip()
    if ans.isdigit() and 1 <= int(ans) <= len(cs):
        return cs[int(ans) - 1]
    print("번호를 고르지 않아 아무것도 보내지 않았습니다.", file=out)
    return None


def main(argv=None, input_fn=input, out=sys.stdout, sleep=time.sleep, clock=time.monotonic):
    try:
        a = _parser().parse_args(argv)
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else 2
    base = (a.url or os.environ.get("IPONIC_WEB_URL") or DEFAULT_URL).rstrip("/")

    if a.status:
        code, line = wait_result(base, a.status, a.wait, sleep=sleep, clock=clock)
        print(line, file=out)
        return code

    acct = a.account or os.environ.get("IPONIC_ADMIN_ACCOUNT")
    try:
        account = int(acct)
    except (TypeError, ValueError):
        print("계정 번호가 필요합니다(관리자 화면 주소의 ?account= 값). --account 또는 IPONIC_ADMIN_ACCOUNT", file=out)
        return 2
    flag_mode = bool(a.trip and a.stage)
    stage = None
    if a.stage:
        stage = next((s for s, _ in STAGES if s == a.stage.upper()), None)
        if stage is None:
            print(f"--stage는 {' · '.join(s for s, _ in STAGES)} 중 하나여야 합니다.", file=out)
            return 2
    if flag_mode and not valid_note(a.note or ""):
        print("--note는 앞뒤 공백을 뺀 5글자 이상이어야 합니다. 아무것도 보내지 않았습니다.", file=out)
        return 1

    status, snap = http_json("GET", f"{base}/api/snapshot?view=admin")
    if status != 200 or not isinstance(snap, dict):
        print(f"{base} 에서 목록을 읽지 못했습니다(상태 {status}). 브리지 주소(--url)를 확인하세요.", file=out)
        return 1
    cs = candidates(snap)
    if not cs:
        print("진행 중인 운반 건(담는 중 · 보류 · 재배정 대기)이 없습니다.", file=out)
        return 1
    if a.trip:
        c = next((x for x in cs if x.trip_id == a.trip), None)
        if c is None:
            print(f"{a.trip} 은 목록에 없습니다(담는 중 · 보류 · 재배정 대기만 보냄). 아무것도 보내지 않았습니다.", file=out)
            return 1
    else:
        c = _pick(cs, input_fn, out)
        if c is None:
            return 1

    if flag_mode:
        confirm = {"method": "flag", "stage": stage, "note": a.note.strip(), "arm": arm_names(c), "statement": STATEMENT}
        print(f"{c.trip_id} · {c.pode or '-'} · {arm_text(c)} 을 개발자 강제 종료(abort_trip)합니다(단계 {stage}).", file=out)
        _warn(c, out)
    else:
        confirm = ask_confirm(c, input_fn, out)
        if confirm is None:
            return 1

    key = str(uuid.uuid4())
    try:
        return _send_and_wait(base, account, c, confirm, key, a.wait, out, sleep, clock)
    except KeyboardInterrupt:
        print(f"\n중단했습니다. 결과 모름: 보냈는지 알 수 없습니다. request_id {key}. {_hint(key)}", file=out)
        return 3


def _send_and_wait(base, account, c, confirm, key, wait_s, out, sleep, clock):
    status, resp = send(base, account, c.trip_id, confirm, key, sleep=sleep)
    if status not in (200, 202):
        if status in (0, 503):
            print(f"결과 모름: 보냈는지 확인하지 못했습니다. request_id {key}. {_hint(key)}", file=out)
            return 3
        r = resp or {}
        print(f"거절({status}) {r.get('code', '')}: {r.get('message', '')}", file=out)
        return 1
    rid = (resp or {}).get("request_id", key)
    print(f"보냄 (request_id {rid}). 결과를 기다립니다…", file=out)
    code, line = wait_result(base, rid, wait_s, sleep=sleep, clock=clock)
    print(line, file=out)
    return code


if __name__ == "__main__":
    sys.exit(main())
