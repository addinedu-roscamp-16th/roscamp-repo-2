// ---- admin/map.js 시험 (Task 3이 같은 파일에 DOM 시험을 더함) ----
import { test, eq, ok } from "./harness.js";
import { MAP, mapPoint, mapView, mapLive, drawMap, MAP_IMAGE } from "../admin/map.js";
import { MAP_TEXT } from "../common/words.js";
const near = (a, b, m) => ok(Math.abs(a - b) < 1e-6, `${m}: 기대 ${b}, 실제 ${a}`);
const pod = (id, o = {}) => ({ robot_id: id, kind: "POD", fsm_state: "IDLE", fault: "NONE", fault_reason: "",
  battery: 80, x: 0.12, y: 0.103, yaw: Math.PI / 2, trip_id: "", ...o });
const arm = (id, fsm_state = "IDLE", fault = "NONE") => ({ robot_id: id, kind: "ARM", fsm_state, fault });
const drop = (r, k) => { const c = { ...r }; delete c[k]; return c; };

test("map: mapPoint 원점 · 오른쪽 위 끝 · 충전 자리", () => {
  for (const [x, y, px, py] of [[-0.15, -0.15, 0, 128], [2.13, 1.13, 228, 0],
      [0.12, 0.103, 27, 102.7], [0.38, 0.103, 53, 102.7], [0.64, 0.103, 79, 102.7]]) {
    const p = mapPoint(x, y, 0); near(p.px, px, `px ${x}`); near(p.py, py, `py ${y}`);
  }
});
test("map: mapPoint 회전", () => {
  for (const [yaw, deg] of [[0, 0], [Math.PI / 2, -90], [-Math.PI / 2, 90], [Math.PI, -180], [-Math.PI, 180]])
    near(mapPoint(0, 0, yaw).deg, deg, `yaw ${yaw}`);
  const a = mapPoint(0, 0, Math.PI).deg * Math.PI / 180, b = mapPoint(0, 0, -Math.PI).deg * Math.PI / 180;
  near(Math.cos(a), Math.cos(b), "cos"); near(Math.sin(a), Math.sin(b), "sin");   // ±π 같은 방향(왼쪽)
});
const MISSING = [
  ["상태 빈 칸", pod("p", { fsm_state: "" })], ["위치 확인 중", pod("p", { fsm_state: "LOCALIZING" })],
  ["셋 다 0", pod("p", { x: 0, y: 0, yaw: 0 })], ["서비스 제외", pod("p", { fault: "OUT_OF_SERVICE" })],
  ["null", pod("p", { yaw: null })], ["yaw 칸 없음", drop(pod("p"), "yaw")], ["x 칸 없음", drop(pod("p"), "x")],
  ["y 칸 없음", drop(pod("p"), "y")], ["NaN", pod("p", { x: NaN })],
  ["+Infinity", pod("p", { y: Infinity })], ["-Infinity", pod("p", { yaw: -Infinity })],
  ["그림 밖 동", pod("p", { x: 2.14 })], ["그림 밖 남", pod("p", { y: -0.16 })],
  ["비상정지 + 셋 다 0", pod("p", { fsm_state: "ESTOP", x: 0, y: 0, yaw: 0 })],
  ["오류 + 셋 다 0", pod("p", { fault: "ERROR", x: 0, y: 0, yaw: 0 })],
];
for (const [name, r] of MISSING) test(`map: 뺌 — ${name}`, () => {
  const v = mapView([r]); eq(v.markers, []); eq(v.missing, ["p"]);
});
test("map: 경계는 안", () => {
  eq(mapView([pod("a", { x: -0.15, y: -0.15 }), pod("b", { x: 2.13, y: 1.13 })]).missing, []);
});
test("map: 또렷 — 비상정지 · 바구니 확인 대기 · 평소", () => {
  const v = mapView([pod("a", { fsm_state: "ESTOP" }), pod("b", { fault_reason: "BASKET_CHECK" }), pod("c")]);
  eq(v.markers.map(m => [m.robotId, m.dim]), [["a", false], ["b", false], ["c", false]]);
  eq(v.markers[1].tone, "bad");   // robotWord와 같은 색
});
test("map: D-1 고장 셋은 흐림", () => {
  const v = mapView(["ERROR", "COMM_LOST", "RECOVERING"].map((f, i) => pod(`p${i}`, { fault: f })));
  eq(v.markers.map(m => m.dim), [true, true, true]); eq(v.missing, []);
});
test("map: 뺌은 D-1보다 먼저", () => {   // Review Focus 5
  const v = mapView([pod("a", { fault: "COMM_LOST", fsm_state: "LOCALIZING" }),
                     pod("b", { fault: "COMM_LOST", fsm_state: "" }), pod("c", { fault: "ERROR", x: 9 })]);
  eq(v.markers, []); eq(v.missing, ["a", "b", "c"]);
});
test("map: 같은 robot_id 두 줄 — 뒤 줄이 뺌이면 뺌", () => {   // Review Focus 3
  const v = mapView([pod("p1"), pod("p1", { fsm_state: "LOCALIZING" })]);
  eq(v.markers, []); eq(v.missing, ["p1"]);
});
test("map: ARM 없음 · robot_id 순 · 3대 · 0대", () => {
  const arm = { robot_id: "arm_ship", kind: "ARM", fsm_state: "IDLE", fault: "NONE", x: 0.5, y: 0.5, yaw: 0 };
  const v = mapView([pod("pode3"), arm, pod("pode1"), pod("pode2")]);
  eq(v.markers.map(m => m.robotId), ["pode1", "pode2", "pode3"]); eq(v.empty, false);
  eq(mapView([arm]).empty, true); eq(mapView([]).empty, true);
});
test("map: 섞인 입력 — 정상 · 그림 밖 · ARM", () => {
  const arm = { robot_id: "arm_left", kind: "ARM", fsm_state: "ERROR", fault: "ERROR", x: 0, y: 0, yaw: Math.PI / 2 };
  const v = mapView([pod("pode1"), pod("pode2", { x: 3.4 }), arm]);
  eq(v.markers.map(m => m.robotId), ["pode1"]); eq(v.missing, ["pode2"]);
});
test("map: Phody는 어느 한 팔의 장애라도 동작 상태보다 먼저 표시", () => {
  for (const [broken, working] of [["arm_left", "arm_right"], ["arm_right", "arm_left"]]) {
    const v = mapView([arm(broken, "ERROR"), arm(working, "PICKING"), arm("arm_ship", "SWAPPING")]);
    eq(v.stations, { Phony: "active", Phody: "fault" });
    eq(v.markers, []);
  }
  const v = mapView([arm("arm_left", "PLACING"), arm("arm_right", "PICK_WAITING"), arm("arm_ship", "TAKE_WAITING")]);
  eq(v.stations, { Phony: "idle", Phody: "active" });
});
test("map: mapLive — 연결됨이고 이번 연결에서 스냅샷을 받았을 때만", () => {
  eq([[true, true], [true, false], [false, true], [false, false]].map(([conn, fresh]) => mapLive({ conn, fresh })),
     [true, false, false, false]);
});

