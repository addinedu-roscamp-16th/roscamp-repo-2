// ---- 관리자 화면 상태 계산 (순수 함수: 받은 상태를 고치지 않음) ----
import { adminStatusText, adminColumn, manualShipText, robotWord, productName, centralText, CENTRAL_TEXT, commandText, rejectGuideText, COMMAND_TEXT, COMMAND_LABEL, RUN_MODE_BUTTON, PAUSE_CONFIRM_TEXT, holdReasonText, alertCodeText, alertBodyText, alertTimeText, LEDGER_TYPE_TEXT, LEDGER_REASON_TEXT, LEDGER_TEXT,
  CONFIRM_TEXT, REINSTATE_HOLD_LINE, REINSTATE_HOLD_NOTE, MARK_MISSING_LABEL, RESUME_FILL_TEXT, MARK_MISSING_TEXT, PAUSE_HEAD_TEXT, ARM_UNKNOWN_TEXT, pauseReasonText,
  OUTBOUND_REASONS, OUTBOUND_TEXT, outboundErrorText, INBOUND_REASONS, INBOUND_TEXT, inboundErrorText,
  SWITCH_BUTTON_LABEL, SWITCH_MODE_NAME, SWITCH_CONFIRM_TEXT, TEST_BANNER_TEXT, SWITCH_MISSING_TEXT, SWITCH_PHASE_TEXT,
  SWITCH_PHASE_OTHER_TEXT, SWITCH_CANCEL_ERROR_TEXT, SWITCH_CANCEL_CONFIRM_TEXT, SWITCHING_TEXT, SWITCH_ERROR_TEXT, SWITCH_UNAVAILABLE_TEXT,
  ABORT_STATEMENT, ABORT_ERROR_TEXT, ABORT_REJECT_TEXT,
  FORCE_KEYS, forceValueText, TEST_BUTTON_LABEL, TEST_REJECT_TEXT, TEST_ROBOT_REASON_TEXT, TEST_ERROR_TEXT, TEST_FORM_ERROR,
  TEST_SCREEN_TEXT, forceKeyText, commandRejectText, CONFIRM_CLEAR_UNKNOWN, zoneText, parseHolds, parseKeeps, CONFIRM_CLEAR_COMM_LOST, ESTOP_TEXT, FSM_TEXT, RL_PLACE_LABEL, FOCUS_TEXT, robotName } from "../common/words.js";

// ---- 처음 상태 ----
export const COMMAND_WAIT_MS = 30000;               // 이 시간 뒤에도 waiting이면 GET으로 한 번 확인
export const COMMAND_SLOW_MS = 5000;                // 보내기 시작 뒤 이 시간에도 결과가 없으면 응답 늦음 안내(C-2)
export const OUTBOUND_WAIT_MS = 30000;              // 반출 창이 뺀 수 반영을 이만큼 기다려도 안 되면 [다시 읽기]
export const FAULT_RESOLVED_ARMS = ["arm_left", "arm_right"]; // 로봇 관제 fault_resolved가 받는 대상(contract.yaml)
export const MANUAL_SHIP_ARM = "arm_ship";          // [수동 출고 완료]가 붙는 출고 팔 카드 키(명령 칸 키 · 본문 대상은 고른 Pode)

export function initialState() {
  // commands: key(trip_id · robot_id) → {requestId, command, variant, phase, reason, sentMissing}
  // variant: 같은 명령의 다른 버튼("mark_missing" = [보충 불가]), 없으면 null
  // sentMissing: [보충 불가]가 보낸 뒤 기대하는 qty_missing {상품 id: 수}(missingTarget), 없으면 null
  // phase: sending · waiting · accepted · done · rejected · unknown · error
  // role: 역할 읽기 값(ADMIN · DEV, 모르면 null). switch: work_state.switch(전환이 없으면 null).
  // switchError: 전환 버튼 보내기 실패 글
  return { orders: {}, trips: {}, robots: [], mode: null, central: null, products: [], commands: {}, alerts: [],
    runMode: null, runModeApplied: false, runModeError: "", runModeRetry: false, close: null, closeCounts: [], closeCountsFor: null,
    role: null, switch: null, switchError: "",
    // estop: work_state.estop 그대로({active: true|false|null, source, stamp}), 스냅샷 전 null. estopUrl: 비상정지 장치 주소 글.
    // estopNotice: 해제를 본 뒤 [작업 시작] 전까지 보이는 안내
    // estopPress: 마지막 [비상정지] 누름 {seq, result({text, tone} · 답 전 null)}, 정지 값이 바뀌면 null.
    // estopPressSeq: 누름 차례 번호(늘기만 함, 늦게 온 앞 누름의 답을 거름)
    // estopPressedStamp: 장치 준비 확인 중 이 화면에서 [비상정지]를 눌러 성공한 정지의 stamp(누른 정지로 기억, 설계 5-1 v0.2)
    // estopNoticeKind: 해제를 볼 때 직전 정지의 종류(estopKind, "device" · "stop"), 해제 알림 글을 고름(설계 5-1)
    estop: null, estopUrl: "", estopNotice: false, estopNoticeKind: null, estopPress: null, estopPressSeq: 0, estopPressedStamp: null };
}

