// ---- admin/state.js 시험 ----
import { test, eq, ok } from "./harness.js";
import { resolveAdminPage, adminAlertBadge, resetLedgerRead, initialState, applyMessage, columns, robotCards, centralBadge,
  startCommand, applyCommandReply, applyCommandCheck, commandView, commandRetry, commandsToCheck,
  runModeButton, runModeBadge, runModeRequest, applyRunModeReply, alertItems,
  tripButtons, holdButtons, reinstateBlockedByHold, remainingOf, markMissingForm, manualShipForm, canSend, confirmOf,
  closeView, closeStartSig, closeRequestKey, countPayload, keepDrafts, savedCountsFor, needsRefill, refillDraft, sentFields, settleSaved, unsavedRows, leaveWarning, recountWarning, closeAlertRowView, confirmAlertRows, RECOUNT_WARN_PRODUCTS, closeErrorText, countRowState, RECOUNT_WARN_TEXT, COUNT_GUIDE_TEXT, closeConfirmText, ledgerHidden, ledgerNote, ledgerCells, ledgerReply, ledgerVisible, confirmCountsOf, outboundAllowed,
  missingTarget, sendPayload, outboundToOpen, outboundReady, outboundForm, outboundResult, outboundKey, OUTBOUND_WAIT_MS,
  applyRole, modeButtons, systemModeRequest, applySystemModeReply, switchView, testBanner, cancelRequest, applyCancelReply,
  abortRowsVisible, abortPayload, abortResultText, abortKey, abortPlaced,
  estopPanel, sameStamp, ESTOP_KEY, startRelease, estopReleaseRequest, releaseResultText, estopPressText, runModeNote,
  estopValueChanged, startEstopPress, finishEstopPress, estopPressView, estopKind, estopNoticeText,
  isRlTrip, isolationZones, testMenuVisible, testRows, forceConfirm, forcePayload, chargeEndPayload, chargeEndConfirm, testResultText, testKey, testBusy, reinstateSendBlocked,
  COMMAND_WAIT_MS, COMMAND_SLOW_MS, markCommandSlow, dialogSlowText, sendWithSlowMark,
  focusTarget, findFocus, FOCUS_PAGE, clearZones,
  stockRows, inboundForm, inboundResult, inboundDisabled, outboundReasons, recordLabel, STOCK_HIDDEN_TEXT, resumable } from "../admin/state.js";
import { alertTimeText, LEDGER_TYPE_TEXT, LEDGER_REASON_TEXT, LEDGER_TEXT, pauseReasonText, adminStatusText, CONFIRM_TEXT, OUTBOUND_REASONS, OUTBOUND_TEXT,
  SWITCH_CONFIRM_TEXT, SWITCH_CANCEL_CONFIRM_TEXT, SWITCH_CANCEL_ERROR_TEXT, SWITCH_MISSING_TEXT, SWITCH_PHASE_TEXT, SWITCHING_TEXT, SWITCH_ERROR_TEXT, TEST_BANNER_TEXT,
  CONFIRM_CLEAR_UNKNOWN, CONFIRM_CLEAR_COMM_LOST, parseKeeps, FOCUS_TEXT, ABORT_STATEMENT, ABORT_STAGES, ABORT_REJECT_TEXT, ABORT_ERROR_TEXT, FORCE_KEYS, TEST_ERROR_TEXT, REINSTATE_HOLD_NOTE, ESTOP_TEXT, COMMAND_TEXT,
  INBOUND_REASONS, INBOUND_TEXT } from "../common/words.js";
import { SCENES } from "../common/demo_scenes.js";

const P = [
  { product_id: 1, name: "미니멘토스", stock_qty: 12 },
  { product_id: 2, name: "과즙팡", stock_qty: 5 },
];
const trip = (trip_id, order_id, status, robot_id = null) =>
  ({ trip_id, order_id, status, robot_id, items: [{ product_id: 1, qty_ordered: 2, qty_placed: 0, qty_missing: 0 }] });
// work_state에 estop이 없으면 해제값을 넣음(기존 [작업 시작] 시험이 그대로 통과하도록). 시험이 estop을 넘기면 그 값
const ESTOP_OFF = { active: false, source: "ADMIN", stamp: { sec: 1, nanosec: 0 } };
const snap = (data) => ({ type: "snapshot", data: { orders: [], trips: [], robots: [], stock: { items: P }, ...data,
  work_state: { estop: ESTOP_OFF, ...(data && data.work_state ? data.work_state : { system_mode: "NORMAL", central: "RUNNING" }) } } });
const ids = (cards) => cards.map(c => c.tripId);

test("admin: 칸 나누기", () => {
  const m = SCENES.many.init("admin");
  const s = applyMessage(initialState(), { type: "snapshot", data: m.data });
  const c = columns(s);
  eq(c.action.map(x => x.statusText), ["담기 일시 중지", "주문 처리 보류"]);
  eq(c.done.map(x => x.statusText), ["출고됨"]);
  eq(c.received.length, 1); eq(c.progress.length, 1);
  eq(s.mode, "NORMAL");
});

test("admin: trip_changed로 칸 옮김", () => {
  let s = applyMessage(initialState(), snap({
    orders: [{ order_id: "O-1", status: "RECEIVED", created_at: "2026-11-26T09:00:00+09:00" }],
    trips: [trip("O-1-1", "O-1", "RECEIVED")],
  }));
  eq(ids(columns(s).received), ["O-1-1"]);
  s = applyMessage(s, { type: "trip_changed", data: trip("O-1-1", "O-1", "ASSIGNED", "pode1") });
  eq(columns(s).received.length, 0);
  eq(columns(s).progress[0].robotId, "pode1");
  eq(columns(s).progress[0].statusText, "배정됨");
});

test("admin: 운반 건 없는 주문도 카드", () => {
  const s = applyMessage(initialState(), snap({
    orders: [{ order_id: "O-9", status: "RECEIVED", created_at: "x", items: [{ product_id: 2, qty: 3 }] }],
  }));
  const c = columns(s).received;
  eq(c.length, 1); eq(c[0].tripId, null); eq(c[0].orderId, "O-9");
  ok(c[0].itemsText.includes("과즙팡"));
  const s2 = applyMessage(s, { type: "order_changed", data: { order_id: "O-9", status: "CANCELLED" } });
  eq(columns(s2).done.length, 1);
});

test("admin: 모르는 상태 값은 진행 중 칸에 원래 값으로", () => {
  const s = applyMessage(initialState(), snap({ orders: [{ order_id: "O-1", status: "NEW" }], trips: [trip("O-1-1", "O-1", "NEW")] }));
  eq(columns(s).progress.map(c => c.statusText), ["NEW"]);
});

test("admin: 주문 시각 · 운반 번호 순", () => {
  const s = applyMessage(initialState(), snap({
    orders: [{ order_id: "B", status: "X", created_at: "2" }, { order_id: "A", status: "X", created_at: "1" }],
    trips: [trip("B-1", "B", "FILLING"), trip("A-2", "A", "FILLING"), trip("A-1", "A", "FILLING")],
  }));
  eq(ids(columns(s).progress), ["A-1", "A-2", "B-1"]);
});

test("admin: robots 0대면 빈 목록", () => eq(robotCards(initialState()), []));

test("admin: 오류 로봇 카드", () => {
  let s = applyMessage(initialState(), snap({ robots: [
    { robot_id: "pode1", fsm_state: "IDLE", fault: "NONE", battery: 82, trip_id: "" },
    { robot_id: "pode2", fsm_state: "MOVING", fault: "ERROR", battery: 30, trip_id: "O-1-1" },
  ] }));
  const r = robotCards(s);
  eq(r[0], { robotId: "pode1", text: "대기", tone: "ok", sub: "배터리 82%", openTripId: null });
  eq(r[1].tone, "bad"); eq(r[1].sub, "O-1-1"); eq(r[1].text, "오류");
  s = applyMessage(s, { type: "robots", data: { robots: [] } });
  eq(robotCards(s), []);
});

test("admin: 재고 한 줄", () => {
  let s = applyMessage(initialState(), snap({}));
  eq(stockRows(s).map(r => [r.name, r.stockText]), [["미니멘토스", "12"], ["과즙팡", "5"]]);
  s = applyMessage(s, { type: "stock", data: { items: [{ product_id: 7, stock_qty: 1 }] } });
  eq(stockRows(s).map(r => [r.name, r.stockText]), [["상품 7", "1"]]);
});

test("admin: 배터리는 반올림, 숫자가 아니면 —", () => {
  const s = applyMessage(initialState(), snap({ robots: [
    { robot_id: "a", fsm_state: "IDLE", fault: "NONE", battery: 86.30000305175781, trip_id: "" },
    { robot_id: "b", fsm_state: "IDLE", fault: "NONE", battery: null, trip_id: "" },
    { robot_id: "c", fsm_state: "IDLE", fault: "NONE", trip_id: "" },
  ] }));
  eq(robotCards(s).map(r => r.sub), ["배터리 86%", "배터리 —", "배터리 —"]);
});

test("admin: central 표시 네 값 (스냅샷 · work_state)", () => {
  const want = {
    CONNECTING: { text: "주문 처리: 연결 중", tone: "warn" },
    SYNCING: { text: "주문 처리: 주문판 갱신 중", tone: "warn" },
    RUNNING: { text: "주문 처리: 실행 중", tone: "ok" },
    LOST: { text: "주문 처리: 연결 안 됨", tone: "bad" },
  };
  for (const [v, w] of Object.entries(want)) {
    const s = applyMessage(initialState(), snap({ work_state: { system_mode: "NORMAL", central: v } }));
    eq(centralBadge(s), w);
  }
  let s = applyMessage(initialState(), snap({}));
  eq(s.central, "RUNNING");
  s = applyMessage(s, { type: "work_state", data: { system_mode: "NORMAL", central: "SYNCING" } });
  eq(centralBadge(s), want.SYNCING);
  eq(s.mode, "NORMAL");
  ok(Object.keys(s.trips).length === 0);
  s = applyMessage(s, { type: "work_state", data: { system_mode: "NORMAL", central: "LOST" } });
  eq(centralBadge(s), want.LOST);
});

test("admin: central 칸이 없으면 표시 없음", () => {
  eq(centralBadge(initialState()), null);
  const s = applyMessage(initialState(), snap({ work_state: { system_mode: "NORMAL" } }));
  eq(centralBadge(s), null);
});

test("admin: 데모 장면에도 central 값", () => {
  for (const name of ["many", "maintenance"]) {
    const m = SCENES[name].init("admin");
    eq(m.data.work_state.central, "RUNNING");
  }
});

// ---- 관리 명령 버튼 · 결과 (로드맵 #5) ----
const held = () => applyMessage(initialState(), snap({ trips: [trip("T-1", "O-1", "HELD")] }));
const sent = (s = held()) => applyCommandReply(startCommand(s, "T-1", "force_partial", "R-1"), "T-1", 202, { request_id: "R-1" });
const cmsg = (request_id, result, reason = "") => ({ type: "command_result", data: { request_id, command: "force_partial", target: "T-1", result, reason, detail: "" } });

test("admin: 버튼은 HELD 운반 건에만", () => {
  const s = held();
  eq(commandView(s, "T-1", "trip", "HELD").show, true);
  eq(commandView(s, "T-1", "trip", "FILLING").show, false);
  eq(commandView(s, "T-1", "trip", "HELD").label, "일부 출고 강제 처리");
  eq(commandView(s, "T-1", "trip", "HELD").command, "force_partial");
});
test("admin: 기다리는 동안 버튼 꺼짐", () => {
  let s = startCommand(held(), "T-1", "force_partial", "R-1");
  let v = commandView(s, "T-1", "trip", "HELD");
  eq(v.enabled, false); eq(v.text, "보내는 중…");
  s = applyCommandReply(s, "T-1", 202, { request_id: "R-1" });
  v = commandView(s, "T-1", "trip", "HELD");
  eq(v.enabled, false); eq(v.text, "보내는 중…");
});
test("admin: command_result 반영 · 다른 번호 무시", () => {
  let s = sent();
  const same = applyMessage(s, cmsg("R-X", "ACCEPTED"));
  eq(commandView(same, "T-1", "trip", "HELD").text, "보내는 중…");
  s = applyMessage(s, cmsg("R-1", "ACCEPTED"));
  const v = commandView(s, "T-1", "trip", "HELD");
  eq(v.text, "처리됨"); eq(v.enabled, true);
});
test("admin: 거절 사유 말", () => {
  let s = applyMessage(sent(), cmsg("R-1", "REJECTED", "ORDER_STATE"));
  eq(commandView(s, "T-1", "trip", "HELD").text, "거절: 상태가 맞지 않음(ORDER_STATE)");
  s = applyMessage(sent(), cmsg("R-1", "REJECTED", ""));
  eq(commandView(s, "T-1", "trip", "HELD").text, "거절: 로봇 관제와 연결 안 됨");
});
test("admin: UNCONFIRMED는 결과 모름", () => {
  const s = applyMessage(sent(), cmsg("R-1", "UNCONFIRMED"));
  eq(commandView(s, "T-1", "trip", "HELD").text, "결과 모름 (확인 필요)");
  eq(commandView(applyMessage(sent(), cmsg("R-1", "TIMEOUT")), "T-1", "trip", "HELD").text, "결과 모름 (확인 필요)");
});
test("admin: 30초 확인", () => {
  const txt = (view) => commandView(applyCommandCheck(sent(), "T-1", view), "T-1", "trip", "HELD").text;
  eq(txt({ result: "ACCEPTED", final_result: null }), "로봇 관제가 받음 · 결과 기다림");
  eq(txt({ result: "SENT", final_result: null }), "결과 모름 (확인 필요)");
  eq(txt({ result: "REJECTED", final_result: "REJECTED", reason: "NOT_FOUND" }), "거절: 운반 건 없음(NOT_FOUND)");
  eq(txt({ result: "ACCEPTED", final_result: "ACCEPTED" }), "처리됨");
  // 그 사이 command_result가 먼저 왔으면 확인 결과로 덮지 않음
  const done = applyMessage(sent(), cmsg("R-1", "ACCEPTED"));
  eq(commandView(applyCommandCheck(done, "T-1", { result: "SENT", final_result: null }), "T-1", "trip", "HELD").text, "처리됨");
});
test("admin: 202가 아니면 보내지 못함", () => {
  const s = applyCommandReply(startCommand(held(), "T-1", "force_partial", "R-1"), "T-1", 503, { code: "BUSY" });
  const v = commandView(s, "T-1", "trip", "HELD");
  eq(v.text, "보내지 못함: BUSY"); eq(v.enabled, true);
  const n = applyCommandReply(startCommand(held(), "T-1", "force_partial", "R-1"), "T-1", 0, null);
  eq(commandView(n, "T-1", "trip", "HELD").text, "보내지 못함: 0");
});
test("admin: HELD를 벗어난 운반 건도 기다리던 결과 글은 남음", () => {
  let s = sent();
  s = applyMessage(s, { type: "trip_changed", data: trip("T-1", "O-1", "FILLING", "pode1") });
  const v = commandView(s, "T-1", "trip", s.trips["T-1"].status);
  eq(v.show, false); eq(v.text, "보내는 중…");
  ok(applyMessage(s, { type: "snapshot", data: { trips: [] } }).commands["T-1"], "스냅샷이 기다리던 명령을 지우지 않음");
});
test("admin: 팔 ERROR 카드에만 장애 처리 완료", () => {
  const s = initialState();
  const v = commandView(s, "arm_left", "robot", "ERROR");
  eq(v.show, true); eq(v.label, "장애 처리 완료"); eq(v.command, "fault_resolved"); eq(v.text, null);
  eq(commandView(s, "pode1", "robot", "ERROR").show, false);
  eq(commandView(s, "arm_right", "robot", "ERROR").show, true);
  eq(commandView(s, "arm_ship", "robot", "ERROR").command, "manual_ship"); // 출고 팔은 장애 처리 완료가 아니라 수동 출고 완료
  eq(commandView(s, "arm_left", "robot", "IDLE").show, false);
});

test("admin: 결과가 202보다 먼저 와도 결과를 지킴", () => {
  for (const [res, reason, text] of [["REJECTED", "ORDER_STATE", "거절: 상태가 맞지 않음(ORDER_STATE)"], ["ACCEPTED", "", "처리됨"], ["UNCONFIRMED", "", "결과 모름 (확인 필요)"]]) {
    let s = applyMessage(startCommand(held(), "T-1", "force_partial", "R-1"), cmsg("R-1", res, reason));
    s = applyCommandReply(s, "T-1", 202, { request_id: "R-1" });
    const v = commandView(s, "T-1", "trip", "HELD");
    eq(v.text, text); eq(v.enabled, true);
  }
});
test("admin: 거절 까닭(detail)이 결과 글에 나옴 · 30초 확인은 코드 글만", () => {
  const dmsg = (reason, detail) => ({ type: "command_result", data: { request_id: "R-1", command: "force_partial", target: "T-1", result: "REJECTED", reason, detail } });
  let s = applyMessage(sent(), dmsg("ORDER_STATE", "팔 재시작 뒤 [복구]를 먼저 누르세요"));
  eq(commandView(s, "T-1", "trip", "HELD").text, "거절: 상태가 맞지 않음(ORDER_STATE) · 팔 재시작 뒤 [복구]를 먼저 누르세요");
  s = applyMessage(sent(), dmsg("INVALID_REQUEST", "멘토스 뺀 수 3가 남은 수 2보다 큼"));
  eq(commandView(s, "T-1", "trip", "HELD").text, "거절: 요청이 맞지 않음(INVALID_REQUEST) · 멘토스 뺀 수 3가 남은 수 2보다 큼");
  // detail이 없는 GET 답: 코드 글만
  const g = applyCommandCheck(sent(), "T-1", { result: "REJECTED", final_result: "REJECTED", reason: "ORDER_STATE" });
  eq(commandView(g, "T-1", "trip", "HELD").text, "거절: 상태가 맞지 않음(ORDER_STATE)");
  // GET 답에 detail이 실리면(B-07) 재연결 뒤에도 안내 글이 나옴
  const gd = applyCommandCheck(sent(), "T-1", { request_id: "R-1", result: "REJECTED", final_result: "REJECTED", reason: "NOT_READY",
    detail: "pode1 is recovering after a fleet restart, wait" });
  const gt = commandView(gd, "T-1", "trip", "HELD").text;
  ok(gt.includes("복구하는 중") && !gt.includes("NOT_READY"), gt);
  // 다시 누르면(새 키) 앞 거절 까닭은 남지 않음
  s = applyMessage(startCommand(s, "T-1", "force_partial", "R-2"), { type: "command_result",
    data: { request_id: "R-2", command: "force_partial", target: "T-1", result: "REJECTED", reason: "ORDER_STATE", detail: "" } });
  eq(commandView(s, "T-1", "trip", "HELD").text, "거절: 상태가 맞지 않음(ORDER_STATE)");
});
test("admin: 30초 확인이 실패하면 결과 모름", () => {
  for (const view of [null, undefined]) {
    const v = commandView(applyCommandCheck(sent(), "T-1", view), "T-1", "trip", "HELD");
    eq(v.text, "결과 모름 (확인 필요)"); eq(v.enabled, true);
  }
  // 이미 끝난 항목은 실패한 확인으로 덮지 않음
  const done = applyMessage(sent(), cmsg("R-1", "ACCEPTED"));
  eq(commandView(applyCommandCheck(done, "T-1", null), "T-1", "trip", "HELD").text, "처리됨");
});
test("admin: 망 오류 · 503은 같은 창에서 다시 보내기, 그 밖은 창을 닫음", () => {
  const f = (status, body) => commandRetry(applyCommandReply(startCommand(held(), "T-1", "force_partial", "R-1"), "T-1", status, body), "T-1");
  eq(f(0, null), true); eq(f(503, { code: "BUSY" }), true);
  eq(f(409, { code: "X" }), false); eq(f(403, { code: "FORBIDDEN" }), false); eq(f(404, { code: "NOT_FOUND" }), false);
  eq(f(202, {}), false);
  eq(commandRetry(initialState(), "T-1"), false);
});
test("admin: 스냅샷 뒤 확인이 필요한 항목은 waiting뿐", () => {
  let s = startCommand(held(), "T-1", "force_partial", "R-1");
  eq(commandsToCheck(s), []);
  s = applyCommandReply(s, "T-1", 202, {});
  s = applyMessage(s, snap({ trips: [trip("T-1", "O-1", "HELD")] }));
  eq(commandsToCheck(s), [{ key: "T-1", requestId: "R-1" }]);
  eq(commandsToCheck(applyCommandCheck(s, "T-1", null)), []);
});

// ---- 작업 모드 (로드맵 #9) ----
const wsOf = (run_mode, run_mode_applied = true) =>
  applyMessage(initialState(), snap({ work_state: { system_mode: "NORMAL", central: "RUNNING", run_mode, run_mode_applied } }));

test("admin: 작업 모드 버튼 글", () => {
  eq(runModeButton(wsOf("RUN")), { label: "서비스 정지", mode: "PAUSE", confirm: true });
  eq(runModeButton(wsOf("PAUSE")), { label: "작업 시작", mode: "RUN", confirm: false });
  eq(runModeButton(applyMessage(initialState(), snap())), null);   // 칸 없음
  eq(runModeButton(initialState()), null);
  // work_state 사건으로도 바뀜 (칸이 없으면 지난 값)
  const s = applyMessage(wsOf("RUN"), { type: "work_state", data: { system_mode: "NORMAL", central: "RUNNING", run_mode: "PAUSE", run_mode_applied: false } });
  eq(runModeButton(s).mode, "RUN");
  eq(applyMessage(s, { type: "work_state", data: { system_mode: "NORMAL", central: "LOST" } }).runMode, "PAUSE");
});

test("admin: 정지 배지 · 반영 대기", () => {
  eq(runModeBadge(wsOf("PAUSE", true)).text, "서비스 정지");
  eq(runModeBadge(wsOf("PAUSE", false)).text, "서비스 정지 전달 중");
  eq(runModeBadge(wsOf("RUN", false)).text, "작업 시작 전달 중");
  eq(runModeBadge(wsOf("RUN", true)), null);
  eq(runModeBadge(initialState()), null);
  const withClose = (s, phase) => ({ ...s, close: { close_id: 1, phase } });
  eq(runModeBadge(withClose(wsOf("PAUSE", true), "COUNTING")).text, "서비스 정지 · 마감");
  eq(runModeBadge(withClose(wsOf("PAUSE", true), "WAIT_HOLD")).text, "서비스 정지 · 마감");
  eq(runModeBadge(withClose(wsOf("PAUSE", true), "CONFIRMED")).text, "서비스 정지");
  eq(runModeBadge(withClose(wsOf("PAUSE", true), "CANCELLED")).text, "서비스 정지");
  eq(runModeBadge(withClose(initialState(), "COUNTING")).text, "마감");
  eq(runModeBadge(withClose(wsOf("RUN", true), "CONFIRMED")), null);
});

test("admin: 확인 창 취소면 요청 없음", () => {
  eq(runModeRequest(wsOf("RUN"), () => false), null);
  eq(runModeRequest(wsOf("RUN"), () => true), { mode: "PAUSE" });
  let called = 0;
  eq(runModeRequest(wsOf("PAUSE"), () => { called++; return false; }), { mode: "RUN" });
  eq(called, 0);
  eq(runModeRequest(initialState(), () => true), null);
});

test("admin: 202 답이 버튼을 바꿈", () => {
  const s = applyRunModeReply(wsOf("RUN"), 202, { run_mode: "PAUSE", changed: true, applied: false });
  eq(runModeButton(s).label, "작업 시작");
  eq(s.runModeApplied, false);
  eq(s.runModeError, "");
});

test("admin: 202 답이 WS보다 늦어도 WS의 반영 값을 되돌리지 않음", () => {
  // WS가 먼저 PAUSE(applied=true)를 알린 뒤 202 본문(applied:false)이 도착
  const s = applyRunModeReply(wsOf("PAUSE", true), 202, { run_mode: "PAUSE", changed: true, applied: false });
  eq(s.runMode, "PAUSE");
  eq(s.runModeApplied, true);
});

test("admin: central LOST여도 작업 모드 버튼은 있음", () => {
  const s = applyMessage(wsOf("RUN"), { type: "work_state", data: { system_mode: "NORMAL", central: "LOST" } });
  eq(s.central, "LOST");
  ok(runModeButton(s) !== null, "LOST에서 버튼 null");
});

test("admin: 작업 모드 보내기 실패는 사람 말", () => {
  for (const [st, b] of [[0, null], [503, { code: "BUSY" }], [403, { code: "NOT_ADMIN" }],
    [400, { code: "INVALID_REQUEST" }], [404, { code: "NOT_FOUND" }], [409, { code: "IDEMPOTENCY_CONFLICT" }]]) {
    const s = applyRunModeReply(wsOf("RUN"), st, b);
    eq(s.runMode, "RUN"); ok(s.runModeError.length > 0, String(st));
  }
});

// ---- 열린 알림 · 보류 사유 (S10) ----
const al = (alert_id, code, created_at, level = "WARN") =>
  ({ alert_id, level, code, message: `m${alert_id}`, order_id: null, trip_id: null, robot_id: null, product_id: null, detail: null, created_at });

test("admin: 스냅샷 알림 최근 순", () => {
  const s = applyMessage(initialState(), snap({ alerts: [
    al(1, "LATE_REPORT", "2026-12-02T09:00:00+09:00", "INFO"),
    al(3, "NEGATIVE_STOCK", "2026-12-02T11:00:00+09:00", "ERROR"),
    al(2, "LOW_STOCK", "2026-12-02T10:00:00+09:00"),
    al(4, "LATE_REPORT", "2026-12-02T11:00:00+09:00", "INFO"),
  ] }));
  const a = alertItems(s);
  eq(a.map(x => x.alertId), [4, 3, 2, 1]);
  eq(a[1].title, "재고 부족 출고");
  eq(a.map(x => x.tone), ["ok", "bad", "warn", "ok"]);
  ok(a[1].text.length > 0 && a[1].text !== "m3");
  eq(a[1].raw, "m3");
  eq(alertItems(applyMessage(initialState(), snap({}))), []);
});

test("admin: 알림 시각은 짧게 (같은 날 시:분:초, 다른 날 월-일 시:분)", () => {
  const mk = (d) => applyMessage(initialState(), snap({ alerts: [al(1, "LOW_STOCK", d.toISOString())] }));
  const at = new Date(2026, 11, 2, 11, 0, 0);
  eq(alertItems(mk(at), new Date(2026, 11, 2, 23, 0, 0))[0].at, "11:00:00");
  eq(alertItems(mk(at), new Date(2026, 11, 3, 9, 0, 0))[0].at, "12-02 11:00");
});

test("admin: alert_raised 위에 더함 · 같은 번호 무시", () => {
  let s = applyMessage(initialState(), snap({ alerts: [al(1, "LOW_STOCK", "2026-12-02T09:00:00+09:00")] }));
  s = applyMessage(s, { type: "alert_raised", data: al(2, "NEGATIVE_STOCK", "2026-12-02T10:00:00+09:00", "ERROR") });
  eq(alertItems(s).map(x => x.alertId), [2, 1]);
  s = applyMessage(s, { type: "alert_raised", data: al(2, "NEGATIVE_STOCK", "2026-12-02T10:00:00+09:00", "ERROR") });
  eq(alertItems(s).length, 2);
});

test("admin: alert_resolved로 뺌", () => {
  let s = applyMessage(initialState(), snap({ alerts: [al(1, "LOW_STOCK", "2026-12-02T09:00:00+09:00"), al(2, "LATE_REPORT", "2026-12-02T10:00:00+09:00")] }));
  s = applyMessage(s, { type: "alert_resolved", data: { alert_id: 2, code: "LATE_REPORT", resolved_at: "2026-12-02T11:00:00+09:00" } });
  eq(alertItems(s).map(x => x.alertId), [1]);
  s = applyMessage(s, { type: "alert_resolved", data: { alert_id: 99, code: "X", resolved_at: "" } });
  eq(alertItems(s).length, 1);
});

test("admin: 보류 사유 말", () => {
  const hold = (status, hold_reason) => applyMessage(initialState(), snap({
    orders: [{ order_id: "O-1", status, created_at: "2026-12-02T09:00:00+09:00" }],
    trips: [{ ...trip("T-1", "O-1", status), hold_reason }],
  }));
  const card = (s) => [].concat(...Object.values(columns(s))).find(c => c.tripId === "T-1");
  eq(card(hold("HELD", "ARM_FAULT")).holdText, "보류 · 팔 장애");
  eq(card(hold("HELD", "X")).holdText, "보류");
  eq(card(hold("HELD", null)).holdText, "보류");
  eq(card(hold("FILLING", "ARM_FAULT")).holdText, null);
});

