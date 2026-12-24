// 운영 화면. 5초마다 /api/state를 읽고, 조작은 POST /api/action(같은 출처라 Origin이 붙음).
// 서버가 막힌 까닭이나 확인 질문을 돌려주면 보여 주고, 확인하면 confirmed: true로 다시 보낸다.
"use strict";

const POLL_MS = 5000;

const HEALTH_CLASS = {
  "켜짐": "on", "꺼짐": "off", "외부 실행": "ext", "확인 불가": "bad",
  "이상": "bad", "켜는 중": "mid", "끄는 중": "mid",
};
const SYSTEM_MODE = { NORMAL: "일반 운영(NORMAL)", TEST: "시험 모드(TEST)" };
const RUN_MODE = { RUN: "실행 중(RUN)", PAUSE: "정지(PAUSE)" };
// 관리자 화면(common/words.js CENTRAL_TEXT)과 같은 말
const CENTRAL = {
  CONNECTING: ["연결 중(CONNECTING)", "mid"],
  SYNCING: ["주문판 갱신 중(SYNCING)", "mid"],
  RUNNING: ["실행 중(RUNNING)", "on"],
  LOST: ["연결 안 됨(LOST)", "bad"],
};
const TARGET = { db: "주문 DB", bridge: "브리지" };
const VERB = { start: "켜기", stop: "끄기" };

let busy = null;      // 서버가 알려 준 진행 중 조작
let sending = false;  // 이 화면이 요청을 보내는 중

const $ = (sel) => document.querySelector(sel);

function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined && text !== null) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}

function setCard(id, health, cls) {
  const card = document.getElementById(id);
  card.className = "card " + (cls || HEALTH_CLASS[health] || "off");
  card.querySelector("[data-field=health]").textContent = health;
  return card;
}

function setDetail(card, rows) {
  const dl = card.querySelector("[data-field=detail]");
  dl.replaceChildren();
  for (const [k, v] of rows) {
    if (v === undefined || v === null || v === "") continue;
    dl.append(el("dt", k), el("dd", v));
  }
}

function yesNo(v, yes, no, unknown) {
  return v === true ? yes : v === false ? no : unknown;
}

function actionLabel(target, verb, net) {
  return `${TARGET[target] || target} ${VERB[verb] || verb}${net ? `(${net})` : ""}`;
}

function render(s) {
  const db = setCard("card-db", s.db.health);
  setDetail(db, [
    ["응답", s.db.health === "켜짐" ? yesNo(s.db.ready, "있음", "없음", "모름") : null],
    ["같은 볼륨", s.db.others.length ? `다른 컨테이너 ${s.db.others.join(", ")}` : null],
  ]);

  const b = s.bridge;
  const ws = b.work_state;
  const bridge = setCard("card-bridge", b.health);
  setDetail(bridge, [
    ["실행 망", b.net],
    ["호스트 실행", b.external.length ? b.external.join(", ") : null],
    ["웹 포트 8000", yesNo(b.port_busy, "사용 중", "비었음", "확인 못 함")],
    ["응답", b.health === "켜짐" && !ws ? "없음" : null],
    ["운영 모드", ws ? (SYSTEM_MODE[ws.system_mode] || ws.system_mode) : null],
    ["서비스 실행", ws ? (RUN_MODE[ws.run_mode] || ws.run_mode) : null],
  ]);

  const f = s.fleet;
  const fleet = setCard("card-fleet", f.status);
  const c = f.last_choice;
  const kind = (mock) => (mock ? "목업" : "실물");
  setDetail(fleet, [
    ["다른 곳에서 실행", f.external.length ? f.external.join(", ") : null],
    ["마지막으로 고른 값", c ? "(실행 중인 값과 다를 수 있음)" : null],
    ["Pode", c ? kind(c.pode_mock) : null],
    ["작업셀 팔(Phody)", c ? kind(c.phody_mock) : null],
    ["출고 팔(Phony)", c ? kind(c.phony_mock) : null],
    ["서버", c ? c.server : null],
  ]);
  fleet.querySelector("[data-field=warn]").hidden = f.status !== "꺼짐";

  const central = ws && CENTRAL[ws.central];
  if (central) setCard("card-central", central[0], central[1]);
  else if (ws && ws.central) setCard("card-central", ws.central, "bad");
  else setCard("card-central", "알 수 없음(브리지 응답 없음)", "off");

  const ds = setCard("card-ds", s.ds.ok === true ? "응답함" : s.ds.ok === false ? "응답 없음" : "주소 모름",
    s.ds.ok === true ? "on" : "bad");
  setDetail(ds, [["주소", s.ds.addr]]);

  busy = s.busy;
  renderBusy();
  renderHistory(s.history);
  $("#read-at").textContent = `상태 읽은 시각 ${new Date(s.read_at * 1000).toLocaleTimeString("ko-KR")}`;
}