// work_state 칸에서 비상정지 세 칸을 읽음. estop 칸이 없으면 지난 값(마감 · 전환 알림이 판을 "모름"으로 뒤집지 않음).
// 정지 값이 바뀌면 누름 결과 글을 지우고, 낡은 해제 결과 칸도 지움(staleRelease)
function estopOfMsg(s, ws, d, runMode) {
  const w = ws || {};
  const estop = Object.hasOwn(w, "estop") ? w.estop : s.estop;
  const estopUrl = typeof d.estop_url === "string" ? d.estop_url : s.estopUrl;
  let estopNotice = s.estopNotice;
  let estopNoticeKind = s.estopNoticeKind;
  if (estop && estop.active === true) estopNotice = false;                              // 새 정지: 지난 해제 안내를 지움
  else if (s.estop && s.estop.active === true && estop && estop.active === false) {     // 해제를 본 때만
    estopNotice = true;
    estopNoticeKind = estopKind(s.estop, s.estopPressedStamp);                           // 바뀌기 전 값으로 고름(어느 화면이 풀었든)
  }
  if (runMode === "RUN") estopNotice = false;
  if (!estopNotice) estopNoticeKind = null;
  const estopPress = estopValueChanged(s.estop, estop) ? null : s.estopPress;
  // 기억한 누른 정지: 해제되거나 다른 stamp가 오면 지움
  const keep = !!s.estopPressedStamp && !!estop && estop.active !== false && sameStamp(estop.stamp, s.estopPressedStamp);
  const estopPressedStamp = keep ? s.estopPressedStamp : null;
  let commands = s.commands;
  if (staleRelease(s.commands[ESTOP_KEY], s.estop, estop, runMode)) {
    commands = { ...s.commands };
    delete commands[ESTOP_KEY];
  }
  return { estop, estopUrl, estopNotice, estopNoticeKind, estopPress, estopPressSeq: s.estopPressSeq, estopPressedStamp, commands };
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

// 마감이 진행 중에서 끝남(확정 · 취소)으로 바뀌면 작업 모드 낡은 오류를 비움
function clearedRunModeError(prevClose, nextClose, err) {
  const wasOpen = !!prevClose && OPEN_PHASES.includes(prevClose.phase);
  const ended = !!nextClose && (nextClose.phase === "CONFIRMED" || nextClose.phase === "CANCELLED");
  return wasOpen && ended ? "" : err;
}

// 정지 값이 해제로 바뀌면 [작업 시작]의 409 ESTOP 글(비상정지 중 · 모름 · 장치 준비)만 비움. 다른 오류는 그대로
const ESTOP_RUN_ERRORS = [ESTOP_TEXT.runBlocked, ESTOP_TEXT.runUnknown, ESTOP_TEXT.deviceRunBlocked];
function clearedEstopRunError(prevEstop, nextEstop, err) {
  const released = !!nextEstop && nextEstop.active === false && estopValueChanged(prevEstop, nextEstop);
  return released && ESTOP_RUN_ERRORS.includes(err) ? "" : err;
}

// 전환이 있음 ↔ 없음으로 바뀌면 전환 버튼의 낡은 오류를 비우고, 전환이 끝나면 작업 모드의 낡은 오류
// (409 MODE_SWITCHING 글)도 비움
function switchChanged(s, nextSwitch, runModeError) {
  const toggled = !!s.switch !== !!nextSwitch;
  return { switch: nextSwitch, switchError: toggled ? "" : s.switchError,
    runModeError: !!s.switch && !nextSwitch ? "" : runModeError };
}

const byId = (list, key) => Object.fromEntries((list || []).map(x => [x[key], x]));

// ---- 서버 메시지 반영 ----
export function applyMessage(s, msg, opts = {}) {
  const d = msg.data || {};
  switch (msg.type) {
    case "snapshot": {
      const snap = {
        commands: s.commands,   // 다시 연결돼도 기다리던 명령 표시는 남김
        orders: byId(d.orders, "order_id"), trips: byId(d.trips, "trip_id"),
        robots: opts.keepRobots ? s.robots : (d.robots || []), mode: d.work_state ? d.work_state.system_mode : null,
        central: (d.work_state && d.work_state.central) || null,
        products: (d.stock && d.stock.items) || [], alerts: d.alerts || [],
        ...runModeOf(s, d.work_state),
        ...estopOfMsg(s, d.work_state, d, runModeOf(s, d.work_state).runMode),
        close: (d.work_state && d.work_state.close) || null, closeCounts: d.close_counts || [],
        closeCountsFor: (d.work_state && d.work_state.close && d.work_state.close.close_id) ?? null,   // close_counts가 어느 마감의 것인지(스냅샷에서만 바뀜)
        // 역할은 WS 스냅샷에 없음(관리자 WS는 계정을 보지 않음): 읽어 둔 값. 계정을 붙인 REST 스냅샷이면 그 값
        role: d.role != null ? roleOf(d.role) : s.role,   // 계정 없는 다시 읽기는 role null: 읽어 둔 값을 지킴(404면 readRole이 지움)
      };
      const sw = switchChanged(s, (d.work_state && d.work_state.switch) || null,
        clearedRunModeError(s.close, snap.close, clearedEstopRunError(s.estop, snap.estop, snap.runModeError)));
      return { ...snap, ...sw };
    }
    case "work_state": {  // central 상태 · 작업 모드 · 마감 · 운영 모드 · 전환 상태가 바뀔 때 브리지가 다시 보냄
      const close = Object.hasOwn(d, "close") ? d.close : s.close;
      const m = runModeOf(s, d);
      const e = estopOfMsg(s, d, {}, m.runMode);
      const sw = switchChanged(s, Object.hasOwn(d, "switch") ? d.switch : s.switch,
        clearedRunModeError(s.close, close, clearedEstopRunError(s.estop, e.estop, m.runModeError)));
      return { ...s, mode: d.system_mode || s.mode, central: d.central || null, ...m, ...e, close, ...sw };
    }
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

// startedAt: 보내기 시작한 때(늦음 타이머가 자기 시작인지 가림), slow: 5초가 지나도 결과가 없음(C-2)
export function startCommand(s, key, command, requestId, variant = null, sentMissing = null, now = Date.now()) {
  return { ...s, commands: { ...s.commands, [key]: { requestId, command, variant: variant || null, phase: "sending", reason: "",
    sentMissing: sentMissing || null, startedAt: now, slow: false } } };
}

// ---- 응답 늦음 안내 (C-2, 설계 4-4) ----
const inFlight = (c) => !!c && (c.phase === "sending" || c.phase === "waiting");

// 늦음 타이머가 울림: 그 시작(요청 번호 · 시작 때)의 명령이 아직 결과 전일 때만 slow. 그 밖에는 s 그대로
export function markCommandSlow(s, key, requestId, startedAt) {
  const c = s.commands[key];
  if (!inFlight(c) || c.requestId !== requestId || c.startedAt !== startedAt) return s;
  return setCommand(s, key, { slow: true });
}

// 열린 확인 창의 늦음 글. 칸 병합으로 끝난 칸에도 slow가 남을 수 있어(결과가 202보다 먼저 옴) 단계를 꼭 봄
export function dialogSlowText(s, key, requestId) {
  const c = s.commands[key];
  return inFlight(c) && c.requestId === requestId && c.slow === true ? COMMAND_TEXT.slow : null;
}

// startCommand 바로 뒤에 불러, 202를 기다리기 전에 늦음 타이머를 걸고 post를 한 번 부름(그 약속을 그대로 돌려줌).
// 30초 확인 타이머(COMMAND_WAIT_MS)와 따로 돎. clock은 시험이 가짜 시계를 넣는 자리
export function sendWithSlowMark({ get, key, requestId, post, onSlow, clock = globalThis }) {
  const { startedAt } = get().commands[key];
  clock.setTimeout(() => onSlow(markCommandSlow(get(), key, requestId, startedAt)), COMMAND_SLOW_MS);
  return post();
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

// detail = fleet이 보낸 거절 까닭 글(TripCommand.detail). command_result 사건과 30초 확인(GET, B-07) 답에 있음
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
  const fin = finalPhase(view.final_result, view.reason, view.detail);
  if (fin) return setCommand(s, key, fin);
  if (view.result === "ACCEPTED") return setCommand(s, key, { phase: "accepted", reason: "" });
  if (view.result === "SENT") return setCommand(s, key, { phase: "unknown", reason: "" });
  return s;
}

// kind "trip"(status = 운반 건 상태) · "robot"(status = fsm_state). text는 show와 무관하게 항목이 있으면 낸다.
// 버튼이 여럿이어도 명령 칸은 키 하나(commands[key])라 하나가 보내는 중이면 모두 꺼짐.
// command · label은 첫 버튼(버튼 하나인 카드의 옛 모양)
export function commandView(s, key, kind, status) {
  const zones = kind === "robot" && confirmClearable(s, key) ? clearZones(s, key) : undefined;
  const buttons = kind === "trip" ? tripButtons(s, { tripId: key, status })
    : reinstatable(s, key) ? reinstateButtons(s, key)
    : confirmClearable(s, key) ? [{ ...button("confirm_clear"), disabled: zones === null }]
    : FAULT_RESOLVED_ARMS.includes(key) && status === "ERROR"
      ? [s.estop && s.estop.active === true ? { ...button("fault_resolved"), disabled: true, note: ESTOP_TEXT.faultBlocked } : button("fault_resolved")]
    : resumable(s, key)
      ? [s.estop && s.estop.active === true ? { ...button("resume_arm"), disabled: true, note: ESTOP_TEXT.faultBlocked } : button("resume_arm")]
    // 출고 팔 카드는 상태와 상관없이 늘 [수동 출고 완료] · [RL 바구니 준비](RL 계획 2)
    : key === MANUAL_SHIP_ARM ? [button("manual_ship"), button("rl_basket_ready")] : [];
  const c = s.commands[key];
  return {
    show: buttons.length > 0, buttons,
    command: buttons.length ? buttons[0].command : null, label: buttons.length ? buttons[0].label : null,
    enabled: !(c && (c.phase === "sending" || c.phase === "waiting")),
    note: zones === null ? CONFIRM_CLEAR_UNKNOWN : null,
    buttonNotes: [...new Set(buttons.map(b => b.note).filter(Boolean))],   // 꺼진 버튼의 까닭(같은 글은 하나)
    text: c ? (manualShipLine(s, c) || commandText(c)) : null,
  };
}

// [복구](TT-124 설계 5-6 K-2): 그 작업대 팔의 "[복구] 기다림" 알림(ARM_RESTARTED · WARN)이 열려 있고 작업대 운반 건이
// 담는 중일 때만. 일시 정지 팔은 보이지 않음(L-01 · 12-24 취소). 지난 담기의 알림인지는 브리지가 접수 때 다시 봄(core/resume_arm.py)
export function resumable(s, key) {
  return FAULT_RESOLVED_ARMS.includes(key)
    && s.alerts.some(a => a.code === "ARM_RESTARTED" && a.level === "WARN" && a.robot_id === key)
    && Object.values(s.trips).some(t => t.status === "FILLING" && t.robot_id !== "arm_ship");
}

// [다시 투입] 두 버튼. 되살린 보류가 남으면 fleet이 거절하므로 둘 다 끄고 까닭 한 줄(C-1)
function reinstateButtons(s, key) {
  const blocked = reinstateBlockedByHold(s, key);
  return ["reinstate_empty", "reinstate_none"].map(k => blocked ? { ...button(k), disabled: true, note: REINSTATE_HOLD_NOTE } : button(k));
}

// [운행 복귀 확인] 대상: 오류(ERROR)로 격리됐거나 통신이 끊긴(COMM_LOST) Pode (서비스 제외 · 바구니 확인 대기는 위 reinstatable이 먼저)
function confirmClearable(s, key) {
  const r = s.robots.find(x => x.robot_id === key);
  return !!r && r.kind === "POD" && (r.fault === "ERROR" || r.fault === "COMM_LOST");
}

// 그 Pode의 가장 늦은 열린 격리 알림(ROBOT_ISOLATED)이 쥔 구역 목록. 알림이 없거나 글을 못 읽으면 null
export function isolationZones(s, robotId) {
  const last = lastAlert(s, "ROBOT_ISOLATED", robotId);
  return last ? parseHolds(last.message) : null;
}
// [운행 복귀 확인]으로 풀 구역: 그 Pode의 fault에 맞는 알림에서 읽음 (설계 5-5). 대상이 아니거나 못 읽으면 null
export function clearZones(s, robotId) {
  const fault = s.robots.find(x => x.robot_id === robotId)?.fault;
  if (fault === "ERROR") return isolationZones(s, robotId);
  if (fault !== "COMM_LOST") return null;
  const last = lastAlert(s, "COMM_LOST", robotId);
  return last ? parseKeeps(last.message) : null;
}
function lastAlert(s, code, robotId) {
  const list = s.alerts.filter(a => a.code === code && a.robot_id === robotId);
  if (!list.length) return null;
  return list.reduce((a, b) => (b.created_at > a.created_at || (b.created_at === a.created_at && b.alert_id > a.alert_id)) ? b : a);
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
  if (!t || t.status !== "HELD" || !(t.revived || t.hold_reason === "ROBOT_FAULT" || t.hold_reason === "ESTOP")) return null;
  const placed = (t.items || []).reduce((a, it) => a + (it.qty_placed || 0), 0);
  // 운반 중이던 건은 담은 수로 가름(0이면 주문 코어가 출고를 거절하고 되돌림만 받음). core/hold_buttons.py와 같음
  if (t.held_from === "TRANSPORTING") return placed ? ["force_ship"] : ["requeue_trip"];
  const out = [];
  // 비상정지 보류는 치움 · 격리와 같은 줄(5-2), 담은 수는 확정 placed: 0이면 [강제 출고 처리]를 보이지 않음(Q6)
  if (t.hold_reason === "ROBOT_FAULT" || (t.hold_reason === "ESTOP" && placed)) out.push("force_ship");
  out.push(placed === 0 ? "requeue_trip" : "force_partial");
  return out;
}

// card: columns()의 카드(tripId · status만 봄). HELD · 팔 상태 모름 FILLING → [일부 출고 강제 처리],
// FILLING_PAUSE → [담기 재개] · [보충 불가], 그 밖은 없음
export function tripButtons(s, card) {
  if (!card || !card.tripId) return [];
  // RL 운반 건 보류는 [접수됨으로 되돌림]만(RL 계획 판단 5: holdButtons · 사례 파일은 그대로, 화면만의 갈래)
  if (card.status === "HELD" && isRlTrip(s.trips[card.tripId], s.products)) return [button("requeue_trip")];
  if (card.status === "HELD") {
    const names = holdButtons(s.trips[card.tripId]);
    // 떨어진 보류의 force_partial은 창 글이 다르다(detached_partial). 로봇에 묶인 보류는 지금 그대로
    return names ? names.map(n => button(n === "force_partial" ? "detached_partial" : n)) : [button("force_partial")];
  }
  if (card.status === "FILLING_PAUSE") return [button("resume_fill"), button("mark_missing")];
  if (card.status === "FILLING" && armUnknown(s, card.tripId)) return [button("force_partial")];
  return [];
}

// RL 운반 건(출고 팔이 RL 적재대에서 싣는 건): 상품이 있고 모두 RL 상품(handling STAND_LOAD).
// products = 받은 상품 목록(상품 구분은 상품 쪽에만 있음). 버튼 · 카드 · 확인 창이 이 함수 하나를 쓴다
export function isRlTrip(t, products = []) {
  const items = (t && t.items) || [];
  const handlingOf = (id) => { const p = products.find(x => x.product_id === id); return p && p.handling; };
  return items.length > 0 && items.every(it => handlingOf(it.product_id) === "STAND_LOAD");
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

// 확인 창 d({key, kind, target, requestId, sent})에서 보내기 직전에 막을지(C-1). 창을 연 뒤 보류가 생기면
// 카드 버튼만 꺼지고 창은 열려 있으므로 다시 본다. 건너뛰는 것은 이 창이 이미 보낸 요청(같은 요청 번호)의
// 재전송뿐이다. commandRetry는 칸의 단계만 보므로, 그것만 보면 이전 창의 망 오류가 새 창의 처음 보내기를 통과시킨다
export function reinstateSendBlocked(s, d) {
  if (!d || (d.kind !== "reinstate_empty" && d.kind !== "reinstate_none")) return false;
  if (!reinstateBlockedByHold(s, d.key)) return false;
  const c = s.commands[d.key];
  const resend = !!d.sent && !!c && c.requestId === d.requestId;
  return !resend;
}

// holdBlocked: [다시 투입] 창에서만 쓰는 뜻(보류 건 안내 줄을 덧붙임).
// RL 운반 건 카드(card.rl)의 requeue_trip · resume_fill · mark_missing은 RL 창 글(rl_*)을 고른다(명령 이름은 같음)
export function confirmOf(kind, card, holdBlocked = false) {
  if (card && card.rl && (kind === "requeue_trip" || kind === "resume_fill" || kind === "mark_missing")) {
    const r = CONFIRM_TEXT[`rl_${kind}`];
    return { lines: [...r.lines], check: r.check };
  }
  if (kind === "resume_fill") {
    const lines = [RESUME_FILL_TEXT.base];
    if (card && !card.robotId) lines.push(RESUME_FILL_TEXT.reassign);
    if (card && card.pauseReason === "ARM_FAULT") lines.push(RESUME_FILL_TEXT.armFault);
    return { lines, check: null };
  }
  if (kind === "mark_missing") return { lines: [...MARK_MISSING_TEXT.lines], check: null };
  if (kind === "confirm_clear") {   // card = {pode, zones, fault}
    const { pode, zones, fault } = card;
    const lines = [zones.length ? `${pode} · 쥔 구역: ${zoneText(zones)}. 현장에서 이 구역이 비었는지 확인하세요. 확인하면 다른 Pode가 이 구역을 지나갑니다.`
      : `${pode} · 쥔 구역 없음. 운행에서 빼고 [다시 투입]을 기다립니다.`];
    if (fault === "COMM_LOST") lines.push(CONFIRM_CLEAR_COMM_LOST);
    return { lines, check: null };
  }
  const c = CONFIRM_TEXT[kind];
  if (c && (kind === "force_ship" || kind === "requeue_trip") && card && card.holdReason === "ESTOP" && card.placed === 0) {
    return { lines: [...c.lines, ESTOP_TEXT.emptyBasket], check: c.check || null };
  }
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
  if (d.kind === "confirm_clear") {   // [운행 복귀 확인]: 쥔 구역 목록을 본문에 실음
    const { account_id, robot_id, via } = body;
    return { body: { account_id, robot_id, zone_ids: d.card.zones, via }, sentMissing: null, preview: "" };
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
// 반출 사유 목록. 운반 건 [보충 불가] 창에는 입력 오류가 없음(정정은 재고 줄에서만, TT-126)
export function outboundReasons(tripId) {
  return tripId ? OUTBOUND_REASONS.filter(r => r.value !== "INPUT_ERROR") : OUTBOUND_REASONS;
}

// 바로잡을 입고 기록 한 줄: "12-23 14:05 · 정기 입고 · 5개"(보는 PC의 지역 시각). 모르는 사유는 코드를 보이지 않음
export function recordLabel(rec) {
  const d = new Date(rec.created_at);
  const two = (n) => String(n).padStart(2, "0");
  const at = `${two(d.getMonth() + 1)}-${two(d.getDate())} ${two(d.getHours())}:${two(d.getMinutes())}`;
  const reason = INBOUND_REASONS.find(r => r.value === rec.reason);
  return `${at} · ${reason ? reason.label : INBOUND_TEXT.otherRecord} · ${INBOUND_TEXT.count(rec.change_qty)}`;
}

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
//   readFailed(가용 다시 읽기 실패), correctable({상품 id: 정정할 수 있는 입고 기록 목록 · null = 읽는 중}),
//   recordsFailed(그 목록 읽기 실패)}. 입력 오류 줄은 inputs[i].correctsLedgerId로 기록을 고르고 수는 그 기록의 수
// 돌려줌: rows, choices(고르는 줄의 상품 목록), lines(창 글), ready(R4), needRead([다시 읽을 상품 id]),
//   needRecords([정정 목록을 읽을 상품 id]), overHeld(정정할 수가 가용보다 큼),
//   reread([다시 읽기] 보임), status(기다림 글, 없으면 ""), noteMissing, valid([반출 등록] 켜짐: 채운 줄 1개 이상 · 채운 줄 모두 맞음), items(보낼 줄 = 채운 줄만)
export function outboundForm(s, o = {}) {
  const tripId = o.tripId || null;
  const inputs = o.inputs || [];
  const available = o.available || {};
  const note = (o.note || "").trim();
  const correctable = o.correctable || {};
  const reasonValues = outboundReasons(tripId).map(r => r.value);
  const ids = o.products || (tripId ? Object.keys(o.sentMissing || {}).map(Number).sort((a, b) => a - b) : [null]);
  const rows = ids.map((id, i) => {
    const inp = inputs[i] || {};
    const pick = id === null;
    const productId = pick ? (inp.productId == null || inp.productId === "" ? null : Number(inp.productId)) : id;
    const p = productId === null ? null : s.products.find(x => x.product_id === productId);
    const stockQty = p ? p.stock_qty : null;
    const fresh = productId !== null && Object.hasOwn(available, productId);
    const avail = fresh ? available[productId] : p ? (p.available_qty != null ? p.available_qty : p.stock_qty) : null;
    const reason = inp.reason || reasonValues[0];
    // 잠긴 줄은 가용 상한을 보지 않는다: 첫 요청이 커밋됐으면 가용이 그만큼 줄어 있어도 같은 키로 처음 결과를
    // 받아야 하고, 커밋되지 않았으면 서버가 다시 판단한다(칸이 잠겨 고칠 수도 없음)
    const locked = !!(o.locked || [])[i];
    const done = !!(o.done || [])[i];
    // 입력 오류 줄: 수는 고른 입고 기록의 수. 잠긴 줄은 목록을 다시 보지 않고 처음 고른 번호 · 수를 그대로 씀
    // (첫 정정이 커밋됐으면 목록에서 그 기록이 빠짐)
    const fix = reason === "INPUT_ERROR" && reasonValues.includes(reason);
    const records = fix && productId !== null ? correctable[productId] : undefined;
    const picked = (records || []).find(x => x.ledger_id === Number(inp.correctsLedgerId)) || null;
    const corrects = !fix ? null : locked || done ? Number(inp.correctsLedgerId) || null : picked ? picked.ledger_id : null;
    const value = !fix || locked || done ? qtyOf(inp.qty) : picked ? picked.change_qty : null;
    const recordsNote = !fix || locked || done || productId === null ? ""
      : !records ? (o.recordsFailed ? "" : OUTBOUND_TEXT.recordsReading) : records.length ? "" : OUTBOUND_TEXT.recordsNone;
    const qtyOk = avail !== null && Number.isInteger(value) && value >= 1 && (locked || value <= avail);
    const reasonOk = reasonValues.includes(reason) && (reason !== "OTHER" || note !== "") && (!fix || corrects !== null);
    return { productId, pick, name: productId === null ? "" : productName(p || { product_id: productId }),
      stockQty, held: stockQty !== null && avail !== null ? Math.max(0, stockQty - avail) : null, available: avail,
      value, reason, fresh, done, locked, skip: !done && !fix && value === null,
      fix, corrects, records: records || null, recordsNote,
      ok: !!p && qtyOk && reasonOk };
  });
  const ready = outboundReady(s, tripId, o.sentMissing);
  // 빈 칸 = 그 줄은 빼지 않음(건너뜀, 사용자 결정 2026-12-09). 채운 줄만 검사하고 보냄. 0 · 음수 · 정수 아님은 채운 줄이라 무효
  const pending = rows.filter(r => !r.done && !r.skip);
  // 서버에서 가용을 다시 읽어야 등록을 켠다. [보충 불가]에서 연 창은 R4가 된 뒤, 재고 줄 창은 상품을 고른 뒤
  const needRead = ready ? pending.filter(r => r.productId !== null && !r.fresh).map(r => r.productId) : [];
  const slow = !ready && (o.waitedMs || 0) >= OUTBOUND_WAIT_MS;
  const readFailed = ready && !!o.readFailed;
  const recordsFailed = !!o.recordsFailed && pending.some(r => r.fix && !r.locked && !r.records);
  const needRecords = pending.filter(r => r.fix && !r.locked && r.productId !== null && correctable[r.productId] === undefined)
    .map(r => r.productId);
  const status = !ready ? (slow ? OUTBOUND_TEXT.slow : OUTBOUND_TEXT.waiting)
    : readFailed ? OUTBOUND_TEXT.readFail : recordsFailed ? OUTBOUND_TEXT.recordsFail : needRead.length ? OUTBOUND_TEXT.reading : "";
  return {
    rows, lines: tripId ? [OUTBOUND_TEXT.missing, OUTBOUND_TEXT.skip, OUTBOUND_TEXT.held] : [OUTBOUND_TEXT.missing, OUTBOUND_TEXT.held],
    choices: s.products.map(p => ({ productId: p.product_id, name: productName(p) })),
    ready, needRead, needRecords, reread: slow || readFailed || recordsFailed, status,
    overHeld: pending.some(r => r.fix && !r.locked && r.value !== null && r.available !== null && r.value > r.available),
    noteMissing: pending.some(r => r.reason === "OTHER") && note === "",
    valid: ready && pending.length > 0 && pending.every(r => r.ok) && needRead.length === 0,
    items: pending.filter(r => r.ok).map(r => ({ index: rows.indexOf(r), product_id: r.productId, qty: r.value, reason: r.reason,
      ...(r.fix ? { corrects_ledger_id: r.corrects } : {}) })),
  };
}

// 반출 한 줄 답 → {done, retry, text, availableQty}. 200 = 등록됨(새 재고 · 가용). 망 오류 · 503 · 5xx는 써졌는지
// 모르므로 retry(같은 본문 · 같은 키로 다시). availableQty = 답에 실린 지금 가용(OVER_AVAILABLE의 detail 포함), 없으면 null
export function outboundResult(status, body, reason = null) {
  if (status === 200 && body) {
    return { done: true, retry: false, text: OUTBOUND_TEXT.done(body.stock_qty, body.available_qty), availableQty: body.available_qty };
  }
  const retry = status === 0 || status >= 500;
  const d = body && body.detail;
  return { done: false, retry, text: outboundErrorText(status, body, retry, reason),
    availableQty: d && d.available_qty != null ? d.available_qty : null };
}

// 줄의 Idempotency-Key. prev = 그 줄이 지난번에 쓴 {key, sig, done}. 아직 등록 안 됐고 본문이 같으면 같은 키
// (망 오류 · 503 다시 보내기는 처음 결과를 다시 받음), 본문이 바뀌었거나 이미 등록됐으면 새 키
export function outboundKey(prev, body, newKey) {
  const sig = JSON.stringify(body);
  if (prev && !prev.done && prev.sig === sig) return { key: prev.key, sig, done: false };
  return { key: newKey(), sig, done: false };
}

// ---- 재고 입고 창 (TT-126). 키는 반출 창과 같은 outboundKey ----
const INBOUND_REASON_VALUES = INBOUND_REASONS.map(r => r.value);

export function inboundForm({ productId, qty, reason, note, sending } = {}) {
  const value = qtyOf(qty);
  const memo = (note || "").trim();
  const error = !(Number.isInteger(value) && value >= 1) ? INBOUND_TEXT.qtyNeeded
    : !INBOUND_REASON_VALUES.includes(reason) ? INBOUND_TEXT.reasonNeeded
    : reason === "OTHER" && memo === "" ? INBOUND_TEXT.noteNeeded : "";
  const ok = !error && !sending;
  return { ok, error, body: ok ? { product_id: productId, qty: value, reason, note: memo } : null };
}

// 입고 답 → {done, retry, text}. 망 오류 · 5xx는 써졌는지 모르므로 retry(같은 본문 · 같은 키로 다시)
export function inboundResult(status, body) {
  if (status === 200 && body) return { done: true, retry: false, text: INBOUND_TEXT.done(body.stock_qty) };
  return { done: false, retry: status === 0 || status >= 500, text: inboundErrorText(status, body) };
}

// 입고 창 칸 잠금. locked = 결과를 모름(inboundResult의 retry): 수량 · 사유 · 메모를 고정해 같은 본문 · 같은 키로만
// 다시 보낸다(고쳐서 새 키로 보내면 처음 것이 써진 경우 두 번 들어감). 닫기는 보내는 중에만 막음
// confirmClose: 결과를 모르는 동안(locked) 사람이 창을 닫으면 먼저 확인을 받음. 모드 전환 · 마감 시작으로 닫힐 때는 묻지 않음
export function inboundDisabled({ sending, locked } = {}) {
  return { fields: !!(sending || locked), close: !!sending, confirmClose: !sending && !!locked };
}

// 마감 요청 키. 시작 요청의 sig는 마지막으로 본 마감 번호를 담아, 그 마감이 취소 · 확정되는 등 바뀐 뒤에는
// 망 오류 · 503으로 남은 옛 키를 다시 쓰지 않게 함(옛 키를 다시 보내면 서버가 옛 마감을 되돌려 줌). 7회차 C-13 R-01
export function closeStartSig(close) { return `start:${close ? close.close_id : "none"}`; }
// prev = 지난 {sig, key, retry}. 같은 요청이 망 오류 · 503으로 끝났으면 같은 키, 그 밖은 새 키
export function closeRequestKey(prev, sig, newKey) {
  if (prev && prev.sig === sig && prev.retry) return prev;
  return { sig, key: newKey(), retry: false };
}

// ---- 열린 알림 (보기만): 최근 순, 같은 시각이면 번호 큰 것이 위 ----
const ALERT_TONE = { ERROR: "bad", WARN: "warn", INFO: "ok" };
const hasValue = (v) => v !== null && v !== undefined && v !== "";

// 알림이 가리키는 대상 버튼(로봇 → 운반 건 → 상품, 빈 값은 뺌). 상품 버튼은 withProduct일 때만
function alertTargets(a, withProduct) {
  return [["robot", a.robot_id, FOCUS_TEXT.toRobot], ["trip", a.trip_id, FOCUS_TEXT.toOrder],
    ["product", withProduct ? a.product_id : null, FOCUS_TEXT.toStock]]
    .filter(([, id]) => hasValue(id))
    .map(([kind, id, label]) => ({ kind, id, label }));
}

// 제목: 대상 이름(로봇 → 운반 건 → 상품 가운데 처음 것) · 알림 말. 상품 버튼이 없어도 상품 이름은 붙임
function alertTitle(s, a, products) {
  let name = "";
  let code = alertCodeText(a.code);
  if (hasValue(a.robot_id)) {
    const r = s.robots.find(x => x.robot_id === a.robot_id);
    name = robotName(a.robot_id, r && r.kind);
    const kindWord = name.slice(0, name.indexOf(" ") + 1);   // "Pode " · "팔 ": 코드 말 앞머리와 겹치면 뗌
    if (code.startsWith(kindWord)) code = code.slice(kindWord.length);
  } else if (hasValue(a.trip_id)) {
    name = a.trip_id;
  } else if (hasValue(a.product_id)) {
    name = productName(products.find(x => x.product_id === a.product_id) || { product_id: a.product_id });
  }
  return name ? `${name} · ${code}` : code;
}

export function alertItems(s, now = new Date(), products = s.products || [], { withProduct = false } = {}) {
  return [...s.alerts]
    .sort((a, b) => (a.created_at < b.created_at ? 1 : a.created_at > b.created_at ? -1 : b.alert_id - a.alert_id))
    .map(a => ({ alertId: a.alert_id, title: alertTitle(s, a, products), targets: alertTargets(a, withProduct), text: alertBodyText(a, products), raw: a.message,
      tone: Object.hasOwn(ALERT_TONE, a.level) ? ALERT_TONE[a.level] : "warn", at: alertTimeText(a.created_at, now) }));
}

// ---- 옮겨 갈 대상 (TT-124): 알림 · 카드의 버튼이 가는 메뉴와 카드 ----
export const FOCUS_PAGE = { robot: "robots", trip: "orders", product: "stock" };

export function focusTarget(kind, id) {
  return Object.hasOwn(FOCUS_PAGE, kind) ? { page: FOCUS_PAGE[kind], kind, id } : null;
}

// 대상이 지금 목록에 있으면 카드 키(문자열), 없으면 found: false
export function findFocus(s, target) {
  if (!target || !hasValue(target.id)) return { found: false };
  const key = String(target.id);
  const found = target.kind === "robot" ? s.robots.some(r => r.robot_id === key)
    : target.kind === "trip" ? Object.hasOwn(s.trips, key)
    : target.kind === "product" && s.products.some(p => String(p.product_id) === key);
  return found ? { found: true, key } : { found: false };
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
  const b = { label: RUN_MODE_BUTTON[s.runMode], mode: pause ? "PAUSE" : "RUN", confirm: pause };
  // [작업 시작]은 정지가 해제로 확인된 때만(서버 순서와 같음: 전환 · 마감 검사보다 먼저). [서비스 정지]는 그대로
  if (!pause && (!s.estop || s.estop.active !== false)) {
    const kind = estopKind(s.estop, s.estopPressedStamp);   // 값을 받기 전(null)은 "모름" 글
    return { ...b, disabled: true, note: kind === "device" ? ESTOP_TEXT.deviceRunBlocked : kind === "stop" ? ESTOP_TEXT.runBlocked : ESTOP_TEXT.runUnknown };
  }
  if (s.switch) return { ...b, disabled: true, note: SWITCHING_TEXT };   // 운영 모드 전환 중이면 서버도 409 MODE_SWITCHING
  return closing(s) ? { ...b, disabled: true, note: CLOSING_TEXT } : b;   // 진행 중 마감이 있으면 서버도 409 CLOSING
}

// 배지 조각(" · "로 이음): ① 작업 모드 ② 마감 ③ 비상정지. 조각이 없으면 null
export function runModeBadge(s) {
  const parts = [];
  if (s.runMode === "PAUSE") parts.push(s.runModeApplied ? "서비스 정지" : "서비스 정지 전달 중");   // ① 아직 못 알렸으면 "전달 중"
  else if (s.runMode && !s.runModeApplied) parts.push("작업 시작 전달 중");
  if (closing(s)) parts.push("마감");   // ② 진행 중 마감
  const kind = estopKind(s.estop, s.estopPressedStamp);
  const stopped = kind !== null;
  if (stopped) parts.push(kind === "device" ? "장치 준비 확인" : "비상정지");   // ③ 누른 정지만 "비상정지"
  if (!parts.length) return null;
  return { text: parts.join(" · "), tone: stopped ? "bad" : "warn" };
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
const CLOSING_TEXT = "마감 중이라 할 수 없습니다.";
export function applyRunModeReply(s, status, body) {
  if (status === 409 && body && body.code === "ESTOP") {   // 화면은 해제로 봤는데 서버는 정지: 최종 글 그대로, "다시 누르세요" 없음
    // 서버 답은 켜질 때 정지와 누른 정지를 가르지 않음: 화면이 가진 값으로 고름(설계 5-3).
    // 서버가 UNKNOWN이고 화면에 장치 준비 패널이 없으면 해제할 판이 없으니 "아직 확인하지 못해" 글
    const device = estopKind(s.estop, s.estopPressedStamp) === "device";
    const unknown = !!body.detail && body.detail.estop === "UNKNOWN";
    const text = device ? ESTOP_TEXT.deviceRunBlocked : unknown ? ESTOP_TEXT.runUnknown : ESTOP_TEXT.runBlocked;
    return { ...s, runModeError: text, runModeRetry: false };
  }
  if (status === 202 && body && Object.hasOwn(RUN_MODE_BUTTON, body.run_mode)) {
    // WS work_state가 먼저 와서 이미 같은 값이면 그 쪽 applied를 지킨다(202 본문의 applied:false로 되돌리지 않음)
    const applied = s.runMode === body.run_mode ? s.runModeApplied : !!body.applied;
    return { ...s, runMode: body.run_mode, runModeApplied: applied, runModeError: "", runModeRetry: false };
  }
  if (status === 409 && body && body.code === "CLOSING") return { ...s, runModeError: CLOSING_TEXT, runModeRetry: true };
  if (status === 409 && body && body.code === "MODE_SWITCHING") return { ...s, runModeError: SWITCHING_TEXT, runModeRetry: true };
  const why = RUN_MODE_ERROR[status] || `보내지 못했습니다. (${(body && body.code) || status})`;
  return { ...s, runModeError: why, runModeRetry: true };
}

// 버튼 옆 안내 글(화면은 그대로 그림). 버튼 안내가 먼저, 그다음 보내기 오류(다시 누를 수 있을 때만 뒤에 " 다시 누르세요."), 그다음 계정 안내
export function runModeNote(s, { gotState, accountId }) {
  const rmb = runModeButton(s);
  if (rmb && rmb.disabled) return rmb.note;
  if (s.runModeError) return s.runModeRetry ? `${s.runModeError} 다시 누르세요.` : s.runModeError;
  return gotState && accountId === null ? "주소에 ?account=번호를 붙여 주세요" : "";
}

// ---- 운영 모드 전환 (7회차 C-15 TM-01 · TM-05 · TM-06, 설계 3-4) ----
const ROLES = ["ADMIN", "DEV"];
function roleOf(role) { return ROLES.includes(role) ? role : null; }

// 역할 읽기(GET /api/snapshot?view=admin&account_id=)의 role. ADMIN · DEV가 아니면(USER · 모름) null
export function applyRole(s, role) {
  return { ...s, role: roleOf(role) };
}

// 바꿀 모드별로 버튼이 보이는 역할(설계 3-4 표). 숨김은 막는 힘이 없음: 서버 403 NOT_DEV가 그대로 막는다.
// 역할을 모르면(계정 없음 · 읽기 실패 · USER) 둘 다 숨김
const SWITCH_ROLES = { TEST: ["DEV"], NORMAL: ["ADMIN", "DEV"] };

// 위쪽 전환 버튼: 지금 모드의 반대쪽 하나. 전환 중 · 진행 중 마감이 있거나 역할이 맞지 않으면 없음
export function modeButtons(s) {
  if (s.switch || closing(s) || !Object.hasOwn(SWITCH_MODE_NAME, s.mode)) return [];
  const to = s.mode === "NORMAL" ? "TEST" : "NORMAL";
  if (!SWITCH_ROLES[to].includes(s.role)) return [];
  return [{ to, label: SWITCH_BUTTON_LABEL[to], confirmText: SWITCH_CONFIRM_TEXT[to] }];
}

// 누른 뒤 보낼 요청. 그 버튼이 지금 없거나 확인 창에서 취소하면 null
export function systemModeRequest(s, to, confirmFn) {
  const b = modeButtons(s).find(x => x.to === to);
  if (!b || !confirmFn(b.confirmText)) return null;
  return { mode: to };
}

function switchErrorText(status, body) {
  const code = body && body.code;
  if (status === 0) return SWITCH_ERROR_TEXT.NETWORK;
  if (status === 503) return SWITCH_ERROR_TEXT.BUSY;
  if (code === "MODE_SWITCHING") return SWITCHING_TEXT;
  if (code === "SWITCH_UNAVAILABLE") {
    const reason = body.detail && body.detail.reason;
    return Object.hasOwn(SWITCH_UNAVAILABLE_TEXT, reason) ? SWITCH_UNAVAILABLE_TEXT[reason] : SWITCH_UNAVAILABLE_TEXT.OTHER;
  }
  if (code && Object.hasOwn(SWITCH_ERROR_TEXT, code)) return SWITCH_ERROR_TEXT[code];
  return `${SWITCH_ERROR_TEXT.OTHER} (${code || status})`;
}

// 202면 전환 상태를 본문 값으로(WS work_state가 먼저 와서 이미 있으면 그 값을 지킴: 더 나중 단계일 수 있음),
// 그 밖은 사람 말 오류
export function applySystemModeReply(s, status, body) {
  if (status === 202 && body) return { ...s, switch: s.switch || body.switching || null, switchError: "" };
  return { ...s, switchError: switchErrorText(status, body) };
}

// [전환 취소]를 누른 뒤 보낼 요청. 전환 중 · 취소 가능(②)이고 ADMIN · DEV가 아니거나 확인 창에서 취소하면 null
export function cancelRequest(s, confirmFn) {
  const v = switchView(s);
  if (!v || !v.canCancel || !["ADMIN", "DEV"].includes(s.role)) return null;
  return confirmFn(SWITCH_CANCEL_CONFIRM_TEXT) ? {} : null;
}

// 202면 전환 비움(WS가 먼저 와도 같음), 409 둘은 사람 말, 그 밖은 전환 거절과 같은 글
export function applyCancelReply(s, status, body) {
  if (status === 202) return { ...s, switch: null, switchError: "" };
  const code = body && body.code;
  if (status === 409 && Object.hasOwn(SWITCH_CANCEL_ERROR_TEXT, code)) return { ...s, switchError: SWITCH_CANCEL_ERROR_TEXT[code] };
  return { ...s, switchError: switchErrorText(status, body) };
}

// 막는 운반 건 줄의 사유 글: 마감 칸(closeView)과 같은 식
function blockingReason(b) {
  if (!b.reason) return null;
  return b.status === "HELD" ? holdReasonText(b.reason) : pauseReasonText(b.reason);
}

// 전환 중 칸(마감 칸과 같은 모양). 전환이 없으면 null.
// stuck: ④에서 멈춤(missing ["bridge"]) = 서버를 다시 켜야 함. 모르는 빠진 쪽 이름은 내지 않음
export function switchView(s) {
  const sw = s.switch;
  if (!sw) return null;
  const name = (m) => (Object.hasOwn(SWITCH_MODE_NAME, m) ? SWITCH_MODE_NAME[m] : m);
  const missing = sw.missing || [];
  return {
    phaseText: Object.hasOwn(SWITCH_PHASE_TEXT, sw.phase) ? SWITCH_PHASE_TEXT[sw.phase] : SWITCH_PHASE_OTHER_TEXT,
    fromTo: `${name(sw.from)} → ${name(sw.to)}`,
    rows: (sw.blocking || []).map(b => ({ tripId: b.trip_id, statusText: adminStatusText(b.status), reasonText: blockingReason(b) })),
    canCancel: !!sw.cancellable,
    missingTexts: missing.filter(m => Object.hasOwn(SWITCH_MISSING_TEXT, m)).map(m => SWITCH_MISSING_TEXT[m]),
    stuck: missing.includes("bridge"),
  };
}

// ---- ②에서 남은 시험 건 [중단] (TM-03). 서버 abort_trip과 같은 확인 칸을 싣는다(tools/abort_trip.py) ----
// 줄마다 [중단]이 보이는 때: DEV이고 시험 → 정상 전환의 ②(기다리는 중)일 때만. 숨김은 막는 힘이 없음(서버가 막음)
export function abortRowsVisible(s) {
  const sw = s.switch;
  return s.role === "DEV" && !!sw && sw.from === "TEST" && sw.phase === "WAITING";
}

const ABORT_ARMS = ["arm_left", "arm_right"];
export const abortKey = (tripId) => `abort:${tripId}`;

// 그 운반 건과 이어진 팔 이름(abort_trip.py arm_names와 같음: 팔 순서대로 쉼표)
function abortArms(s, tripId) {
  const linked = s.robots.filter(r => ABORT_ARMS.includes(r.robot_id) && r.trip_id === tripId).map(r => r.robot_id);
  return ABORT_ARMS.filter(a => linked.includes(a)).join(",");
}

// 확인 창 앞 안내에 쓸 담은 수
export function abortPlaced(s, tripId) {
  const t = s.trips[tripId];
  return ((t && t.items) || []).reduce((n, i) => n + (i.qty_placed || 0), 0);
}

// form: {accountId, tripId, checked, stage, note}. 보낼 본문 또는 {error}
export function abortPayload(form, s) {
  if (!form.checked) return { error: ABORT_ERROR_TEXT.CHECK };
  if (!form.stage) return { error: ABORT_ERROR_TEXT.STAGE };
  const note = (form.note || "").trim();
  if (note.length < 5) return { error: ABORT_ERROR_TEXT.NOTE };
  return { account_id: form.accountId, trip_id: form.tripId, via: "button",
    confirm: { method: "button", stage: form.stage, note, arm: abortArms(s, form.tripId), statement: ABORT_STATEMENT } };
}

// 줄 옆 결과 글: 기존 관리 명령 결과(commands)와 같은 칸을 쓰되 중단할 수 없는 거절 · 오류(ABORT_REJECT_TEXT 키)는 화면 글로
export function abortResultText(s, tripId) {
  const c = s.commands[abortKey(tripId)];
  if (!c) return null;
  if (c.phase === "rejected" || c.phase === "error") {
    const t = s.trips[tripId];
    if (c.reason === "ORDER_STATE" && t && t.hold_reason === "ESTOP") return ESTOP_TEXT.abortHeld;
    const guide = c.phase === "rejected" ? rejectGuideText("abort_trip", c.reason, c.detail) : null;   // 거절 안내 표 먼저 (B-07)
    if (guide) return "거절: " + guide;
    if (Object.hasOwn(ABORT_REJECT_TEXT, c.reason)) return ABORT_REJECT_TEXT[c.reason];
  }
  return commandText(c);
}

// 시험 모드 띠 (주황). 시험 모드가 아니면 null
export function testBanner(s) {
  return s.mode === "TEST" ? { text: TEST_BANNER_TEXT } : null;
}

// ---- 시험 화면: 강제 입력 · 해제 · 충전 끝내기 (7회차 C-15 TM-13, 설계 3-6) ----
// 메뉴 "시험"이 보이는 때: 시험 모드 · DEV · 전환 없음. 숨김은 막는 힘이 없음(서버 404 · 403 NOT_DEV · 409가 막음)
export function testMenuVisible(s) {
  return s.mode === "TEST" && s.role === "DEV" && !s.switch;
}

export const TEST_ROBOTS = ["pode1", "pode2", "pode3", "arm_left", "arm_right", "arm_ship"];
const TEST_PODES = ["pode1", "pode2", "pode3"];   // 충전 끝내기를 받는 로봇(서버 charge_end 대상)
// 시험 줄 명령 칸 키: 로봇 카드 명령 칸(robot_id 키)과 따로 둠
export const testKey = (robotId) => `test:${robotId}`;

// 로봇 여섯 줄(늘 여섯, 상태를 받지 못한 로봇도). forced 칸은 키만 오므로 키 화면 말만.
// choices = 그 로봇이 받는 강제 입력 키(FORCE_KEYS 순서), buttons = 줄 버튼(조건 · 상태는 choices에 있을 때, 해제는 모두, 충전 끝내기는 Pode)
export function testRows(s) {
  return TEST_ROBOTS.map(robotId => {
    const r = s.robots.find(x => x.robot_id === robotId);
    const choices = FORCE_KEYS.filter(k => k.robots.includes(robotId)).map(({ kind, key, rule }) => ({ kind, key, rule }));
    const kinds = ["CONDITION", "STATE"].filter(k => choices.some(c => c.kind === k));
    const buttons = [...kinds, "CLEAR", ...(TEST_PODES.includes(robotId) ? ["CHARGE_END"] : [])]
      .map(kind => ({ kind, label: TEST_BUTTON_LABEL[kind] }));
    return {
      robotId,
      modeText: r && Object.hasOwn(SWITCH_MODE_NAME, r.mode) ? SWITCH_MODE_NAME[r.mode] : TEST_SCREEN_TEXT.modeUnknown,
      stateText: r ? robotWord(r).text : TEST_SCREEN_TEXT.noRobot,
      forcedTexts: ((r && r.forced) || []).map(k => forceKeyText(k)),
      choices, buttons,
    };
  });
}

// 값 규칙 검사(서버 core/admin_commands.py _value_ok와 같음). 맞으면 null, 아니면 오류 글
function ruleError(rule, value) {
  if (rule === "any") return null;
  if (rule === "empty") return value === "" ? null : TEST_FORM_ERROR.EMPTY;
  if (rule === "int>=1") return /^[0-9]+$/.test(value) && Number(value) >= 1 ? null : TEST_FORM_ERROR.INT;
  if (rule.startsWith("one_of:")) return rule.slice("one_of:".length).split(",").includes(value) ? null : TEST_FORM_ERROR.ONE_OF;
  return TEST_FORM_ERROR.NO_KEY;
}
const nowOf = (row) => (row.forcedTexts.length ? row.forcedTexts.join(" · ") : TEST_SCREEN_TEXT.none);
const clean = (v) => String(v == null ? "" : v).trim();

// 바꿀 값 글: nav_fail은 횟수, one_of는 값 화면 말, ERROR는 사유를 덧붙임
function nextTextOf(key, rule, value, products = []) {
  if (key === "nav_fail") return forceKeyText(key, value);
  const vt = rule.startsWith("one_of:") ? forceValueText(key, value, products) : value;
  return vt ? `${forceKeyText(key)} · ${vt}` : forceKeyText(key);
}

// 확인 창(대상 · 지금 값 → 바꿀 값). row = testRows의 한 줄. 규칙 밖이면 {error}(서버도 400으로 거절)
export function forceConfirm(row, kind, key, value, products = []) {
  const v = clean(value);
  const base = { target: row.robotId, nowText: nowOf(row) };
  if (kind === "CLEAR") return v ? { error: TEST_FORM_ERROR.CLEAR } : { ...base, nextText: TEST_SCREEN_TEXT.cleared };
  const c = row.choices.find(x => x.kind === kind && x.key === key);
  if (!c) return { error: TEST_FORM_ERROR.NO_KEY };
  const err = ruleError(c.rule, v);
  return err ? { error: err } : { ...base, nextText: nextTextOf(key, c.rule, v, products) };
}
export function chargeEndConfirm(row) {
  return { target: row.robotId, nowText: row.stateText, nextText: TEST_SCREEN_TEXT.chargeEnd };
}

// POST /api/admin/test/force 본문. CLEAR는 키 · 값을 비움(그 로봇의 강제 값 모두 해제, 명세 4.4 끝)
export function forcePayload(accountId, robotId, kind, key, value) {
  const clear = kind === "CLEAR";
  return { account_id: accountId, robot_id: robotId, kind, key: clear ? "" : key, value: clear ? "" : clean(value) };
}
// POST /api/admin/test/charge_end 본문
export function chargeEndPayload(accountId, robotId) {
  return { account_id: accountId, robot_id: robotId };
}

// 그 줄이 보내는 중 · 결과를 기다리는 중이면 버튼을 끔(기존 관리 명령 결과 commandView의 enabled)
export function testBusy(s, robotId) {
  return !commandView(s, testKey(robotId), "robot", null).enabled;
}

// ROBOT_REJECTED detail = "<로봇 코드> <로봇 글>"(fleet robot_calls.py). 첫 낱말만 화면 말로, 로봇 글은 싣지 않음
function robotReasonText(detail) {
  const code = String(detail || "").trim().split(/\s+/)[0];
  return Object.hasOwn(TEST_ROBOT_REASON_TEXT, code) && code !== "OTHER" ? TEST_ROBOT_REASON_TEXT[code] : TEST_ROBOT_REASON_TEXT.OTHER;
}
function testErrorText(reason) {
  if (reason === "0") return TEST_ERROR_TEXT.NETWORK;
  if (reason === "503") return TEST_ERROR_TEXT.BUSY;
  if (Object.hasOwn(TEST_ERROR_TEXT, reason) && reason !== "OTHER" && reason !== "NETWORK") return TEST_ERROR_TEXT[reason];
  return `${TEST_ERROR_TEXT.OTHER} (${reason})`;
}

// 줄 옆 결과 글: 기존 관리 명령 결과(commandView)를 쓰되 거절 둘 · 보내기 실패는 화면 말. 명령이 없으면 null
export function testResultText(s, robotId) {
  const key = testKey(robotId);
  const c = s.commands[key];
  if (!c) return null;
  if (c.phase === "rejected") {
    if (c.reason === "NOT_TEST_MODE") return TEST_REJECT_TEXT.NOT_TEST_MODE;
    if (c.reason === "ROBOT_REJECTED") return TEST_REJECT_TEXT.ROBOT_REJECTED(robotReasonText(c.detail));
    return `거절: ${commandRejectText(c.reason)}`;   // 그 밖의 거절은 로봇 관제가 보낸 영어 글(detail) 없이
  }
  if (c.phase === "error") return testErrorText(c.reason);
  return commandView(s, key, "robot", null).text;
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
    // RL 상품(적재대에서 받는 상품)만 든 운반 건이면 끝에 받는 곳 표시, 일시 중지 머리는 RL 적재대
    const rlTrip = isRlTrip(t, s.products);
    const headText = !paused ? statusText : rlTrip ? PAUSE_HEAD_TEXT.rl
      : t.robot_id ? PAUSE_HEAD_TEXT.bench(t.robot_id) : PAUSE_HEAD_TEXT.reassign;
    const sideText = paused ? (pauseReasonText(t.pause_reason) || null)
      : t.status === "FILLING" && armUnknown(s, t.trip_id) ? ARM_UNKNOWN_TEXT : null;
    const placed = (t.items || []).reduce((a, it) => a + (it.qty_placed || 0), 0);
    rows.push({
      at: (o && o.created_at) || "", key: t.trip_id,
      status: t.status,
      card: { tripId: t.trip_id, status: t.status, orderId: t.order_id, statusText, robotId: t.robot_id || null, itemsText: itemsText(s, t.items, "qty_ordered"),
        holdText: t.status === "HELD" ? holdReasonText(t.hold_reason) : null,
        holdReason: t.status === "HELD" ? t.hold_reason || null : null, placed,
        headText, sideText, pauseReason: paused ? t.pause_reason || null : null, placedText: paused ? `담음 ${placed}` : null,
        label: rlTrip ? RL_PLACE_LABEL : "", rl: rlTrip },
    });
  }
  for (const o of Object.values(s.orders)) {
    if (withTrip.has(o.order_id)) continue;
    rows.push({
      at: o.created_at || "", key: o.order_id, status: o.status,
      card: { tripId: null, status: o.status, orderId: o.order_id, statusText: adminStatusText(o.status), robotId: null, itemsText: itemsText(s, o.items, "qty"), holdText: null, holdReason: null, placed: 0,
        headText: adminStatusText(o.status), sideText: null, pauseReason: null, placedText: null, label: "", rl: false },
    });
  }
  rows.sort((a, b) => (a.at < b.at ? -1 : a.at > b.at ? 1 : a.key < b.key ? -1 : a.key > b.key ? 1 : 0));
  const out = { action: [], progress: [], received: [], done: [] };
  for (const r of rows) out[adminColumn(r.status)].push(r.card);
  return out;
}

// 로봇이 맡은 열린 운반 건. 여럿이면 주문 시각이 가장 늦은 것, 같거나 한쪽이라도 없으면 번호가 큰 것. 없으면 null
function openTripOf(s, robotId) {
  const orderedAt = (t) => (s.orders[t.order_id] || {}).created_at;
  const later = (a, b) => {
    const at = orderedAt(a), bt = orderedAt(b);
    return at && bt && at !== bt ? at > bt : a.trip_id > b.trip_id;
  };
  return Object.values(s.trips)
    .filter(t => t.robot_id === robotId && !TERMINAL_TRIP.includes(t.status))
    .reduce((best, t) => (!best || later(t, best) ? t : best), null);
}

// ---- 로봇 카드: 받은 로봇을 모두 그림. 보조 줄은 열린 운반 건(상태 · 번호), 없으면 보고한 번호, 그다음 배터리 ----
export function robotCards(s) {
  return s.robots.map(r => {
    const w = robotWord(r);
    const open = openTripOf(s, r.robot_id);
    const idle = r.kind === "ARM" ? "" : `배터리 ${Number.isFinite(r.battery) ? Math.round(r.battery) + "%" : "—"}`;
    const sub = open ? `${adminStatusText(open.status)} · ${open.trip_id}` : r.trip_id || idle;
    const card = { robotId: r.robot_id, kind: r.kind, text: w.text, tone: w.tone, sub, openTripId: open ? open.trip_id : null };
    // 출고 팔 고장은 평소에도 같은 글(설계 6장)
    const broken = r.fsm_state === "ERROR" || (!!r.fault && r.fault !== "NONE");
    return r.robot_id === MANUAL_SHIP_ARM && broken ? { ...card, note: ESTOP_TEXT.armShipError } : card;
  });
}

// ---- 비상정지 (ES-04 · ES-05, 설계 4-6) ----
export const ESTOP_KEY = "estop";   // 명령 칸 키(해제 명령은 대상이 없음)

// 같은 정지인가: 둘 다 있고 sec · nanosec이 같음(객체가 달라도)
export function sameStamp(a, b) {
  return !!a && !!b && a.sec === b.sec && a.nanosec === b.nanosec;
}

const clock = (sec) => { const d = new Date(sec * 1000); return [d.getHours(), d.getMinutes(), d.getSeconds()].map(n => String(n).padStart(2, "0")).join(":"); };

// 정지의 종류(설계 5-1 · 5-3): null = 판 없음(값 전 · 해제), "device" = 장치 준비 확인(장치 없음 · 켜질 때 정지),
// "stop" = 누른 정지. 켜질 때 정지라도 이 화면에서 눌러 기억한 stamp(pressedStamp)면 누른 정지. 모르는 source는 누른 정지
export function estopKind(e, pressedStamp = null) {
  if (!e || e.active === false) return null;
  if (e.active !== true) return "device";
  if (e.source === "BOOT") return sameStamp(e.stamp, pressedStamp) ? "stop" : "device";
  return "stop";
}

// 누른 정지의 판 머리(kind "stop"에서만 부름). 누른 곳을 모르면(켜질 때 정지를 이 화면에서 누름 포함) 시각만
function estopHead(e) {
  const time = e.stamp && Number.isFinite(e.stamp.sec) ? clock(e.stamp.sec) : "";
  const place = Object.hasOwn(ESTOP_TEXT.source, e.source) ? `누른 곳: ${ESTOP_TEXT.source[e.source]}` : "";
  return ["비상정지 중", place, time].filter(Boolean).join(" · ");
}

// 로봇 한 줄의 글: 보고가 끊기면 끊김, 로봇이 정지를 보고했으면 정지, 그 밖은 보고 없음(카드의 robotWord와 다름)
// 팔 짝의 락 안내는 정지가 확인됐을 때만(모름을 정지로 읽게 하지 않음)
// 연결이 끊긴 로봇은 락 글을 붙이지 않음(끊기면 락이 잠김으로 채워 와 확인한 사실처럼 보임, 설계 한계 11)
function estopRobotRow(r, active) {
  const lost = r.fault === "COMM_LOST";
  const base = lost ? { text: ESTOP_TEXT.robotLost, tone: "bad" }
    : r.fsm_state === "ESTOP" ? { ...FSM_TEXT.ESTOP } : { text: ESTOP_TEXT.notReported, tone: "bad" };
  const row = { robotId: r.robot_id, ...base };
  if (!lost && typeof r.lock === "boolean") row.lock = r.lock ? ESTOP_TEXT.lockOn : ESTOP_TEXT.lockOff;
  if (r.robot_id === "arm_left" || r.robot_id === "arm_right") { if (active) row.note = ESTOP_TEXT.armPair; }
  else if (r.robot_id === MANUAL_SHIP_ARM) row.note = ESTOP_TEXT.armShip;
  return row;
}

// 비상정지 판. 해제 상태 · 스냅샷 전이면 null (정지 중 · 모름일 때만 그림)
// kind "device"(장치 준비 확인)는 머리 · 장치 줄 · 버튼 글만 다르고 로봇 줄은 같음(설계 5-1 v0.2)
export function estopPanel(s) {
  const e = s.estop;
  const kind = estopKind(e, s.estopPressedStamp);
  if (!kind) return null;
  const c = s.commands[ESTOP_KEY];
  const busy = !!c && (c.phase === "sending" || c.phase === "waiting");
  const device = kind === "device";
  const release = { enabled: e.active === true && !busy, label: device ? ESTOP_TEXT.deviceLabel : ESTOP_TEXT.releaseLabel };
  if (e.active !== true) release.note = ESTOP_TEXT.deviceNoneNote;
  return {
    kind,
    head: device ? ESTOP_TEXT.deviceHead : estopHead(e),
    device: device ? (e.active === true ? ESTOP_TEXT.deviceUp : ESTOP_TEXT.deviceNone) : null,
    robots: s.robots.map(r => estopRobotRow(r, e.active === true)),
    robotsNote: ESTOP_TEXT.robotsCaveat,
    trips: Object.values(columns(s)).flat().filter(card => card.status === "HELD" && card.holdReason === "ESTOP"),
    release,
  };
}

// 정지 값이 바뀌었나: active나 stamp가 다름(스냅샷 전 → 첫 값도 바뀜). 같은 값의 다른 객체는 같음
const estopValueKey = (e) => (e ? `${e.active}|${e.stamp ? `${e.stamp.sec}.${e.stamp.nanosec}` : ""}` : "");
export function estopValueChanged(a, b) {
  return estopValueKey(a) !== estopValueKey(b);
}

// 끝난 해제 결과 칸이 낡았나: 해제(또는 모름)를 본 뒤 그 해제와 다른 새 정지가 옴, 또는 정지 없이 [작업 시작]으로
// 평소로 돌아감. 정지 → 바로 다른 정지(해제가 새 정지 때문에 거절됨)와 해제 값 뒤에 온 거절 글은 남김
const RELEASE_ENDED = ["done", "rejected", "unknown", "error"];
function staleRelease(c, prev, next, runMode) {
  if (!c || !RELEASE_ENDED.includes(c.phase)) return false;
  const active = !!next && next.active === true;
  if (runMode === "RUN" && !active) return true;
  return active && !sameStamp(next.stamp, c.stamp) && !(prev && prev.active === true);
}

// [비상정지] 누름 시작: 차례 번호를 올리고 지난 결과 글을 지움
export function startEstopPress(s) {
  const seq = s.estopPressSeq + 1;
  return { ...s, estopPressSeq: seq, estopPress: { seq, result: null } };
}
// 누름 답: 마지막 누름의 답만 씀. 뒤 누름이 있었거나 그 사이 정지 값이 바뀌어 지웠으면 버림
// 장치 준비 확인 중 누름이 성공하면 그 stamp를 누른 정지로 기억(노드가 같은 값을 돌려줘 새 값이 오지 않음, 설계 5-1 v0.2)
export function finishEstopPress(s, seq, url, status) {
  if (!s.estopPress || s.estopPress.seq !== seq) return s;
  const n = { ...s, estopPress: { seq, result: estopPressText(url, status) } };
  if (status === 200 && estopKind(s.estop) === "device") n.estopPressedStamp = s.estop.stamp;
  return n;
}
// 머리 줄에 그릴 누름 결과 {text, tone}, 없으면 null
export function estopPressView(s) {
  return s.estopPress ? s.estopPress.result : null;
}

// 해제 명령을 보내는 중으로 바꿈. 칸에 그때의 정지 값(stamp)을 적어 둠(나중에 새 정지인지 가림)
export function startRelease(s, requestId, now = Date.now()) {
  const n = startCommand(s, ESTOP_KEY, "estop_release", requestId, null, null, now);
  return setCommand(n, ESTOP_KEY, { stamp: (s.estop && s.estop.stamp) || null });
}

// 누른 뒤 보낼 요청(본문은 호출 쪽이 계정으로 만듦). 확인 창에서 취소하면 null. 장치 준비 확인은 현장 확인 창
export function estopReleaseRequest(s, confirmFn) {
  const text = estopKind(s.estop, s.estopPressedStamp) === "device" ? ESTOP_TEXT.deviceConfirm : ESTOP_TEXT.releaseConfirm;
  return confirmFn(text) ? {} : null;
}

// 머리 알림 자리의 해제 알림 글(해제를 본 뒤 [작업 시작] 전까지), 없으면 null. 직전 정지가 장치 준비 확인이었으면 그 글
export function estopNoticeText(s) {
  if (!s.estopNotice) return null;
  return s.estopNoticeKind === "device" ? ESTOP_TEXT.deviceReleased : ESTOP_TEXT.released;
}

// 해제 결과 글: 판과 따로 판 밖 자리에 그림(해제되면 판이 닫혀도 남음). 없으면 null
export function releaseResultText(s) {
  const c = s.commands[ESTOP_KEY];
  if (!c) return null;
  if (c.phase === "done") return null;   // 해제 알림이 대신함
  if (c.phase === "sending" || c.phase === "waiting" || c.phase === "accepted") return commandText(c);
  const e = s.estop;
  if (c.phase === "error" && c.reason === "ESTOP") return ESTOP_TEXT.releaseUnknown;
  if ((c.phase === "error" && c.reason === "NOT_ESTOP") || (e && e.active === false)) return ESTOP_TEXT.alreadyReleased;
  if (c.phase === "rejected" && e && e.active === true && !sameStamp(e.stamp, c.stamp)) return ESTOP_TEXT.newStop;
  return ESTOP_TEXT.releaseCheck;
}

// 비상정지 누름 결과: url이 비면 주소 없음, 200이면 보냄, 그 밖(0 · 시간 초과 포함)은 실패
export function estopPressText(url, status) {
  if (!url) return { text: ESTOP_TEXT.noUrl, tone: "bad" };
  if (status === 200) return { text: ESTOP_TEXT.sent, tone: "ok" };
  return { text: ESTOP_TEXT.pressFailed, tone: "bad" };
}

// ---- 재고 표 (TT-126): 상품마다 한 줄. 실사 중에는 수를 숨김(C-8): 센 사람이 장부 수에 끌리지 않게 ----
export const STOCK_HIDDEN_TEXT = "실사 중에는 재고 수를 숨깁니다";
export function stockRows(s) {
  const counting = !!s.close && s.close.phase === "COUNTING";
  const open = outboundAllowed(s);   // 마감 중에는 [입고] · [반출]을 숨김
  return s.products.map(p => ({ key: String(p.product_id), productId: p.product_id, name: productName(p),
    stockText: counting ? "—" : String(p.stock_qty),
    availText: counting ? "—" : String(p.available_qty != null ? p.available_qty : p.stock_qty),
    hiddenNote: counting ? STOCK_HIDDEN_TEXT : "", canInbound: open, canOutbound: open }));
}

// ---- 재고 마감 (7회차 C-13) ----
export const RECOUNT_WARN_PRODUCTS = 3;   // 차이가 난 상품이 이만큼 이상이면 재실사를 권함(막지 않음, C-10)
export const CLOSE_SETTLE_SEC = 10;       // 서버 CLOSE_SETTLE_SEC와 같음: 정지 반영 뒤 늦은 보고를 기다리는 시간
export const CLOSE_REASONS = [            // 실사 사유 고르기. TEST_RUN은 MANUAL에서 받지 않아 없음
  { value: "COUNT_DIFF", label: "셈 차이" }, { value: "RECOGNITION_ERROR", label: "인식 오류" },
  { value: "DAMAGE_FOUND", label: "파손 발견" }, { value: "LOST", label: "분실" },
  { value: "INPUT_ERROR", label: "입력 오류" }, { value: "OTHER", label: "기타" },
];
export const ALERT_RESOLUTIONS = [
  { value: "COUNTED_ALREADY", label: "이미 센 수량에 반영됨" }, { value: "NO_STOCK_IMPACT", label: "재고에 영향 없음" },
];
export const CLOSE_START_CONFIRM = "새 배정을 멈추고 진행 중인 작업이 끝나면 실사를 엽니다";
export const CLOSE_TEST_TEXT = "시험 모드에서는 마감하지 않습니다";
const BLOCKER_TEXT = {
  HOLD_NOT_ACKED: "정지 반영을 기다리는 중", IN_FLIGHT: "진행 중인 운반 건이 있음", NOT_COUNTED: "세지 않은 상품이 있음",
  NO_REASON: "차이 사유가 없는 상품이 있음", STOCK_MOVED: "센 뒤 재고가 바뀜", OPEN_ALERTS: "처리할 알림이 있음",
  MODE_SWITCHING: "운영 모드를 바꾸는 중",
};
// 확정을 막는 까닭 가운데 실사 표에서 고칠 수 있는 것: 상품 이름을 붙일 때의 말머리와 할 일
const BLOCKER_PRODUCTS = { NOT_COUNTED: "세지 않은 상품", NO_REASON: "차이 사유가 없는 상품", STOCK_MOVED: "센 뒤 재고가 바뀐 상품" };
const BLOCKER_ACTION = {
  NOT_COUNTED: "센 수량을 넣고 [저장]하세요", NO_REASON: "사유를 고르고 [저장]한 뒤 [확정]하세요",
  STOCK_MOVED: "그 상품을 다시 세어 [저장]하세요",
};
export const RECOUNT_WARN_TEXT = `차이가 난 상품이 ${RECOUNT_WARN_PRODUCTS}개 이상입니다. 선반에서 한 번 더 세어 보고, `
  + "다르면 센 수량을 고쳐 [저장]하세요. 다시 세어도 같으면 차이 난 상품마다 사유를 고르고 [저장]한 뒤 [확정]합니다.";
// 실사 표 위 안내: 장부 수량은 보여 주지 않으므로(블라인드) 무엇을 적는지와 순서를 알려 줌
export const COUNT_GUIDE_TEXT = "선반에 있는 상품을 직접 세어 그 개수를 적습니다. 장부 수량은 일부러 보여 주지 않습니다. "
  + "0은 선반에 하나도 없을 때만 적습니다. 다 적으면 [저장]하고, \"차이 있음\"이 뜬 상품은 다시 세어 보거나 사유를 고른 뒤 [확정]합니다.";

// [확정] 전 확인 글: 재고가 바뀔 상품(저장된 차이)과 저장하지 않은 입력 줄 수
export function closeConfirmText(counts, names, unsaved) {
  const lines = [];
  if (unsaved > 0) lines.push(`저장하지 않은 입력이 ${unsaved}줄 있습니다. 확정에는 저장한 값만 쓰입니다.`);
  const diff = (counts || []).filter(c => c.has_diff).map(c => {
    const name = (names && names[c.product_id]) || `상품 ${c.product_id}`;
    return Number.isInteger(c.counted_qty) ? `${name} ${c.counted_qty}개` : name;
  });
  if (!diff.length) lines.push("차이가 난 상품이 없어 재고는 바뀌지 않습니다. 마감을 확정할까요?");
  else lines.push(`마감을 확정하면 차이가 난 상품 ${diff.length}개의 재고가 센 수량으로 바뀝니다: ${diff.join(", ")}`,
    "선반에서 직접 센 수량이 맞을 때만 [확인]을 누르세요.");
  return lines.join("\n");
}
// [확정]을 누른 때 다시 읽은 스냅샷에서 확인 창에 쓸 실사 줄을 고름. 누른 때의 마감이 아니거나 실사 중이 아니면 오류 글
export function confirmCountsOf(body, closeId) {
  if (!body || typeof body !== "object") return { error: "실사 내용을 다시 읽지 못했습니다. 다시 누르세요." };
  const c = body.work_state && body.work_state.close;
  if (!c || c.close_id !== closeId || c.phase !== "COUNTING") return { error: "마감 상태가 바뀌었습니다. 화면을 확인하고 다시 누르세요." };
  if (!Array.isArray(body.close_counts)) return { error: "실사 내용을 다시 읽지 못했습니다. 다시 누르세요." };
  return { counts: body.close_counts };
}
const OPEN_PHASES = ["WAIT_HOLD", "WAITING", "COUNTING"];

// 진행 중인 마감이 있는가 (작업 모드를 바꿀 수 없는 때)
function closing(s) { return !!(s.close && OPEN_PHASES.includes(s.close.phase)); }

function blockerText(code, now, holdAckedAt, waitS) {
  if (code === "HOLD_SETTLING") {
    const n = waitS !== undefined ? waitS : Math.max(0, Math.ceil(CLOSE_SETTLE_SEC - (now - Date.parse(holdAckedAt)) / 1000));
    return `늦은 보고를 기다리는 중(${Number.isFinite(n) ? n : 0}초)`;
  }
  if (!Object.hasOwn(BLOCKER_TEXT, code)) return "";
  return Object.hasOwn(BLOCKER_ACTION, code) ? `${BLOCKER_TEXT[code]} — ${BLOCKER_ACTION[code]}` : BLOCKER_TEXT[code];
}

// 확정 409의 까닭 한 줄: 상품 번호가 실려 오면 이름과 할 일을 붙임(이름을 모르면 "상품 n")
function blockedReasonText(r, names) {
  if (Object.hasOwn(BLOCKER_PRODUCTS, r.code) && (r.product_ids || []).length) {
    const list = r.product_ids.map(id => (names && names[id]) || `상품 ${id}`).join(", ");
    return `${BLOCKER_PRODUCTS[r.code]}: ${list} — ${BLOCKER_ACTION[r.code]}`;
  }
  return blockerText(r.code, 0, null, r.wait_s);
}

// 실사 표 한 줄의 저장 상태: 차이가 있으면 사유가 저장됐는지까지
export function countRowState(row) {
  if (!row) return "";
  const parts = [row.counted ? "센 값 저장됨" : "아직 안 셈"];
  if (row.has_diff) parts.push("차이 있음", row.reason ? "사유 저장됨" : "사유 필요");
  return parts.join(" · ");
}

// 마감 패널의 단계 · 버튼 · 기다리는 운반 건 · 까닭 글. 시험 모드면 버튼 모두 끔
export function closeView(s, now = Date.now()) {
  const c = s.close;
  const phase = c ? c.phase : null;
  const test = s.mode === "TEST";
  const open = !test && closing(s);
  const blockers = (c && c.blockers) || [];
  const waiting = open && (phase === "WAIT_HOLD" || phase === "WAITING");
  const waitTrips = waiting ? (c.in_flight || []).map(id => {
    const t = s.trips[id];
    return { trip_id: id, status: t ? adminStatusText(t.status) : null,
      reason: t ? (t.hold_reason ? holdReasonText(t.hold_reason) : t.pause_reason ? pauseReasonText(t.pause_reason) : null) : null };
  }) : [];
  return {
    phase, testNote: test ? CLOSE_TEST_TEXT : "",
    canStart: !test && !closing(s) && !s.switch,   // 전환 중에는 서버도 마감을 막음(CLOSE_BLOCKED)
    canOpenCounting: waiting && blockers.length === 0,
    canConfirm: open && phase === "COUNTING",
    canCancel: open,
    waitTrips,
    blockerTexts: open ? blockers.map(b => blockerText(b, now, c.hold_acked_at)).filter(Boolean) : [],
  };
}

// 저장하지 않은(touched) 실사 줄 수
export function unsavedRows(drafts) {
  return Object.values(drafts || {}).filter(d => d.touched).length;
}

// 마감 중에는 반출 창을 열지 않음 (장부 수량이 비치지 않게). 서버도 같은 범위에서 반출을 거절함
export function outboundAllowed(s) { return !closing(s); }

// 실사가 열려 있고 저장 안 한 줄이 있으면 새로고침 · 탭 닫기 때 경고.
// 입력 표의 마감 번호(tableClose)가 지금 마감과 같을 때만 셈: 다른 탭이 새 마감을 시작해도 앞 마감 입력으로 경고하지 않음
export function leaveWarning(s, drafts, tableClose) {
  return closing(s) && tableClose === s.close.close_id && unsavedRows(drafts) >= 1;
}

// 입력 표의 마감 번호가 지난번과 다르면(다른 탭 · curl로 새 마감이 시작됨) 앞 마감 입력을 버림
export function keepDrafts(drafts, prevCloseId, closeId) {
  return prevCloseId === closeId ? drafts : {};
}

// 실사 입력 줄 → PUT 본문. 손대지 않은 줄은 빼고, 사유 · 메모는 건드린 줄만 둘 다 보내고(없으면 null), 빈 글은 "아직 안 셈"(null), 0은 센 값 0
export function countPayload(rows) {
  const items = [];
  for (const r of rows) {
    if (!r.touched) continue;
    const it = { product_id: r.product_id };
    const note = String(r.note || "").trim();
    if (r.qtyTouched) {   // 수량을 건드린 줄만 counted_qty를 보냄(칸 없음 = 저장된 수량 그대로)
      const text = String(r.text).trim();
      if (text === "") it.counted_qty = null;
      else if (/^\d+$/.test(text) && Number.isSafeInteger(Number(text))) it.counted_qty = Number(text);
      else return { error: "수량은 0 이상의 정수로 적어 주세요." };
    } else if (!r.pairTouched) continue;   // 수량도 사유 · 메모도 안 건드렸으면 바꿀 것이 없음
    if (r.reason === "OTHER" && !note) return { error: "기타 사유는 메모를 적어 주세요." };
    if (r.pairTouched) { it.reason = r.reason || null; it.note = note || null; }   // 사유 · 메모는 한 쌍: 건드렸으면 둘 다 보냄
    items.push(it);
  }
  return items.length ? { items } : { error: "저장할 줄이 없습니다." };
}

// 저장된 실사 줄은 그 마감의 것일 때만 믿음(다른 마감 번호면 빈 목록)
export function savedCountsFor(s, closeId) {
  return s.closeCountsFor === closeId ? s.closeCounts : [];
}

// 표를 저장값으로 한 번 더 채워야 하는가: 이 마감의 스냅샷이 반영됐는데 아직 그 번호로 채운 적이 없을 때
// (표가 스냅샷보다 먼저 만들어진 경우). 저장이 0줄이어도 스냅샷이 반영됐으면 이미 채운 것으로 봄
export function needsRefill(refilledFor, closeId, closeCountsFor) {
  return refilledFor !== closeId && closeCountsFor === closeId;
}

// 새로고침 · 다시 연결 뒤 입력 칸을 저장값으로 채움. 손댄 칸은 덮지 않고, 손댐 표시는 바꾸지 않음
// (다시 채운 수량은 qtyTouched false: 사유만 고쳐 저장할 때 counted_qty가 실려 장부 시점이 다시 찍히면 안 됨)
export function refillDraft(d, saved) {
  if (!saved) return d;
  if (!d.pairTouched) { d.reason = saved.reason || ""; d.note = saved.note || ""; }
  if (!d.qtyTouched) d.text = saved.counted_qty == null ? "" : String(saved.counted_qty);
  return d;
}

// 저장 요청에 실린 상품 · 칸과 그때의 입력값 (답이 오기 전에 고친 칸을 가리려고)
export function sentFields(pay, drafts) {
  const out = {};
  for (const it of pay.items || []) {
    const d = drafts[it.product_id];
    if (!d) continue;
    const f = {};
    if (Object.hasOwn(it, "counted_qty")) f.qty = d.text;
    if (Object.hasOwn(it, "reason")) f.pair = { reason: d.reason, note: d.note };
    out[it.product_id] = f;
  }
  return out;
}

// 저장이 끝난 뒤: 보낸 값과 지금 값이 같은 칸만 손댐 표시를 내림(저장 중에 고친 칸은 그대로 둠)
export function settleSaved(drafts, sent) {
  for (const [pid, f] of Object.entries(sent)) {
    const d = drafts[pid];
    if (!d) continue;
    if (f.qty !== undefined && d.text === f.qty) d.qtyTouched = false;
    if (f.pair && d.reason === f.pair.reason && d.note === f.pair.note) d.pairTouched = false;
    d.touched = d.qtyTouched || d.pairTouched;
  }
  return drafts;
}

// 차이가 난 상품이 3개 이상이면 재실사 권고
export function recountWarning(counts) {
  return (counts || []).filter(c => c.has_diff).length >= RECOUNT_WARN_PRODUCTS;
}

// 확정이 409 CLOSE_BLOCKED이고 reasons에 OPEN_ALERTS가 있으면 그 알림 줄(처리 사유는 아직 고르지 않음)
export function confirmAlertRows(body) {
  const reasons = (body && body.detail && body.detail.reasons) || [];
  const r = reasons.find(x => x.code === "OPEN_ALERTS");
  return ((r && r.alerts) || []).map(a => ({ alert_id: a.alert_id, code: a.code, message: a.message, resolution: "" }));
}

// 마감 확정의 "알림 처리" 창 한 줄. 서버가 준 줄({alert_id, code, message})에는 로봇 · 상품 · 운반 건이 없으므로
// 현황 알림(s.alerts)에서 같은 alert_id의 전체 알림을 찾아 본문을 만들고, 못 찾으면 받은 줄로 만듦. raw = 원문 한 줄
export function closeAlertRowView(s, r) {
  const full = (s.alerts || []).find(a => a.alert_id === r.alert_id) || r;
  return { text: `${alertCodeText(full.code)}: ${alertBodyText(full, s.products)}`, raw: full.message };
}

// 마감 요청 실패의 사람 말. 내부 코드는 쓰지 않음
export function closeErrorText(status, body, names) {
  const code = body && body.code;
  if (status === 0) return "서버에 닿지 못했습니다. 같은 버튼을 다시 누르세요.";
  if (status === 503) return "서버가 바쁩니다. 같은 버튼을 다시 누르세요.";
  if (code === "TEST_MODE") return CLOSE_TEST_TEXT;
  if (code === "CLOSING") return "이미 진행 중인 마감이 있습니다.";
  if (code === "CLOSE_STATE") return "마감 단계가 맞지 않습니다. 화면을 확인해 주세요.";
  if (code === "UNKNOWN_CLOSE") return "없는 마감입니다.";
  if (code === "IDEMPOTENCY_CONFLICT") return "같은 요청이 다른 내용으로 이미 쓰였습니다.";
  if (code === "CLOSE_BLOCKED") {
    const reasons = (body.detail && body.detail.reasons) || [];
    const texts = reasons.map(r => blockedReasonText(r, names)).filter(Boolean);
    return texts.length ? texts.join(" · ") : "아직 할 수 없습니다.";
  }
  if (status === 403) return "관리자만 할 수 있습니다.";
  if (status === 404) return "계정을 찾지 못했습니다.";
  return "보내지 못했습니다. 입력을 확인해 주세요.";
}

// 재고 이력 남은 수량 가림: 실사(COUNTING) 중이거나, 지금 연결에서 첫 상태를 아직 못 받았을 때
export function ledgerHidden(s, fresh) {
  return !fresh || (!!s.close && s.close.phase === "COUNTING");
}

// 재고 이력 칸 안내 글. 우선순위: 오류 > 끊김 안내 > 실사 가림 안내 > (줄 없고 읽는 중 아님) 기록 없음 > ""
// hadState: 이 화면이 상태를 한 번이라도 받았는가. 처음 열어 첫 상태를 받기 전에는 재연결 안내를 내지 않음
export function ledgerNote(s, fresh, lg, hadState) {
  if (lg.error) return lg.error;
  if (!fresh) return hadState ? LEDGER_TEXT.reconnecting : "";
  if (lg.items.length && !!s.close && s.close.phase === "COUNTING") return LEDGER_TEXT.hiddenNote;
  if (!lg.items.length && lg.productId !== null && !lg.loading) return LEDGER_TEXT.empty;
  return "";
}

// 재고 이력 한 줄 → [시각, 종류, 변화량, 남은 수량, 사유, 처리자, 운반 건, 마감 번호]
export function ledgerCells(item, hidden, now) {
  const d = item.change_qty;
  const delta = d > 0 ? `+${d}` : d < 0 ? `\u2212${-d}` : "0";
  const label = item.reason == null ? null : (Object.hasOwn(LEDGER_REASON_TEXT, item.reason) ? LEDGER_REASON_TEXT[item.reason] : item.reason);
  const reason = label && item.note ? `${label}: ${item.note}` : (label || item.note || LEDGER_TEXT.none);
  const type = Object.hasOwn(LEDGER_TYPE_TEXT, item.entry_type) ? LEDGER_TYPE_TEXT[item.entry_type] : item.entry_type;
  const ship = item.entry_type === "SHIP";
  return [
    alertTimeText(item.created_at, now), type, delta,
    hidden ? LEDGER_TEXT.hidden : String(item.qty_after), reason,
    ship ? LEDGER_TEXT.auto : (item.actor || LEDGER_TEXT.none),
    ship && item.trip_id != null ? String(item.trip_id) : LEDGER_TEXT.none,
    item.close_id != null ? `마감 ${item.close_id}` : LEDGER_TEXT.none,
  ];
}

// 재고 이력 읽기 답: lg = {productId, seq, items, nextBefore, error, loading}. 늦은 답(seq가 다름)은 버림
export function ledgerReply(lg, seq, status, body) {
  if (seq !== lg.seq) return lg;
  if (status === 200 && body) {
    return { ...lg, loading: false, items: [...lg.items, ...(body.items || [])], nextBefore: body.next_before ?? null, error: "" };
  }
  return { ...lg, loading: false, error: LEDGER_TEXT.failed };
}

// 재고 이력 칸은 관리자 · 개발자 역할에게만 보임
export function ledgerVisible(s) {
  return s.role === "ADMIN" || s.role === "DEV";
}

export function resolveAdminPage(hash, testAccess) {
  if (!hash || (hash === "#test" && testAccess === "pending")) return { page: "status", replaceHash: null };
  if (["#status", "#orders", "#robots", "#stock"].includes(hash) || (hash === "#test" && testAccess === "allowed")) {
    return { page: hash.slice(1), replaceHash: null };
  }
  return { page: "status", replaceHash: "#status" };
}

export function adminAlertBadge(alerts) {
  return { count: alerts.length, hasError: alerts.some(a => a.level === "ERROR") };
}

export function resetLedgerRead(lg) {
  return { productId: lg.productId, seq: lg.seq + 1, items: [], nextBefore: null, loading: false, error: "" };
}

export function currentCardAction(s, target, id, command, kind) {
  const trip = target === "trip";
  const item = trip ? s.trips[id] : s.robots.find(r => r.robot_id === id);
  if (!item) return null;
  const view = commandView(s, id, target, trip ? item.status : item.fsm_state);
  if (!view.show || !view.enabled) return null;
  return view.buttons.find(b => b.command === command && b.kind === kind && !b.disabled) || null;
}