test("admin: 결과 모름은 카드와 알림 목록 둘 다, 거절은 카드만", () => {
  let s = applyMessage(initialState(), snap({ trips: [trip("T-1", "O-1", "HELD"), trip("T-2", "O-2", "HELD")] }));
  s = applyCommandReply(startCommand(s, "T-1", "force_partial", "R-1"), "T-1", 202, {});
  s = applyCommandReply(startCommand(s, "T-2", "force_partial", "R-2"), "T-2", 202, {});
  s = applyMessage(s, { type: "command_result", data: { request_id: "R-1", command: "force_partial", target: "T-1", result: "UNCONFIRMED", reason: "", detail: "" } });
  s = applyMessage(s, { type: "alert_raised", data: al(5, "COMMAND_UNCONFIRMED", "2026-12-02T10:00:00+09:00") });
  eq(commandView(s, "T-1", "trip", "HELD").text, "결과 모름 (확인 필요)");
  eq(alertItems(s).length, 1);
  eq(alertItems(s)[0].title, "관리 명령 결과 모름");
  s = applyMessage(s, { type: "command_result", data: { request_id: "R-2", command: "force_partial", target: "T-2", result: "REJECTED", reason: "ORDER_STATE", detail: "" } });
  ok(commandView(s, "T-2", "trip", "HELD").text.startsWith("거절: "));
  eq(alertItems(s).length, 1);
});

test("demo: 장면 held 스냅샷에 알림 하나, many의 HELD에 hold_reason", () => {
  const h = applyMessage(initialState(), { type: "snapshot", data: SCENES.held.init("admin").data });
  eq(alertItems(h).map(x => x.title), ["Pode pode1 · 재고 부족 출고"]);
  const m = SCENES.many.init("admin").data.trips.find(t => t.status === "HELD");
  eq(m.hold_reason, "ARM_FAULT");
});

// ---- C-03: 담기 일시 중지 · 재배정 대기 · 팔 상태 모름 · 가용 재고 (설계 4-5) ----
const PM = [
  { product_id: 1, name: "멘토스", stock_qty: 12, available_qty: 12 },
  { product_id: 2, name: "초코바", stock_qty: 5, available_qty: 5 },
];
const ptrip = (robot_id, placed = [0, 0], extra = {}) => ({
  trip_id: "T-9", order_id: "O-9", status: "FILLING_PAUSE", robot_id, pause_reason: "RECOGNITION_ERROR",
  items: [{ product_id: 1, qty_ordered: 3, qty_placed: placed[0], qty_missing: 0 },
          { product_id: 2, qty_ordered: 1, qty_placed: placed[1], qty_missing: 0 }],
  ...extra,
});
const pst = (t, robots = []) => applyMessage(initialState(), snap({
  stock: { items: PM }, orders: [{ order_id: "O-9", status: t.status, created_at: "1" }], trips: [t], robots,
}));
const cardOf = (s, id = "T-9") => [].concat(...Object.values(columns(s))).find(c => c.tripId === id);
const labels = (s, id = "T-9") => tripButtons(s, cardOf(s, id)).map(b => b.label);
const armRow = (robot_id, fault, trip_id) => ({ robot_id, fsm_state: "ERROR", fault, battery: 100, trip_id });

test("admin: 재배정 대기 카드", () => {
  for (const rid of [null, ""]) {
    const s = pst(ptrip(rid));
    const c = cardOf(s);
    eq(c.headText, "재배정 대기 · Pode 풀림");
    eq(c.sideText, "인식 오류");
    eq(c.placedText, "담음 0");
    eq(labels(s), ["담기 재개", "보충 불가"]);
    eq(tripButtons(s, c).map(b => [b.command, b.kind]), [["resume_fill", "resume_fill"], ["resume_fill", "mark_missing"]]);
    eq(columns(s).action.map(x => x.tripId), ["T-9"]);
  }
});

test("admin: 작업대 대기 카드", () => {
  const s = pst(ptrip("pode_2", [1, 1]));
  const c = cardOf(s);
  eq(c.headText, "담기 일시 중지 · pode_2 작업대 대기");
  eq(c.placedText, "담음 2");
  eq(labels(s), ["담기 재개", "보충 불가"]);
  eq(c.statusText, "담기 일시 중지");   // 칸 색(data-status)은 그대로
});

test("admin: pause_reason 없으면 사유 글 없음, 다른 상태 카드는 머리 글 = 상태 글", () => {
  eq(cardOf(pst(ptrip(null, [0, 0], { pause_reason: null }))).sideText, null);
  const c = cardOf(pst({ ...ptrip("pode1"), status: "TRANSPORTING" }));
  eq(c.headText, "운반 중"); eq(c.sideText, null); eq(c.placedText, null);
});

test("admin: 두 버튼은 같은 명령 칸, 보내는 중이면 둘 다 꺼짐", () => {
  let s = pst(ptrip(null));
  let v = commandView(s, "T-9", "trip", "FILLING_PAUSE");
  eq(v.show, true); eq(v.buttons.map(b => b.label), ["담기 재개", "보충 불가"]); eq(v.enabled, true);
  s = startCommand(s, "T-9", "resume_fill", "R-1", "mark_missing");
  v = commandView(s, "T-9", "trip", "FILLING_PAUSE");
  eq(v.enabled, false); eq(v.buttons.length, 2);
});

test("admin: 팔 상태 모름 버튼", () => {
  const filling = ptrip("pode_1", [0, 0], { status: "FILLING", pause_reason: null });
  let s = pst(filling, [armRow("arm_left", "COMM_LOST", "T-9")]);
  eq(labels(s), ["일부 출고 강제 처리"]);
  eq(tripButtons(s, cardOf(s))[0].command, "force_partial");
  eq(cardOf(s).sideText, "팔 상태 모름");
  eq(commandView(s, "T-9", "trip", "FILLING").show, true);
  s = pst(filling, [armRow("arm_right", "COMM_LOST", "T-9")]);
  eq(labels(s), ["일부 출고 강제 처리"]);
  // 다른 운반 건 · 장애 없음 · 팔이 아닌 로봇이면 없음
  for (const r of [armRow("arm_left", "COMM_LOST", "T-OTHER"), armRow("arm_left", "NONE", "T-9"), armRow("pode_1", "COMM_LOST", "T-9")]) {
    const x = pst(filling, [r]);
    eq(labels(x), []); eq(cardOf(x).sideText, null);
    eq(commandView(x, "T-9", "trip", "FILLING").show, false);
  }
});

test("admin: HELD 카드는 그대로 [일부 출고 강제 처리] 하나", () => {
  const s = pst({ ...ptrip("pode1"), status: "HELD", hold_reason: "ARM_FAULT" });
  eq(tripButtons(s, cardOf(s)).map(b => [b.command, b.label, b.kind]), [["force_partial", "일부 출고 강제 처리", "force_partial"]]);
});

test("admin: 남은 수 (주문 − 담음 − 못 담음)", () => {
  const t = ptrip(null);
  t.items[0].qty_placed = 1; t.items[0].qty_missing = 1;
  eq(remainingOf(t, PM), [{ productId: 1, name: "멘토스", remaining: 1 }, { productId: 2, name: "초코바", remaining: 1 }]);
  eq(remainingOf(t), [{ productId: 1, name: "상품 1", remaining: 1 }, { productId: 2, name: "상품 2", remaining: 1 }]);
});

test("admin: 남은 0인 상품은 입력 칸 없음", () => {
  const t = ptrip("pode_2", [3, 0]);
  eq(remainingOf(t, PM).map(r => r.productId), [2]);
  const f = markMissingForm(pst(t), "T-9", { 1: 1 });
  eq(f.rows.map(r => r.productId), [2]);
  eq(f.valid, false);   // 칸 없는 상품의 입력은 보지 않음
});

test("admin: [보충 불가] 검사", () => {
  const s = pst(ptrip(null));
  let f = markMissingForm(s, "T-9", {});
  eq(f.rows.map(r => [r.productId, r.name, r.remaining, r.value, r.ok]), [[1, "멘토스", 3, 0, true], [2, "초코바", 1, 0, true]]);
  eq(f.total, 0); eq(f.valid, false);
  eq(markMissingForm(s, "T-9", { 1: 4 }).valid, false);            // 남은 수 초과
  eq(markMissingForm(s, "T-9", { 1: 4 }).rows[0].ok, false);
  eq(markMissingForm(s, "T-9", { 1: -1, 2: 1 }).valid, false);     // 음수
  eq(markMissingForm(s, "T-9", { 1: 1.5 }).valid, false);          // 정수가 아님
  eq(markMissingForm(s, "T-9", { 1: "abc" }).valid, false);
  f = markMissingForm(s, "T-9", { 1: 1 });
  eq(f.total, 1); eq(f.valid, true); eq(f.items, [{ product_id: 1, qty: 1 }]);
  f = markMissingForm(s, "T-9", { 1: "3", 2: "1" });               // 입력 칸 글자
  eq(f.total, 4); eq(f.valid, true); eq(f.items, [{ product_id: 1, qty: 3 }, { product_id: 2, qty: 1 }]);
  eq(markMissingForm(s, "T-9", { 1: "", 2: "1" }).valid, true);    // 빈 칸은 0
  eq(markMissingForm(s, "NO-TRIP", { 1: 1 }), { rows: [], total: 0, valid: false, preview: "", items: [] });
});

test("admin: 보낸 뒤 글 세 갈래", () => {
  eq(markMissingForm(pst(ptrip(null)), "T-9", { 1: 1 }).preview, "멘토스 2 · 초코바 1 다시 배정해 담음");
  eq(markMissingForm(pst(ptrip(null)), "T-9", {}).preview, "멘토스 3 · 초코바 1 다시 배정해 담음");
  eq(markMissingForm(pst(ptrip("pode_2")), "T-9", { 1: 1 }).preview, "멘토스 2 · 초코바 1 마저 담음");
  eq(markMissingForm(pst(ptrip("pode_2")), "T-9", { 2: 1 }).preview, "멘토스 3 마저 담음");
  eq(markMissingForm(pst(ptrip(null)), "T-9", { 1: 3, 2: 1 }).preview, "담을 것이 없어 주문이 취소됩니다(결품).");
  eq(markMissingForm(pst(ptrip("pode_2", [1, 0])), "T-9", { 1: 2, 2: 1 }).preview, "담은 만큼 출고합니다(일부 출고).");
  eq(markMissingForm(pst(ptrip(null)), "T-9", { 1: 9 }).preview, "");   // 범위 밖이면 글 없음
});

test("admin: [담기 재개] 글", () => {
  const re = confirmOf("resume_fill", cardOf(pst(ptrip(null))));
  ok(re.lines.includes("남은 상품을 다시 담습니다."));
  ok(re.lines.includes("접수됨으로 돌아가 다시 배정됩니다."));
  ok(!re.lines.includes("팔을 복구한 뒤 누르세요."));
  eq(re.check, null);
  const bench = confirmOf("resume_fill", cardOf(pst(ptrip("pode_2"))));
  ok(bench.lines.includes("남은 상품을 다시 담습니다.") && !bench.lines.includes("접수됨으로 돌아가 다시 배정됩니다."));
  const arm = confirmOf("resume_fill", cardOf(pst(ptrip("pode_2", [0, 0], { pause_reason: "ARM_FAULT" }))));
  ok(arm.lines.includes("팔을 복구한 뒤 누르세요."));
  eq(arm.check, null);
  eq(confirmOf("force_partial", cardOf(pst(ptrip("pode_2")))), { lines: CONFIRM_TEXT.force_partial.lines, check: CONFIRM_TEXT.force_partial.check });
  eq(confirmOf("mark_missing", cardOf(pst(ptrip(null)))).check, null);
});

test("admin: canSend", () => {
  const s = pst(ptrip(null));
  const c = cardOf(s);
  const fp = confirmOf("force_partial", c);
  eq(canSend({ confirm: fp, checked: false }), false);   // C-04 확인 상자 체크 전
  eq(canSend({ confirm: fp, checked: true }), true);
  eq(canSend({ confirm: fp, checked: true, sending: true }), false);
  eq(canSend({ confirm: confirmOf("fault_resolved", null), checked: false }), false);
  eq(canSend({ confirm: confirmOf("resume_fill", c), checked: false }), true);   // 확인 상자 없음
  const mm = confirmOf("mark_missing", c);
  eq(canSend({ confirm: mm, checked: false, missing: markMissingForm(s, "T-9", {}) }), false);
  eq(canSend({ confirm: mm, checked: false, missing: markMissingForm(s, "T-9", { 1: 1 }) }), true);
  eq(canSend(null), false);
});

test("admin: [보충 불가] 받아들여지면 반출 창을 엶 (안내 한 줄 대신)", () => {
  const SENT = { 1: 1 };
  const res = (variant, result, reason = "", detail = "") => {
    const s0 = startCommand(pst(ptrip(null)), "T-9", "resume_fill", "R-1", variant, variant ? SENT : null);
    const s1 = applyCommandReply(s0, "T-9", 202, {});
    const s2 = applyMessage(s1, { type: "command_result", data: { request_id: "R-1", command: "resume_fill", target: "T-9", result, reason, detail } });
    return { prev: s1, next: s2, view: commandView(s2, "T-9", "trip", "FILLING_PAUSE") };
  };
  let r = res("mark_missing", "ACCEPTED");
  eq(outboundToOpen(r.prev, r.next), [{ tripId: "T-9", sentMissing: SENT }]);
  eq(outboundToOpen(r.next, r.next), []);              // 이미 done이던 것은 다시 열지 않음
  eq(r.view.text, "처리됨");
  eq(r.view.note, null);                               // 옛 안내 한 줄은 없앰
  r = res("mark_missing", "REJECTED", "ORDER_STATE");
  eq(outboundToOpen(r.prev, r.next), []);              // 거절이면 열지 않음
  r = res(undefined, "ACCEPTED");
  eq(outboundToOpen(r.prev, r.next), []);              // [담기 재개]는 열지 않음
  eq(res(undefined, "REJECTED", "ORDER_STATE", "팔 재시작 뒤 [복구]를 먼저 누르세요").view.text,
    "거절: 상태가 맞지 않음(ORDER_STATE) · 팔 재시작 뒤 [복구]를 먼저 누르세요");
  eq(res(undefined, "REJECTED", "INVALID_REQUEST").view.text, "거절: 요청이 맞지 않음(INVALID_REQUEST)");
  // 30초 확인(GET)으로 done이 되어도 엶
  const w = applyCommandReply(startCommand(pst(ptrip(null)), "T-9", "resume_fill", "R-2", "mark_missing", SENT), "T-9", 202, {});
  const g = applyCommandCheck(w, "T-9", { request_id: "R-2", result: "ACCEPTED", final_result: "ACCEPTED" });
  eq(outboundToOpen(w, g), [{ tripId: "T-9", sentMissing: SENT }]);
});

test("admin: 보낸 뒤 기대하는 못 담음 수 (보낼 때 값 + 뺀 수)", () => {
  const t = ptrip(null);
  t.items[0].qty_missing = 1;
  eq(missingTarget(t, [{ product_id: 1, qty: 1 }]), { 1: 2 });
  eq(missingTarget(t, [{ product_id: 1, qty: 1 }, { product_id: 2, qty: 1 }]), { 1: 2, 2: 1 });
  eq(missingTarget(null, [{ product_id: 1, qty: 2 }]), { 1: 2 });
});

// 반출 창 시험용: 멘토스 DB 5 · 가용 3(진행 중 2), 초코바 DB 5 · 가용 5
const PO = [
  { product_id: 1, name: "멘토스", stock_qty: 5, available_qty: 3 },
  { product_id: 2, name: "초코바", stock_qty: 5, available_qty: 5 },
];
const ost = (t) => applyMessage(initialState(), snap({
  stock: { items: PO }, orders: [{ order_id: "O-9", status: t.status, created_at: "1" }], trips: [t],
}));
const withMissing = (t, missing) => ({ ...t, items: t.items.map((it, i) => ({ ...it, qty_missing: missing[i] })) });

test("admin: [보충 불가] 다시 보내기는 처음 본문 그대로 · 상한을 다시 보지 않음", () => {
  const s0 = pst(ptrip("pode_2"));
  const d = { key: "T-9", target: "trip", kind: "mark_missing", inputs: { 1: 3 } };
  const f0 = markMissingForm(s0, "T-9", d.inputs);
  const p0 = sendPayload(s0, d, { missing: f0 }, 7);
  eq(p0.body, { account_id: 7, trip_id: "T-9", via: "button", mark_missing: [{ product_id: 1, qty: 3 }] });
  eq(p0.sentMissing, { 1: 3 });
  eq(p0.preview, f0.preview);
  // 첫 202를 망 오류로 잃었는데 실제로 반영됨: 남은 수가 줄어 지금 상태로는 범위 밖
  const s1 = applyMessage(s0, { type: "trip_changed", data: withMissing(ptrip("pode_2"), [3, 0]) });
  const f1 = markMissingForm(s1, "T-9", d.inputs);
  eq(f1.valid, false);
  const mm = confirmOf("mark_missing", cardOf(s1));
  eq(canSend({ confirm: mm, missing: f1 }), false);                 // 처음 보내기는 상한을 봄
  eq(canSend({ confirm: mm, missing: f1, locked: true }), true);     // 한 번 보낸 뒤(잠김)는 보지 않음
  eq(canSend({ confirm: mm, missing: f1, locked: true, sending: true }), false);
  eq(sendPayload(s1, { ...d, sent: p0 }, { missing: f1 }, 7), p0);               // 같은 키 = 같은 본문
  // [담기 재개]: mark_missing 없음
  const r = sendPayload(s0, { key: "T-9", target: "trip", kind: "resume_fill" }, { missing: null }, 7);
  eq(r, { body: { account_id: 7, trip_id: "T-9", via: "button" }, sentMissing: null, preview: "" });
  eq(sendPayload(s0, { key: "arm_left", target: "robot", kind: "fault_resolved" }, { missing: null }, 7).body,
    { account_id: 7, robot_id: "arm_left", via: "button" });
});

test("admin: 반출 창은 뺀 수 반영 뒤 켜짐", () => {
  const SENT = { 1: 1 };
  // 명령 결과가 운반 건 보고보다 먼저 옴: qty_missing 0 → 아직 아님(R4)
  let s = ost(ptrip(null));
  eq(outboundReady(s, "T-9", SENT), false);
  let f = outboundForm(s, { tripId: "T-9", sentMissing: SENT, inputs: [{ qty: "1" }], available: { 1: 3 } });
  eq(f.ready, false); eq(f.valid, false);
  eq(f.status, OUTBOUND_TEXT.waiting);
  eq(f.rows.map(r => r.productId), [1]);                // 뺀 상품만, 뺄 수 칸은 비워 둠
  eq(outboundForm(s, { tripId: "T-9", sentMissing: SENT }).rows[0].value, null);
  // 30초가 지나도 아니면 [다시 읽기]
  eq(outboundForm(s, { tripId: "T-9", sentMissing: SENT, waitedMs: OUTBOUND_WAIT_MS - 1 }).reread, false);
  f = outboundForm(s, { tripId: "T-9", sentMissing: SENT, waitedMs: OUTBOUND_WAIT_MS });
  eq(f.reread, true); eq(f.status, OUTBOUND_TEXT.slow);
  // trip_changed로 qty_missing 1 → 켜짐(가용을 다시 읽은 뒤에만 등록)
  s = applyMessage(s, { type: "trip_changed", data: withMissing({ ...ptrip(null), status: "RECEIVED" }, [1, 0]) });
  eq(outboundReady(s, "T-9", SENT), true);
  f = outboundForm(s, { tripId: "T-9", sentMissing: SENT, inputs: [{ qty: "1" }], waitedMs: OUTBOUND_WAIT_MS });
  eq(f.ready, true); eq(f.reread, false);
  eq(f.valid, false);                                   // 아직 GET으로 가용을 다시 읽지 않음
  eq(f.needRead, [1]);
  f = outboundForm(s, { tripId: "T-9", sentMissing: SENT, inputs: [{ qty: "1" }], available: { 1: 3 } });
  eq(f.valid, true); eq(f.needRead, []); eq(f.status, "");
  // 건너뛴 줄(빈 칸)의 가용은 읽지 않아도 됨
  f = outboundForm(s, { tripId: null, products: [1, 2], inputs: [{ qty: "1" }, { qty: "" }], available: { 1: 3 } });
  eq([f.ready, f.needRead, f.valid], [true, [], true]);
  eq(f.rows.map(r => r.skip), [false, true]);   // 화면이 "빼지 않음"을 보이는 줄
  // 뺀 수가 둘이면 둘 다 반영돼야 함
  eq(outboundReady(s, "T-9", { 1: 1, 2: 1 }), false);
  // 운반 건이 끝 상태면 켜짐
  for (const st of ["CANCELLED", "SHIPPED", "PARTIAL"]) eq(outboundReady(ost({ ...ptrip(null), status: st }), "T-9", SENT), true, st);
  // 모르는 운반 건은 기다림, 재고 줄에서 연 창(tripId null)은 바로
  eq(outboundReady(s, "NO-TRIP", SENT), false);
  eq(outboundReady(s, null, null), true);
});

test("admin: 반출 줄 검사", () => {
  const s = ost(ptrip(null));
  const AV = { 1: 3, 2: 5 };   // GET으로 다시 읽은 가용(재고 줄 창도 읽은 뒤에만 등록)
  const form = (qty, extra = {}) => outboundForm(s, { tripId: null, products: [1], inputs: [{ qty, ...extra }], available: AV });
  const r0 = form("1").rows[0];
  eq([r0.productId, r0.name, r0.stockQty, r0.held, r0.available, r0.reason], [1, "멘토스", 5, 2, 3, "LOST"]);
  for (const bad of ["", "0", "4", "-1", "1.5", "abc", undefined]) {
    eq(form(bad).rows[0].ok, false, String(bad)); eq(form(bad).valid, false, String(bad));
  }
  for (const good of ["1", "2", "3", 3]) { eq(form(good).rows[0].ok, true, String(good)); eq(form(good).valid, true, String(good)); }
  eq(form("1").items, [{ index: 0, product_id: 1, qty: 1, reason: "LOST" }]);
  // GET으로 다시 읽은 가용이 있으면 그것이 상한
  eq(outboundForm(s, { tripId: null, products: [1], inputs: [{ qty: "3" }], available: { 1: 2 } }).valid, false);
  // 사유 넷
  eq(OUTBOUND_REASONS.map(r => r.value), ["LOST", "DAMAGED", "EXPIRED", "INPUT_ERROR", "OTHER"]);
  eq(OUTBOUND_REASONS.map(r => r.label), ["분실", "파손", "유통기한", "입력 오류", "기타"]);
  for (const r of ["DAMAGED", "EXPIRED"]) eq(form("1", { reason: r }).valid, true, r);
  eq(form("1", { reason: "INPUT_ERROR" }).valid, false);          // 바로잡을 기록을 고르지 않음
  eq(form("1", { reason: "NOPE" }).valid, false);                 // 목록 밖
  // 기타는 메모가 있어야 함
  eq(outboundForm(s, { tripId: null, products: [1], inputs: [{ qty: "1", reason: "OTHER" }], note: " ", available: AV }).valid, false);
  eq(outboundForm(s, { tripId: null, products: [1], inputs: [{ qty: "1", reason: "OTHER" }], note: "바닥에 없음", available: AV }).valid, true);
  // 줄이 여럿이면 모두 맞아야 켜짐, 이미 등록된 줄은 보지 않음
  const two = (inputs, done = []) => outboundForm(s, { tripId: null, products: [1, 2], inputs, done, available: AV });
  // 빈 칸 = 그 줄 건너뜀(사용자 결정 2026-12-09): 채운 줄이 하나 이상이고 채운 줄이 모두 맞으면 켜짐
  eq(two([{ qty: "1" }, { qty: "" }]).valid, true);
  eq(two([{ qty: "1" }, { qty: "" }]).items, [{ index: 0, product_id: 1, qty: 1, reason: "LOST" }]);   // 보낼 줄에 빈 줄이 빠짐
  eq(two([{ qty: "1" }, { qty: "  " }]).rows.map(r => r.skip), [false, true]);
  eq(two([{ qty: "" }, { qty: "5" }]).items.map(i => i.index), [1]);
  eq(two([{ qty: "" }, { qty: "" }]).valid, false);                   // 둘 다 비면 보낼 줄 없음
  eq(two([{ qty: "1" }, { qty: "9" }]).valid, false);                 // 채운 줄이 무효(가용 초과)
  eq(two([{ qty: "1" }, { qty: "0" }]).valid, false);
  eq(two([{ qty: "1" }, { qty: "-1" }]).valid, false);
  eq(two([{ qty: "1" }, { qty: "1.5" }]).valid, false);
  eq(two([{ qty: "x" }, { qty: "5" }]).valid, false);                 // 정수 아님은 비운 것이 아님
  eq(two([{ qty: "" }, { qty: "5" }], [true, false]).rows.map(r => r.skip), [false, false]);   // 등록된 줄은 건너뜀이 아님
  eq(two([{ qty: "1" }, { qty: "5" }]).valid, true);
  eq(two([{ qty: "" }, { qty: "5" }], [true, false]).valid, true);
  eq(two([{ qty: "" }, { qty: "5" }], [true, false]).items, [{ index: 1, product_id: 2, qty: 5, reason: "LOST" }]);
  eq(two([{ qty: "1" }, { qty: "5" }], [true, true]).valid, false);   // 보낼 줄 없음
  // 창 글: [보충 불가]에서 열면 [건너뛰기] 안내까지 세 줄, 재고 줄에서 열면 두 줄
  const trip = outboundForm(ost({ ...ptrip(null), status: "CANCELLED" }), { tripId: "T-9", sentMissing: { 1: 1 } });
  eq(trip.lines, ["실제로 없는 상품이면 재고를 빼 주세요.", "창고에서 구할 수 있었던 경우라면 [건너뛰기]를 누르세요.",
    "진행 중 주문이 잡은 수는 출고 때 빠지므로 빼지 마세요."]);
  eq(outboundForm(s, { tripId: null }).lines, ["실제로 없는 상품이면 재고를 빼 주세요.", "진행 중 주문이 잡은 수는 출고 때 빠지므로 빼지 마세요."]);
});

test("admin: 재고 줄에서 연 반출 창", () => {
  const s = ost(ptrip(null));
  let f = outboundForm(s, { tripId: null });
  eq(f.ready, true);
  eq(f.rows.length, 1);
  eq([f.rows[0].pick, f.rows[0].productId, f.rows[0].ok], [true, null, false]);   // 상품 고르는 줄 하나
  eq(f.choices.map(c => [c.productId, c.name]), [[1, "멘토스"], [2, "초코바"]]);
  eq(f.needRead, []);                                   // 고르기 전에는 읽을 것 없음
  // 상품을 고르면 GET으로 가용을 다시 읽은 뒤에만 켜짐(운반 건 창과 같음)
  f = outboundForm(s, { tripId: null, inputs: [{ productId: 2, qty: "5" }] });
  eq([f.rows[0].productId, f.rows[0].available, f.rows[0].ok], [2, 5, true]);   // 읽기 전 표시는 WS 가용
  eq([f.needRead, f.valid, f.status], [[2], false, OUTBOUND_TEXT.reading]);
  f = outboundForm(s, { tripId: null, inputs: [{ productId: 2, qty: "5" }], readFailed: true });
  eq([f.valid, f.reread, f.status], [false, true, OUTBOUND_TEXT.readFail]);   // 읽기 실패면 [다시 읽기]
  f = outboundForm(s, { tripId: null, inputs: [{ productId: 2, qty: "5" }], available: { 2: 5 } });
  eq([f.rows[0].pick, f.rows[0].productId, f.rows[0].available, f.needRead, f.valid, f.reread], [true, 2, 5, [], true, false]);
  eq(f.items, [{ index: 0, product_id: 2, qty: 5, reason: "LOST" }]);
  eq(outboundForm(s, { tripId: null, inputs: [{ productId: 9, qty: "1" }], available: { 9: 1 } }).valid, false);   // 모르는 상품
});

