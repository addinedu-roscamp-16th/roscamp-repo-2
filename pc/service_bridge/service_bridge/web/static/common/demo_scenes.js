// ---- 가짜 데이터 장면 (설계 4.3). 화면마다 따로 돈다 ----

import { holdButtons } from "../admin/state.js";   // 접수 거절(409 ORDER_STATE)도 화면 버튼과 같은 5-1 표로

// ---- 상품 셋 (스토리보드의 세 상품) ----
const PRODUCTS = [
  { product_id: 1, kind: "mentos", name: "미니멘토스 레인보우", stock_qty: 12 },
  { product_id: 2, kind: "mygummy", name: "과즙팡 비타민 마이구미", stock_qty: 5 },
  { product_id: 3, kind: "choco_bar", name: "자유시간 Mini", stock_qty: 0 },
];
const FLOW = ["접수됨", "준비 중", "출고 중", "출고 완료"];       // 고객 상태 말
const ADMIN_FLOW = ["RECEIVED", "ASSIGNED", "FILLING", "TRANSPORTING", "SHIPPED"];
const STEP_MS = 1500;

const clone = (x) => JSON.parse(JSON.stringify(x));
const orderNo = (n) => `O-20261126-${String(n).padStart(4, "0")}`;
const at = (hhmm) => `2026-11-26T${hhmm}:00+09:00`;

// ---- 응답 모양: 헤더는 대소문자 가리지 않고 get ----
function reply(status, body, headers = {}) {
  const h = {};
  for (const k of Object.keys(headers)) h[k.toLowerCase()] = String(headers[k]);
  return { status, body, headers: { get: (name) => (Object.hasOwn(h, String(name).toLowerCase()) ? h[String(name).toLowerCase()] : null) } };
}
const reject = (status, code, message, detail = null, headers = {}) => reply(status, { code, message, detail }, headers);

// ---- 장면 모델: data는 스냅샷 data 그대로, 나머지는 대본이 쓰는 번호표 ----
function customerModel() {
  return {
    data: {
      orders: [{ order_id: orderNo(1), status_text: "출고 완료", created_at: at("09:10"), items: [{ product_id: 2, qty: 1 }] }],
      stock: { items: clone(PRODUCTS) },
      notice: null,
      limits: { max_order_items: 8 },
    },
    nextNo: 2,
  };
}
// 운반 건 번호는 실제와 같은 문자열 "<주문 번호>-<순번>"
const tripNo = (order_id, seq) => `${order_id}-${seq}`;
const trip = (trip_id, order_id, status, robot_id, items) => ({
  trip_id, order_id, status, robot_id,
  items: items.map(([product_id, q, placed]) => ({ product_id, qty_ordered: q, qty_placed: placed, qty_missing: 0 })),
});
const robot = (robot_id, fsm_state, fault, battery, x, y, trip_id, kind = "POD", fault_reason = "", yaw = Math.PI / 2) => ({ robot_id, kind, fsm_state, fault, fault_reason, battery, x, y, yaw, trip_id });

function adminModel() {
  return {
    data: {
      orders: [{ order_id: orderNo(1), status: "SHIPPED", created_at: at("09:10"), items: [{ product_id: 2, qty: 1 }] }],
      trips: [trip(tripNo(orderNo(1), 1), orderNo(1), "SHIPPED", "pode1", [[2, 1, 1]])],
      robots: [robot("pode1", "IDLE", "NONE", 86, 0.12, 0.103, ""), robot("pode2", "IDLE", "NONE", 92, 0.38, 0.103, "")],
      work_state: { system_mode: "NORMAL", central: "RUNNING" },
      stock: { items: clone(PRODUCTS) },
    },
    nextNo: 2,
  };
}

