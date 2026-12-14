// ---- 관리자 화면 상태 계산 (순수 함수: 받은 상태를 고치지 않음) ----
import { adminStatusText, adminColumn, manualShipText, robotWord, productName, centralText, CENTRAL_TEXT, commandText, COMMAND_LABEL, RUN_MODE_BUTTON, PAUSE_CONFIRM_TEXT, holdReasonText, alertCodeText,
  CONFIRM_TEXT, REINSTATE_HOLD_LINE, MARK_MISSING_LABEL, RESUME_FILL_TEXT, MARK_MISSING_TEXT, PAUSE_HEAD_TEXT, ARM_UNKNOWN_TEXT, pauseReasonText,
  OUTBOUND_REASONS, OUTBOUND_TEXT, outboundErrorText } from "../common/words.js";

// ---- 처음 상태 ----
export const COMMAND_WAIT_MS = 30000;               // 이 시간 뒤에도 waiting이면 GET으로 한 번 확인
export const OUTBOUND_WAIT_MS = 30000;              // 반출 창이 뺀 수 반영을 이만큼 기다려도 안 되면 [다시 읽기]
export const FAULT_RESOLVED_ARMS = ["arm_left", "arm_right"]; // 로봇 관제 fault_resolved가 받는 대상(contract.yaml)
export const MANUAL_SHIP_ARM = "arm_ship";          // [수동 출고 완료]가 붙는 출고 팔 카드 키(명령 칸 키 · 본문 대상은 고른 Pode)

export function initialState() {
  // commands: key(trip_id · robot_id) → {requestId, command, variant, phase, reason, sentMissing}
  // variant: 같은 명령의 다른 버튼("mark_missing" = [보충 불가]), 없으면 null
  // sentMissing: [보충 불가]가 보낸 뒤 기대하는 qty_missing {상품 id: 수}(missingTarget), 없으면 null
  // phase: sending · waiting · accepted · done · rejected · unknown · error
  return { orders: {}, trips: {}, robots: [], mode: null, central: null, products: [], commands: {}, alerts: [],
    runMode: null, runModeApplied: false, runModeError: "" };
}

// work_state 칸에서 작업 모드 두 칸을 읽음. 칸이 없으면 지난 값
function runModeOf(s, ws) {
  const w = ws || {};
  return {
    runMode: w.run_mode || s.runMode,
    runModeApplied: typeof w.run_mode_applied === "boolean" ? w.run_mode_applied : s.runModeApplied,
    runModeError: s.runModeError,
  };
}

const byId = (list, key) => Object.fromEntries((list || []).map(x => [x[key], x]));

// ---- 서버 메시지 반영 ----
export function applyMessage(s, msg) {
  const d = msg.data || {};
  switch (msg.type) {
    case "snapshot":
      return {
        commands: s.commands,   // 다시 연결돼도 기다리던 명령 표시는 남김
        orders: byId(d.orders, "order_id"), trips: byId(d.trips, "trip_id"),
        robots: d.robots || [], mode: d.work_state ? d.work_state.system_mode : null,
        central: (d.work_state && d.work_state.central) || null,
        products: (d.stock && d.stock.items) || [], alerts: d.alerts || [],
        ...runModeOf(s, d.work_state),
      };
    case "work_state":  // central 상태가 바뀔 때 브리지가 다시 보냄
      return { ...s, mode: d.system_mode || s.mode, central: d.central || null, ...runModeOf(s, d) };
    case "order_changed": {
      const old = s.orders[d.order_id] || { order_id: d.order_id };
      return { ...s, orders: { ...s.orders, [d.order_id]: { ...old, status: d.status } } };
    }
    case "trip_changed":
      return { ...s, trips: { ...s.trips, [d.trip_id]: d } };
    case "robots":
      return { ...s, robots: d.robots || [] };
    case "stock":
      return { ...s, products: d.items || [] };
    case "alert_raised":   // 같은 번호가 이미 있으면 무시
      return s.alerts.some(a => a.alert_id === d.alert_id) ? s : { ...s, alerts: [...s.alerts, d] };
    case "alert_resolved":
      return { ...s, alerts: s.alerts.filter(a => a.alert_id !== d.alert_id) };
    case "command_result":
      return applyCommandResult(s, d);
    default:
      return s;
  }
}

// ---- 관리 명령 ----
function setCommand(s, key, patch) {
  return { ...s, commands: { ...s.commands, [key]: { ...s.commands[key], ...patch } } };
}