function renderBusy() {
  const box = $("#busy");
  if (busy) {
    const sec = Math.max(0, Math.round(Date.now() / 1000 - busy.since));
    box.textContent = `${actionLabel(busy.target, busy.verb)} 처리 중입니다(${sec}초째). 끝날 때까지 다른 조작은 받지 않습니다.`;
    box.hidden = false;
  } else {
    box.hidden = true;
  }
  for (const btn of document.querySelectorAll("[data-action]")) btn.disabled = Boolean(busy) || sending;
}

function renderHistory(rows) {
  const tbody = $("#history");
  tbody.replaceChildren();
  if (!rows.length) {
    const tr = el("tr");
    const td = el("td", "아직 없습니다.", "muted");
    td.colSpan = 5;
    tr.append(td);
    tbody.append(tr);
  }
  for (const r of rows) {
    const tr = el("tr");
    const out = el("td");
    out.append(el("pre", r.detail || ""));
    tr.append(
      el("td", (r.at || "").replace("T", " ").slice(0, 19)),
      el("td", r.user),
      el("td", actionLabel(r.target, r.verb, r.net)),
      el("td", r.ok ? "성공" : "실패", r.ok ? "ok" : "fail"),
      out,
    );
    tbody.append(tr);
  }
}

function showMessage(title, items, isError) {
  const box = $("#message");
  box.replaceChildren(el("strong", title));
  if (items && items.length) {
    const ul = el("ul");
    for (const t of items) ul.append(el("li", t));
    box.append(ul);
  }
  box.className = "message" + (isError ? " err" : "");
  box.hidden = false;
}

async function refresh() {
  try {
    const r = await fetch("/api/state", { cache: "no-store" });
    if (!r.ok) throw new Error(`응답 ${r.status}`);
    render(await r.json());
  } catch (e) {
    $("#read-at").textContent = `운영 화면 서버에 연결하지 못했습니다(${e.message})`;
  }
}

async function act(target, verb, net, confirmed) {
  sending = true;
  renderBusy();
  const label = actionLabel(target, verb, net);
  try {
    const body = { target, verb };
    if (net) body.net = net;
    if (confirmed) body.confirmed = true;
    const r = await fetch("/api/action", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await r.json().catch(() => ({}));
    if (r.status === 202) {
      showMessage(`${label}: 시작했습니다. 결과는 아래 최근 조작에 나옵니다.`);
    } else if (r.status === 200 && data.blocked) {
      showMessage(`${label}: 할 수 없습니다.`, data.blocked, true);
    } else if (r.status === 200 && data.confirm) {
      sending = false;
      if (window.confirm(data.confirm)) return act(target, verb, net, true);
      showMessage(`${label}: 하지 않았습니다.`);
    } else {
      showMessage(`${label}: ${data.error || `응답 ${r.status}`}`, null, true);
    }
  } catch (e) {
    showMessage(`${label}: 요청을 보내지 못했습니다(${e.message})`, null, true);
  } finally {
    sending = false;
    await refresh();
  }
}

async function showLogs(target) {
  $("#logs-title").textContent = `${{ db: "주문 DB", bridge: "브리지", fleet: "주행 관제" }[target]} 로그(마지막 200줄)`;
  $("#logs-text").textContent = "읽는 중…";
  $("#logs").hidden = false;
  try {
    const r = await fetch(`/api/logs/${target}`, { cache: "no-store" });
    const data = await r.json();
    $("#logs-text").textContent = data.text ?? data.error ?? "";
    $("#logs-text").scrollTop = $("#logs-text").scrollHeight;   // 최근 줄이 보이게
  } catch (e) {
    $("#logs-text").textContent = `로그를 읽지 못했습니다(${e.message})`;
  }
}

document.addEventListener("click", (ev) => {
  const btn = ev.target.closest("button");
  if (!btn) return;
  if (btn.dataset.action) {
    const [target, verb] = btn.dataset.action.split(":");
    const net = target === "bridge" && verb === "start" ? $("#bridge-net").value : undefined;
    act(target, verb, net, false);
  } else if (btn.dataset.log) {
    showLogs(btn.dataset.log);
  } else if (btn.id === "logs-close") {
    $("#logs").hidden = true;
  }
});

refresh();
setInterval(refresh, POLL_MS);
setInterval(renderBusy, 1000);