// ---- 고객: 주문을 받아 들이고 접수됨 → 출고 완료까지 1.5초 간격 ----
// first: 처음 보낼 단계(race는 접수됨을 먼저 보내서 1), stockDelay: 202 뒤 stock까지 ms
function acceptOrder(ctx, body, { first = 0, stockDelay = 0 } = {}) {
  const m = ctx.model, d = m.data;
  const order_id = orderNo(m.nextNo++);
  const items = ((body && body.items) || []).map(i => ({ product_id: i.product_id, qty: i.qty }));
  const order = { order_id, status_text: FLOW[0], created_at: new Date(ctx.now()).toISOString(), items };
  d.orders.push(order);
  // 재고는 주문 때 줄지 않고 출고 때 준다(이번 주 백엔드는 바꾸지 않음): stock 메시지는 같은 값을 다시 보냄
  const trip_ids = [tripNo(order_id, 1)];
  for (let i = first; i < FLOW.length; i++) {
    ctx.after(STEP_MS * (i - first + 1), () => {
      order.status_text = FLOW[i];
      ctx.emit("order_changed", { order_id, status_text: FLOW[i] });
    });
  }
  ctx.after(stockDelay, () => ctx.emit("stock", clone(d.stock)));
  return { order, response: reply(202, { order_id, status: "RECEIVED", trip_ids }) };
}

// ---- 관리자: 3초 뒤 주문이 들어와 운반 건 · Pode 카드가 1.5초 간격으로 바뀌고, 끝나면 5초 뒤 되풀이 ----
function adminLoop(ctx) {
  const m = ctx.model, d = m.data;
  const run = () => {
    const order_id = orderNo(m.nextNo++), trip_id = tripNo(order_id, 1);
    const items = [[1, 2], [2, 1]];
    const order = { order_id, status: "RECEIVED", created_at: new Date(ctx.now()).toISOString(), items: items.map(([product_id, qty]) => ({ product_id, qty })) };
    const t = trip(trip_id, order_id, "RECEIVED", null, items.map(([p, q]) => [p, q, 0]));
    const pode = d.robots[0];
    d.orders.push(order); d.trips.push(t);
    ADMIN_FLOW.forEach((status, i) => ctx.after(STEP_MS * i, () => {
      order.status = t.status = status;
      if (i >= 1) t.robot_id = "pode1";
      if (status === "TRANSPORTING" || status === "SHIPPED") t.items.forEach(it => { it.qty_placed = it.qty_ordered; });
      Object.assign(pode, [
        // 충전 자리 P-1 -> 남쪽 통로 -> 작업 도크 -> 급행 줄 -> P-1. 단계마다 방향이 다름
        { fsm_state: "IDLE", trip_id: "" },
        { fsm_state: "MOVING", trip_id, x: 1.2, y: 0.25, yaw: 0 },
        { fsm_state: "DOCKED", trip_id, x: 1.887, y: 0.495, yaw: Math.PI / 2, battery: pode.battery - 1 },
        { fsm_state: "MOVING", trip_id, x: 1.2, y: 0.88, yaw: Math.PI, battery: pode.battery - 2 },
        { fsm_state: "IDLE", trip_id: "", x: 0.12, y: 0.103, yaw: Math.PI / 2 },
      ][i]);
      ctx.emit("order_changed", { order_id, status });
      ctx.emit("trip_changed", clone(t));
      ctx.emit("robots", { robots: clone(d.robots) });
      if (i === ADMIN_FLOW.length - 1) ctx.after(5000, run);
    }));
  };
  ctx.after(3000, run);
}

// ---- many: 고객 주문 다섯 개(말 다섯 가지) ----
function manyCustomer() {
  const m = customerModel(), o = m.data.orders;
  const mk = (n, status_text, h, items) => ({ order_id: orderNo(n), status_text, created_at: at(h), items });
  o.length = 0;
  o.push(
    mk(1, "취소됨", "08:30", [{ product_id: 3, qty: 1 }]),
    mk(2, "일부 출고", "08:50", [{ product_id: 1, qty: 3 }, { product_id: 2, qty: 2 }]),
    mk(3, "출고 완료", "09:10", [{ product_id: 2, qty: 1 }]),
    mk(4, "출고 중", "09:40", [{ product_id: 1, qty: 2 }]),
    mk(5, "준비 중", "10:00", [{ product_id: 1, qty: 1 }, { product_id: 2, qty: 1 }]),
  );
  m.nextNo = 6;
  return m;
}

