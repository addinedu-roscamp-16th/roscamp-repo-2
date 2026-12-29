// ---- 실제 연결: REST + WebSocket (절대 경로는 이 파일에만 둔다) ----
import { makeSeqFilter, backoffMs } from "./source.js";

export function apiUrl(path) { return path; }

// 시간 한도가 있는 GET: 서버가 답하지 않아도 ms 뒤에 실패(throw)로 끝남. 재고 이력 읽기가 씀
// (답이 오지 않으면 [새로 고침] · [더 보기]가 잠긴 채 남는 것을 막음)
export const LEDGER_TIMEOUT_MS = 10000;
export function fetchLimited(url, ms) {
  return fetch(url, { signal: AbortSignal.timeout(ms) });
}

// ---- WS 주소: https면 wss, 고객은 account_id를 붙임 ----
export function wsUrl(loc, view, accountId) {
  const scheme = loc.protocol === "https:" ? "wss:" : "ws:";
  const tail = view === "admin" ? "/ws/admin" : `/ws/customer?account_id=${accountId}`;
  return `${scheme}//${loc.host}${tail}`;
}

// 고객은 자기 주문, 관리자는 역할 읽기(role, 7회차 C-15 3-4)에 account_id를 붙임
// 다시 읽기(reloadSnapshot) 주소: 관리자는 계정 없이(없는 계정이면 404로 다시 읽기가 건너뛰어짐), 고객은 계정을 붙임
export function reloadPath(view, accountId) {
  return snapshotPath(view, view === "admin" ? null : accountId);
}
export function snapshotPath(view, accountId) {
  return `/api/snapshot?view=${view}` + (accountId != null ? `&account_id=${accountId}` : "");
}

const NO_HEADERS = { get() { return null; } };

