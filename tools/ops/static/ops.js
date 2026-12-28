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
const TARGET = { db: "주문 DB", bridge: "브리지", central: "주문 처리(central)", fleet: "주행 관제", pode: "Pode" };
const NET_NAME = { local: "개인 망", real: "실물 망" };
// 고래밥(RL) 처리(설계 2026-12-25-ops-rl-and-map 4-2). 끔은 글을 붙이지 않음
const RL_NAME = { mock: "고래밥 목업", real: "고래밥 실물" };
const DEVICES = [
  ["pode1", "Pode1"], ["pode2", "Pode2"], ["pode3", "Pode3"],
  ["phody", "작업셀 팔(Phody)"], ["phony", "출고 팔(Phony)"],
];
const DEVICE_NAME = Object.fromEntries(DEVICES);
const VERB = { start: "켜기", stop: "끄기" };
const PODE_VERB = { start: "연결", check: "확인", restart: "다시 시작", stop: "정지" };
const PODES = ["pode1", "pode2", "pode3"];
// 시작 자리 [x, y](m). ops_core.SPOTS와 같은 값. 로봇 앞쪽은 지도 위(+y)
const SPOTS = {
  "P-1": [0.12, 0.10], "P-2": [0.38, 0.10], "P-3": [0.64, 0.10],
};
// 경기장 지도. 값과 좌표 변환은 관리자 지도(service_bridge web/static/admin/map.js)와 같음
const MAP = { w: 228, h: 128, res: 0.01, ox: -0.15, oy: -0.15 };
// 단계 칩(설계 5-3). pode_connect.sh의 STEP 순서
const STEPS = [
  ["ssh", "SSH"], ["deploy", "배포판"], ["overlap", "겹침"], ["bag", "bag"],
  ["start", "시작"], ["ready", "READY"], ["status", "IDLE"], ["camera", "송출"],
];
const CHIP = { ok: "●", run: "◐", todo: "○", fail: "✕", unknown: "?", off: "–" };
const PHASE = {
  checking: "확인 중", connecting: "진행 중", ready: "준비됨", stopping: "정지 중",
  stopped: "정지됨", failed: "멈춤",
};
const STOP_TEXT = { run: "정지 중", ok: "정지됨", fail: "정지 실패", skip: "내릴 것 없음" };
const COUNT = ["", "한 대", "두 대", "세 대"];
// ops_core.ESTOP_FAULT와 같은 글. 이 알림이 있으면 브리지 칸을 나쁨 색으로
const ESTOP_FAULT = "비상정지가 꺼져 있습니다(이상)";

let busy = null;      // 서버가 알려 준 진행 중 조작
let sending = false;  // 이 화면이 요청을 보내는 중
let lastState = null; // 마지막으로 읽은 /api/state
let fleetLocked = false; // 주행 관제 고르기 칸이 잠겼는지(마지막 syncControls 값)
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
  const words = target === "pode" ? PODE_VERB : VERB;
  return `${TARGET[target] || target} ${words[verb] || verb}${net ? `(${net})` : ""}`;
}

function podeName(k) {
  return DEVICE_NAME[k] || k;
}

function hasSession(p) {
  return Boolean(p.session) && p.phase !== "stopped";
}

function podeRow(k) {
  const tr = document.querySelector(`tr[data-pode="${k}"]`);
  const q = (cls) => tr.querySelector(`.pode-${cls}`);
  return { use: q("use"), host: q("host"), home: q("home"), spot: q("spot"), bag: q("bag"), camera: q("camera") };
}

function svg(tag, attrs, text) {
  const e = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (text !== undefined) e.textContent = text;
  return e;
}

