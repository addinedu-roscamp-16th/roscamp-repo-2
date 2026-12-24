// ---- common/demo.js · demo_scenes.js 시험 ----
import { test, eq, ok } from "./harness.js";
import { createDemo } from "../common/demo.js";
import { SCENES } from "../common/demo_scenes.js";
import { holdButtons } from "../admin/state.js";
import { mapView } from "../admin/map.js";

// ---- 가짜 시계: setTimeout을 모아 두고 advance(ms)로 시간 순서대로 돌림 ----
function fakeClock() {
  let t = 0, id = 0, q = [];
  return {
    setTimeout(fn, ms) { q.push({ id: ++id, at: t + (ms || 0), fn }); return id; },
    now: () => t,
    advance(ms) {
      const end = t + ms;
      for (;;) {
        q.sort((a, b) => a.at - b.at || a.id - b.id);
        if (!q.length || q[0].at > end) break;
        const x = q.shift(); t = x.at; x.fn();
      }
      t = end;
    },
  };
}
function open(view, scene) {
  const clock = fakeClock(), msgs = [], states = [];
  const src = createDemo({ view, scene }, clock);
  src.onMessage(m => msgs.push(m));
  src.onState(s => states.push(s));
  clock.advance(0);
  return { clock, msgs, states, src };
}
const tick = () => new Promise(r => setTimeout(r, 0));

