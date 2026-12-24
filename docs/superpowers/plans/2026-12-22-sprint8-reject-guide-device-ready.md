# 실물 시험 보완: 거절 안내 · 장치 준비 확인 (B-07 · B-08) 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 관리자 화면에서 누르지 않은 비상정지를 "장치 준비 확인"으로 바꾸고, fleet 거절 영어 문장을 한국어 까닭 · 다음 할 일로 보입니다.

**Architecture:** 판단은 모두 `admin/state.js`의 순수 함수와 `common/words.js`의 글 표에 두고 headless Chromium 시험으로 확인합니다. `app.js`는 그리기만 합니다. 브리지는 `GET /api/admin/commands/{id}` 답에 최종 결과 사건의 fleet 문장(`detail`)을 더하고, 개발자 도구 `abort_trip.py`는 그 문장을 찍습니다. fleet · contract · 비상정지 노드는 바꾸지 않습니다.

**Tech Stack:** 브라우저 ES 모듈(JS), FastAPI · psycopg(Python 3.12), PostgreSQL, pytest, headless Chromium(`run_headless.sh`)

**Spec:** `docs/superpowers/specs/2026-12-22-sprint8-reject-guide-device-ready-design.md` (v0.2, 사용자 12-22 검토 반영 결정)

## Global Constraints

