// ---- 화면 공용 말 표 (상태 말 · 관리자 상태 · 로봇 상태 · 거절 안내) ----

// ---- 고객 진행 막대 ----
export const PROGRESS_STEPS = ["접수됨", "준비 중", "출고 중", "출고 완료"];

// RL 상품 준비 중인 주문 카드 아래 받는 곳 안내 (rl_pickup 값별)
export const RL_PICKUP_HINT = {
  WITH_GENERAL: "먼저 나온 상품은 출고대에서 받으세요. 남은 상품은 준비되면 RL 적재대에서 받습니다.",
  RL_ONLY: "상품은 준비되면 RL 적재대에서 받습니다.",
};
// 관리자 운반 건 줄 끝 표시: RL 상품 운반 건
export const RL_PLACE_LABEL = "RL 적재대";

// 상태 말 → 진행 칸(1~4). 표에 없으면 null
export function progressIndex(statusText) {
  if (statusText === "RL 상품 준비 중") return 3;  // 일반 상품은 출고됨, RL 상품만 남음: "출고 중" 자리
  const i = PROGRESS_STEPS.indexOf(statusText);
  return i < 0 ? null : i + 1;
}

// ---- 관리자 운반 건 상태 ----
export const ADMIN_STATUS = {
  RECEIVED: "접수됨",
  ASSIGNED: "배정됨",
  FILLING: "담는 중",
  FILLING_PAUSE: "담기 일시 중지",
  HELD: "주문 처리 보류",
  TRANSPORTING: "운반 중",
  SHIPPED: "출고됨",
  PARTIAL: "일부 출고됨",
  CANCELLED: "취소됨",
};

// 표에 없으면 원래 값
export function adminStatusText(status) {
  return Object.hasOwn(ADMIN_STATUS, status) ? ADMIN_STATUS[status] : status;
}

// 현황 화면 칸: action(조치 필요) / progress(진행 중) / received(접수됨) / done(완료)
export function adminColumn(status) {
  if (status === "FILLING_PAUSE" || status === "HELD") return "action";
  if (status === "RECEIVED") return "received";
  if (status === "SHIPPED" || status === "PARTIAL" || status === "CANCELLED") return "done";
  return "progress";
}

// ---- 작업 상태 ----
export const MODE_TEXT = { NORMAL: "정상 운영", TEST: "시험 모드" };

export function modeText(mode) {
  return Object.hasOwn(MODE_TEXT, mode) ? MODE_TEXT[mode] : mode;
}

// 브리지가 본 central 상태 (work_state.central, central 재시작 설계 6.4). LOST = 3초 넘게 못 받음
export const CENTRAL_TEXT = {
  CONNECTING: { text: "연결 중", tone: "warn" },
  SYNCING: { text: "주문판 갱신 중", tone: "warn" },
  RUNNING: { text: "실행 중", tone: "ok" },
  LOST: { text: "연결 안 됨", tone: "bad" },
};

export function centralText(central) {
  return "주문 처리: " + (Object.hasOwn(CENTRAL_TEXT, central) ? CENTRAL_TEXT[central].text : central);
}

// ---- 로봇 상태 (fsm_state 값은 Pode는 RobotState.msg, 팔은 ArmState.msg의 STATE_* 와 같다) ----
// 팔 값이 늘면 여기에도 넣는다. 표에 없는 값은 robotWord가 원래 값(영문 코드)을 그대로 보이므로 화면 규칙에 어긋난다.
export const FSM_TEXT = {
  IDLE: { text: "대기", tone: "ok" },
  MOVING: { text: "이동 중", tone: "busy" },
  WAITING: { text: "기다림", tone: "busy" },
  DOCKING: { text: "도킹 중", tone: "busy" },
  DOCKED: { text: "도킹됨", tone: "busy" },
  BLOCKED: { text: "막힘", tone: "bad" },
  LOCALIZING: { text: "위치 확인 중", tone: "busy" },
  RECOVERING: { text: "복구 중", tone: "bad" },
  ERROR: { text: "오류", tone: "bad" },
  ESTOP: { text: "비상정지", tone: "bad" },
  // ---- 팔(ArmState) 값. IDLE · ERROR · ESTOP은 위 Pode와 같은 말을 쓴다 ----
  PICK_WAITING: { text: "집기 기다림", tone: "busy" },        // Phody: 담기 중 집을 차례를 기다림
  PICKING: { text: "집는 중", tone: "busy" },
  PLACE_WAITING: { text: "담기 기다림", tone: "busy" },       // 바구니 공간이 비기를 기다림(두 팔이 같이 못 들어감)
  PLACING: { text: "담는 중", tone: "busy" },
  RETRYING: { text: "다시 시도 중", tone: "busy" },
  SWAPPING: { text: "바구니 교환 중", tone: "busy" },
  TAKE_WAITING: { text: "교환 대기", tone: "ok" },           // Phony: 찬 바구니를 꺼낼 차례를 기다림
  TAKING_FULL: { text: "찬 바구니 꺼내는 중", tone: "busy" },  // Phony: 찬 바구니를 출고대로
  PUTTING_EMPTY: { text: "빈 바구니 놓는 중", tone: "busy" },  // Phony: 빈 바구니를 Pode 위로
  // 스스로 멈춤(실행 오류 · 강제 중단 · 락 해제). 팔 재시작 뒤 기다림이 아니면 [복구]는 일시정지만 풀어 담기가 취소될 수 있어(12-24 시험, 12-02 L-01)
  // 사람이 팔과 팔 앱 로그를 먼저 봐야 함. [복구]는 팔 앱이 다시 켜져 담기가 기다릴 때만 열 예정(PR #114, TT-124 설계 v0.5 5-6, 사용자 12-25). 지도 상태등과 같은 말
  PAUSED: { text: "팔 확인 필요", tone: "warn" },
};

// fault가 있고 NONE이 아니면 오류(없으면 정상), 아니면 표, 표에 없으면 원래 값
export function robotWord(robot) {
  if (robot.fault && robot.fault !== "NONE") return { text: "오류", tone: "bad" };
  // 고장이 없을 때만: 재시작 뒤 바구니 확인을 기다리는 Pode (설계 4-3, contract robot_status BASKET_CHECK)
  if (robot.fault_reason === "BASKET_CHECK") return { text: "바구니 확인 대기", tone: "bad" };
  if (Object.hasOwn(FSM_TEXT, robot.fsm_state)) return { ...FSM_TEXT[robot.fsm_state] };
  return { text: robot.fsm_state, tone: "busy" };
}

// 알림 제목에 쓰는 로봇 이름. 종류를 모르면(목록에 없는 로봇) 번호 머리로 가림
export function robotName(id, kind) {
  const arm = kind ? kind === "ARM" : String(id).startsWith("arm");
  return `${arm ? "팔" : "Pode"} ${id}`;
}

// ---- 옮겨 가기 버튼 · 안내 (TT-124) ----
export const FOCUS_TEXT = { toRobot: "로봇으로", toOrder: "주문 관리로", toStock: "재고로",
  notFound: "대상을 찾을 수 없습니다(이미 처리되었거나 목록에서 빠졌습니다)" };

// ---- 상품 이름 ----
export function productName(p) {
  return p.name ? p.name : `상품 ${p.product_id}`;
}

// ---- 고객 거절 안내 (설계 3.3) ----
export function rejectMessage(status, body, names) {
  const code = body && body.code;
  const detail = body && body.detail;
  if (status === 422 && code === "OUT_OF_STOCK") {
    // detail 모양: {items: [{product_id, qty, stock_qty}]} (core/intake.py)
    const items = (detail && detail.items) || [];
    const parts = items.map(it => {
      const name = productName({ product_id: it.product_id, name: names[it.product_id] });
      return `${name} 재고가 ${it.stock_qty}개뿐입니다.`;
    });
    const head = parts.length ? parts.join(" ") : "재고가 부족합니다.";
    return { text: `${head} 수량을 줄여 다시 주문해 주세요.`, action: "lower" };
  }
  if (status === 422 && code === "OVER_MAX_ITEMS") {
    const n = detail && detail.max_order_items;
    return { text: n != null ? `한 주문은 최대 ${n}개까지입니다.` : "한 주문 최대 수량을 넘었습니다.", action: null };
  }
  if (status === 422 && code === "UNKNOWN_PRODUCT") {
    return { text: "상품 정보가 바뀌었습니다. 화면을 새로 불러옵니다.", action: "reload" };
  }
  if (status === 503 && code === "MAINTENANCE") {
    return { text: MAINTENANCE_TEXT, action: "maintenance" };
  }
  if (status === 503 && code === "SERVICE_PAUSED") {
    return { text: SERVICE_PAUSED_TEXT, action: "paused" };
  }
  if (status === 503 && code === "BUSY") {
    return { text: "주문이 몰려 처리하지 못했습니다. 다시 눌러 주세요.", action: null };
  }
  return { text: `주문을 보내지 못했습니다. (${code || status})`, action: null };
}

// ---- 점검 문구 한 곳 (설계 3.3): 점검 줄과 503 거절 안내가 같이 씀 ----
export const MAINTENANCE_TEXT = "점검 중입니다. 잠시 뒤 다시 주문해 주세요.";

