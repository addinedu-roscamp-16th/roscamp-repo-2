// ---- common/source.js · common/live.js 시험 ----
import { test, eq, ok } from "./harness.js";
import { readParams, makeSeqFilter, backoffMs } from "../common/source.js";
import { createLive, wsUrl, snapshotPath, reloadPath, fetchLimited, LEDGER_TIMEOUT_MS } from "../common/live.js";

test("source: 주소 인자", () => {
  eq(readParams("?account=3&demo=busy"), {demo: "busy", account: 3});
  eq(readParams("?account=abc"), {demo: null, account: null});
});
test("source: seq 거르기", () => {
  const f = makeSeqFilter();
  ok(f.accept({type: "order_changed", seq: 5})); ok(!f.accept({type: "order_changed", seq: 5}));
  ok(f.accept({type: "stock"})); ok(f.accept({type: "snapshot"})); ok(f.accept({type: "order_changed", seq: 1}));
});
test("source: 다시 연결 간격", () => eq([0, 1, 2, 7].map(backoffMs), [1000, 2000, 5000, 5000]));
test("live: WS 주소", () => {
  eq(wsUrl({protocol: "http:", host: "h:8000"}, "customer", 1), "ws://h:8000/ws/customer?account_id=1");
  eq(wsUrl({protocol: "https:", host: "h"}, "admin", null), "wss://h/ws/admin");
});
test("live: 스냅샷 주소는 관리자에도 계정 번호를 붙임(역할 읽기)", () => {
  eq(snapshotPath("admin", 3), "/api/snapshot?view=admin&account_id=3");
  eq(snapshotPath("admin", null), "/api/snapshot?view=admin");
  eq(snapshotPath("customer", 1), "/api/snapshot?view=customer&account_id=1");
});
test("live: 다시 읽기 주소 — 관리자는 계정 없이(없는 계정 404로 건너뛰지 않음), 고객은 계정 붙임", () => {
  eq(reloadPath("admin", 3), "/api/snapshot?view=admin");
  eq(reloadPath("customer", 1), "/api/snapshot?view=customer&account_id=1");
});
test("live: 재고 이력 읽기 시간 한도 10초, 답이 없으면 한도 뒤 실패로 끝남", async () => {
  eq(LEDGER_TIMEOUT_MS, 10000);
  const real = globalThis.fetch;
  // 답하지 않는 서버: signal이 끊을 때만 끝남
  globalThis.fetch = (url, opt) => new Promise((_, rej) => opt.signal.addEventListener("abort", () => rej(opt.signal.reason)));
  try {
    let failed = false;
    try { await fetchLimited("/x", 30); } catch { failed = true; }
    ok(failed);
  } finally { globalThis.fetch = real; }
});

test("관리자 다시 읽기보다 새 연결의 스냅숏과 순번이 우선", async () => {
  const { WebSocket, fetch, setTimeout } = window;
  let socket, reconnect, reply, source;
  try {
    window.WebSocket = class {
      constructor() { socket = this; }
      sendMessage(msg) { this.onmessage({ data: JSON.stringify(msg) }); }
      close() { this.onclose({ code: 1000 }); }
    };
    window.setTimeout = fn => { reconnect = fn; };
    window.fetch = () => new Promise(resolve => { reply = data => resolve({ ok: true, json: async () => data }); });
    source = createLive({ view: "admin", accountId: 1 });
    const seen = [];
    source.onMessage((msg, meta) => seen.push([msg.seq || msg.data.work_state?.system_mode || msg.type, meta]));
    const data = mode => ({ work_state: { system_mode: mode } });
    socket.onopen();
    socket.sendMessage({ type: "snapshot", data: data("NORMAL") });
    const old = source.reloadSnapshot();
    const first = socket;
    socket.close();
    reconnect();
    socket.onopen();
    socket.sendMessage({ type: "snapshot", data: data("TEST") });
    socket.sendMessage({ type: "stock", seq: 20 });
    first.sendMessage({ type: "stock", seq: 21 });
    reply(data("NORMAL"));
    await old;
    const current = source.reloadSnapshot();
    reply(data("TEST"));
    await current;
    socket.sendMessage({ type: "stock", seq: 19 });
    eq(seen.map(x => x[0]), ["NORMAL", "TEST", 20, "TEST"]);
    eq(seen.map(x => x[1].connectionId), [1, 2, 2, 2]);
    eq(seen.map(x => x[1].channel), ["ws", "ws", "ws", "rest"]);

    // 같은 연결에서도 새 WS 스냅숏 이전에 시작한 읽기와 다른 모드의 답은 무효다.
    const stale = source.reloadSnapshot();
    socket.sendMessage({ type: "snapshot", data: data("TEST") });
    reply(data("TEST"));
    await stale;
    const wrongMode = source.reloadSnapshot();
    reply(data("NORMAL"));
    await wrongMode;
    eq(seen.map(x => x[0]), ["NORMAL", "TEST", 20, "TEST", "TEST"]);
    // 마감이나 모드 전환 이전에 시작한 조회는 늦게 도착해도 판을 되돌리지 않는다.
    for (const change of [{ close: { close_id: 7, phase: "COUNTING" } }, { switch: { phase: "WAITING" } }]) {
      const older = source.reloadSnapshot();
      socket.sendMessage({ type: "work_state", data: { system_mode: "TEST", ...change } });
      reply(data("TEST"));
      await older;
    }
    const allowed = source.reloadSnapshot();
    socket.sendMessage({ type: "robots", seq: 25 });
    reply(data("TEST"));
    await allowed;
    eq(seen.slice(5).map(x => x[1].channel), ["ws", "ws", "ws", "rest"]);
  } finally {
    source?.close();
    Object.assign(window, { WebSocket, fetch, setTimeout });
  }
});

test("관리자 역할 조회에만 요청한 시간 제한을 적용", async () => {
  const { WebSocket, fetch } = window;
  let source;
  try {
    window.WebSocket = class { close() {} };
    const signals = [];
    window.fetch = async (_, opts) => { signals.push(opts?.signal); return new Response("{}"); };
    source = createLive({ view: "admin", accountId: 1 });
    await source.getSnapshot();
    await source.getSnapshot({ timeoutMs: 10000 });
    ok(!signals[0] && signals[1] instanceof AbortSignal);
  } finally {
    source?.close();
    Object.assign(window, { WebSocket, fetch });
  }
});
