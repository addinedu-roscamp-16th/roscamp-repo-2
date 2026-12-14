// ---- admin/state.js 시험 ----
import { test, eq, ok } from "./harness.js";
import { initialState, applyMessage, columns, robotCards, stockLine, centralBadge,
  startCommand, applyCommandReply, applyCommandCheck, commandView, commandRetry, commandsToCheck,
  runModeButton, runModeBadge, runModeRequest, applyRunModeReply, alertItems,
  tripButtons, holdButtons, reinstateBlockedByHold, remainingOf, markMissingForm, manualShipForm, canSend, confirmOf,
  missingTarget, sendPayload, outboundToOpen, outboundReady, outboundForm, outboundResult, outboundKey, OUTBOUND_WAIT_MS } from "../admin/state.js";
import { adminStatusText, CONFIRM_TEXT, OUTBOUND_REASONS, OUTBOUND_TEXT } from "../common/words.js";
import { SCENES } from "../common/demo_scenes.js";

const P = [
  { product_id: 1, name: "미니멘토스", stock_qty: 12 },
  { product_id: 2, name: "과즙팡", stock_qty: 5 },
];
const trip = (trip_id, order_id, status, robot_id = null) =>
  ({ trip_id, order_id, status, robot_id, items: [{ product_id: 1, qty_ordered: 2, qty_placed: 0, qty_missing: 0 }] });
const snap = (data) => ({ type: "snapshot", data: { orders: [], trips: [], robots: [], work_state: { system_mode: "NORMAL", central: "RUNNING" }, stock: { items: P }, ...data } });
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
  eq(r[0], { robotId: "pode1", text: "대기", tone: "ok", sub: "배터리 82%" });
  eq(r[1].tone, "bad"); eq(r[1].sub, "O-1-1"); eq(r[1].text, "오류");
  s = applyMessage(s, { type: "robots", data: { robots: [] } });
  eq(robotCards(s), []);
});

test("admin: 재고 한 줄", () => {
  let s = applyMessage(initialState(), snap({}));
  eq(stockLine(s), "미니멘토스 12 · 과즙팡 5");
  s = applyMessage(s, { type: "stock", data: { items: [{ product_id: 7, stock_qty: 1 }] } });
  eq(stockLine(s), "상품 7 1");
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
    CONNECTING: { text: "central: 연결 중", tone: "warn" },
    SYNCING: { text: "central: 주문판 갱신 중", tone: "warn" },
    RUNNING: { text: "central: 실행 중", tone: "ok" },
    LOST: { text: "central: 연결 안 됨", tone: "bad" },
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
  // 30초 GET은 DB에 detail이 없음: 코드 글만
  const g = applyCommandCheck(sent(), "T-1", { result: "REJECTED", final_result: "REJECTED", reason: "ORDER_STATE" });
  eq(commandView(g, "T-1", "trip", "HELD").text, "거절: 상태가 맞지 않음(ORDER_STATE)");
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
  eq(runModeBadge(wsOf("PAUSE", false)).text, "서비스 정지 · central 반영 대기");
  eq(runModeBadge(wsOf("RUN", false)).text, "central 반영 대기");
  eq(runModeBadge(wsOf("RUN", true)), null);
  eq(runModeBadge(initialState()), null);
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
  eq(a[1].text, "m3");
  eq(alertItems(applyMessage(initialState(), snap({}))), []);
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
  eq(alertItems(h).map(x => x.title), ["재고 부족 출고"]);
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
  eq(r.view.note, undefined);                          // 옛 안내 한 줄은 없앰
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
  eq(OUTBOUND_REASONS.map(r => r.value), ["LOST", "DAMAGED", "EXPIRED", "OTHER"]);
  eq(OUTBOUND_REASONS.map(r => r.label), ["분실", "파손", "유통기한", "기타"]);
  for (const r of ["DAMAGED", "EXPIRED"]) eq(form("1", { reason: r }).valid, true, r);
  eq(form("1", { reason: "INPUT_ERROR" }).valid, false);          // 목록 밖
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
  eq(trip.lines, ["실제로 없는 상품이면 DB 재고를 빼 주세요.", "창고에서 구할 수 있었던 경우라면 [건너뛰기]를 누르세요.",
    "진행 중 주문이 잡은 수는 출고 때 빠지므로 빼지 마세요."]);
  eq(outboundForm(s, { tripId: null }).lines, ["실제로 없는 상품이면 DB 재고를 빼 주세요.", "진행 중 주문이 잡은 수는 출고 때 빠지므로 빼지 마세요."]);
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
  eq(stockLine(s), "미니멘토스 12 (가용 2) · 과즙팡 5");
  eq(stockLine(applyMessage(s, { type: "stock", data: { items: [{ product_id: 1, name: "미니멘토스", stock_qty: 12, available_qty: 12 }] } })), "미니멘토스 12");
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
  // R5: 다른 고장이 있으면 그 고장이 먼저라 버튼 없음. fault가 없어도 BASKET_CHECK면 뜸
  eq(commandView(rob({ fault: "ERROR", fault_reason: "BASKET_CHECK" }), "pode1", "robot", "IDLE").show, false);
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