export function startCommand(s, key, command, requestId, variant = null, sentMissing = null) {
  return { ...s, commands: { ...s.commands, [key]: { requestId, command, variant: variant || null, phase: "sending", reason: "",
    sentMissing: sentMissing || null } } };
}

// sending일 때만 바꾼다(결과 사건이 202보다 먼저 왔으면 그 결과를 지킴).
// 202면 waiting, 그 밖은 error(사유 = 서버 code, 없으면 상태 번호). 망 오류(0) · 503은 같은 키로 다시 보낼 수 있다(retry)
export function applyCommandReply(s, key, status, body) {
  const c = s.commands[key];
  if (!c || c.phase !== "sending") return s;
  if (status === 202) return setCommand(s, key, { phase: "waiting", reason: "", retry: false });
  // 접수 때 5-1 표로 거절(떨어진 보류): 로봇 관제 거절과 같은 글로 보이고 버튼은 그대로 남는다
  if (status === 409 && body && body.code === "ORDER_STATE") return setCommand(s, key, { phase: "rejected", reason: "ORDER_STATE", detail: "", retry: false });
  return setCommand(s, key, { phase: "error", reason: String((body && body.code) || status), retry: status === 0 || status === 503 });
}

// 확인 창을 열어 둔 채 같은 키로 다시 보낼 수 있는가
export function commandRetry(s, key) {
  const c = s.commands[key];
  return !!(c && c.phase === "error" && c.retry);
}

// 스냅샷(재연결) 뒤 GET으로 확인해야 하는 항목: 타이머가 없는 waiting
export function commandsToCheck(s) {
  return Object.entries(s.commands).filter(([, c]) => c.phase === "waiting").map(([key, c]) => ({ key, requestId: c.requestId }));
}

// detail = fleet이 보낸 거절 까닭 글(TripCommand.detail). command_result 사건에만 있고 30초 확인(GET)에는 없음
function finalPhase(result, reason, detail = "") {
  if (result === "ACCEPTED") return { phase: "done", reason: "", detail: "" };
  if (result === "REJECTED") return { phase: "rejected", reason: reason || "", detail: detail || "" };
  if (result === "UNCONFIRMED" || result === "TIMEOUT") return { phase: "unknown", reason: "", detail: "" };
  return null;
}

function applyCommandResult(s, d) {
  const key = Object.keys(s.commands).find(k => s.commands[k].requestId === d.request_id);
  const p = key !== undefined && finalPhase(d.result, d.reason, d.detail);
  return p ? setCommand(s, key, p) : s;
}

// 30초 뒤 GET 결과: 아직 waiting인 항목만 고친다(그 사이 command_result가 왔으면 그대로)
export function applyCommandCheck(s, key, view) {
  const c = s.commands[key];
  if (!c || c.phase !== "waiting") return s;
  if (!view) return setCommand(s, key, { phase: "unknown", reason: "" });   // 확인 실패 = 결과 모름
  if (view.request_id && view.request_id !== c.requestId) return s;
  const fin = finalPhase(view.final_result, view.reason);
  if (fin) return setCommand(s, key, fin);
  if (view.result === "ACCEPTED") return setCommand(s, key, { phase: "accepted", reason: "" });
  if (view.result === "SENT") return setCommand(s, key, { phase: "unknown", reason: "" });
  return s;
}

// kind "trip"(status = 운반 건 상태) · "robot"(status = fsm_state). text는 show와 무관하게 항목이 있으면 낸다.
// 버튼이 여럿이어도 명령 칸은 키 하나(commands[key])라 하나가 보내는 중이면 모두 꺼짐.
// command · label은 첫 버튼(버튼 하나인 카드의 옛 모양)
export function commandView(s, key, kind, status) {
  const buttons = kind === "trip" ? tripButtons(s, { tripId: key, status })
    : reinstatable(s, key) ? [button("reinstate_empty"), button("reinstate_none")]
    : FAULT_RESOLVED_ARMS.includes(key) && status === "ERROR" ? [button("fault_resolved")]
    : key === MANUAL_SHIP_ARM ? [button("manual_ship")] : [];   // 출고 팔 카드는 상태와 상관없이 늘 [수동 출고 완료]
  const c = s.commands[key];
  return {
    show: buttons.length > 0, buttons,
    command: buttons.length ? buttons[0].command : null, label: buttons.length ? buttons[0].label : null,
    enabled: !(c && (c.phase === "sending" || c.phase === "waiting")),
    text: c ? (manualShipLine(s, c) || commandText(c)) : null,
  };
}