// 시작 자리 지도 바탕: 관리자 지도(service_bridge web/static/admin/map.js의 terrain · station · cobot,
// PR #116 TT-123)와 같은 입체 바탕 · 팔 자리 판. 운영 화면은 팔 상태를 받지 않아 상태등 · 상태 글은 그리지 않는다.
// 관리자 지도 모양이 바뀌면 이 복사본과 ops.css의 .map-* 도 같이 고친다(설계 2026-12-25-ops-rl-and-map 4-3)
const MAP_IMAGE = "/static/img/arena_v7_a1.png";
function mapTerrain() {
  const img = svg("image", { x: 0, y: 0, width: MAP.w, height: MAP.h, href: MAP_IMAGE });
  img.style.imageRendering = "pixelated";
  const filter = svg("filter", { id: "spot-occupied-filter", "color-interpolation-filters": "sRGB" });
  const invert = svg("feComponentTransfer", {});
  for (const ch of ["feFuncR", "feFuncG", "feFuncB"]) invert.append(svg(ch, { type: "discrete", tableValues: "1 0" }));
  filter.append(invert);
  img.setAttribute("filter", "url(#spot-occupied-filter)");
  const mask = svg("mask", { id: "spot-occupied", maskUnits: "userSpaceOnUse", x: 0, y: 0, width: MAP.w, height: MAP.h });
  mask.append(img);
  const defs = svg("defs", {});
  defs.append(filter, mask);
  const rect = (x, y, width, height, cls) => svg("rect", { x, y, width, height, class: cls });
  const layer = (side) => {
    const g = svg("g", { mask: "url(#spot-occupied)" });
    g.append(rect(0, 0, MAP.w, MAP.h, side ? "map-wall-side" : "map-wall-top"),
      rect(79, 32, 95, 46, side ? "map-shelf-side" : "map-shelf-top"));
    if (side) g.setAttribute("transform", "translate(1 2.4)");
    return g;
  };
  const g = svg("g", { class: "map-terrain" });
  g.append(defs, rect(10, 10, 208, 108, "map-floor"), layer(true), layer(false));
  return g;
}

function mapCobot(x, y, mirror = false) {
  const g = svg("g", { class: "map-cobot", transform: `translate(${x} ${y}) scale(${mirror ? -1 : 1} 1)` });
  g.append(svg("path", { d: "M-2.8 1.6v2.1q2.8 1.5 5.6 0V1.6 M-2.8 1.6q2.8-1.3 5.6 0-2.8 1.2-5.6 0" }),
    svg("path", { d: "M-.8 1V-2.8L3.5-7.2l3.7 1.5L9-6.6m-1.8.9L9-4.7" }),
    svg("circle", { cx: -0.8, cy: -2.8, r: 1.1 }));
  return g;
}

function mapStation(name, x, y, width, height, arms, labelX, labelY) {
  const g = svg("g", { class: "map-station", transform: `translate(${x} ${y})`, "data-station": name });
  g.append(svg("rect", { class: "map-plaque-side", y: 1.7, width, height, rx: 1.3 }),
    svg("rect", { class: "map-plaque-front", width, height, rx: 1.3 }), ...arms,
    svg("text", { class: "map-station-name", x: labelX, y: labelY, "text-anchor": "middle" }, name));
  return g;
}

// 바탕은 처음 한 번만 그린다(자리 표식은 drawSpotMap이 다시 그림)
function drawSpotBase() {
  $("#spot-map").insertBefore(svg("g", {}), $("#spot-marks")).replaceWith(
    mapTerrain(),
    mapStation("Phony", 16, -13, 52, 18, [mapCobot(9, 10)], 32, 7),
    mapStation("Phody", 224, 46, 34, 36, [mapCobot(7, 15), mapCobot(27, 15, true)], 17, 27));
}

// 시작 자리 지도: 자리마다 화살표와 이름, 그 위에 그 자리를 고른 Pode.
// 체크하지 않은 Pode는 흐리게 보이고 겹침을 따지지 않음(모두 안 했으면 모두 따짐). 서버의 겹침 검사와 같은 대상
function drawSpotMap() {
  const rows = PODES.map((k) => [k, podeRow(k)]);
  const anyUsed = rows.some(([, row]) => row.use.checked);
  const marks = [];
  for (const [spot, [x, y]] of Object.entries(SPOTS)) {
    const px = (x - MAP.ox) / MAP.res;
    const py = MAP.h - (y - MAP.oy) / MAP.res;
    const here = rows.filter(([, row]) => row.spot.value === spot);
    const clash = here.filter(([, row]) => !anyUsed || row.use.checked).length > 1;
    const g = svg("g", { class: clash ? "spot clash" : "spot" });
    g.append(svg("path", { d: `M ${px} ${py - 6} L ${px + 5} ${py + 5} L ${px - 5} ${py + 5} Z` }));
    // 아래는 벽이라 글은 화살표 위로 쌓음
    let ty = py - 9;
    for (const [k, row] of [...here].reverse()) {
      g.append(svg("text", { x: px, y: ty, class: anyUsed && !row.use.checked ? "pode unused" : "pode" }, podeName(k)));
      ty -= 7.5;
    }
    g.append(svg("text", { x: px, y: ty, class: "name" }, spot));
    marks.push(g);
  }
  $("#spot-marks").replaceChildren(...marks);
}

