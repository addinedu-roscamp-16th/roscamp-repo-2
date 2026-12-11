// ---- 관리자 현황 화면: 상태 하나를 들고, 메시지마다 state.js를 불러 다시 그림 ----
import { readParams, openSource, makeUuid } from "../common/source.js";
import { modeText, OUTBOUND_TEXT, OUTBOUND_REASONS } from "../common/words.js";
import { initialState, applyMessage, columns, robotCards, stockLine, centralBadge,
  startCommand, applyCommandReply, applyCommandCheck, commandView, commandRetry, commandsToCheck, COMMAND_WAIT_MS,
  runModeButton, runModeBadge, runModeRequest, applyRunModeReply, alertItems,
  confirmOf, reinstateBlockedByHold, markMissingForm, manualShipForm, canSend, sendPayload,
  outboundToOpen, outboundForm, outboundResult, outboundKey, OUTBOUND_WAIT_MS } from "./state.js";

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
        b.type = "button"; b.disabled = !v.enabled;
        b.onclick = () => openConfirm({ key, target, command: bt.command, kind: bt.kind, label: bt.label, head, card });
        row.append(b);
      }
      box.append(row);
    }
  }
  if (v.text !== null) {
    const t = h("div", "cmd-text", v.text);
    t.dataset.cmd = key;
    box.append(t);
  }
  return box;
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
  render();
  if (accountId !== null) for (const x of outboundToOpen(prev, s)) openOutbound(x);
}

// 202나 확정 거절(4xx)이면 창을 닫고, 망 오류 · 503이면 창을 열어 둔 채 같은 키로 다시 보내게 함.
// [보충 불가]는 본문에 mark_missing([{product_id, qty}])을 싣고, 한 번 보낸 뒤에는 수량을 고정(같은 키 = 같은 본문)
async function sendCommand() {
  if (!dlg || !source) return;
  const form = dialogForm();
  if (!canSend(form)) return;
  const d = dlg;
  const { key, command, kind, requestId } = d;
  // 본문 · 보낸 뒤 기대하는 못 담음 수는 처음 보낼 때 한 번 만들어 창에 둠(같은 키로 다시 보내도 그대로).
  // 기대하는 못 담음 수는 받아들여지면 반출 창이 씀
  d.sent = sendPayload(s, d, form, accountId);
  const body = d.sent.body;
  d.sending = true; d.locked = true;
  refreshDialog();
  $("dlg-error").hidden = true;
  s = startCommand(s, key, command, requestId, kind === "mark_missing" ? "mark_missing" : d.sent.variant || null, d.sent.sentMissing);
  render();
  const res = await source.postCommand(command, body, requestId);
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

// ---- 그리기 ----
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
  $("run-mode").disabled = !gotState || rmb === null || runModeSending || accountId === null;
  if (rmb) $("run-mode").textContent = rmb.label;
  const rmBadge = runModeBadge(s);
  $("run-mode-badge").hidden = !gotState || rmBadge === null;
  $("run-mode-badge-text").textContent = rmBadge ? rmBadge.text : "";
  $("run-mode-badge").className = "mode " + (rmBadge ? rmBadge.tone : "warn");
  // 계정이 없으면 버튼이 꺼진 까닭을 보임(명령 버튼과 같은 안내). 보내기 오류가 있으면 그것을 먼저
  const rmNote = s.runModeError ? `${s.runModeError} 다시 누르세요.`
    : (gotState && accountId === null ? "주소에 ?account=번호를 붙여 주세요" : "");
  $("run-mode-error").hidden = !rmNote;
  $("run-mode-error").textContent = rmNote;

  const rb = $("robots");
  rb.replaceChildren();
  for (const r of robotCards(s)) {
    const c = h("div", "robot " + r.tone);
    c.append(h("div", "r-bar"), h("div", "r-name", r.robotId), h("div", "r-state", r.text), h("div", "r-sub", r.sub));
    const fsm = (s.robots.find(x => x.robot_id === r.robotId) || {}).fsm_state;
    const cb2 = commandBox(r.robotId, "robot", fsm, `${r.kind === "POD" ? "Pode" : "팔"} ${r.robotId} · ${r.text}`);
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
      const status = c.statusText;
      const card = h("div", "tcard");
      card.dataset.status = status;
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
      col.append(card);
    }
    box.append(col);
  }

  const al = $("alerts");
  al.replaceChildren();
  const items = alertItems(s);
  if (!items.length) al.append(h("p", "none", "열린 알림 없음"));
  for (const a of items) {
    const e = h("div", "alert " + a.tone);
    e.append(h("div", "a-title", a.title), h("div", "a-text", a.text), h("div", "a-at", a.at));
    al.append(e);
  }

  $("stock").textContent = s.products.length ? `재고: ${stockLine(s)}` : "";
  $("stock-out").hidden = !gotState || !s.products.length || accountId === null;
  refreshDialog();   // 창이 열려 있으면 새 상태로 켜짐 · "보낸 뒤" 글을 다시 셈
  refreshOutbound(); // 반출 창: trip_changed로 뺀 수가 반영되면 가용을 다시 읽고 등록을 켬(R4)
}

// ---- 메시지 · 연결 상태 ----
function onMessage(msg) {
  if (msg.type === "snapshot") gotState = true;
  setState(applyMessage(s, msg));
  // 재연결 스냅샷 뒤: 타이머 없이 기다리던 항목은 바로 GET으로 확인
  if (msg.type === "snapshot") for (const c of commandsToCheck(s)) checkCommand(c.key, c.requestId);
}
function onState(st) {
  if (st === "open") { connText = "연결됨"; connTone = "ok"; }
  else if (st === "reconnecting") { connText = "다시 연결 중"; connTone = "wait"; }
  else { connText = "연결 중"; connTone = "wait"; }
  render();
}

// ---- 시작 ----
render();
$("dlg-check").onchange = refreshDialog;
$("dlg-send").onclick = sendCommand;
$("run-mode").onclick = onRunModeClick;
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
source = await openSource({ view: "admin", accountId: null, demo: params.demo });
source.onMessage(onMessage);
source.onState(onState);
