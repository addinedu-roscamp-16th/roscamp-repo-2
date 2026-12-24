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
const TARGET = { db: "주문 DB", bridge: "브리지", central: "주문 처리(central)", fleet: "주행 관제" };
const NET_NAME = { local: "개인 망", real: "실물 망" };
const DEVICES = [
  ["pode1", "Pode1"], ["pode2", "Pode2"], ["pode3", "Pode3"],
  ["phody", "작업셀 팔(Phody)"], ["phony", "출고 팔(Phony)"],
];
const DEVICE_NAME = Object.fromEntries(DEVICES);
const VERB = { start: "켜기", stop: "끄기" };

let busy = null;      // 서버가 알려 준 진행 중 조작
let sending = false;  // 이 화면이 요청을 보내는 중
const syncKeys = {};  // 칸마다 고르기 값을 마지막으로 맞춘 때의 상태. 바뀔 때만 다시 맞춤(고르던 값을 5초마다 덮지 않음)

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
  setDetail(fleet, [
    ["다른 곳에서 실행", f.external.length ? f.external.join(", ") : null],
  ]);
  fleet.querySelector("[data-field=warn]").hidden = f.status !== "꺼짐";

  const cs = s.central;
  const central = ws && CENTRAL[ws.central];
  if (central) setCard("card-central", central[0], central[1]);
  else if (ws && ws.central) setCard("card-central", ws.central, "bad");
  else setCard("card-central", "알 수 없음(브리지 응답 없음)", "off");
  setDetail($("#card-central"), [
    ["컨테이너", cs.health],
    ["실행 망", cs.net ? netText(cs.net, cs.server) : null],
    ["다른 곳에서 실행", cs.external.length ? cs.external.join(", ") : null],
  ]);

  const ds = setCard("card-ds", s.ds.ok === true ? "서버 PC 응답함" : s.ds.ok === false ? "서버 PC 응답 없음" : "주소 모름",
    s.ds.ok === true ? "on" : "bad");
  setDetail(ds, []);
  syncDs(s.ds);
  syncControls(s);

  busy = s.busy;
  renderBusy();
  renderHistory(s.history);
  $("#read-at").textContent = `상태 읽은 시각 ${new Date(s.read_at * 1000).toLocaleTimeString("ko-KR")}`;
}

function netText(net, server) {
  return net === "real" && server ? `${NET_NAME.real} ${server}` : NET_NAME[net] || net;
}

// 디스커버리 주소 입력란: 잠겨 있으면 늘 켜진 값, 아니면 처음 한 번과 고치기 전까지만 서버 값
function syncDs(ds) {
  const input = $("#ds-addr");
  input.readOnly = Boolean(ds.locked);
  input.title = ds.locked ? "이미 켜진 것이 있어 바꿀 수 없습니다" : "";
  if (ds.locked || !input.dataset.touched) input.value = ds.addr || "";
}

function realNames(running) {
  return DEVICES.filter(([k]) => running[`${k}_mock`] === false).map(([, n]) => n);
}

// "실물 망 · Pode1 실물 · 나머지 목업" 꼴
function runningText(f) {
  const real = realNames(f.running);
  let devices = "모두 목업";
  if (real.length) {
    devices = real.map((n) => `${n} 실물`).join(" · ");
    if (real.length < DEVICES.length) devices += " · 나머지 목업";
  }
  return `실행 중: ${netText(f.net, f.server)} · ${devices}`;
}

function setSelect(id, value, locked) {
  const sel = document.getElementById(id);
  if (value !== undefined && value !== null) sel.value = value;
  sel.disabled = locked;
}

function pendingNet(s) {
  return [s.bridge.net, s.central.net, s.fleet.net].find((n) => n) || null;
}