// ---- 운영 준비 중 문구 한 곳 (명세 3.1): 정지 중 안내 줄과 503 거절 안내가 같이 씀 ----
export const SERVICE_PAUSED_TEXT = "운영 준비 중입니다.";

// ---- 관리자 작업 모드 버튼 (로드맵 #9): 지금 값 → 버튼 글 ----
export const RUN_MODE_BUTTON = { RUN: "서비스 정지", PAUSE: "작업 시작" };
export const PAUSE_CONFIRM_TEXT = "Pode에 배정된 운반 건까지 마치고 멈춥니다. 멈춘 동안 새 주문은 받지 않고, 고객 화면에 \"운영 준비 중입니다.\"가 보입니다.";

// ---- 고객 안내 줄 글: 점검 · 운영 준비 중이면 고정 문구, 그 밖 kind는 서버 message ----
export function noticeText(notice) {
  if (!notice) return "";
  if (notice.kind === "MAINTENANCE") return MAINTENANCE_TEXT;
  if (notice.kind === "SERVICE_PAUSED") return SERVICE_PAUSED_TEXT;
  return notice.message || "";
}

// ---- 관리 명령 (관리 명령 설계 4.5) ----
export const COMMAND_TEXT = {
  sending: "보내는 중…", waiting: "보내는 중…", accepted: "로봇 관제가 받음 · 결과 기다림",
  done: "처리됨", unknown: "결과 모름 (확인 필요)",
  slow: "응답이 늦습니다. 다시 누르지 말고 기다려 주세요",   // 보낸 뒤 5초가 지나도 결과 없음(C-2, sending · waiting에만)
};
export const REJECT_REASON_TEXT = {
  ORDER_STATE: "상태가 맞지 않음", NOT_FOUND: "운반 건 없음", NOT_IMPLEMENTED: "처리 없음",
  UNKNOWN_TARGET: "대상이 아님", NOT_READY: "준비 안 됨", INVALID_REQUEST: "요청이 맞지 않음",
  NOT_STOPPED: "아직 움직이는 중 · 멈춘 뒤 다시 누르세요", LOCK_RELEASED: "락이 풀려 있음 · 락을 건 뒤 다시 누르세요",
  ALREADY_ASSIGNED: "이미 배정됨", HOLDING_ITEM: "팔이 상품을 쥐고 있음", NOT_TEST_MODE: "시험 모드가 아님",
  MODE_MISMATCH: "모드가 맞지 않음", BATTERY_LOW: "배터리 부족", ESTOP: "비상정지 중 · 해제 뒤 다시 누르세요",
};

// 빈 사유 = fleet 서비스가 안 보여 보내지 않음. 표에 없으면 원래 값
export function commandRejectText(reason) {
  if (!reason) return "로봇 관제와 연결 안 됨";
  if (reason === "ESTOP") return REJECT_REASON_TEXT.ESTOP;   // 코드 괄호 없음(화면 글 규칙)
  return Object.hasOwn(REJECT_REASON_TEXT, reason) ? `${REJECT_REASON_TEXT[reason]}(${reason})` : reason;
}

// 관리 명령 HTTP 오류 코드 → 말. 표에 없는 코드(상태 번호 포함)만 그대로
export const ADMIN_ERROR_TEXT = {
  BAD_REQUEST: "요청이 맞지 않음", NOT_ADMIN: "관리자 계정이 아님", UNKNOWN_ACCOUNT: "계정을 찾지 못함",
  UNKNOWN_ROBOT: "로봇 이름이 아님", UNKNOWN_TRIP: "모르는 운반 건", UNKNOWN_PRODUCT: "모르는 상품",
  IDEMPOTENCY_CONFLICT: "같은 키로 다른 내용이 이미 쓰임", MODE_SWITCHING: "운영 모드를 바꾸는 중", CLOSING: "마감 중",
};
export function adminErrorText(code) {
  return Object.hasOwn(ADMIN_ERROR_TEXT, code) ? `${ADMIN_ERROR_TEXT[code]}(${code})` : code;
}

// 거절 뒤 다음에 할 일 (C-1 설계 4-3). 키 = "명령:거절 까닭". 원인이 하나로 정해지는 짝만 넣는다:
// 그 명령이 그 까닭을 내는 곳이 코드에 한 곳이고, 사람이 할 일이 하나이며, 화면까지 그 코드 그대로 오는 짝.
// ORDER_STATE · NOT_READY · INVALID_REQUEST · 빈 까닭은 원인이 여럿이라 넣지 않고, 글에 이미 할 일이 있는
// NOT_STOPPED · LOCK_RELEASED · ESTOP도 넣지 않는다. 항목마다 근거(파일:줄)는 test/next_step_cases.json에 둔다.
// 2026-12-17 코드로 확인한 짝 가운데 이 기준을 채우는 것이 없어 비어 있다
export const NEXT_STEP_TEXT = {};
export function nextStepText(command, reason) {
  const k = `${command}:${reason}`;
  return Object.hasOwn(NEXT_STEP_TEXT, k) ? NEXT_STEP_TEXT[k] : null;
}

// 거절 안내 (B-07 설계 4-1 · 4-2): fleet 영어 거절 문장 → 한국어 까닭과 다음 할 일. 한 줄 = {commands, reason, match, text}.
// 명령이 commands에 있고 코드가 같은 줄 가운데 문장에 match가 들어 있는 첫 줄을 쓴다(좁은 조각이 먼저).
// 안내에는 그 상황 화면에 있는 버튼 이름만 쓴다. 줄마다 출처(파일:줄)와 사례는 test/reject_guide_cases.json,
// 조각이 fleet 소스에 그대로 있는지는 tests/service_bridge/unit/test_reject_guide_source.py가 본다
const REINSTATE_KEYS = ["reinstate", "reinstate_empty", "reinstate_none"];
const TRIP_KEYS = ["force_partial", "abort_trip", "resume_fill", "force_ship", "requeue_trip"];
const WAIT_AGAIN = "잠시 뒤 다시 누르세요.";
export const REJECT_GUIDE = [
  { commands: REINSTATE_KEYS, reason: "ORDER_STATE", match: "still has a revived or estop hold, finish it first",
    text: "이 Pode에 끝나지 않은 보류 건이 있습니다. 주문 관리에서 그 건을 먼저 정리한 뒤 다시 투입하세요." },
  { commands: REINSTATE_KEYS, reason: "ORDER_STATE", match: "bound, clear it first",
    text: "격리된 이 Pode의 운반 건이 아직 팔 결과를 기다리고 있습니다. 잠시 뒤 다시 누르거나, 결과가 오지 않으면 [운행 복귀 확인]을 먼저 하세요." },
  { commands: REINSTATE_KEYS, reason: "NOT_READY", match: "is not on the map yet",
    text: "로봇 위치가 아직 보고되지 않았습니다. 로봇이 켜져 위치를 보고하는지(도킹 · 위치 프로그램이 떠 있는지) 확인한 뒤 다시 누르세요." },
  { commands: REINSTATE_KEYS, reason: "NOT_READY", match: "wait until it reports again",
    text: "로봇 연결이 끊겼거나 막 돌아왔습니다. 로봇이 다시 보고할 때까지 기다린 뒤 누르세요." },
  { commands: REINSTATE_KEYS, reason: "NOT_READY", match: ", clear it first",
    text: "로봇 장애가 남아 있습니다. 현장에서 로봇 상태를 확인하고 [운행 복귀 확인]을 먼저 하세요." },
  { commands: REINSTATE_KEYS, reason: "NOT_READY", match: "not OUT_OF_SERVICE",
    text: "이 Pode는 운행에서 빠진 상태가 아니라 다시 투입할 필요가 없습니다." },
  { commands: REINSTATE_KEYS, reason: "NOT_READY", match: "confirm_clear them first",
    text: "아직 차지한 구역이 있습니다. [운행 복귀 확인]을 먼저 하세요." },
  { commands: ["confirm_clear"], reason: "NOT_STOPPED", match: "may still be driving to the end of its base",
    text: (d) => {
      const m = /for (\d+) s/.exec(d);
      return m && Number(m[1]) > 0 ? `아직 움직이고 있을 수 있습니다. ${m[1]}초 뒤 다시 누르세요.`
               : "아직 움직이고 있을 수 있습니다. 잠시 뒤 다시 누르세요.";
    } },
  { commands: ["confirm_clear"], reason: "NOT_READY", match: "no zones listed while it holds",
    text: "확인할 구역 목록이 비어 있습니다. 화면을 새로 고쳐 쥔 구역을 다시 확인한 뒤 누르세요." },
  { commands: ["manual_ship"], reason: "ORDER_STATE", match: "dock or queue",
    text: "Pode가 출고 자리(도킹 · 대기 줄)에 있지 않습니다. 출고 자리로 옮긴 뒤 누르세요." },
  { commands: ["manual_ship"], reason: "NOT_READY", match: "is already in a manual ship",
    text: "이미 수동 출고 확인을 기다리는 중입니다." },
  { commands: ["manual_ship"], reason: "NOT_READY", match: "can still move: not ERROR",
    text: "수동 출고는 출고 팔이 고장 났거나 락이 풀렸을 때, 또는 이 Pode의 교환이 실패했을 때만 쓸 수 있습니다." },
  { commands: ["manual_ship"], reason: "ORDER_STATE", match: "emergency stop hold, clear it with the hold buttons",
    text: "비상정지 보류가 있습니다. 주문 관리의 정리 버튼으로 끝내고 다시 투입한 뒤 누르세요." },
  { commands: ["manual_ship"], reason: "ORDER_STATE", match: "is isolated",
    text: "Pode가 격리되어 있습니다. [운행 복귀 확인] 뒤 [다시 투입]을 하고 누르세요." },
  { commands: ["manual_ship"], reason: "NOT_READY", match: "manual ship pending",
    text: "수동 출고 확인을 기다리는 중입니다." },
  { commands: ["manual_ship"], reason: "ORDER_STATE", match: "is not on the outbound side",
    text: "이 주문은 아직 출고 단계가 아닙니다." },
  { commands: ["manual_ship", ...TRIP_KEYS], reason: "NOT_READY", match: "recovering after a fleet restart",
    text: "로봇 관제가 다시 켜진 뒤 복구하는 중입니다. " + WAIT_AGAIN },
  { commands: ["force_partial", "abort_trip"], reason: "ORDER_STATE", match: "isolated, waiting for the arm result",
    text: "로봇이 격리되어 팔 결과를 기다리는 중입니다. " + WAIT_AGAIN + " 결과가 오지 않으면 그 Pode의 [운행 복귀 확인]을 먼저 하세요." },
  { commands: ["force_partial", "abort_trip"], reason: "ORDER_STATE", match: "emergency stop, waiting for the arm answer",
    text: "비상정지 뒤 팔 답을 기다리는 중입니다. " + WAIT_AGAIN },
  { commands: ["abort_trip"], reason: "ORDER_STATE", match: "timed out, waiting for the arm answer",
    text: "팔 답을 기다리는 중입니다. 잠시 뒤 보류로 바뀌면 [접수됨으로 되돌림]으로 처리하세요." },
];
// 표에 맞는 안내 글. 없으면 null
export function rejectGuideText(command, reason, detail) {
  if (typeof detail !== "string" || !detail) return null;
  const row = REJECT_GUIDE.find(r => r.commands.includes(command) && r.reason === reason && detail.includes(r.match));
  if (!row) return null;
  return typeof row.text === "function" ? row.text(detail) : row.text;
}
// 코드 글에 이미 할 일이 있어 표에 맞지 않는 영어 문장을 붙이지 않는 코드 (설계 4-1 v0.2)
const CODE_ONLY_REASONS = ["NOT_STOPPED", "LOCK_RELEASED"];