test("demo: 첫 메시지는 snapshot", async () => {
  const d = open("customer", "normal");
  eq(d.msgs[0].type, "snapshot");
  eq(d.msgs[0].data.limits.max_order_items, 8);
  eq(d.msgs[0].data.stock.items.map(i => i.name), ["미니멘토스 레인보우", "과즙팡 비타민 마이구미", "자유시간 Mini"]);
  eq(d.msgs[0].data.orders.length, 1);
  eq(d.msgs[0].data.orders[0].status_text, "출고 완료");
  eq(d.states[0], "open");
});
test("demo: 관리자 normal은 3초 뒤 주문이 들어와 SHIPPED까지", async () => {
  const d = open("admin", "normal");
  eq(d.msgs[0].data.work_state.system_mode, "NORMAL");
  d.clock.advance(2999); eq(d.msgs.filter(m => m.type === "trip_changed").length, 0);
  d.clock.advance(1 + 1500 * 5 + 10);
  const st = d.msgs.filter(m => m.type === "trip_changed").map(m => m.data.status);
  eq(st, ["RECEIVED", "ASSIGNED", "FILLING", "TRANSPORTING", "SHIPPED"]);
  ok(d.msgs.some(m => m.type === "robots" && m.data.robots[0].robot_id === "pode1"));
  d.clock.advance(5000 + 100);   // 5초 뒤 다음 주문
  ok(d.msgs.filter(m => m.type === "order_changed").some(m => m.data.order_id === "O-20261126-0003"));
});
test("demo: normal 주문 흐름", async () => {
  const d = open("customer", "normal");
  const r = await d.src.placeOrder({ account_id: 1, items: [{ product_id: 1, qty: 2 }] }, "k1");
  eq(r.status, 202); ok(r.body.order_id.startsWith("O-20261126-"));
  eq(r.body.status, "RECEIVED");
  d.clock.advance(6000);
  const ev = d.msgs.filter(m => m.type === "order_changed");
  eq(ev.map(m => m.data.status_text), ["접수됨", "준비 중", "출고 중", "출고 완료"]);
  eq(ev.map(m => m.seq), [1, 2, 3, 4].map(n => ev[0].seq + n - 1));
  const stock = d.msgs.find(m => m.type === "stock");
  eq(stock.data.items.find(i => i.product_id === 1).stock_qty, 12);
});
test("demo: stock 장면은 첫 주문을 OUT_OF_STOCK으로 거절", async () => {
  const d = open("customer", "stock");
  const r = await d.src.placeOrder({ account_id: 1, items: [{ product_id: 1, qty: 5 }] }, "k1");
  eq(r.status, 422); eq(r.body.code, "OUT_OF_STOCK");
  eq(r.body.detail, { items: [{ product_id: 1, qty: 5, stock_qty: 2 }] });
  d.clock.advance(0);
  eq(d.msgs.find(m => m.type === "stock").data.items.find(i => i.product_id === 1).stock_qty, 2);
  eq((await d.src.placeOrder({ account_id: 1, items: [{ product_id: 1, qty: 2 }] }, "k2")).status, 202);
});
test("demo: busy는 같은 키로 세 번째에 202", async () => {
  const d = open("customer", "busy");
  const orig = console.info, logged = [];
  console.info = (...a) => logged.push(a.join(" "));
  try {
    const a = await d.src.placeOrder({ account_id: 1, items: [{ product_id: 1, qty: 1 }] }, "kk");
    const b = await d.src.placeOrder({ account_id: 1, items: [{ product_id: 1, qty: 1 }] }, "kk");
    const c = await d.src.placeOrder({ account_id: 1, items: [{ product_id: 1, qty: 1 }] }, "kk");
    eq([a.status, b.status, c.status], [503, 503, 202]);
    eq(a.body.code, "BUSY"); eq(a.headers.get("Retry-After"), "1");
    eq(c.headers.get("Retry-After"), null);
  } finally { console.info = orig; }
  eq(logged.length, 3); ok(logged.every(l => l.includes("kk")));
});
test("demo: maintenance", async () => {
  const d = open("customer", "maintenance");
  eq(d.msgs[0].data.notice.kind, "MAINTENANCE");
  eq(d.msgs[1].type, "customer_notice");
  eq(d.msgs[1].data, { kind: "MAINTENANCE", message: "점검 중" });
  const r = await d.src.placeOrder({ account_id: 1, items: [{ product_id: 1, qty: 1 }] }, "k");
  eq(r.status, 503); eq(r.body.code, "MAINTENANCE");
  eq(open("admin", "maintenance").msgs[0].data.work_state.system_mode, "TEST");
});
test("demo: reconnect는 두 번째 사건 뒤 끊겼다가 3초 뒤 스냅샷", async () => {
  const d = open("customer", "reconnect");
  await d.src.placeOrder({ account_id: 1, items: [{ product_id: 1, qty: 1 }] }, "k");
  d.clock.advance(3000);      // 접수됨, 준비 중
  eq(d.states, ["open", "reconnecting"]);
  const before = d.msgs.length;
  d.clock.advance(2999); eq(d.states.length, 2); eq(d.msgs.length, before);
  d.clock.advance(1);
  eq(d.states, ["open", "reconnecting", "open"]);
  eq(d.msgs[d.msgs.length - 1].type, "snapshot");
  eq(d.msgs[d.msgs.length - 1].data.orders[1].status_text, "출고 완료");
  // 끊긴 동안의 사건은 나가지 않고 스냅샷에만 반영됨
  eq(d.msgs.filter(m => m.type === "order_changed").map(m => m.data.status_text), ["접수됨", "준비 중"]);
});
test("demo: reconnect 관리자도 끊겼다 이어짐", async () => {
  const d = open("admin", "reconnect");
  d.clock.advance(20000);
  ok(d.states.includes("reconnecting")); eq(d.states[d.states.length - 1], "open");
  eq(d.msgs.filter(m => m.type === "snapshot").length, 2);
});
test("demo: race는 order_changed가 202보다 먼저", async () => {
  const d = open("customer", "race");
  const order = [];
  d.src.onMessage(m => { if (m.type === "order_changed") order.push("evt"); });
  const p = d.src.placeOrder({ account_id: 1, items: [{ product_id: 1, qty: 1 }] }, "k").then(r => { order.push("202"); return r; });
  await tick(); d.clock.advance(0); await tick();
  eq(order, ["evt"]);
  d.clock.advance(499); await tick(); eq(order, ["evt"]);
  d.clock.advance(1); const r = await p;
  eq(order, ["evt", "202"]); eq(r.status, 202);
  eq(d.msgs.filter(m => m.type === "order_changed")[0].data.order_id, r.body.order_id);
});
test("demo: many 고객", async () => {
  const d = open("customer", "many");
  const o = d.msgs[0].data.orders;
  eq(o.length, 5);
  eq(new Set(o.map(x => x.status_text)).size, 5);
  ok(o.some(x => x.status_text === "취소됨") && o.some(x => x.status_text.includes("출고")));
});
test("demo: many 관리자", async () => {
  const d = open("admin", "many");
  const dd = d.msgs[0].data;
  eq(dd.orders.length, 4); eq(dd.trips.length, 5);
  const big = dd.orders.map(od => dd.trips.filter(t => t.order_id === od.order_id).length);
  ok(big.includes(2));
  const bigOrder = dd.trips.filter(t => t.order_id === dd.orders[big.indexOf(2)].order_id);
  eq(bigOrder.flatMap(t => t.items).reduce((s, i) => s + i.qty_ordered, 0), 8);
  ok(dd.trips.some(t => t.status === "FILLING_PAUSE") && dd.trips.some(t => t.status === "HELD"));
  eq(dd.robots.length, 6); eq(dd.robots.filter(r => r.fault === "ERROR").length, 1);
});
test("demo: 고객 메시지에 내부 상태 값 없음", async () => {
  const bad = ["RECEIVED", "ASSIGNED", "FILLING", "TRANSPORTING", "SHIPPED", "HELD", "PARTIAL", "CANCELLED", "배정", "운반", "보류", "일시", "결품", "장애"];
  for (const scene of ["many", "normal"]) {
    const d = open("customer", scene);
    const r = await d.src.placeOrder({ account_id: 1, items: [{ product_id: 1, qty: 1 }] }, "k");
    d.clock.advance(10000);
    const all = JSON.stringify(d.msgs);
    for (const w of bad) ok(!all.includes(w), `${scene}: ${w}`);
  }
});
test("demo: 모르는 장면은 normal", async () => {
  const a = open("customer", "xxx"), b = open("customer", "normal");
  eq(a.msgs[0].data, b.msgs[0].data);
});
test("demo: SCENES 이름과 화면", () => {
  eq(Object.keys(SCENES).sort(), ["busy", "comm_lost", "estop_device_boot", "estop_device_none", "estop_off_first", "estop_reject_first", "held", "maintenance", "many", "normal", "race", "reconnect", "recovery", "stock", "switching", "testing"]);
  eq(SCENES.stock.views, ["customer"]);
  eq(SCENES.many.views, ["customer", "admin"]);
});
test("demo: reloadSnapshot은 snapshot을 다시 냄, close 뒤엔 조용", async () => {
  const d = open("customer", "normal");
  await d.src.reloadSnapshot(); eq(d.msgs.filter(m => m.type === "snapshot").length, 2);
  d.src.close(); await d.src.placeOrder({ account_id: 1, items: [{ product_id: 1, qty: 1 }] }, "k");
  const n = d.msgs.length; d.clock.advance(10000); eq(d.msgs.length, n);
});
test("demo: trip_id는 문자열 <주문>-<순번>, robots.trip_id는 있는 운반 건 또는 빈 문자열", async () => {
  const re = /^O-\d{8}-\d{4}-\d+$/;
  for (const scene of ["normal", "many"]) {
    const d = open("admin", scene);
    d.clock.advance(20000);
    const trips = new Set(), robots = [];
    for (const m of d.msgs) {
      if (m.type === "snapshot") { m.data.trips.forEach(t => trips.add(t.trip_id)); robots.push(...m.data.robots); }
      if (m.type === "trip_changed") trips.add(m.data.trip_id);
      if (m.type === "robots") robots.push(...m.data.robots);
    }
    ok(trips.size > 0 && [...trips].every(t => re.test(t)), `${scene}: trip_id 모양`);
    ok(robots.every(r => typeof r.trip_id === "string"), `${scene}: robots.trip_id 문자열`);
    ok(robots.filter(r => r.trip_id !== "").every(r => trips.has(r.trip_id)), `${scene}: robots.trip_id가 운반 건과 맞음`);
  }
  const c = open("customer", "normal");
  const r = await c.src.placeOrder({ account_id: 1, items: [{ product_id: 1, qty: 1 }] }, "k");
  eq(r.body.trip_ids, [`${r.body.order_id}-1`]);
});