export function createLive({ view, accountId }) {
  const msgHandlers = [], stateHandlers = [];
  const filter = makeSeqFilter();
  let ws = null, attempt = 0, timer = null, closed = false;

  const admin = view === "admin";
  let connectionId = 0, revision = 0, mode = null;
  const emitState = (s) => stateHandlers.forEach(h => admin ? h(s, { connectionId }) : h(s));
  function emitMsg(m, channel = "ws") {
    if (admin && channel === "rest") {
      msgHandlers.forEach(h => h(m, { channel, connectionId }));
      return;
    }
    if (!filter.accept(m)) return;
    if (admin && m.type === "snapshot") {
      revision++;
      mode = m.data.work_state?.system_mode;
    } else if (admin && m.type === "work_state") {
      revision++;
      // 마감·전환·비상정지를 포함한 작업 상태가 먼저 갱신되면 이전 REST 답은 낡았다.
      mode = m.data.system_mode || mode;
    }
    msgHandlers.forEach(h => admin ? h(m, { channel, connectionId }) : h(m));
  }

  function connect() {
    if (closed) return;
    connectionId++;
    mode = null;
    const socket = ws = new WebSocket(wsUrl(location, view, accountId));
    const active = () => !closed && socket === ws;
    ws.onopen = () => { if (!active()) return; attempt = 0; emitState("open"); };
    ws.onmessage = (ev) => {
      if (!active()) return;
      let m;
      try { m = JSON.parse(ev.data); } catch { return; }
      emitMsg(m);
    };
    ws.onclose = (ev) => {
      if (!active()) return;
      ws = null;
      if (ev.code === 4404) { emitState("unknown-account"); return; }
      emitState("reconnecting");
      timer = setTimeout(connect, backoffMs(attempt++));
    };
    ws.onerror = () => {};
  }

  async function readJson(res) {
    try { return await res.json(); } catch { return null; }
  }

  emitState("connecting");
  connect();

  return {
    onMessage(h) { msgHandlers.push(h); },
    onState(h) { stateHandlers.push(h); },
    async placeOrder(body, key) {
      try {
        const res = await fetch(apiUrl("/api/orders"), {
          method: "POST",
          headers: { "Content-Type": "application/json", "Idempotency-Key": key },
          body: JSON.stringify(body),
        });
        return { status: res.status, body: await readJson(res), headers: res.headers };
      } catch {
        return { status: 0, body: null, headers: NO_HEADERS };
      }
    },
    async postCommand(command, body, key) {
      try {
        const res = await fetch(apiUrl(`/api/admin/commands/${encodeURIComponent(command)}`), {
          method: "POST",
          headers: { "Content-Type": "application/json", "Idempotency-Key": key },
          body: JSON.stringify(body),
        });
        return { status: res.status, body: await readJson(res) };
      } catch {
        return { status: 0, body: null };
      }
    },
    // 비상정지 누름(ES-05): 관리 명령과 달리 비상정지 장치로 직접 보냄(다른 출처라 브라우저가 OPTIONS를 먼저 보냄).
    // 예외 · 시간 초과는 status 0
    async postEstop(url) {
      try {
        const res = await fetch(url, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ source: "ADMIN" }),
          signal: AbortSignal.timeout(3000),
        });
        return { status: res.status };
      } catch {
        return { status: 0 };
      }
    },
    async postRunMode(body, key) {
      try {
        const res = await fetch(apiUrl("/api/admin/run_mode"), {
          method: "POST",
          headers: { "Content-Type": "application/json", "Idempotency-Key": key },
          body: JSON.stringify(body),
        });
        return { status: res.status, body: await readJson(res) };
      } catch {
        return { status: 0, body: null };
      }
    },
    // 운영 모드 전환 · 전환 취소(7회차 C-15, 명세 3.1): 키 필수
    async postSystemMode(body, key) {
      try {
        const res = await fetch(apiUrl("/api/admin/system_mode"), {
          method: "POST",
          headers: { "Content-Type": "application/json", "Idempotency-Key": key },
          body: JSON.stringify(body),
        });
        return { status: res.status, body: await readJson(res) };
      } catch {
        return { status: 0, body: null };
      }
    },
    async cancelSystemMode(body, key) {
      try {
        const res = await fetch(apiUrl("/api/admin/system_mode/cancel"), {
          method: "POST",
          headers: { "Content-Type": "application/json", "Idempotency-Key": key },
          body: JSON.stringify(body),
        });
        return { status: res.status, body: await readJson(res) };
      } catch {
        return { status: 0, body: null };
      }
    },
    // 시험 명령(7회차 C-15 TM-13, 명세 3.1): path는 "force" · "charge_end". 키 필수, 결과는 관리 명령처럼 command_result
    async postTest(path, body, key) {
      try {
        const res = await fetch(apiUrl(`/api/admin/test/${encodeURIComponent(path)}`), {
          method: "POST",
          headers: { "Content-Type": "application/json", "Idempotency-Key": key },
          body: JSON.stringify(body),
        });
        return { status: res.status, body: await readJson(res) };
      } catch {
        return { status: 0, body: null };
      }
    },
    // 스냅샷 한 번 읽기(메시지로 내지 않음). 관리자 화면의 역할 읽기가 씀: 답의 role
    async getSnapshot({ timeoutMs } = {}) {
      try {
        const url = apiUrl(snapshotPath(view, accountId));
        const res = await (timeoutMs == null ? fetch(url) : fetchLimited(url, timeoutMs));
        return { status: res.status, body: await readJson(res) };
      } catch {
        return { status: 0, body: null };
      }
    },
    // 재고 마감(C-13): 다섯 요청 모두 키 필수. path는 /api/admin/close 아래 경로, method는 POST · PUT
    async closeCall(method, path, body, key) {
      try {
        const res = await fetch(apiUrl(`/api/admin/close${path}`), {
          method,
          headers: { "Content-Type": "application/json", "Idempotency-Key": key },
          body: JSON.stringify(body),
        });
        return { status: res.status, body: await readJson(res) };
      } catch {
        return { status: 0, body: null };
      }
    },
    // 재고 반출(C-03 PR ②): 한 요청 = 한 상품, 줄마다 키 하나
    async postOutbound(body, key) {
      try {
        const res = await fetch(apiUrl("/api/admin/stock/outbound"), {
          method: "POST",
          headers: { "Content-Type": "application/json", "Idempotency-Key": key },
          body: JSON.stringify(body),
        });
        return { status: res.status, body: await readJson(res) };
      } catch {
        return { status: 0, body: null };
      }
    },
    // 재고 입고 · 정정할 수 있는 입고 기록 읽기 (TT-126, 명세 3.1)
    async postInbound(body, key) {
      try {
        const res = await fetch(apiUrl("/api/admin/stock/inbound"), {
          method: "POST",
          headers: { "Content-Type": "application/json", "Idempotency-Key": key },
          body: JSON.stringify(body),
        });
        return { status: res.status, body: await readJson(res) };
      } catch {
        return { status: 0, body: null };
      }
    },
    async getCorrectable(accountId, productId) {
      try {
        const q = `account_id=${encodeURIComponent(accountId)}&product_id=${encodeURIComponent(productId)}`;
        const res = await fetchLimited(apiUrl(`/api/admin/stock/inbound/correctable?${q}`), LEDGER_TIMEOUT_MS);
        return { status: res.status, body: await readJson(res) };
      } catch {
        return { status: 0, body: null };
      }
    },
    async getAvailable(productId) {
      try {
        const res = await fetch(apiUrl(`/api/admin/stock/available?product_id=${encodeURIComponent(productId)}`));
        return { status: res.status, body: await readJson(res) };
      } catch {
        return { status: 0, body: null };
      }
    },
    async getLedger(accountId, productId, before) {
      try {
        let q = `account_id=${encodeURIComponent(accountId)}&product_id=${encodeURIComponent(productId)}`;
        if (before != null) q += `&before=${before}`;
        const res = await fetchLimited(apiUrl(`/api/admin/stock/ledger?${q}`), LEDGER_TIMEOUT_MS);
        return { status: res.status, body: await readJson(res) };
      } catch {
        return { status: 0, body: null };
      }
    },
    async getCommand(requestId) {
      try {
        const res = await fetch(apiUrl(`/api/admin/commands/${encodeURIComponent(requestId)}`));
        return { status: res.status, body: await readJson(res) };
      } catch {
        return { status: 0, body: null };
      }
    },
    async reloadSnapshot() {
      const id = connectionId, start = revision, systemMode = mode;
      if (admin && (!ws || !mode || closed)) return;
      try {
        const res = await fetch(apiUrl(reloadPath(view, accountId)));
        const data = await readJson(res);
        if (admin && (closed || !ws || id !== connectionId || start !== revision ||
            systemMode !== mode || data?.work_state?.system_mode !== mode)) return;
        if (res.ok && data) emitMsg({ type: "snapshot", ts: new Date().toISOString(), data }, "rest");  // GET 본문은 봉투 없이 data 그대로
      } catch { /* 망 오류면 다음 WS 재연결의 스냅샷에 맡김 */ }
    },
    close() {
      closed = true;
      clearTimeout(timer);
      if (ws) ws.close();
    },
  };
}