// ---- many: 관리자 주문 네 개 · 운반 건 다섯 개 (8개 주문 → 운반 건 2개, 각 4개), Pode 하나 오류 ----
function manyAdmin() {
  const m = adminModel(), d = m.data;
  const od = (n, status, h, items) => ({ order_id: orderNo(n), status, created_at: at(h), items: items.map(([product_id, qty]) => ({ product_id, qty })) });
  d.orders = [
    od(1, "FILLING_PAUSE", "09:00", [[1, 5], [2, 3]]),
    od(2, "HELD", "09:20", [[2, 2]]),
    od(3, "TRANSPORTING", "09:40", [[1, 2]]),
    od(4, "SHIPPED", "08:40", [[2, 1]]),
  ];
  d.trips = [
    trip(tripNo(orderNo(1), 1), orderNo(1), "FILLING_PAUSE", "pode1", [[1, 4, 2]]),
    trip(tripNo(orderNo(1), 2), orderNo(1), "RECEIVED", null, [[1, 1, 0], [2, 3, 0]]),
    { ...trip(tripNo(orderNo(2), 1), orderNo(2), "HELD", null, [[2, 2, 0]]), hold_reason: "ARM_FAULT" },
    trip(tripNo(orderNo(3), 1), orderNo(3), "TRANSPORTING", "pode2", [[1, 2, 2]]),
    trip(tripNo(orderNo(4), 1), orderNo(4), "SHIPPED", "pode2", [[2, 1, 1]]),
  ];
  d.robots = [
    robot("pode1", "DOCKED", "NONE", 74, 1.887, 0.495, tripNo(orderNo(1), 1)),
    robot("pode2", "MOVING", "NONE", 58, 1.0, 0.58, tripNo(orderNo(3), 1), "POD", "", 0),
    robot("pode3", "ERROR", "ERROR", 31, 0.6, 2.0, ""),   // 일부러 그림 밖: "지도에 없는 Pode" 줄이 보임
    robot("arm_left", "IDLE", "NONE", 100, 0, 0, "", "ARM"),
    robot("arm_right", "IDLE", "NONE", 100, 0, 0, "", "ARM"),
    robot("arm_ship", "IDLE", "NONE", 100, 0, 0, "", "ARM"),
  ];
  m.nextNo = 5;
  return m;
}