test("demo: 가짜 주문도 실제처럼 account_id 정수 · 비지 않은 items를 요구(400 BAD_REQUEST)", async () => {
  const d = open("customer", "normal");
  const items = [{ product_id: 1, qty: 1 }];
  for (const body of [{ items }, { account_id: "1", items }, { account_id: 1, items: [] }, { account_id: 1 }]) {
    const r = await d.src.placeOrder(body, "k");
    eq(r.status, 400); eq(r.body.code, "BAD_REQUEST"); eq(r.body.detail, null); ok(r.body.message.length > 0);
  }
  eq((await d.src.placeOrder({ account_id: 1, items }, "k")).status, 202);
});

test("demo: many 관리자 운반 건은 로봇 바구니 4를 넘지 않음", () => {
  const m = SCENES.many.init("admin").data;
  for (const t of m.trips) ok(t.items.reduce((a, i) => a + i.qty_ordered, 0) <= 4, t.trip_id);
});

test("demo: 장면 held는 HELD 둘 · 팔 ERROR, force_partial 흐름", async () => {
  const d = open("admin", "held");
  const dd = d.msgs[0].data;
  eq(dd.trips.map(t => t.status), ["HELD", "HELD"]);
  eq(dd.robots.find(r => r.robot_id === "arm_left").fsm_state, "ERROR");
  const [a, b] = dd.trips.map(t => t.trip_id);
  const ra = await d.src.postCommand("force_partial", { account_id: 1, trip_id: a, via: "button" }, "k-a");
  eq(ra.status, 202); eq(ra.body.request_id, "k-a");
  const rb = await d.src.postCommand("force_partial", { account_id: 1, trip_id: b, via: "button" }, "k-b");
  eq(rb.status, 409); eq(rb.body.code, "ORDER_STATE"); eq(rb.body.detail.allowed, ["force_ship", "requeue_trip"]);
  d.clock.advance(1000);
  eq(d.msgs.filter(m => m.type === "command_result").length, 0);
  d.clock.advance(1500 * 2);
  eq(d.msgs.filter(m => m.type === "trip_changed" && m.data.trip_id === a).map(m => m.data.status), ["TRANSPORTING", "PARTIAL"]);
  const g = await d.src.getCommand("k-a");
  eq(g.status, 200); eq(g.body.result, "ACCEPTED");
  const rf = await d.src.postCommand("fault_resolved", { account_id: 1, robot_id: "arm_left", via: "button" }, "k-f");
  eq(rf.status, 202);
  d.clock.advance(2000);
  eq(d.msgs.filter(m => m.type === "command_result").pop().data.result, "UNCONFIRMED");
});