// 입력 칸: 세션이 있으면 그 세션 값으로 잠그고, 아니면 마지막 저장 값을 처음 값으로
function syncPodeInputs(s) {
  const p = s.pode;
  const locked = hasSession(p);
  const saved = s.pode_saved;
  const homes = Object.values(p.robots).map((d) => d.home_input);
  const key = `${locked}|${JSON.stringify(saved)}|${Object.keys(p.robots)}|${JSON.stringify(homes)}`;
  const changed = syncKeys.pode !== key;
  const first = syncKeys.pode === undefined;
  syncKeys.pode = key;
  for (const k of PODES) {
    const row = podeRow(k);
    if (changed) {
      const v = saved.podes[k];
      row.host.value = v.host;
      // 상태 파일의 HOME은 로봇의 $HOME이라 쓰지 않는다. 세션에 넣은 값(비면 정규판)을 보임
      row.home.value = locked && p.robots[k] ? p.robots[k].home_input ?? v.home : v.home;
      row.spot.value = v.spot;
      row.bag.checked = v.bag;
      row.camera.checked = v.camera;
      if (locked) row.use.checked = k in p.robots;
      else if (first) row.use.checked = Boolean(v.host);
    }
    for (const e of Object.values(row)) e.disabled = locked;
    const port = s.camera_ports[k];
    document.querySelector(`tr[data-pode="${k}"] .port`).textContent = port ? `${port}` : "";
  }
  const ip = $("#pode-pc-ip");
  const memo = $("#pode-memo");
  if (locked || !ip.dataset.touched) ip.value = saved.pc_ip || s.pc_ip_default || "";
  // 세션 이름은 s날짜-시각_메모
  if (locked) memo.value = p.session.includes("_") ? p.session.slice(p.session.indexOf("_") + 1) : "";
  ip.disabled = locked;
  memo.disabled = locked;
  drawSpotMap();
}

function elapsed(sec) {
  const n = Math.max(0, Math.round(sec));
  return n < 60 ? `${n}초` : `${Math.floor(n / 60)}분 ${n % 60}초`;
}

// <podeN>.state → 단계마다 [칩 종류, 덧붙일 글]
function chips(d, saved, now) {
  const off = (step) => (step === "bag" && !saved.bag) || (step === "camera" && !saved.camera);
  const at = STEPS.findIndex(([step]) => step === d.STEP);
  return STEPS.map(([step], i) => {
    if (d.STEP === "watch") {   // 준비된 뒤 지켜보기: 내려간 것에 표시
      if (d.RESULT === "fail" && step === ((d.MSG || "").includes("카메라") ? "camera" : "start")) return ["fail", ""];
      if (d.RESULT === "unknown" && step === "status") return ["unknown", ""];
      return [off(step) ? "off" : "ok", ""];
    }
    if (i > at) return ["todo", ""];
    if (i < at) return [off(step) ? "off" : "ok", ""];
    if (d.RESULT === "run") return ["run", d.AT ? ` ${elapsed(now - Number(d.AT))}` : ""];
    if (d.RESULT === "skip") return [off(step) ? "off" : "ok", ""];
    return [CHIP[d.RESULT] ? d.RESULT : "unknown", ""];
  });
}

function podeSummary(p, d) {
  if (!d.STEP) return "아직 시작하지 않음";
  if (d.STEP === "stop") return STOP_TEXT[d.RESULT] || "정지 결과 확인 못함";
  if (d.ready) return `준비됨 (${d.home_input ? "시험판" : "정규판"})`;
  if (d.RESULT === "fail") return "멈춤";
  if (d.RESULT === "unknown") return "결과 확인 못함";
  return p.phase === "failed" ? "멈춤" : "기다리는 중";
}