// [다시 투입] 대상: 서비스 제외 Pode, 또는 고장이 없는데 바구니 확인을 기다리는 Pode (R5: 다른 고장이 있으면 그 고장이 먼저)
function reinstatable(s, key) {
  const r = s.robots.find(x => x.robot_id === key);
  if (!r || r.kind !== "POD") return false;
  return r.fault === "OUT_OF_SERVICE" || ((!r.fault || r.fault === "NONE") && r.fault_reason === "BASKET_CHECK");
}

// [수동 출고 완료]를 받은 뒤 출고 팔 카드의 Pode 기준 진행 줄. 그 밖의 명령 · 단계는 null(기존 글)
function manualShipLine(s, c) {
  if (c.command !== "manual_ship") return null;
  if (c.phase === "accepted") return manualShipText.accepted;
  if (c.phase !== "done") return null;
  const v = c.variant || {};
  const t = v.tripId ? s.trips[v.tripId] : null;
  if (t && (t.status === "SHIPPED" || t.status === "PARTIAL")) return manualShipText.applied(v.pode);
  return manualShipText.working(v.pode, v.tripId);
}

// ---- 운반 건 카드 버튼 · 창 (C-03 설계 4-5) ----
// kind = 창 종류: force_partial · fault_resolved(확인 상자 창), resume_fill([담기 재개]), mark_missing([보충 불가] 수량 창)
function button(kind) {
  if (kind === "mark_missing") return { command: "resume_fill", label: MARK_MISSING_LABEL, kind };
  if (kind === "detached_partial") return { command: "force_partial", label: COMMAND_LABEL.force_partial, kind };
  if (kind === "reinstate_empty" || kind === "reinstate_none") return { command: "reinstate", label: COMMAND_LABEL[kind], kind };
  return { command: kind, label: COMMAND_LABEL[kind], kind };
}

// 팔 상태 모름: arm_left · arm_right 줄이 COMM_LOST이고 이 운반 건 번호를 들고 있음
function armUnknown(s, tripId) {
  return !!tripId && s.robots.some(r => FAULT_RESOLVED_ARMS.includes(r.robot_id) && r.fault === "COMM_LOST" && r.trip_id === tripId);
}

// 떨어진 보류(로봇에서 떨어져 관리자가 끝내야 하는 보류)의 버튼 이름 목록(force_ship 먼저). 떨어진 보류가 아니면 null.
// 브리지 core/hold_buttons.py와 같은 표(설계 5-1), 사례 파일 test/hold_buttons_cases.json을 둘이 함께 읽는다.
// t = 운반 건 자료(status, hold_reason, held_from, revived, items)
export function holdButtons(t) {
  if (!t || t.status !== "HELD" || !(t.revived || t.hold_reason === "ROBOT_FAULT")) return null;
  const placed = (t.items || []).reduce((a, it) => a + (it.qty_placed || 0), 0);
  // 운반 중이던 건은 담은 수로 가름(0이면 주문 코어가 출고를 거절하고 되돌림만 받음). core/hold_buttons.py와 같음
  if (t.held_from === "TRANSPORTING") return placed ? ["force_ship"] : ["requeue_trip"];
  const out = [];
  if (t.hold_reason === "ROBOT_FAULT") out.push("force_ship");
  out.push(placed === 0 ? "requeue_trip" : "force_partial");
  return out;
}

// card: columns()의 카드(tripId · status만 봄). HELD · 팔 상태 모름 FILLING → [일부 출고 강제 처리],
// FILLING_PAUSE → [담기 재개] · [보충 불가], 그 밖은 없음
export function tripButtons(s, card) {
  if (!card || !card.tripId) return [];
  if (card.status === "HELD") {
    const names = holdButtons(s.trips[card.tripId]);
    // 떨어진 보류의 force_partial은 창 글이 다르다(detached_partial). 로봇에 묶인 보류는 지금 그대로
    return names ? names.map(n => button(n === "force_partial" ? "detached_partial" : n)) : [button("force_partial")];
  }
  if (card.status === "FILLING_PAUSE") return [button("resume_fill"), button("mark_missing")];
  if (card.status === "FILLING" && armUnknown(s, card.tripId)) return [button("force_partial")];
  return [];
}

// 남은 수 = 주문 − 담음 − 못 담음. 0 이하인 상품은 뺌(입력 칸 없음)
export function remainingOf(trip, products = []) {
  const nameOf = (id) => productName(products.find(x => x.product_id === id) || { product_id: id });
  return ((trip && trip.items) || [])
    .map(it => ({ productId: it.product_id, name: nameOf(it.product_id),
      remaining: (it.qty_ordered || 0) - (it.qty_placed || 0) - (it.qty_missing || 0) }))
    .filter(r => r.remaining > 0);
}

