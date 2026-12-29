// ---- 가짜 데이터 출처: Source 모양(onMessage · onState · placeOrder · postCommand · postRunMode · postEstop · getCommand ·
//      postOutbound · postInbound · getCorrectable · getAvailable · getLedger · postSystemMode · cancelSystemMode · postTest · getSnapshot · reloadSnapshot · close) ----
import { SCENES } from "./demo_scenes.js";

const realClock = { setTimeout: (fn, ms) => setTimeout(fn, ms), now: () => Date.now() };

// ---- 가짜 출처 만들기: 화면마다 따로 돌고, 모든 시간은 clock으로 잰다 ----
export function createDemo({ view, scene }, clock = realClock) {
  let def = Object.hasOwn(SCENES, scene) ? SCENES[scene] : SCENES.normal;
  if (!def.views.includes(view)) def = SCENES.normal;       // 그 화면에 없는 장면이면 normal
  const msgHandlers = [], stateHandlers = [];
  const model = def.init(view);
  let seq = 0, connected = true, closed = false, orderEvents = 0, dropped = false;

  let connectionId = 1, mode = model.data.work_state?.system_mode;
  const emitState = (s) => { if (!closed) stateHandlers.forEach(h => view === "admin" ? h(s, { connectionId }) : h(s)); };
  const deliver = (m, channel = "ws") => { msgHandlers.forEach(h => view === "admin" ? h(m, { channel, connectionId }) : h(m)); };
  const after = (ms, fn) => clock.setTimeout(() => { if (!closed) fn(); }, ms);
  const snapshot = () => ({ type: "snapshot", ts: new Date(clock.now()).toISOString(), data: JSON.parse(JSON.stringify(model.data)) });

  // 끊긴 동안(connected=false)에는 모델만 바뀌고 메시지는 나가지 않는다
  function emit(type, data) {
    if (closed || !connected) return;
    deliver({ type, seq: ++seq, ts: new Date(clock.now()).toISOString(), data });
    if (view === "admin" && type === "work_state" && data.system_mode && mode !== data.system_mode) {
      mode = data.system_mode;
      deliver(snapshot());
    }
    if (type === "order_changed" && def.dropAfter && !dropped && ++orderEvents >= def.dropAfter) {
      dropped = true; connected = false;
      emitState("reconnecting");
      after(def.dropMs, () => { connectionId++; connected = true; emitState("open"); deliver(snapshot()); });
    }
  }

  const ctx = { view, model, emit, after, now: () => clock.now(), scratch: {} };

  // 처음 연결은 0ms 뒤: 핸들러를 만든 직후에 달아도 첫 상태와 스냅샷을 받는다
  after(0, () => {
    emitState("open");
    deliver(snapshot());
    if (def.notice && model.data.notice) emit("customer_notice", { ...model.data.notice });
    def.start(ctx);
  });

  return {
    onMessage(h) { msgHandlers.push(h); },
    onState(h) { stateHandlers.push(h); },
    async placeOrder(body, key) {
      // 실제 _OrderBody처럼 account_id 정수 · 비지 않은 items가 아니면 400
      const okBody = body && Number.isInteger(body.account_id) && Array.isArray(body.items) && body.items.length > 0;
      if (!okBody) return { status: 400, body: { code: "BAD_REQUEST", message: "요청 본문이 올바르지 않습니다.", detail: null }, headers: { get: () => null } };
      return def.placeOrder(ctx, body, key);
    },
    // 관리 명령: 장면에 맡김. 장면에 없으면 404 UNKNOWN_COMMAND
    async postCommand(command, body, key) {
      if (!def.postCommand) return { status: 404, body: { code: "UNKNOWN_COMMAND", message: "열지 않은 명령", detail: null } };
      return def.postCommand(ctx, command, body, key);
    },
    // 비상정지 누름: 장면에 맡김. 장면에 없으면 200
    async postEstop(url) {
      if (!def.postEstop) return { status: 200 };
      return def.postEstop(ctx, url);
    },
    // 작업 모드: 장면에 맡김. 장면에 없으면 404
    async postRunMode(body, key) {
      if (!def.postRunMode) return { status: 404, body: { code: "NOT_FOUND", message: "열지 않은 기능", detail: null } };
      return def.postRunMode(ctx, body, key);
    },
    // 재고 마감: 장면에 맡김. 장면에 없으면 404
    async closeCall(method, path, body, key) {
      if (!def.closeCall) return { status: 404, body: { code: "NOT_FOUND", message: "열지 않은 기능", detail: null } };
      return def.closeCall(ctx, method, path, body, key);
    },
    // 재고 반출 · 가용 읽기: 장면에 맡김. 장면에 없으면 404
    async postOutbound(body, key) {
      if (!def.postOutbound) return { status: 404, body: { code: "NOT_FOUND", message: "열지 않은 기능", detail: null } };
      return def.postOutbound(ctx, body, key);
    },
    async postInbound(body, key) {
      if (!def.postInbound) return { status: 404, body: { code: "NOT_FOUND", message: "열지 않은 기능", detail: null } };
      return def.postInbound(ctx, body, key);
    },
    async getCorrectable(accountId, productId) {
      if (!def.getCorrectable) return { status: 404, body: { code: "NOT_FOUND", message: "열지 않은 기능", detail: null } };
      return def.getCorrectable(ctx, accountId, productId);
    },
    async getAvailable(productId) {
      if (!def.getAvailable) return { status: 404, body: { code: "NOT_FOUND", message: "열지 않은 기능", detail: null } };
      return def.getAvailable(ctx, productId);
    },
    async getLedger(accountId, productId, before) {
      if (!def.getLedger) return { status: 404, body: { code: "NOT_FOUND", message: "열지 않은 기능", detail: null } };
      return def.getLedger(ctx, accountId, productId, before);
    },
    async getCommand(requestId) {
      if (!def.getCommand) return { status: 404, body: { code: "UNKNOWN_REQUEST", message: "모르는 요청", detail: null } };
      return def.getCommand(ctx, requestId);
    },
    // 운영 모드 전환 · 취소: 장면에 맡김. 장면에 없으면 404
    async postSystemMode(body, key) {
      if (!def.postSystemMode) return { status: 404, body: { code: "NOT_FOUND", message: "열지 않은 기능", detail: null } };
      return def.postSystemMode(ctx, body, key);
    },
    async cancelSystemMode(body, key) {
      if (!def.cancelSystemMode) return { status: 404, body: { code: "NOT_FOUND", message: "열지 않은 기능", detail: null } };
      return def.cancelSystemMode(ctx, body, key);
    },
    // 시험 명령: 장면에 맡김. 장면에 없으면 정상 운영 서버처럼 404 UNKNOWN_COMMAND
    async postTest(path, body, key) {
      if (!def.postTest) return { status: 404, body: { code: "UNKNOWN_COMMAND", message: "열지 않은 명령", detail: null } };
      return def.postTest(ctx, path, body, key);
    },
    // 역할 읽기: 스냅샷 본문 + role(장면의 role, 없으면 ADMIN)
    async getSnapshot() { return { status: 200, body: { ...snapshot().data, role: def.role || "ADMIN" } }; },
    async reloadSnapshot() { if (!closed && (connected || view !== "admin")) deliver(snapshot(), "rest"); },
    close() { closed = true; },
  };
}