// 화면이 배터리 % · 위치로 짐작하는 표시 (map.js markerState 주석: 기준 20% · 80%, 충전 칸 P-1 ~ P-3)
const YARD = { x: 1.0, y: 0.55 };   // 충전 칸이 아닌 바닥
test("map: 충전 자리 · 배터리 낮음은 배터리 %와 위치로 짐작, 고장이 먼저", () => {
  const v = mapView([
    pod("pode1", { fsm_state: "DOCKED", battery: 40 }),               // P-1 칸, 덜 참
    pod("pode2", { ...YARD }),                                          // 바닥, 80%
    pod("pode3", { ...YARD, fsm_state: "MOVING", battery: 50 }),
  ]);
  eq(v.markers.map(m => m.label), ["① 충전 자리", "② 대기", "③ 주행"]);
  for (const [state, label] of [
    [{ fsm_state: "DOCKED" }, "① 도킹됨"],                               // 칸 안이어도 80%면 다 참
    [{ x: 0.38, battery: 79 }, "① 충전 자리"],                           // P-2 칸
    [{ x: 0.64, y: 0.15, battery: 10 }, "① 충전 자리"],                  // P-3 칸 안(중심에서 4.7 cm)
    [{ x: 0.64, y: 0.24, battery: 10 }, "① 배터리 낮음"],                // 칸 입구 E-3는 칸 밖
    [{ ...YARD, battery: 20 }, "① 배터리 낮음"],                         // 20%도 낮음
    [{ ...YARD, battery: 21 }, "① 대기"],
    [{ ...YARD, fsm_state: "MOVING", battery: 15 }, "① 배터리 낮음"],    // 달리는 중이어도 낮음이 먼저
    [{ fsm_state: "MOVING", battery: 40 }, "① 주행"],                    // 칸 안이어도 달리면 충전 자리 아님
    [{ battery: null }, "① 대기"],                                       // 배터리 모름이면 짐작 안 함
    [{ ...YARD, battery: 0 }, "① 대기"],                                 // 0 이하는 주행 관제처럼 값 없음
    [{ ...YARD, battery: -1 }, "① 대기"],                                // Pode가 배터리를 모를 때 보내는 -1
    [{ battery: -1 }, "① 대기"],                                         // 칸 안이어도 -1이면 충전 자리 아님
    [{ fsm_state: "DOCKING", battery: 40 }, "① 도킹 중"],                 // 칸 안이어도 멈추기 전이면 원래 상태 글
    [{ fsm_state: "ESTOP", battery: 10 }, "① 비상정지"],
    [{ fault_reason: "BASKET_CHECK", battery: 10 }, "① 바구니 확인 대기"],
    [{ fault: "COMM_LOST", battery: 10 }, "① 오류"],
  ]) {
    eq(mapView([pod("pode1", state)]).markers[0].label, label, JSON.stringify(state));
  }
});