test("admin: 잠긴 줄(같은 키로 다시 보낼 줄)은 가용이 줄어도 다시 보낼 수 있음", () => {
  // 첫 요청(3개)이 망 오류로 끝났지만 실제로는 커밋돼 가용이 3 → 0으로 줄어든 경우
  const s = ost(ptrip(null));
  const o = { tripId: null, products: [1], inputs: [{ qty: "3" }], available: { 1: 0 } };
  eq(outboundForm(s, o).valid, false);                                   // 잠기지 않은 줄은 상한 검사
  let f = outboundForm(s, { ...o, locked: [true] });
  eq([f.rows[0].ok, f.rows[0].locked, f.valid], [true, true, true]);
  eq(f.items, [{ index: 0, product_id: 1, qty: 3, reason: "LOST" }]);
  // 잠긴 줄도 수 · 사유 모양은 봄
  eq(outboundForm(s, { ...o, inputs: [{ qty: "0" }], locked: [true] }).valid, false);
  // 운반 건 창도 같음(반영 뒤 [다시 읽기]로 가용을 다시 읽어 줄어든 경우)
  const t = withMissing({ ...ptrip(null), status: "RECEIVED" }, [1, 0]);
  f = outboundForm(ost(t), { tripId: "T-9", sentMissing: { 1: 1 }, inputs: [{ qty: "2" }], available: { 1: 1 }, locked: [true] });
  eq(f.valid, true);
});

test("admin: 반출 줄 결과", () => {
  eq(outboundResult(200, { ledger_id: 7, stock_qty: 4, available_qty: 2 }), { done: true, retry: false, text: "등록됨 · 재고 4 (가용 2)", availableQty: 2 });
  let r = outboundResult(422, { code: "OVER_AVAILABLE", detail: { product_id: 1, qty: 3, available_qty: 2 } });
  eq([r.done, r.retry, r.availableQty], [false, false, 2]);
  ok(r.text.includes("가용 2") && r.text.includes("OVER_AVAILABLE"), r.text);
  for (const [st, code, word] of [[422, "STOCK_SHORT", "0 아래"], [409, "CLOSING", "마감"], [409, "IDEMPOTENCY_CONFLICT", "다른 내용"],
    [403, "NOT_ADMIN", "관리자"], [404, "UNKNOWN_ACCOUNT", "계정"], [422, "UNKNOWN_PRODUCT", "모르는 상품"], [400, "BAD_REQUEST", "맞지 않음"]]) {
    r = outboundResult(st, { code });
    eq([r.done, r.retry], [false, false], code); ok(r.text.includes(word), r.text);
  }
  for (const st of [0, 503]) { r = outboundResult(st, st ? { code: "BUSY" } : null); eq([r.done, r.retry], [false, true], String(st)); }
  ok(outboundResult(500, null).text.includes("500"));
});

test("admin: 반출 키는 본문이 같고 아직 등록 안 됐으면 다시 씀", () => {
  const body = { account_id: 1, product_id: 1, qty: 1, reason: "LOST", trip_id: "T-9" };
  const a = outboundKey(null, body, () => "K-1");
  eq(a.key, "K-1");
  eq(outboundKey(a, { ...body }, () => "K-2").key, "K-1");                   // 같은 본문 = 같은 키(망 오류 · 503 다시 보내기)
  eq(outboundKey(a, { ...body, qty: 2 }, () => "K-2").key, "K-2");           // 본문이 바뀌면 새 키
  eq(outboundKey({ ...a, done: true }, { ...body }, () => "K-3").key, "K-3"); // 등록된 뒤에는 새 키
});

test("admin: 재고 줄 가용", () => {
  const s = applyMessage(initialState(), snap({ stock: { items: [
    { product_id: 1, name: "미니멘토스", stock_qty: 12, available_qty: 2 },
    { product_id: 2, name: "과즙팡", stock_qty: 5, available_qty: 5 },
  ] } }));
  eq(stockRows(s).map(r => [r.stockText, r.availText]), [["12", "2"], ["5", "5"]]);
  eq(stockRows(applyMessage(s, { type: "stock", data: { items: [{ product_id: 1, name: "미니멘토스", stock_qty: 12, available_qty: 12 }] } })).map(r => r.availText), ["12"]);
});

// ---- [수동 출고 완료] (C-05 설계 6장) ----
const PODES = [{ robot_id: "pode1", fsm_state: "IDLE", kind: "POD" }, { robot_id: "pode2", fsm_state: "IDLE", kind: "POD" },
  { robot_id: "pode3", fsm_state: "IDLE", kind: "POD" }, { robot_id: "arm_ship", fsm_state: "IDLE", kind: "ARM" }];

test("admin: 출고 팔 카드는 늘 [수동 출고 완료]", () => {
  const s = applyMessage(initialState(), snap({ robots: [{ robot_id: "arm_ship", fsm_state: "IDLE", kind: "ARM" }, { robot_id: "arm_left", fsm_state: "IDLE", kind: "ARM" }] }));
  eq(commandView(s, "arm_ship", "robot", "IDLE").buttons[0].command, "manual_ship");
  eq(commandView(s, "arm_ship", "robot", "IDLE").buttons[0], { command: "manual_ship", label: "수동 출고 완료", kind: "manual_ship" });
  eq(commandView(s, "arm_ship", "robot", "ERROR").buttons[0].command, "manual_ship");
  eq(commandView(s, "arm_left", "robot", "IDLE").buttons, []);
});

test("admin: 출고 팔 카드 버튼은 [수동 출고 완료] · [RL 바구니 준비] 차례", () => {
  const s = applyMessage(initialState(), snap({ robots: [{ robot_id: "arm_ship", fsm_state: "IDLE", kind: "ARM" }] }));
  eq(commandView(s, "arm_ship", "robot", "IDLE").buttons.map(b => b.command), ["manual_ship", "rl_basket_ready"]);
  eq(commandView(s, "arm_ship", "robot", "IDLE").buttons[1], { command: "rl_basket_ready", label: "RL 바구니 준비", kind: "rl_basket_ready" });
  eq(commandView(s, "arm_ship", "robot", "ERROR").buttons.map(b => b.command), ["manual_ship", "rl_basket_ready"]);
  const c = confirmOf("rl_basket_ready");
  eq(c.lines, ["팔이 멈춰 있고 주변을 비웠는지 봅니다", "상자를 쥐고 있으면 빼서 작업대 시작 위치에 둡니다",
    "팔이 HOME인지 확인한 뒤 바구니를 비우고 누릅니다"]);
  eq(c.check, "위 순서를 마쳤습니다");
  eq(canSend({ confirm: c, checked: false, kind: "rl_basket_ready" }), false);
  eq(canSend({ confirm: c, checked: true, kind: "rl_basket_ready" }), true);
  eq(sendPayload(s, { kind: "rl_basket_ready", target: "robot", key: "arm_ship" }, {}, 3).body,
    { account_id: 3, robot_id: "arm_ship", via: "button" });
});

test("admin: 수동 출고 창 — 고른 Pode의 건과 예정 결과", () => {
  const full = { ...trip("T-12", "O-1", "TRANSPORTING", "pode2"), items: [{ product_id: 1, qty_ordered: 2, qty_placed: 2, qty_missing: 0 }] };   // 다 담은 건
  const s = applyMessage(initialState(), snap({ robots: PODES, trips: [full] }));
  eq(manualShipForm(s, "pode2"), { podes: ["pode1", "pode2", "pode3"], pode: "pode2", tripId: "T-12",
    lines: ["실은 건: T-12 · " + adminStatusText("TRANSPORTING") + " → 출고(SHIPPED) 예정"] });
  eq(manualShipForm(s, "pode1"), { podes: ["pode1", "pode2", "pode3"], pode: "pode1", tripId: null, lines: ["실은 건 없음 — Pode만 풂"] });
  eq(manualShipForm(s).pode, null);
  // 못 담은 것이 있거나 덜 담았으면 일부 출고 예정, 끝난 건은 건으로 치지 않음
  const part = applyMessage(s, { type: "trip_changed", data: { ...trip("T-12", "O-1", "TRANSPORTING", "pode2"), items: [{ product_id: 1, qty_ordered: 2, qty_placed: 1, qty_missing: 1 }] } });
  ok(manualShipForm(part, "pode2").lines[0].endsWith("일부 출고(PARTIAL) 예정"));
  const end = applyMessage(s, { type: "trip_changed", data: trip("T-12", "O-1", "SHIPPED", "pode2") });
  eq(manualShipForm(end, "pode2").tripId, null);
});

test("admin: Pode를 고르기 전에는 보낼 수 없음", () => {
  const confirm = confirmOf("manual_ship", null);
  eq(canSend({ confirm, kind: "manual_ship", pode: null, sending: false }), false);
  eq(canSend({ confirm, kind: "manual_ship", pode: "pode2", sending: false }), true);
  eq(canSend({ confirm, kind: "manual_ship", pode: "pode2", sending: true }), false);
});

test("admin: 보낼 본문의 대상은 고른 Pode", () => {
  const s = applyMessage(initialState(), snap({ robots: PODES, trips: [trip("T-12", "O-1", "TRANSPORTING", "pode2")] }));
  const p = sendPayload(s, { kind: "manual_ship", target: "robot", key: "arm_ship" }, { pode: "pode2" }, 3);
  eq(p.body, { account_id: 3, robot_id: "pode2", via: "button" });
  eq(p.variant, { pode: "pode2", tripId: "T-12" });
});

test("admin: 수동 출고 진행 줄", () => {
  let s = applyMessage(initialState(), snap({ robots: PODES, trips: [trip("T-12", "O-1", "TRANSPORTING", "pode2")] }));
  s = startCommand(s, "arm_ship", "manual_ship", "R-9", { pode: "pode2", tripId: "T-12" });
  s = applyCommandReply(s, "arm_ship", 202, {});
  eq(commandView(s, "arm_ship", "robot", "IDLE").text, "보내는 중…");
  s = applyMessage(s, { type: "command_result", data: { request_id: "R-9", command: "manual_ship", target: "pode2", result: "ACCEPTED", reason: "", detail: "" } });
  eq(commandView(s, "arm_ship", "robot", "IDLE").text, "pode2 수동 출고 처리 중 (T-12)");
  s = applyMessage(s, { type: "trip_changed", data: trip("T-12", "O-1", "SHIPPED", "pode2") });
  eq(commandView(s, "arm_ship", "robot", "IDLE").text, "pode2 출고 반영됨, Pode 풀림은 현장 확인");
  // 건 없이 받음
  let n = startCommand(applyMessage(initialState(), snap({ robots: PODES })), "arm_ship", "manual_ship", "R-8", { pode: "pode1", tripId: null });
  n = applyMessage(applyCommandReply(n, "arm_ship", 202, {}), { type: "command_result", data: { request_id: "R-8", result: "ACCEPTED", reason: "", detail: "" } });
  eq(commandView(n, "arm_ship", "robot", "IDLE").text, "pode1 수동 출고 처리 중");
  // 거절은 기존 표시
  let r = startCommand(n, "arm_ship", "manual_ship", "R-7", { pode: "pode1", tripId: null });
  r = applyMessage(applyCommandReply(r, "arm_ship", 202, {}), { type: "command_result", data: { request_id: "R-7", result: "REJECTED", reason: "NOT_READY", detail: "" } });
  eq(commandView(r, "arm_ship", "robot", "IDLE").text, "거절: 준비 안 됨(NOT_READY)");
});

// ---- C-01 ④: 떨어진 보류 버튼 · [다시 투입] ----
const heldTrip = (over, placed = 0) => ({ trip_id: "T-1", order_id: "O-1", status: "HELD", robot_id: null, hold_reason: "FLEET_RESTART",
  held_from: "FILLING", revived: true, items: [{ product_id: 1, qty_ordered: 4, qty_placed: placed, qty_missing: 0 }], ...over });
const heldState = (t) => applyMessage(initialState(), snap({ trips: [t] }));

test("admin: 보류 버튼은 사례 표와 같음", async () => {
  // 브리지 core/hold_buttons.py와 같은 사례 파일을 함께 쓴다
  const cases = await (await fetch("./hold_buttons_cases.json")).json();
  ok(cases.length >= 12, "사례 수");
  for (const c of cases) {
    const t = { status: c.status, hold_reason: c.hold_reason, held_from: c.held_from, revived: c.revived,
      items: [{ product_id: 1, qty_ordered: 4, qty_placed: c.placed, qty_missing: 0 }] };
    eq(holdButtons(t), c.buttons, JSON.stringify(c));
  }
});

test("admin: 떨어진 보류 카드 버튼", () => {
  const card = { tripId: "T-1", status: "HELD" };
  let s = heldState(heldTrip({ held_from: "TRANSPORTING" }, 2));
  eq(tripButtons(s, card).map(b => b.command), ["force_ship"]);
  s = heldState(heldTrip({ held_from: "FILLING" }, 1));
  const b = tripButtons(s, card);
  eq(b.map(x => x.command), ["force_partial"]); eq(b[0].kind, "detached_partial");
  s = heldState(heldTrip({ revived: false, hold_reason: "ARM_FAULT" }, 1));
  const g = tripButtons(s, card);
  eq(g.map(x => x.command), ["force_partial"]); eq(g[0].kind, "force_partial");
  s = heldState(heldTrip({ held_from: "FILLING" }, 0));
  eq(tripButtons(s, card).map(x => x.kind), ["requeue_trip"]);
});

test("admin: 바구니 확인 대기 Pode에 [다시 투입] 둘", () => {
  const rob = (o) => applyMessage(initialState(), snap({ robots: [{ robot_id: "pode1", kind: "POD", fsm_state: "IDLE", fault: "NONE", ...o }] }));
  const kinds = (s, id = "pode1") => commandView(s, id, "robot", "IDLE").buttons.map(b => b.kind);
  eq(kinds(rob({ fault_reason: "BASKET_CHECK" })), ["reinstate_empty", "reinstate_none"]);
  eq(kinds(rob({ fault: "OUT_OF_SERVICE" })), ["reinstate_empty", "reinstate_none"]);
  eq(commandView(rob({ fault_reason: "BASKET_CHECK" }), "pode1", "robot", "IDLE").buttons.map(b => b.command), ["reinstate", "reinstate"]);
  eq(commandView(rob({ fault_reason: "" }), "pode1", "robot", "IDLE").show, false);
  // R5: 오류 격리(ERROR)는 [운행 복귀 확인]이 먼저. fault가 없어도 BASKET_CHECK면 [다시 투입]이 뜸
  eq(kinds(rob({ fault: "ERROR", fault_reason: "BASKET_CHECK" })), ["confirm_clear"]);   // 오류 격리는 [운행 복귀 확인]이 먼저
  eq(kinds(rob({ fault: undefined, fault_reason: "BASKET_CHECK" })), ["reinstate_empty", "reinstate_none"]);
  const arm = applyMessage(initialState(), snap({ robots: [{ robot_id: "arm_left", kind: "ARM", fsm_state: "IDLE", fault: "NONE", fault_reason: "BASKET_CHECK" }] }));
  eq(commandView(arm, "arm_left", "robot", "IDLE").buttons, []);
});

test("admin: [다시 투입] 본문에 basket", () => {
  const s = initialState();
  eq(sendPayload(s, { kind: "reinstate_none", target: "robot", key: "pode1" }, {}, 3).body,
    { account_id: 3, robot_id: "pode1", via: "button", basket: "NONE" });
  eq(sendPayload(s, { kind: "reinstate_empty", target: "robot", key: "pode1" }, {}, 3).body.basket, "EMPTY");
  eq(sendPayload(s, { kind: "detached_partial", target: "trip", key: "T-1" }, {}, 3).body, { account_id: 3, trip_id: "T-1", via: "button" });
});

test("admin: 접수 409 ORDER_STATE는 거절로 보임", () => {
  let s = startCommand(initialState(), "T-1", "force_ship", "req-1");
  s = applyCommandReply(s, "T-1", 409, { code: "ORDER_STATE", message: "x", detail: { allowed: ["force_ship"] } });
  eq(commandView(s, "T-1", "trip", "HELD").text, "거절: 상태가 맞지 않음(ORDER_STATE)");
  eq(commandRetry(s, "T-1"), false);
});

test("admin: 새 창 글", () => {
  for (const k of ["force_ship", "requeue_trip", "detached_partial", "reinstate_empty", "reinstate_none"]) {
    ok(confirmOf(k).check !== null, k); ok(confirmOf(k).lines.length >= 2, k);
  }
});

test("admin: [다시 투입] 보류 건 안내 줄(C3)", () => {
  const line = "이 Pode에 끝나지 않은 보류 건이 있습니다. 그 건을 먼저 끝내야 다시 투입할 수 있습니다.";
  const st = (t) => heldState({ ...heldTrip({}, 1), revived: true, ...t });
  eq(reinstateBlockedByHold(st({ robot_id: "pode1" }), "pode1"), true);
  // 치움 · 격리로 생긴 보류(되살린 것 아님)는 fleet이 막지 않으므로 안내 줄도 없음(12-11 (가))
  eq(reinstateBlockedByHold(st({ robot_id: "pode1", revived: false, hold_reason: "ROBOT_FAULT" }), "pode1"), false);
  eq(reinstateBlockedByHold(st({ robot_id: "pode2" }), "pode1"), false);        // 다른 Pode
  eq(reinstateBlockedByHold(st({ robot_id: "pode1", status: "TRANSPORTING" }), "pode1"), false); // HELD 아님
  eq(reinstateBlockedByHold(st({ robot_id: null }), "pode1"), false);
  eq(reinstateBlockedByHold(initialState(), "pode1"), false);
  for (const k of ["reinstate_empty", "reinstate_none"]) {
    eq(confirmOf(k, null, true).lines.pop(), line);
    eq(confirmOf(k, null, false).lines.includes(line), false);
    eq(confirmOf(k).lines.includes(line), false);
  }
  eq(confirmOf("force_ship", null, true).lines.includes(line), false);
});

// ---- C-1: 되살린 보류가 남은 Pode의 [다시 투입] 끔 (설계 4-3) ----
// pode3 = 서비스 제외(reinstatable). trip = null이면 운반 건 없음, 아니면 T-1 HELD · revived · pode3에 over를 덮음
const reinstateState = (over) => applyMessage(initialState(), snap({
  robots: [{ robot_id: "pode3", kind: "POD", fsm_state: "IDLE", fault: "OUT_OF_SERVICE" }],
  trips: over ? [heldTrip({ robot_id: "pode3", ...over }, 1)] : [] }));
const reinstateDlg = (over) => ({ key: "pode3", kind: "reinstate_empty", target: "robot", requestId: "R-1", sent: null, ...over });

test("reinstate: 되살린 보류가 남으면 두 버튼 꺼짐 · 까닭 한 줄", () => {
  const s = reinstateState({});
  const v = commandView(s, "pode3", "robot", "OUT_OF_SERVICE");
  eq(v.buttons.map(b => b.kind), ["reinstate_empty", "reinstate_none"]);
  eq(v.buttons.map(b => b.disabled), [true, true]);
  eq(v.buttonNotes, [REINSTATE_HOLD_NOTE]);
  eq(REINSTATE_HOLD_NOTE, "끝나지 않은 보류 건이 있어 다시 투입할 수 없음 · 보류 건을 먼저 처리하세요");
  eq(v.enabled, true);   // 명령 칸이 비어 있음(끈 것은 버튼마다)
});

test("reinstate: 치움 · 격리 보류(revived 아님)는 막지 않음", () => {
  const v = commandView(reinstateState({ revived: false, hold_reason: "ROBOT_FAULT" }), "pode3", "robot", "OUT_OF_SERVICE");
  eq(v.buttons.map(b => !!b.disabled), [false, false]);
  eq(v.buttonNotes, []);
  // 다른 Pode의 되살린 보류도 막지 않음
  const o = commandView(reinstateState({ robot_id: "pode1" }), "pode3", "robot", "OUT_OF_SERVICE");
  eq(o.buttons.map(b => !!b.disabled), [false, false]);
});

test("reinstate: 보류가 끝나면 다시 켜지고 까닭 없음", () => {
  let s = reinstateState({});
  eq(commandView(s, "pode3", "robot", "OUT_OF_SERVICE").buttons.map(b => !!b.disabled), [true, true]);
  s = applyMessage(s, { type: "trip_changed", data: heldTrip({ robot_id: "pode3", status: "SHIPPED" }, 1) });
  const v = commandView(s, "pode3", "robot", "OUT_OF_SERVICE");
  eq(v.buttons.map(b => !!b.disabled), [false, false]);
  eq(v.buttonNotes, []);
});

test("reinstate: 창을 연 뒤 보류가 생기면 처음 보내기를 막음, 같은 창 재전송은 허용", () => {
  const s = reinstateState({});
  eq(reinstateSendBlocked(s, reinstateDlg()), true);
  eq(reinstateSendBlocked(s, reinstateDlg({ kind: "reinstate_none" })), true);
  // 같은 창이 R-1을 보냈고 망 오류: 같은 키로 다시 보내는 것은 막지 않음
  const r = applyCommandReply(startCommand(s, "pode3", "reinstate", "R-1"), "pode3", 0, null);
  eq([r.commands.pode3.phase, commandRetry(r, "pode3")], ["error", true]);
  eq(reinstateSendBlocked(r, reinstateDlg({ sent: { body: { robot_id: "pode3" } } })), false);
  // 보류가 없으면 · [다시 투입] 창이 아니면 막지 않음
  eq(reinstateSendBlocked(reinstateState(null), reinstateDlg()), false);
  eq(reinstateSendBlocked(reinstateState({ revived: false, hold_reason: "ROBOT_FAULT" }), reinstateDlg()), false);
  eq(reinstateSendBlocked(s, reinstateDlg({ kind: "confirm_clear" })), false);
});

test("reinstate: 이전 창의 망 오류가 남아도 새 창의 처음 보내기는 막음", () => {
  const s = applyCommandReply(startCommand(reinstateState({}), "pode3", "reinstate", "R-old"), "pode3", 0, null);
  eq(commandRetry(s, "pode3"), true);   // 칸의 재시도 표시만 보면 통과시켰을 상태
  eq(reinstateSendBlocked(s, reinstateDlg({ requestId: "R-new" })), true);
  eq(reinstateSendBlocked(s, reinstateDlg({ requestId: "R-new", sent: { body: {} } })), true);   // sent가 있어도 번호가 다르면
});

// ---- 마감 패널 (C-13, Task 9) ----
const closeOf = (phase, extra = {}) => ({ close_id: 7, phase, started_at: "2026-12-15T09:00:00+09:00", hold_acked_at: null,
  counting_started_at: null, finished_at: null, in_flight: [], blockers: [], ...extra });
const withClose = (close, mode = "NORMAL", run = "RUN") => applyMessage(applyMessage(initialState(),
  snap({ work_state: { system_mode: mode, central: "RUNNING", run_mode: run, run_mode_applied: true, close }, close_counts: [{ product_id: 1, counted: true, has_diff: true, reason: null, note: null }] })), { type: "noop" });

test("close: 스냅샷과 work_state가 close · close_counts를 넣음", () => {
  let s = withClose(closeOf("WAITING"));
  eq(s.close.phase, "WAITING");
  eq(s.closeCounts.length, 1);
  s = applyMessage(s, { type: "work_state", data: { system_mode: "NORMAL", central: "RUNNING", close: closeOf("COUNTING") } });
  eq(s.close.phase, "COUNTING");
  s = applyMessage(s, { type: "work_state", data: { system_mode: "NORMAL", central: "RUNNING" } });   // 칸 없음 = 지난 값
  eq(s.close.phase, "COUNTING");
  eq(applyMessage(initialState(), snap()).close, null);
});

test("close: closeView 다섯 단계 버튼", () => {
  const v = (c, mode) => closeView(withClose(c, mode));
  const none = v(null);
  eq([none.phase, none.canStart, none.canOpenCounting, none.canConfirm, none.canCancel], [null, true, false, false, false]);
  const wh = v(closeOf("WAIT_HOLD", { blockers: ["HOLD_NOT_ACKED"] }));
  eq([wh.canStart, wh.canOpenCounting, wh.canConfirm, wh.canCancel], [false, false, false, true]);
  eq(wh.blockerTexts, ["정지 반영을 기다리는 중"]);
  const w = v(closeOf("WAITING"));
  eq([w.canStart, w.canOpenCounting, w.canConfirm, w.canCancel], [false, true, false, true]);
  const c = v(closeOf("COUNTING"));
  eq([c.canStart, c.canOpenCounting, c.canConfirm, c.canCancel], [false, false, true, true]);
  const done = v(closeOf("CONFIRMED"));
  eq([done.canStart, done.canOpenCounting, done.canConfirm, done.canCancel], [true, false, false, false]);
  eq(v(closeOf("CANCELLED")).canStart, true);
});

test("close: 시험 모드면 버튼이 모두 꺼지고 안내", () => {
  const t = closeView(withClose(closeOf("COUNTING"), "TEST"));
  eq([t.canStart, t.canOpenCounting, t.canConfirm, t.canCancel], [false, false, false, false]);
  eq(t.testNote, "시험 모드에서는 마감하지 않습니다");
  eq(closeView(withClose(null, "TEST")).canStart, false);
  eq(closeView(withClose(null)).testNote, "");
});

test("close: 기다리는 운반 건과 까닭 글", () => {
  let s = withClose(closeOf("WAITING", { hold_acked_at: "2026-12-15T09:00:00+09:00", in_flight: [11, 12], blockers: ["HOLD_SETTLING", "IN_FLIGHT"] }));
  s = applyMessage(s, { type: "trip_changed", data: { ...trip(11, "O-1", "FILLING_PAUSE"), pause_reason: "ARM_FAULT" } });
  const v = closeView(s, Date.parse("2026-12-15T09:00:03+09:00"));
  eq(v.waitTrips[0].trip_id, 11);
  eq(v.waitTrips[0].status, adminStatusText("FILLING_PAUSE"));
  eq(v.waitTrips[0].reason, pauseReasonText("ARM_FAULT"));
  ok(v.waitTrips[0].reason, "담기 일시 중지 사유가 보임");
  eq(v.waitTrips[1], { trip_id: 12, status: null, reason: null });
  eq(v.blockerTexts, ["늦은 보고를 기다리는 중(7초)", "진행 중인 운반 건이 있음"]);
  eq(closeView(s, Date.parse("2026-12-15T09:01:00+09:00")).blockerTexts[0], "늦은 보고를 기다리는 중(0초)");
});

test("close: 까닭 글 전체", () => {
  eq(closeView(withClose(closeOf("WAITING", { blockers: ["MODE_SWITCHING"] }))).blockerTexts, ["운영 모드를 바꾸는 중"]);
  // 확정 쪽 까닭은 서버가 COUNTING 단계에 싣는다
  const c = closeView(withClose(closeOf("COUNTING", { blockers: ["NOT_COUNTED", "NO_REASON", "STOCK_MOVED", "OPEN_ALERTS"] })));
  eq(c.blockerTexts, ["세지 않은 상품이 있음 — 센 수량을 넣고 [저장]하세요", "차이 사유가 없는 상품이 있음 — 사유를 고르고 [저장]한 뒤 [확정]하세요",
    "센 뒤 재고가 바뀜 — 그 상품을 다시 세어 [저장]하세요", "처리할 알림이 있음"]);
  eq(c.canOpenCounting, false);
});

test("close: countPayload", () => {
  const r = (product_id, text, extra = {}) => ({ product_id, text, qtyTouched: true, reason: "", note: "", touched: true, ...extra });
  eq(countPayload([r(1, ""), r(2, "0"), r(3, "5", { pairTouched: true, reason: "LOST" }), r(4, "9", { touched: false })]),
    { items: [{ product_id: 1, counted_qty: null }, { product_id: 2, counted_qty: 0 }, { product_id: 3, counted_qty: 5, reason: "LOST", note: null }] });
  ok(countPayload([r(1, "-1")]).error, "음수");
  ok(countPayload([r(1, "1.5")]).error, "소수");
  ok(countPayload([r(1, "3", { pairTouched: true, reason: "OTHER" })]).error, "OTHER 메모 없음");
  eq(countPayload([r(1, "3", { pairTouched: true, reason: "OTHER", note: "상자 터짐" })]).items[0], { product_id: 1, counted_qty: 3, reason: "OTHER", note: "상자 터짐" });
  ok(countPayload([r(1, "3", { touched: false })]).error, "손댄 줄 없음");
  // 수량을 안 건드린 줄은 counted_qty 칸을 뺌(저장된 수량 유지). 사유 · 메모는 한 쌍이라 건드렸으면 두 칸을 함께 보냄
  eq(countPayload([r(1, "", { qtyTouched: false, pairTouched: true, reason: "LOST" })]), { items: [{ product_id: 1, reason: "LOST", note: null }] });
  eq(countPayload([r(1, "", { qtyTouched: false, pairTouched: true })]), { items: [{ product_id: 1, reason: null, note: null }] });   // 사유 없음 · 빈 메모로 지움
  eq(countPayload([r(1, "", { qtyTouched: false, pairTouched: true, note: "메모만" })]), { items: [{ product_id: 1, reason: null, note: "메모만" }] });
  eq(countPayload([r(1, "4", { pairTouched: true, reason: "LOST" })]).items[0], { product_id: 1, counted_qty: 4, reason: "LOST", note: null });
  // 사유 · 메모를 건드리지 않은 줄은 두 칸 다 뺌(저장된 값이 채워져 있어도)
  eq(countPayload([r(1, "4", { reason: "LOST", note: "저장된 메모" })]).items[0], { product_id: 1, counted_qty: 4 });
  ok(countPayload([r(1, "", { qtyTouched: false })]).error, "아무것도 건드리지 않았으면 보낼 것 없음");
  ok(countPayload([]).error, "빈 목록");
});

