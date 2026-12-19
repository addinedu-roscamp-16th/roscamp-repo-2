// ---- 관리자 현황 화면: 상태 하나를 들고, 메시지마다 state.js를 불러 다시 그림 ----
import { readParams, openSource, makeUuid } from "../common/source.js";
import { modeText, OUTBOUND_TEXT, OUTBOUND_REASONS, productName, SWITCH_PANEL_TEXT, SWITCH_CANCEL_BUTTON_LABEL,
  ABORT_BUTTON_LABEL, ABORT_STAGES, ABORT_CHECK_TEXT, ABORT_INTRO_TEXT, ABORT_DIALOG_TEXT, ABORT_ERROR_TEXT,
  TEST_SCREEN_TEXT, TEST_ERROR_TEXT, LEDGER_TEXT, forceValueText, forceKeyText, ESTOP_TEXT, REINSTATE_HOLD_NOTE } from "../common/words.js";
import { initialState, applyMessage, columns, robotCards, centralBadge,
  startCommand, applyCommandReply, applyCommandCheck, commandView, commandRetry, commandsToCheck, COMMAND_WAIT_MS, sendWithSlowMark, dialogSlowText,
  runModeButton, runModeBadge, runModeRequest, applyRunModeReply, alertItems,
  confirmOf, reinstateBlockedByHold, reinstateSendBlocked, isolationZones, markMissingForm, manualShipForm, canSend, sendPayload,
  outboundToOpen, outboundForm, outboundResult, outboundKey, OUTBOUND_WAIT_MS,
  closeView, outboundAllowed, closeStartSig, closeRequestKey, countPayload, keepDrafts, savedCountsFor, needsRefill, refillDraft, sentFields, settleSaved, unsavedRows, leaveWarning, stockText, recountWarning, confirmAlertRows, closeAlertRowView, closeErrorText, countRowState, RECOUNT_WARN_TEXT, COUNT_GUIDE_TEXT, closeConfirmText, confirmCountsOf, ledgerHidden, ledgerNote, ledgerCells, ledgerReply, ledgerVisible, CLOSE_REASONS, ALERT_RESOLUTIONS, CLOSE_START_CONFIRM,
  applyRole, modeButtons, systemModeRequest, applySystemModeReply, cancelRequest, applyCancelReply, switchView, testBanner,
  abortRowsVisible, abortPayload, abortResultText, abortKey, abortPlaced,
  testMenuVisible, testRows, forceConfirm, forcePayload, chargeEndPayload, chargeEndConfirm, testResultText, testKey, testBusy,
  estopPanel, startRelease, estopReleaseRequest, releaseResultText, startEstopPress, finishEstopPress, estopPressView, runModeNote, ESTOP_KEY } from "./state.js";