// 고르기 칸. 켜져 있으면 도는 값으로 잠그고, 꺼져 있으면 마지막 선택(없으면 그대로 둠)을 처음 값으로
function syncControls(s) {
  const f = s.fleet;
  const fleetOn = Boolean(f.running || f.net);
  const other = pendingNet(s);
  const sync = (name, on, key, apply) => {
    const k = `${on}|${key}`;
    if (syncKeys[name] !== k) {
      syncKeys[name] = k;
      apply();
    }
    return on;
  };

  const EXT = "외부 실행";
  const bridgeOn = s.bridge.health === "켜짐";
  const bridgeLock = bridgeOn || s.bridge.health === EXT;
  sync("bridge", bridgeLock, `${bridgeOn}|${bridgeOn ? s.bridge.net : other}`, () =>
    setSelect("bridge-net", bridgeOn ? s.bridge.net : other, bridgeLock));
  const centralOn = s.central.health === "켜짐";
  const centralLock = centralOn || s.central.health === EXT;
  sync("central", centralLock, `${centralOn}|${centralOn ? s.central.net : other}`, () =>
    setSelect("central-net", centralOn ? s.central.net : other, centralLock));
  const fleetLock = fleetOn || f.status === EXT;
  // 망은 (주행 관제 상태, 다른 컨테이너의 망), 장치 다섯은 (주행 관제 상태, 마지막 선택)만 따라감
  sync("fleet-net", fleetLock, `${fleetOn}|${fleetOn ? f.net : other}`, () =>
    setSelect("fleet-net", fleetOn ? f.net : other, fleetLock));
  sync("fleet-dev", fleetLock, `${fleetOn}|${JSON.stringify(fleetOn ? f.running : f.last_choice)}`, () => {
    const c = fleetOn ? f.running : f.last_choice;
    for (const [k] of DEVICES) setSelect(`dev-${k}`, c ? (c[`${k}_mock`] ? "mock" : "real") : null, fleetLock);
  });
  const line = $("#fleet-running");
  if (fleetOn && f.running && f.net) {
    line.textContent = runningText(f);
    line.hidden = false;
  } else {
    line.hidden = true;
  }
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

function deviceText(devices) {
  const real = DEVICES.filter(([k]) => devices[k] === "real").map(([, n]) => n);
  return real.length ? `실물: ${real.join(", ")}` : "모두 목업";
}

function historyAction(r) {
  const td = el("td", actionLabel(r.target, r.verb, r.net));
  if (r.server) td.append(el("div", `주소 ${r.server}`, "sub"));
  if (r.devices) td.append(el("div", deviceText(r.devices), "sub"));
  return td;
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
      historyAction(r),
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

// extra: 요청에 더 싣는 칸(net · server · devices)
async function act(target, verb, extra, confirmed) {
  sending = true;
  renderBusy();
  const label = actionLabel(target, verb, extra.net);
  const slow = verb === "start" && (target === "fleet" || target === "central") && extra.net === "real";
  if (slow && !confirmed) showMessage(`${label}: 시작 전에 확인하는 중입니다. 처음에는 몇 분 걸릴 수 있습니다.`);
  try {
    const body = { target, verb, ...extra };
    if (confirmed) body.confirmed = true;
    const r = await fetch("/api/action", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await r.json().catch(() => ({}));
    const notes = data.notes || [];
    if (r.status === 202) {
      showMessage(`${label}: 시작했습니다. 결과는 아래 최근 조작에 나옵니다.`, notes);
    } else if (r.status === 200 && data.blocked) {
      showMessage(`${label}: 할 수 없습니다.`, data.blocked, true);
    } else if (r.status === 200 && data.confirm) {
      sending = false;
      if (window.confirm(data.confirm)) return act(target, verb, extra, true);
      showMessage(`${label}: 하지 않았습니다.`, notes);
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

// 켜기 요청에 싣는 칸. 망이 real이면 주소 입력란 값(앞뒤 공백 뺌)을 server로 보냄
function startExtra(target) {
  if (target === "db" || (target !== "bridge" && target !== "central" && target !== "fleet")) return {};
  const net = $(`#${target}-net`).value;
  const extra = { net };
  if (net === "real") extra.server = $("#ds-addr").value.trim();
  if (target === "fleet") {
    extra.devices = Object.fromEntries(DEVICES.map(([k]) => [k, $(`#dev-${k}`).value]));
  }
  return extra;
}

async function showLogs(target) {
  $("#logs-title").textContent = `${TARGET[target]} 로그(마지막 200줄)`;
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
    act(target, verb, verb === "start" ? startExtra(target) : {}, false);
  } else if (btn.dataset.log) {
    showLogs(btn.dataset.log);
  } else if (btn.id === "logs-close") {
    $("#logs").hidden = true;
  }
});

$("#ds-addr").addEventListener("input", (ev) => { ev.target.dataset.touched = "1"; });

refresh();
setInterval(refresh, POLL_MS);
setInterval(renderBusy, 1000);