test("close: recountWarning", () => {
  eq(RECOUNT_WARN_PRODUCTS, 3);
  ok(RECOUNT_WARN_TEXT.includes("[저장]") && RECOUNT_WARN_TEXT.includes("[확정]"), "다시 센 뒤 할 일을 알려 줌");
  const d = (n) => Array.from({ length: n }, (_, i) => ({ product_id: i, counted: true, has_diff: true }));
  eq(recountWarning(d(2)), false);
  eq(recountWarning(d(3)), true);
  eq(recountWarning([...d(2), { product_id: 9, counted: true, has_diff: false }]), false);
});

test("close: 마감 중이면 작업 모드 버튼 꺼짐 · 409 CLOSING 글", () => {
  const s = withClose(closeOf("COUNTING"));
  eq(runModeButton(s).disabled, true);
  eq(runModeButton(s).note, "마감 중이라 할 수 없습니다.");
  ok(!runModeButton(withClose(closeOf("CONFIRMED"))).disabled, "끝난 마감은 켬");
  ok(!runModeButton(withClose(null)).disabled, "마감 없음은 켬");
  eq(applyRunModeReply(withClose(null), 409, { code: "CLOSING", message: "m", detail: null }).runModeError, "마감 중이라 할 수 없습니다.");
  eq(applyRunModeReply(withClose(null), 409, { code: "IDEMPOTENCY_CONFLICT" }).runModeError, "같은 요청이 다른 내용으로 이미 쓰였습니다.");
});

test("close: confirmAlertRows", () => {
  const body = { code: "CLOSE_BLOCKED", detail: { reasons: [{ code: "NOT_COUNTED", product_ids: [1] },
    { code: "OPEN_ALERTS", alerts: [{ alert_id: 5, code: "NEGATIVE_STOCK", message: "음수" }] }] } };
  eq(confirmAlertRows(body), [{ alert_id: 5, code: "NEGATIVE_STOCK", message: "음수", resolution: "" }]);
  eq(confirmAlertRows({ code: "CLOSE_BLOCKED", detail: { reasons: [{ code: "NOT_COUNTED" }] } }), []);
  eq(confirmAlertRows(null), []);
});

test("close: closeAlertRowView (알림 처리 창 줄을 현황 알림으로 구별, I1)", () => {
  const full = (id, product_id, message) => ({ alert_id: id, level: "ERROR", code: "NEGATIVE_STOCK", message, product_id, robot_id: null, created_at: "2026-12-16T19:00:00" });
  const s = { ...initialState(), products: [{ product_id: 3, name: "사과" }, { product_id: 5, name: "배" }],
    alerts: [full(1, 3, "stock 3 -2"), full(2, 5, "stock 5 -1")] };
  const a = closeAlertRowView(s, { alert_id: 1, code: "NEGATIVE_STOCK", message: "stock 3 -2", resolution: "" });
  const b = closeAlertRowView(s, { alert_id: 2, code: "NEGATIVE_STOCK", message: "stock 5 -1", resolution: "" });
  ok(a.text.includes("사과") && b.text.includes("배"), "줄마다 상품이 다름");
  ok(a.text !== b.text);
  eq(a.raw, "stock 3 -2");
  eq(b.raw, "stock 5 -1");
  // 현황에 없으면 받은 줄로
  const lone = closeAlertRowView(initialState(), { alert_id: 9, code: "LATE_REPORT", message: "raw late", resolution: "" });
  eq(lone.text, "늦은 보고: 운반 건 보고가 늦게 왔습니다. 카드 상태가 맞으면 따로 할 일은 없습니다.");
  eq(lone.raw, "raw late");
});

test("close: countRowState (사유가 필요한 줄을 알려 줌)", () => {
  eq(countRowState(undefined), "");
  eq(countRowState({ counted: false, has_diff: false }), "아직 안 셈");
  eq(countRowState({ counted: true, has_diff: false }), "센 값 저장됨");
  eq(countRowState({ counted: true, has_diff: true, reason: null }), "센 값 저장됨 · 차이 있음 · 사유 필요");
  eq(countRowState({ counted: true, has_diff: true, reason: "DAMAGE_FOUND" }), "센 값 저장됨 · 차이 있음 · 사유 저장됨");
});

test("close: closeErrorText 확정 막힘에 상품 이름과 할 일", () => {
  const names = { 2: "자유시간 Mini", 3: "M&M's" };
  eq(closeErrorText(409, { code: "CLOSE_BLOCKED", detail: { reasons: [{ code: "NO_REASON", product_ids: [2, 3] }] } }, names),
    "차이 사유가 없는 상품: 자유시간 Mini, M&M's — 사유를 고르고 [저장]한 뒤 [확정]하세요");
  eq(closeErrorText(409, { code: "CLOSE_BLOCKED", detail: { reasons: [{ code: "NOT_COUNTED", product_ids: [7] }] } }, names),
    "세지 않은 상품: 상품 7 — 센 수량을 넣고 [저장]하세요");
  eq(closeErrorText(409, { code: "CLOSE_BLOCKED", detail: { reasons: [{ code: "NO_REASON", product_ids: [2] }] } }),
    "차이 사유가 없는 상품: 상품 2 — 사유를 고르고 [저장]한 뒤 [확정]하세요");
});

test("close: closeErrorText", () => {
  eq(closeErrorText(409, { code: "TEST_MODE" }), "시험 모드에서는 마감하지 않습니다");
  eq(closeErrorText(409, { code: "CLOSE_BLOCKED", detail: { reasons: [{ code: "IN_FLIGHT", trip_ids: [1] }, { code: "HOLD_SETTLING", wait_s: 4 }] } }),
    "진행 중인 운반 건이 있음 · 늦은 보고를 기다리는 중(4초)");
  ok(closeErrorText(0, null).includes("서버에 닿지"), "망 오류");
  ok(closeErrorText(400, { code: "BAD_REQUEST" }).includes("BAD_REQUEST") === false, "내부 코드를 화면에 쓰지 않음");
});

test("close: 새 마감이면 앞 마감 입력을 버림 (keepDrafts)", () => {
  const d = { 1: { text: "5", touched: true } };
  eq(keepDrafts(d, 7, 7), d);
  eq(keepDrafts(d, 7, 8), {});
  eq(keepDrafts(d, null, 8), {});
});

test("close: 실사 중에는 재고 수를 숨김 (stockRows)", () => {
  const stock = { type: "stock", data: { items: [{ product_id: 1, name: "미니멘토스", stock_qty: 12, available_qty: 12 }] } };
  let s = applyMessage(withClose(closeOf("COUNTING")), stock);
  eq(stockRows(s).map(r => [r.stockText, r.availText, r.hiddenNote]), [["—", "—", STOCK_HIDDEN_TEXT]]);
  for (const ph of ["WAIT_HOLD", "WAITING", "CONFIRMED", "CANCELLED"]) eq(stockRows(applyMessage(withClose(closeOf(ph)), stock)).map(r => [r.stockText, r.hiddenNote]), [["12", ""]], ph);
  eq(stockRows(applyMessage(withClose(null), stock)).map(r => r.stockText), ["12"]);
  eq(stockRows(initialState()), []);   // 상품 없음
});

test("close: 마감이 끝나면 작업 모드 낡은 오류를 비움", () => {
  const err = (s) => applyRunModeReply(s, 409, { code: "CLOSING" });
  let s = err(withClose(closeOf("COUNTING")));
  eq(s.runModeError, "마감 중이라 할 수 없습니다.");
  const upd = (ph) => applyMessage(s, { type: "work_state", data: { system_mode: "NORMAL", central: "RUNNING", close: closeOf(ph) } });
  eq(upd("COUNTING").runModeError, "마감 중이라 할 수 없습니다.");   // 아직 진행 중
  eq(upd("CONFIRMED").runModeError, "");
  eq(upd("CANCELLED").runModeError, "");
  const other = applyRunModeReply(withClose(closeOf("COUNTING")), 0, null);   // 마감과 무관한 오류도 마감이 끝나면 지움
  eq(applyMessage(other, { type: "work_state", data: { system_mode: "NORMAL", central: "RUNNING", close: closeOf("CONFIRMED") } }).runModeError, "");
});

test("close: 시작 요청 키는 망 오류 뒤 같은 상태에서만 다시 쓰고, 마감이 바뀌면 새 키 (R-01)", () => {
  const none = closeStartSig(null);
  const k1 = closeRequestKey(null, none, () => "K-1");
  eq(closeRequestKey({ ...k1, retry: true }, closeStartSig(null), () => "K-2").key, "K-1");   // 망 오류 · 503 뒤, 바뀐 것 없음 = 같은 키
  eq(closeRequestKey({ ...k1, retry: false }, none, () => "K-2").key, "K-2");                 // 끝난 요청 = 새 키
  // 시작 요청은 저장됐는데 답을 잃음 -> 다른 탭이 그 마감(7)을 취소 -> 이 탭이 취소된 마감을 보고 다시 [마감 시작]
  const lost = { ...k1, retry: true };
  const seen = closeStartSig(closeOf("CANCELLED"));
  ok(seen !== none, "마지막으로 본 마감 번호가 시그에 들어감");
  eq(closeRequestKey(lost, seen, () => "K-3").key, "K-3");
  eq(closeRequestKey(lost, closeStartSig(closeOf("CANCELLED", { close_id: 8 })), () => "K-4").key, "K-4");
  eq(closeStartSig(closeOf("CONFIRMED")), "start:7");
});

test("close: 실사 안내는 직접 세기 · 0의 뜻 · 저장 → 확정 순서를 알려 줌", () => {
  ok(COUNT_GUIDE_TEXT.includes("직접 세어"), "선반에서 직접 셈");
  ok(COUNT_GUIDE_TEXT.includes("0은"), "0의 뜻");
  ok(COUNT_GUIDE_TEXT.includes("[저장]") && COUNT_GUIDE_TEXT.includes("[확정]"), "할 일 순서");
});

test("close: closeConfirmText 확정 전에 재고가 바뀔 상품을 보여 줌", () => {
  const names = { 1: "미니멘토스", 2: "자유시간 Mini", 3: "M&M's" };
  const counts = [{ product_id: 1, counted: true, has_diff: true }, { product_id: 2, counted: true, has_diff: false },
    { product_id: 3, counted: true, has_diff: true }];
  eq(closeConfirmText(counts, names, 0),
    "마감을 확정하면 차이가 난 상품 2개의 재고가 센 수량으로 바뀝니다: 미니멘토스, M&M's\n선반에서 직접 센 수량이 맞을 때만 [확인]을 누르세요.");
  eq(closeConfirmText([{ product_id: 2, counted: true, has_diff: false }], names, 0),
    "차이가 난 상품이 없어 재고는 바뀌지 않습니다. 마감을 확정할까요?");
  eq(closeConfirmText([{ product_id: 9, counted: true, has_diff: true }], names, 2),
    "저장하지 않은 입력이 2줄 있습니다. 확정에는 저장한 값만 쓰입니다.\n"
    + "마감을 확정하면 차이가 난 상품 1개의 재고가 센 수량으로 바뀝니다: 상품 9\n선반에서 직접 센 수량이 맞을 때만 [확인]을 누르세요.");
});

test("close: closeConfirmText 차이 상품에 센 수량", () => {
  const counts = [{ product_id: 1, counted: true, counted_qty: 0, has_diff: true }, { product_id: 2, counted: true, counted_qty: 11, has_diff: true },
    { product_id: 3, counted: true, counted_qty: 5, has_diff: false }];
  eq(closeConfirmText(counts, { 1: "콜라", 2: "사이다", 3: "물" }, 0),
    "마감을 확정하면 차이가 난 상품 2개의 재고가 센 수량으로 바뀝니다: 콜라 0개, 사이다 11개\n선반에서 직접 센 수량이 맞을 때만 [확인]을 누르세요.");
});

test("close: confirmCountsOf", () => {
  const body = (id, phase, extra = {}) => ({ work_state: { close: { close_id: id, phase } }, close_counts: [{ product_id: 1 }], ...extra });
  eq(confirmCountsOf(body(5, "COUNTING"), 5), { counts: [{ product_id: 1 }] });
  const changed = { error: "마감 상태가 바뀌었습니다. 화면을 확인하고 다시 누르세요." };
  eq(confirmCountsOf(body(5, "COUNTING"), 6), changed);
  eq(confirmCountsOf(body(5, "CONFIRMED"), 5), changed);
  const unread = { error: "실사 내용을 다시 읽지 못했습니다. 다시 누르세요." };
  eq(confirmCountsOf(null, 5), unread);
  eq(confirmCountsOf(body(5, "COUNTING", { close_counts: undefined }), 5), unread);
});

// ---- 운영 모드 전환 (7회차 C-15 TM-01 · TM-05 · TM-06, 설계 3-4) ----
const swOf = (phase, extra = {}) => ({ phase, from: "NORMAL", to: "TEST", blocking: [], paused_applied: false,
  cancellable: phase === "WAITING", missing: [], ...extra });
// mode: 운영 모드, sw: work_state.switch, role: 역할 읽기 값, close: 마감 상태
const modeOf = (mode, { sw = null, role = "DEV", close = null, run_mode = "PAUSE" } = {}) =>
  applyRole(applyMessage(initialState(), snap({ work_state: { system_mode: mode, central: "RUNNING", run_mode,
    run_mode_applied: true, close, switch: sw } })), role);

test("switch: applyRole은 ADMIN · DEV만 남기고 그 밖은 null", () => {
  eq(applyRole(initialState(), "ADMIN").role, "ADMIN");
  eq(applyRole(initialState(), "DEV").role, "DEV");
  eq(applyRole(initialState(), "USER").role, null);
  eq(applyRole(initialState(), undefined).role, null);
  eq(initialState().role, null);
});

test("switch: 스냅샷 · work_state가 switch를 담고, 역할은 WS 스냅샷이 지우지 않음", () => {
  let s = modeOf("NORMAL", { role: "ADMIN" });
  eq(s.switch, null);
  s = applyMessage(s, { type: "work_state", data: { system_mode: "NORMAL", central: "RUNNING", switch: swOf("WAITING") } });
  eq(s.switch, swOf("WAITING"));
  // switch 칸이 없는 work_state는 지난 값
  eq(applyMessage(s, { type: "work_state", data: { system_mode: "NORMAL", central: "RUNNING" } }).switch, swOf("WAITING"));
  s = applyMessage(s, snap({ work_state: { system_mode: "TEST", central: "RUNNING", switch: swOf("CONFIRMING") } }));
  eq(s.switch.phase, "CONFIRMING");
  eq(s.role, "ADMIN");   // WS 스냅샷에는 역할이 없음: 읽어 둔 역할 그대로
  s = applyMessage(s, { type: "work_state", data: { system_mode: "TEST", central: "RUNNING", switch: null } });
  eq(s.switch, null);
  // REST 다시 읽기(계정을 붙인 스냅샷)에 role이 실려 오면 그 값
  eq(applyMessage(s, snap({ role: "DEV" })).role, "DEV");
});

test("switch: modeButtons — 모드별 버튼 하나, 전환 · 마감 중이면 없음", () => {
  eq(modeButtons(modeOf("NORMAL")), [{ to: "TEST", label: "시험 모드로", confirmText: SWITCH_CONFIRM_TEXT.TEST }]);
  eq(modeButtons(modeOf("TEST")), [{ to: "NORMAL", label: "정상 운영으로", confirmText: SWITCH_CONFIRM_TEXT.NORMAL }]);
  eq(modeButtons(modeOf("NORMAL", { sw: swOf("WAITING") })), []);
  eq(modeButtons(modeOf("TEST", { sw: swOf("CONFIRMING", { from: "TEST", to: "NORMAL" }) })), []);
  eq(modeButtons(modeOf("NORMAL", { close: { close_id: 1, phase: "COUNTING", blockers: [] } })), []);
  eq(modeButtons(modeOf("NORMAL", { close: { close_id: 1, phase: "CONFIRMED", blockers: [] } })).length, 1);   // 끝난 마감은 막지 않음
  eq(modeButtons(initialState()), []);   // 모드를 아직 모름
});

test("switch: systemModeRequest 확인 창 글 · 취소면 null", () => {
  for (const [mode, to] of [["NORMAL", "TEST"], ["TEST", "NORMAL"]]) {
    let shown = null;
    eq(systemModeRequest(modeOf(mode), to, (t) => { shown = t; return true; }), { mode: to });
    eq(shown, SWITCH_CONFIRM_TEXT[to]);
    eq(systemModeRequest(modeOf(mode), to, () => false), null);
  }
  eq(SWITCH_CONFIRM_TEXT.TEST, "새 주문 접수와 새 배정을 멈춥니다. 진행 중인 작업이 끝나면 시험용 기록으로 바꿉니다.");
  eq(SWITCH_CONFIRM_TEXT.NORMAL, "시험 작업이 모두 끝나야 바뀝니다. 바뀐 뒤에도 멈춤 상태이니 확인 목록을 본 뒤 [작업 시작]을 누르세요.");
  // 버튼이 없는 방향 · 전환 중이면 묻지도 않고 null
  let called = 0;
  eq(systemModeRequest(modeOf("NORMAL"), "NORMAL", () => { called++; return true; }), null);
  eq(systemModeRequest(modeOf("NORMAL", { sw: swOf("WAITING") }), "TEST", () => { called++; return true; }), null);
  eq(called, 0);
});

test("switch: applySystemModeReply 202 · 오류 글", () => {
  const s0 = modeOf("NORMAL");
  let s = applySystemModeReply(s0, 202, { system_mode: "NORMAL", switching: swOf("PAUSING"), changed: true });
  eq(s.switch, swOf("PAUSING")); eq(s.switchError, "");
  eq(modeButtons(s), []);
  // WS가 먼저 더 나중 단계를 알렸으면 202 본문으로 되돌리지 않음
  s = applySystemModeReply(applyMessage(s0, { type: "work_state", data: { system_mode: "NORMAL", central: "RUNNING", switch: swOf("WAITING") } }),
    202, { system_mode: "NORMAL", switching: swOf("PAUSING"), changed: true });
  eq(s.switch.phase, "WAITING");
  eq(applySystemModeReply(s0, 202, { system_mode: "NORMAL", switching: null, changed: false }).switch, null);
  const err = (status, body) => applySystemModeReply(s0, status, body).switchError;
  eq(err(403, { code: "NOT_DEV" }), "개발자 계정만 할 수 있습니다.");
  eq(err(403, { code: "NOT_ADMIN" }), "관리자만 할 수 있습니다.");
  eq(err(404, { code: "UNKNOWN_ACCOUNT" }), "계정을 찾지 못했습니다.");
  eq(err(409, { code: "MODE_SWITCHING" }), SWITCHING_TEXT);
  eq(err(409, { code: "CLOSING" }), "마감 중이라 할 수 없습니다.");
  eq(err(409, { code: "IDEMPOTENCY_CONFLICT" }), "같은 요청이 다른 내용으로 이미 쓰였습니다.");
  for (const reason of ["NO_TEST_DB", "TEST_DB_UNREACHABLE", "SAME_DB"]) {
    const t = err(409, { code: "SWITCH_UNAVAILABLE", detail: { reason } });
    ok(t.includes("시험용 기록") && !/DB|fleet|central|bridge/.test(t), t);
  }
  eq(err(503, { code: "BUSY" }), "서버가 바쁩니다.");
  eq(err(0, null), "서버에 닿지 못했습니다.");
});

test("switch: switchView 단계 글 · 막는 운반 건 줄 · 빠진 쪽 글", () => {
  eq(switchView(modeOf("NORMAL")), null);
  for (const phase of ["PAUSING", "WAITING", "SWITCHING", "CONFIRMING"]) {
    eq(switchView(modeOf("NORMAL", { sw: swOf(phase) })).phaseText, SWITCH_PHASE_TEXT[phase]);
  }
  const v = switchView(modeOf("NORMAL", { sw: swOf("WAITING", { blocking: [
    { trip_id: "T-1", status: "FILLING", reason: null },
    { trip_id: "T-2", status: "HELD", reason: "ARM_FAULT" },
    { trip_id: "T-3", status: "FILLING_PAUSE", reason: "PICK_FAILED" }] }) }));
  eq(v.fromTo, "정상 운영 → 시험 모드");
  eq(v.rows, [{ tripId: "T-1", statusText: "담는 중", reasonText: null },
    { tripId: "T-2", statusText: "주문 처리 보류", reasonText: "보류 · 팔 장애" },
    { tripId: "T-3", statusText: "담기 일시 중지", reasonText: "집기 실패" }]);
  eq(v.canCancel, true); eq(v.missingTexts, []); eq(v.stuck, false);
  const c = switchView(modeOf("TEST", { sw: swOf("CONFIRMING", { from: "TEST", to: "NORMAL", missing: ["central", "fleet"] }) }));
  eq(c.fromTo, "시험 모드 → 정상 운영");
  eq(c.canCancel, false);
  eq(c.missingTexts, [SWITCH_MISSING_TEXT.central, SWITCH_MISSING_TEXT.fleet]);
  eq(c.stuck, false);
  const b = switchView(modeOf("NORMAL", { sw: swOf("SWITCHING", { missing: ["bridge"] }) }));
  eq(b.missingTexts, [SWITCH_MISSING_TEXT.bridge]);
  eq(b.stuck, true);
  eq(SWITCH_MISSING_TEXT, { central: "주문 처리 프로그램을 다시 켜세요",
    fleet: "로봇 모드 전환이 끝났는지 확인하지 못했습니다. 알림 목록을 확인하세요",
    bridge: "모드 전환이 중간에 멈췄습니다. 실행 안내의 '다시 켜기'대로 서버를 다시 켜세요" });
  // 모르는 빠진 쪽 이름은 화면에 내지 않음(내부 이름)
  eq(switchView(modeOf("NORMAL", { sw: swOf("CONFIRMING", { missing: ["other"] }) })).missingTexts, []);
  // 모르는 단계도 빈 글이 아님
  ok(switchView(modeOf("NORMAL", { sw: swOf("ENTRY_CLOSE") })).phaseText.length > 0);
});

test("switch: 전환 중이면 [작업 시작] 꺼짐 · 409 MODE_SWITCHING 글", () => {
  const s = modeOf("NORMAL", { sw: swOf("WAITING") });
  const b = runModeButton(s);
  eq(b.label, "작업 시작"); eq(b.disabled, true); eq(b.note, SWITCHING_TEXT);
  eq(runModeButton(modeOf("NORMAL")).disabled, undefined);
  eq(applyRunModeReply(modeOf("NORMAL"), 409, { code: "MODE_SWITCHING" }).runModeError, SWITCHING_TEXT);
  eq(SWITCHING_TEXT, "운영 모드를 바꾸는 중이라 할 수 없습니다.");
});

test("switch: 전환이 끝나면 낡은 전환 · 작업 모드 오류를 지움", () => {
  let s = applySystemModeReply(modeOf("NORMAL", { sw: swOf("WAITING") }), 409, { code: "MODE_SWITCHING" });
  s = applyRunModeReply(s, 409, { code: "MODE_SWITCHING" });
  eq([s.switchError, s.runModeError], [SWITCHING_TEXT, SWITCHING_TEXT]);
  s = applyMessage(s, { type: "work_state", data: { system_mode: "TEST", central: "RUNNING", switch: null } });
  eq([s.switchError, s.runModeError], ["", ""]);
});

test("switch: testBanner는 시험 모드에서만", () => {
  eq(testBanner(modeOf("TEST")), { text: TEST_BANNER_TEXT });
  eq(TEST_BANNER_TEXT, "시험 모드");
  eq(testBanner(modeOf("NORMAL")), null);
  eq(testBanner(initialState()), null);
});

test("switch: 역할별 숨김 — [시험 모드로]는 DEV, [정상 운영으로]는 ADMIN · DEV, 역할을 모르면 둘 다 숨김", () => {
  eq(modeButtons(modeOf("NORMAL", { role: "DEV" })).map(b => b.label), ["시험 모드로"]);
  eq(modeButtons(modeOf("NORMAL", { role: "ADMIN" })), []);
  eq(modeButtons(modeOf("TEST", { role: "ADMIN" })).map(b => b.label), ["정상 운영으로"]);
  eq(modeButtons(modeOf("TEST", { role: "DEV" })).map(b => b.label), ["정상 운영으로"]);
  eq(modeButtons(modeOf("NORMAL", { role: null })), []);
  eq(modeButtons(modeOf("TEST", { role: null })), []);
  eq(modeButtons(modeOf("TEST", { role: "USER" })), []);   // applyRole이 null로 바꿈
  eq(modeButtons(modeOf("TEST", { role: "DEV", sw: swOf("WAITING", { from: "TEST", to: "NORMAL" }) })), []);
  // 숨긴 버튼은 요청도 만들지 않음
  eq(systemModeRequest(modeOf("NORMAL", { role: "ADMIN" }), "TEST", () => true), null);
});

test("switch: cancelRequest — 전환 중 · 취소 가능 · 역할이 맞을 때만, 확인 창 글", () => {
  const w = modeOf("NORMAL", { sw: swOf("WAITING") });
  let shown = null;
  eq(cancelRequest(w, (t) => { shown = t; return true; }), {});
  eq(shown, SWITCH_CANCEL_CONFIRM_TEXT);
  eq(cancelRequest(w, () => false), null);
  eq(cancelRequest(modeOf("NORMAL", { sw: swOf("WAITING"), role: "ADMIN" }), () => true), {});
  // 역할 없음 · ② 밖(취소 불가) · 전환 없음
  eq(cancelRequest(modeOf("NORMAL", { sw: swOf("WAITING"), role: null }), () => true), null);
  eq(cancelRequest(modeOf("NORMAL", { sw: swOf("SWITCHING") }), () => true), null);
  eq(cancelRequest(modeOf("NORMAL"), () => true), null);
});

test("switch: applyCancelReply — 202는 전환 비움, 409 둘은 사람 말, 앞 글은 지움", () => {
  const w = { ...modeOf("NORMAL", { sw: swOf("WAITING") }), switchError: "옛 글" };
  const ok202 = applyCancelReply(w, 202, { system_mode: "NORMAL", switching: null, canceled: true });
  eq([ok202.switch, ok202.switchError], [null, ""]);
  eq(applyCancelReply(w, 409, { code: "NOT_CANCELLABLE" }).switchError, "이미 기록을 바꾸기 시작해 그만둘 수 없습니다.");
  eq(applyCancelReply(w, 409, { code: "NOT_SWITCHING" }).switchError, "그만둘 전환이 없습니다.");
  eq(applyCancelReply(w, 409, { code: "NOT_CANCELLABLE" }).switch, w.switch);
  eq(applyCancelReply(w, 0, null).switchError, SWITCH_ERROR_TEXT.NETWORK);
  eq(applyCancelReply(w, 403, { code: "NOT_DEV" }).switchError, SWITCH_ERROR_TEXT.NOT_DEV);
  eq(SWITCH_CANCEL_ERROR_TEXT.NOT_CANCELLABLE, "이미 기록을 바꾸기 시작해 그만둘 수 없습니다.");
});

test("close: 전환 중에는 [마감 시작]이 꺼짐", () => {
  eq(closeView(modeOf("NORMAL", { sw: swOf("WAITING") })).canStart, false);
  eq(closeView(modeOf("NORMAL")).canStart, true);
});

test("switch: role이 null · 없는 스냅샷은 읽어 둔 역할을 지킴, 값이 있으면 갱신", () => {
  const s = modeOf("NORMAL", { role: "DEV" });
  const n = applyMessage(s, snap({ role: null }));
  eq(n.role, "DEV");
  eq(modeButtons(n).length, 1);
  eq(applyMessage(s, snap()).role, "DEV");
  eq(applyMessage(s, snap({ role: "ADMIN" })).role, "ADMIN");
});

// ---- 시험 → 정상 ② 시험 건 [중단] (TM-03) ----
test("abort: [중단] 줄은 DEV · 시험 → 정상 · ②일 때만 보임", () => {
  const w = (from, phase, role) => modeOf(from, { sw: swOf(phase, { from, to: from === "TEST" ? "NORMAL" : "TEST" }), role });
  eq(abortRowsVisible(w("TEST", "WAITING", "DEV")), true);
  eq(abortRowsVisible(w("NORMAL", "WAITING", "DEV")), false);       // 방향
  eq(abortRowsVisible(w("TEST", "PAUSING", "DEV")), false);         // 단계
  eq(abortRowsVisible(w("TEST", "SWITCHING", "DEV")), false);
  eq(abortRowsVisible(w("TEST", "WAITING", "ADMIN")), false);       // 역할
  eq(abortRowsVisible(w("TEST", "WAITING", null)), false);
  eq(abortRowsVisible(modeOf("TEST")), false);                      // 전환 없음
});