// 입력 칸 값 → 수. 없음 · 빈 칸은 0, 숫자가 아니면 NaN(범위 밖으로 봄)
function countOf(v) {
  if (v === undefined || v === null || (typeof v === "string" && v.trim() === "")) return 0;
  return Number(v);
}

// [보충 불가] 수량 창. inputs = {상품 id: 입력 값}. 모두 0 ~ 남은 수인 정수이고 합계 ≥ 1이면 valid.
// items = 본문 mark_missing([{product_id, qty}], 0은 뺌). preview = "보낸 뒤" 글(범위 밖이 있으면 빈 글)
export function markMissingForm(s, tripId, inputs) {
  const t = s.trips[tripId];
  if (!t) return { rows: [], total: 0, valid: false, preview: "", items: [] };
  const rows = remainingOf(t, s.products).map(r => {
    const value = countOf((inputs || {})[r.productId]);
    return { ...r, value, ok: Number.isInteger(value) && value >= 0 && value <= r.remaining };
  });
  const allOk = rows.every(r => r.ok);
  const total = rows.reduce((a, r) => a + (r.ok ? r.value : 0), 0);
  const items = rows.filter(r => r.ok && r.value > 0).map(r => ({ product_id: r.productId, qty: r.value }));
  return { rows, total, valid: allOk && total >= 1, preview: allOk ? afterText(t, rows) : "", items };
}

function afterText(t, rows) {
  const left = rows.map(r => ({ name: r.name, n: r.remaining - r.value })).filter(x => x.n > 0);
  if (left.length) return `${left.map(x => `${x.name} ${x.n}`).join(" · ")} ${t.robot_id ? MARK_MISSING_TEXT.rest : MARK_MISSING_TEXT.again}`;
  const placed = (t.items || []).reduce((a, it) => a + (it.qty_placed || 0), 0);
  return placed > 0 ? MARK_MISSING_TEXT.partial : MARK_MISSING_TEXT.cancel;
}

// 창 글: {lines, check(확인 상자 글, 없으면 null)}. [담기 재개]는 확인 상자 없음
// 그 Pode에 재시작 뒤 되살린 보류(HELD · revived) 건이 남았나. 있으면 fleet이 [다시 투입]을 거절함
// (manager.py has_revived_hold). 치움 · 격리로 생긴 보류는 Pode 없이 버튼으로 끝내므로 막지 않음(사용자 12-11 (가))
export function reinstateBlockedByHold(s, robotId) {
  return Object.values(s.trips).some(t => t.status === "HELD" && t.revived && t.robot_id === robotId);
}

// holdBlocked: [다시 투입] 창에서만 쓰는 뜻(보류 건 안내 줄을 덧붙임)
export function confirmOf(kind, card, holdBlocked = false) {
  if (kind === "resume_fill") {
    const lines = [RESUME_FILL_TEXT.base];
    if (card && !card.robotId) lines.push(RESUME_FILL_TEXT.reassign);
    if (card && card.pauseReason === "ARM_FAULT") lines.push(RESUME_FILL_TEXT.armFault);
    return { lines, check: null };
  }
  if (kind === "mark_missing") return { lines: [...MARK_MISSING_TEXT.lines], check: null };
  const c = CONFIRM_TEXT[kind];
  if (c && holdBlocked && (kind === "reinstate_empty" || kind === "reinstate_none")) return { lines: [...c.lines, REINSTATE_HOLD_LINE], check: c.check || null };
  return c ? { lines: [...c.lines], check: c.check || null } : { lines: [], check: null };
}

// ---- [수동 출고 완료] 창 (C-05 설계 6장) ----
// Pode 이름 = 받은 로봇 가운데 kind가 POD인 것(받은 순서). pode = 고른 Pode(없으면 null).
// 고른 Pode에 묶인 끝나지 않은 운반 건과 예정 결과 글(실제 결과는 주문 코어가 정함)
export function manualShipForm(s, pode = null) {
  const podes = s.robots.filter(r => r.kind === "POD").map(r => r.robot_id);
  const t = pode ? Object.values(s.trips).find(x => x.robot_id === pode && !TERMINAL_TRIP.includes(x.status)) : null;
  const tripId = t ? t.trip_id : null;
  const partial = t ? (t.items || []).some(it => (it.qty_missing || 0) > 0 || (it.qty_placed || 0) < (it.qty_ordered || 0)) : false;
  const lines = t ? [`실은 건: ${tripId} · ${adminStatusText(t.status)} → ${partial ? manualShipText.partial : manualShipText.shipped}`]
    : [manualShipText.none];
  return { podes, pode: pode || null, tripId, lines };
}