// 결과 글 한 줄: entry = {command, phase, reason, detail, slow}. 보내는 중 · 기다리는 중에 slow면 늦음 글. 거절이면
// 거절 안내 표에 맞을 때 그 안내만, 아니면 fleet이 보낸 까닭 글(detail)이 있을 때 뒤에 붙이고(NOT_STOPPED · LOCK_RELEASED는 코드 글만),
// 명령 · 까닭 짝이 다음 할 일 표에 있으면 맨 끝에 붙임
export function commandText(entry) {
  if (entry.phase === "rejected") {
    const guide = rejectGuideText(entry.command, entry.reason, entry.detail);
    if (guide) return "거절: " + guide;
    if (CODE_ONLY_REASONS.includes(entry.reason)) return "거절: " + commandRejectText(entry.reason);
    const next = nextStepText(entry.command, entry.reason);
    return "거절: " + commandRejectText(entry.reason) + (entry.detail && entry.reason !== "ESTOP" ? ` · ${entry.detail}` : "")
      + (next ? ` · ${next}` : "");
  }
  if (entry.phase === "error") return `보내지 못함: ${adminErrorText(entry.reason)}`;
  if ((entry.phase === "sending" || entry.phase === "waiting") && entry.slow === true) return COMMAND_TEXT.slow;
  return Object.hasOwn(COMMAND_TEXT, entry.phase) ? COMMAND_TEXT[entry.phase] : entry.phase;
}

export const COMMAND_LABEL = { force_partial: "일부 출고 강제 처리", fault_resolved: "장애 처리 완료", resume_fill: "담기 재개", manual_ship: "수동 출고 완료",
  force_ship: "강제 출고 처리", requeue_trip: "접수됨으로 되돌림",
  reinstate_empty: "다시 투입 · 빈 바구니", reinstate_none: "다시 투입 · 바구니 없음", confirm_clear: "운행 복귀 확인",
  rl_basket_ready: "RL 바구니 준비", resume_arm: "복구" };