function podeLine(s, k, d) {
  const p = s.pode;
  const li = el("li", null, d.RESULT === "fail" ? "fail" : d.ready ? "ready" : "");
  li.append(el("strong", podeName(k)));
  if (d.STEP && d.STEP !== "stop") {
    const marks = chips(d, s.pode_saved.podes[k], s.read_at);
    STEPS.forEach(([, label], i) => {
      const [kind, extra] = marks[i];
      li.append(el("span", `${CHIP[kind]} ${label}${extra}`, `chip ${kind}`));
    });
  }
  li.append(el("span", podeSummary(p, d), "summary"));
  if (p.phase !== "stopping" && (d.RESULT === "fail" || d.RESULT === "unknown")) {
    const btn = el("button", "다시 시작");
    btn.dataset.action = "pode:restart";
    btn.dataset.robot = k;
    li.append(btn);
  }
  if (d.MSG) li.append(el("div", d.MSG, "msg"));
  return li;
}

function renderPode(s) {
  const p = s.pode;
  syncPodeInputs(s);
  const session = hasSession(p);
  const names = Object.keys(p.robots);
  const stale = Boolean(p.stale);   // 서버가 판단
  const failed = session && (p.phase === "failed" || Object.values(p.robots).some((d) => d.RESULT === "fail"));
  const ready = session && names.length && names.every((k) => p.robots[k].ready);
  $("#card-pode").className = "card wide " + (!session ? "off" : failed || stale ? "bad" : ready ? "on" : "mid");
  $("#pode-session").textContent = session
    ? `세션 ${p.session} · ${p.phase ? PHASE[p.phase] || p.phase : stale ? "상태 모름" : "시작하는 중"}` : "세션 없음";
  $("#pode-stale").hidden = !stale;
  $("#pode-status").replaceChildren(...(session ? names.map((k) => podeLine(s, k, p.robots[k])) : []));
  const hint = $("#pode-hint");
  hint.textContent = `${COUNT[names.length] || ""} 준비되면 주행 관제를 켜세요`;
  hint.hidden = !(session && names.length && p.phase !== "stopping");
}

// 주행 관제를 실물 Pode로 켠 때만 [영상 확인]을 쓸 수 있음
function renderVideo(s) {
  const c = s.fleet.running;
  const real = Boolean(c) && PODES.some((k) => c[`${k}_mock`] === false);
  $("#video-check").disabled = !real || checkingVideo;
  if (!real) $("#video-result").textContent = "";
}

let checkingVideo = false;

async function checkVideo() {
  checkingVideo = true;
  $("#video-check").disabled = true;
  $("#video-result").textContent = "확인하는 중…";
  try {
    const r = await fetch("/api/video", { cache: "no-store" });
    if (!r.ok) throw new Error(`응답 ${r.status}`);
    const seen = Object.entries(await r.json());
    $("#video-result").textContent = seen
      .map(([k, v]) => `${podeName(k)} ${v === true ? "영상 받음" : v === false ? "안 들어옴" : "확인 못함"}`)
      .join(" · ");
  } catch (e) {
    $("#video-result").textContent = `확인하지 못했습니다(${e.message})`;
  } finally {
    checkingVideo = false;
    if (lastState) renderVideo(lastState);
  }
}

function render(s) {
  lastState = s;
  const db = setCard("card-db", s.db.health);
  setDetail(db, [
    ["응답", s.db.health === "켜짐" ? yesNo(s.db.ready, "있음", "없음", "모름") : null],
    ["같은 볼륨", s.db.others.length ? `다른 컨테이너 ${s.db.others.join(", ")}` : null],
  ]);

  const b = s.bridge;
  const ws = b.work_state;
  const notes = b.notes || [];
  const bridge = setCard("card-bridge", b.health, notes.includes(ESTOP_FAULT) ? "bad" : null);
  setDetail(bridge, [
    ["실행 망", b.net],
    ["호스트 실행", b.external.length ? b.external.join(", ") : null],
    ["웹 포트 8000", yesNo(b.port_busy, "사용 중", "비었음", "확인 못 함")],
    ["응답", b.health === "켜짐" && !ws ? "없음" : null],
    ["운영 모드", ws ? (SYSTEM_MODE[ws.system_mode] || ws.system_mode) : null],
    ["서비스 실행", ws ? (RUN_MODE[ws.run_mode] || ws.run_mode) : null],
    ["비상정지", b.estop_ready],
  ]);
  bridge.querySelector("[data-field=notes]").replaceChildren(...notes.map((t) => el("p", t, "warn")));
  bridge.querySelector("[data-field=off]").hidden = b.health !== "꺼짐";

  const f = s.fleet;
  const fleet = setCard("card-fleet", f.status);
  setDetail(fleet, [
    ["다른 곳에서 실행", f.external.length ? f.external.join(", ") : null],
    // 항목 이름과 겹치는 앞말은 뺌
    ["세우기 노드", f.stand ? f.stand.replace(/^세우기 노드 /, "") : null],
  ]);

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
  // 화면 파일만 새것이고 서버가 아직 옛것이면(다시 띄우기 전) Pode 칸은 건너뛰고 나머지는 그대로 보임
  if (s.pode_saved) renderPode(s);
  renderVideo(s);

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
  const rl = RL_NAME[f.rl] ? ` · ${RL_NAME[f.rl]}` : "";
  return `실행 중: ${netText(f.net, f.server)} · ${devices}${rl}`;
}