// ---- drawMap: 실제 DOM · 관리자 스타일 (Task 3) ----
const LIVE = { conn: true, fresh: true };
let cssReady = null;   // 관리자 스타일 한 번만
const withCss = () => cssReady ??= new Promise((res, rej) => {
  const l = document.createElement("link"); l.rel = "stylesheet"; l.href = "../admin/style.css";
  l.onload = res; l.onerror = () => rej(new Error("style.css 못 읽음")); document.head.append(l);
});
async function dom(fn) {   // 스타일을 불러 box를 만들고, 끝나면 지움
  await withCss();
  const b = document.createElement("div"); b.className = "map-box";
  b.innerHTML = '<p class="map-wait">네비게이션 화면 준비 중</p>'; document.body.append(b);
  try { await fn(b); } finally { b.remove(); }
}
const until = async (f, ms = 3000) => { const t0 = performance.now(); while (!f()) { if (performance.now() - t0 > ms) throw new Error("시간 초과"); await new Promise(r => setTimeout(r, 20)); } };
const num = (s, name) => s.match(new RegExp(`${name}\\(([-\\d.e]+)(?:,\\s*([-\\d.e]+))?\\)`)).slice(1).filter(v => v != null).map(Number);
const outer = (g) => num(g.getAttribute("transform"), "translate");
const inner = (g) => num(g.querySelector(":scope > g").getAttribute("transform"), "rotate")[0];
const status = (b) => { const p = b.querySelector(".map-status"); return p.hidden ? "" : p.textContent; };
const hiddenMarks = (b) => getComputedStyle(b.querySelector(".map-marks")).display === "none";