// [보내기] 켜짐. form = {confirm(confirmOf 결과), checked(확인 상자), missing(markMissingForm 결과 · 수량 창만), sending,
//   locked(한 번 보낸 뒤 같은 키로 다시 보내는 중)}. 잠긴 창은 처음 본문을 그대로 보내므로 남은 수 상한을 다시 보지 않는다
//   (첫 202를 잃었는데 실제로 반영돼 남은 수가 줄어도 같은 키로 다시 보낼 수 있어야 명령이 끝남)
export function canSend(form) {
  if (!form || form.sending) return false;
  if (form.confirm && form.confirm.check && !form.checked) return false;
  if (form.kind === "manual_ship" && !form.pode) return false;   // Pode를 골라야 보냄
  if (form.missing && !form.locked && !form.missing.valid) return false;
  return true;
}

// 확인 창 보내기 본문. d = 열린 창({key, target, kind, sent}), form = {missing(markMissingForm 결과 · 수량 창만)}.
// d.sent(처음 보낼 때 저장한 값)가 있으면 그대로 돌려준다: 같은 키로 다시 보낼 때 본문을 지금 상태로 다시 만들지 않음.
// 처음이면 {body, sentMissing(보낸 뒤 기대하는 못 담음 수, [보충 불가]만), preview("보낸 뒤" 글)}을 만든다
export function sendPayload(s, d, form, accountId) {
  if (d.sent) return d.sent;
  const body = { account_id: accountId, [d.target === "trip" ? "trip_id" : "robot_id"]: d.key, via: "button" };
  if (d.kind === "manual_ship") {   // 대상은 카드 키(arm_ship)가 아니라 고른 Pode
    body.robot_id = form.pode;
    return { body, sentMissing: null, preview: "", variant: { pode: form.pode, tripId: manualShipForm(s, form.pode).tripId } };
  }
  if (d.kind === "reinstate_empty" || d.kind === "reinstate_none") {   // [다시 투입]: 바구니 상태를 본문에 실음
    body.basket = d.kind === "reinstate_empty" ? "EMPTY" : "NONE";
    return { body, sentMissing: null, preview: "" };
  }
  if (d.kind !== "mark_missing") return { body, sentMissing: null, preview: "" };
  body.mark_missing = form.missing.items;
  return { body, sentMissing: missingTarget(s.trips[d.key], form.missing.items), preview: form.missing.preview };
}

// ---- 재고 반출 창 (C-03 설계 4-5 · 10장 R4, PR ②) ----
const TERMINAL_TRIP = ["SHIPPED", "PARTIAL", "CANCELLED"];
const REASON_VALUES = OUTBOUND_REASONS.map(r => r.value);

// [보충 불가]를 보낼 때: 보낸 뒤 기대하는 qty_missing = 보낼 때의 qty_missing + 뺀 수. items = 본문 mark_missing.
// 뺀 수는 더하는 값(markMissingForm의 범위가 남은 수)이라 앞서 뺀 수가 있으면 그만큼 높게 기다린다
export function missingTarget(trip, items) {
  const now = (pid) => (((trip && trip.items) || []).find(it => it.product_id === pid) || {}).qty_missing || 0;
  return Object.fromEntries((items || []).map(it => [it.product_id, now(it.product_id) + it.qty]));
}

// prev → next 사이에 받아들여진(done) [보충 불가] 명령: 반출 창을 열 것 [{tripId, sentMissing}].
// command_result로 오든 30초 확인(GET)으로 오든 같다. 거절 · [담기 재개]는 열지 않음
export function outboundToOpen(prev, next) {
  const out = [];
  for (const [key, c] of Object.entries(next.commands)) {
    if (c.phase !== "done" || c.variant !== "mark_missing" || !c.sentMissing) continue;
    const p = prev.commands[key];
    if (p && p.requestId === c.requestId && p.phase === "done") continue;
    out.push({ tripId: key, sentMissing: c.sentMissing });
  }
  return out;
}

// R4: 명령 결과와 운반 건 보고는 따로 오므로, 그 운반 건의 qty_missing이 기대한 수에 닿았거나 운반 건이
// 끝 상태일 때만 등록을 켠다. 재고 줄에서 연 창(tripId null)은 기다릴 것이 없음. 모르는 운반 건은 기다림
export function outboundReady(s, tripId, sentMissing) {
  if (!tripId) return true;
  const t = s.trips[tripId];
  if (!t) return false;
  if (TERMINAL_TRIP.includes(t.status)) return true;
  return Object.entries(sentMissing || {}).every(([pid, want]) => {
    const it = (t.items || []).find(x => x.product_id === Number(pid));
    return !!it && (it.qty_missing || 0) >= want;
  });
}