- 브랜치: `feat/sprint8-admin-menu-split`(`da0f1d9`) 위에 `feat/sprint8-reject-guide-device-ready`. 작업 폴더는 이 브랜치를 꺼낸 worktree(실행자가 정함). TT-122(PR #100)가 `dev`에 병합되면 `dev`로 다시 올린다(설계 머리).
- 화면 글에 내부 이름(`BOOT`, `ORDER_STATE` 같은 코드, `fleet`)과 영어 원문을 새로 쓰지 않는다. 안내 글에는 그 상황에서 화면에 실제로 있는 버튼 이름만 쓴다(설계 4-2, v0.2). 표에 맞지 않은 영어 문장은 지금처럼 원문을 남긴다(설계 4-1 ③). 단 `NOT_STOPPED` · `LOCK_RELEASED`는 표에 맞지 않으면 코드 글만 보인다(설계 4-1 v0.2).
- [장치 준비 완료]는 기존 해제 명령 `estop_release`를 그대로 보낸다. 새 HTTP 경로 · 명령을 만들지 않는다.
- `contract.yaml` · `interfaces/` · fleet(`pc/fleet_core`, `pc/fleet_manager`) · 비상정지 노드(`pc/estop`) · DB 스키마(`design/db`)는 바꾸지 않는다.
- HTTP 답 칸을 바꾸면 `docs/설계/인터페이스_명세.md` 같은 줄과 머리 판 · 변경 이력을 같은 커밋에서 고친다(CLAUDE.md 공통 규칙).
- 시험 명령(가상환경 `~/venv/iponic`, 저장소 뿌리에서):
  - 화면: `bash pc/service_bridge/service_bridge/web/static/test/run_headless.sh` → `결과: 통과 N · 실패 0`
  - 브리지: `IFP_PG_DSN=service=ifp_test_admin PYTHONPATH=pc/service_bridge:pc/fleet_core ~/venv/iponic/bin/python -m pytest pc/service_bridge/test -q`
  - DB 없는 단위: `PYTHONPATH=pc/service_bridge:pc/fleet_core ~/venv/iponic/bin/python -m pytest tests/service_bridge/unit -q`
  - ROS 없는 수집(CI와 같음): `env -i HOME=$HOME PATH=/usr/bin:/bin IFP_PG_DSN=service=ifp_test_admin PYTHONPATH=pc/service_bridge:pc/fleet_core ~/venv/iponic/bin/python -m pytest -q --collect-only pc/service_bridge/test tests/service_bridge/unit` 오류 0
  - ruff: `requirements-dev.txt`의 고정 판(`ruff==0.17.6`)으로 바뀐 `.py`만. 예: `uvx ruff@0.17.6 check <파일>`. 이 브랜치가 더한 줄에 새 경고가 없어야 한다.
- 커밋 메시지는 한국어 Conventional Commits, 끝에 `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- 줄 번호는 `da0f1d9` 기준이다. 밀렸으면 함수 이름으로 찾는다.

## Review Focus

1. **첫 스냅샷 전**(`s.estop` null): 판 · 배지가 그려지지 않아야 한다(장치 준비 판이 잠깐 깜빡이면 안 됨) — Task 1 시험.
2. **`active` true인데 `source`가 비었거나 모르는 값**: 누른 정지("비상정지 중")로 보여야 한다 — Task 1 시험.
3. **장치 준비 확인 중 관리자 화면에서 [비상정지]를 누름**: 비상정지 노드는 같은 `stamp`를 돌려주므로 새 값이 오지 않는다. 화면이 누른 정지로 기억해 판이 "비상정지 중"과 [비상정지 해제]로 바뀌어야 한다. 다른 `stamp`의 새 정지 값이 와도 "비상정지 중" — Task 1 시험.
4. **[장치 준비 완료] 뒤 알림 글**: 해제 사건과 명령 완료의 도착 순서가 바뀌어도 머리 알림이 "장치 준비를 확인했습니다…" 하나만 나와야 한다("비상정지를 해제했습니다"가 함께 뜨면 안 됨) — Task 1 시험.
5. **명령이나 코드가 다른 같은 문장**: 표 줄에 맞지 않아야 한다(예: `confirm_clear`의 `is not on the map yet`) — Task 3 시험. GET 답에 결과가 다른 사건(결과 모름 · 수락)의 문장이 섞이지 않아야 한다 — Task 4 시험.

---

### Task 1: 장치 준비 확인 판단 (B-08, `state.js` · `words.js`)

**Files:**
- Modify: `pc/service_bridge/service_bridge/web/static/common/words.js` (`ESTOP_TEXT`)
- Modify: `pc/service_bridge/service_bridge/web/static/admin/state.js`
  - `estopHead` · `estopPanel` · `runModeButton` · `runModeBadge` · 409 ESTOP 글(`:631` 근처) · `estopReleaseRequest` · `startRelease` · `releaseResultText`
  - `finishEstopPress`(`:1018`), `estopOfMsg`(`:37`), `clearedEstopRunError`(`:72`)
  - 새 export `estopKind`, `estopNoticeText`
- Test: `pc/service_bridge/service_bridge/web/static/test/admin.test.js` (`test("estop: …")` 묶음, `withEstop` 도우미 `:1755`, 기존 기대값 `:1763` · `:1766` · `:1790` · `:1795`)

**Interfaces:**
- Produces:
  - `estopKind(e, pressedStamp = null) -> null | "device" | "stop"`(export)
    - `e` null → null
    - `e.active === false` → null
    - `e.active` null → `"device"`
    - `e.active === true && e.source === "BOOT"` → `pressedStamp !== null && e.stamp === pressedStamp`면 `"stop"`, 아니면 `"device"`
    - 그 밖의 `active === true` → `"stop"`
  - 상태 칸 `s.estopPressedStamp`(초기 null)
    - `finishEstopPress`가 `status === 200`이고 그때 `estopKind(s.estop) === "device"`면 `s.estop.stamp`를 적는다.
    - `estopOfMsg`가 정지 값의 `stamp`가 바뀌거나 `active === false`를 받으면 null로 지운다.
    - 판단 함수들은 `estopKind(s.estop, s.estopPressedStamp)`를 쓴다.
  - `estopPanel(s)`가 돌려주는 객체에 `kind`(`"device"` · `"stop"`), `device`(장치 줄 글 또는 null), `release.label`, `release.note`를 더한다. `stop`일 때 값은 지금과 같다. `device` 판의 `robots` 줄은 지금 `estopRobotRow(r, active)`를 그대로 쓴다(설계 5-1 v0.2, 장치 없음이면 `active` false로).
  - `estopReleaseRequest(s, confirmFn)`는 kind가 `"device"`면 `ESTOP_TEXT.deviceConfirm`으로 묻는다.
  - `startRelease`는 해제 칸(`s.commands[ESTOP_KEY]`)에 시작 때의 kind를 `kind`로 적는다.
  - `estopNoticeText(s) -> string | null`(export): `s.estopNotice`가 거짓이면 null. 참이면 해제 칸의 `kind`가 `"device"`면 `ESTOP_TEXT.deviceReleased`, 아니면 `ESTOP_TEXT.released`. 머리 알림 자리(Task 2 `renderEstopHeader`)가 이것만 그린다. `releaseResultText`의 지금 규칙(`done` → null, 이미 해제 → `alreadyReleased`)은 바꾸지 않는다.
  - `clearedEstopRunError`가 지우는 글에 `ESTOP_TEXT.deviceRunBlocked`를 더한다.

- [ ] **Step 1: 시험 쓰기** — `admin.test.js`에 추가하고 기존 기대값을 고친다.

```js
test("estop: 장치 준비 확인 — 장치 없음 · 켜질 때 정지 · 누른 정지", () => {
  eq(estopPanel(initialState()), null);                                     // 스냅샷 전: 그리지 않음
  eq(runModeBadge(initialState()), null);
  const s0 = applyMessage(initialState(), snap({ work_state: { ...ws(), estop: ACTIVE } }));
  const none = withEstop(s0, { active: null, source: "", stamp: null });
  eq(estopPanel(none).kind, "device");
  eq(estopPanel(none).head, "장치 준비를 확인해 주세요");
  eq(estopPanel(none).device, "비상정지 장치: 연결 안 됨");
  ok(!estopPanel(none).release.enabled);
  eq(estopPanel(none).release.label, "장치 준비 완료");
  eq(estopPanel(none).release.note, "비상정지 장치를 켜 주세요");
  const boot = withEstop(s0, { ...ACTIVE, source: "BOOT" });
  eq(estopPanel(boot).kind, "device");
  eq(estopPanel(boot).device, "비상정지 장치: 연결됨");
  ok(estopPanel(boot).release.enabled);
  const odd = withEstop(s0, { ...ACTIVE, source: "" });          // 모르는 source → 누른 정지
  eq(estopPanel(odd).kind, "stop");
  ok(estopPanel(odd).head.startsWith("비상정지 중"));
  ok(!/BOOT|fleet/.test(JSON.stringify(estopPanel(boot))));                 // 내부 이름 없음
});

test("estop: 장치 준비 확인 — [작업 시작] 글 · 배지 · 확인 창", () => {
  const s0 = applyMessage(initialState(), snap({ work_state: { ...ws("PAUSE"), estop: ACTIVE } }));
  const boot = withEstop(s0, { ...ACTIVE, source: "BOOT" });
  const none = withEstop(s0, { active: null, source: "", stamp: null });
  eq(runModeNote(boot, { gotState: true, accountId: 1 }), "장치 준비를 확인한 뒤 시작할 수 있습니다.");
  eq(runModeNote(none, { gotState: true, accountId: 1 }), "장치 준비를 확인한 뒤 시작할 수 있습니다.");
  eq(runModeNote(s0, { gotState: true, accountId: 1 }), ESTOP_TEXT.runBlocked);           // 누른 정지는 그대로
  ok(runModeBadge(boot).includes("장치 준비 확인"));
  ok(!runModeBadge(boot).includes("비상정지"));
  ok(runModeBadge(s0).includes("비상정지"));
  let asked = null;
  estopReleaseRequest(boot, (t) => { asked = t; return false; });
  eq(asked, ESTOP_TEXT.deviceConfirm);
  const r = applyRunModeReply(boot, 409, { code: "ESTOP", detail: { estop: "ACTIVE" } });
  eq(runModeNote(r, { gotState: true, accountId: 1 }), "장치 준비를 확인한 뒤 시작할 수 있습니다.");
  const cleared = withEstop(r, OFF);                                        // 해제 값을 받으면 글이 지워짐
  eq(cleared.runModeError, "");
});

test("estop: 장치 준비 확인 — 관리자 [비상정지] · 새 정지 · 준비 완료 알림", () => {
  const s0 = applyMessage(initialState(), snap({ work_state: { ...ws("PAUSE"), estop: ACTIVE } }));
  const boot = withEstop(s0, { ...ACTIVE, source: "BOOT" });
  // 관리자 화면에서 누름: 노드는 같은 stamp를 돌려주므로 새 값이 오지 않음
  let p = startEstopPress(boot);
  p = finishEstopPress(p, p.estopPressSeq, p.estopUrl, 200);
  eq(estopPanel(p).kind, "stop");
  eq(estopPanel(p).release.label, ESTOP_TEXT.releaseLabel);
  // 다른 stamp의 누른 정지 값을 받음
  const pressed = withEstop(boot, { ...ACTIVE, source: "TABLET", stamp: ACTIVE.stamp + 1 });
  eq(estopPanel(pressed).kind, "stop");
  // [장치 준비 완료] → 해제 값 → 명령 완료(순서 바꿔서도)
  const sent = startRelease(boot, "rid-1");
  const a = applyCommandReply(withEstop(sent, OFF), ESTOP_KEY, 200, { final_result: "ACCEPTED" });
  const b = withEstop(applyCommandReply(sent, ESTOP_KEY, 200, { final_result: "ACCEPTED" }), OFF);
  eq(estopNoticeText(a), ESTOP_TEXT.deviceReleased);
  eq(estopNoticeText(b), ESTOP_TEXT.deviceReleased);
  // 누른 정지 해제는 지금 글
  const sent2 = startRelease(s0, "rid-2");
  eq(estopNoticeText(withEstop(sent2, OFF)), ESTOP_TEXT.released);
});
```

  - 위 코드의 도우미 · 상수 이름(`ACTIVE` · `OFF` · `ws` · `snap` · `startEstopPress` · `applyCommandReply`의 답 모양)은 기존 `estop:` 시험들이 쓰는 것에 맞춘다. 모양이 다르면 같은 뜻으로 고쳐 쓰고 실행 보고에 적는다.
  - `ACTIVE.stamp`가 숫자가 아니면 다른 값 하나를 직접 쓴다.
  - 기존 기대값 고침:
    - `:1763`(`"비상정지 상태를 확인하는 중입니다"` 판 머리)과 `:1766`(BOOT → `"비상정지 중 · 정지 상태로 시작함 · …"`)은 새 head `"장치 준비를 확인해 주세요"`로 고친다.
    - `:1790`(값 모름 `runModeNote`)과 `:1795`(409 UNKNOWN)는 "화면이 가진 `s.estop`으로 글을 고른다"(설계 5-3)에 맞춰 고친다. 화면 값이 장치 없음 · BOOT면 `"장치 준비를 확인한 뒤 시작할 수 있습니다."`, 해제(`OFF`)면 지금처럼 `runBlocked`.

- [ ] **Step 2: 실패 확인** — `bash pc/service_bridge/service_bridge/web/static/test/run_headless.sh` → 새 시험 실패(`estopKind` · `estopNoticeText` 없음 등).

- [ ] **Step 3: 구현** — `words.js` `ESTOP_TEXT`에 더할 글(설계 5-1 · 5-2, 그대로 씀):
  - `deviceHead: "장치 준비를 확인해 주세요"`
  - `deviceNone: "비상정지 장치: 연결 안 됨"`, `deviceUp: "비상정지 장치: 연결됨"`
  - `deviceLabel: "장치 준비 완료"`, `deviceNoneNote: "비상정지 장치를 켜 주세요"`
  - `deviceConfirm: "장치가 준비되었는지 확인합니다. 로봇 주변에 사람이 없는지, 로봇 전원과 연결이 맞는지, 비상정지 버튼을 바로 누를 수 있는지 확인하세요. 이전 상태를 확인할 수 없으니 현장을 확인하세요. 확인 뒤 [작업 시작]을 눌러야 운영이 시작됩니다."`
  - `deviceReleased: "장치 준비를 확인했습니다. 서비스는 정지 상태입니다. [작업 시작]을 누르세요."`
  - `deviceRunBlocked: "장치 준비를 확인한 뒤 시작할 수 있습니다."`
  - 기존 `releaseLabel: "비상정지 해제"`(`words.js:550`, `app.js:1222`가 읽음)는 그대로 둔다. `boot`는 쓰는 곳이 없어지면 지운다.

  `state.js`는 Interfaces대로 고친다.

- [ ] **Step 4: 통과 확인** — `run_headless.sh` → `결과: 통과 N · 실패 0`.

- [ ] **Step 5: 커밋** — `git commit -m "feat(admin): 누르지 않은 정지는 장치 준비 확인 판으로 (B-08)"`

### Task 2: 장치 준비 확인 화면 연결 (B-08, `app.js` · `index.html` · 데모)

**Files:**
- Modify: `pc/service_bridge/service_bridge/web/static/admin/app.js`
  - `renderEstop`(`:1210-1225`)
  - `renderEstopHeader`(`:1198-1208`): `estop-notice`에 `estopNoticeText(s)`를 그린다(지금은 `ESTOP_TEXT.released` 고정).
- Modify: `pc/service_bridge/service_bridge/web/static/admin/index.html` (판 안에 장치 줄 자리 `estop-device` 하나)
- Modify: `pc/service_bridge/service_bridge/web/static/admin/style.css` (`device` 판 경고색, `:192` 근처 판 색 규칙 옆)
- Modify: `pc/service_bridge/service_bridge/web/static/common/demo_scenes.js` (장면 둘: `estop_device_none`, `estop_device_boot`)
- Modify: `pc/service_bridge/service_bridge/web/static/test/demo.test.js` (`:163` 장면 이름 목록에 둘 더함)

**Interfaces:**
- Consumes: Task 1의 `estopPanel(s).kind/device/release.label/release.note`, `estopReleaseRequest`, `estopNoticeText`.

- [ ] **Step 1: 구현**
  - `renderEstop`이 `p.device`를 `estop-device`에 그린다(없으면 숨김).
  - 버튼 글은 `p.release.label || ESTOP_TEXT.releaseLabel`로 한다.
  - 판에 `kind` 클래스를 단다(`device`면 경고색, `stop`이면 지금 색).
  - `renderEstopHeader`는 `estopNoticeText`를 쓴다.
  - 데모 장면은 기존 `estop_off_first` 장면 꼴을 따른다. `work_state.estop`을 `{active:null, source:"", stamp:null}`과 `{active:true, source:"BOOT", stamp}`로 내는 장면 둘을 `views: ["admin"]`으로 더한다.
- [ ] **Step 2: 확인**
  - `run_headless.sh` 통과(`demo.test.js` 장면 목록 포함).
  - headless Chromium으로 `/admin/?demo=estop_device_none`과 `/admin/?demo=estop_device_boot`를 열어 확인한다(`--dump-dom`).
    - 두 장면 모두 "장치 준비를 확인해 주세요"가 있다.
    - 장치 없음 장면은 [장치 준비 완료]가 꺼져 있고 "비상정지 장치를 켜 주세요"가 있다.
    - 콘솔에 `Uncaught`가 없다.
- [ ] **Step 3: 커밋** — `git commit -m "feat(admin): 장치 준비 확인 판 그리기 · 데모 장면 (B-08)"`

### Task 3: 거절 안내 표와 대조 시험 (B-07, `words.js` · `state.js`)

**Files:**
- Modify: `pc/service_bridge/service_bridge/web/static/common/words.js` (`REJECT_GUIDE`, `rejectGuideText`, `commandText` `:174` 근처)
- Modify: `pc/service_bridge/service_bridge/web/static/admin/state.js` (`abortResultText` `:771-779`)
- Create: `pc/service_bridge/service_bridge/web/static/test/reject_guide_cases.json`
- Test: `pc/service_bridge/service_bridge/web/static/test/words.test.js`(거절 글 시험이 있는 쪽), `admin.test.js`(`abortResultText`)
- Create: `tests/service_bridge/unit/test_reject_guide_source.py`

**Interfaces:**
- Produces:
  - `REJECT_GUIDE`: `[{commands: string[], reason: string, match: string, text: string | (detail) => string}]`
  - `rejectGuideText(command, reason, detail) -> string | null`(export). `command`가 줄의 `commands`에 있고 `reason`이 같은 줄 가운데 `detail.includes(match)`인 첫 줄의 글(함수면 `text(detail)`). 없으면 null.
  - `commandText(entry)`의 거절 글 규칙은 설계 4-1 ①②③과 v0.2 `NOT_STOPPED` · `LOCK_RELEASED` 규칙:
    1. 표에 맞으면 `"거절: " + 안내`.
    2. 아니고 코드가 `NOT_STOPPED` · `LOCK_RELEASED`면 `"거절: " + 코드 글`(영어 문장 없음).
    3. 아니고 문장이 한국어면 지금 그대로.
    4. 아니면(영어 · 빈 문장) 지금 그대로(원문 유지).
  - `abortResultText`: 비상정지 보류 분기 다음, `ABORT_REJECT_TEXT` 고정 글 앞에서 `rejectGuideText("abort_trip", c.reason, c.detail)`가 있으면 `"거절: " + 그 글`을 쓴다.
- `reject_guide_cases.json`: `[{commands, reason, match, source, line, sample, expected, source_text?}]`
  - `source`: 저장소 뿌리 기준 경로.
  - `sample`: 그 줄이 만드는 실제 문장 하나(로봇 이름 · 숫자 채움).
  - `expected`: 그 `sample`로 `commandText`가 낼 글 전체(`"거절: …"`).
  - `source_text`: 소스에서 조립되어 `match`가 그대로 없는 줄만(`"not {OUT_OF_SERVICE}"`).

- [ ] **Step 1: 사례 파일 쓰기** — 설계 4-2 표 19줄(v0.2)을 옮긴다.
  - `commands`는 설계 4-2 머리의 명령 키 표대로다. 다시 투입 줄은 `["reinstate", "reinstate_empty", "reinstate_none"]`이다.
  - "복구 중" 줄은 `orchestrator.py:969`(운반 건 명령)와 `:1272`(수동 출고) 두 사례로 나눈다. 둘 다 같은 `match`다.
  - `line`은 지금 소스의 줄 번호다. 순서는 좁은 조각이 먼저다(`bound, clear it first` → `, clear it first`).
  - `expected`의 안내 글은 설계 4-2 "안내(안)" 열 그대로다. 운행 복귀 확인 `NOT_STOPPED`의 `sample`은 `"pode1: it may still be driving to the end of its base for 12 s"`, `expected`는 `"거절: 아직 움직이고 있을 수 있습니다. 12초 뒤 다시 누르세요."`.

- [ ] **Step 2: 실패하는 시험 쓰기**

```js
test("words: 거절 안내 — 사례마다 글 전체", async () => {
  const cases = await (await fetch("./reject_guide_cases.json")).json();
  for (const c of cases) for (const cmd of c.commands)
    eq(commandText({ command: cmd, phase: "rejected", reason: c.reason, detail: c.sample }), c.expected, `${cmd} ${c.match}`);
});
test("words: 거절 안내 — 맞지 않으면 지금 그대로", () => {
  eq(commandText({ command: "reinstate", phase: "rejected", reason: "NOT_READY", detail: "something new" }),
     "거절: 준비 안 됨(NOT_READY) · something new");                        // ④ 원문 유지
  eq(commandText({ command: "reinstate", phase: "rejected", reason: "NOT_READY", detail: "" }),
     "거절: 준비 안 됨(NOT_READY)");                                          // 빈 문장: 지금 글(기존 형식에 맞춤)
  eq(commandText({ command: "force_partial", phase: "rejected", reason: "ORDER_STATE", detail: "T-1: 담은 것이 없음" }),
     "거절: 상태가 맞지 않음(ORDER_STATE) · T-1: 담은 것이 없음");             // ③ 한국어 그대로
  eq(rejectGuideText("confirm_clear", "NOT_READY", "pode1 is not on the map yet, wait until it reports"), null);  // 명령이 다름
  eq(rejectGuideText("reinstate", "ORDER_STATE", "pode1 is not on the map yet, wait until it reports"), null);   // 코드가 다름
  eq(rejectGuideText("confirm_clear", "NOT_STOPPED", "it may still be driving to the end of its base"),
     "아직 움직이고 있을 수 있습니다. 잠시 뒤 다시 누르세요.");                  // 초를 못 꺼냄
  eq(commandText({ command: "reinstate", phase: "rejected", reason: "NOT_STOPPED", detail: "pode1 is moving" }),
     "거절: " + REJECT_TEXT.NOT_STOPPED);                                     // 코드 글만
  eq(commandText({ command: "reinstate", phase: "rejected", reason: "LOCK_RELEASED", detail: "pode1 has its lock released, lock it first" }),
     "거절: " + REJECT_TEXT.LOCK_RELEASED);
});
```

  - 빈 문장 · 코드 글의 정확한 지금 형식(괄호 코드 유무, 상수 이름 `REJECT_TEXT`)은 `words.js`의 지금 `commandText`와 기존 `words.test.js` 기대값에 맞춘다. 지금 출력을 바꾸지 않는 것이 이 단언의 뜻이다.
  - `admin.test.js`에는 `abortResultText` 시험을 더한다. 거절 칸 `{command: "abort_trip", phase: "rejected", reason: "ORDER_STATE", detail: "T-1: pode1 is isolated, waiting for the arm result"}`이면 결과가 `"거절: 로봇이 격리되어 팔 결과를 기다리는 중입니다. 잠시 뒤 다시 누르세요."`다. 표에 없는 한국어 `ORDER_STATE` 문장이면 지금 `ABORT_REJECT_TEXT.ORDER_STATE` 글 그대로다.

```python
# tests/service_bridge/unit/test_reject_guide_source.py — ROS · DB 없이 돎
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
```

  - `REPO`는 `tests/service_bridge/unit/`에서 `parents[3]`이다. 실행 전에 `REPO / "pc"`가 있는지 확인한다.
  - 같은 이름의 시험 파일이 다른 폴더에 없는지 확인한다(pytest 모듈 이름 충돌).
  - `not OUT_OF_SERVICE` 사례에는 `source_text: "not {OUT_OF_SERVICE}"`를 둔다.

- [ ] **Step 3: 실패 확인**
  - headless: `rejectGuideText` 없음으로 실패해야 한다.
  - pytest: 소스 대조 두 시험은 사례 파일만 있으면 통과하는 것이 정상이다. `source_text`를 빼고 돌리면 `not OUT_OF_SERVICE` 사례에서 실패하는지 한 번 확인하고 되돌린다.
- [ ] **Step 4: 구현** — `words.js`에 표 · `rejectGuideText` · `commandText` 규칙, `state.js` `abortResultText`. 운행 복귀 확인 `NOT_STOPPED` 줄의 `text`는 다음 함수다. 시험 명령의 거절 글(`state.js:883` 근처 `TEST_REJECT_TEXT` 길)은 건드리지 않는다.

  ```js
  (d) => {
    const m = /for (\d+) s/.exec(d);
    return m ? `아직 움직이고 있을 수 있습니다. ${m[1]}초 뒤 다시 누르세요.`
             : "아직 움직이고 있을 수 있습니다. 잠시 뒤 다시 누르세요.";
  }
  ```

- [ ] **Step 5: 통과 확인** — headless, DB 없는 단위(`tests/service_bridge/unit`), ROS 없는 수집.
- [ ] **Step 6: 커밋** — `git commit -m "feat(admin): fleet 거절 문장을 한국어 안내로, fleet 소스 대조 시험 (B-07)"`

### Task 4: GET 답에 fleet 문장 싣기 (B-07, 브리지 · 명세 · 화면)

**Files:**
- Modify: `pc/service_bridge/service_bridge/core/admin_commands.py`
  - `AdminCommandView`에 `detail: str = ""`. `frozen=True`(`:171`)이므로 `_view_of`에서 만들 때 넣는다.
  - `get_body`, `read_command`(`:357`)
- Modify: `pc/service_bridge/service_bridge/web/static/admin/state.js` (`applyCommandCheck` `:215`, `:195` 주석)
- Modify: `docs/설계/인터페이스_명세.md` (`:121` GET 줄, 머리 판 v0.27 → v0.28, 변경 이력 한 줄)
- Test: `pc/service_bridge/test/test_admin_commands.py`, `pc/service_bridge/test/test_web.py`(`test_get_admin_command` `:793-799`), `admin.test.js`

**Interfaces:**
- Produces: `GET /api/admin/commands/{request_id}` 200 본문에 `detail`(문자열, 없으면 `""`). POST 답(`body()`)은 바꾸지 않는다.
- `read_command(conn, request_id)`는 명령 행과 문장을 **한 SQL 문**으로 읽는다. 지금 행 읽기 SELECT에 다음 하위 질의를 칸으로 더한다. `admin_action`의 별칭은 지금 쿼리에 맞춘다.

  ```sql
  coalesce((SELECT e.data->>'detail' FROM ws_event e
            WHERE e.type = 'command_result' AND e.data->>'request_id' = a.request_id::text
              AND e.data->>'result' = a.final_result
            ORDER BY e.seq DESC LIMIT 1), '')
  ```

  `request_id` 칸의 타입 · `command_result` 사건의 `result` 키 이름은 `core/commands.py` `write_final`(`:85-89`)에 맞춘다.

- [ ] **Step 1: 실패하는 시험**
  - `test_read_command_adds_trip_status`의 기대 dict에 `"detail": ""`를 더한다.
  - `test_web.py:799`: `assert r.json() == {**posted, "trip_status": "HELD", "detail": ""}`로 고친다. POST 본문(`posted`)에는 `detail`이 없음을 단언한다(`"detail" not in posted`).
  - 새 시험 `test_read_command_carries_fleet_detail`: `place_command` → `record_reply(conn, K1, False, "ORDER_STATE", "pode1 still has a revived or estop hold, finish it first")` → `read_command(conn, K1).get_body()`의 `detail`이 그 문장, `reason == "ORDER_STATE"`.
  - 새 시험 `test_read_command_detail_ignores_events_of_another_result`: 같은 `request_id`에 결과 모름 사건(브리지 `record_unconfirmed`이 쓰는 영어 까닭)을 먼저 남긴 뒤 거절 결과를 기록한다. 결과 모름이 최종이면 `detail`은 그 최종 결과의 사건 글이고, 거절이 최종이면 거절 문장이다. 최종 결과와 다른 결과의 사건 글은 나오지 않는다. 사건이 없는 명령(`place_command`만)은 `""`.
  - `admin.test.js`: 기다리는 명령에 `applyCommandCheck(s, key, {request_id, final_result: "REJECTED", reason: "NOT_READY", detail: "pode1 is not on the map yet, wait until it reports"})` 뒤 `commandText`가 Task 3의 안내 글이다. `detail`이 없는 view는 지금처럼 코드 글이다.
- [ ] **Step 2: 실패 확인** — 브리지 pytest(키 `detail` 없음), headless.
- [ ] **Step 3: 구현** — Interfaces대로. `finalPhase(view.final_result, view.reason, view.detail)`.
- [ ] **Step 4: 명세** — `인터페이스_명세.md:121` 줄 끝 설명에 "`detail`(최종 결과 사건의 로봇 관제 문장, 거절이면 까닭. WS `command_result`와 같음. 없으면 빈 글)"을 더한다. 머리 `(v0.27)` → `(v0.28)` · 수정일 2026-12-22. 변경 이력에 "3.1 GET 관리 명령 답에 `detail` (B-07). contract 변경 없음". 판 번호는 병합 때 다른 8회차 브랜치와 겹치는지 다시 본다.
- [ ] **Step 5: 통과 확인** — 브리지 pytest 전체, headless, 바뀐 `.py` ruff.
- [ ] **Step 6: 커밋** — `git commit -m "feat(bridge): 관리 명령 GET 답에 fleet 거절 문장(detail) (B-07)"`

### Task 5: 개발자 도구 거절 문장 (B-07, `abort_trip.py`)

**Files:**
- Modify: `pc/service_bridge/service_bridge/tools/abort_trip.py` (`:206-207`)
- Test: `pc/service_bridge/test/test_abort_trip.py` (`test_rejected_and_unconfirmed_codes` `:276`, 두 번째 사례는 UNCONFIRMED)

- [ ] **Step 1: 실패하는 시험** — 거절(`ORDER_STATE`) GET 답 세 경우를 따로 단언한다. 셋 다 종료 코드 1이다.
  - `"detail": "T-1: 지금 일부 출고를 받을 상태가 아님"`이 있으면 출력에 코드와 그 문장이 둘 다 있다.
  - `"detail": ""`이면 `거절: ORDER_STATE`만 찍는다.
  - `detail` 칸이 없으면 `거절: ORDER_STATE`만 찍는다.
  - UNCONFIRMED 사례의 기존 단언은 그대로 둔다.
- [ ] **Step 2: 실패 확인** — `PYTHONPATH=pc/service_bridge:pc/fleet_core IFP_PG_DSN=service=ifp_test_admin ~/venv/iponic/bin/python -m pytest pc/service_bridge/test/test_abort_trip.py -q`.
- [ ] **Step 3: 구현** — `return 1, f"거절: {reason}" + (f" · {detail}" if detail else "")` 꼴(`detail = body.get("detail") or ""`).
- [ ] **Step 4: 통과 확인** — 같은 명령, ruff.
- [ ] **Step 5: 커밋** — `git commit -m "feat(tools): abort_trip 거절 때 fleet 문장도 찍음 (B-07)"`

### Task 6: 마무리 확인 (코드 변경 없음)

- [ ] 전체 시험을 돌린다.
  - headless(통과 · 실패 0)
  - `pc/service_bridge/test` 전체
  - `tests/service_bridge/unit`
  - ROS 없는 수집 오류 0
  - 바뀐 `.py` ruff
- [ ] 데모 `/admin/?demo=estop_device_none` · `/admin/?demo=estop_device_boot`로 판 글 · 버튼 상태를 확인한다. 영어 거절 한 건(설계 6장 데모 항목)이 데모 장면에 없으면 Task 3의 `abortResultText` 시험 출력으로 대신하고 그렇다고 적는다.
- [ ] 손 확인(사용자, 실행자는 하지 않음)은 실물 망 시험 세션에서 하고, 결과는 PR 본문에 적는다.
  - 비상정지 장치 없이 브리지를 띄워 "장치 준비를 확인해 주세요"와 꺼진 버튼이 보이는지 확인한다.
  - 장치를 상태 파일 없이 켜고 [장치 준비 완료] → 확인 → [작업 시작] 순으로 진행되는지 확인한다.
  - 장치 준비 확인 중 관리자 [비상정지]를 누르면 "비상정지 중"으로 바뀌는지 확인한다.
- [ ] 넘길 것을 PR 본문에 적는다.
  - TT-122 병합 뒤 `dev`로 다시 올리는 일
  - 박정욱 님 알림: 대조 시험, `force_ship` 문장 버려짐
  - 신초희 님 · 채정민 님 알림: 장치 준비 확인 원칙, 태블릿 누름 한계(설계 5-4)

## 변경 이력

| 날짜 | 판 | 내용 |
|---|---|---|
| 2026-12-22 | v0.2 | 검토자 · Codex 리뷰와 설계 v0.2 반영. 상세는 아래 다섯 줄 |
| | | Task 1: 관리자 [비상정지] 누름 기억(`estopPressedStamp`), 준비 완료 알림은 `estopNoticeText`, `clearedEstopRunError`, 기존 기대값 줄 고침(`:1766` · `:1790` · `:1795`), 두 번째 · 세 번째 시험을 코드로 |
| | | Task 2: `renderEstopHeader` · `style.css` · `demo.test.js`, 데모 장면 키 |
| | | Task 3: 표 19줄, `expected` 전체 비교, `source_text`, 명령 · 코드 불일치 · 빈 문장 · `NOT_STOPPED` · `LOCK_RELEASED` 시험, `abortResultText`, 대조 시험을 `tests/service_bridge/unit/`로 |
| | | Task 4: 최종 결과와 같은 사건만 · 한 SQL 문, `test_web.py:799`, 다른 결과 사건 시험 |
| | | Task 5 · 실행 명령: 경우 셋. 가상환경 · `IFP_PG_DSN` · `PYTHONPATH`, ruff 고정 판 |
| 2026-12-22 | v0.1 | 첫 판 |