// ---- held: HELD 운반 건 둘(팔 장애 · 떨어진 로봇 장애), 팔 arm_left ERROR. 관리 명령 버튼 흐름 ----
function heldAdmin() {
  const m = adminModel(), d = m.data;
  const o1 = orderNo(1), o2 = orderNo(2);
  const od = (order_id, h) => ({ order_id, status: "HELD", created_at: at(h), items: [{ product_id: 1, qty: 2 }] });
  d.orders = [od(o1, "09:30"), od(o2, "09:40")];
  d.trips = [
    { ...trip(tripNo(o1, 1), o1, "HELD", "pode1", [[1, 2, 1]]), hold_reason: "ARM_FAULT" },
    { ...trip(tripNo(o2, 1), o2, "HELD", "pode2", [[1, 2, 0]]), hold_reason: "ROBOT_FAULT", held_from: "FILLING", revived: false },
  ];
  d.robots = [
    robot("pode1", "IDLE", "NONE", 86, 1.2, 0.8, ""), robot("pode2", "IDLE", "NONE", 92, 2.4, 0.8, ""),
    robot("arm_left", "ERROR", "ERROR", 100, 0, 0, "", "ARM"),
  ];
  d.alerts = [{ alert_id: 1, level: "ERROR", code: "NEGATIVE_STOCK", message: "미니멘토스 재고가 모자란 채 출고됐습니다", order_id: o1, trip_id: tripNo(o1, 1), robot_id: "pode1", product_id: 1, detail: null, created_at: at("09:35") }];
  m.nextNo = 3;
  return m;
}
// 떨어진 보류(5-1 표)의 명령 하나를 끝낸 줄: 1.5초 뒤 trip_changed. 보류 칸은 비움
function finishDetached(ctx, t, command) {
  const placed = t.items.reduce((a, i) => a + i.qty_placed, 0), ordered = t.items.reduce((a, i) => a + i.qty_ordered, 0);
  ctx.after(STEP_MS, () => {
    if (command === "requeue_trip") { t.status = "RECEIVED"; t.robot_id = null; }
    else t.status = command === "force_ship" && placed >= ordered ? "SHIPPED" : "PARTIAL";
    t.hold_reason = null; t.held_from = null; t.revived = false;
    ctx.emit("trip_changed", clone(t));
  });
}
function heldPost(ctx, command, body, key) {
  const d = ctx.model.data, cmds = (ctx.scratch.cmds = ctx.scratch.cmds || {});
  const target = body.trip_id || body.robot_id;
  const accepted = { request_id: key, command, target, result: "SENT", reason: "", final_result: null };
  const result = (result, reason = "") => ctx.emit("command_result", { request_id: key, command, target, result, reason, detail: "" });
  if (command === "force_partial" || command === "force_ship" || command === "requeue_trip") {
    const t = d.trips.find(x => x.trip_id === target);
    if (!t) return reply(404, { code: "NOT_FOUND", message: "운반 건 없음", detail: null });
    const allowed = holdButtons(t);
    if (allowed) {                                      // 떨어진 보류: 표에 없으면 접수 때 거절
      if (!allowed.includes(command === "force_partial" ? "force_partial" : command)) {
        return reject(409, "ORDER_STATE", "보류 직전 상태 · 담은 수로는 받을 수 없는 명령", { allowed });
      }
      cmds[key] = { ...accepted, result: "ACCEPTED" };
      finishDetached(ctx, t, command);
    } else if (command === "force_partial" && t.hold_reason === "ARM_FAULT") {
      cmds[key] = { ...accepted, result: "ACCEPTED" };
      ["TRANSPORTING", "PARTIAL"].forEach((status, i) => ctx.after(STEP_MS * (i + 1), () => {
        t.status = status;
        ctx.emit("trip_changed", clone(t));
      }));
    } else {
      cmds[key] = { ...accepted, result: "REJECTED", reason: "ORDER_STATE", final_result: "REJECTED" };
      ctx.after(1000, () => result("REJECTED", "ORDER_STATE"));
    }
  } else if (command === "reinstate") {
    const r = d.robots.find(x => x.robot_id === target);
    if (!r) return reply(404, { code: "NOT_FOUND", message: "로봇 없음", detail: null });
    cmds[key] = { ...accepted, result: "ACCEPTED" };
    ctx.after(STEP_MS, () => {
      r.fault = "NONE"; r.fault_reason = "";
      result("ACCEPTED");
      ctx.emit("robots", { robots: clone(d.robots) });
    });
  } else {
    cmds[key] = { ...accepted, result: "SENT" };
    ctx.after(2000, () => {
      result("UNCONFIRMED");
      ctx.emit("alert_raised", { alert_id: 2, level: "WARN", code: "COMMAND_UNCONFIRMED", message: `관리 명령 ${command} 결과를 모릅니다 (${target})`, order_id: null, trip_id: null, robot_id: body.robot_id || null, product_id: null, detail: null, created_at: at("09:50") });
    });
  }
  return reply(202, { ...accepted, result: "SENT" });
}
function heldGet(ctx, requestId) {
  const c = (ctx.scratch.cmds || {})[requestId];
  return c ? reply(200, { ...c, trip_status: null }) : reply(404, { code: "UNKNOWN_REQUEST", message: "모르는 요청", detail: null });
}

// ---- comm_lost: pode1 통신 끊김(작업대 구역을 쥔 채). [운행 복귀 확인] 손 확인용, 보낸 본문은 콘솔에 남김 ----
function commLostAdmin() {
  const m = adminModel(), d = m.data;
  d.robots[0] = robot("pode1", "IDLE", "COMM_LOST", 86, 0.12, 0.103, "");
  d.alerts = [{ alert_id: 1, level: "WARN", code: "COMM_LOST", message: "no state for 3.0 s, keeps ['HALL', 'WORK_DOCK']", order_id: null, trip_id: null, robot_id: "pode1", product_id: null, detail: null, created_at: at("09:30") }];
  return m;
}