const $ = (id) => document.getElementById(id);
function h(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

const params = readParams(location.search);
let s = initialState();
let gotState = false;
// 재고 이력: fresh = 지금 연결에서 첫 스냅샷을 받았는가(연결이 끊기면 false)
let fresh = false;
let connOpen = false;   // 연결이 열려 있는 동안만 스냅샷이 fresh를 켬(끊긴 중 reloadSnapshot 제외)
let lg = { productId: null, seq: 0, items: [], nextBefore: null, error: "", loading: false };
let connText = "연결 중", connTone = "wait";
let source = null;
// 관리자 계정: 주소의 ?account=, 데모면 1. 없으면 버튼 대신 안내
const accountId = params.account || (params.demo ? 1 : null);
// 열린 확인 창: {key, target("trip" · "robot"), command, kind(창 종류), card, requestId(창을 열 때 만든 UUID),
//   confirm(confirmOf), inputs({상품 id: 입력 값}, 수량 창만), locked(한 번 보낸 뒤 수량 고정), sending,
//   sent(처음 보낼 때 만든 {body, sentMissing, preview}: 같은 키로 다시 보낼 때 그대로 씀)}
let dlg = null;

const COLS = [
  ["action", "조치 필요", "c-action"],
  ["progress", "진행 중", "c-progress"],
  ["received", "접수됨", "c-received"],
  ["done", "완료", "c-done"],
];

// ---- 명령 버튼 · 결과 글 (카드 안에 붙임). 버튼은 state.js가 고름(한 키에 여럿이면 함께 꺼짐) ----
function commandBox(key, target, status, head, card = null) {
  const v = commandView(s, key, target, status);
  if (!v.show && v.text === null) return null;
  const box = h("div", "cmd");
  if (v.show) {
    if (accountId === null) box.append(h("div", "cmd-note", "주소에 ?account=번호를 붙여 주세요"));
    else {
      const row = h("div", "cmd-btns");
      for (const bt of v.buttons) {
        const b = h("button", "cmd-btn", bt.label);
        b.type = "button"; b.disabled = !v.enabled || !!bt.disabled;
        b.onclick = () => openConfirm({ key, target, command: bt.command, kind: bt.kind, label: bt.label, head, card });
        row.append(b);
      }
      box.append(row);
      if (v.note) box.append(h("div", "cmd-note", v.note));
      for (const n of v.buttonNotes) box.append(h("div", "cmd-note", n));   // 꺼진 버튼의 까닭
    }
  }
  if (v.text !== null) {
    const t = h("div", "cmd-text", v.text);
    t.dataset.cmd = key;
    box.append(t);
  }
  return box;
}

// 확인 창의 응답 늦음 줄(C-2): 글이 없으면(null) 숨김. 판단은 state.js dialogSlowText
function showSlow(id, text) {
  $(id).hidden = !text;
  $(id).textContent = text || "";
}

// ---- 확인 창: 열 때 키 하나, [보내기]를 다시 눌러도 같은 키, 닫았다 열면 새 키 ----
function openConfirm(d) {
  const confirm = confirmOf(d.kind, d.card, d.target === "robot" && reinstateBlockedByHold(s, d.key));
  dlg = { ...d, confirm, inputs: {}, locked: false, sending: false, requestId: makeUuid(globalThis.crypto) };
  $("dlg-title").textContent = d.label;
  $("dlg-head").textContent = d.head;
  $("dlg-lines").replaceChildren(...confirm.lines.map(t => h("li", null, t)));
  $("dlg-check-box").hidden = !confirm.check;
  $("dlg-check-text").textContent = confirm.check || "";
  $("dlg-check").checked = false;
  buildMissingRows();
  buildPodeRows();
  $("dlg-error").hidden = true;
  refreshDialog();
  $("dlg").showModal();
}
function closeConfirm() { dlg = null; $("dlg").close(); }

// [보충 불가] 수량 칸: 남은 수가 있는 상품만, 기본 0, 범위 0 ~ 남은 수
function buildMissingRows() {
  const box = $("dlg-rows");
  const missing = dlg.kind === "mark_missing";
  box.hidden = !missing;
  $("dlg-preview").hidden = !missing;
  if (!missing) { box.replaceChildren(); return; }
  const form = markMissingForm(s, dlg.key, dlg.inputs);
  box.replaceChildren(...form.rows.map(r => {
    const row = h("label", "dlg-row");
    const input = h("input", "dlg-num");
    input.type = "number"; input.min = "0"; input.max = String(r.remaining); input.step = "1"; input.value = "0";
    input.dataset.product = String(r.productId);
    input.oninput = () => { dlg.inputs[r.productId] = input.value; refreshDialog(); };
    row.append(h("span", "dlg-row-name", r.name), input, h("span", "dlg-row-max", `/ 남은 ${r.remaining}`));
    return row;
  }));
}

// [수동 출고 완료] Pode 고르기: 받은 Pode 이름마다 라디오(이름 dlg-pode). 고르면 dlg.pode를 두고 글을 다시 그림
function buildPodeRows() {
  const box = $("dlg-podes");
  const manual = dlg.kind === "manual_ship";
  box.hidden = !manual;
  if (!manual) { box.replaceChildren(); return; }
  const form = manualShipForm(s, dlg.pode);
  const legend = h("legend", null, "Pode");
  const rows = form.podes.map(name => {
    const label = h("label", "dlg-pode");
    const radio = h("input");
    radio.type = "radio"; radio.name = "dlg-pode"; radio.value = name;
    radio.onchange = () => { dlg.pode = name; refreshDialog(); };
    label.append(radio, h("span", null, ` ${name}`));
    return label;
  });
  box.replaceChildren(legend, ...(rows.length ? rows : [h("span", "dlg-error", "Pode 목록을 받지 못했습니다.")]));
}

// 창의 [보내기] 켜짐 · "보낸 뒤" 글 · 범위 밖 칸 표시. 판단은 state.js(canSend · markMissingForm)
function dialogForm() {
  const missing = dlg.kind === "mark_missing" ? markMissingForm(s, dlg.key, dlg.inputs) : null;
  return { confirm: dlg.confirm, checked: $("dlg-check").checked, missing, sending: dlg.sending, locked: dlg.locked,
    kind: dlg.kind, pode: dlg.pode || null };
}
function refreshDialog() {
  if (!dlg) return;
  const form = dialogForm();
  if (form.missing) {
    // 한 번 보낸 뒤(잠김)는 처음 보낸 본문의 글을 보이고 범위 표시를 하지 않음(지금 남은 수와 다를 수 있음)
    const preview = dlg.sent ? dlg.sent.preview : form.missing.preview;
    $("dlg-preview").textContent = preview ? `보낸 뒤: ${preview}` : "0 ~ 남은 수 안의 정수를 넣으세요.";
    const okOf = Object.fromEntries(form.missing.rows.map(r => [String(r.productId), r.ok]));
    for (const input of $("dlg-rows").querySelectorAll("input")) {
      input.classList.toggle("bad", !dlg.locked && okOf[input.dataset.product] === false);
      input.disabled = dlg.locked;
    }
  }
  if (dlg.kind === "manual_ship") {
    // 고른 Pode의 건 · 예정 결과 글을 안전 문구 앞에 보임. 한 번 보낸 뒤(잠김)는 라디오를 끔
    const ms = manualShipForm(s, dlg.pode);
    $("dlg-lines").replaceChildren(...[...ms.lines, ...dlg.confirm.lines].map(t => h("li", null, t)));
    for (const r of $("dlg-podes").querySelectorAll("input")) { r.disabled = dlg.locked; r.checked = r.value === dlg.pode; }
  }
  $("dlg-send").disabled = !canSend(form);
  showSlow("dlg-slow", dialogSlowText(s, dlg.key, dlg.requestId));
}

async function checkCommand(key, requestId) {
  const c = s.commands[key];
  if (!c || c.phase !== "waiting" || c.requestId !== requestId) return;
  const g = await source.getCommand(requestId);
  setState(applyCommandCheck(s, key, g.status === 200 ? g.body : null));
}

// 상태를 바꾸고 그림. 그 사이 받아들여진 [보충 불가]가 있으면 반출 창을 엶(command_result · 30초 확인 둘 다)
function setState(next) {
  const prev = s;
  s = next;
  // 마감 중이면 대기열을 먼저 비우고(closeOutbound가 다음 창을 열지 않게) 열린 창을 닫음
  if (!outboundAllowed(s)) { obQueue.length = 0; if (ob) closeOutbound(); }
  render();
  if (outboundAllowed(s) && accountId !== null) for (const x of outboundToOpen(prev, s)) openOutbound(x);
}

// 202나 확정 거절(4xx)이면 창을 닫고, 망 오류 · 503이면 창을 열어 둔 채 같은 키로 다시 보내게 함.
// [보충 불가]는 본문에 mark_missing([{product_id, qty}])을 싣고, 한 번 보낸 뒤에는 수량을 고정(같은 키 = 같은 본문)
async function sendCommand() {
  if (!dlg || !source) return;
  const form = dialogForm();
  if (!canSend(form)) return;
  const d = dlg;
  const { key, command, kind, requestId } = d;
  // [다시 투입]: 창을 연 뒤 되살린 보류가 생겼으면 보내지 않고 까닭을 보임(같은 창 · 같은 요청 번호의 재전송은 통과, C-1)
  if (reinstateSendBlocked(s, d)) {
    $("dlg-error").textContent = REINSTATE_HOLD_NOTE;
    $("dlg-error").hidden = false;
    return;
  }
  // 본문 · 보낸 뒤 기대하는 못 담음 수는 처음 보낼 때 한 번 만들어 창에 둠(같은 키로 다시 보내도 그대로).
  // 기대하는 못 담음 수는 받아들여지면 반출 창이 씀
  d.sent = sendPayload(s, d, form, accountId);
  const body = d.sent.body;
  d.sending = true; d.locked = true;
  refreshDialog();
  $("dlg-error").hidden = true;
  s = startCommand(s, key, command, requestId, kind === "mark_missing" ? "mark_missing" : d.sent.variant || null, d.sent.sentMissing);
  render();
  const res = await sendWithSlowMark({ get: () => s, key, requestId, post: () => source.postCommand(command, body, requestId),
    onSlow: (n) => { s = n; render(); } });
  d.sending = false;
  s = applyCommandReply(s, key, res.status, res.body);
  render();
  if (commandRetry(s, key)) {
    if (dlg !== d) return;   // 그 사이 창을 닫았으면 그대로
    $("dlg-error").textContent = s.commands[key].phase === "error" ? `보내지 못함: ${s.commands[key].reason} (같은 창에서 다시 보내세요)` : "";
    $("dlg-error").hidden = false;
    refreshDialog();
    return;
  }
  if (dlg === d) closeConfirm();
  if (res.status === 202) setTimeout(() => checkCommand(key, requestId), COMMAND_WAIT_MS);
}

// ---- 재고 반출 창 (C-03 설계 4-5 · R4, PR ②). 판단은 state.js(outboundForm · outboundResult · outboundKey) ----
// ob: {tripId(null = 재고 줄), sentMissing, inputs([{productId, qty, reason}]), note, available({상품 id: 다시 읽은 가용}),
//   done · locked · keys · results(줄마다), openedAt, timer, reading, readFailed, sending}
let ob = null;
const obQueue = [];   // 창이 열려 있는 동안 받아들여진 다른 [보충 불가]

function openOutbound({ tripId, sentMissing }) {
  if (!outboundAllowed(s)) return;   // 마감 중에는 열지 않음
  if (ob) { obQueue.push({ tripId, sentMissing }); return; }
  ob = { tripId: tripId || null, sentMissing: sentMissing || null, inputs: [], note: "", available: {},
    done: [], locked: [], keys: [], results: [], openedAt: Date.now(), timer: null, reading: false, readFailed: false, sending: false };
  ob.inputs = outboundForm(s, obOpts()).rows.map(() => ({ productId: null, qty: "", reason: OUTBOUND_REASONS[0].value }));
  $("ob-title").textContent = OUTBOUND_TEXT.title;
  $("ob-head").textContent = ob.tripId ? OUTBOUND_TEXT.headTrip(ob.tripId) : OUTBOUND_TEXT.headStock;
  $("ob-note").value = "";
  buildOutboundRows();
  armWaitTimer();
  refreshOutbound();
  $("ob").showModal();
}
function closeOutbound() {
  if (ob) clearTimeout(ob.timer);
  ob = null;
  if ($("ob").open) $("ob").close();
  if (obQueue.length) openOutbound(obQueue.shift());
}
// 30초 뒤 다시 그려 아직 반영 전이면 [다시 읽기]를 보임
function armWaitTimer() {
  clearTimeout(ob.timer);
  const o = ob;
  ob.timer = setTimeout(() => { if (ob === o) refreshOutbound(); }, OUTBOUND_WAIT_MS);
}
function obOpts() {
  return { tripId: ob.tripId, sentMissing: ob.sentMissing, inputs: ob.inputs, note: ob.note, available: ob.available,
    done: ob.done, locked: ob.locked, waitedMs: Date.now() - ob.openedAt, readFailed: ob.readFailed };
}

// 줄 칸: 상품(고르는 줄이면 목록) · DB 재고 · 진행 중 · 뺄 수 / 가용 · 사유 · 결과. 값은 refreshOutbound가 채움
function buildOutboundRows() {
  const form = outboundForm(s, obOpts());
  $("ob-lines").replaceChildren(...form.lines.map(x => h("li", null, x)));
  $("ob-cols").replaceChildren(...OUTBOUND_TEXT.cols.map(c => h("th", null, c)));
  $("ob-rows").replaceChildren(...form.rows.map((r, i) => {
    const tr = h("tr");
    tr.dataset.row = String(i);
    const name = h("td", "ob-name");
    if (r.pick) {
      const sel = h("select", "ob-pick");
      sel.append(new Option(OUTBOUND_TEXT.pick, ""), ...form.choices.map(c => new Option(c.name, String(c.productId))));
      // 다른 상품을 고르면 앞 상품의 읽기 실패는 잊고 새 상품의 가용을 읽음
      sel.onchange = () => { ob.inputs[i].productId = sel.value === "" ? null : Number(sel.value); ob.readFailed = false; refreshOutbound(); };
      name.append(sel);
    } else name.textContent = r.name;
    const qty = h("input", "dlg-num ob-qty");
    qty.type = "number"; qty.min = "1"; qty.step = "1"; qty.value = "";
    qty.oninput = () => { ob.inputs[i].qty = qty.value; delete ob.results[i]; refreshOutbound(); };   // 옛 거절 글은 지움(비우면 "빼지 않음")
    const why = h("select", "ob-reason");
    why.append(...OUTBOUND_REASONS.map(x => new Option(x.label, x.value)));
    why.onchange = () => { ob.inputs[i].reason = why.value; refreshOutbound(); };
    const qtyCell = h("td");
    qtyCell.append(qty, h("span", "dlg-row-max ob-max"));
    const reasonCell = h("td");
    reasonCell.append(why);
    tr.append(name, h("td", "ob-stock"), h("td", "ob-held"), qtyCell, reasonCell, h("td", "ob-res"));
    return tr;
  }));
}

// 창 다시 그리기 · R4: 반영되면 가용을 서버에서 다시 읽고(needRead) 그 뒤에 [반출 등록]을 켬
function refreshOutbound() {
  if (!ob) return;
  const form = outboundForm(s, obOpts());
  const pendingBad = form.rows.some(r => !r.done && r.value !== null && !r.ok);
  for (const tr of $("ob-rows").querySelectorAll("tr")) {
    const i = Number(tr.dataset.row);
    const r = form.rows[i];
    const lock = ob.done[i] || ob.locked[i] || ob.sending;
    tr.querySelector(".ob-stock").textContent = r.stockQty === null ? "" : String(r.stockQty);
    tr.querySelector(".ob-held").textContent = r.held === null ? "" : String(r.held);
    tr.querySelector(".ob-max").textContent = r.available === null ? "" : ` / ${r.available}`;
    const qty = tr.querySelector(".ob-qty");
    qty.disabled = lock;
    if (r.available !== null) qty.max = String(r.available);
    qty.classList.toggle("bad", !r.done && r.value !== null && !r.ok);
    tr.querySelector(".ob-reason").disabled = lock;
    const pick = tr.querySelector(".ob-pick");
    if (pick) pick.disabled = lock;
    const res = tr.querySelector(".ob-res");
    const out = ob.results[i];
    // 비운 줄은 보내기 전부터 "빼지 않음"(깜빡 비운 칸을 [반출 등록] 전에 알아보게)
    res.textContent = out ? out.text : r.skip ? OUTBOUND_TEXT.skipped : "";
    res.className = "ob-res" + (out ? (out.done ? " ok" : " bad") : "");
  }
  // 다시 보낼 줄(망 오류 · 503)이 있으면 메모도 고정(같은 키 = 같은 본문)
  $("ob-note").disabled = ob.sending || ob.locked.some(Boolean);
  const hint = form.noteMissing ? OUTBOUND_TEXT.noteNeeded : pendingBad ? OUTBOUND_TEXT.rangeHint : "";
  $("ob-hint").textContent = hint;
  $("ob-hint").hidden = !hint;
  const status = ob.sending ? OUTBOUND_TEXT.sending : form.status;
  $("ob-status").textContent = status;
  $("ob-status").hidden = !status;
  $("ob-reread").textContent = OUTBOUND_TEXT.reread;
  $("ob-reread").hidden = !form.reread;
  const anyDone = ob.done.some(Boolean);
  $("ob-skip").textContent = ob.tripId && !anyDone ? OUTBOUND_TEXT.skipButton : OUTBOUND_TEXT.close;
  $("ob-send").textContent = OUTBOUND_TEXT.send;
  $("ob-send").disabled = !form.valid || ob.sending;
  if (form.needRead.length && !ob.reading && !ob.readFailed) readAvailable(form.needRead);
}

// GET /api/admin/stock/available로 상품마다 가용을 다시 읽음. 하나라도 실패하면 [다시 읽기]
async function readAvailable(ids) {
  const o = ob;
  o.reading = true;
  let failed = false;
  for (const id of ids) {
    const g = await source.getAvailable(id);
    if (g.status === 200 && g.body && Number.isInteger(g.body.available_qty)) o.available[id] = g.body.available_qty;
    else failed = true;
  }
  o.reading = false;
  o.readFailed = failed;
  if (ob === o) refreshOutbound();
}

// [다시 읽기]: 아직 반영 전이면 스냅샷을 다시 받아(놓친 trip_changed) 30초를 다시 셈, 반영 뒤면 가용을 다시 읽음
function onOutboundReread() {
  if (!ob || !source) return;
  const form = outboundForm(s, obOpts());
  if (!form.ready) {
    ob.openedAt = Date.now();
    armWaitTimer();
    source.reloadSnapshot();
  } else {
    ob.readFailed = false;
    for (const r of form.rows) if (!r.done && r.productId !== null) delete ob.available[r.productId];
  }
  refreshOutbound();
}

// [반출 등록]: 상품마다 따로 보내고 줄마다 결과. 줄 키는 outboundKey(본문이 같고 아직 등록 전이면 같은 키)
async function sendOutbound() {
  if (!ob || !source || ob.sending) return;
  const form = outboundForm(s, obOpts());
  if (!form.valid) return;
  const o = ob;
  o.sending = true;
  refreshOutbound();
  const note = o.note.trim();
  for (const it of form.items) {
    const body = { account_id: accountId, product_id: it.product_id, qty: it.qty, reason: it.reason };
    if (note) body.note = note;
    if (o.tripId) body.trip_id = o.tripId;
    const k = outboundKey(o.keys[it.index], body, () => makeUuid(globalThis.crypto));
    o.keys[it.index] = k;
    const res = await source.postOutbound(body, k.key);
    const r = outboundResult(res.status, res.body);
    o.results[it.index] = r;
    o.done[it.index] = r.done;
    o.locked[it.index] = r.retry;
    if (r.done) k.done = true;
    if (r.availableQty !== null) o.available[it.product_id] = r.availableQty;
    if (ob === o) refreshOutbound();
  }
  o.sending = false;
  if (ob === o) refreshOutbound();
}

function onStockOutClick() {
  if (accountId === null || !gotState) return;
  openOutbound({ tripId: null, sentMissing: null });
}

// 작업 모드 버튼: 누를 때마다 새 키. 보내기 실패면 오류를 버튼 옆에 남기고 다시 누르게 함
let runModeSending = false;
async function onRunModeClick() {
  if (!source || runModeSending) return;
  const req = runModeRequest(s, (text) => window.confirm(text));
  if (!req) return;
  runModeSending = true;
  render();
  const res = await source.postRunMode({ account_id: accountId, mode: req.mode }, makeUuid(globalThis.crypto));
  runModeSending = false;
  s = applyRunModeReply(s, res.status, res.body);
  render();
}

// ---- 운영 모드 전환 (7회차 C-15 TM-01 · TM-05 · TM-06, 설계 3-4). 판단은 state.js ----
// 전환 버튼: 누를 때마다 새 키(작업 모드 버튼과 같음). 보내기 실패면 글을 버튼 옆에 남김
let switchSending = false;
async function onModeSwitchClick(to) {
  if (!source || switchSending || accountId === null) return;
  const req = systemModeRequest(s, to, (text) => window.confirm(text));
  if (!req) return;
  switchSending = true;
  render();
  const res = await source.postSystemMode({ account_id: accountId, mode: req.mode }, makeUuid(globalThis.crypto));
  switchSending = false;
  s = applySystemModeReply(s, res.status, res.body);
  render();
  // 답과 WS work_state의 순서가 엇갈려도 지금 상태로 맞춤(마감 요청 뒤와 같음)
  if (res.status === 202) source.reloadSnapshot();
}

// 전환 취소 버튼: 누를 때마다 새 키. 409(이미 시작 · 전환 없음)여도 지금 상태로 맞춤
let cancelSending = false;
async function onSwitchCancelClick() {
  if (!source || cancelSending || accountId === null) return;
  if (!cancelRequest(s, (text) => window.confirm(text))) return;
  cancelSending = true;
  render();
  const res = await source.cancelSystemMode({ account_id: accountId }, makeUuid(globalThis.crypto));
  cancelSending = false;
  s = applyCancelReply(s, res.status, res.body);
  render();
  if (res.status === 202 || res.status === 409) source.reloadSnapshot();
}

// 역할 읽기: 열 때와 WS가 다시 붙을 때마다 한 번(관리자 WS는 계정을 보지 않아, 전환으로 DB가 바뀌어도
// 지금 DB의 역할을 다시 읽음). 망 오류면 지난 역할 그대로(다음 연결 때 다시 읽음). 늦게 온 앞 읽기는 버림
let roleSeq = 0;
async function readRole() {
  if (!source) return;
  const seq = ++roleSeq;
  if (accountId === null) { s = applyRole(s, null); render(); return; }
  const r = await source.getSnapshot();
  if (seq !== roleSeq) return;
  if (r.status === 200 && r.body) s = applyRole(s, r.body.role);
  else if (r.status === 404) s = applyRole(s, null);
  render();
}

// [중단] (TM-03): 확인 창 하나. 열 때 키 하나, 같은 창에서 다시 보내면 같은 키. 결과는 기존 관리 명령 결과(commands)를 씀
let ab = null;   // {tripId, key, requestId, sending}
function abortBusy(tripId) {
  const c = s.commands[abortKey(tripId)];
  return !!(c && (c.phase === "sending" || c.phase === "waiting"));
}
function openAbort(tripId) {
  ab = { tripId, key: abortKey(tripId), requestId: makeUuid(globalThis.crypto), sending: false };
  $("ab-title").textContent = ABORT_DIALOG_TEXT.title;
  $("ab-head").textContent = SWITCH_PANEL_TEXT.trip(tripId);
  $("ab-intro").textContent = ABORT_INTRO_TEXT(abortPlaced(s, tripId));
  $("ab-stage-text").textContent = ABORT_DIALOG_TEXT.stage;
  $("ab-stage").replaceChildren(h("option", null, ABORT_DIALOG_TEXT.stagePick), ...ABORT_STAGES.map(([v, text]) => {
    const o = h("option", null, text); o.value = v; return o;
  }));
  $("ab-stage").options[0].value = "";
  $("ab-note-text").textContent = ABORT_DIALOG_TEXT.note;
  $("ab-note").value = "";
  $("ab-check").checked = false;
  $("ab-check-text").textContent = ABORT_CHECK_TEXT;
  $("ab-cancel").textContent = ABORT_DIALOG_TEXT.cancel;
  $("ab-send").textContent = ABORT_DIALOG_TEXT.send;
  $("ab-send").disabled = false;
  $("ab-error").hidden = true;
  showSlow("ab-slow", null);
  $("ab").showModal();
}
function closeAbort() { ab = null; $("ab").close(); }
async function sendAbort() {
  if (!ab || !source || ab.sending) return;
  const p = abortPayload({ accountId, tripId: ab.tripId, checked: $("ab-check").checked, stage: $("ab-stage").value,
    note: $("ab-note").value }, s);
  if (p.error) { $("ab-error").textContent = p.error; $("ab-error").hidden = false; return; }
  const d = ab;
  d.sending = true;
  $("ab-send").disabled = true;
  $("ab-error").hidden = true;
  s = startCommand(s, d.key, "abort_trip", d.requestId);
  render();
  const res = await sendWithSlowMark({ get: () => s, key: d.key, requestId: d.requestId,
    post: () => source.postCommand("abort_trip", p, d.requestId), onSlow: (n) => { s = n; render(); } });
  d.sending = false;
  s = applyCommandReply(s, d.key, res.status, res.body);
  render();
  if (commandRetry(s, d.key)) {   // 망 오류 · 503: 창을 열어 둔 채 같은 키로 다시
    if (ab !== d) return;
    $("ab-error").textContent = ABORT_ERROR_TEXT.NETWORK;
    $("ab-error").hidden = false;
    $("ab-send").disabled = false;
    return;
  }
  if (ab === d) closeAbort();
  if (res.status === 202) setTimeout(() => checkCommand(d.key, d.requestId), COMMAND_WAIT_MS);
}
$("ab-cancel").onclick = closeAbort;
$("ab-send").onclick = sendAbort;

function renderModeSwitch() {
  const tb = testBanner(s);
  $("test-banner").hidden = tb === null;
  $("test-banner").textContent = tb ? tb.text : "";
  $("mode-switch").replaceChildren(...modeButtons(s).map(b => {
    const e = h("button", "btn-switch", b.label);
    e.type = "button";
    e.disabled = !gotState || accountId === null || switchSending;
    e.onclick = () => onModeSwitchClick(b.to);
    return e;
  }));
  $("mode-switch-error").hidden = !s.switchError;
  $("mode-switch-error").textContent = s.switchError;
  // 전환 중 칸: 단계 글 · 막는 운반 건 줄 · 빠진 것과 할 일(60초 뒤 · ④에서 멈춤)
  const v = switchView(s);
  $("switch-box").hidden = v === null;
  $("switch-title").textContent = SWITCH_PANEL_TEXT.title;
  if (!v) { $("switch-panel").replaceChildren(); return; }
  const rows = h("ul", "cl-list");
  const abortable = abortRowsVisible(s);
  rows.append(...v.rows.map(r => {
    const li = h("li", null, [SWITCH_PANEL_TEXT.trip(r.tripId), r.statusText, r.reasonText].filter(Boolean).join(" · "));
    if (!abortable) return li;
    const btn = h("button", "btn-switch", ABORT_BUTTON_LABEL);
    btn.type = "button";
    btn.disabled = !gotState || accountId === null || abortBusy(r.tripId);
    btn.onclick = () => openAbort(r.tripId);
    li.append(" ", btn);
    const text = abortResultText(s, r.tripId);
    if (text !== null) li.append(h("span", "sw-abort-text", text));
    return li;
  }));
  const missing = h("ul", v.stuck ? "cl-blockers sw-stuck" : "cl-blockers");
  missing.append(...v.missingTexts.map(t => h("li", null, t)));
  const cancel = h("button", "btn-switch", SWITCH_CANCEL_BUTTON_LABEL);
  cancel.type = "button";
  cancel.hidden = !cancelRequest(s, () => true);
  cancel.disabled = !gotState || accountId === null || cancelSending;
  cancel.onclick = onSwitchCancelClick;
  $("switch-panel").replaceChildren(h("div", "cl-status", `${v.fromTo} · ${v.phaseText}`), rows, missing, cancel);
}

// ---- 시험 화면 (7회차 C-15 TM-13, 설계 3-6). 판단은 state.js(testRows · forceConfirm · forcePayload · testResultText) ----
// page: "status"(현황) · "test"(시험). 시험 메뉴가 사라지면(정상 운영 · 전환 · 역할) 현황으로 돌아감
let page = "status";
// 열린 확인 창: {robotId, kind(CONDITION · STATE · CLEAR · CHARGE_END), label, requestId(창을 열 때 만든 UUID),
//   sending, sent(처음 보낸 {path, body}: 같은 창에서 다시 보낼 때 그대로 씀)}
let tf = null;
let testSig = "";   // 지금 그려 둔 로봇 줄의 값(같으면 다시 그리지 않음)
const rowOf = (robotId) => testRows(s).find(r => r.robotId === robotId);

function showPage(next) {
  page = next === "test" && testMenuVisible(s) ? "test" : "status";
  render();
}

function openTest(robotId, kind, label) {
  const row = rowOf(robotId);
  tf = { robotId, kind, label, requestId: makeUuid(globalThis.crypto), sending: false, sent: null };
  $("tf-title").textContent = label;
  $("tf-head").textContent = robotId;
  $("tf-key-text").textContent = TEST_SCREEN_TEXT.key;
  const choices = row.choices.filter(c => c.kind === kind);
  $("tf-key").replaceChildren(...choices.map(c => { const o = h("option", null, forceKeyText(c.key)); o.value = c.key; return o; }));
  $("tf-key-box").hidden = !choices.length;
  $("tf-cancel").textContent = TEST_SCREEN_TEXT.cancel;
  $("tf-send").textContent = TEST_SCREEN_TEXT.send;
  $("tf-error").hidden = true;
  buildTestValue();
  $("tf").showModal();
}
function closeTest() { tf = null; if ($("tf").open) $("tf").close(); }

// 값 칸: 고른 키의 규칙대로. int>=1 숫자 칸, any 사유 글 칸, one_of 고르기, empty · 해제 · 충전 끝내기는 없음
function choiceOf() {
  const row = rowOf(tf.robotId);
  return row.choices.find(c => c.kind === tf.kind && c.key === $("tf-key").value) || null;
}
function buildTestValue() {
  const c = choiceOf();
  const rule = c ? c.rule : "empty";
  const input = $("tf-value"), pick = $("tf-value-pick");
  $("tf-value-box").hidden = rule === "empty";
  input.hidden = rule.startsWith("one_of:");
  pick.hidden = !input.hidden;
  input.value = rule === "int>=1" ? "1" : "";
  if (rule === "int>=1") { input.type = "number"; input.min = "1"; input.step = "1"; } else { input.type = "text"; input.removeAttribute("min"); }
  $("tf-value-text").textContent = rule === "any" ? TEST_SCREEN_TEXT.reason : TEST_SCREEN_TEXT.value;
  const values = rule.startsWith("one_of:") ? rule.slice("one_of:".length).split(",") : [];
  pick.replaceChildren(...values.map(v => { const o = h("option", null, forceValueText(c.key, v, s.products)); o.value = v; return o; }));
  refreshTest();
}
function testValue() {
  return $("tf-value-pick").hidden ? $("tf-value").value : $("tf-value-pick").value;
}
// 지금 값 → 바꿀 값 글과 [보내기] 켜짐. 한 번 보낸 뒤에는 칸을 고정(같은 키 = 같은 본문)
function refreshTest() {
  if (!tf) return;
  const row = rowOf(tf.robotId);
  const v = tf.kind === "CHARGE_END" ? chargeEndConfirm(row)
    : forceConfirm(row, tf.kind, tf.kind === "CLEAR" ? "" : $("tf-key").value, tf.kind === "CLEAR" ? "" : testValue(), s.products);
  const pv = $("tf-preview");
  pv.textContent = v.error ? v.error : `${v.target} · ${TEST_SCREEN_TEXT.now}: ${v.nowText} → ${TEST_SCREEN_TEXT.next}: ${v.nextText}`;
  pv.classList.toggle("dlg-error", !!v.error);
  for (const id of ["tf-key", "tf-value", "tf-value-pick"]) $(id).disabled = !!tf.sent;
  $("tf-send").disabled = !!v.error || tf.sending || !source || accountId === null;
  showSlow("tf-slow", dialogSlowText(s, testKey(tf.robotId), tf.requestId));
}

async function sendTest() {
  if (!tf || !source || tf.sending || accountId === null) return;
  const d = tf;
  if (!d.sent) {
    const row = rowOf(d.robotId);
    if (d.kind === "CHARGE_END") d.sent = { path: "charge_end", command: "charge_end", body: chargeEndPayload(accountId, d.robotId) };
    else {
      const key = d.kind === "CLEAR" ? "" : $("tf-key").value, value = d.kind === "CLEAR" ? "" : testValue();
      if (forceConfirm(row, d.kind, key, value, s.products).error) return;
      d.sent = { path: "force", command: "force_input", body: forcePayload(accountId, d.robotId, d.kind, key, value) };
    }
  }
  const key = testKey(d.robotId);
  d.sending = true;
  $("tf-error").hidden = true;
  refreshTest();
  s = startCommand(s, key, d.sent.command, d.requestId);
  render();
  const res = await sendWithSlowMark({ get: () => s, key, requestId: d.requestId,
    post: () => source.postTest(d.sent.path, d.sent.body, d.requestId), onSlow: (n) => { s = n; render(); } });
  d.sending = false;
  s = applyCommandReply(s, key, res.status, res.body);
  render();
  if (commandRetry(s, key)) {   // 망 오류 · 503: 창을 열어 둔 채 같은 키로 다시
    if (tf !== d) return;
    $("tf-error").textContent = res.status === 0 ? TEST_ERROR_TEXT.NETWORK : TEST_ERROR_TEXT.BUSY;
    $("tf-error").hidden = false;
    refreshTest();
    return;
  }
  if (tf === d) closeTest();
  if (res.status === 202) setTimeout(() => checkCommand(key, d.requestId), COMMAND_WAIT_MS);
}
$("tf-key").onchange = () => { if (tf) buildTestValue(); };
$("tf-value").oninput = refreshTest;
$("tf-value-pick").onchange = refreshTest;
$("tf-cancel").onclick = closeTest;
$("tf-send").onclick = sendTest;
$("tf").addEventListener("cancel", () => { tf = null; });   // Esc
$("m-status").onclick = () => showPage("status");
$("m-test").onclick = () => showPage("test");

function renderTest() {
  const visible = testMenuVisible(s);
  if (!visible && page === "test") page = "status";
  if (!visible && tf && !tf.sending) closeTest();   // 시험 모드가 끝나거나 전환이 시작되면 창을 닫음(서버도 막음)
  $("m-test").hidden = !visible;
  $("m-test").textContent = TEST_SCREEN_TEXT.menu;
  $("m-status").className = page === "status" ? "m-on" : "m-off m-tab";
  $("m-test").className = page === "test" ? "m-on" : "m-off m-tab";
  $("status-view").hidden = page !== "status";
  $("test-view").hidden = page !== "test";
  if (page !== "test") return;
  $("test-title").textContent = TEST_SCREEN_TEXT.title;
  $("test-cols").replaceChildren(...TEST_SCREEN_TEXT.cols.map(c => h("th", null, c)));
  // 로봇 줄은 초당 여러 번 오므로(배터리 · 위치), 보이는 값이 바뀔 때만 다시 그림(그리는 사이 누른 버튼이 사라지지 않게)
  const rows = testRows(s).map(r => ({ ...r, busy: testBusy(s, r.robotId), text: testResultText(s, r.robotId) }));
  const sig = JSON.stringify([rows, gotState, accountId]);
  if (sig === testSig) return;
  testSig = sig;
  $("test-rows").replaceChildren(...rows.map(r => {
    const tr = h("tr");
    tr.dataset.robot = r.robotId;
    const btns = h("div", "test-btns");
    for (const b of r.buttons) {
      const e = h("button", "cmd-btn", b.label);
      e.type = "button";
      e.disabled = !gotState || accountId === null || r.busy;
      e.onclick = () => openTest(r.robotId, b.kind, b.label);
      btns.append(e);
    }
    const act = h("td");   // 계정이 없으면 역할을 몰라 시험 메뉴 자체가 숨음
    act.append(btns);
    if (r.text !== null) act.append(h("div", "test-result", r.text));
    tr.append(h("td", "r-name", r.robotId), h("td", null, r.modeText), h("td", null, r.stateText),
      h("td", "test-forced", r.forcedTexts.length ? r.forcedTexts.join(" · ") : TEST_SCREEN_TEXT.none), act);
    return tr;
  }));
}

// ---- 재고 마감 패널 (C-13). 판단은 state.js(closeView · countPayload · recountWarning · confirmAlertRows) ----
// cl: {drafts({상품 id: {text, reason, note, touched, qtyTouched, pairTouched}}), error, result(확정 답), alertRows(확정이 막혔을 때 알림 줄),
//   key({sig, key, retry}: 요청 키. 망 오류 · 503 뒤 같은 요청이면 같은 키, 그 밖은 새 키), busy,
//   confirming(확정 절차가 도는 중: 실사를 다시 읽고 확인 창을 거쳐 보내는 동안. 이 사이 [확정] · [저장]을 막음),
//   tableKey(입력 표를 만든 때의 열 구성 서명), tableClose(입력 표가 속한 마감 번호. 바뀌면 앞 마감 입력을 버림),
//   refilledFor(저장된 수량을 입력 칸에 다시 채운 마감 번호. 같은 마감은 한 번만 채움)}
const cl = { drafts: {}, error: "", result: null, alertRows: null, key: null, busy: false, confirming: false, tableKey: "", tableClose: null, refilledFor: null };
const clBtn = (id, text, onclick) => { const b = h("button", "cl-btn", text); b.id = id; b.type = "button"; b.onclick = onclick; return b; };

// 상품 번호 → 화면 이름 (확정이 막힌 까닭에 상품 이름을 붙일 때)
const productNames = () => Object.fromEntries(s.products.map(p => [p.product_id, productName(p)]));

function buildClosePanel() {
  const box = $("close-panel");
  box.append(h("div", "cl-status"), h("div", "cl-note"), h("ul", "cl-list"), h("ul", "cl-blockers"));
  const btns = h("div", "cl-btns");
  btns.append(clBtn("cl-start", "마감 시작", onCloseStart), clBtn("cl-open", "실사 열기", onCloseOpen),
    clBtn("cl-cancel", "마감 취소", onCloseCancel));
  const count = h("div", "cl-count");
  count.id = "cl-count";
  const table = h("table", "ob-table");
  const head = h("tr");
  head.append(...["상품", "센 수량", "사유", "메모", "저장 상태"].map(c => h("th", null, c)));
  const thead = h("thead"); thead.append(head);
  const body = h("tbody"); body.id = "cl-rows";
  table.append(thead, body);
  const warn = h("p", "cl-warn", RECOUNT_WARN_TEXT);
  warn.id = "cl-warn";
  const cbtns = h("div", "cl-btns");
  cbtns.append(clBtn("cl-save", "저장", onCloseSave), clBtn("cl-confirm", "확정", () => confirmFlow(null)));
  count.append(h("p", "cl-guide", COUNT_GUIDE_TEXT), table, warn, cbtns);
  const result = h("div", "cl-result"); result.id = "cl-result";
  const err = h("p", "cl-error"); err.id = "cl-error";
  box.append(btns, count, result, err);
  $("cl-alert-cancel").onclick = () => { $("cl-alerts").close(); };
  $("cl-alert-send").onclick = () => {
    const rows = cl.alertRows;
    $("cl-alerts").close();
    confirmFlow(rows.map(r => ({ alert_id: r.alert_id, resolution: r.resolution })));
  };
}

// 요청 키: 같은 요청(sig)이 망 오류 · 503으로 끝났으면 같은 키로 다시, 그 밖은 새 키
function closeKey(sig) {
  cl.key = closeRequestKey(cl.key, sig, () => makeUuid(globalThis.crypto));
  return cl.key;
}

// 마감 요청 하나를 보내고 결과를 돌려줌. 오류면 글을 남기고 null
async function closeRequest(method, path, body, sig) {
  if (!source || cl.busy) return null;
  cl.busy = true; cl.error = ""; renderClose();
  const k = closeKey(sig);
  const res = await source.closeCall(method, path, { account_id: accountId, ...body }, k.key);
  cl.busy = false;
  k.retry = res.status === 0 || res.status === 503;
  if (res.status !== 202) { cl.error = closeErrorText(res.status, res.body, productNames()); renderClose(); return { fail: res }; }
  cl.error = "";
  source.reloadSnapshot();   // 단계 · 입력 상태를 바로 맞춤(WS 알림도 오지만 놓쳐도 됨)
  renderClose();
  return { ok: res.body };
}

async function onCloseStart() {
  if (!window.confirm(CLOSE_START_CONFIRM)) return;
  cl.result = null; cl.drafts = {};
  await closeRequest("POST", "", {}, closeStartSig(s.close));
}
async function onCloseOpen() { await closeRequest("POST", `/${s.close.close_id}/counting`, {}, "counting"); }
async function onCloseCancel() {
  const memo = window.prompt("마감을 취소합니다. 메모를 남기려면 적어 주세요(비워도 됩니다).", "");
  if (memo === null) return;
  const note = memo.trim();
  await closeRequest("POST", `/${s.close.close_id}/cancel`, note ? { note } : {}, `cancel:${note}`);
}
async function onCloseSave() {
  const rows = (s.products || []).map(p => ({ product_id: p.product_id, ...(cl.drafts[p.product_id] || { text: "", qtyTouched: false, reason: "", note: "", touched: false, pairTouched: false }) }));
  const pay = countPayload(rows);
  if (pay.error) { cl.error = pay.error; renderClose(); return; }
  const closeId = s.close.close_id;
  const sent = sentFields(pay, cl.drafts);
  const r = await closeRequest("PUT", `/${closeId}/counts`, pay, `counts:${JSON.stringify(pay)}`);
  // 답을 기다리는 사이 다른 탭이 마감을 바꿨으면(취소 · 새 마감) 앞 마감의 답으로 지금 마감 상태를 덮지 않음
  if (r && r.ok && s.close && s.close.close_id === closeId) {
    // 보낸 값과 같은 칸만 손댐 표시를 내림(저장 중에 고친 칸은 다음 저장에 실림). 서버가 알려 준 상태로 바꿈
    cl.drafts = settleSaved(cl.drafts, sent);
    const items = r.ok.items || [];
    s = s.closeCountsFor === closeId
      ? { ...s, closeCounts: mergeCounts(s.closeCounts, items) }
      : { ...s, closeCounts: items, closeCountsFor: closeId };
    renderClose();
  }
}
function mergeCounts(old, items) {
  const by = Object.fromEntries(old.map(c => [c.product_id, c]));
  for (const c of items) by[c.product_id] = c;
  return Object.values(by);
}
// [확정] 버튼(alerts = null)과 알림 처리 창의 [보내기]가 함께 쓰는 절차. 누른 때의 마감 번호를 잡고,
// 실사를 다시 읽어 확인 창에 센 수량을 보여 준 뒤, 잡아 둔 번호로 보냄. 열린 알림에 막히면 처리 사유를 고르는 창을 열고 새 키로 다시 보냄
async function confirmFlow(alerts) {
  if (cl.busy || cl.confirming || !s.close) return;
  const closeId = s.close.close_id;
  cl.confirming = true;
  try {
    renderClose();
    const r = source ? await source.getSnapshot() : null;
    const got = confirmCountsOf(r && r.status === 200 ? r.body : null, closeId);
    if (got.error) {
      cl.error = got.error;   // 이 글은 다음 마감 요청 때 지워짐. 그 사이 다른 탭이 확정해도 남아 있음(이 PR 전부터 같은 동작, 두고 씀)
      if (source) source.reloadSnapshot();   // 번호 · 단계가 어긋났거나 읽기 실패: 화면을 새로 읽음(문구에 기대지 않음)
      return;
    }
    const unsaved = unsavedRows(cl.drafts);
    if (!window.confirm(closeConfirmText(got.counts, productNames(), unsaved))) return;
    const res = await closeRequest("POST", `/${closeId}/confirm`, { alerts: alerts || [] }, `confirm:${JSON.stringify(alerts || [])}`);
    if (!res) return;
    if (res.ok) { cl.result = { close_id: closeId, ...res.ok }; return; }
    const rows = confirmAlertRows(res.fail.body);
    if (res.fail.status === 409 && rows.length) { cl.error = closeErrorText(res.fail.status, res.fail.body, productNames()); openAlertDialog(rows); }
  } finally {
    cl.confirming = false;
    renderClose();
  }
}
function openAlertDialog(rows) {
  cl.alertRows = rows;
  const refresh = () => { $("cl-alert-send").disabled = rows.some(r => !r.resolution); };
  $("cl-alert-rows").replaceChildren(...rows.map(r => {
    const row = h("div", "cl-alert-row");
    const sel = h("select");
    sel.append(new Option("처리 사유 고르기", ""), ...ALERT_RESOLUTIONS.map(x => new Option(x.label, x.value)));
    sel.onchange = () => { r.resolution = sel.value; refresh(); };
    const v = closeAlertRowView(s, r);
    const raw = h("div", "a-raw", v.raw); raw.title = v.raw;
    row.append(h("div", "cl-alert-msg", v.text), sel);
    row.firstChild.append(raw);
    return row;
  }));
  refresh();
  $("cl-alerts").showModal();
}

// 입력 표는 마감 · 단계 · 상품 목록이 바뀔 때만 다시 만든다(입력 중인 칸을 지키려고). 저장 상태 칸은 늘 고침
function buildCountRows(closeId) {
  const savedAll = savedCountsFor(s, closeId);
  const body = $("cl-rows");
  body.replaceChildren(...s.products.map(p => {
    const d = cl.drafts[p.product_id] || (cl.drafts[p.product_id] = { text: "", qtyTouched: false, reason: "", note: "", touched: false, pairTouched: false });
    refillDraft(d, savedAll.find(x => x.product_id === p.product_id));   // 새로고침 뒤에도 저장된 수량 · 사유 · 메모를 채움(손댄 칸은 그대로)
    const tr = h("tr");
    tr.dataset.product = String(p.product_id);
    const qty = h("input", "dlg-num");
    qty.type = "number"; qty.min = "0"; qty.step = "1"; qty.value = d.text;
    qty.oninput = () => { d.text = qty.value; d.qtyTouched = true; d.touched = true; renderClose(); };
    const why = h("select");
    why.append(new Option("사유 없음", ""), ...CLOSE_REASONS.map(x => new Option(x.label, x.value)));
    why.value = d.reason;
    why.onchange = () => { d.reason = why.value; d.pairTouched = true; d.touched = true; renderClose(); };
    const note = h("input", "cl-note-input");
    note.type = "text"; note.maxLength = 200; note.value = d.note;
    note.oninput = () => { d.note = note.value; d.pairTouched = true; d.touched = true; renderClose(); };
    const cells = [h("td", null, productName(p)), h("td"), h("td"), h("td"), h("td", "cl-row-state")];
    cells[1].append(qty); cells[2].append(why); cells[3].append(note);
    tr.append(...cells);
    return tr;
  }));
}

function renderClose() {
  const v = closeView(s);
  const c = s.close;
  const phaseText = { WAIT_HOLD: "새 배정을 멈추는 중", WAITING: "진행 중인 작업이 끝나기를 기다리는 중", COUNTING: "실사 중",
    CONFIRMED: "마감을 마쳤습니다", CANCELLED: "마감을 취소했습니다" };
  const root = $("close-panel");
  root.querySelector(".cl-status").textContent = c ? `마감 ${c.close_id} · ${phaseText[c.phase] || ""}` : "진행 중인 마감이 없습니다";
  root.querySelector(".cl-note").textContent = v.testNote;
  root.querySelector(".cl-list").replaceChildren(...v.waitTrips.map(t =>
    h("li", null, [`운반 건 ${t.trip_id}`, t.status, t.reason].filter(Boolean).join(" · "))));
  root.querySelector(".cl-blockers").replaceChildren(...v.blockerTexts.map(x => h("li", null, x)));
  const noAcct = accountId === null || !gotState || cl.busy;
  $("cl-start").disabled = !v.canStart || noAcct;
  $("cl-open").disabled = !v.canOpenCounting || noAcct;
  $("cl-cancel").disabled = !v.canCancel || noAcct;
  const counting = !!c && c.phase === "COUNTING";
  $("cl-count").hidden = !counting;
  if (counting) {
    const key = `${c.close_id}:${s.products.map(p => p.product_id).join(",")}`;
    if (key !== cl.tableKey) {
      cl.drafts = keepDrafts(cl.drafts, cl.tableClose, c.close_id);   // 새 마감이면 앞 마감 입력을 버림
      cl.tableClose = c.close_id; cl.tableKey = key; buildCountRows(c.close_id);
      cl.refilledFor = s.closeCountsFor === c.close_id ? c.close_id : null;
      // 다시 채우는 값은 스냅샷(새로고침 · 다시 연결) 때 받은 것뿐. 이 탭이 표를 만든 뒤 다른 탭이 저장한 수량은
      // 새로고침 전까지 칸에 채우지 않고 줄 상태만 바뀜 — 설계 4-5 "실사는 한 화면에서 합니다"가 받아들인 범위
    } else if (needsRefill(cl.refilledFor, c.close_id, s.closeCountsFor)) {
      buildCountRows(c.close_id);   // 표가 스냅샷보다 먼저 만들어졌으면 저장값으로 한 번 더 채움
      cl.refilledFor = c.close_id;
    }
    const savedNow = savedCountsFor(s, c.close_id);
    const by = Object.fromEntries(savedNow.map(x => [x.product_id, x]));
    for (const tr of $("cl-rows").querySelectorAll("tr")) {
      const row = by[tr.dataset.product];
      tr.querySelector(".cl-row-state").textContent = countRowState(row);
    }
    $("cl-warn").hidden = !recountWarning(savedNow);
    $("cl-save").disabled = !v.canConfirm || noAcct || cl.confirming;
    $("cl-confirm").disabled = !v.canConfirm || noAcct || cl.confirming;
  }
  const res = $("cl-result");
  const r = cl.result;
  const show = !!r && !!c && c.close_id === r.close_id && c.phase === "CONFIRMED";
  res.hidden = !show;
  if (show) {
    res.replaceChildren(h("p", null, `조정한 상품 ${(r.adjusted || []).length}개`),
      h("p", null, (r.recheck_short || []).length ? `재고가 모자랄 수 있는 대기 주문: ${r.recheck_short.join(", ")}` : "재고가 모자랄 수 있는 대기 주문은 없습니다."));
  }
  const err = $("cl-error");
  err.hidden = !cl.error;
  err.textContent = cl.error;
}

// ---- 재고 이력 (AW-07) ----
const LEDGER_HEADS = ["시각", "종류", "변화량", "남은 수량", "사유", "처리자", "운반 건", "마감 번호"];
function ledgerShown() { return ledgerVisible(s) && accountId !== null; }
function ledgerRead(before) {
  if (lg.productId === null || !source) return;
  const seq = lg.seq;
  lg = { ...lg, loading: true };
  renderLedger();
  source.getLedger(accountId, lg.productId, before).then((r) => {
    lg = ledgerReply(lg, seq, r.status, r.body);
    renderLedger();
  });
}
function ledgerReload() {   // 첫 쪽부터 다시 읽기
  lg = { ...lg, seq: lg.seq + 1, items: [], nextBefore: null, error: "", loading: false };
  if (lg.productId === null) { renderLedger(); return; }
  ledgerRead(null);
}
function buildLedger() {
  const root = $("ledger-panel");
  const bar = h("div", "ledger-bar");
  const pick = h("select"); pick.id = "ledger-pick";
  pick.onchange = () => { lg = { ...lg, productId: pick.value === "" ? null : pick.value }; ledgerReload(); };
  const re = h("button", "cl-btn", "새로 고침"); re.id = "ledger-reload"; re.onclick = ledgerReload;
  bar.append(pick, re);
  const note = h("p", "cl-note"); note.id = "ledger-note";
  const table = h("table", "ob-table");
  const tr = h("tr"); tr.append(...LEDGER_HEADS.map(x => h("th", null, x)));
  const head = h("thead"); head.append(tr);
  const body = h("tbody"); body.id = "ledger-rows";
  table.append(head, body);
  const more = h("button", "cl-btn", "더 보기"); more.id = "ledger-more";
  more.onclick = () => { if (!lg.loading && lg.nextBefore != null) ledgerRead(lg.nextBefore); };
  root.append(bar, note, table, more);
}
function renderLedger() {
  const shown = ledgerShown();
  const wasHidden = $("ledger-box").hidden;
  $("ledger-box").hidden = !shown;
  if (!shown) return;
  const pick = $("ledger-pick");
  const ids = s.products.map(p => String(p.product_id));
  const key = ids.join(",");
  if (pick.dataset.key !== key) {
    pick.dataset.key = key;
    const ph = h("option", null, "상품을 고르세요"); ph.value = "";
    pick.replaceChildren(ph, ...s.products.map(p => { const o = h("option", null, productName(p)); o.value = String(p.product_id); return o; }));
  }
  pick.value = lg.productId === null ? "" : String(lg.productId);
  const hidden = ledgerHidden(s, fresh);
  const now = new Date();
  $("ledger-rows").replaceChildren(...lg.items.map(it => {
    const tr = h("tr"); tr.append(...ledgerCells(it, hidden, now).map(x => h("td", null, x))); return tr;
  }));
  $("ledger-note").textContent = ledgerNote(s, fresh, lg, gotState);
  $("ledger-more").hidden = lg.nextBefore == null;
  $("ledger-more").disabled = lg.loading;
  $("ledger-reload").disabled = lg.loading;
  // 칸이 숨김 → 보임으로 바뀐 순간(역할이 늦게 채워지거나 되찾음): 상품이 골라져 있으면 첫 쪽부터 다시 읽음
  if (wasHidden && lg.productId !== null && !lg.loading) ledgerReload();
}

// ---- 그리기 ----
// 운반 건 카드 한 장: 주문 진행 칸과 비상조치 판이 같이 씀(버튼 · 확인 창도 같은 commandBox)
function tripCardEl(c) {
  const card = h("div", "tcard");
  card.dataset.status = c.statusText;
  const title = h("div", "t-title", c.headText);
  // 상태 글이 이미 "보류"이므로 사유만 덧붙임 (holdText "보류 · 팔 장애" → "팔 장애")
  const holdWhy = c.holdText ? c.holdText.replace(/^보류( · )?/, "") : "";
  if (holdWhy) title.append(h("span", "t-hold", ` · ${holdWhy}`));
  // 오른쪽 글: 담기 일시 중지 사유(인식 오류 등) · 팔 상태 모름
  if (c.sideText) title.append(h("span", "t-side", c.sideText));
  card.append(title);
  card.append(h("div", "t-no", c.tripId || c.orderId));
  // 담기 일시 중지는 로봇이 머리 글에 있으므로 빼고 "담음 n"을 붙임
  const paused = c.placedText !== null;
  const sub = [paused ? null : c.robotId, c.itemsText, c.placedText].filter(Boolean).join(" · ");
  if (sub) card.append(h("div", "t-sub", sub));
  if (c.tripId) {
    const where = paused ? "" : ` · ${c.robotId || "로봇 없음"}`;
    const why = c.sideText ? ` · ${c.sideText}` : "";
    const cmd = commandBox(c.tripId, "trip", c.status, `운반 건 ${c.tripId}${where} · ${c.headText}${why}`, c);
    if (cmd) card.append(cmd);
  }
  return card;
}

// ---- 비상정지 (ES-05): 판단은 state.js(estopPanel 등), 여기는 그리기 ----
// 누름 결과는 s.estopPress(state.js): 연타는 막지 않고 마지막 누름의 답만 그림, 정지 값이 바뀌면 지움
async function onEstopClick() {
  if (!source) return;
  s = startEstopPress(s);
  const seq = s.estopPressSeq, url = s.estopUrl;
  render();
  const res = url ? await source.postEstop(url) : { status: 0 };
  s = finishEstopPress(s, seq, url, res.status);
  render();
}
async function onEstopReleaseClick() {
  const p = estopPanel(s);
  if (!source || accountId === null || !p || !p.release.enabled) return;
  if (!estopReleaseRequest(s, (text) => window.confirm(text))) return;
  const requestId = makeUuid(globalThis.crypto);
  s = startRelease(s, requestId);
  render();
  const res = await sendWithSlowMark({ get: () => s, key: ESTOP_KEY, requestId,
    post: () => source.postCommand("estop_release", { account_id: accountId }, requestId), onSlow: (n) => { s = n; render(); } });
  s = applyCommandReply(s, ESTOP_KEY, res.status, res.body);
  render();
  if (res.status === 202) setTimeout(() => checkCommand(ESTOP_KEY, requestId), COMMAND_WAIT_MS);
}
function renderEstop() {
  const press = estopPressView(s);
  $("estop-msg").hidden = !press;
  $("estop-msg").textContent = press ? press.text : "";
  $("estop-msg").className = "mode " + (press ? press.tone : "");
  const rel = releaseResultText(s);
  $("estop-release-msg").hidden = rel === null;
  $("estop-release-msg").textContent = rel || "";
  $("estop-notice").hidden = !s.estopNotice;
  $("estop-notice").textContent = s.estopNotice ? ESTOP_TEXT.released : "";
  const p = estopPanel(s);
  $("estop-box").hidden = p === null;
  if (!p) return;
  $("estop-head").textContent = p.head;
  $("estop-robots").replaceChildren(...p.robots.map(r => {
    const li = h("li", r.tone, [r.robotId, r.text, r.lock].filter(Boolean).join(" · "));
    if (r.note) li.append(h("div", "r-sub", r.note));
    return li;
  }));
  $("estop-robots-note").textContent = p.robotsNote;
  $("estop-trips").replaceChildren(...p.trips.map(tripCardEl));
  $("estop-release").textContent = ESTOP_TEXT.releaseLabel;
  $("estop-release").disabled = !p.release.enabled || accountId === null;
  $("estop-release-note").textContent = p.release.note || "";
}

function render() {
  $("conn").className = "conn " + connTone;
  $("conn-text").textContent = connText;

  const mode = $("mode");
  mode.hidden = !gotState;
  $("mode-text").textContent = s.mode ? modeText(s.mode) : "";
  mode.className = "mode" + (s.mode === "NORMAL" ? " ok" : " warn");

  const cb = centralBadge(s);
  const central = $("central");
  central.hidden = !gotState || cb === null;
  $("central-text").textContent = cb ? cb.text : "";
  central.className = "mode central " + (cb ? cb.tone : "warn");

  const rmb = runModeButton(s);
  $("run-mode").disabled = !gotState || rmb === null || runModeSending || accountId === null || !!(rmb && rmb.disabled);
  if (rmb) $("run-mode").textContent = rmb.label;
  const rmBadge = runModeBadge(s);
  $("run-mode-badge").hidden = !gotState || rmBadge === null;
  $("run-mode-badge-text").textContent = rmBadge ? rmBadge.text : "";
  $("run-mode-badge").className = "mode " + (rmBadge ? rmBadge.tone : "warn");
  // 버튼 안내 · 보내기 오류 · 계정 안내의 차례와 글은 state.js가 정함
  const rmNote = runModeNote(s, { gotState, accountId });
  $("run-mode-error").hidden = !rmNote;
  $("run-mode-error").textContent = rmNote;

  const rb = $("robots");
  rb.replaceChildren();
  for (const r of robotCards(s)) {
    const c = h("div", "robot " + r.tone);
    c.append(h("div", "r-bar"), h("div", "r-name", r.robotId), h("div", "r-state", r.text), h("div", "r-sub", r.sub));
    if (r.note) c.append(h("div", "r-sub", r.note));   // 출고 팔 고장 안내(state.js robotCards)
    const fsm = (s.robots.find(x => x.robot_id === r.robotId) || {}).fsm_state;
    const cb2 = commandBox(r.robotId, "robot", fsm, `${r.kind === "POD" ? "Pode" : "팔"} ${r.robotId} · ${r.text}`,
      r.kind === "POD" ? { pode: r.robotId, zones: isolationZones(s, r.robotId) } : null);
    if (cb2) c.append(cb2);
    rb.append(c);
  }

  const cols = columns(s);
  const box = $("cols");
  box.replaceChildren();
  for (const [key, title, cls] of COLS) {
    const col = h("div", "col " + cls);
    const head = h("div", "c-head");
    head.append(h("span", null, title), h("span", "c-n", ` ${cols[key].length}`));
    col.append(head);
    for (const c of cols[key]) {
      const card = tripCardEl(c);
      col.append(card);
    }
    box.append(col);
  }

  const rawLine = (raw) => { const d = h("div", "a-raw", raw); d.title = raw; return d; };
  const al = $("alerts");
  al.replaceChildren();
  const items = alertItems(s);
  if (!items.length) al.append(h("p", "none", "열린 알림 없음"));
  for (const a of items) {
    const e = h("div", "alert " + a.tone);
    e.append(h("div", "a-title", a.title), h("div", "a-text", a.text), rawLine(a.raw), h("div", "a-at", a.at));
    al.append(e);
  }

  renderEstop();
  if (ab) showSlow("ab-slow", dialogSlowText(s, ab.key, ab.requestId));   // [중단] 창은 갱신 함수가 없어 여기서
  renderModeSwitch();
  renderTest();
  refreshTest();     // 확인 창이 열려 있으면 새 로봇 줄로 지금 값을 다시 셈

  $("stock").textContent = stockText(s);
  $("stock-out").hidden = !gotState || !s.products.length || accountId === null || !outboundAllowed(s);
  renderClose();
  renderLedger();
  refreshDialog();   // 창이 열려 있으면 새 상태로 켜짐 · "보낸 뒤" 글을 다시 셈
  refreshOutbound(); // 반출 창: trip_changed로 뺀 수가 반영되면 가용을 다시 읽고 등록을 켬(R4)
}

// ---- 메시지 · 연결 상태 ----
function onMessage(msg) {
  const firstSnap = msg.type === "snapshot" && connOpen && !fresh;
  if (msg.type === "snapshot") { gotState = true; if (connOpen) fresh = true; }
  setState(applyMessage(s, msg));
  if (firstSnap && ledgerShown() && lg.productId !== null) ledgerReload();
  // 재연결 스냅샷 뒤: 타이머 없이 기다리던 항목은 바로 GET으로 확인
  if (msg.type === "snapshot") for (const c of commandsToCheck(s)) checkCommand(c.key, c.requestId);
}
function onState(st) {
  connOpen = st === "open";
  if (st !== "open") { fresh = false; lg = { ...lg, seq: lg.seq + 1, loading: false }; }   // 진행 중 읽기 무효
  if (st === "open") { connText = "연결됨"; connTone = "ok"; readRole(); }
  else if (st === "reconnecting") { connText = "다시 연결 중"; connTone = "wait"; }
  else { connText = "연결 중"; connTone = "wait"; }
  render();
}

// ---- 시작 ----
buildClosePanel();
buildLedger();
window.addEventListener("beforeunload", (e) => {   // 문구는 브라우저 기본
  if (!leaveWarning(s, cl.drafts, cl.tableClose)) return;
  e.preventDefault();
  e.returnValue = "";   // 예전 브라우저(Chrome 119 이전 등)는 이 값이 있어야 경고를 띄움
});
render();
$("dlg-check").onchange = refreshDialog;
$("dlg-send").onclick = sendCommand;
$("run-mode").onclick = onRunModeClick;
$("estop").onclick = onEstopClick;
$("estop-release").onclick = onEstopReleaseClick;
$("dlg-cancel").onclick = closeConfirm;
$("dlg").addEventListener("cancel", () => { dlg = null; });   // Esc
$("stock-out").textContent = OUTBOUND_TEXT.stockButton;
$("ob-note-label").textContent = OUTBOUND_TEXT.note;
$("stock-out").onclick = onStockOutClick;
$("ob-note").oninput = () => { if (ob) { ob.note = $("ob-note").value; refreshOutbound(); } };
$("ob-send").onclick = sendOutbound;
$("ob-skip").onclick = closeOutbound;
$("ob-reread").onclick = onOutboundReread;
$("ob").addEventListener("cancel", (e) => { e.preventDefault(); closeOutbound(); });   // Esc
// accountId: 관리자 WS 주소에는 쓰지 않고, 스냅샷 읽기(역할 role)에 붙임
source = await openSource({ view: "admin", accountId, demo: params.demo });
source.onMessage(onMessage);
source.onState(onState);