test("abort: abortPayload 칸 이름은 abort_trip.py confirm과 같은 다섯", () => {
  const s = applyMessage(modeOf("TEST"), { type: "robots", data: { robots: [
    { robot_id: "arm_right", kind: "ARM", trip_id: "T-1" }, { robot_id: "arm_left", kind: "ARM", trip_id: "T-1" },
    { robot_id: "arm_ship", kind: "ARM", trip_id: "T-1" }, { robot_id: "pode_1", kind: "POD", trip_id: "T-1" }] } });
  const p = abortPayload({ accountId: 3, tripId: "T-1", checked: true, stage: "PLAN", note: "  계획 실패함 " }, s);
  eq(p, { account_id: 3, trip_id: "T-1", via: "button",
    confirm: { method: "button", stage: "PLAN", note: "계획 실패함", arm: "arm_left,arm_right", statement: ABORT_STATEMENT } });
  eq(Object.keys(p.confirm).sort(), ["arm", "method", "note", "stage", "statement"]);
  // 이어진 팔이 없으면 빈 글
  eq(abortPayload({ accountId: 3, tripId: "T-9", checked: true, stage: "UNKNOWN", note: "12345" }, s).confirm.arm, "");
});

test("abort: abortPayload 오류 — 확인 안 함 · 단계 없음 · 사유 4글자", () => {
  const s = modeOf("TEST");
  const f = { accountId: 3, tripId: "T-1", checked: true, stage: "PLAN", note: "12345" };
  eq(abortPayload({ ...f, checked: false }, s), { error: ABORT_ERROR_TEXT.CHECK });
  eq(abortPayload({ ...f, stage: "" }, s), { error: ABORT_ERROR_TEXT.STAGE });
  eq(abortPayload({ ...f, note: "1234" }, s), { error: ABORT_ERROR_TEXT.NOTE });
  eq(abortPayload({ ...f, note: "  123 4  " }, s).error, undefined);   // 앞뒤 빈칸을 뺀 길이가 5
  eq(abortPayload({ ...f, note: "    12" }, s), { error: ABORT_ERROR_TEXT.NOTE });
});

test("abort: 확인 문장 · 단계 표는 사례 파일(abort_trip.py와 같은 쪽)과 같음", async () => {
  const c = await (await fetch("./abort_confirm_cases.json")).json();
  eq(ABORT_STATEMENT, c.statement);
  eq(ABORT_STAGES, c.stages);
  eq(c.stages.length, 8);
});

test("abort: ORDER_STATE 거절은 날 코드 대신 화면 글", () => {
  const key = abortKey("T-1");
  let s = startCommand(modeOf("TEST"), key, "abort_trip", "R-1");
  s = applyCommandReply(s, key, 202, {});
  s = applyMessage(s, { type: "command_result", data: { request_id: "R-1", command: "abort_trip", target: "T-1",
    result: "REJECTED", reason: "ORDER_STATE", detail: "" } });
  eq(abortResultText(s, "T-1"), "지금은 중단할 수 없는 상태입니다. 실행 안내의 손 정리를 따르세요");
  ok(!abortResultText(s, "T-1").includes("ORDER_STATE"));
  eq(abortResultText(s, "T-2"), null);
  for (const code of ["ORDER_STATE", "NOT_FOUND"]) eq(ABORT_REJECT_TEXT[code], abortResultText(s, "T-1"));
  // 처리됨이면 기존 글
  const d = applyMessage(startCommand(modeOf("TEST"), key, "abort_trip", "R-2"), { type: "command_result", data: { request_id: "R-2", result: "ACCEPTED" } });
  eq(abortResultText(d, "T-1"), "처리됨");
});

test("abort: 거절 안내 표에 맞는 ORDER_STATE 거절은 그 안내 (B-07)", () => {
  const key = abortKey("T-1");
  const rejected = (detail) => applyMessage(applyCommandReply(startCommand(modeOf("TEST"), key, "abort_trip", "R-1"), key, 202, {}),
    { type: "command_result", data: { request_id: "R-1", command: "abort_trip", target: "T-1", result: "REJECTED", reason: "ORDER_STATE", detail } });
  eq(abortResultText(rejected("T-1: pode1 is isolated, waiting for the arm result"), "T-1"),
     "거절: 로봇이 격리되어 팔 결과를 기다리는 중입니다. 잠시 뒤 다시 누르세요. 결과가 오지 않으면 그 Pode의 [운행 복귀 확인]을 먼저 하세요.");
  // 표에 없는 한국어 문장은 지금 고정 글
  eq(abortResultText(rejected("T-1: 보류 · 끝난 주문이거나 로봇에 묶이지 않음"), "T-1"), ABORT_REJECT_TEXT.ORDER_STATE);
});

test("abort: UNKNOWN_TRIP 오류는 화면 글", () => {
  const key = abortKey("T-1");
  const s = applyCommandReply(startCommand(modeOf("TEST"), key, "abort_trip", "R-1"), key, 404, { code: "UNKNOWN_TRIP" });
  eq(s.commands[key].phase, "error");
  eq(abortResultText(s, "T-1"), ABORT_REJECT_TEXT.UNKNOWN_TRIP);
  eq(ABORT_REJECT_TEXT.UNKNOWN_TRIP, "지금은 중단할 수 없는 상태입니다. 실행 안내의 손 정리를 따르세요");
});

test("abort: ESTOP 보류의 ORDER_STATE 거절은 비상정지 글", () => {
  const key = abortKey("T-1");
  const base = { ...modeOf("TEST"), trips: { "T-1": { trip_id: "T-1", status: "HELD", hold_reason: "ESTOP" } } };
  const rejected = (reason) => applyMessage(applyCommandReply(startCommand(base, key, "abort_trip", "R-1"), key, 202, {}),
    { type: "command_result", data: { request_id: "R-1", command: "abort_trip", target: "T-1", result: "REJECTED", reason, detail: "" } });
  eq(abortResultText(rejected("ORDER_STATE"), "T-1"), ESTOP_TEXT.abortHeld);
  // 옛 키(FORCE_NOT_HELD)는 사유 코드로 오지 않으므로 비상정지 글로 바꾸지 않음
  ok(abortResultText(rejected("FORCE_NOT_HELD"), "T-1") !== ESTOP_TEXT.abortHeld);
});

test("abort: 앞 안내에 쓸 담은 수", () => {
  const s = applyMessage(modeOf("TEST"), { type: "trip_changed", data: { trip_id: "T-1", status: "FILLING", items: [
    { product_id: 1, qty_ordered: 4, qty_placed: 2 }, { product_id: 2, qty_ordered: 1, qty_placed: 1 }] } });
  eq(abortPlaced(s, "T-1"), 3);
  eq(abortPlaced(s, "T-9"), 0);
});

// ---- 시험 화면 (7회차 C-15 TM-13, 설계 3-6): 로봇 여섯 줄, 강제 입력 · 해제 · 충전 끝내기 ----
const rb = (robot_id, kind, mode, forced = [], extra = {}) =>
  ({ robot_id, kind, fsm_state: "IDLE", fault: "NONE", fault_reason: "", battery: 80, x: 0, y: 0, trip_id: "", mode, forced, ...extra });
const testOf = (robots, opts = {}) => applyMessage(modeOf("TEST", opts), { type: "robots", data: { robots } });

test("test: 시험 메뉴는 시험 모드 · DEV · 전환 없음일 때만", () => {
  eq(testMenuVisible(modeOf("TEST", { role: "DEV" })), true);
  eq(testMenuVisible(modeOf("NORMAL", { role: "DEV" })), false);                 // 정상 운영
  eq(testMenuVisible(modeOf("TEST", { role: "ADMIN" })), false);                 // 역할
  eq(testMenuVisible(modeOf("TEST", { role: null })), false);
  eq(testMenuVisible(modeOf("TEST", { role: "DEV", sw: swOf("WAITING", { from: "TEST", to: "NORMAL" }) })), false);   // 전환 중
  eq(testMenuVisible(initialState()), false);
});

test("test: FORCE_KEYS는 사례 파일(서버 FORCE_KEYS와 같은 쪽)과 같음", async () => {
  const cases = await (await fetch("./force_keys_cases.json")).json();
  eq(FORCE_KEYS, cases);
  ok(cases.some(c => c.rule === "empty"), "PAUSED 값 없음 규칙");
});

test("test: testRows는 늘 여섯 줄(pode1 ~ pode3, arm_left, arm_right, arm_ship)", () => {
  const rows = testRows(testOf([rb("pode2", "POD", "TEST", ["nav_fail", "ERROR"]), rb("arm_ship", "ARM", "NORMAL")]));
  eq(rows.map(r => r.robotId), ["pode1", "pode2", "pode3", "arm_left", "arm_right", "arm_ship"]);
  const p2 = rows[1];
  eq([p2.modeText, p2.stateText, p2.forcedTexts], ["시험 모드", "대기", ["이동 실패", "고장"]]);
  eq(p2.choices, [{ kind: "CONDITION", key: "nav_fail", rule: "int>=1" }, { kind: "STATE", key: "ERROR", rule: "any" }]);
  eq(rows[5].modeText, "정상 운영");
  // 상태를 받지 못한 로봇도 줄은 있음
  eq([rows[0].modeText, rows[0].stateText, rows[0].forcedTexts], ["모름", "상태를 받지 못함", []]);
});

test("test: testRows 고르기 표는 로봇별로 FORCE_KEYS 그대로", () => {
  const rows = testRows(testOf([]));
  const by = Object.fromEntries(rows.map(r => [r.robotId, r.choices.map(c => `${c.kind}:${c.key}:${c.rule}`)]));
  eq(by.arm_left, ["STATE:ERROR:any", "STATE:PAUSED:empty", "CONDITION:hide_kind:one_of:choco_bar,mentos,choco_ball"]);
  eq(by.arm_right, by.arm_left);
  eq(by.arm_ship, ["CONDITION:swap_fail:one_of:TAKE_FULL,PUT_EMPTY"]);
  eq(by.pode3, ["CONDITION:nav_fail:int>=1", "STATE:ERROR:any"]);
});

test("test: 줄 버튼 — 조건 · 상태는 표에 있을 때, 해제는 모두, 충전 끝내기는 Pode만", () => {
  const rows = testRows(testOf([]));
  const by = Object.fromEntries(rows.map(r => [r.robotId, r.buttons.map(b => b.label)]));
  eq(by.pode1, ["조건 넣기", "상태 넣기", "강제 해제", "충전 끝내기"]);
  eq(by.arm_left, ["조건 넣기", "상태 넣기", "강제 해제"]);
  eq(by.arm_ship, ["조건 넣기", "강제 해제"]);
});

test("test: forced의 모르는 키는 날 이름 대신 화면 말", () => {
  const [p1] = testRows(testOf([rb("pode1", "POD", "TEST", ["battery"])]));
  eq(p1.forcedTexts, ["그 밖의 강제 값"]);
  ok(!p1.forcedTexts.join("").includes("battery"));
  const [, , , al] = testRows(testOf([rb("arm_left", "ARM", "TEST", ["PAUSED", "hide_kind"])]));
  eq(al.forcedTexts, ["일시 정지", "상품 숨기기"]);
});

test("test: forceConfirm — 대상 · 지금 값 → 바꿀 값", () => {
  const rows = testRows(testOf([rb("pode1", "POD", "TEST", ["ERROR"]), rb("arm_left", "ARM", "TEST"), rb("arm_ship", "ARM", "TEST")]));
  eq(forceConfirm(rows[0], "CONDITION", "nav_fail", "2"), { target: "pode1", nowText: "고장", nextText: "이동 실패 2회" });
  eq(forceConfirm(rows[3], "STATE", "PAUSED", ""), { target: "arm_left", nowText: "없음", nextText: "일시 정지" });
  eq(forceConfirm(rows[3], "STATE", "ERROR", "집게 고장 흉내"), { target: "arm_left", nowText: "없음", nextText: "고장 · 집게 고장 흉내" });
  const prods = [{ kind: "mentos", name: "미니멘토스 레인보우" }, { kind: "choco_ball", name: "M&M's" }];
  eq(forceConfirm(rows[3], "CONDITION", "hide_kind", "choco_ball", prods).nextText, "상품 숨기기 · M&M's");
  eq(forceConfirm(rows[3], "CONDITION", "hide_kind", "mentos").nextText, "상품 숨기기 · mentos");
  eq(forceConfirm(rows[5], "CONDITION", "swap_fail", "TAKE_FULL").nextText, "교환 실패 · 찬 바구니 빼기");
  eq(forceConfirm(rows[0], "CLEAR", "", ""), { target: "pode1", nowText: "고장", nextText: "강제 값 없음" });
});

test("test: forceConfirm 규칙 밖은 오류 (nav_fail 0 · 정수 아님 · PAUSED 값 · 목록 밖 · 표에 없는 키 · CLEAR 값)", () => {
  const rows = testRows(testOf([]));
  const err = (r, k, key, v) => forceConfirm(r, k, key, v).error;
  ok(err(rows[0], "CONDITION", "nav_fail", "0"), "nav_fail 0");
  ok(err(rows[0], "CONDITION", "nav_fail", ""), "nav_fail 빈 값");
  ok(err(rows[0], "CONDITION", "nav_fail", "1.5"), "nav_fail 소수");
  ok(err(rows[0], "CONDITION", "nav_fail", "-1"), "nav_fail 음수");
  ok(err(rows[3], "STATE", "PAUSED", "x"), "PAUSED는 값 없이");
  ok(err(rows[3], "CONDITION", "hide_kind", "mygummy"), "hide_kind 목록 밖");
  ok(err(rows[5], "STATE", "ERROR", "사유"), "출고 팔에는 상태 키 없음");
  ok(err(rows[0], "CONDITION", "hide_kind", "mentos"), "Pode에는 hide_kind 없음");
  ok(err(rows[0], "CLEAR", "", "x"), "CLEAR는 값 없이");
  eq(err(rows[0], "CONDITION", "nav_fail", "3"), undefined);
  eq(err(rows[0], "STATE", "ERROR", ""), undefined);   // ERROR는 아무 값(빈 값도)
});

test("test: forcePayload · chargeEndPayload 칸", () => {
  eq(forcePayload(900, "pode1", "CONDITION", "nav_fail", " 2 "), { account_id: 900, robot_id: "pode1", kind: "CONDITION", key: "nav_fail", value: "2" });
  eq(forcePayload(900, "arm_left", "STATE", "PAUSED", ""), { account_id: 900, robot_id: "arm_left", kind: "STATE", key: "PAUSED", value: "" });
  eq(forcePayload(900, "pode1", "CLEAR", "nav_fail", "3"), { account_id: 900, robot_id: "pode1", kind: "CLEAR", key: "", value: "" });
  eq(chargeEndPayload(900, "pode2"), { account_id: 900, robot_id: "pode2" });
  eq(chargeEndConfirm(testRows(testOf([rb("pode2", "POD", "TEST")]))[1]), { target: "pode2", nowText: "대기", nextText: "충전 끝" });
});

test("test: 거절 둘 — NOT_TEST_MODE · ROBOT_REJECTED는 화면 말", () => {
  const key = testKey("pode1");
  const sent = (rid) => applyCommandReply(startCommand(modeOf("TEST"), key, "force_input", rid), key, 202, {});
  const result = (s, rid, reason, detail) => applyMessage(s, { type: "command_result", data: { request_id: rid, command: "force_input",
    target: "pode1", result: "REJECTED", reason, detail } });
  eq(testResultText(result(sent("R-1"), "R-1", "NOT_TEST_MODE", "system mode is NORMAL"), "pode1"), "로봇이 아직 시험 모드로 바뀌지 않았습니다");
  eq(testResultText(result(sent("R-2"), "R-2", "ROBOT_REJECTED", "NOT_FOUND unknown CONDITION nav_fail='0'"), "pode1"),
    "로봇이 거절했습니다: 받지 않는 키나 값");
  eq(testResultText(result(sent("R-3"), "R-3", "ROBOT_REJECTED", "NOT_TEST_MODE mode is NORMAL"), "pode1"),
    "로봇이 거절했습니다: 로봇이 시험 모드가 아님");
  const odd = testResultText(result(sent("R-4"), "R-4", "ROBOT_REJECTED", "WEIRD_CODE something"), "pode1");
  ok(odd.startsWith("로봇이 거절했습니다: 알 수 없는 사유"), odd);
  ok(!/mode is|unknown CONDITION|something/.test(odd), odd);   // 로봇이 보낸 영어 글은 화면에 싣지 않음
  eq(testResultText(modeOf("TEST"), "pode1"), null);
  // 받아들여지면 기존 관리 명령 결과 글(commandView)
  const done = applyMessage(sent("R-5"), { type: "command_result", data: { request_id: "R-5", result: "ACCEPTED" } });
  eq(testResultText(done, "pode1"), commandView(done, key, "robot", null).text);
  eq(testResultText(done, "pode1"), "처리됨");
});

test("test: 보내기 실패(HTTP)는 화면 말, 날 코드 없음", () => {
  const key = testKey("arm_left");
  const fail = (status, code) => testResultText(applyCommandReply(startCommand(modeOf("TEST"), key, "force_input", "R"), key, status,
    code ? { code } : null), "arm_left");
  eq(fail(404, "UNKNOWN_COMMAND"), TEST_ERROR_TEXT.UNKNOWN_COMMAND);
  eq(fail(403, "NOT_DEV"), TEST_ERROR_TEXT.NOT_DEV);
  eq(fail(409, "MODE_SWITCHING"), TEST_ERROR_TEXT.MODE_SWITCHING);
  eq(fail(400, "BAD_REQUEST"), TEST_ERROR_TEXT.BAD_REQUEST);
  eq(fail(404, "UNKNOWN_ROBOT"), TEST_ERROR_TEXT.UNKNOWN_ROBOT);
  eq(fail(0, null), TEST_ERROR_TEXT.NETWORK);
  eq(fail(503, "BUSY"), TEST_ERROR_TEXT.BUSY);
  ok(fail(500, null).startsWith(TEST_ERROR_TEXT.OTHER));
  for (const c of ["UNKNOWN_COMMAND", "NOT_DEV", "MODE_SWITCHING", "BAD_REQUEST"]) ok(!fail(400, c).includes(c), c);
  // 보내는 중 · 기다리는 중에는 그 줄 버튼이 꺼짐
  const s = startCommand(modeOf("TEST"), key, "force_input", "R");
  eq(testBusy(s, "arm_left"), true);
  eq(testBusy(s, "arm_right"), false);
  eq(testBusy(applyCommandReply(s, key, 404, { code: "UNKNOWN_COMMAND" }), "arm_left"), false);
});

test("test: 시험 줄 명령 칸은 로봇 카드 명령 칸과 따로", () => {
  eq(testKey("arm_left") !== "arm_left", true);
  const s = startCommand(modeOf("TEST"), testKey("arm_left"), "force_input", "R");
  eq(commandView(s, "arm_left", "robot", "ERROR").enabled, true);   // 카드의 [장애 처리 완료]는 그대로 켜짐
});

// ---- [운행 복귀 확인] (C-15 보완) ----
const isoAlert = (message, at = "2026-12-16T19:00:00", id = 1, robot = "pode1") =>
  ({ alert_id: id, level: "ERROR", code: "ROBOT_ISOLATED", message, robot_id: robot, created_at: at });
const withAlerts = (...alerts) => ({ ...initialState(), alerts });
test("admin: isolationZones는 격리 알림의 holds 목록을 읽음", () => {
  const z = (m) => isolationZones(withAlerts(isoAlert(m)), "pode1");
  eq(z("ROBOT_ERROR (FORCED ); holds ['HALL', 'WORK_DOCK']"), ["HALL", "WORK_DOCK"]);
  eq(z("ROBOT_ERROR (FORCED ); holds []"), []);
  eq(z("x; holds ['hall']"), null);
  eq(z("x; holds [HALL WORK_DOCK]"), null);
  eq(z("x; holds ['HALL'] trailing"), null);
});
test("admin: isolationZones 알림 없음 · 다른 Pode · 가장 늦은 알림", () => {
  eq(isolationZones(initialState(), "pode1"), null);
  eq(isolationZones(withAlerts(isoAlert("x; holds ['HALL']", "2026-12-16T19:00:00", 1, "pode2")), "pode1"), null);
  eq(isolationZones(withAlerts(isoAlert("x; holds ['HALL']", "2026-12-16T19:00:00", 1), isoAlert("x; holds ['J_E']", "2026-12-16T19:05:00", 2)), "pode1"), ["J_E"]);
  eq(isolationZones(withAlerts(isoAlert("x; holds ['J_E']", "2026-12-16T19:05:00", 2), isoAlert("x; holds ['HALL']", "2026-12-16T19:00:00", 1)), "pode1"), ["J_E"]);
});
test("admin: Pode ERROR 카드의 [운행 복귀 확인] 버튼", () => {
  const robots = [{ robot_id: "pode1", kind: "POD", fault: "ERROR" }, { robot_id: "arm_left", kind: "ARM", fault: "ERROR" }, { robot_id: "pode2", kind: "POD", fault: "OUT_OF_SERVICE" }];
  const known = { ...withAlerts(isoAlert("x; holds ['HALL']")), robots };
  let v = commandView(known, "pode1", "robot", "ERROR");
  eq(v.buttons[0].kind, "confirm_clear"); eq(v.buttons[0].disabled, false); eq(v.note, null);
  v = commandView({ ...initialState(), robots }, "pode1", "robot", "ERROR");
  eq(v.buttons[0].disabled, true); eq(v.note, CONFIRM_CLEAR_UNKNOWN);
  ok(!commandView(known, "arm_left", "robot", "ERROR").buttons.some(b => b.kind === "confirm_clear"), "팔에는 없음");
  eq(commandView(known, "pode2", "robot", "OUT_OF_SERVICE").buttons.map(b => b.kind), ["reinstate_empty", "reinstate_none"]);
});
test("admin: [운행 복귀 확인] 창 글과 본문", () => {
  eq(confirmOf("confirm_clear", { pode: "pode1", zones: ["HALL", "WORK_DOCK"] }).lines[0],
     "pode1 · 쥔 구역: 복도(HALL) · 작업대 도크(WORK_DOCK). 현장에서 이 구역이 비었는지 확인하세요. 확인하면 다른 Pode가 이 구역을 지나갑니다.");
  eq(confirmOf("confirm_clear", { pode: "pode1", zones: [] }).lines[0], "pode1 · 쥔 구역 없음. 운행에서 빼고 [다시 투입]을 기다립니다.");
  eq(confirmOf("confirm_clear", { pode: "pode1", zones: [] }).check, null);
  const clearBody = sendPayload(initialState(), { command: "confirm_clear", target: "robot", key: "pode1", kind: "confirm_clear", card: { zones: ["HALL"] } }, null, 7).body;
  eq(clearBody, { account_id: 7, robot_id: "pode1", zone_ids: ["HALL"], via: "button" });
  eq(Object.keys(clearBody).sort(), ["account_id", "robot_id", "via", "zone_ids"]);   // 서버는 confirm 칸을 받지 않음
});

// ---- 통신이 끊긴 Pode의 [운행 복귀 확인] (TT-124, 설계 5-5) ----
const lostAlert = (message, at = "2026-12-24T10:00:00", id = 11, robot = "pode1") =>
  ({ alert_id: id, level: "WARN", code: "COMM_LOST", message, robot_id: robot, created_at: at });
test("parseKeeps: 끝 drives on to 있음 · 없음 · 빈 목록 · 잘못된 코드", () => {
  eq(parseKeeps("no state for 3.0 s, keeps ['HALL', 'WORK_DOCK']"), ["HALL", "WORK_DOCK"]);
  eq(parseKeeps("no state for 3.0 s, keeps ['HALL'], drives on to W (about 12 s)"), ["HALL"]);
  eq(parseKeeps("no state for 3.0 s, keeps []"), []);
  eq(parseKeeps("no state for 3.0 s, keeps ['hall']"), null);
  eq(parseKeeps("no state for 3.0 s, keeps ['HALL'] trailing"), null);
  eq(parseKeeps(null), null);
});
test("clearZones: fault에 맞는 알림만, 가장 늦은 것", () => {
  const robots = (fault) => [{ robot_id: "pode1", kind: "POD", fault }];
  const iso = { alert_id: 1, level: "ERROR", code: "ROBOT_ISOLATED", message: "x; holds ['J_E']", robot_id: "pode1", created_at: "2026-12-24T09:00:00" };
  const lost = [lostAlert("no state for 3.0 s, keeps ['HALL']", "2026-12-24T09:30:00", 10),
                lostAlert("no state for 3.0 s, keeps ['HALL', 'WORK_DOCK']", "2026-12-24T10:00:00", 11),
                lostAlert("no state for 3.0 s, keeps ['OUT_DOCK']", "2026-12-24T10:30:00", 12, "pode2")];
  const s = (fault) => ({ ...initialState(), robots: robots(fault), alerts: [iso, ...lost] });
  eq(clearZones(s("COMM_LOST"), "pode1"), ["HALL", "WORK_DOCK"]);
  eq(clearZones(s("ERROR"), "pode1"), ["J_E"]);
  eq(clearZones({ ...s("COMM_LOST"), alerts: [iso] }, "pode1"), null);   // 격리 알림만 있으면 못 읽음
  eq(clearZones(s("NONE"), "pode1"), null);
});
test("commandView: COMM_LOST Pode에 [운행 복귀 확인], 팔 · 고장 없는 Pode에는 없음", () => {
  const robots = [{ robot_id: "pode1", kind: "POD", fault: "COMM_LOST" }, { robot_id: "pode3", kind: "POD", fault: "NONE" },
                  { robot_id: "arm_left", kind: "ARM", fault: "COMM_LOST" }];
  const s = { ...initialState(), robots, alerts: [lostAlert("no state for 3.0 s, keeps ['HALL', 'WORK_DOCK']")] };
  const v = commandView(s, "pode1", "robot", "COMM_LOST");
  eq([v.buttons[0].kind, v.buttons[0].disabled, v.note], ["confirm_clear", false, null]);
  eq(commandView({ ...s, alerts: [] }, "pode1", "robot", "COMM_LOST").note, CONFIRM_CLEAR_UNKNOWN);
  ok(!commandView(s, "pode3", "robot", "IDLE").buttons.some(b => b.kind === "confirm_clear"));
  ok(!commandView(s, "arm_left", "robot", "").buttons.some(b => b.kind === "confirm_clear"));
});
test("confirmOf: 통신이 끊긴 Pode면 덧줄", () => {
  const lines = (fault) => confirmOf("confirm_clear", { pode: "pode1", zones: ["HALL"], fault }).lines;
  eq(lines("COMM_LOST")[1], CONFIRM_CLEAR_COMM_LOST);
  eq(lines("ERROR").length, 1);
});

test("admin: 팔 카드는 운반 건이 없으면 보조 줄이 비고, Pode는 배터리", () => {
  const s = applyMessage(initialState(), snap({ robots: [
    { robot_id: "arm1", kind: "ARM", fsm_state: "IDLE", fault: "NONE", battery: 90, trip_id: null },
    { robot_id: "pode1", kind: "POD", fsm_state: "IDLE", fault: "NONE", battery: 81.4, trip_id: null },
    { robot_id: "pode2", kind: "POD", fsm_state: "MOVING", fault: "NONE", battery: 50, trip_id: "O-9-1" },
  ] }));
  eq(robotCards(s).map(r => r.sub), ["", "배터리 81%", "O-9-1"]);
});