// 고래밥(RL)을 켜면 출고 자리의 실물 팔 하나를 세우기가 쓰므로 출고 팔(Phony)은 목업으로 잠금(서버도 거절)
function applyRl(locked) {
  const rlOn = $("#fleet-rl").value !== "off";
  const phony = $("#dev-phony");
  if (rlOn && !locked) phony.value = "mock";
  phony.disabled = locked || rlOn;
  $("#fleet-rl-note").hidden = !rlOn;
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
  // RL은 저장하지 않음: 켜져 있으면 도는 값, 꺼져 있으면 지금 고른 값을 그대로 둠
  sync("fleet-rl", fleetLock, `${fleetOn}|${fleetOn ? f.rl : ""}`, () =>
    setSelect("fleet-rl", fleetOn ? f.rl || "off" : null, fleetLock));
  applyRl(fleetLock);
  fleetLocked = fleetLock;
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

// Pode 이력의 Pode별 한 줄(설계 5-5). 정지 줄은 bag 경로를 골라 복사할 수 있게 글로 둔다
function podeHistoryLine(verb, k, v) {
  const parts = verb === "stop"
    ? [k, v.step, v.bag_path, v.bag_size]
    : [k, v.host, v.home === "정규판" ? v.home : `HOME=${v.home}`, `bag ${v.bag ? "켬" : "끔"}`,
      v.spot, `카메라 ${v.camera ? "켬" : "끔"}`];
  return el("div", parts.filter(Boolean).join("  "), "sub path");
}

function historyAction(r) {
  const td = el("td", actionLabel(r.target, r.verb, r.net));
  if (r.session) td.append(el("div", r.session, "sub"));
  if (r.robot) td.append(el("div", podeName(r.robot), "sub"));
  if (r.server) td.append(el("div", `주소 ${r.server}`, "sub"));
  if (r.devices) td.append(el("div", deviceText(r.devices), "sub"));
  if (RL_NAME[r.rl]) td.append(el("div", RL_NAME[r.rl], "sub"));
  for (const [k, v] of Object.entries(r.podes || {})) td.append(podeHistoryLine(r.verb, k, v));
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
      el("td", r.result || (r.ok ? "성공" : "실패"), r.ok ? "ok" : "fail"),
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
    // 저장한 로봇 주소가 없을 때 서버가 영상 받을 PC 주소를 구하도록 화면의 첫 주소를 보냄
    const host = PODES.map((k) => podeRow(k).host.value.trim()).find(Boolean);
    const r = await fetch(host ? `/api/state?host=${encodeURIComponent(host)}` : "/api/state", { cache: "no-store" });
    if (!r.ok) throw new Error(`응답 ${r.status}`);
    render(await r.json());
  } catch (e) {
    $("#read-at").textContent = `운영 화면 서버에 연결하지 못했습니다(${e.message})`;
  }
}