test("map: 실제 그림은 읽힘", () => dom(async (b) => {
  drawMap(b, mapView([pod("pode1")]), LIVE);
  await until(() => b.dataset.image !== "loading"); eq(b.dataset.image, "ok"); eq(status(b), ""); ok(!hiddenMarks(b));
  ok(b.querySelector("image").getAttribute("href").endsWith("/img/arena_v7_a1.png") && MAP_IMAGE.endsWith("/img/arena_v7_a1.png"));
}));
test("map: 나쁜 주소는 오류, 다시 그려도 유지", () => dom(async (b) => {   // Review Focus 4
  drawMap(b, mapView([pod("pode1")]), LIVE, "../img/없는_그림.png");
  await until(() => b.dataset.image === "error");
  const img = b.querySelector("image");
  for (let i = 0; i < 5; i++) drawMap(b, mapView([pod("pode1", { x: 0.12 + i * 0.01 })]), LIVE, "../img/없는_그림.png");
  eq(b.querySelectorAll("image").length, 1); ok(b.querySelector("image") === img);
  eq(status(b), MAP_TEXT.imageError); ok(hiddenMarks(b), "표식이 실제 스타일로 숨음");
}));
test("map: <image> 하나, 두 번 그려도 같은 노드", () => dom((b) => {   // Review Focus 1
  drawMap(b, mapView([pod("pode1")]), LIVE);
  const img = b.querySelector("image"); drawMap(b, mapView([pod("pode1", { x: 0.38 })]), LIVE);
  eq(b.querySelectorAll("image").length, 1); ok(b.querySelector("image") === img); ok(!b.querySelector(".map-wait"));
  near(outer(b.querySelector("g.map-pode"))[0], 53, "새 자리");
}));
test("map: 표식 자리 · 회전 · 이름은 돌리지 않음", () => dom((b) => {
  drawMap(b, mapView([pod("pode1", { yaw: 0 }), pod("pode2", { x: 0.38 })]), LIVE);
  const gs = [...b.querySelectorAll("g.map-pode")]; eq(gs.length, 2);
  const [x, y] = outer(gs[1]); near(x, 53, "px"); near(y, 102.7, "py");
  near(inner(gs[0]), 0, "yaw 0"); near(inner(gs[1]), -90, "yaw π/2");
  for (const g of gs) ok(g.querySelector("text:not(.map-last)").parentNode === g, "이름은 바깥 g 바로 아래");
}));
test("map: 가까운 세 대도 점 · 화살표가 셋", () => dom((b) => {   // 충전 자리 P-1 ~ P-3
  drawMap(b, mapView([pod("pode1", { x: 0.64 }), pod("pode2", { x: 0.38 }), pod("pode3", { x: 0.12 })]), LIVE);
  const gs = [...b.querySelectorAll("g.map-pode")]; eq(gs.length, 3);
  for (const g of gs) ok(g.querySelector(":scope > g .map-rover") && g.querySelector(":scope > g .map-heading"), g.dataset.robot);   // 몸체 · 방향 표시
}));
test("map: 팔 영역은 고정하고 실제 상태의 표식만 바뀜", () => dom((b) => {
  drawMap(b, mapView([pod("pode3", { fsm_state: "DOCKED", battery: 40 })]), LIVE);   // 충전 칸 · 덜 참
  const stations = [...b.querySelectorAll(".map-station")];
  eq(stations.map(g => g.dataset.station), ["Phony", "Phody"]);
  ok(b.querySelector('[data-robot="pode3"] .map-bolt'));
  drawMap(b, mapView([pod("pode3", { fsm_state: "MOVING", yaw: Math.PI })]), LIVE);
  eq(b.querySelector(".map-name").textContent, "③ 주행");
  near(inner(b.querySelector(".map-pode")), -180, "새 방향");
  ok(b.querySelector(".map-driving .map-heading") && !b.querySelector(".map-bolt"));
  ok(stations.every(g => b.contains(g)));
}));
test("map: 동작 중에는 경광등 점멸, 장애는 빨간등 천천히 점멸", () => dom((b) => {
  const active = mapView([arm("arm_left", "PLACING"), arm("arm_right"), arm("arm_ship", "TAKING_FULL")]);
  drawMap(b, active, LIVE);
  const phody = b.querySelector('[data-station="Phody"]');
  const phony = b.querySelector('[data-station="Phony"]');
  const beacon = phody.querySelector(".map-beacon");
  const lamp = phody.querySelector(".map-beacon-core");
  eq(phody.getAttribute("aria-label"), "Phody · 동작 중");
  const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
  eq(getComputedStyle(beacon).animationName, reducedMotion ? "none" : "map-beacon-blink");
  eq(getComputedStyle(phody.querySelector(".map-plaque-front")).fill, "rgb(255, 248, 218)");
  const failed = mapView([arm("arm_left", "PLACING"), arm("arm_right", "ERROR", "ERROR"), arm("arm_ship", "TAKING_FULL")]);
  drawMap(b, failed, LIVE);
  eq(phody.getAttribute("aria-label"), "Phody · 오류");
  eq(phony.getAttribute("aria-label"), "Phony · 동작 중");
  eq(getComputedStyle(lamp).fill, "rgb(239, 55, 75)");
  eq(getComputedStyle(beacon).animationName, reducedMotion ? "none" : "map-beacon-alarm");
  if (!reducedMotion) eq(getComputedStyle(beacon).animationDuration, "2.8s");   // 노란 깜빡임(1.4s)보다 느림
  drawMap(b, active, { ...LIVE, estopActive: true });
  eq([phody.dataset.status, phony.dataset.status], ["stopped", "stopped"]);
  const paused = mapView([arm("arm_left", "PAUSED"), arm("arm_right", "PICKING"), arm("arm_ship")]);
  drawMap(b, paused, LIVE);                                             // 팔 확인 필요: 주황 고정등, 동작 중보다 먼저
  eq(phody.getAttribute("aria-label"), "Phody · 팔 확인 필요");
  eq(getComputedStyle(lamp).fill, "rgb(247, 103, 7)");
  eq(getComputedStyle(beacon).animationName, "none");
  drawMap(b, failed, { ...LIVE, estopActive: true });                  // 비상정지 중 장애는 가리지 않음
  eq([phody.dataset.status, phony.dataset.status], ["fault", "stopped"]);
  eq(getComputedStyle(phony.querySelector(".map-beacon")).animationName, reducedMotion ? "none" : "map-beacon-alarm");
  const mixed = mapView([arm("arm_left", "ESTOP"), arm("arm_right", "IDLE", "COMM_LOST"), arm("arm_ship")]);
  drawMap(b, mixed, LIVE);                                              // 한 팔 비상정지 · 한 팔 끊김이면 끊김이 먼저
  eq(phody.dataset.status, "offline");
  const lost = mapView([arm("arm_left"), arm("arm_right"), arm("arm_ship", "IDLE", "COMM_LOST")]);
  drawMap(b, lost, { ...LIVE, estopActive: true });                    // 통신 끊김도 가리지 않음
  eq([phody.dataset.status, phony.dataset.status], ["stopped", "offline"]);
  drawMap(b, active, { conn: true, fresh: false });
  eq([phody.dataset.status, phony.dataset.status], ["unknown", "unknown"]);
}));
test("map: 이웃 충전 칸 Pode의 이름표는 겹치지 않음, 판 이름 · 상태 글도 겹치지 않음", () => dom((b) => {
  drawMap(b, mapView([pod("pode1", { battery: 40 }), pod("pode2", { x: 0.38, battery: 30 }), pod("pode3", { x: 0.64, battery: 30 })]), LIVE);
  const boxes = [...b.querySelectorAll(".map-name")].map(t => t.getBoundingClientRect());
  eq(boxes.length, 3);
  for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) {
    const [p, q] = [boxes[i], boxes[j]];
    ok(!(p.left < q.right && q.left < p.right && p.top < q.bottom && q.top < p.bottom), `이름표 ${i}, ${j} 겹침`);
  }
  for (const g of b.querySelectorAll(".map-station")) {
    // 글 상자는 글꼴 위아래 여백까지 잡아 늘 겹치므로, 기준선 간격으로 본다:
    // 이름 아래 끝(약 0.2em) + 상태 글 윗 끝(약 0.85em) ≈ 6.5 그림 단위.
    const nameY = Number(g.querySelector(".map-station-name").getAttribute("y"));
    const stateY = Number(g.querySelector(".map-station-state").getAttribute("y"));
    const plateH = Number(g.querySelector(".map-plaque-front").getAttribute("height"));
    ok(stateY - nameY >= 7, `${g.dataset.station} 이름 · 상태 간격 ${stateY - nameY}`);
    ok(stateY + 1.5 <= plateH, `${g.dataset.station} 상태 글이 판 밖`);
  }
}));
test("map: 1.2배와 1.5배는 점유 지도에 같은 비율로 적용", () => dom((b) => {
  b.style.width = "840px";
  drawMap(b, mapView([]), LIVE);
  const map = b.querySelector(".map-svg");
  const base = map.getBoundingClientRect().width;
  for (const scale of [1.2, 1.5]) {
    b.dataset.scale = scale;
    ok(Math.abs(map.getBoundingClientRect().width - base * scale) < 0.1, `${scale}배 폭`);
  }
}));
test("map: 상태 줄 차례 — 끊김 > 그림 오류 > 기다림", () => dom((b) => {   // 오류 사건을 직접 냄
  drawMap(b, mapView([]), LIVE, "../img/없는_그림.png"); eq(status(b), MAP_TEXT.waiting);   // 아직 읽는 중
  b.querySelector("image").dispatchEvent(new Event("error")); eq(status(b), MAP_TEXT.imageError);
  drawMap(b, mapView([]), { conn: false, fresh: false }, "../img/없는_그림.png"); eq(status(b), MAP_TEXT.stale);
}));
test("map: 흐림 · 또렷 — 다시 연결 뒤 첫 스냅샷까지 흐림(실제 스타일)", () => dom((b) => {
  const flow = [[{ conn: false, fresh: false }, true], [{ conn: true, fresh: false }, true], [LIVE, false]];
  for (const [live, dim] of flow) {   // 끊김 → 열림(스냅샷 전) → 스냅샷 받음
    drawMap(b, mapView([pod("pode1")]), live);
    eq(Number(getComputedStyle(b.querySelector(".map-marks")).opacity) < 1, dim, JSON.stringify(live));
    eq(status(b), dim ? MAP_TEXT.stale : "");
  }
}));
test("map: D-1 표식에 '마지막으로 받은 위치'", () => dom((b) => {
  drawMap(b, mapView([pod("pode2", { fault: "COMM_LOST" })]), LIVE);
  const g = b.querySelector("g.map-pode"); ok(g.classList.contains("dim"));
  ok(Number(getComputedStyle(g).opacity) < 1); eq(g.querySelector(".map-last").textContent, MAP_TEXT.last);
}));
test("map: 목록 [] → 정상 → [], 안내 줄", () => dom((b) => {
  drawMap(b, mapView([]), LIVE); eq(status(b), MAP_TEXT.waiting);
  drawMap(b, mapView([pod("pode1"), pod("pode3", { fsm_state: "LOCALIZING" })]), LIVE);
  eq(status(b), ""); eq(b.querySelector(".map-missing").textContent, MAP_TEXT.missing(["pode3"]));
  drawMap(b, mapView([]), LIVE); eq(b.querySelectorAll("g.map-pode").length, 0); ok(b.querySelector(".map-missing").hidden);
}));
test("map: 빠진 Pode의 표식이 남지 않음", () => dom((b) => {   // Review Focus 2
  drawMap(b, mapView([pod("pode1"), pod("pode2")]), LIVE);
  drawMap(b, mapView([pod("pode1"), pod("pode2", { fault: "OUT_OF_SERVICE" })]), LIVE);
  eq([...b.querySelectorAll("g.map-pode")].map(g => g.dataset.robot), ["pode1"]);
  drawMap(b, mapView([pod("pode1")]), LIVE); ok(b.querySelector(".map-missing").hidden);
}));
test("map: 가장자리 이름 · 흐림 글은 그림 안", () => dom((b) => {
  drawMap(b, mapView([pod("pode_east", { x: 2.12, y: 0.5, fault: "COMM_LOST" }), pod("pode_north", { x: 1.0, y: 1.12 })]), LIVE);
  for (const g of b.querySelectorAll("g.map-pode")) {
    const [px, py] = outer(g);
    for (const t of g.querySelectorAll("text")) {
      const bb = t.getBBox();
      ok(px + bb.x >= -1e-6 && px + bb.x + bb.width <= 228 + 1e-6 && py + bb.y >= -1e-6 && py + bb.y + bb.height <= 128 + 1e-6, `${g.dataset.robot} ${t.textContent}`);
    }
  }
  eq(b.querySelector('[data-robot="pode_east"] .map-last').textContent, MAP_TEXT.last);
}));
test("map: 화면 글 · 접근성 이름에 내부 이름 없음", () => dom((b) => {   // 반목표 2
  drawMap(b, mapView([pod("pode1", { fsm_state: "LOCALIZING" }), pod("pode2", { fault: "COMM_LOST" }), pod("pode3", { fsm_state: "ESTOP" })]), { conn: false, fresh: false });
  const txt = [b.textContent, ...[...b.querySelectorAll("[aria-label]")].map(e => e.getAttribute("aria-label")),
               ...[...b.querySelectorAll("title")].map(e => e.textContent)].join(" ");
  ok(!/LOCALIZING|COMM_LOST|OUT_OF_SERVICE|RECOVERING|ESTOP|yaw|map|fleet|central|DB|\d\.\d/.test(txt), txt);
}));
test("map: 이름은 숫자 순(pode2가 pode10보다 앞)", () => {
  const v = mapView([pod("pode10"), pod("pode2", { x: 0.38 }), pod("pode11", { x: undefined })]);
  eq(v.markers.map(m => m.robotId), ["pode2", "pode10"]); eq(v.missing, ["pode11"]);
});
