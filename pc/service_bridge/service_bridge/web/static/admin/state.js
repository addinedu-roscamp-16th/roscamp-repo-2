// ---- 관리자 화면 상태 계산 (순수 함수: 받은 상태를 고치지 않음) ----
import { adminStatusText, adminColumn, robotWord, productName, centralText, CENTRAL_TEXT, commandText, COMMAND_LABEL, RUN_MODE_BUTTON, PAUSE_CONFIRM_TEXT, holdReasonText, alertCodeText } from "../common/words.js";

// ---- 처음 상태 ----
export const COMMAND_WAIT_MS = 30000;               // 이 시간 뒤에도 waiting이면 GET으로 한 번 확인
export const FAULT_RESOLVED_ARMS = ["arm_left", "arm_right"]; // fleet fault_resolved가 받는 대상(contract.yaml)
const COMMAND_OF = { trip: "force_partial", robot: "fault_resolved" };

export function initialState() {
  // commands: key(trip_id · robot_id) → {requestId, command, phase, reason}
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

export function startCommand(s, key, command, requestId) {
  return { ...s, commands: { ...s.commands, [key]: { requestId, command, phase: "sending", reason: "" } } };
}

// sending일 때만 바꾼다(결과 사건이 202보다 먼저 왔으면 그 결과를 지킴).
// 202면 waiting, 그 밖은 error(사유 = 서버 code, 없으면 상태 번호). 망 오류(0) · 503은 같은 키로 다시 보낼 수 있다(retry)
export function applyCommandReply(s, key, status, body) {
  const c = s.commands[key];
  if (!c || c.phase !== "sending") return s;
  if (status === 202) return setCommand(s, key, { phase: "waiting", reason: "", retry: false });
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

function finalPhase(result, reason) {
  if (result === "ACCEPTED") return { phase: "done", reason: "" };
  if (result === "REJECTED") return { phase: "rejected", reason: reason || "" };
  if (result === "UNCONFIRMED" || result === "TIMEOUT") return { phase: "unknown", reason: "" };
  return null;
}

function applyCommandResult(s, d) {
  const key = Object.keys(s.commands).find(k => s.commands[k].requestId === d.request_id);
  const p = key !== undefined && finalPhase(d.result, d.reason);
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

// kind "trip"(status = 운반 건 상태) · "robot"(status = fsm_state). text는 show와 무관하게 항목이 있으면 낸다
export function commandView(s, key, kind, status) {
  const command = COMMAND_OF[kind];
  const show = kind === "trip" ? status === "HELD" : FAULT_RESOLVED_ARMS.includes(key) && status === "ERROR";
  const c = s.commands[key];
  return {
    show, command, label: COMMAND_LABEL[command],
    enabled: !(c && (c.phase === "sending" || c.phase === "waiting")),
    text: c ? commandText(c) : null,
  };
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
    rows.push({
      at: (o && o.created_at) || "", key: t.trip_id,
      status: t.status,
      card: { tripId: t.trip_id, status: t.status, orderId: t.order_id, statusText: adminStatusText(t.status), robotId: t.robot_id || null, itemsText: itemsText(s, t.items, "qty_ordered"),
        holdText: t.status === "HELD" ? holdReasonText(t.hold_reason) : null },
    });
  }
  for (const o of Object.values(s.orders)) {
    if (withTrip.has(o.order_id)) continue;
    rows.push({
      at: o.created_at || "", key: o.order_id, status: o.status,
      card: { tripId: null, status: o.status, orderId: o.order_id, statusText: adminStatusText(o.status), robotId: null, itemsText: itemsText(s, o.items, "qty"), holdText: null },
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
    return { robotId: r.robot_id, text: w.text, tone: w.tone, sub: r.trip_id ? r.trip_id : `배터리 ${Number.isFinite(r.battery) ? Math.round(r.battery) + "%" : "—"}` };
  });
}

// ---- 재고 한 줄 ----
export function stockLine(s) {
  return s.products.map(p => `${productName(p)} ${p.stock_qty}`).join(" · ");
}