test("demo: held의 ROBOT_FAULT 건은 떨어진 보류", async () => {
  const d = open("admin", "held");
  const b = d.msgs[0].data.trips.find(t => t.hold_reason === "ROBOT_FAULT");
  eq(b.held_from, "FILLING"); eq(b.revived, false);
  eq(holdButtons(b), ["force_ship", "requeue_trip"]);
});

test("demo: recovery 장면 버튼과 흐름", async () => {
  const d = open("admin", "recovery");
  const dd = d.msgs[0].data;
  const rv = dd.trips.filter(t => t.revived);
  eq(rv.length, 4);
  // C5: 되살린 보류도 원래 Pode를 남김(실제 Hello처럼)
  eq(rv.map(t => t.robot_id), ["pode1", "pode1", "pode2", "pode2"]);
  for (const t of rv) ok(Array.isArray(holdButtons(t)), t.trip_id);
  const arm = dd.trips.find(t => t.hold_reason === "ARM_FAULT");
  eq(holdButtons(arm), null);
  ok(dd.trips.some(t => t.status === "FILLING_PAUSE" && t.robot_id === null), "재배정 대기");
  eq(dd.robots.filter(r => r.kind === "POD").map(r => [r.robot_id, r.fault, r.fault_reason]),
    [["pode1", "NONE", "BASKET_CHECK"], ["pode2", "OUT_OF_SERVICE", ""], ["pode3", "NONE", ""]]);
  const send = (cmd, body, k) => d.src.postCommand(cmd, { account_id: 1, via: "button", ...body }, k);
  const tr = rv.find(t => t.held_from === "TRANSPORTING");
  eq((await send("force_ship", { trip_id: tr.trip_id }, "k1")).status, 202);
  d.clock.advance(1500);
  eq(d.msgs.filter(m => m.type === "trip_changed" && m.data.trip_id === tr.trip_id).pop().data.status, "SHIPPED");
  const f0 = rv.find(t => t.held_from === "FILLING" && t.items.every(i => i.qty_placed === 0));
  const r409 = await send("force_partial", { trip_id: f0.trip_id }, "k2");
  eq(r409.status, 409); eq(r409.body.code, "ORDER_STATE"); eq(r409.body.detail.allowed, ["requeue_trip"]);
  eq((await send("requeue_trip", { trip_id: f0.trip_id }, "k3")).status, 202);
  d.clock.advance(1500);
  const rq = d.msgs.filter(m => m.type === "trip_changed" && m.data.trip_id === f0.trip_id).pop().data;
  eq(rq.status, "RECEIVED"); eq(rq.robot_id, null); eq(rq.revived, false); eq(rq.held_from, null);
  eq((await send("reinstate", { robot_id: "pode1", basket: "EMPTY" }, "k4")).status, 202);
  d.clock.advance(1500);
  const rm = d.msgs.filter(m => m.type === "robots").pop().data.robots.find(r => r.robot_id === "pode1");
  eq(rm.fault, "NONE"); eq(rm.fault_reason, "");
  eq((await d.src.getCommand("k4")).body.result, "ACCEPTED");
});