// 주행 관제 켜기의 문구 동의. 입력한 문구를 돌려주고, 취소하면 null
function askConsent(consent) {
  const dialog = $("#consent");
  const input = $("#consent-input");
  const ok = $("#consent-ok");
  $("#consent-text").textContent = consent.text;
  $("#consent-phrase").textContent = consent.phrase;
  input.value = "";
  ok.disabled = true;
  return new Promise((resolve) => {
    input.oninput = () => { ok.disabled = input.value !== consent.phrase; };
    input.onkeydown = (ev) => {
      // 한글 조합 중의 Enter는 글자 확정이라 넘김
      if (ev.key === "Enter" && !ev.isComposing && !ok.disabled) dialog.close("ok");
    };
    ok.onclick = () => dialog.close("ok");
    $("#consent-cancel").onclick = () => dialog.close("");
    dialog.onclose = () => resolve(dialog.returnValue === "ok" ? input.value : null);
    dialog.returnValue = "";
    dialog.showModal();
    input.focus();
  });
}

// extra: 요청에 더 싣는 칸(net · server · devices, Pode 연결 칸, consent)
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
    // 단추가 Pode 카드에 있으면 결과 글이 화면 밖일 수 있음
    if (target === "pode") requestAnimationFrame(() => $("#message").scrollIntoView({ block: "nearest" }));
    if (r.status === 202) {
      showMessage(`${label}: 시작했습니다. 결과는 아래 최근 조작에 나옵니다.`, notes);
    } else if (r.status === 200 && data.blocked) {
      showMessage(`${label}: 할 수 없습니다.`, data.blocked, true);
    } else if (r.status === 200 && data.confirm) {
      sending = false;
      if (window.confirm(data.confirm)) return act(target, verb, extra, true);
      showMessage(`${label}: 하지 않았습니다.`, notes);
    } else if (r.status === 200 && data.consent) {
      sending = false;
      const typed = await askConsent(data.consent);
      if (typed !== null) return act(target, verb, { ...extra, consent: typed }, confirmed);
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

// 연결 · 확인에 싣는 칸: 고른 Pode만. 늘 실물 망이라 공용 칸의 디스커버리 주소를 보냄
function podeExtra() {
  const podes = {};
  for (const k of PODES) {
    const row = podeRow(k);
    if (!row.use.checked) continue;
    podes[k] = {
      host: row.host.value.trim(), home: row.home.value.trim(), spot: row.spot.value,
      bag: row.bag.checked, camera: row.camera.checked,
    };
  }
  return {
    server: $("#ds-addr").value.trim(), pc_ip: $("#pode-pc-ip").value.trim(),
    memo: $("#pode-memo").value.trim(), podes,
  };
}

// 켜기 요청에 싣는 칸. 망이 real이면 주소 입력란 값(앞뒤 공백 뺌)을 server로 보냄
function startExtra(target) {
  if (target === "db" || (target !== "bridge" && target !== "central" && target !== "fleet")) return {};
  const net = $(`#${target}-net`).value;
  const extra = { net };
  if (net === "real") extra.server = $("#ds-addr").value.trim();
  if (target === "fleet") {
    extra.devices = Object.fromEntries(DEVICES.map(([k]) => [k, $(`#dev-${k}`).value]));
    extra.rl = $("#fleet-rl").value;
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
    let extra = verb === "start" ? startExtra(target) : {};
    if (target === "pode") {
      if (verb === "start" || verb === "check") extra = podeExtra();
      else if (verb === "restart") extra = { robot: btn.dataset.robot };
    }
    act(target, verb, extra, false);
  } else if (btn.dataset.log) {
    showLogs(btn.dataset.log);
  } else if (btn.id === "video-check") {
    checkVideo();
  } else if (btn.id === "logs-close") {
    $("#logs").hidden = true;
  }
});

$("#ds-addr").addEventListener("input", (ev) => { ev.target.dataset.touched = "1"; });
$("#pode-pc-ip").addEventListener("input", (ev) => { ev.target.dataset.touched = "1"; });
// 확인 문구는 손으로 치게 함(붙여넣기 · 끌어 놓기 막음)
for (const type of ["paste", "drop"]) $("#consent-input").addEventListener(type, (ev) => ev.preventDefault());

$("#fleet-rl").addEventListener("change", () => applyRl(fleetLocked));

$("#card-pode").addEventListener("change", (ev) => {
  if (ev.target.matches(".pode-spot, .pode-use")) drawSpotMap();
});

drawSpotBase();
drawSpotMap();
refresh();
setInterval(refresh, POLL_MS);
setInterval(renderBusy, 1000);