// 뺄 수 칸 값 → 수. 빈 칸 · 없음은 null(무효)
function qtyOf(v) {
  if (v === undefined || v === null || (typeof v === "string" && v.trim() === "")) return null;
  return Number(v);
}

// 반출 창. o = {tripId(null = 재고 줄에서 엶), sentMissing, products(줄마다 상품 id, 없으면 sentMissing의 상품 ·
//   재고 줄이면 고르는 줄 하나), inputs([{productId(고르는 줄만), qty, reason}]), note, available({상품 id: 다시 읽은 가용}),
//   done([줄 등록됨]), locked([같은 키로 다시 보낼 줄: 망 오류 · 503 · 5xx 뒤 잠김]), waitedMs(창을 연 뒤 지난 시간),
//   readFailed(가용 다시 읽기 실패)}
// 돌려줌: rows, choices(고르는 줄의 상품 목록), lines(창 글), ready(R4), needRead([다시 읽을 상품 id]),
//   reread([다시 읽기] 보임), status(기다림 글, 없으면 ""), noteMissing, valid([반출 등록] 켜짐: 채운 줄 1개 이상 · 채운 줄 모두 맞음), items(보낼 줄 = 채운 줄만)
export function outboundForm(s, o = {}) {
  const tripId = o.tripId || null;
  const inputs = o.inputs || [];
  const available = o.available || {};
  const note = (o.note || "").trim();
  const ids = o.products || (tripId ? Object.keys(o.sentMissing || {}).map(Number).sort((a, b) => a - b) : [null]);
  const rows = ids.map((id, i) => {
    const inp = inputs[i] || {};
    const pick = id === null;
    const productId = pick ? (inp.productId == null || inp.productId === "" ? null : Number(inp.productId)) : id;
    const p = productId === null ? null : s.products.find(x => x.product_id === productId);
    const stockQty = p ? p.stock_qty : null;
    const fresh = productId !== null && Object.hasOwn(available, productId);
    const avail = fresh ? available[productId] : p ? (p.available_qty != null ? p.available_qty : p.stock_qty) : null;
    const value = qtyOf(inp.qty);
    const reason = inp.reason || REASON_VALUES[0];
    // 잠긴 줄은 가용 상한을 보지 않는다: 첫 요청이 커밋됐으면 가용이 그만큼 줄어 있어도 같은 키로 처음 결과를
    // 받아야 하고, 커밋되지 않았으면 서버가 다시 판단한다(칸이 잠겨 고칠 수도 없음)
    const locked = !!(o.locked || [])[i];
    const qtyOk = avail !== null && Number.isInteger(value) && value >= 1 && (locked || value <= avail);
    const reasonOk = REASON_VALUES.includes(reason) && (reason !== "OTHER" || note !== "");
    return { productId, pick, name: productId === null ? "" : productName(p || { product_id: productId }),
      stockQty, held: stockQty !== null && avail !== null ? Math.max(0, stockQty - avail) : null, available: avail,
      value, reason, fresh, done: !!(o.done || [])[i], locked, skip: !(o.done || [])[i] && value === null,
      ok: !!p && qtyOk && reasonOk };
  });
  const ready = outboundReady(s, tripId, o.sentMissing);
  // 빈 칸 = 그 줄은 빼지 않음(건너뜀, 사용자 결정 2026-12-09). 채운 줄만 검사하고 보냄. 0 · 음수 · 정수 아님은 채운 줄이라 무효
  const pending = rows.filter(r => !r.done && !r.skip);
  // 서버에서 가용을 다시 읽어야 등록을 켠다. [보충 불가]에서 연 창은 R4가 된 뒤, 재고 줄 창은 상품을 고른 뒤
  const needRead = ready ? pending.filter(r => r.productId !== null && !r.fresh).map(r => r.productId) : [];
  const slow = !ready && (o.waitedMs || 0) >= OUTBOUND_WAIT_MS;
  const readFailed = ready && !!o.readFailed;
  const status = !ready ? (slow ? OUTBOUND_TEXT.slow : OUTBOUND_TEXT.waiting)
    : readFailed ? OUTBOUND_TEXT.readFail : needRead.length ? OUTBOUND_TEXT.reading : "";
  return {
    rows, lines: tripId ? [OUTBOUND_TEXT.missing, OUTBOUND_TEXT.skip, OUTBOUND_TEXT.held] : [OUTBOUND_TEXT.missing, OUTBOUND_TEXT.held],
    choices: s.products.map(p => ({ productId: p.product_id, name: productName(p) })),
    ready, needRead, reread: slow || readFailed, status,
    noteMissing: pending.some(r => r.reason === "OTHER") && note === "",
    valid: ready && pending.length > 0 && pending.every(r => r.ok) && needRead.length === 0,
    items: pending.filter(r => r.ok).map(r => ({ index: rows.indexOf(r), product_id: r.productId, qty: r.value, reason: r.reason })),
  };
}