// ---- recovery: 로봇 관제 재시작 뒤 모습. 떨어진 보류 넷(revived) · 로봇에 묶인 보류 · 재배정 대기, 바구니 확인 대기 · 서비스 불가 Pode ----
function recoveryAdmin() {
  const m = adminModel(), d = m.data;
  const od = (n, status, h) => ({ order_id: orderNo(n), status, created_at: at(h), items: [{ product_id: 1, qty: 2 }] });
  // 실제 브리지(Hello)는 되살린 보류에도 원래 robot_id를 남김. requeue_trip 뒤에만 null
  const rv = (n, held_from, placed, robot_id) => ({ ...trip(tripNo(orderNo(n), 1), orderNo(n), "HELD", robot_id, [[1, 2, placed]]), hold_reason: "FLEET_RESTART", held_from, revived: true });
  d.orders = [od(1, "HELD", "09:00"), od(2, "HELD", "09:10"), od(3, "HELD", "09:20"), od(4, "HELD", "09:30"), od(5, "HELD", "09:40"), od(6, "FILLING_PAUSE", "09:50")];
  d.trips = [
    rv(1, "TRANSPORTING", 2, "pode1"), rv(2, "FILLING", 0, "pode1"), rv(3, "FILLING", 1, "pode2"), rv(4, null, 0, "pode2"),
    { ...trip(tripNo(orderNo(5), 1), orderNo(5), "HELD", "pode3", [[1, 2, 1]]), hold_reason: "ARM_FAULT", held_from: "FILLING", revived: false },
    { ...trip(tripNo(orderNo(6), 1), orderNo(6), "FILLING_PAUSE", null, [[1, 2, 1]]), pause_reason: "PICK_FAILED", revived: false },
  ];
  d.robots = [
    robot("pode1", "IDLE", "NONE", 86, 1.2, 0.8, "", "POD", "BASKET_CHECK"),
    robot("pode2", "IDLE", "OUT_OF_SERVICE", 40, 2.4, 0.8, ""),
    robot("pode3", "IDLE", "NONE", 92, 0.64, 0.103, ""),
  ];
  m.nextNo = 7;
  return m;
}

// ---- estop_*: 비상정지 중(ESTOP 보류 건 하나). [비상정지 해제] 뒤 "이미 해제됨" 두 순서를 보임 ----
function estopAdmin(estop) {
  const m = adminModel(), d = m.data, o = orderNo(2), t = tripNo(o, 1);
  d.orders.push({ order_id: o, status: "HELD", created_at: at("09:20"), items: [{ product_id: 1, qty: 2 }] });
  d.trips.push({ ...trip(t, o, "HELD", "pode1", [[1, 2, 1]]), hold_reason: "ESTOP", held_from: "FILLING", revived: false });
  d.robots = [
    { ...robot("pode1", "ESTOP", "NONE", 86, 1.2, 0.8, t) },
    { ...robot("pode2", "ESTOP", "NONE", 92, 2.4, 0.8, "") },
    { ...robot("arm_left", "ESTOP", "NONE", 100, 0, 0, "", "ARM"), lock: true },
    // 정지 신호보다 먼저 고장을 보고한 팔: 카드의 [장애 처리 완료]가 꺼진 까닭 · 출고 팔 고장 안내를 보임
    { ...robot("arm_right", "ERROR", "ERROR", 100, 0, 0, "", "ARM"), lock: true },
    { ...robot("arm_ship", "ERROR", "NONE", 100, 0, 0, "", "ARM"), lock: true },
  ];
  d.work_state = { system_mode: "NORMAL", central: "RUNNING", run_mode: "PAUSE", run_mode_applied: true, close: null, switch: null,
    estop: estop || { active: true, source: "ADMIN", stamp: { sec: 1795000000, nanosec: 0 } } };
  d.estop_url = "http://demo.local:8100/estop";
  m.nextNo = 3;
  return m;
}
// [비상정지 해제]: 202 뒤 해제(work_state)와 거절(command_result NOT_ESTOP)이 0.5초 간격으로 오는데 순서만 장면마다 다름
function estopPost(ctx, command, body, key, offFirst) {
  if (command !== "estop_release") return reject(404, "UNKNOWN_COMMAND", "열지 않은 명령");
  const d = ctx.model.data, cmds = (ctx.scratch.cmds = ctx.scratch.cmds || {});
  const row = { request_id: key, command, target: "", result: "SENT", reason: "", final_result: null };
  cmds[key] = row;
  const off = () => { d.work_state.estop = { ...d.work_state.estop, active: false }; ctx.emit("work_state", clone(d.work_state)); };
  const rejected = () => {
    cmds[key] = { ...row, result: "REJECTED", reason: "NOT_ESTOP", final_result: "REJECTED" };
    ctx.emit("command_result", { request_id: key, command, target: "", result: "REJECTED", reason: "NOT_ESTOP", detail: "" });
  };
  const [first, second] = offFirst ? [off, rejected] : [rejected, off];
  ctx.after(0, first);
  ctx.after(500, second);
  return reply(202, row);
}