test("demo: 역할 읽기 · 모드 전환 흉내", async () => {
  const d = open("admin", "normal");
  const r = await d.src.getSnapshot();
  eq(r.status, 200); eq(r.body.role, "ADMIN"); eq(r.body.work_state.system_mode, "NORMAL");
  eq((await d.src.postSystemMode({ account_id: 1, mode: "TEST" }, "k")).status, 404);
  eq((await d.src.cancelSystemMode({ account_id: 1 }, "k")).status, 404);
});

test("demo: switching 장면 — ② 기다림에서 3초 뒤 ⑥ 빠진 쪽 둘, 역할 DEV", async () => {
  const d = open("admin", "switching");
  eq(d.msgs[0].data.work_state.switch.phase, "WAITING");
  eq((await d.src.getSnapshot()).body.role, "DEV");
  d.clock.advance(3000);
  const w = d.msgs.filter(m => m.type === "work_state").pop();
  eq([w.data.system_mode, w.data.switch.phase, w.data.switch.missing], ["TEST", "CONFIRMING", ["central", "fleet"]]);
});

test("demo: 시험 API는 장면에 없으면 404 UNKNOWN_COMMAND(정상 운영 서버와 같음)", async () => {
  const d = open("admin", "normal");
  const r = await d.src.postTest("force", { account_id: 1, robot_id: "pode1", kind: "STATE", key: "ERROR", value: "" }, "k");
  eq([r.status, r.body.code], [404, "UNKNOWN_COMMAND"]);
});

test("demo: testing 장면 — 시험 모드 · DEV · 로봇 여섯, ERROR 넣고 해제하면 forced가 찼다 빔", async () => {
  const d = open("admin", "testing");
  const snap0 = d.msgs[0].data;
  eq(snap0.work_state.system_mode, "TEST");
  eq(snap0.robots.map(r => r.robot_id), ["pode1", "pode2", "pode3", "arm_left", "arm_right", "arm_ship"]);
  eq((await d.src.getSnapshot()).body.role, "DEV");
  const lastForced = (id) => d.msgs.filter(m => m.type === "robots").pop().data.robots.find(r => r.robot_id === id).forced;
  const a = await d.src.postTest("force", { account_id: 1, robot_id: "pode1", kind: "STATE", key: "ERROR", value: "" }, "k1");
  eq([a.status, a.body.result], [202, "SENT"]);
  d.clock.advance(1000);
  eq(lastForced("pode1"), ["ERROR"]);
  eq(d.msgs.filter(m => m.type === "command_result").pop().data.result, "ACCEPTED");
  await d.src.postTest("force", { account_id: 1, robot_id: "pode1", kind: "CLEAR", key: "", value: "" }, "k2");
  d.clock.advance(1000);
  eq(lastForced("pode1"), []);
  eq((await d.src.getCommand("k2")).body.result, "ACCEPTED");
  // 출고 팔은 아직 정상 모드: 로봇 거절
  await d.src.postTest("force", { account_id: 1, robot_id: "arm_ship", kind: "CONDITION", key: "swap_fail", value: "TAKE_FULL" }, "k3");
  d.clock.advance(1000);
  const rej = d.msgs.filter(m => m.type === "command_result").pop().data;
  eq([rej.result, rej.reason, rej.detail.split(" ")[0]], ["REJECTED", "ROBOT_REJECTED", "NOT_TEST_MODE"]);
  const c = await d.src.postTest("charge_end", { account_id: 1, robot_id: "pode2" }, "k4");
  eq([c.status, c.body.command], [202, "charge_end"]);
});