// 반출 한 줄 답 → {done, retry, text, availableQty}. 200 = 등록됨(새 재고 · 가용). 망 오류 · 503 · 5xx는 써졌는지
// 모르므로 retry(같은 본문 · 같은 키로 다시). availableQty = 답에 실린 지금 가용(OVER_AVAILABLE의 detail 포함), 없으면 null
export function outboundResult(status, body) {
  if (status === 200 && body) {
    return { done: true, retry: false, text: OUTBOUND_TEXT.done(body.stock_qty, body.available_qty), availableQty: body.available_qty };
  }
  const retry = status === 0 || status >= 500;
  const d = body && body.detail;
  return { done: false, retry, text: outboundErrorText(status, body, retry),
    availableQty: d && d.available_qty != null ? d.available_qty : null };
}

// 줄의 Idempotency-Key. prev = 그 줄이 지난번에 쓴 {key, sig, done}. 아직 등록 안 됐고 본문이 같으면 같은 키
// (망 오류 · 503 다시 보내기는 처음 결과를 다시 받음), 본문이 바뀌었거나 이미 등록됐으면 새 키
export function outboundKey(prev, body, newKey) {
  const sig = JSON.stringify(body);
  if (prev && !prev.done && prev.sig === sig) return { key: prev.key, sig, done: false };
  return { key: newKey(), sig, done: false };
}

// ---- 열린 알림 (보기만): 최근 순, 같은 시각이면 번호 큰 것이 위 ----
const ALERT_TONE = { ERROR: "bad", WARN: "warn", INFO: "ok" };
export function alertItems(s) {
  return [...s.alerts]
    .sort((a, b) => (a.created_at < b.created_at ? 1 : a.created_at > b.created_at ? -1 : b.alert_id - a.alert_id))
    .map(a => ({ alertId: a.alert_id, title: alertCodeText(a.code), text: a.message,
      tone: Object.hasOwn(ALERT_TONE, a.level) ? ALERT_TONE[a.level] : "warn", at: a.created_at }));
}

// ---- central 표시 (모드 표시 옆). 값이 없으면 null = 숨김 ----
export function centralBadge(s) {
  if (!s.central) return null;
  const tone = Object.hasOwn(CENTRAL_TEXT, s.central) ? CENTRAL_TEXT[s.central].tone : "warn";
  return { text: centralText(s.central), tone };
}

// ---- 작업 모드 (로드맵 #9) ----
// 버튼: 지금 값이 RUN이면 [서비스 정지](확인 창 필요), PAUSE면 [작업 시작]. 값이 없으면 null = 버튼 끔. central LOST여도 켬
export function runModeButton(s) {
  if (!Object.hasOwn(RUN_MODE_BUTTON, s.runMode)) return null;
  const pause = s.runMode === "RUN";
  return { label: RUN_MODE_BUTTON[s.runMode], mode: pause ? "PAUSE" : "RUN", confirm: pause };
}

// 배지: 정지 중이면 "서비스 정지", central에 아직 못 알렸으면 "central 반영 대기"를 덧붙임. 둘 다 아니면 null
export function runModeBadge(s) {
  const paused = s.runMode === "PAUSE";
  const waiting = !!s.runMode && !s.runModeApplied;
  if (!paused && !waiting) return null;
  const text = [paused ? "서비스 정지" : null, waiting ? "central 반영 대기" : null].filter(Boolean).join(" · ");
  return { text, tone: "warn" };
}

// 누른 뒤 보낼 요청. 확인이 필요한데 사용자가 취소하면 null
export function runModeRequest(s, confirmFn) {
  const b = runModeButton(s);
  if (!b) return null;
  if (b.confirm && !confirmFn(PAUSE_CONFIRM_TEXT)) return null;
  return { mode: b.mode };
}