// ---- testing: 시험 모드 · DEV, 로봇 여섯(TM-13 시험 화면). 출고 팔은 아직 정상 모드라 로봇이 거절 ----
function testingAdmin() {
  const m = adminModel(), d = m.data;
  const withMode = (r, mode) => ({ ...r, mode, forced: [] });
  d.robots = [
    withMode(robot("pode1", "IDLE", "NONE", 86, 1.2, 0.8, ""), "TEST"),
    withMode(robot("pode2", "IDLE", "NONE", 30, 2.4, 0.8, ""), "TEST"),
    withMode(robot("pode3", "IDLE", "NONE", 92, 3.4, 0.8, ""), "TEST"),
    withMode(robot("arm_left", "IDLE", "NONE", 0, 0, 0, "", "ARM"), "TEST"),
    withMode(robot("arm_right", "IDLE", "NONE", 0, 0, 0, "", "ARM"), "TEST"),
    withMode(robot("arm_ship", "IDLE", "NONE", 0, 0, 0, "", "ARM"), "NORMAL"),
  ];
  d.work_state = { system_mode: "TEST", central: "RUNNING", run_mode: "PAUSE", run_mode_applied: true, close: null, switch: null };
  return m;
}
// 시험 명령 흉내: 0.5초 뒤 결과와 로봇 줄. 로봇 모드가 TEST가 아니면 ROBOT_REJECTED(로봇 코드 NOT_TEST_MODE)
function testingPost(ctx, path, body, key) {
  const d = ctx.model.data, cmds = (ctx.scratch.cmds = ctx.scratch.cmds || {});
  const r = d.robots.find(x => x.robot_id === body.robot_id);
  if (!r) return reject(404, "UNKNOWN_ROBOT", "로봇 이름이 아님");
  const command = path === "force" ? "force_input" : "charge_end";
  const row = { request_id: key, command, target: r.robot_id, result: "SENT", reason: "", final_result: null };
  cmds[key] = row;
  ctx.after(500, () => {
    const ok = r.mode === "TEST";
    if (ok && path === "force") {
      if (body.kind === "CLEAR") r.forced = body.key ? r.forced.filter(k => k !== body.key) : [];
      else if (!r.forced.includes(body.key)) r.forced = [...r.forced, body.key];
    }
    const result = ok ? "ACCEPTED" : "REJECTED";
    const reason = ok ? "" : "ROBOT_REJECTED", detail = ok ? "" : "NOT_TEST_MODE mode is NORMAL";
    cmds[key] = { ...row, result, reason, final_result: result };
    ctx.emit("command_result", { request_id: key, command, target: r.robot_id, result, reason, detail });
    ctx.emit("robots", { robots: clone(d.robots) });
  });
  return reply(202, row);
}

// ---- 장면 표: views(어느 화면에서 도는가), init(view) → 모델, start(ctx), placeOrder(ctx, body, key) ----
const normalStart = (ctx) => { if (ctx.view === "admin") adminLoop(ctx); };
const normalOrder = (ctx, body) => acceptOrder(ctx, body).response;