// ---- 비상정지 (ES-05): 누름 출처 · 해제 장면 ----
test("demo: postEstop은 기본 200", async () => {
  const d = open("admin", "normal");
  eq((await d.src.postEstop("http://h:8100/estop")).status, 200);
});
for (const [scene, order] of [["estop_off_first", ["work_state", "command_result"]], ["estop_reject_first", ["command_result", "work_state"]]]) {
  test(`demo: ${scene} 처음은 비상정지 중, 해제 뒤 메시지 순서`, async () => {
    const d = open("admin", scene);
    eq(d.msgs[0].data.work_state.estop.active, true);
    ok(d.msgs[0].data.trips.some(t => t.status === "HELD" && t.hold_reason === "ESTOP"));
    ok(typeof d.msgs[0].data.estop_url === "string" && d.msgs[0].data.estop_url !== "");
    const r = await d.src.postCommand("estop_release", { account_id: 1 }, "r-1");
    eq(r.status, 202);
    d.clock.advance(1000);
    eq(d.msgs.map(m => m.type).filter(t => order.includes(t)), order);
    const res = d.msgs.find(m => m.type === "command_result");
    eq(res.data.result, "REJECTED");
    eq(res.data.reason, "NOT_ESTOP");
    eq(d.msgs.find(m => m.type === "work_state").data.estop.active, false);
  });
}

test("demo: 기본 관리자 장면의 Pode가 지도에 그려짐", async () => {
  const d = open("admin", "normal");
  d.clock.advance(3000 + 1500 * 5 + 10);   // 이동 한 바퀴
  const seen = d.msgs.filter(m => m.type === "snapshot" || m.type === "robots").map(m => m.data.robots);
  ok(seen.length >= 6, "스냅샷과 이동 메시지 다섯");
  const at = (robots, id) => mapView(robots).markers.find(m => m.robotId === id);
  for (const robots of seen) {
    const v = mapView(robots);
    eq(v.missing, []); eq(v.markers.length, robots.filter(r => r.kind === "POD").length);
  }
  ok(new Set(seen.map(r => at(r, "pode1").deg)).size >= 3, "pode1은 단계마다 방향이 바뀜");
  eq(new Set(seen.map(r => JSON.stringify(at(r, "pode2")))).size, 1, "pode2는 서 있음");
});
test("demo: held의 arm_left는 팔이고 지도에 없음", () => {
  const robots = open("admin", "held").msgs[0].data.robots, v = mapView(robots);
  eq(robots.find(r => r.robot_id === "arm_left").kind, "ARM");
  ok(!v.markers.some(m => m.robotId === "arm_left") && !v.missing.includes("arm_left"));
});
test("demo: many는 로봇 여섯 줄, 지도에 둘, 안내 줄에 pode3", () => {
  const robots = open("admin", "many").msgs[0].data.robots, v = mapView(robots);
  eq(robots.length, 6); eq(robots.filter(r => r.kind === "ARM").length, 3);
  eq(v.markers.map(m => m.robotId).sort(), ["pode1", "pode2"]); eq(v.missing, ["pode3"]);
});
test("demo: recovery 장면 첫 메시지는 서비스 불가 pode2만 지도 밖", () => {
  const v = mapView(open("admin", "recovery").msgs[0].data.robots);
  eq(v.missing, ["pode2"]);
});