// 202면 본문 값으로 바꿈, 그 밖은 사람 말 오류(망 오류 · 503은 다시 누르게 안내)
const RUN_MODE_ERROR = {
  0: "서버에 닿지 못했습니다.", 503: "서버가 바쁩니다.",
  403: "관리자만 바꿀 수 있습니다.", 404: "계정을 찾지 못했습니다.", 409: "같은 요청이 다른 내용으로 이미 쓰였습니다.",
};
export function applyRunModeReply(s, status, body) {
  if (status === 202 && body && Object.hasOwn(RUN_MODE_BUTTON, body.run_mode)) {
    // WS work_state가 먼저 와서 이미 같은 값이면 그 쪽 applied를 지킨다(202 본문의 applied:false로 되돌리지 않음)
    const applied = s.runMode === body.run_mode ? s.runModeApplied : !!body.applied;
    return { ...s, runMode: body.run_mode, runModeApplied: applied, runModeError: "" };
  }
  const why = RUN_MODE_ERROR[status] || `보내지 못했습니다. (${(body && body.code) || status})`;
  return { ...s, runModeError: why };
}

// ---- 품목 글: "이름 ×수량" ----
function itemsText(s, items, qtyKey) {
  const name = (id) => {
    const p = s.products.find(x => x.product_id === id);
    return productName(p || { product_id: id });
  };
  return (items || []).map(it => `${name(it.product_id)} ×${it[qtyKey]}`).join(" · ");
}

// ---- 칸 나누기: 운반 건 기준, 주문 시각 · 운반 번호 순. 운반 건 없는 주문은 주문 상태로 카드 하나 ----
export function columns(s) {
  const rows = [];
  const withTrip = new Set();
  for (const t of Object.values(s.trips)) {
    withTrip.add(t.order_id);
    const o = s.orders[t.order_id];
    const paused = t.status === "FILLING_PAUSE";
    const statusText = adminStatusText(t.status);
    // 담기 일시 중지: 로봇이 비면 재배정 대기, 있으면 작업대 대기. 오른쪽 글은 pause 사유 · 팔 상태 모름
    const headText = !paused ? statusText : t.robot_id ? PAUSE_HEAD_TEXT.bench(t.robot_id) : PAUSE_HEAD_TEXT.reassign;
    const sideText = paused ? (pauseReasonText(t.pause_reason) || null)
      : t.status === "FILLING" && armUnknown(s, t.trip_id) ? ARM_UNKNOWN_TEXT : null;
    const placed = (t.items || []).reduce((a, it) => a + (it.qty_placed || 0), 0);
    rows.push({
      at: (o && o.created_at) || "", key: t.trip_id,
      status: t.status,
      card: { tripId: t.trip_id, status: t.status, orderId: t.order_id, statusText, robotId: t.robot_id || null, itemsText: itemsText(s, t.items, "qty_ordered"),
        holdText: t.status === "HELD" ? holdReasonText(t.hold_reason) : null,
        headText, sideText, pauseReason: paused ? t.pause_reason || null : null, placedText: paused ? `담음 ${placed}` : null },
    });
  }
  for (const o of Object.values(s.orders)) {
    if (withTrip.has(o.order_id)) continue;
    rows.push({
      at: o.created_at || "", key: o.order_id, status: o.status,
      card: { tripId: null, status: o.status, orderId: o.order_id, statusText: adminStatusText(o.status), robotId: null, itemsText: itemsText(s, o.items, "qty"), holdText: null,
        headText: adminStatusText(o.status), sideText: null, pauseReason: null, placedText: null },
    });
  }
  rows.sort((a, b) => (a.at < b.at ? -1 : a.at > b.at ? 1 : a.key < b.key ? -1 : a.key > b.key ? 1 : 0));
  const out = { action: [], progress: [], received: [], done: [] };
  for (const r of rows) out[adminColumn(r.status)].push(r.card);
  return out;
}

// ---- 로봇 카드: 받은 로봇을 모두 그림. 보조 줄은 운반 건 번호, 없으면 배터리 ----
export function robotCards(s) {
  return s.robots.map(r => {
    const w = robotWord(r);
    return { robotId: r.robot_id, kind: r.kind, text: w.text, tone: w.tone, sub: r.trip_id ? r.trip_id : `배터리 ${Number.isFinite(r.battery) ? Math.round(r.battery) + "%" : "—"}` };
  });
}

// ---- 재고 한 줄: DB 재고, 가용이 다르면 "(가용 n)"을 덧붙임 ----
export function stockLine(s) {
  return s.products.map(p => {
    const avail = p.available_qty != null && p.available_qty !== p.stock_qty ? ` (가용 ${p.available_qty})` : "";
    return `${productName(p)} ${p.stock_qty}${avail}`;
  }).join(" · ");
}