export const SCENES = {
  normal: {
    views: ["customer", "admin"],
    init: (view) => (view === "admin" ? adminModel() : customerModel()),
    start: normalStart,
    placeOrder: async (ctx, body) => normalOrder(ctx, body),
  },
  // 첫 주문은 재고 부족으로 거절, 그 뒤 재고는 2
  stock: {
    views: ["customer"],
    init: () => customerModel(),
    start: () => {},
    placeOrder: async (ctx, body) => {
      if (!ctx.scratch.rejected) {
        ctx.scratch.rejected = true;
        const want = ((body && body.items) || []).find(i => i.product_id === 1);
        ctx.model.data.stock.items.find(s => s.product_id === 1).stock_qty = 2;
        ctx.after(0, () => ctx.emit("stock", clone(ctx.model.data.stock)));
        return reject(422, "OUT_OF_STOCK", "재고가 부족합니다.", { items: [{ product_id: 1, qty: want ? want.qty : 3, stock_qty: 2 }] });
      }
      return normalOrder(ctx, body);
    },
  },
  // 같은 키 두 번은 503 BUSY, 세 번째 202
  busy: {
    views: ["customer"],
    init: () => customerModel(),
    start: () => {},
    placeOrder: async (ctx, body, key) => {
      const n = ctx.scratch[key] = (ctx.scratch[key] || 0) + 1;
      console.info(`[가짜 데이터] 주문 키 ${key} (${n}번째 보냄)`);
      if (n <= 2) return reject(503, "BUSY", "주문이 몰려 있습니다.", null, { "Retry-After": "1" });
      delete ctx.scratch[key];
      return normalOrder(ctx, body);
    },
  },
  // 점검 안내, 주문은 503 MAINTENANCE, 관리자는 시험 모드
  maintenance: {
    views: ["customer", "admin"],
    init: (view) => {
      const m = view === "admin" ? adminModel() : customerModel();
      if (view === "admin") m.data.work_state.system_mode = "TEST";
      else m.data.notice = { kind: "MAINTENANCE", message: "점검 중" };
      return m;
    },
    notice: true,
    start: normalStart,
    placeOrder: async () => reject(503, "MAINTENANCE", "점검 중입니다."),
  },
  // normal처럼 가다가 두 번째 order_changed 뒤 끊김, 3초 뒤 다시 붙고 스냅샷
  reconnect: {
    views: ["customer", "admin"],
    init: (view) => (view === "admin" ? adminModel() : customerModel()),
    dropAfter: 2, dropMs: 3000,
    start: normalStart,
    placeOrder: async (ctx, body) => normalOrder(ctx, body),
  },
  // order_changed(접수됨)가 202보다 0.5초 먼저
  race: {
    views: ["customer"],
    init: () => customerModel(),
    start: () => {},
    placeOrder: (ctx, body) => {
      const { order, response } = acceptOrder(ctx, body, { first: 1, stockDelay: 500 });
      ctx.emit("order_changed", { order_id: order.order_id, status_text: FLOW[0] });
      return new Promise(res => ctx.after(500, () => res(response)));
    },
  },
  // HELD 운반 건 둘 · 팔 ERROR: [일부 출고 강제 처리] · [장애 처리 완료]
  held: {
    views: ["admin"],
    init: () => heldAdmin(),
    start: () => {},
    placeOrder: async (ctx, body) => normalOrder(ctx, body),
    postCommand: async (ctx, command, body, key) => heldPost(ctx, command, body, key),
    getCommand: async (ctx, requestId) => heldGet(ctx, requestId),
  },
  // 로봇 관제 재시작 뒤: 떨어진 보류 버튼 · 바구니 확인 대기 Pode [다시 투입]
  recovery: {
    views: ["admin"],
    init: () => recoveryAdmin(),
    start: () => {},
    placeOrder: async (ctx, body) => normalOrder(ctx, body),
    postCommand: async (ctx, command, body, key) => heldPost(ctx, command, body, key),
    getCommand: async (ctx, requestId) => heldGet(ctx, requestId),
  },
  // 운영 모드 전환 중(7회차 C-15): 정상 → 시험 ② 기다림(막는 운반 건 하나), 3초 뒤 ⑥ 확인 중 · 빠진 쪽 둘
  switching: {
    views: ["admin"],
    role: "DEV",
    init: () => {
      const m = adminModel(), d = m.data, o = orderNo(2), t = tripNo(o, 1);
      d.trips.push(trip(t, o, "FILLING", "pode1", [[1, 2, 1]]));
      d.orders.push({ order_id: o, status: "FILLING", created_at: at("09:20"), items: [{ product_id: 1, qty: 2 }] });
      d.work_state = { system_mode: "NORMAL", central: "RUNNING", run_mode: "PAUSE", run_mode_applied: true, close: null,
        switch: { phase: "WAITING", from: "NORMAL", to: "TEST", blocking: [{ trip_id: t, status: "FILLING", reason: null }],
          paused_applied: true, cancellable: true, missing: [] } };
      return m;
    },
    start: (ctx) => ctx.after(3000, () => {
      const w = ctx.model.data.work_state;
      w.system_mode = "TEST";
      w.switch = { ...w.switch, phase: "CONFIRMING", blocking: [], cancellable: false, missing: ["central", "fleet"] };
      ctx.emit("work_state", clone(w));
    }),
    placeOrder: async (ctx, body) => normalOrder(ctx, body),
  },
  // 시험 화면(7회차 C-15 TM-13): 시험 모드 · DEV, 로봇 여섯. 강제 입력 · 해제 · 충전 끝내기
  testing: {
    views: ["admin"],
    role: "DEV",
    init: () => testingAdmin(),
    start: () => {},
    placeOrder: async (ctx, body) => normalOrder(ctx, body),
    postTest: async (ctx, path, body, key) => testingPost(ctx, path, body, key),
    getCommand: async (ctx, requestId) => heldGet(ctx, requestId),
  },
  // 비상정지 중: 해제를 누르면 work_state(해제) 다음 command_result(거절), 또는 그 반대
  estop_off_first: {
    views: ["admin"],
    init: () => estopAdmin(),
    start: () => {},
    placeOrder: async (ctx, body) => normalOrder(ctx, body),
    postCommand: async (ctx, command, body, key) => estopPost(ctx, command, body, key, true),
    getCommand: async (ctx, requestId) => heldGet(ctx, requestId),
  },
  // 장치 준비 확인(8회차 B-08): 누르지 않은 정지. 장치 없음(active 없음) · 켜 두고 시작(BOOT)
  estop_device_none: {
    views: ["admin"],
    init: () => estopAdmin({ active: null, source: "", stamp: null }),
    start: () => {},
    placeOrder: async (ctx, body) => normalOrder(ctx, body),
    postCommand: async (ctx, command, body, key) => estopPost(ctx, command, body, key, true),
    getCommand: async (ctx, requestId) => heldGet(ctx, requestId),
  },
  estop_device_boot: {
    views: ["admin"],
    init: () => estopAdmin({ active: true, source: "BOOT", stamp: { sec: 1795000100, nanosec: 0 } }),
    start: () => {},
    placeOrder: async (ctx, body) => normalOrder(ctx, body),
    postCommand: async (ctx, command, body, key) => estopPost(ctx, command, body, key, true),
    getCommand: async (ctx, requestId) => heldGet(ctx, requestId),
  },
  estop_reject_first: {
    views: ["admin"],
    init: () => estopAdmin(),
    start: () => {},
    placeOrder: async (ctx, body) => normalOrder(ctx, body),
    postCommand: async (ctx, command, body, key) => estopPost(ctx, command, body, key, false),
    getCommand: async (ctx, requestId) => heldGet(ctx, requestId),
  },
  // 통신이 끊긴 Pode: [운행 복귀 확인]
  comm_lost: {
    views: ["admin"],
    init: () => commLostAdmin(),
    start: () => {},
    postCommand: async (ctx, command, body, key) => {
      console.info(`[가짜 데이터] ${command} 본문 ${JSON.stringify(body)}`);
      return reply(202, { request_id: key, command, target: body.robot_id, result: "SENT", reason: "", final_result: null });
    },
  },
  // 주문 · 운반 건 여러 개
  many: {
    views: ["customer", "admin"],
    init: (view) => (view === "admin" ? manyAdmin() : manyCustomer()),
    start: () => {},
    placeOrder: async (ctx, body) => normalOrder(ctx, body),
  },
};