// ---- 마감 보완 4-2: 센 수량 다시 채우기 · 마감 번호에 묶기 · 저장 중 고친 칸 ----
const dr = (extra = {}) => ({ text: "", qtyTouched: false, reason: "", note: "", touched: false, pairTouched: false, ...extra });
test("close: refillDraft", () => {
  eq(refillDraft(dr(), { counted_qty: 0, reason: "LOST", note: "x" }), dr({ text: "0", reason: "LOST", note: "x" }));
  eq(refillDraft(dr({ text: "7" }), { counted_qty: null, reason: null, note: null }).text, "");
  eq(refillDraft(dr({ text: "7", qtyTouched: true, touched: true }), { counted_qty: 3, reason: "LOST", note: "n" }),
    dr({ text: "7", qtyTouched: true, touched: true, reason: "LOST", note: "n" }));
  eq(refillDraft(dr({ reason: "OTHER", note: "mine", pairTouched: true, touched: true }), { counted_qty: 3, reason: "LOST", note: "n" }),
    dr({ text: "3", reason: "OTHER", note: "mine", pairTouched: true, touched: true }));
  const d = dr();
  eq(refillDraft(d, undefined), d);
  eq(refillDraft(dr(), { counted_qty: 4, reason: "LOST", note: "n" }).qtyTouched, false);
});
test("close: 다시 채운 뒤 사유만 바꿔 저장한 본문에 counted_qty 없음", () => {
  const d = refillDraft(dr(), { counted_qty: 4, reason: "LOST", note: "" });
  Object.assign(d, { reason: "DAMAGED", pairTouched: true, touched: true });
  const it = countPayload([{ product_id: 1, ...d }]).items[0];
  ok(!Object.hasOwn(it, "counted_qty"), "counted_qty 키 없음");
  eq(it.reason, "DAMAGED");
});
test("close: savedCountsFor", () => {
  let s = applyMessage(initialState(), snap({ work_state: { system_mode: "NORMAL", central: "RUNNING", close: { close_id: 5, phase: "COUNTING" } },
    close_counts: [{ product_id: 1, counted: true, counted_qty: 2, has_diff: false, reason: null, note: null }] }));
  eq(s.closeCountsFor, 5);
  eq(savedCountsFor(s, 5).length, 1);
  eq(savedCountsFor(s, 6), []);
  s = applyMessage(s, { type: "work_state", data: { close: { close_id: 6, phase: "COUNTING" } } });
  eq(s.closeCountsFor, 5);
  eq(savedCountsFor(s, 6), []);
});
test("close: settleSaved 저장 중에 사유만 고친 줄", () => {
  const drafts = { 1: dr({ text: "3", qtyTouched: true, touched: true }) };
  const pay = countPayload([{ product_id: 1, ...drafts[1] }]);
  const sent = sentFields(pay, drafts);
  eq(sent, { 1: { qty: "3" } });
  Object.assign(drafts[1], { reason: "LOST", pairTouched: true, touched: true });
  const out = settleSaved(drafts, sent);
  eq([out[1].qtyTouched, out[1].pairTouched, out[1].touched], [false, true, true]);
  const it = countPayload([{ product_id: 1, ...out[1] }]).items[0];
  eq(it, { product_id: 1, reason: "LOST", note: null });
  ok(!Object.hasOwn(it, "counted_qty"), "counted_qty 키 없음");
  // 저장 뒤에도 사유만 바꾼 줄은 저장 안 된 줄로 남아 이탈 경고가 뜸
  eq(unsavedRows(out), 1);
  eq(leaveWarning({ close: { close_id: 5, phase: "COUNTING" } }, out, 5), true);
});
test("close: settleSaved 저장 중에 수량을 고친 줄", () => {
  const drafts = { 1: dr({ text: "3", qtyTouched: true, touched: true, reason: "LOST", pairTouched: true }) };
  const sent = sentFields(countPayload([{ product_id: 1, ...drafts[1] }]), drafts);
  eq(sent, { 1: { qty: "3", pair: { reason: "LOST", note: "" } } });
  drafts[1].text = "4";
  const out = settleSaved(drafts, sent);
  eq([out[1].qtyTouched, out[1].pairTouched, out[1].touched], [true, false, true]);
  eq(countPayload([{ product_id: 1, ...out[1] }]).items[0].counted_qty, 4);
});
test("close: needsRefill", () => {
  // 저장 0줄인 이 마감의 스냅샷이 온 뒤 표를 만들면(refilledFor = 5) 다시 채우지 않음
  eq(needsRefill(5, 5, 5), false);
  // 표가 스냅샷보다 먼저 만들어졌다가(refilledFor null) 스냅샷이 오면 채움, 채운 뒤에는 다시 안 함
  eq(needsRefill(null, 5, null), false);
  eq(needsRefill(null, 5, 5), true);
  eq(needsRefill(5, 5, 5), false);
  // 다른 마감 번호의 스냅샷이면 채우지 않음
  eq(needsRefill(null, 6, 5), false);
});

test("close: leaveWarning", () => {
  const st = (phase) => ({ close: phase ? { close_id: 5, phase } : null });
  const d = (n) => { const o = {}; for (let i = 0; i < n; i++) o[i + 1] = { touched: true }; o[99] = { touched: false }; return o; };
  eq(unsavedRows(d(2)), 2);
  eq(leaveWarning(st(null), d(1), 5), false);
  eq(leaveWarning(st("COUNTING"), d(0), 5), false);
  eq(leaveWarning(st("COUNTING"), d(1), 5), true);
  eq(leaveWarning(st("WAITING"), d(1), 5), true);
  eq(leaveWarning(st("WAIT_HOLD"), d(1), 5), true);
  eq(leaveWarning(st("WAIT_HOLD"), d(0), 5), false);
  eq(leaveWarning(st("CONFIRMED"), d(1), 5), false);
  // 입력 표가 앞 마감(4)의 것이면(다른 탭이 새 마감 5를 시작함) 남은 입력이 있어도 경고하지 않음
  eq(leaveWarning(st("WAIT_HOLD"), d(1), 4), false);
  eq(leaveWarning(st("COUNTING"), d(1), 4), false);
  eq(leaveWarning(st("COUNTING"), d(1), null), false);
});

test("close: outboundAllowed", () => {
  const st = (phase) => ({ close: phase ? { close_id: 5, phase } : null });
  eq(outboundAllowed(st(null)), true);
  eq(outboundAllowed(st("WAIT_HOLD")), false);
  eq(outboundAllowed(st("WAITING")), false);
  eq(outboundAllowed(st("COUNTING")), false);
  eq(outboundAllowed(st("CONFIRMED")), true);
  eq(outboundAllowed(st("CANCELLED")), true);
});

// ---- 비상정지 (ES-04 · ES-05, Task 9) ----
const ws = (run = "RUN") => ({ system_mode: "NORMAL", central: "RUNNING", run_mode: run, run_mode_applied: true });
const ACTIVE = { active: true, source: "ADMIN", stamp: { sec: 1765950000, nanosec: 0 } };
const OFF = { ...ACTIVE, active: false };
const at = sec => { const d = new Date(sec * 1000); return [d.getHours(), d.getMinutes(), d.getSeconds()].map(n => String(n).padStart(2, "0")).join(":"); };
const withEstop = (s, e) => applyMessage(s, { type: "work_state", data: { ...ws(s.runMode || "RUN"), estop: e } });

test("estop: 판은 정지 · 모름에 열리고 해제 상태에 닫힘", () => {
  eq(estopPanel(initialState()), null);                                   // 스냅샷 전
  const s = applyMessage(initialState(), snap({ work_state: { ...ws(), estop: ACTIVE } }));
  eq(estopPanel(s).head, `비상정지 중 · 누른 곳: 관리자 화면 · ${at(ACTIVE.stamp.sec)}`);
  ok(estopPanel(s).release.enabled);
  const u = withEstop(s, { active: null, source: "", stamp: null });
  eq(estopPanel(u).head, "장치 준비를 확인해 주세요"); ok(!estopPanel(u).release.enabled);
  eq(estopPanel(withEstop(s, OFF)), null);
  eq(estopPanel(withEstop(s, { ...ACTIVE, source: "TABLET" })).head, `비상정지 중 · 누른 곳: 태블릿 · ${at(ACTIVE.stamp.sec)}`);
  eq(estopPanel(withEstop(s, { ...ACTIVE, source: "BOOT" })).head, "장치 준비를 확인해 주세요");
});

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
  eq(estopPanel(s0).kind, "stop"); eq(estopPanel(s0).device, null); eq(estopPanel(s0).release.label, ESTOP_TEXT.releaseLabel);
  ok(!/BOOT|fleet/.test(JSON.stringify(estopPanel(boot))));                 // 내부 이름 없음
  eq(estopKind(null), null); eq(estopKind(OFF), null);
  eq(estopKind({ ...ACTIVE, source: "BOOT" }, { ...ACTIVE.stamp }), "stop");   // 관리자 화면에서 누른 같은 stamp
  eq(estopKind({ ...ACTIVE, source: "BOOT" }, { sec: 1, nanosec: 0 }), "device");
});

test("estop: 장치 준비 확인 — [작업 시작] 글 · 배지 · 확인 창", () => {
  const s0 = applyMessage(initialState(), snap({ work_state: { ...ws("PAUSE"), estop: ACTIVE } }));
  const boot = withEstop(s0, { ...ACTIVE, source: "BOOT" });
  const none = withEstop(s0, { active: null, source: "", stamp: null });
  eq(runModeNote(boot, { gotState: true, accountId: 1 }), "장치 준비를 확인한 뒤 시작할 수 있습니다.");
  eq(runModeNote(none, { gotState: true, accountId: 1 }), "장치 준비를 확인한 뒤 시작할 수 있습니다.");
  eq(runModeNote(s0, { gotState: true, accountId: 1 }), ESTOP_TEXT.runBlocked);           // 누른 정지는 그대로
  ok(runModeBadge(boot).text.includes("장치 준비 확인"));
  ok(!runModeBadge(boot).text.includes("비상정지"));
  ok(runModeBadge(none).text.includes("장치 준비 확인"));
  ok(runModeBadge(s0).text.includes("비상정지"));
  let asked = null;
  estopReleaseRequest(boot, (t) => { asked = t; return false; });
  eq(asked, ESTOP_TEXT.deviceConfirm);
  const r = applyRunModeReply(boot, 409, { code: "ESTOP", detail: { estop: "ACTIVE" } });
  eq(runModeNote(r, { gotState: true, accountId: 1 }), "장치 준비를 확인한 뒤 시작할 수 있습니다.");
  eq(r.runModeError, ESTOP_TEXT.deviceRunBlocked);
  const cleared = withEstop(r, OFF);                                        // 해제 값을 받으면 글이 지워짐
  eq(cleared.runModeError, "");
  // 서버 UNKNOWN: 장치 준비 패널이 있으면 그 글, 누른 정지 · 값 없음이면 "아직 확인하지 못해" 글(설계 5-3)
  const UNK = { code: "ESTOP", detail: { estop: "UNKNOWN" } };
  eq(applyRunModeReply(boot, 409, UNK).runModeError, ESTOP_TEXT.deviceRunBlocked);
  eq(applyRunModeReply(none, 409, UNK).runModeError, ESTOP_TEXT.deviceRunBlocked);
  eq(applyRunModeReply(s0, 409, UNK).runModeError, ESTOP_TEXT.runUnknown);
  eq(applyRunModeReply({ ...s0, estop: null }, 409, UNK).runModeError, ESTOP_TEXT.runUnknown);
  eq(applyRunModeReply(s0, 409, { code: "ESTOP", detail: { estop: "ACTIVE" } }).runModeError, ESTOP_TEXT.runBlocked);
  eq(applyRunModeReply(s0, 409, { code: "ESTOP" }).runModeError, ESTOP_TEXT.runBlocked);    // detail 없음
  eq(withEstop(applyRunModeReply(s0, 409, UNK), OFF).runModeError, "");    // 해제 값을 받으면 runUnknown도 지움
  ok(ESTOP_TEXT.deviceConfirm.includes("태블릿이나 다른 관리자 화면에서 비상정지를 누른 사람이 없는지 확인하세요."));
});

test("estop: 장치 준비 확인 — 관리자 [비상정지] · 새 정지 · 준비 완료 알림", () => {
  const s0 = applyMessage(initialState(), snap({ work_state: { ...ws("PAUSE"), estop: ACTIVE } }));
  const boot = withEstop(s0, { ...ACTIVE, source: "BOOT" });
  eq(boot.estopPressedStamp, null);
  // 관리자 화면에서 누름: 노드는 같은 stamp를 돌려주므로 새 값이 오지 않음
  let p = startEstopPress(boot);
  p = finishEstopPress(p, p.estopPressSeq, p.estopUrl, 200);
  eq(estopPanel(p).kind, "stop");
  eq(estopPanel(p).release.label, ESTOP_TEXT.releaseLabel);
  ok(runModeBadge(p).text.includes("비상정지"));
  eq(estopPanel(withEstop(p, { ...ACTIVE, source: "BOOT" })).kind, "stop");  // 같은 값을 다시 받아도 기억
  // 누름 실패는 기억하지 않음
  const f = startEstopPress(boot);
  eq(estopPanel(finishEstopPress(f, f.estopPressSeq, f.estopUrl, 0)).kind, "device");
  // 기억은 해제 · 다른 stamp에 지움
  eq(withEstop(p, OFF).estopPressedStamp, null);
  const other = { ...ACTIVE, source: "BOOT", stamp: { sec: ACTIVE.stamp.sec + 1, nanosec: 0 } };
  eq(withEstop(p, other).estopPressedStamp, null);
  eq(estopPanel(withEstop(p, other)).kind, "device");
  // 다른 stamp의 누른 정지 값을 받음
  const pressed = withEstop(boot, { ...ACTIVE, source: "TABLET", stamp: { sec: ACTIVE.stamp.sec + 1, nanosec: 0 } });
  eq(estopPanel(pressed).kind, "stop");
  // [장치 준비 완료] → 해제 값 → 명령 완료(순서 바꿔서도)
  const sent = applyCommandReply(startRelease(boot, "rid-1"), ESTOP_KEY, 202, {});
  const done = { type: "command_result", data: { request_id: "rid-1", command: "estop_release", target: "", result: "ACCEPTED", reason: "", detail: "" } };
  const a = applyMessage(withEstop(sent, OFF), done);
  const b = withEstop(applyMessage(sent, done), OFF);
  eq(estopNoticeText(a), ESTOP_TEXT.deviceReleased);
  eq(estopNoticeText(b), ESTOP_TEXT.deviceReleased);
  eq(releaseResultText(a), null);                                           // 지금 규칙 그대로(done → null)
  eq(estopNoticeText(boot), null);
  // 누른 정지 해제는 지금 글
  const sent2 = startRelease(s0, "rid-2");
  eq(estopNoticeText(withEstop(sent2, OFF)), ESTOP_TEXT.released);
  // (a) 다른 화면이 [장치 준비 완료]로 풂: 이 화면엔 해제 칸 없이 해제 값만 옴
  eq(boot.commands[ESTOP_KEY], undefined);
  eq(estopNoticeText(withEstop(boot, OFF)), ESTOP_TEXT.deviceReleased);
  // (b) 이 화면의 장치 준비 해제가 실패해 칸이 남은 뒤 태블릿 정지 → 다른 화면이 해제: 남은 칸과 무관하게 누른 정지 글
  const failed = applyCommandReply(startRelease(boot, "rid-3"), ESTOP_KEY, 503, {});
  const tablet = withEstop(failed, { ...ACTIVE, source: "TABLET", stamp: { sec: ACTIVE.stamp.sec + 2, nanosec: 0 } });
  ok(tablet.commands[ESTOP_KEY]);
  eq(estopNoticeText(withEstop(tablet, OFF)), ESTOP_TEXT.released);
  // [작업 시작] · 새 정지면 알림 없음
  eq(estopNoticeText(applyMessage(withEstop(boot, OFF), { type: "work_state", data: { ...ws("RUN"), estop: OFF } })), null);
});

test("estop: estop 칸 없는 work_state는 지난 값을 둠, 스냅샷의 주소 글", () => {
  const s = applyMessage(initialState(), snap({ work_state: { ...ws(), estop: ACTIVE }, estop_url: "http://h:8100/estop" }));
  const n = applyMessage(s, { type: "work_state", data: { system_mode: "NORMAL", central: "RUNNING", close: { close_id: 1, phase: "COUNTING" } } });
  eq(n.estop, ACTIVE); ok(estopPanel(n) !== null);
  eq(n.estopUrl, "http://h:8100/estop");
  eq(applyMessage(n, snap({ work_state: { ...ws(), estop: ACTIVE } })).estopUrl, "http://h:8100/estop");   // 다음 스냅샷에 칸이 없으면 지난 값
  ok(sameStamp({ sec: 1, nanosec: 2 }, { sec: 1, nanosec: 2 })); ok(!sameStamp({ sec: 1, nanosec: 2 }, { sec: 1, nanosec: 3 })); ok(!sameStamp(null, null));
});

test("estop: 해제 알림은 해제를 본 때만, 작업 시작 · 새 정지에 지움", () => {
  let s = applyMessage(initialState(), snap({ work_state: { ...ws("PAUSE"), estop: ACTIVE } }));
  s = withEstop(s, OFF); ok(s.estopNotice);
  ok(!withEstop(s, { ...ACTIVE, stamp: { sec: ACTIVE.stamp.sec + 9, nanosec: 0 } }).estopNotice);   // PAUSE 중 새 정지
  ok(!applyMessage(s, { type: "work_state", data: { ...ws("RUN"), estop: OFF } }).estopNotice);
  ok(!applyMessage(initialState(), snap({ work_state: { ...ws(), estop: OFF } })).estopNotice);
});

test("estop: 작업 시작 버튼, 409 글은 최종 글 그대로", () => {
  const s = applyMessage(initialState(), snap({ work_state: { ...ws("PAUSE"), estop: ACTIVE } }));
  eq(runModeButton(s).disabled, true);
  eq(runModeNote(s, { gotState: true, accountId: 1 }), "비상정지 중이라 작업을 시작할 수 없습니다. 먼저 비상정지를 해제하세요.");
  eq(runModeNote(withEstop(s, { active: null, source: "", stamp: null }), { gotState: true, accountId: 1 }),
     "장치 준비를 확인한 뒤 시작할 수 있습니다.");
  eq(runModeNote({ ...s, estop: null }, { gotState: true, accountId: 1 }),                    // 값을 받기 전은 지금 글
     "비상정지 상태를 아직 확인하지 못해 작업을 시작할 수 없습니다.");
  const off = withEstop(s, OFF);                                           // 화면은 해제로 봤는데 서버는 아직 정지
  const r = applyRunModeReply(off, 409, { code: "ESTOP", detail: { estop: "ACTIVE" } });
  eq(runModeNote(r, { gotState: true, accountId: 1 }), "비상정지 중이라 작업을 시작할 수 없습니다. 먼저 비상정지를 해제하세요.");
  eq(runModeNote(applyRunModeReply(off, 409, { code: "ESTOP", detail: { estop: "UNKNOWN" } }), { gotState: true, accountId: 1 }),
     "비상정지 상태를 아직 확인하지 못해 작업을 시작할 수 없습니다.");   // 서버 UNKNOWN · 장치 패널 없음: 해제할 판이 없음(설계 5-3)
  ok(runModeNote(applyRunModeReply(off, 503, {}), { gotState: true, accountId: 1 }).endsWith(" 다시 누르세요."));   // 기존 동작
  const run = applyMessage(initialState(), snap({ work_state: { ...ws("RUN"), estop: ACTIVE } }));
  ok(!runModeButton(run).disabled);                                       // [서비스 정지]는 그대로
});

test("estop: 해제를 받으면 작업 시작의 비상정지 오류 글을 지움, 다른 오류는 남김", () => {
  const note = s => runModeNote(s, { gotState: true, accountId: 1 });
  const p = applyMessage(initialState(), snap({ work_state: { ...ws("PAUSE"), estop: ACTIVE } }));
  for (const est of ["ACTIVE", "UNKNOWN"]) {
    const r = applyRunModeReply(p, 409, { code: "ESTOP", detail: { estop: est } });   // 다른 화면에서 누름 등
    const off = withEstop(r, OFF);
    eq(off.runModeError, ""); eq(note(off), "");
    eq(applyMessage(r, snap({ work_state: { ...ws("PAUSE"), estop: OFF } })).runModeError, "");   // 스냅샷으로 받아도
  }
  const busy = withEstop(applyRunModeReply(p, 503, {}), OFF);               // 비상정지와 무관한 오류는 그대로
  eq(busy.runModeError, "서버가 바쁩니다.");
  const stale = applyRunModeReply(withEstop(p, OFF), 409, { code: "ESTOP", detail: { estop: "ACTIVE" } });
  eq(withEstop(stale, OFF).runModeError, stale.runModeError);               // 같은 해제 값을 다시 받으면 남김(바뀐 때만 지움)
});

test("estop: 배지 조각 조합(마감 보완 PR 1 병합본)", () => {
  const closingOf = (s, phase) => ({ ...s, close: { close_id: 1, phase } });
  const p = withEstop(wsOf("PAUSE", true), ACTIVE);
  eq(runModeBadge(closingOf(p, "COUNTING")), { text: "서비스 정지 · 마감 · 비상정지", tone: "bad" });
  eq(runModeBadge(closingOf(withEstop(p, OFF), "COUNTING")), { text: "서비스 정지 · 마감", tone: "warn" });
  eq(runModeBadge(withEstop(wsOf("RUN", true), ACTIVE)), { text: "비상정지", tone: "bad" });
  eq(runModeBadge(withEstop(wsOf("RUN", true), OFF)), null);
  const both = closingOf(p, "COUNTING");                                   // 마감 중 반출 제한과 판이 함께
  ok(estopPanel(both) !== null); eq(outboundAllowed(both), false);
});

test("estop: 해제 결과 글 — 거절 사유", () => {
  const base = applyMessage(initialState(), snap({ work_state: { ...ws("PAUSE"), estop: ACTIVE } }));
  const sent = startRelease(base, "r-1");
  eq(releaseResultText(applyCommandReply(sent, ESTOP_KEY, 409, { code: "ESTOP" })), "비상정지 상태를 아직 확인하지 못해 해제할 수 없습니다.");
  eq(releaseResultText(applyCommandReply(sent, ESTOP_KEY, 409, { code: "NOT_ESTOP" })), "비상정지는 이미 해제되어 있습니다.");
  const waiting = applyCommandReply(sent, ESTOP_KEY, 202, {});
  const rej = applyMessage(waiting, { type: "command_result", data: { request_id: "r-1", command: "estop_release", target: "", result: "REJECTED", reason: "INVALID_REQUEST", detail: "" } });
  eq(releaseResultText(rej), "비상정지 해제를 확인하지 못했습니다. 지금 상태를 확인하고 다시 누르세요.");
  const sameCopy = withEstop(rej, { ...ACTIVE, stamp: { ...ACTIVE.stamp } });          // 같은 값의 별도 객체 = 같은 정지
  eq(releaseResultText(sameCopy), "비상정지 해제를 확인하지 못했습니다. 지금 상태를 확인하고 다시 누르세요.");
  const newer = withEstop(rej, { ...ACTIVE, stamp: { sec: ACTIVE.stamp.sec + 5, nanosec: 0 } });
  eq(releaseResultText(newer), "새 비상정지가 있었습니다. 지금 상태를 확인하고 다시 해제하세요.");
  for (const x of [releaseResultText(newer), releaseResultText(rej)]) ok(!/실패|거절/.test(x));
  eq(releaseResultText(initialState()), null);
  eq(releaseResultText(waiting), "보내는 중…");
});

test("estop: 해제 결과 글 — 도착 순서", () => {
  const waiting = applyCommandReply(startRelease(applyMessage(initialState(), snap({ work_state: { ...ws("PAUSE"), estop: ACTIVE } })), "r-2"), ESTOP_KEY, 202, {});
  const rejected = { type: "command_result", data: { request_id: "r-2", command: "estop_release", target: "", result: "REJECTED", reason: "INVALID_REQUEST", detail: "" } };
  const offFirst = applyMessage(withEstop(waiting, OFF), rejected);          // 해제 값 먼저, 거절 나중
  const rejFirst = withEstop(applyMessage(waiting, rejected), OFF);          // 거절 먼저, 해제 값 나중
  for (const s of [offFirst, rejFirst]) {
    eq(estopPanel(s), null);                                              // 판은 닫혀도
    eq(releaseResultText(s), "비상정지는 이미 해제되어 있습니다.");          // 판 밖 글은 남음
  }
});

test("estop: 해제 요청 · 누름 결과 글", () => {
  const s = applyMessage(initialState(), snap({ work_state: { ...ws("PAUSE"), estop: ACTIVE } }));
  eq(estopReleaseRequest(s, () => false), null);
  let asked = ""; eq(estopReleaseRequest(s, m => { asked = m; return true; }) !== null, true);
  eq(asked, "비상정지를 해제합니다. 해제해도 서비스는 정지 상태로 남고, 위쪽 [작업 시작]을 눌러야 배정이 다시 시작됩니다.");
  eq(estopPressText("", 0).text, "비상정지 장치 주소가 설정되지 않았습니다.");
  eq(estopPressText("http://h:8100/estop", 0).tone, "bad");
  ok(estopPressText("http://h:8100/estop", 0).text.startsWith("비상정지 신호를 보내지 못했습니다."));
  eq(estopPressText("http://h:8100/estop", 200).tone, "ok");
});

test("estop: 담은 수 0 비상정지 보류의 확인 창 줄", () => {
  const line = "되돌리기 전에 바구니가 비었는지 현장에서 확인하세요.";
  for (const kind of ["force_ship", "requeue_trip"]) {
    ok(confirmOf(kind, { holdReason: "ESTOP", placed: 0 }).lines.includes(line));
    ok(!confirmOf(kind, { holdReason: "ESTOP", placed: 1 }).lines.includes(line));
    ok(!confirmOf(kind, { holdReason: "ROBOT_FAULT", placed: 0 }).lines.includes(line));
  }
});

test("estop: 정리 명령 답 대기 동안 보류 카드 유지 · 버튼 꺼짐", () => {
  const trip = { trip_id: "T-1", status: "HELD", hold_reason: "ESTOP", held_from: "TRANSPORTING", revived: false, items: [{ qty_placed: 0 }] };
  let s = applyMessage(initialState(), snap({ work_state: { ...ws("PAUSE"), estop: ACTIVE }, trips: [trip] }));
  s = applyCommandReply(startCommand(s, "T-1", "requeue_trip", "q-1"), "T-1", 202, {});
  const v = commandView(s, "T-1", "trip", "HELD");
  eq(v.enabled, false); ok(v.text);                                       // 기다리는 글
  eq(estopPanel(s).trips.map(c => c.tripId), ["T-1"]);
  eq(columns(s).action.concat(columns(s).progress)[0].holdReason, "ESTOP");
});

test("estop: 출고 팔 고장 안내 줄 · 판의 로봇 줄 · 장애 처리 완료 끔", () => {
  const robots = [{ robot_id: "arm_ship", kind: "ARM", fsm_state: "ERROR", fault: "NONE", lock: true },
                  { robot_id: "arm_left", kind: "ARM", fsm_state: "ERROR", fault: "ERROR", lock: true },   // 정지 신호보다 먼저 ERROR 보고
                  { robot_id: "pode1", kind: "POD", fsm_state: "ESTOP", fault: "NONE", lock: false },
                  { robot_id: "pode2", kind: "POD", fsm_state: "MOVING", fault: "NONE", lock: true },
                  { robot_id: "pode3", kind: "POD", fsm_state: "ESTOP", fault: "COMM_LOST", lock: true }];
  const s = applyMessage(applyMessage(initialState(), snap({ work_state: { ...ws(), estop: ACTIVE } })), { type: "robots", data: { robots } });
  eq(robotCards(s).find(r => r.robotId === "arm_ship").note, "바구니를 정리한 뒤 출고 팔 락을 풀었다가 다시 잠그면 대기로 돌아옵니다. 고래밥을 싣는 출고 팔이면 HOME인지 확인하고 [RL 바구니 준비]를 누릅니다.");
  for (const st of ["IDLE", "ESTOP"]) eq(robotCards({ ...s, robots: [{ ...robots[0], fsm_state: st }] })[0].note, undefined);
  const p = estopPanel(s), row = id => p.robots.find(r => r.robotId === id);
  eq([row("pode1").text, row("pode1").lock], ["비상정지", "락 풀림"]);
  eq(row("pode2").text, "비상정지 보고 없음 · 현장에서 확인");
  eq(row("pode3").text, "연결 끊김 · 멈췄는지 현장에서 확인");
  eq(row("pode3").lock, undefined);                                        // 끊긴 로봇은 락 글 없음(잠김으로 채워 옴)
  eq(row("pode2").lock, "락 잠김");                                         // 보고가 있는 로봇은 그대로
  eq(p.robotsNote, "로봇 상태는 관제가 마지막으로 보낸 값입니다. 멈췄는지 현장에서도 확인하세요.");
  // 락 두 문장 뒤에 고래밥 구절이 따로 온다(고래밥 운영자가 "한 번 더"를 락 조작으로 읽지 않게, 교차 검토 경미 3)
  ok(row("arm_ship").note.includes("해제 뒤 한 번 더 합니다. 고래밥을 싣는 출고 팔은 락 대신"));
  ok(row("arm_ship").note.endsWith("[RL 바구니 준비]를 누릅니다."));
  ok(row("arm_left").note.startsWith("비상정지 중에는 팔 락을 풀 수 없습니다."));
  const fr = commandView(s, "arm_left", "robot", "ERROR").buttons[0];
  eq([fr.command, fr.disabled], ["fault_resolved", true]);
  eq(commandView(withEstop(s, OFF), "arm_left", "robot", "ERROR").buttons[0].disabled, undefined);   // 해제 뒤 켜짐(H-15)
});