// [운행 복귀 확인] (C-15 보완): 격리 알림 글의 쥔 구역을 읽지 못하면 버튼을 끄고 이 글을 보임
export const CONFIRM_CLEAR_UNKNOWN = "쥔 구역을 알 수 없음 · 실행 안내 4절 명령줄로";
// 구역 코드 → 화면 이름 (모르는 코드는 코드 그대로)
export const ZONE_TEXT = { HALL: "복도", WORK_DOCK: "작업대 도크", OUT_DOCK: "출고 도크", EXPRESS: "급행 통로", J_E: "급행 동쪽 입구" };
export function zoneText(zones) {
  return zones.map(z => Object.hasOwn(ZONE_TEXT, z) ? `${ZONE_TEXT[z]}(${z})` : z).join(" · ");
}
// 통신이 끊긴 Pode의 확인 창 덧줄 (설계 5-5)
export const CONFIRM_CLEAR_COMM_LOST = "통신이 끊긴 Pode입니다. Pode가 이 구역 밖에 있는지 현장에서 눈으로 확인한 뒤 누르세요. Pode는 운행에서 빠지고, 고친 뒤 [다시 투입]으로 되돌립니다.";
// 격리 알림 글 끝의 "holds [ ... ]"에서 구역 코드 목록을 읽음. 끝이 이 모양이 아니거나 코드가 아니면 null
export function parseHolds(message) {
  return parseZoneList(message, /holds \[([^\]]*)\]$/);
}
// 통신 끊김 알림 글 끝의 "keeps [ ... ]"(뒤에 ", drives on to <자리> (about N s)"가 붙을 수 있음)에서 읽음
export function parseKeeps(message) {
  return parseZoneList(message, /keeps \[([^\]]*)\](?:, drives on to \S+ \(about \d+ s\))?$/);
}
function parseZoneList(message, pattern) {
  if (typeof message !== "string") return null;
  const m = pattern.exec(message);
  if (!m) return null;
  if (m[1].trim() === "") return [];
  const zones = m[1].split(",").map(x => x.trim().replace(/^(['"])(.*)\1$/, "$2"));
  // 서버(app.py)와 같은 규칙: 코드 하나는 대문자로 시작해 32자까지, 목록은 8개까지. 넘으면 읽지 않음
  return zones.length <= 8 && zones.every(z => /^[A-Z][A-Z0-9_]{0,31}$/.test(z)) ? zones : null;
}
// [보충 불가]는 resume_fill에 mark_missing을 실어 보내는 버튼 (C-03 설계 4-5)
export const MARK_MISSING_LABEL = "보충 불가";
// [다시 투입] 창에 덧붙는 줄: 그 Pode에 끝나지 않은 보류 건이 있을 때만(admin/state.js reinstateBlockedByHold)
export const REINSTATE_HOLD_LINE = "이 Pode에 끝나지 않은 보류 건이 있습니다. 그 건을 먼저 끝내야 다시 투입할 수 있습니다.";
// [다시 투입] 버튼을 끈 까닭 한 줄(C-1). 같은 판단(reinstateBlockedByHold)으로 창의 보내기도 막을 때 창에 보임
export const REINSTATE_HOLD_NOTE = "끝나지 않은 보류 건이 있어 다시 투입할 수 없음 · 보류 건을 먼저 처리하세요";

// RL 운반 건 확인 창 셋(rl_*)의 둘째 줄 (RL 계획 2)
export const RL_RECOVER_LINE = "팔이 HOME 밖에 있으면 먼저 팔이 멈췄는지와 주변을 확인하고, 팔을 HOME으로 옮겨 확인합니다.";
const RL_HOME_BOX_CHECK = "팔이 HOME에 있고 상자가 작업대 시작 위치에 있음을 확인했습니다";

export const CONFIRM_TEXT = {
  force_partial: {
    lines: ["담은 것만 실은 채 출고합니다. 담은 것이 없으면 주문은 재배정 대기로 남고 Pode는 풀립니다(교환 중이던 건은 개수와 상관없이 일부 출고).", "되돌릴 수 없습니다.",
            "처리 뒤 양팔 앱을 다시 켜기 전에는 [복구]를 누르지 마세요. (L-01)"],
    check: "팔이 멈췄고 작업 구역이 비었으며, 바구니가 비었고 팔이 쥔 상품이 없음을 확인했습니다",
  },
  manual_ship: {   // C-05 설계 6장. 확인 상자는 없음(Pode 고르기가 확인 몫)
    lines: ["바구니를 만지기 전에 출고 팔을 [락 해제]하거나 비상정지로 멈추고, 팔과 Pode가 멈췄는지 확인하세요.",
            "찬 바구니를 출고대로 옮기고 빈 바구니를 올린 뒤 누르세요."],
    check: null,
  },
  // ---- 로봇에서 떨어진 보류 · [다시 투입] (C-01 설계 5-1: 기록만 남기고 Pode · 팔을 움직이지 않음) ----
  force_ship: {
    lines: ["출고 기록만 남깁니다. Pode와 팔은 움직이지 않습니다.", "바구니를 직접 출고대로 옮긴 뒤 누르세요. 담은 수가 주문 수와 같으면 출고, 적으면 일부 출고로 끝납니다.", "담은 상품이 없으면 처리되지 않습니다(팔이 쥐고 있던 상품은 담은 것으로 셉니다). 그때는 [접수됨으로 되돌림]을 누르세요.", "되돌릴 수 없습니다."],
    check: "바구니를 출고대로 옮겼음을 확인했습니다",
  },
  requeue_trip: {
    lines: ["담은 상품이 없는 운반 건을 접수됨으로 되돌려 다시 배정합니다.", "원래 Pode는 바구니 확인 대기로 남습니다. 바구니를 확인한 뒤 [다시 투입]을 누르세요."],
    check: "바구니와 팔에 이 주문 상품이 없음을 확인했습니다",
  },
  detached_partial: {   // 떨어진 보류의 force_partial (명령 이름은 같고 창 글만 다름)
    lines: ["담은 것만 일부 출고로 끝냅니다. 출고 기록만 남기고 Pode와 팔은 움직이지 않습니다.", "바구니를 직접 출고대로 옮긴 뒤 누르세요.", "되돌릴 수 없습니다."],
    check: "바구니를 출고대로 옮겼음을 확인했습니다",
  },
  reinstate_empty: {
    lines: ["Pode를 다시 배정에 씁니다.", "Pode에 빈 바구니가 올라가 있어야 합니다."],
    check: "Pode가 멈춰 있고 바구니가 비었음을 확인했습니다",
  },
  reinstate_none: {
    lines: ["Pode를 다시 배정에 씁니다.", "Pode에 바구니가 없어야 합니다."],
    check: "Pode가 멈춰 있고 바구니가 없음을 확인했습니다",
  },
  fault_resolved: {
    lines: ["팔 장애를 처리했다고 로봇 관제에 알립니다.", "되돌릴 수 없습니다."],
    check: "팔 주변이 비었고 장애 원인을 치웠음을 확인했습니다",
  },
  // 작업대 팔 카드의 [복구](TT-124 설계 5-6 K-2): 팔 앱이 다시 켜져 담기가 기다릴 때만 보임. 남은 상품만 새로 보냄
  resume_arm: {
    lines: ["팔 앱이 다시 켜져 멈춘 담기를 이어 갑니다. 남은 상품만 다시 담습니다.", "양팔이 HOME에 있고 집게가 비었는지 확인합니다."],
    check: "양팔이 HOME이고 집게가 비었음을 확인했습니다",
  },
  // ---- RL 바구니 · RL 운반 건 (RL 계획 2) ----
  rl_basket_ready: {   // 출고 팔 카드의 [RL 바구니 준비]
    lines: ["팔이 멈춰 있고 주변을 비웠는지 봅니다", "상자를 쥐고 있으면 빼서 작업대 시작 위치에 둡니다",
            "팔이 HOME인지 확인한 뒤 바구니를 비우고 누릅니다"],
    check: "위 순서를 마쳤습니다",
  },
  // RL 운반 건의 requeue_trip · resume_fill · mark_missing(보충 불가): 명령 이름은 같고 창 글만 다름(detached_partial처럼)
  rl_requeue_trip: {
    lines: ["이 운반 건을 접수됨으로 되돌립니다. RL 바구니가 준비되면 다시 싣습니다.", RL_RECOVER_LINE,
            "상자를 쥐고 있으면 빼서 작업대 시작 위치에 둡니다."],
    check: RL_HOME_BOX_CHECK,
  },
  rl_resume_fill: {
    lines: ["같은 운반 건을 다시 싣습니다.", RL_RECOVER_LINE, "상자가 작업대 시작 위치에 있는지 확인합니다."],
    check: RL_HOME_BOX_CHECK,
  },
  rl_mark_missing: {
    lines: ["이 상품을 싣지 않고 운반 건을 취소합니다.", RL_RECOVER_LINE, "작업대 위 상자를 치웁니다."],
    check: "팔이 HOME에 있고 작업대를 정리했음을 확인했습니다",
  },
};

// ---- [수동 출고 완료] 창 · 진행 글 (C-05 설계 6장) ----
export const manualShipText = {
  none: "실은 건 없음 — Pode만 풂",
  shipped: "출고(SHIPPED) 예정",
  partial: "일부 출고(PARTIAL) 예정",
  accepted: "접수됨, 출고 반영 뒤 Pode가 풀립니다",
  working: (pode, tripId) => `${pode} 수동 출고 처리 중${tripId ? ` (${tripId})` : ""}`,
  applied: (pode) => `${pode} 출고 반영됨, Pode 풀림은 현장 확인`,
};

// ---- [담기 재개] · [보충 불가] 창 글 (C-03 설계 4-5) ----
export const RESUME_FILL_TEXT = {
  base: "남은 상품을 다시 담습니다.",
  reassign: "접수됨으로 돌아가 다시 배정됩니다.",   // 재배정 대기(Pode 풀림)일 때
  armFault: "팔을 복구한 뒤 누르세요.",              // 사유가 팔 장애일 때
};
export const MARK_MISSING_TEXT = {
  lines: ["상품마다 이번 주문에서 더 담지 않을 수를 넣습니다(0 ~ 남은 수).", "재고는 바뀌지 않습니다."],
  again: "다시 배정해 담음",                        // 재배정 대기: 남은 상품을 다시 배정해 담음
  rest: "마저 담음",                                // 작업대 대기: 남은 상품을 마저 담음
  cancel: "담을 것이 없어 주문이 취소됩니다(결품).",
  partial: "담은 만큼 출고합니다(일부 출고).",
};

// ---- 재고 반출 창 (C-03 설계 4-5, PR ②) ----
// 값은 브리지 OUTBOUND_REASONS와 같음. 입력 오류(INPUT_ERROR)는 입고 기록 정정만이라 재고 줄에서 연 창에만 보임(TT-126)
export const OUTBOUND_REASONS = [
  { value: "LOST", label: "분실" }, { value: "DAMAGED", label: "파손" },
  { value: "EXPIRED", label: "유통기한" }, { value: "INPUT_ERROR", label: "입력 오류" }, { value: "OTHER", label: "기타" },
];
export const OUTBOUND_TEXT = {
  title: "재고 반출 등록",
  stockButton: "반출",                                      // 재고 줄 버튼
  headTrip: (tripId) => `운반 건 ${tripId} 보충 불가 뒤`,
  headStock: "재고 줄에서 연 반출",
  missing: "실제로 없는 상품이면 재고를 빼 주세요.",
  skip: "창고에서 구할 수 있었던 경우라면 [건너뛰기]를 누르세요.",   // [보충 불가]에서 열었을 때만
  held: "진행 중 주문이 잡은 수는 출고 때 빠지므로 빼지 마세요.",
  cols: ["상품", "재고", "진행 중", "뺄 수 (최대 = 가용)", "사유", "결과"],
  pick: "상품 고르기",
  note: "메모",
  noteNeeded: "사유가 기타면 메모를 적어 주세요.",
  rangeHint: "뺄 수는 1 ~ 가용 안의 정수로 넣으세요.",
  waiting: "결품 수 반영을 기다리는 중",                   // 명령 결과가 운반 건 보고보다 먼저 옴(R4)
  slow: "30초 안에 반영되지 않았습니다. [다시 읽기]를 누르세요.",
  reading: "가용 재고를 다시 읽는 중",
  readFail: "가용 재고를 읽지 못했습니다. [다시 읽기]를 누르세요.",
  reread: "다시 읽기",
  send: "반출 등록",
  skipButton: "건너뛰기",
  close: "닫기",
  sending: "보내는 중",
  skipped: "빼지 않음",                                    // 뺄 수를 비운 줄(보내기 전부터 결과 칸)
  done: (stock, avail) => `등록됨 · 재고 ${stock} (가용 ${avail})`,
  // 입력 오류: 잘못 넣은 입고 되돌리기 (TT-126)
  recordPick: "바로잡을 입고 기록",
  recordChoose: "기록 고르기",
  recordsReading: "입고 기록을 읽는 중",
  recordsNone: "바로잡을 입고 기록이 없습니다",
  recordsFail: "입고 기록을 읽지 못했습니다. [다시 읽기]를 누르세요.",
  fixHeld: "주문에 잡힌 수량이 있어 지금은 되돌릴 수 없습니다. 주문이 끝난 뒤 다시 하거나 마감 실사로 맞춰 주세요",
};
export const NOT_CORRECTABLE_TEXT = {
  ALREADY_CORRECTED: "이미 바로잡은 기록입니다",
  BEFORE_CLOSE: "마감 전에 넣은 기록은 바로잡을 수 없습니다",
  other: "이 기록은 바로잡을 수 없습니다. 기록을 다시 골라 주세요",
};

// ---- 재고 표 · 입고 창 (TT-126) ----
export const STOCK_TABLE_TEXT = { cols: ["상품", "재고", "가용", ""], inbound: "입고", empty: "상품이 없습니다." };
export const INBOUND_REASONS = [
  { value: "REGULAR", label: "정기 입고" }, { value: "ADDITIONAL", label: "추가 입고" }, { value: "OTHER", label: "기타" },
];
export const INBOUND_TEXT = {
  title: "재고 입고 등록",
  qty: "수량",
  reason: "사유",
  note: "메모",
  send: "입고 등록",
  close: "닫기",
  sending: "보내는 중",
  qtyNeeded: "수량은 1 이상의 정수로 넣으세요.",
  reasonNeeded: "사유를 골라 주세요.",
  noteNeeded: "사유가 기타면 메모를 적어 주세요.",
  otherRecord: "그 밖의 입고",                             // 입고 사유 셋이 아닌 옛 기록
  count: (n) => `${n}개`,
  done: (stock) => `입고했습니다. 재고 ${stock}개`,
  // 결과를 모르는 채 [닫기] · Esc를 누를 때 묻는 글(닫고 다시 넣으면 새 요청이라 두 번 들어갈 수 있음)
  closeUnknown: "등록됐는지 알 수 없습니다. 창을 닫으면 같은 요청을 다시 보낼 수 없습니다. 다시 입고하기 전에 재고 이력을 확인하세요. 닫을까요?",
};
export const INBOUND_ERROR_TEXT = {
  CLOSING: "마감 중에는 입고할 수 없습니다.",
  NOT_ADMIN: "관리자 계정만 입고할 수 있습니다.",
  UNKNOWN_ACCOUNT: "계정을 찾지 못했습니다.",
  UNKNOWN_PRODUCT: "상품을 찾지 못했습니다.",
  BAD_REQUEST: "입력한 내용을 확인해 주세요.",
  IDEMPOTENCY_CONFLICT: "같은 요청이 다른 내용으로 이미 등록됐습니다. 창을 닫고 재고 이력을 확인해 주세요.",
  unreachable: "서버에 닿지 못했습니다. [입고 등록]을 다시 누르세요.",
  busy: "서버가 바쁩니다. [입고 등록]을 다시 누르세요.",
  unknown: "등록됐는지 알 수 없습니다. [입고 등록]을 다시 누르세요.",
  other: "입고를 등록하지 못했습니다.",
};

// 입고 실패 글. 코드 이름은 보이지 않음
export function inboundErrorText(status, body) {
  if (status === 0) return INBOUND_ERROR_TEXT.unreachable;
  if (status === 503) return INBOUND_ERROR_TEXT.busy;
  if (status >= 500) return INBOUND_ERROR_TEXT.unknown;
  const code = (body && body.code) || "";
  return Object.hasOwn(INBOUND_ERROR_TEXT, code) ? INBOUND_ERROR_TEXT[code] : INBOUND_ERROR_TEXT.other;
}
const OUTBOUND_ERROR_TEXT = {
  STOCK_SHORT: "재고가 0 아래로 감", CLOSING: "마감 중에는 반출할 수 없음",
  IDEMPOTENCY_CONFLICT: "같은 키로 다른 내용이 이미 쓰임", NOT_ADMIN: "관리자 계정이 아님",
  UNKNOWN_ACCOUNT: "계정을 찾지 못함", UNKNOWN_PRODUCT: "모르는 상품", BAD_REQUEST: "요청이 맞지 않음",
};

// 반출 한 줄의 실패 글. retry(망 오류 · 503 · 5xx)면 같은 줄을 다시 보내라고 덧붙임
export function outboundErrorText(status, body, retry, reason = null) {
  const code = (body && body.code) || "";
  if (retry) {
    const why = status === 0 ? "서버에 닿지 못함" : status === 503 ? "서버가 바쁨" : String(code || status);
    return `보내지 못함: ${why} · 같은 줄을 다시 보내세요`;
  }
  const d = (body && body.detail) || {};
  if (code === "NOT_CORRECTABLE") {
    return Object.hasOwn(NOT_CORRECTABLE_TEXT, d.why) ? NOT_CORRECTABLE_TEXT[d.why] : NOT_CORRECTABLE_TEXT.other;
  }
  if (code === "OVER_AVAILABLE" && reason === "INPUT_ERROR") return OUTBOUND_TEXT.fixHeld;
  if (code === "OVER_AVAILABLE") return `거절: 가용 ${d.available_qty}보다 많이 뺄 수 없음(${code})`;
  if (Object.hasOwn(OUTBOUND_ERROR_TEXT, code)) return `거절: ${OUTBOUND_ERROR_TEXT[code]}(${code})`;
  return `거절: ${code || status}`;
}

// ---- 담기 일시 중지 카드 글 ----
export const PAUSE_HEAD_TEXT = { reassign: "재배정 대기 · Pode 풀림", bench: (robot) => `담기 일시 중지 · ${robot} 작업대 대기`,
  rl: "담기 일시 중지 · RL 적재대" };   // RL 운반 건(출고 팔이 싣는 건)
export const ARM_UNKNOWN_TEXT = "팔 상태 모름";
export const PAUSE_REASON_TEXT = { RECOGNITION_ERROR: "인식 오류", PICK_FAILED: "집기 실패", OUT_OF_STOCK: "결품", ARM_FAULT: "팔 장애" };

// 사유가 없으면 빈 글, 표에 없으면 원래 값
export function pauseReasonText(reason) {
  if (!reason) return "";
  return Object.hasOwn(PAUSE_REASON_TEXT, reason) ? PAUSE_REASON_TEXT[reason] : reason;
}

// ---- 보류 사유 · 열린 알림 (S10) ----
export const HOLD_REASON_TEXT = { ARM_FAULT: "팔 장애", ROBOT_FAULT: "Pode 장애", FLEET_RESTART: "관제 재시작", ESTOP: "비상정지" };

// 사유가 없거나 표에 없으면 "보류"만
export function holdReasonText(reason) {
  return Object.hasOwn(HOLD_REASON_TEXT, reason) ? `보류 · ${HOLD_REASON_TEXT[reason]}` : "보류";
}

export const ALERT_CODE_TEXT = {
  COMMAND_UNCONFIRMED: "관리 명령 결과 모름", NEGATIVE_STOCK: "재고 부족 출고",
  STOCK_SHIP_FAILED: "출고 재고 빼기 실패", LATE_REPORT: "늦은 보고", LATE_COMMAND_RESULT: "늦은 명령 결과",
  DISPATCH_STALLED: "운반 건 넘기기 멈춤", LOW_STOCK: "재고 부족 주문 거절", CENTRAL_RESTART: "주문 처리 다시 시작",
  // fleet 사건 (ReportEvent, C-09a). 브리지 core/fleet_events.py ALERT_CODES와 같은 11개(ARM_RESTARTED는 12-25)
  SWAP_FAILED: "바구니 교환 실패", FILL_FAILED: "담기 실패", ROBOT_ISOLATED: "Pode 격리",
  ARM_STATE_LOST: "팔 상태 모름", COMM_LOST: "Pode 통신 끊김", ARM_ERROR: "팔 고장",
  RECOGNITION_SHORT: "인식 부족", ROBOT_MODE_MISMATCH: "로봇 모드 다름",
  MODE_SWITCH_INCOMPLETE: "모드 전환 덜 끝남", RECOVERY_BLOCKED: "관제 재시작 뒤 배정 멈춤",
  ARM_RESTARTED: "팔 다시 켜짐 · 복구 기다림",
};

// 표에 없으면 코드 그대로
export function alertCodeText(code) {
  return Object.hasOwn(ALERT_CODE_TEXT, code) ? ALERT_CODE_TEXT[code] : code;
}

// ---- 알림 본문 · 시각 (C-15 보완): 화면 말 본문 + 원문은 작은 회색 줄로 따로 ----
// 각 글은 "{로봇} · 무엇이 일어났는지 + 관리자가 할 일". 로봇이 없으면 로봇 말을 뺌. 내부 이름 · 코드를 쓰지 않음.
// 원칙: 알림은 열린 채 남는다. 그래서 일어난 일과 처리 순서만 쓰고, 지금 상태를 단정하거나 닫기를 시키지 않음.
// 로봇 · 구역 이름 바로 뒤에 조사를 붙이지 않음(받침에 따라 틀려지므로 "이름 · 말"로 씀)
const ALERT_BODY = {
  COMMAND_UNCONFIRMED: (a, r) => `${r.to("에 보낸 ")}관리 명령의 결과를 알 수 없습니다. 카드의 상태를 확인한 뒤 필요하면 다시 누르세요.`,
  NEGATIVE_STOCK: (a, r, p) => `${p(a)}출고로 재고가 0 아래로 내려갔습니다. 실제 재고를 세어 [반출]이나 실사로 맞추세요.`,
  STOCK_SHIP_FAILED: (a, r, p) => `${p(a)}출고 재고를 빼지 못했습니다. 실제 재고를 확인하고 필요하면 직접 맞추세요.`,
  LATE_REPORT: (a, r) => `${r.of()}운반 건 보고가 늦게 왔습니다. 카드 상태가 맞으면 따로 할 일은 없습니다.`,
  LATE_COMMAND_RESULT: (a, r) => `${r.to("에 보낸 ")}관리 명령의 결과가 늦게 왔습니다. 카드 상태가 맞으면 따로 할 일은 없습니다.`,
  DISPATCH_STALLED: (a, r) => `${r.of()}운반 건을 주문 처리 프로그램에 넘기지 못하고 있습니다(뒤 운반 건도 기다림). 주문 처리 프로그램이 켜져 있는지 확인하세요.`,
  LOW_STOCK: (a, r, p) => `${p(a)}재고가 모자라 주문을 받지 못했습니다. 재고를 채우거나 실제 재고를 확인하세요.`,
  CENTRAL_RESTART: () => "주문 처리 프로그램이 다시 켜졌습니다. 진행 중이던 건이 바르게 이어졌는지 확인하세요.",
  SWAP_FAILED: (a, r) => `${r.sub()}바구니 교환에 실패했습니다. 바구니와 팔 상태를 현장에서 확인하세요.`,
  FILL_FAILED: (a, r) => `${r.sub()}상품 담기에 실패했습니다. 팔과 바구니를 확인한 뒤 [담기 재개]를 누르세요.`,
  ARM_STATE_LOST: (a, r) => `${r.sub()}팔의 상태를 알 수 없습니다. 팔 앱이 켜져 있는지 확인하세요.`,
  COMM_LOST: (a, r) => `${r.sub()}통신이 끊겼습니다. 전원과 네트워크를 확인하세요.`,
  ARM_ERROR: (a, r) => `${r.of()}팔에 고장이 났습니다. 팔을 점검하고 처리를 마친 뒤 [장애 처리 완료]를 누르세요.`,
  RECOGNITION_SHORT: (a, r) => `${r.sub()}상품이 덜 인식되어 담을 수가 모자랍니다. 상품 놓임을 확인하세요.`,
  ROBOT_MODE_MISMATCH: (a, r) => `${r.of()}동작 모드가 운영 모드와 다릅니다. 모드를 다시 맞추거나 로봇을 다시 켜세요.`,
  MODE_SWITCH_INCOMPLETE: (a, r) => `${r.of()}모드 전환이 끝나지 않았습니다. 로봇 상태를 확인하고 전환을 다시 시도하세요.`,
  // 브리지는 담기가 [복구]를 기다릴 때(WARN · 작업대 팔)만 띄움. 일시 정지 팔에 [복구]를 누르면 담기가 취소될 수 있어(12-24 시험) 로그 확인으로 돌림
  ARM_RESTARTED: (a, r) => `${r.sub()}팔 앱이 담는 도중 다시 켜져 담기가 멈췄습니다. 양팔이 HOME에 있고 집게가 비었는지 확인한 뒤 팔 카드의 [복구]를 누르면 남은 상품만 다시 담습니다. 카드에 [복구]가 없으면 이미 처리됐거나 담기가 끝난 것입니다. 팔이 일시 정지로 멈춰 있으면 [복구] 대신 팔 앱 로그를 먼저 확인하세요.`,
  RECOVERY_BLOCKED: () => "주행 관제가 다시 켜진 뒤 배정이 멈췄습니다. 로봇과 운반 건 상태를 확인하고 필요하면 관제를 다시 켜세요.",
};
// 출고 팔 + 운반 건을 함께 실은 알림은 RL 건뿐(orchestrator._stand_outcome). 일반 운영의 출고 팔 알림(arm/jobs.py)에는
// 운반 건이 없음. "고래밥"은 stand_kinds 기본값 box_blue의 상품 이름이라 종류를 늘리면 고침
const RL_ALERT_BODY = {
  ARM_ERROR: "출고 팔이 HOME 밖에 멈췄을 수 있습니다. 팔과 고래밥 상자 · 바구니를 확인해 정리하고 팔을 HOME으로 옮긴 뒤 [RL 바구니 준비]를 누르세요.",
  FILL_FAILED: "출고 팔이 고래밥을 싣지 못했습니다. 팔과 상자를 확인한 뒤 [접수됨으로 되돌림]으로 다시 받으세요.",
};
// 로봇 말 붙이기: sub()는 "pode1 · "/"" , of()는 "pode1의 "/"", to(x)는 "pode1" + x / ""
function robotPhrase(id) {
  return {
    sub: () => (id ? `${id} · ` : ""),
    of: () => (id ? `${id}의 ` : ""),
    to: (x) => (id ? `${id}${x}` : ""),
  };
}
function productPhrase(products) {
  return (a) => {
    if (a.product_id == null) return "";   // 상품을 모르면 그 말을 뺌
    const name = products.find(p => p.product_id === a.product_id);
    return `${name && name.name ? name.name : `상품 ${a.product_id}`}의 `;
  };
}

// 알림 한 건의 화면 말 본문. products는 이름 찾기용(선택, 없으면 상품 번호)
export function alertBodyText(alert, products = []) {
  const id = alert.robot_id || null;
  if (alert.code === "ROBOT_ISOLATED") {
    const zones = parseHolds(alert.message);
    const forced = typeof alert.message === "string" && alert.message.includes("FORCED");
    let t = `${id ? `${id} · ` : ""}멈춰 운행에서 빠졌습니다.`;
    if (zones && zones.length) t += ` 쥔 구역: ${zoneText(zones)}.`;
    t += " 처리: 현장 확인 → 카드 [운행 복귀 확인] → [다시 투입]. 카드에 두 버튼이 없으면 이미 처리된 것입니다.";
    return forced ? t + " (시험 강제 입력)" : t;
  }
  if (id === "arm_ship" && alert.trip_id && Object.hasOwn(RL_ALERT_BODY, alert.code)) return RL_ALERT_BODY[alert.code];
  if (Object.hasOwn(ALERT_BODY, alert.code)) return ALERT_BODY[alert.code](alert, robotPhrase(id), productPhrase(products));
  return id ? `${id} · ${alertCodeText(alert.code)}` : alertCodeText(alert.code);
}

const two = (n) => String(n).padStart(2, "0");
// 같은 날이면 "19:24:12", 아니면 "12-15 19:24" (보는 PC의 지역 시각). 해석이 안 되는 글은 그대로
export function alertTimeText(iso, now) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const hm = `${two(d.getHours())}:${two(d.getMinutes())}`;
  if (d.toDateString() === now.toDateString()) return `${hm}:${two(d.getSeconds())}`;
  return `${two(d.getMonth() + 1)}-${two(d.getDate())} ${hm}`;
}

// ---- 재고 이력 (7회차 AW-07) ----
export const LEDGER_TYPE_TEXT = { INBOUND: "입고", OUTBOUND: "반출", SHIP: "주문 출고", CLOSE_ADJUST: "마감 조정", SPOT_ADJUST: "수시 조정" };
export const LEDGER_REASON_TEXT = {
  REGULAR: "정기 입고", ADDITIONAL: "추가 입고", INPUT_ERROR: "입력 오류", OTHER: "기타",
  LOST: "분실", DAMAGED: "파손", EXPIRED: "유통기한",
  COUNT_DIFF: "셈 차이", RECOGNITION_ERROR: "인식 오류", DAMAGE_FOUND: "파손 발견", TEST_RUN: "운영 재개 마감",
};
export const LEDGER_TEXT = {
  hidden: "가림", hiddenNote: "실사 중에는 남은 수량을 가립니다.", empty: "기록이 없습니다.",
  failed: "재고 이력을 불러오지 못했습니다. [새로 고침]을 누르세요.", auto: "자동", none: "—",
  reconnecting: "다시 연결되면 기록을 다시 읽습니다.",
};

// ---- 운영 모드 전환 (7회차 C-15 TM-01 · TM-05 · TM-06, 설계 3-4) ----
// 화면 글은 모두 여기에 둔다(Ruling F14). 내부 이름 · 전문 용어를 쓰지 않음(words.test.js가 값을 검사)
export const SWITCH_BUTTON_LABEL = { TEST: "시험 모드로", NORMAL: "정상 운영으로" };   // 키 = 바꿀 모드
export const SWITCH_MODE_NAME = { NORMAL: "정상 운영", TEST: "시험 모드" };            // 전환 칸의 "출발 → 도착"
// 확인 창 (설계 3-4가 정한 문구 그대로). 키 = 바꿀 모드
export const SWITCH_CONFIRM_TEXT = {
  TEST: "새 주문 접수와 새 배정을 멈춥니다. 진행 중인 작업이 끝나면 시험용 기록으로 바꿉니다.",
  NORMAL: "시험 작업이 모두 끝나야 바뀝니다. 바뀐 뒤에도 멈춤 상태이니 확인 목록을 본 뒤 [작업 시작]을 누르세요.",
};
export const SWITCH_CANCEL_CONFIRM_TEXT = "전환을 그만둡니다. 지금 모드 그대로 멈춤 상태로 남습니다. 확인한 뒤 [작업 시작]을 누르세요.";
export const TEST_BANNER_TEXT = "시험 모드";
// 60초 뒤(central · fleet) · ④ 실패(bridge) 때 빠진 쪽과 할 일 (설계 3-3 (라)). 키는 work_state.switch.missing 값
export const SWITCH_MISSING_TEXT = {
  central: "주문 처리 프로그램을 다시 켜세요",
  fleet: "로봇 모드 전환이 끝났는지 확인하지 못했습니다. 알림 목록을 확인하세요",
  bridge: "모드 전환이 중간에 멈췄습니다. 실행 안내의 '다시 켜기'대로 서버를 다시 켜세요",
};
// 단계 글(설계에 문구 없음, 다듬기는 빼는 순서 2번). 표에 없는 단계(마감 자리 ③ · ⑤)는 SWITCH_PHASE_OTHER_TEXT
export const SWITCH_PHASE_TEXT = {
  PAUSING: "멈추는 중", WAITING: "진행 중인 작업이 끝나기를 기다리는 중",
  SWITCHING: "기록을 바꾸는 중", CONFIRMING: "주문 처리와 로봇이 따라오는지 확인하는 중",
};
export const SWITCH_PHASE_OTHER_TEXT = "운영 모드를 바꾸는 중";
// 전환 중 [작업 시작] · 전환 버튼 거절(409 MODE_SWITCHING)
export const SWITCHING_TEXT = "운영 모드를 바꾸는 중이라 할 수 없습니다.";
// 전환 요청 실패 글 (명세 3.1 거절 코드). 0 = 서버에 닿지 못함
export const SWITCH_ERROR_TEXT = {
  NOT_DEV: "개발자 계정만 할 수 있습니다.", NOT_ADMIN: "관리자만 할 수 있습니다.",
  UNKNOWN_ACCOUNT: "계정을 찾지 못했습니다.", CLOSING: "마감 중이라 할 수 없습니다.",
  IDEMPOTENCY_CONFLICT: "같은 요청이 다른 내용으로 이미 쓰였습니다.",
  BUSY: "서버가 바쁩니다.", NETWORK: "서버에 닿지 못했습니다.", OTHER: "보내지 못했습니다.",
};
// 409 SWITCH_UNAVAILABLE의 reason별 글
export const SWITCH_UNAVAILABLE_TEXT = {
  NO_TEST_DB: "시험용 기록이 준비되지 않아 바꿀 수 없습니다. 실행 안내를 확인하세요.",
  TEST_DB_UNREACHABLE: "시험용 기록에 연결하지 못해 바꿀 수 없습니다. 실행 안내를 확인하세요.",
  SAME_DB: "시험용 기록이 운영 기록과 같은 곳을 가리켜 바꿀 수 없습니다. 실행 안내를 확인하세요.",
  OTHER: "시험용 기록을 쓸 수 없어 바꿀 수 없습니다. 실행 안내를 확인하세요.",
};
// 전환 취소 버튼 글과 409 거절 글
export const SWITCH_CANCEL_BUTTON_LABEL = "전환 취소";
export const SWITCH_CANCEL_ERROR_TEXT = {
  NOT_CANCELLABLE: "이미 기록을 바꾸기 시작해 그만둘 수 없습니다.", NOT_SWITCHING: "그만둘 전환이 없습니다.",
};
// 전환 중 칸 글
export const SWITCH_PANEL_TEXT = {
  title: "운영 모드 전환",
  trip: (tripId) => `운반 건 ${tripId}`,
};

// ---- 시험 → 정상 전환 ②에서 남은 시험 건 [중단] (7회차 C-15 TM-03, 설계 3-3 (마)) ----
// 확인 문장 · 단계 표는 tools/abort_trip.py의 STATEMENT · STAGES와 같아야 함(사례 파일 test/abort_confirm_cases.json을 둘이 읽음)
export const ABORT_BUTTON_LABEL = "중단";
export const ABORT_STATEMENT = "팔 멈춤 · 작업 구역 빔 확인";
export const ABORT_STAGES = [
  ["CAPTURE", "인식(캡처 · 물체 찾기)"],
  ["PLAN", "접근 계획(IK · 경로)"],
  ["FINE", "미세조정"],
  ["EXECUTE", "집기 실행(접근 · 하강 · 집기)"],
  ["TO_BASKET", "바구니로 이동"],
  ["PLACE", "바구니에 놓기"],
  ["RETURN", "복귀(놓은 뒤 · 실패 뒤)"],
  ["UNKNOWN", "모름"],
];
export const ABORT_CHECK_TEXT = "팔이 멈추고 작업 구역이 빈 것을 눈으로 확인함";
export const ABORT_INTRO_TEXT = (placed) => `담은 것 ${placed}개는 출고, 0개면 취소`;
export const ABORT_DIALOG_TEXT = {
  title: "운반 건 중단", stage: "어느 단계에서 멈춘 것으로 추측되나요?", stagePick: "단계를 고르세요",
  note: "사유나 본 것을 적어 주세요 (5글자 이상)", send: "중단하기", cancel: "취소",
};
export const ABORT_ERROR_TEXT = {
  CHECK: "팔이 멈추고 작업 구역이 빈 것을 확인해야 합니다.", STAGE: "멈춘 단계를 골라 주세요.",
  NOTE: "사유를 5글자 이상 적어 주세요.", NETWORK: "서버에 닿지 못했습니다. 같은 창에서 다시 보내세요.",
};
// [중단] 거절 · 오류 키는 실제로 오는 까닭만: fleet 거절 ORDER_STATE · NOT_FOUND(fleet_core commands.py의
// FORCE_NOT_HELD · FORCE_UNKNOWN_ORDER가 이 값), 웹 접수에서 운반 건을 못 찾은 404 UNKNOWN_TRIP
export const ABORT_REJECT_TEXT = {
  ORDER_STATE: "지금은 중단할 수 없는 상태입니다. 실행 안내의 손 정리를 따르세요",
  NOT_FOUND: "지금은 중단할 수 없는 상태입니다. 실행 안내의 손 정리를 따르세요",
  UNKNOWN_TRIP: "지금은 중단할 수 없는 상태입니다. 실행 안내의 손 정리를 따르세요",
};

// ---- 비상정지 (설계 6장). 화면 글에 내부 이름 · 전문 용어를 쓰지 않음 ----
export const ESTOP_TEXT = {
  runBlocked: "비상정지 중이라 작업을 시작할 수 없습니다. 먼저 비상정지를 해제하세요.",
  runUnknown: "비상정지 상태를 아직 확인하지 못해 작업을 시작할 수 없습니다.",
  noUrl: "비상정지 장치 주소가 설정되지 않았습니다.",
  pressFailed: "비상정지 신호를 보내지 못했습니다. 다시 누르고, 그래도 안 되면 Pode는 전원을 끄세요. 팔은 전원을 끄지 말고 작업 구역에서 물러나세요.",
  sent: "비상정지 요청을 보냈습니다. 로봇 상태 칸에서 멈췄는지 확인하세요.",
  releaseConfirm: "비상정지를 해제합니다. 해제해도 서비스는 정지 상태로 남고, 위쪽 [작업 시작]을 눌러야 배정이 다시 시작됩니다.",
  alreadyReleased: "비상정지는 이미 해제되어 있습니다.",
  newStop: "새 비상정지가 있었습니다. 지금 상태를 확인하고 다시 해제하세요.",
  releaseUnknown: "비상정지 상태를 아직 확인하지 못해 해제할 수 없습니다.",
  releaseCheck: "비상정지 해제를 확인하지 못했습니다. 지금 상태를 확인하고 다시 누르세요.",
  released: "비상정지를 해제했습니다. 서비스는 정지 상태입니다. 정리가 끝나면 [작업 시작]을 누르세요.",
  armPair: "비상정지 중에는 팔 락을 풀 수 없습니다. 해제한 뒤 장애 처리로 정리합니다.",
  armShip: "팔은 힘을 유지한 채 멈춰 있음. 바구니만 정리. 팔이 Pode 위에 있으면 Pode를 움직이지 않음. 해제 뒤 출고 팔이 고장으로 남으면 락을 풀었다가 다시 잠가야 대기로 돌아옵니다. 비상정지 중에 락을 바꿨어도 해제 뒤 한 번 더 합니다. 고래밥을 싣는 출고 팔은 락 대신 HOME인지 확인하고 [RL 바구니 준비]를 누릅니다.",
  armShipError: "바구니를 정리한 뒤 출고 팔 락을 풀었다가 다시 잠그면 대기로 돌아옵니다. 고래밥을 싣는 출고 팔이면 HOME인지 확인하고 [RL 바구니 준비]를 누릅니다.",
  emptyBasket: "되돌리기 전에 바구니가 비었는지 현장에서 확인하세요.",
  abortHeld: "비상정지로 보류된 건은 중단할 수 없습니다. 주문 진행 칸의 정리 버튼으로 끝내세요.",
  faultBlocked: "비상정지 중에는 누를 수 없습니다. 해제한 뒤 누르세요.",
  notReported: "비상정지 보고 없음 · 현장에서 확인",
  robotLost: "연결 끊김 · 멈췄는지 현장에서 확인",
  robotsCaveat: "로봇 상태는 관제가 마지막으로 보낸 값입니다. 멈췄는지 현장에서도 확인하세요.",
  source: { ADMIN: "관리자 화면", TABLET: "태블릿" },
  lockOn: "락 잠김", lockOff: "락 풀림",
  releaseLabel: "비상정지 해제",
  // 장치 준비 확인(B-08, 설계 5-1 · 5-2): 누르지 않은 정지(장치 없음 · 켜질 때 정지)
  deviceHead: "장치 준비를 확인해 주세요",
  deviceNone: "비상정지 장치: 연결 안 됨", deviceUp: "비상정지 장치: 연결됨",
  deviceLabel: "장치 준비 완료", deviceNoneNote: "비상정지 장치를 켜 주세요",
  deviceConfirm: "장치가 준비되었는지 확인합니다. 로봇 주변에 사람이 없는지, 로봇 전원과 연결이 맞는지, 비상정지 버튼을 바로 누를 수 있는지 확인하세요. 태블릿이나 다른 관리자 화면에서 비상정지를 누른 사람이 없는지 확인하세요. 이전 상태를 확인할 수 없으니 현장을 확인하세요. 확인 뒤 [작업 시작]을 눌러야 운영이 시작됩니다.",
  deviceReleased: "장치 준비를 확인했습니다. 서비스는 정지 상태입니다. [작업 시작]을 누르세요.",
  deviceRunBlocked: "장치 준비를 확인한 뒤 시작할 수 있습니다.",
};

// ---- 시험 화면: 강제 입력 · 해제 · 충전 끝내기 (7회차 C-15 TM-13, 설계 3-6) ----
// 강제 입력 키 표 (명세 4.4 끝). 한 줄 = {robots, kind, key, rule}. 서버 core/admin_commands.py _FORCE_ROWS와
// 사례 파일 test/force_keys_cases.json과 같아야 함(admin.test.js가 사례 파일과 비교).
// rule: "int>=1" 1 이상 정수 · "any" 아무 글 · "empty" 값 없이 · "one_of:a,b" 그 값 중 하나
export const FORCE_KEYS = [
  { robots: ["pode1", "pode2", "pode3"], kind: "CONDITION", key: "nav_fail", rule: "int>=1" },
  { robots: ["pode1", "pode2", "pode3"], kind: "STATE", key: "ERROR", rule: "any" },
  { robots: ["arm_left", "arm_right"], kind: "STATE", key: "ERROR", rule: "any" },
  { robots: ["arm_left", "arm_right"], kind: "STATE", key: "PAUSED", rule: "empty" },
  { robots: ["arm_left", "arm_right"], kind: "CONDITION", key: "hide_kind", rule: "one_of:choco_bar,mentos,choco_ball" },
  { robots: ["arm_ship"], kind: "CONDITION", key: "swap_fail", rule: "one_of:TAKE_FULL,PUT_EMPTY" },
];
// 키 화면 말(설계 3-6 "실제 키를 화면 말로"). {n}은 nav_fail 횟수
export const FORCE_KEY_TEXT = { nav_fail: "이동 실패 {n}회", ERROR: "고장", PAUSED: "일시 정지", hide_kind: "상품 숨기기", swap_fail: "교환 실패" };
// one_of 값의 화면 말: swap_fail = 교환 단계(Phony 요청 문서 RQ-S1). hide_kind(상품 종류)는 표 없이 상품 목록의 이름을 씀(forceValueText)
export const FORCE_VALUE_TEXT = {
  swap_fail: { TAKE_FULL: "찬 바구니 빼기", PUT_EMPTY: "빈 바구니 놓기" },
};
// 줄 버튼 네 개. 키 = 강제 입력 kind, CHARGE_END = 충전 끝내기
export const TEST_BUTTON_LABEL = { CONDITION: "조건 넣기", STATE: "상태 넣기", CLEAR: "강제 해제", CHARGE_END: "충전 끝내기" };
// 로봇 관제가 보낸 거절 둘. ROBOT_REJECTED의 사유는 로봇이 보낸 코드를 TEST_ROBOT_REASON_TEXT로 바꾼 말
export const TEST_REJECT_TEXT = {
  NOT_TEST_MODE: "로봇이 아직 시험 모드로 바뀌지 않았습니다",
  ROBOT_REJECTED: (why) => `로봇이 거절했습니다: ${why}`,
};
// 로봇 거절 사유(ROBOT_REJECTED detail의 첫 낱말 = 로봇 코드). 표에 없으면 OTHER
export const TEST_ROBOT_REASON_TEXT = {
  NOT_FOUND: "받지 않는 키나 값", NOT_TEST_MODE: "로봇이 시험 모드가 아님", UNKNOWN_TARGET: "대상이 아님",
  NOT_IMPLEMENTED: "로봇에 아직 없는 기능", MODE_MISMATCH: "모드가 맞지 않음", OTHER: "알 수 없는 사유",
};
// 보내기 실패(HTTP, 명세 3.1 시험 API 오류). 0 = 서버에 닿지 못함
export const TEST_ERROR_TEXT = {
  UNKNOWN_COMMAND: "시험 모드가 아니라 보낼 수 없습니다.", NOT_DEV: "개발자 계정만 할 수 있습니다.",
  NOT_ADMIN: "관리자만 할 수 있습니다.", MODE_SWITCHING: "운영 모드를 바꾸는 중이라 할 수 없습니다.",
  BAD_REQUEST: "표에 없는 값이라 받지 않았습니다.", UNKNOWN_ROBOT: "모르는 로봇입니다.",
  UNKNOWN_ACCOUNT: "계정을 찾지 못했습니다.", IDEMPOTENCY_CONFLICT: "같은 요청이 다른 내용으로 이미 쓰였습니다.",
  BUSY: "서버가 바쁩니다. 같은 창에서 다시 보내세요.", NETWORK: "서버에 닿지 못했습니다. 같은 창에서 다시 보내세요.",
  OTHER: "보내지 못했습니다.",
};
// 확인 창 입력 오류(서버 표 검사와 같은 규칙)
export const TEST_FORM_ERROR = {
  NO_KEY: "이 로봇이 받지 않는 항목입니다.", INT: "1 이상 정수를 넣으세요.", EMPTY: "이 항목은 값을 넣지 않습니다.",
  ONE_OF: "목록에서 값을 고르세요.", CLEAR: "강제 해제는 값을 넣지 않습니다.",
};
export const TEST_SCREEN_TEXT = {
  menu: "시험", title: "로봇 강제 입력", cols: ["로봇", "모드", "상태", "강제 중", ""],
  none: "없음", noRobot: "상태를 받지 못함", modeUnknown: "모름", otherKey: "그 밖의 강제 값",
  cleared: "강제 값 없음", chargeEnd: "충전 끝",
  key: "항목", value: "값", reason: "사유(적지 않아도 됨)", now: "지금", next: "바꿀 값",
  send: "보내기", cancel: "취소",
};

// one_of 값 화면 말. hide_kind는 상품 목록(products = {kind, name}[])에서 kind로 이름을 찾고, 없으면 코드 그대로
export function forceValueText(key, value, products = []) {
  if (key === "hide_kind") { const p = (products || []).find(x => x.kind === value); return (p && p.name) || value; }
  return (FORCE_VALUE_TEXT[key] || {})[value] || value;
}

// 키 화면 말. 값(nav_fail 횟수)이 없으면(로봇 forced 칸은 키만 옴) 횟수를 뺌. 모르는 키는 묶음 말(날 이름을 보이지 않음)
export function forceKeyText(key, value) {
  if (!Object.hasOwn(FORCE_KEY_TEXT, key)) return TEST_SCREEN_TEXT.otherKey;
  const t = FORCE_KEY_TEXT[key];
  return value ? t.replace("{n}", value) : t.replace(/\s*\{n\}회/, "");
}

// 관리자 지도 화면 글 (TT-123, 설계 4-5)
export const MAP_TEXT = {
  stale: "연결 끊김 · 마지막으로 받은 위치입니다",
  imageError: "지도 그림을 불러오지 못했습니다. 새로 고쳐 주세요",
  waiting: "Pode 위치 정보를 기다리는 중",
  missing: (names) => `지도에 없는 Pode: ${names.join(", ")} (위치 모름)`,
  last: "마지막으로 받은 위치",
};
// 지도의 Phony · Phody 상태등 글 (admin/map.js STATION_STATUS 차례). 오류 · 팔 확인 필요는 로봇 카드(robotWord)와 같은 말
export const STATION_TEXT = {
  fault: "오류", stopped: "비상정지", offline: "통신 끊김", paused: "팔 확인 필요",
  unknown: "상태 미확인", active: "동작 중", idle: "대기",
};