test("estop: 정지 값이 모를 때 팔 짝의 락 안내 없음, 꺼진 버튼의 까닭", () => {
  const robots = [{ robot_id: "arm_left", kind: "ARM", fsm_state: "ERROR", fault: "ERROR", lock: true },
                  { robot_id: "arm_right", kind: "ARM", fsm_state: "ESTOP", fault: "NONE", lock: true }];
  const s = applyMessage(applyMessage(initialState(), snap({ work_state: { ...ws(), estop: ACTIVE } })), { type: "robots", data: { robots } });
  for (const r of estopPanel(s).robots) ok(r.note.startsWith("비상정지 중에는 팔 락을 풀 수 없습니다."));
  const u = withEstop(s, { active: null, source: "", stamp: null });
  for (const r of estopPanel(u).robots) eq(r.note, undefined);
  eq(commandView(s, "arm_left", "robot", "ERROR").buttonNotes, ["비상정지 중에는 누를 수 없습니다. 해제한 뒤 누르세요."]);
  eq(commandView(withEstop(s, OFF), "arm_left", "robot", "ERROR").buttonNotes, []);
});

test("estop: 정지 값이 바뀌면 누름 글을 지우고, 앞 누름의 늦은 답은 버림", () => {
  const s = applyMessage(initialState(), snap({ work_state: { ...ws("PAUSE"), estop: OFF }, estop_url: "http://h:8100/estop" }));
  ok(estopValueChanged(null, OFF)); ok(!estopValueChanged(OFF, { ...OFF, stamp: { ...OFF.stamp } }));
  ok(estopValueChanged(OFF, ACTIVE)); ok(estopValueChanged(ACTIVE, { ...ACTIVE, stamp: { sec: 9, nanosec: 0 } }));
  // 주소 없음 글(스냅샷 전 누름)은 첫 스냅샷에 지움
  let n = finishEstopPress(startEstopPress(initialState()), 1, "", 0);
  eq(estopPressView(n).text, "비상정지 장치 주소가 설정되지 않았습니다.");
  eq(estopPressView(applyMessage(n, snap({ work_state: { ...ws(), estop: OFF } }))), null);
  // 보냄 글 → 정지 → 해제 → 다음 정지: 정지 값이 바뀔 때마다 지움
  let p = startEstopPress(s);
  eq(estopPressView(p), null);                                              // 답 전에는 글 없음
  p = finishEstopPress(p, p.estopPressSeq, s.estopUrl, 200);
  eq(estopPressView(p).text, "비상정지 요청을 보냈습니다. 로봇 상태 칸에서 멈췄는지 확인하세요.");
  eq(estopPressView(applyMessage(p, { type: "work_state", data: { system_mode: "NORMAL", central: "RUNNING" } })).tone, "ok");   // 칸 없음 = 같은 값
  eq(estopPressView(applyMessage(p, snap({ work_state: { ...ws("PAUSE"), estop: OFF } }))).tone, "ok");                          // 다시 연결: 같은 값
  const stopped = withEstop(p, ACTIVE);
  eq(estopPressView(stopped), null);
  const failed = finishEstopPress(startEstopPress(stopped), stopped.estopPressSeq + 1, s.estopUrl, 0);
  eq(estopPressView(failed).tone, "bad");
  eq(estopPressView(withEstop(failed, OFF)), null);
  // 답 전에 정지 값이 바뀌면 그 답도 버림
  const pend = startEstopPress(s);
  eq(estopPressView(finishEstopPress(withEstop(pend, ACTIVE), pend.estopPressSeq, s.estopUrl, 200)), null);
  // 연타: 뒤 누름이 먼저 성공, 늦게 온 앞 누름의 실패(시간 초과)는 덮지 않음
  const one = startEstopPress(s), two = startEstopPress(one);
  let r = finishEstopPress(two, two.estopPressSeq, s.estopUrl, 200);
  r = finishEstopPress(r, one.estopPressSeq, s.estopUrl, 0);
  eq(estopPressView(r).tone, "ok");
  eq(withEstop(r, ACTIVE).estopPressSeq, 2);                                // 지워도 차례 번호는 남음
  eq(applyMessage(r, snap({ work_state: { ...ws(), estop: OFF } })).estopPressSeq, 2);
});

test("estop: 낡은 해제 결과 칸 지움(해제 뒤 작업 시작 · 해제 뒤 새 정지 · 모름 뒤 정지)", () => {
  const base = applyMessage(initialState(), snap({ work_state: { ...ws("PAUSE"), estop: ACTIVE } }));
  const waiting = applyCommandReply(startRelease(base, "r-3"), ESTOP_KEY, 202, {});
  const rej = applyMessage(waiting, { type: "command_result", data: { request_id: "r-3", command: "estop_release", target: "", result: "REJECTED", reason: "INVALID_REQUEST", detail: "" } });
  const off = withEstop(rej, OFF);                                          // 다른 길로 해제
  eq(releaseResultText(off), "비상정지는 이미 해제되어 있습니다.");          // 해제 값 뒤에는 남음(도착 순서 시험과 같음)
  const run = applyMessage(off, { type: "work_state", data: { ...ws("RUN"), estop: OFF } });
  eq(releaseResultText(run), null); eq(run.commands[ESTOP_KEY], undefined);
  const next = withEstop(off, { ...ACTIVE, stamp: { sec: ACTIVE.stamp.sec + 60, nanosec: 0 } });   // 작업 시작 전 다음 정지
  eq(releaseResultText(next), null);
  // 모름일 때 누른 해제(409)는 정지가 확인되면 지움
  const unknown = withEstop(base, { active: null, source: "", stamp: null });
  const e409 = applyCommandReply(startRelease(unknown, "r-4"), ESTOP_KEY, 409, { code: "ESTOP" });
  eq(releaseResultText(e409), "비상정지 상태를 아직 확인하지 못해 해제할 수 없습니다.");
  eq(releaseResultText(withEstop(e409, ACTIVE)), null);
  // 보내는 중인 칸은 정지 값이 바뀌어도 둠(답이 오면 그 글)
  eq(withEstop(waiting, OFF).commands[ESTOP_KEY].phase, "waiting");
  eq(applyMessage(withEstop(waiting, OFF), { type: "work_state", data: { ...ws("RUN"), estop: OFF } }).commands[ESTOP_KEY].phase, "waiting");
  // 정지 중 RUN(서비스 정지 전 1초 안)에는 지우지 않음
  const runActive = applyMessage(initialState(), snap({ work_state: { ...ws("RUN"), estop: ACTIVE } }));
  const rejRun = applyCommandReply(startRelease(runActive, "r-5"), ESTOP_KEY, 409, { code: "NOT_ESTOP" });
  ok(withEstop(rejRun, ACTIVE).commands[ESTOP_KEY]);
});

test("estop: 데모 장면에 고장 난 출고 팔 · 장애 처리 완료가 꺼진 팔", () => {
  const s = applyMessage(initialState(), { type: "snapshot", data: SCENES.estop_off_first.init("admin").data });
  eq(robotCards(s).find(r => r.robotId === "arm_ship").note, "바구니를 정리한 뒤 출고 팔 락을 풀었다가 다시 잠그면 대기로 돌아옵니다. 고래밥을 싣는 출고 팔이면 HOME인지 확인하고 [RL 바구니 준비]를 누릅니다.");
  const v = commandView(s, "arm_right", "robot", "ERROR");
  eq(v.buttons[0].disabled, true);
  eq(v.buttonNotes, ["비상정지 중에는 누를 수 없습니다. 해제한 뒤 누르세요."]);
});

test("estop: 비상정지 보류 정리 버튼(보류 표)", () => {
  const t = (held_from, placed) => ({ trip_id: "T-1", order_id: "O-1", status: "HELD", hold_reason: "ESTOP", held_from, revived: false, items: [{ qty_placed: placed }] });
  eq(holdButtons(t("FILLING", 0)), ["requeue_trip"]);
  eq(holdButtons(t("FILLING", 1)), ["force_ship", "force_partial"]);
  eq(holdButtons(t("TRANSPORTING", 2)), ["force_ship"]);
});

test("test_abort_trip_on_estop_hold_is_explained", () => {
  const trips = { "T-1": { trip_id: "T-1", status: "HELD", hold_reason: "ESTOP" } };
  let s = { ...initialState(), trips };
  s = applyCommandReply(startCommand(s, abortKey("T-1"), "abort_trip", "a-1"), abortKey("T-1"), 202, {});
  s = applyMessage(s, { type: "command_result", data: { request_id: "a-1", command: "abort_trip", target: "T-1", result: "REJECTED", reason: "ORDER_STATE", detail: "T-1: 로봇에서 떨어진 보류" } });
  eq(abortResultText(s, "T-1"), "비상정지로 보류된 건은 중단할 수 없습니다. 주문 진행 칸의 정리 버튼으로 끝내세요.");
  ok(!/ORDER_STATE|FORCE_|HELD|ESTOP/.test(abortResultText(s, "T-1")));
  const other = { ...s, trips: { "T-1": { ...trips["T-1"], hold_reason: "ROBOT_FAULT" } } };
  eq(abortResultText(other, "T-1"), "지금은 중단할 수 없는 상태입니다. 실행 안내의 손 정리를 따르세요");
});

test("ledger: ledgerCells", () => {
  const now = new Date(2026, 11, 16, 20, 0, 0);
  const at = new Date(2026, 11, 16, 19, 24, 12).toISOString();
  const row = (o) => ({ created_at: at, entry_type: "INBOUND", change_qty: 3, qty_after: 11, reason: null, note: null, actor: null, trip_id: null, close_id: null, ...o });
  const c = ledgerCells(row({}), false, now);
  eq(c.length, 8);
  eq(c[0], alertTimeText(at, now));
  eq(["INBOUND", "OUTBOUND", "SHIP", "CLOSE_ADJUST", "SPOT_ADJUST"].map(t => ledgerCells(row({ entry_type: t }), false, now)[1]),
    ["입고", "반출", "주문 출고", "마감 조정", "수시 조정"]);
  eq([3, -1, 0].map(d => ledgerCells(row({ change_qty: d }), false, now)[2]), ["+3", "−1", "0"]);
  eq(c[3], "11"); eq(ledgerCells(row({}), true, now)[3], "가림");
  const reason = (o) => ledgerCells(row(o), false, now)[4];
  eq(reason({ reason: "OTHER", note: "상자 아래" }), "기타: 상자 아래");
  eq(reason({ reason: "LOST" }), "분실");
  eq(reason({ note: "모자람 1" }), "모자람 1");
  eq(reason({}), "—"); eq(reason({ reason: "XYZ" }), "XYZ");
  eq(ledgerCells(row({ entry_type: "SHIP", trip_id: "O-1-1" }), false, now).slice(5, 7), ["자동", "O-1-1"]);
  eq(ledgerCells(row({ actor: "관리자" }), false, now).slice(5, 7), ["관리자", "—"]);
  eq(ledgerCells(row({}), false, now)[5], "—");
  eq([5, null].map(n => ledgerCells(row({ close_id: n }), false, now)[7]), ["마감 5", "—"]);
});

test("ledger: ledgerHidden", () => {
  eq(ledgerHidden({ close: null }, true), false);
  eq(ledgerHidden({ close: { phase: "COUNTING" } }, true), true);
  eq(ledgerHidden({ close: { phase: "WAITING" } }, true), false);
  eq(ledgerHidden({ close: null }, false), true);
});

test("ledger: ledgerReply 늦은 답 버림", () => {
  const lg = { productId: "P1", seq: 2, items: [], nextBefore: null, error: "", loading: true };
  const body = { items: [{ a: 1 }, { a: 2 }, { a: 3 }], next_before: "X" };
  eq(ledgerReply(lg, 1, 200, body), lg);
  const r = ledgerReply(lg, 2, 200, body);
  eq(r.items.length, 3); eq(r.nextBefore, "X"); eq(r.loading, false);
  const e = ledgerReply(lg, 2, 503, null);
  eq(e.error, LEDGER_TEXT.failed);
});

test("ledger: ledgerVisible", () => {
  eq(["ADMIN", "DEV", null, "CUSTOMER"].map(role => ledgerVisible({ role })), [true, true, false, false]);
});

test("ledger: ledgerReply loading", () => {
  const lg = { productId: "P1", seq: 1, items: [{ a: 1 }], nextBefore: "X", error: "", loading: true };
  const f = ledgerReply(lg, 1, 503, null);
  eq(f.loading, false); eq(f.items.length, 1); eq(f.error, LEDGER_TEXT.failed);
  const ok2 = ledgerReply({ ...f, loading: true }, 1, 200, { items: [{ a: 2 }], next_before: null });
  eq(ok2.error, ""); eq(ok2.items.length, 2); eq(ok2.nextBefore, null);
});

test("ledger: ledgerNote 우선순위", () => {
  const L = (o) => ({ productId: "1", items: [], loading: false, error: "", ...o });
  const run = { close: null }, cnt = { close: { phase: "COUNTING" } };
  eq(ledgerNote(run, true, L({ error: "오류" }), true), "오류");
  eq(ledgerNote(cnt, false, L({ error: "오류" }), true), "오류");
  eq(ledgerNote(cnt, false, L({ items: [{}] }), true), "다시 연결되면 기록을 다시 읽습니다.");
  eq(ledgerNote(cnt, true, L({ items: [{}] }), true), "실사 중에는 남은 수량을 가립니다.");
  eq(ledgerNote(run, true, L({ items: [{}] }), true), "");
  eq(ledgerNote(run, true, L(), true), "기록이 없습니다.");
  eq(ledgerNote(run, true, L({ loading: true }), true), "");
  eq(ledgerNote(run, true, L({ productId: null }), true), "");
  // 읽는 도중 끊겨 줄이 비고 loading=false여도 "기록이 없습니다."가 아님
  eq(ledgerNote(run, false, L(), true), "다시 연결되면 기록을 다시 읽습니다.");
});

test("ledger: 처음 열어 첫 상태를 받기 전에는 재연결 안내를 내지 않음", () => {
  const L = (o) => ({ productId: "1", items: [], loading: false, error: "", ...o });
  eq(ledgerNote({ close: null }, false, L(), false), "");
  eq(ledgerNote({ close: null }, false, L({ loading: true }), false), "");
  eq(ledgerNote({ close: null }, false, L({ error: "오류" }), false), "오류");   // 읽기 실패는 그대로 보임
});

// ---- C-2 응답 늦음 안내: 보낸 뒤 5초가 지나도 결과가 없으면 글을 바꿈 (설계 4-4) ----
// 가짜 시계: setTimeout을 모아 두고 advance(ms)로 시간 순서대로 돌림(demo.test.js와 같은 모양)
function slowClock() {
  let t = 0, id = 0, q = [];
  return {
    setTimeout(fn, ms) { q.push({ id: ++id, at: t + (ms || 0), fn }); return id; },
    advance(ms) {
      const end = t + ms;
      for (;;) {
        q.sort((a, b) => a.at - b.at || a.id - b.id);
        if (!q.length || q[0].at > end) break;
        const x = q.shift(); t = x.at; x.fn();
      }
      t = end;
    },
  };
}
const slowBase = () => applyMessage(initialState(), snap({ trips: [trip("T-1", "O-1", "HELD")],
  work_state: { ...ws(), estop: ACTIVE } }));
const rmsg = (request_id, result) => ({ type: "command_result", data: { request_id, command: "x", target: "x", result, reason: "", detail: "" } });

test("slow: 보내는 중 · 기다리는 중에만 늦음 글", () => {
  const base = slowBase();
  let s = startCommand(base, "pode1", "manual_ship", "R-1", null, null, 1000);
  s = markCommandSlow(s, "pode1", "R-1", 1000);
  eq(commandView(s, "pode1", "robot", "IDLE").text, COMMAND_TEXT.slow);
  s = applyCommandReply(s, "pode1", 202, {});           // waiting이어도 늦음 글 유지
  eq(commandView(s, "pode1", "robot", "IDLE").text, COMMAND_TEXT.slow);
  s = applyMessage(s, rmsg("R-1", "ACCEPTED"));          // 결과가 오면 결과 글
  ok(commandView(s, "pode1", "robot", "IDLE").text !== COMMAND_TEXT.slow);
});
test("slow: 결과가 온 뒤의 타이머는 아무것도 바꾸지 않음", () => {
  let s = startCommand(slowBase(), "T-1", "force_partial", "R-1", null, null, 1000);
  s = applyCommandReply(s, "T-1", 202, {});
  s = applyMessage(s, rmsg("R-1", "ACCEPTED"));
  eq(s.commands["T-1"].phase, "done");
  ok(markCommandSlow(s, "T-1", "R-1", 1000) === s);
  s = startCommand(slowBase(), "T-1", "force_partial", "R-1", null, null, 1000);
  s = applyCommandReply(s, "T-1", 0, {});               // 망 오류(error)도 결과로 봄
  ok(markCommandSlow(s, "T-1", "R-1", 1000) === s);
  ok(markCommandSlow(s, "T-9", "R-1", 1000) === s);     // 칸이 없음
});
test("slow: 다른 요청 번호의 타이머는 무시", () => {
  const s = startCommand(slowBase(), "T-1", "force_partial", "R-2", null, null, 1000);
  ok(markCommandSlow(s, "T-1", "R-1", 1000) === s);
  eq(commandView(s, "T-1", "trip", "HELD").text, COMMAND_TEXT.sending);
});
test("slow: 같은 요청 번호로 다시 시작하면 옛 타이머 무시", () => {
  let s = startCommand(slowBase(), "T-1", "force_partial", "R-1", null, null, 1000);
  s = applyCommandReply(s, "T-1", 0, {});               // 망 오류 → 같은 창 · 같은 번호로 다시
  s = startCommand(s, "T-1", "force_partial", "R-1", null, null, 2000);
  eq(s.commands["T-1"].startedAt, 2000);
  eq(s.commands["T-1"].slow, false);
  ok(markCommandSlow(s, "T-1", "R-1", 1000) === s);
  eq(markCommandSlow(s, "T-1", "R-1", 2000).commands["T-1"].slow, true);
});
test("slow: 30초 확인 타이머 상수는 그대로", () => eq(COMMAND_WAIT_MS, 30000));
test("slow: 늦음 기준은 5초", () => eq(COMMAND_SLOW_MS, 5000));

// 네 전송 경로(app.js sendCommand · sendAbort · sendTest · onEstopReleaseClick)의 키 · 시작 · 화면 글
const SLOW_PATHS = [
  { name: "일반 명령", key: "pode1", dialog: true,
    start: (s, now) => startCommand(s, "pode1", "manual_ship", "R-1", null, null, now),
    text: (s) => commandView(s, "pode1", "robot", "IDLE").text },
  { name: "중단", key: abortKey("T-1"), dialog: true,
    start: (s, now) => startCommand(s, abortKey("T-1"), "abort_trip", "R-1", null, null, now),
    text: (s) => abortResultText(s, "T-1") },
  { name: "시험 명령", key: testKey("pode1"), dialog: true,
    start: (s, now) => startCommand(s, testKey("pode1"), "force_input", "R-1", null, null, now),
    text: (s) => testResultText(s, "pode1") },
  { name: "비상정지 해제", key: ESTOP_KEY, dialog: false,
    start: (s, now) => startRelease(s, "R-1", now),
    text: (s) => releaseResultText(s) },
];
// 시작(now=0) → sendWithSlowMark. post는 부른 수를 세고, 시험이 직접 끝내는 약속을 돌려줌(늦은 202 · 늦은 postTest)
function slowRun(p) {
  const clock = slowClock();
  const r = { s: p.start(slowBase(), 0), posts: 0, finish: null, clock };
  r.pending = sendWithSlowMark({ get: () => r.s, key: p.key, requestId: "R-1", clock,
    post: () => { r.posts++; return new Promise(res => { r.finish = res; }); },
    onSlow: (n) => { r.s = n; } });
  return r;
}
for (const p of SLOW_PATHS) test(`slow: ${p.name} 5초 전에 한 번 보내고 5초에 늦음 글`, async () => {
  const r = slowRun(p);
  eq(r.posts, 1);                                       // 시계 0에서 바로 한 번
  r.clock.advance(4999);
  eq(dialogSlowText(r.s, p.key, "R-1"), null);
  eq(p.text(r.s), COMMAND_TEXT.sending);
  r.clock.advance(1);
  eq(p.text(r.s), COMMAND_TEXT.slow);
  eq(dialogSlowText(r.s, p.key, "R-1"), COMMAND_TEXT.slow);
  eq(r.posts, 1);
  r.finish({ status: 202, body: {} });
  eq((await r.pending).status, 202);                    // post의 답을 그대로 돌려줌
  eq(r.posts, 1);
});
for (const p of SLOW_PATHS.filter(p => p.dialog)) test(`slow: ${p.name} 창 글은 결과가 오면 숨김`, async () => {
  const r = slowRun(p);
  r.clock.advance(5000);
  eq(dialogSlowText(r.s, p.key, "R-1"), COMMAND_TEXT.slow);
  r.finish({ status: 202, body: {} });
  const res = await r.pending;
  r.s = applyCommandReply(r.s, p.key, res.status, res.body);
  eq(dialogSlowText(r.s, p.key, "R-1"), COMMAND_TEXT.slow);   // 202 뒤에도 결과 전이면 그대로
  r.s = applyMessage(r.s, rmsg("R-1", "ACCEPTED"));
  eq(dialogSlowText(r.s, p.key, "R-1"), null);
});
test("slow: 결과(WS)가 202보다 먼저 와도 창 글 숨김", () => {
  let s = startCommand(slowBase(), "pode1", "manual_ship", "R-1", null, null, 0);
  s = markCommandSlow(s, "pode1", "R-1", 0);
  s = applyMessage(s, rmsg("R-1", "ACCEPTED"));
  eq(s.commands["pode1"].slow, true);                   // 칸 병합으로 남음 → 단계로 가림
  eq(dialogSlowText(s, "pode1", "R-1"), null);
  s = applyCommandReply(s, "pode1", 202, {});
  eq(dialogSlowText(s, "pode1", "R-1"), null);
});
test("slow: 창의 요청 번호가 칸과 다르면 창 글 없음", () => {
  let s = startCommand(slowBase(), "pode1", "manual_ship", "R-1", null, null, 0);
  s = markCommandSlow(s, "pode1", "R-1", 0);
  eq(dialogSlowText(s, "pode1", "R-1"), COMMAND_TEXT.slow);
  eq(dialogSlowText(s, "pode1", "R-2"), null);
  eq(dialogSlowText(s, "pode9", "R-1"), null);          // 칸이 없음
});

test("관리자 주소와 시험 접근", () => {
  eq(resolveAdminPage("", "pending"), { page: "status", replaceHash: null });
  eq(resolveAdminPage("#orders", "denied"), { page: "orders", replaceHash: null });
  eq(resolveAdminPage("#robots", "denied"), { page: "robots", replaceHash: null });
  eq(resolveAdminPage("#stock", "denied"), { page: "stock", replaceHash: null });
  eq(resolveAdminPage("#test", "pending"), { page: "status", replaceHash: null });
  eq(resolveAdminPage("#test", "allowed"), { page: "test", replaceHash: null });
  eq(resolveAdminPage("#test", "denied"), { page: "status", replaceHash: "#status" });
  eq(resolveAdminPage("#history", "allowed"), { page: "status", replaceHash: "#status" });
  eq(resolveAdminPage("#unknown", "allowed"), { page: "status", replaceHash: "#status" });
});
test("열린 알림 수와 장애", () => {
  eq(adminAlertBadge([]), { count: 0, hasError: false });
  eq(adminAlertBadge([{ level: "WARN" }, { level: "ERROR" }]), { count: 2, hasError: true });
});
test("원장 읽기 무효화", () => {
  const read = { productId: "7", seq: 4, items: [{ ledger_id: 17 }], nextBefore: 17,
    loading: true, error: "" };
  const reset = resetLedgerRead(read);
  eq(reset, { productId: "7", seq: 5, items: [], nextBefore: null, loading: false, error: "" });
  eq(ledgerReply(reset, 4, 200, { items: [{ ledger_id: 18 }], next_before: null }), reset);
});

import { syncKeyedChildren, syncActionButtons } from "../admin/render_list.js";
import { currentCardAction } from "../admin/state.js";

test("admin: 앞 행 제거 시 남은 버튼을 이동하지 않고 클릭 문맥 갱신", () => {
  const parent = document.createElement("div");
  let lastAction = null;
  const draw = rows => syncKeyedChildren(parent, rows, row => row.id,
    () => document.createElement("button"), (button, row) => {
      button.textContent = row.label;
      button.disabled = row.disabled;
      button.onclick = () => { lastAction = row.label; };
    });
  const other = { id: "pode1", label: "다른 조치", disabled: false };
  const action = { id: "pode2", label: "다시 투입", disabled: false };
  draw([other, action]);
  const button = parent.lastElementChild;
  ok(button);
  const changes = new MutationObserver(() => {});
  changes.observe(parent, { childList: true });
  draw([{ ...action, label: "다시 투입 · 빈 바구니" }]);
  ok(parent.firstElementChild === button);
  eq(changes.takeRecords().flatMap(record => [...record.addedNodes]).length, 0);
  changes.disconnect();
  button.click();
  eq(lastAction, "다시 투입 · 빈 바구니");
  draw([{ ...action, disabled: true }]);
  ok(parent.firstElementChild === button && button.disabled);
  button.click();
  eq(lastAction, "다시 투입 · 빈 바구니");
  draw([]);
  eq(parent.childElementCount, 0);
});

const basketRobot = { robot_id: "pode3", kind: "POD", fsm_state: "IDLE", fault: "NONE", fault_reason: "BASKET_CHECK" };
test("admin: 앞 카드 추가·제거와 상태 변경 뒤 다시 투입 두 버튼과 선택값 유지", () => {
  const parent = document.createElement("div"), clicks = [];
  const draw = robots => {
    const s = applyMessage(initialState(), snap({ robots }));
    syncKeyedChildren(parent, robots, r => r.robot_id, () => {
      const card = document.createElement("div");
      card.append(document.createElement("span"), document.createElement("div"));
      return card;
    }, (card, r) => {
      card.firstChild.textContent = r.fsm_state;
      const v = commandView(s, r.robot_id, "robot", r.fsm_state);
      syncActionButtons(card.lastChild, v.buttons, v.enabled, b => clicks.push([r.fsm_state, b.kind]));
    });
  };
  draw([basketRobot]);
  const card = parent.lastChild;
  ok(card);
  const row = card.lastChild, buttons = [...row.children];
  eq(buttons.length, 2);
  const changed = { ...basketRobot, fsm_state: "WAITING" };
  draw([{ ...basketRobot, robot_id: "pode1" }, changed]);
  ok(parent.lastChild === card);
  draw([changed]);
  ok(parent.firstChild === card && card.lastChild === row);
  buttons.forEach((button, i) => {
    ok(row.children[i] === button);
    button.click();
  });
  eq(clicks, [["WAITING", "reinstate_empty"], ["WAITING", "reinstate_none"]]);
});

test("admin: 최신 대상과 선택값으로 삭제·보류·바구니 확인 해제 판정", () => {
  const s = applyMessage(initialState(), snap({ robots: [basketRobot] }));
  for (const kind of ["reinstate_empty", "reinstate_none"]) {
    const action = state => currentCardAction(state, "robot", "pode3", "reinstate", kind);
    eq(action(s)?.kind, kind);
    eq(action({ ...s, robots: [{ ...basketRobot, fault_reason: null }] }), null);
    eq(action({ ...s, trips: reinstateState({}).trips }), null);
  }
  const held = heldState(heldTrip({ held_from: "TRANSPORTING" }, 2));
  const trip = state => currentCardAction(state, "trip", "T-1", "force_ship", "force_ship");
  ok(trip(held));
  eq(trip({ ...held, trips: {} }), null);
});

test("admin: REST 스냅샷은 로봇 줄을 두고 다른 칸만 바꿈", () => {
  const R = (x) => ({ robot_id: "pode1", kind: "POD", fsm_state: "IDLE", fault: "NONE", battery: 80, x, y: 0.5, yaw: 0, trip_id: "" });
  let s = applyMessage(initialState(), { type: "snapshot", data: { robots: [R(1.0)], orders: [] } });
  s = applyMessage(s, { type: "robots", data: { robots: [R(2.0)] } });
  const late = { type: "snapshot", data: { robots: [R(1.0)], orders: [{ order_id: "O-9", status_text: "접수됨", items: [] }] } };
  const kept = applyMessage(s, late, { keepRobots: true });
  eq(kept.robots[0].x, 2.0); ok(kept.orders["O-9"], "주문은 반영됨");
  eq(applyMessage(s, late).robots[0].x, 1.0, "인자 없으면 지금처럼 바꿈");
});

test("admin: 운반 건 줄 label — 모두 RL 상품인 운반 건만 RL 적재대", () => {
  const stock = { items: [
    { product_id: 1, name: "멘토스", stock_qty: 12, available_qty: 12, handling: "PICK" },
    { product_id: 9, name: "고래밥", stock_qty: 2, available_qty: 2, handling: "STAND_LOAD" },
  ] };
  const it = (id) => ({ product_id: id, qty_ordered: 1, qty_placed: 0, qty_missing: 0 });
  const s = applyMessage(initialState(), snap({
    stock,
    orders: [{ order_id: "O-1", status: "ASSIGNED", created_at: "1" }],
    trips: [{ trip_id: "O-1-1", order_id: "O-1", status: "SHIPPED", items: [it(1)] },
            { trip_id: "O-1-2", order_id: "O-1", status: "RECEIVED", items: [it(9)] }],
  }));
  const all = [].concat(...Object.values(columns(s)));
  eq(all.find(c => c.tripId === "O-1-1").label, "");
  eq(all.find(c => c.tripId === "O-1-2").label, "RL 적재대");
  eq(columns(applyMessage(initialState(), snap({ orders: [{ order_id: "O-2", status: "RECEIVED", created_at: "2" }] }))).received[0].label, "");
});

// ---- TT-124: 옮겨 갈 대상 · 알림 버튼 · 로봇 카드 운반 건 ----
test("focusTarget: 종류별 메뉴, 모르는 종류는 null", () => {
  eq(FOCUS_PAGE, { robot: "robots", trip: "orders", product: "stock" });
  eq(focusTarget("robot", "pode1"), { page: "robots", kind: "robot", id: "pode1" });
  eq(focusTarget("trip", "T-1-1").page, "orders");
  eq(focusTarget("product", 3).page, "stock");
  eq(focusTarget("x", "a"), null);
  eq(focusTarget("toString", "a"), null);
});
test("findFocus: 있으면 문자열 키, 빈 값 · 없는 값은 못 찾음", () => {
  const s = { ...initialState(), robots: [{ robot_id: "pode1" }], trips: { "T-1-1": { trip_id: "T-1-1" } }, products: [{ product_id: 3 }] };
  eq(findFocus(s, focusTarget("robot", "pode1")), { found: true, key: "pode1" });
  eq(findFocus(s, focusTarget("trip", "T-1-1")), { found: true, key: "T-1-1" });
  eq(findFocus(s, focusTarget("product", 3)), { found: true, key: "3" });
  eq(findFocus(s, focusTarget("robot", "pode9")), { found: false });
  eq(findFocus(s, focusTarget("robot", "")), { found: false });
  eq(findFocus(s, focusTarget("trip", "toString")), { found: false });
  eq(findFocus(s, null), { found: false });
});
const fa = { alert_id: 1, level: "ERROR", code: "COMM_LOST", robot_id: "pode1", trip_id: "T-1-1", product_id: 2, message: "pode1 통신 끊김", created_at: "2026-12-23T10:00:00" };
test("alertItems: targets 순서, 상품은 withProduct일 때만, 제목 앞 대상 이름", () => {
  const s = { ...initialState(), alerts: [fa] };
  const it = alertItems(s)[0];
  eq(it.targets, [{ kind: "robot", id: "pode1", label: FOCUS_TEXT.toRobot }, { kind: "trip", id: "T-1-1", label: FOCUS_TEXT.toOrder }]);
  ok(it.title.startsWith("Pode pode1 · "));            // 본문에 이름이 있어도 제목에 붙임
  const p = alertItems(s, undefined, undefined, { withProduct: true })[0].targets;
  eq(p.map(t => t.kind), ["robot", "trip", "product"]);
  eq(p[2], { kind: "product", id: 2, label: FOCUS_TEXT.toStock });
  eq(alertItems({ ...s, alerts: [{ ...fa, robot_id: null, trip_id: "", product_id: null }] })[0].targets, []);
});
test("alertItems: 제목 앞 이름은 로봇 → 운반 건 → 상품, 팔은 '팔'", () => {
  const title = (patch, extra = {}) => alertItems({ ...initialState(), ...extra, alerts: [{ ...fa, code: "LATE_REPORT", ...patch }] })[0].title;
  eq(title({ robot_id: "arm_left" }), "팔 arm_left · 늦은 보고");
  eq(title({ robot_id: "r7" }, { robots: [{ robot_id: "r7", kind: "ARM" }] }), "팔 r7 · 늦은 보고");
  eq(title({ robot_id: null }), "T-1-1 · 늦은 보고");
  eq(title({ robot_id: null, trip_id: null }, { products: P }), "과즙팡 · 늦은 보고");
  eq(title({ robot_id: null, trip_id: null, product_id: null }), "늦은 보고");
});
test("alertItems: 로봇 이름과 겹치는 코드 말 앞머리는 뗌", () => {
  const item = (patch) => alertItems({ ...initialState(), alerts: [{ ...fa, ...patch }] })[0];
  eq(item({}).title, "Pode pode1 · 통신 끊김");
  eq(item({ code: "ROBOT_ISOLATED" }).title, "Pode pode1 · 격리");
  eq(item({ code: "ARM_ERROR", robot_id: "arm_left" }).title, "팔 arm_left · 고장");
  eq(item({ code: "ARM_ERROR" }).title, "Pode pode1 · 팔 고장");              // 앞머리가 다르면 그대로
  eq(item({ code: "COMM_LOST", robot_id: null }).title, "T-1-1 · Pode 통신 끊김"); // 로봇 이름이 없으면 그대로
});
test("robotCards: 열린 운반 건만 이어 붙임, 여럿이면 최근, 보고 번호만 있으면 버튼 없음", () => {
  const robot = { robot_id: "pode1", kind: "POD", fsm_state: "IDLE", battery: 80, trip_id: "" };
  const trip = (id, status) => ({ trip_id: id, order_id: "O" + id, robot_id: "pode1", status, items: [] });
  const s = { ...initialState(), robots: [robot],
    trips: { "T-1-1": trip("T-1-1", "SHIPPED"), "T-2-1": trip("T-2-1", "FILLING"), "T-3-1": trip("T-3-1", "ASSIGNED") },
    orders: { "OT-2-1": { created_at: "2026-12-23T10:00:00" }, "OT-3-1": { created_at: "2026-12-23T11:00:00" } } };
  const c = robotCards(s)[0];
  eq(c.openTripId, "T-3-1");
  eq(c.sub, `${adminStatusText("ASSIGNED")} · T-3-1`);
  // 주문 시각이 늦은 것이 번호보다 먼저, 시각이 같거나 없으면 번호 큰 것
  const at = (a, b) => robotCards({ ...s, orders: { "OT-2-1": { created_at: a }, "OT-3-1": { created_at: b } } })[0].openTripId;
  eq(at("2026-12-23T12:00:00", "2026-12-23T11:00:00"), "T-2-1");
  eq(at("2026-12-23T12:00:00", "2026-12-23T12:00:00"), "T-3-1");
  eq(robotCards({ ...s, orders: {} })[0].openTripId, "T-3-1");
  // 한쪽만 시각이 없으면(order_changed로 온 새 주문) 번호로 비교
  eq(at("2026-12-23T12:00:00", undefined), "T-3-1");
  eq(at(undefined, "2026-12-23T12:00:00"), "T-3-1");
  const reportedOnly = robotCards({ ...initialState(), robots: [{ ...robot, trip_id: "T-9-1" }] })[0];
  eq([reportedOnly.openTripId, reportedOnly.sub], [null, "T-9-1"]);
  eq(robotCards({ ...initialState(), robots: [robot], trips: { "T-1-1": trip("T-1-1", "PARTIAL") } })[0].openTripId, null);
});

// ---- 옮겨 가기 · 강조 (TT-124) ----
import { flashFocus, keepFlash, showMiss } from "../admin/focus.js";
import { syncAlerts } from "../admin/render_list.js";

const focusRoot = (...keys) => {
  const root = document.createElement("div");
  for (const key of keys) {
    const card = document.createElement("div");
    card.dataset.focusKey = key;
    root.append(card);
  }
  document.body.append(root);
  return root;
};

test("flashFocus: 찾으면 강조 · 포커스, 못 찾으면 false", () => {
  const root = focusRoot("pode1");
  const card = root.firstChild;
  eq(flashFocus(root, "pode1", { now: 0 }), true);
  ok(card.classList.contains("focus-flash"));
  ok(document.activeElement === card);
  eq(card.tabIndex, -1);
  eq(flashFocus(root, "x", { now: 0 }), false);
  root.remove();
});
test("keepFlash: className을 통째로 다시 써도 끝 시각까지 다시 붙음", () => {
  const root = focusRoot("pode1");
  const card = root.firstChild;
  flashFocus(root, "pode1", { now: 0 });
  card.className = "robot ok";
  keepFlash(1000);
  ok(card.classList.contains("focus-flash"));
  keepFlash(3001);
  ok(!card.classList.contains("focus-flash"));
  root.remove();
});
test("keepFlash: 같은 키의 새 요소로 옮겨 붙음", () => {
  const root = focusRoot("T-1-1");
  flashFocus(root, "T-1-1", { now: 0 });
  const old = root.firstChild;
  old.remove();
  const col = document.createElement("div"), card = document.createElement("div");
  card.dataset.focusKey = "T-1-1";
  col.append(card);
  root.append(col);
  keepFlash(1000);
  ok(card.classList.contains("focus-flash"));
  keepFlash(3000);
  ok(!card.classList.contains("focus-flash"));
  root.remove();
});
test("showMiss: 글을 띄우고 5초 뒤 비움", () => {
  const el = document.createElement("p");
  let later = null, delay = null;
  showMiss(el, FOCUS_TEXT.notFound, { setTimer: (fn, ms) => { later = fn; delay = ms; } });
  eq([el.textContent, delay], [FOCUS_TEXT.notFound, 5000]);
  later();
  eq(el.textContent, "");
});
test("현황 알림을 키로 그리면 갱신 뒤에도 같은 버튼 요소", () => {
  const parent = document.createElement("div"), went = [];
  const item = (alertId) => ({ alertId, title: "제목", text: "글", raw: "원문", at: "09:00", tone: "warn",
    targets: [{ kind: "robot", id: "pode1", label: FOCUS_TEXT.toRobot }] });
  const draw = items => syncAlerts(parent, items, "열린 알림 없음", (kind, id) => went.push([kind, id]));
  draw([item(1), item(2)]);
  const button = parent.firstElementChild.querySelector("button");
  draw([item(1), item(2)]);
  ok(parent.firstElementChild.querySelector("button") === button);
  button.click();
  eq(went, [["robot", "pode1"]]);
  draw([]);
  eq([parent.childElementCount, parent.textContent], [1, "열린 알림 없음"]);
  draw([item(3)]);
  eq(parent.childElementCount, 1);
  ok(parent.firstElementChild.querySelector("button"));
});

// ---- TT-126 재고 표 · 입고 창 · 반출 입력 오류 ----
test("stockRows: 평시 수와 버튼, 마감 중에는 버튼 끔, 키는 문자열", () => {
  const s = ost(ptrip(null));
  eq(stockRows(s)[0], { key: "1", productId: 1, name: "멘토스", stockText: "5", availText: "3", hiddenNote: "", canInbound: true, canOutbound: true });
  for (const ph of ["WAIT_HOLD", "WAITING", "COUNTING"]) {
    const r = stockRows(applyMessage(withClose(closeOf(ph)), { type: "stock", data: { items: PO } }))[0];
    eq([r.canInbound, r.canOutbound], [false, false], ph);
  }
});

test("inboundForm: 수량 · 사유 · 메모 · 보내는 중", () => {
  const base = { productId: 1, qty: "5", reason: "REGULAR", note: "" };
  const form = (patch) => inboundForm({ ...base, ...patch });
  eq(form({}), { ok: true, error: "", body: { product_id: 1, qty: 5, reason: "REGULAR", note: "" } });
  for (const qty of ["", "0", "-1", "1.5", "abc", undefined]) {
    eq([form({ qty }).ok, form({ qty }).body], [false, null], String(qty));
    eq(form({ qty }).error, INBOUND_TEXT.qtyNeeded, String(qty));
  }
  eq(form({ reason: "OTHER", note: "  " }), { ok: false, error: INBOUND_TEXT.noteNeeded, body: null });
  eq(form({ reason: "OTHER", note: " 반품 " }).body, { product_id: 1, qty: 5, reason: "OTHER", note: "반품" });
  eq(form({ reason: "INPUT_ERROR" }).ok, false);
  eq([form({ sending: true }).ok, form({ sending: true }).body], [false, null]);
  eq(INBOUND_REASONS, [{ value: "REGULAR", label: "정기 입고" }, { value: "ADDITIONAL", label: "추가 입고" }, { value: "OTHER", label: "기타" }]);
});

test("입고 키: 같은 본문은 같은 키, 수량을 바꾸면 새 키", () => {
  const body = (qty) => ({ account_id: 1, ...inboundForm({ productId: 1, qty, reason: "REGULAR" }).body });
  const a = outboundKey(null, body("5"), () => "K-1");
  eq(outboundKey(a, body("5"), () => "K-2").key, "K-1");
  eq(outboundKey(a, body("6"), () => "K-2").key, "K-2");
});

test("inboundResult: 성공 · 다시 보냄 · 거절 글에 내부 코드 없음", () => {
  eq(inboundResult(200, { ledger_id: 3, stock_qty: 25, available_qty: 20 }), { done: true, retry: false, text: "입고했습니다. 재고 25개" });
  for (const st of [0, 500, 503]) {
    const r = inboundResult(st, st === 503 ? { code: "BUSY" } : null);
    eq([r.done, r.retry], [false, true], String(st));
  }
  for (const [st, code] of [[409, "CLOSING"], [409, "IDEMPOTENCY_CONFLICT"], [403, "NOT_ADMIN"], [503, "BUSY"], [404, "UNKNOWN_ACCOUNT"],
    [422, "UNKNOWN_PRODUCT"], [400, "BAD_REQUEST"], [418, "SOMETHING_NEW"]]) {
    const r = inboundResult(st, { code });
    ok(r.text.length > 0 && !/[A-Z]{2,}/.test(r.text), code + ": " + r.text);
  }
  ok(inboundResult(409, { code: "CLOSING" }).text.includes("마감"));
  ok(inboundResult(403, { code: "NOT_ADMIN" }).text.includes("관리자"));
});

test("입고 창 잠금: 결과를 모르면 칸 고정, 성공 · 거절이면 풀림", () => {
  const after = (st, body) => inboundDisabled({ sending: false, locked: inboundResult(st, body).retry });
  for (const st of [0, 500, 503]) eq(after(st, null), { fields: true, close: false, confirmClose: true }, String(st));
  eq(after(200, { stock_qty: 25 }), { fields: false, close: false, confirmClose: false });
  for (const [st, code] of [[409, "CLOSING"], [422, "UNKNOWN_PRODUCT"], [400, "BAD_REQUEST"]]) {
    eq(after(st, { code }), { fields: false, close: false, confirmClose: false }, code);
  }
  eq(inboundDisabled({ sending: true, locked: false }), { fields: true, close: true, confirmClose: false });
  eq(inboundDisabled({ sending: true, locked: true }), { fields: true, close: true, confirmClose: false });
});

test("outboundReasons: 운반 건 창에는 입력 오류 없음", () => {
  ok(!outboundReasons("T-1-1").some(r => r.value === "INPUT_ERROR"));
  ok(outboundReasons(null).some(r => r.value === "INPUT_ERROR"));
});

const REC = { ledger_id: 41, created_at: new Date(2026, 11, 23, 14, 5).toISOString(), change_qty: 2, reason: "REGULAR", note: null };
const fixForm = (correctable, inp = {}, extra = {}) => outboundForm(ost(ptrip(null)), {
  tripId: null, products: [1], inputs: [{ reason: "INPUT_ERROR", qty: "", ...inp }], available: { 1: 3 }, correctable, ...extra });

test("outboundForm 입력 오류: 목록을 읽기 전 · 빈 목록이면 보낼 수 없음", () => {
  let f = fixForm({});
  eq([f.needRecords, f.valid, f.rows[0].fix, f.rows[0].ok], [[1], false, true, false]);
  eq([f.rows[0].skip, f.rows[0].recordsNote], [false, OUTBOUND_TEXT.recordsReading]);
  f = fixForm({ 1: null });
  eq([f.needRecords, f.valid, f.rows[0].recordsNote], [[], false, OUTBOUND_TEXT.recordsReading]);
  f = fixForm({ 1: null }, {}, { recordsFailed: true });
  eq([f.valid, f.reread, f.status], [false, true, OUTBOUND_TEXT.recordsFail]);
  f = fixForm({ 1: [] });
  eq([f.valid, f.rows[0].recordsNote, f.rows[0].value], [false, "바로잡을 입고 기록이 없습니다", null]);
});

test("outboundForm 입력 오류: 기록을 고르면 수량이 고정되고 본문에 번호가 들어감", () => {
  let f = fixForm({ 1: [REC] }, { qty: "9" });   // 고르기 전에는 적힌 수를 쓰지 않음
  eq([f.valid, f.rows[0].value], [false, null]);
  f = fixForm({ 1: [REC] }, { correctsLedgerId: 41, qty: "9" });
  eq([f.rows[0].value, f.rows[0].ok, f.valid], [2, true, true]);
  eq(f.items, [{ index: 0, product_id: 1, qty: 2, reason: "INPUT_ERROR", corrects_ledger_id: 41 }]);
  // 일반 사유 줄의 items는 지금 모양 그대로
  const plain = outboundForm(ost(ptrip(null)), { tripId: null, products: [1], inputs: [{ qty: "1" }], available: { 1: 3 } });
  eq(plain.items, [{ index: 0, product_id: 1, qty: 1, reason: "LOST" }]);
  ok(!("corrects_ledger_id" in plain.items[0]));
});

test("outboundForm 입력 오류: 가용이 모자라면 막고 안내, 잠긴 줄은 처음 값 그대로", () => {
  const big = { ...REC, change_qty: 4 };
  let f = fixForm({ 1: [big] }, { correctsLedgerId: 41 });
  eq([f.valid, f.overHeld], [false, true]);
  // 첫 정정이 커밋돼 목록에서 빠지고 가용이 줄어도, 잠긴 줄은 처음 본문으로 다시 보냄
  f = fixForm({ 1: [] }, { correctsLedgerId: 41, qty: "4" }, { locked: [true], available: { 1: 0 } });
  eq([f.valid, f.needRecords, f.overHeld], [true, [], false]);
  eq(f.items, [{ index: 0, product_id: 1, qty: 4, reason: "INPUT_ERROR", corrects_ledger_id: 41 }]);
});

test("outboundForm 입력 오류: 운반 건 창에서는 무효", () => {
  const f = outboundForm(ost({ ...ptrip(null), status: "CANCELLED" }), { tripId: "T-9", sentMissing: { 1: 1 },
    inputs: [{ reason: "INPUT_ERROR", qty: "2", correctsLedgerId: 41 }], available: { 1: 3 }, correctable: { 1: [REC] } });
  eq([f.rows[0].fix, f.rows[0].ok, f.valid, f.needRecords], [false, false, false, []]);
});

test("recordLabel: 때 · 사유 · 수, 모르는 사유는 코드를 보이지 않음", () => {
  eq(recordLabel(REC), "12-23 14:05 · 정기 입고 · 2개");
  const t = recordLabel({ ...REC, reason: "INPUT_ERROR" });
  eq(t, `12-23 14:05 · ${INBOUND_TEXT.otherRecord} · 2개`);
});

test("반출 거절 글: 바로잡을 수 없음 · 입력 오류의 가용 부족", () => {
  for (const why of ["MISSING", "NOT_INBOUND", "OTHER_PRODUCT", "QTY_MISMATCH", "BEFORE_CLOSE", "ALREADY_CORRECTED"]) {
    const r = outboundResult(409, { code: "NOT_CORRECTABLE", detail: { why } }, "INPUT_ERROR");
    eq([r.done, r.retry], [false, false], why);
    ok(r.text.includes("바로잡") && !/[A-Z]{2,}/.test(r.text), why + ": " + r.text);
  }
  const over = { code: "OVER_AVAILABLE", detail: { available_qty: 1 } };
  eq(outboundResult(422, over, "INPUT_ERROR").text,
    "주문에 잡힌 수량이 있어 지금은 되돌릴 수 없습니다. 주문이 끝난 뒤 다시 하거나 마감 실사로 맞춰 주세요");
  eq(outboundResult(422, over, "INPUT_ERROR").availableQty, 1);
  ok(outboundResult(422, over, "LOST").text.includes("가용 1"));
});

test("알림 [재고로]의 키가 재고 표 줄 키와 같은 문자열", () => {
  const s = { ...ost(ptrip(null)), alerts: [{ ...fa, product_id: 2 }] };
  const t = alertItems(s, undefined, undefined, { withProduct: true })[0].targets.find(x => x.kind === "product");
  const found = findFocus(s, focusTarget(t.kind, t.id));
  eq(found, { found: true, key: stockRows(s)[1].key });
});

// ---- RL 운반 건(출고 팔이 싣는 건, RL 계획 2) ----
const RLP = [
  { product_id: 1, name: "멘토스", stock_qty: 12, available_qty: 12, handling: "PICK" },
  { product_id: 9, name: "고래밥", stock_qty: 2, available_qty: 2, handling: "STAND_LOAD" },
];
const RL_RECOVER = "팔이 HOME 밖에 있으면 먼저 팔이 멈췄는지와 주변을 확인하고, 팔을 HOME으로 옮겨 확인합니다.";
const rlTripOf = (status, pid = 9, extra = {}) => ({ trip_id: "T-R", order_id: "O-R", status, robot_id: "arm_ship",
  items: [{ product_id: pid, qty_ordered: 1, qty_placed: 0, qty_missing: 0 }], ...extra });
const rlState = (t) => applyMessage(initialState(), snap({
  stock: { items: RLP }, orders: [{ order_id: "O-R", status: t.status, created_at: "1" }], trips: [t] }));
const rlCard = (s) => [].concat(...Object.values(columns(s))).find(c => c.tripId === "T-R");

test("admin: isRlTrip — 모든 상품이 RL 상품인 운반 건만", () => {
  eq(isRlTrip(rlTripOf("FILLING"), RLP), true);
  eq(isRlTrip(rlTripOf("FILLING", 1), RLP), false);
  eq(isRlTrip({ ...rlTripOf("FILLING"), items: [] }, RLP), false);
  eq(isRlTrip(rlTripOf("FILLING"), []), false);
  eq(isRlTrip(null, RLP), false);
});

test("admin: RL 운반 건 담기 일시 중지 머리", () => {
  const s = rlState(rlTripOf("FILLING_PAUSE", 9, { pause_reason: "PICK_FAILED" }));
  eq(rlCard(s).headText, "담기 일시 중지 · RL 적재대");
  eq(rlCard(s).label, "RL 적재대");
  eq(tripButtons(s, rlCard(s)).map(b => [b.command, b.kind]), [["resume_fill", "resume_fill"], ["resume_fill", "mark_missing"]]);
  // 일반 건은 지금 그대로
  eq(rlCard(rlState(rlTripOf("FILLING_PAUSE", 1, { robot_id: "pode1" }))).headText, "담기 일시 중지 · pode1 작업대 대기");
});

test("admin: RL 운반 건 HELD(팔 장애)는 [접수됨으로 되돌림]", () => {
  const s = rlState(rlTripOf("HELD", 9, { hold_reason: "ARM_FAULT", held_from: "FILLING" }));
  eq(tripButtons(s, rlCard(s)).map(b => [b.command, b.kind]), [["requeue_trip", "requeue_trip"]]);
  // 일반 HELD(ARM_FAULT)는 지금과 같음
  const g = rlState(rlTripOf("HELD", 1, { hold_reason: "ARM_FAULT", held_from: "FILLING" }));
  eq(tripButtons(g, rlCard(g)).map(b => [b.command, b.kind]), [["force_partial", "force_partial"]]);
});

test("admin: RL 운반 건 확인 창 글", () => {
  const held = rlCard(rlState(rlTripOf("HELD", 9, { hold_reason: "ARM_FAULT", held_from: "FILLING" })));
  const paused = rlCard(rlState(rlTripOf("FILLING_PAUSE", 9, { pause_reason: "PICK_FAILED" })));
  const rq = confirmOf("requeue_trip", held);
  eq(rq.lines, ["이 운반 건을 접수됨으로 되돌립니다. RL 바구니가 준비되면 다시 싣습니다.", RL_RECOVER,
    "상자를 쥐고 있으면 빼서 작업대 시작 위치에 둡니다."]);
  eq(rq.check, "팔이 HOME에 있고 상자가 작업대 시작 위치에 있음을 확인했습니다");
  const rf = confirmOf("resume_fill", paused);
  eq(rf.lines, ["같은 운반 건을 다시 싣습니다.", RL_RECOVER, "상자가 작업대 시작 위치에 있는지 확인합니다."]);
  eq(rf.check, "팔이 HOME에 있고 상자가 작업대 시작 위치에 있음을 확인했습니다");
  const mm = confirmOf("mark_missing", paused);
  eq(mm.lines, ["이 상품을 싣지 않고 운반 건을 취소합니다.", RL_RECOVER, "작업대 위 상자를 치웁니다."]);
  eq(mm.check, "팔이 HOME에 있고 작업대를 정리했음을 확인했습니다");
  for (const c of [rq, rf, mm]) ok(!c.lines.some(l => l.includes("바구니 확인 대기")));
  // 비상정지 보류로 담은 것이 없어도 RL 건은 RL 글 그대로(Pode 바구니 줄을 덧붙이지 않음)
  const estop = rlCard(rlState(rlTripOf("HELD", 9, { hold_reason: "ESTOP", held_from: "FILLING" })));
  eq(confirmOf("requeue_trip", estop).lines, rq.lines);
  // 일반 건은 지금 글
  const g = rlCard(rlState(rlTripOf("HELD", 1, { hold_reason: "ROBOT_FAULT", held_from: "FILLING", robot_id: "pode1" })));
  eq(confirmOf("requeue_trip", g), { lines: [...CONFIRM_TEXT.requeue_trip.lines], check: CONFIRM_TEXT.requeue_trip.check });
  ok(confirmOf("requeue_trip", g).lines.some(l => l.includes("바구니 확인 대기")));
  const gp = rlCard(rlState(rlTripOf("FILLING_PAUSE", 1, { robot_id: "pode1" })));
  eq(confirmOf("resume_fill", gp), { lines: ["남은 상품을 다시 담습니다."], check: null });
  eq(confirmOf("mark_missing", gp).check, null);
});

// ---- [복구](TT-124 설계 5-6 K-2): 팔 앱이 다시 켜져 담기가 [복구]를 기다릴 때만 ----
test("admin: [복구]는 [복구] 기다림 알림 + 작업대 담는 중일 때 그 팔 카드에만", () => {
  const wait = { alert_id: 7, code: "ARM_RESTARTED", level: "WARN", robot_id: "arm_left", created_at: "2026-12-24T10:49:46Z", message: "x" };
  const base = { ...initialState(), alerts: [wait], trips: { "T-1": trip("T-1", "O-1", "FILLING", "pode3") } };
  const v = commandView(base, "arm_left", "robot", "IDLE");
  eq([v.show, v.command, v.label], [true, "resume_arm", "복구"]);
  eq(resumable(base, "arm_right"), false);                                              // 알림이 가리키는 팔만
  eq(commandView(base, "arm_left", "robot", "ERROR").command, "fault_resolved");          // 팔 고장이면 [장애 처리 완료]가 먼저
  eq(resumable({ ...base, alerts: [] }, "arm_left"), false);                              // 일시 정지만(알림 없음)은 버튼 없음
  eq(resumable({ ...base, alerts: [{ ...wait, level: "ERROR" }] }, "arm_left"), false);   // 쥔 채 재시작(보류)은 대상 아님
  eq(resumable({ ...base, trips: { "T-1": trip("T-1", "O-1", "HELD", "pode3") } }, "arm_left"), false);   // 담기가 끝남
  eq(resumable({ ...base, trips: { "T-R": trip("T-R", "O-R", "FILLING", "arm_ship") } }, "arm_left"), false);   // 출고 팔(RL) 건은 작업대 담기가 아님
  const stopped = commandView({ ...base, estop: { active: true } }, "arm_left", "robot", "IDLE").buttons[0];
  eq([stopped.command, stopped.disabled], ["resume_arm", true]);                          // 비상정지 중에는 꺼짐
  const c = confirmOf("resume_arm", null);
  ok(c.lines[0].includes("남은 상품만") && c.check.includes("HOME"));
});
