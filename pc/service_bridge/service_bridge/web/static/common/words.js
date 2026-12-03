// ---- 화면 공용 말 표 (상태 말 · 관리자 상태 · 로봇 상태 · 거절 안내) ----

// ---- 고객 진행 막대 ----
export const PROGRESS_STEPS = ["접수됨", "준비 중", "출고 중", "출고 완료"];

// 상태 말 → 진행 칸(1~4). 표에 없으면 null
export function progressIndex(statusText) {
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
export const MODE_TEXT = { NORMAL: "실행 중", TEST: "시험 모드" };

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
  return "central: " + (Object.hasOwn(CENTRAL_TEXT, central) ? CENTRAL_TEXT[central].text : central);
}

// ---- 로봇 상태 (fsm_state 값은 RobotState.msg의 STATE_* 와 같다) ----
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
};

// fault가 있고 NONE이 아니면 오류(없으면 정상), 아니면 표, 표에 없으면 원래 값
export function robotWord(robot) {
  if (robot.fault && robot.fault !== "NONE") return { text: "오류", tone: "bad" };
  if (Object.hasOwn(FSM_TEXT, robot.fsm_state)) return { ...FSM_TEXT[robot.fsm_state] };
  return { text: robot.fsm_state, tone: "busy" };
}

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
  sending: "보내는 중…", waiting: "보내는 중…", accepted: "fleet이 받음 · 결과 기다림",
  done: "처리됨", unknown: "결과 모름 (확인 필요)",
};
export const REJECT_REASON_TEXT = {
  ORDER_STATE: "상태가 맞지 않음", NOT_FOUND: "운반 건 없음", NOT_IMPLEMENTED: "처리 없음",
  UNKNOWN_TARGET: "대상이 아님", NOT_READY: "준비 안 됨",
};

// 빈 사유 = fleet 서비스가 안 보여 보내지 않음. 표에 없으면 원래 값
export function commandRejectText(reason) {
  if (!reason) return "fleet 연결 안 됨";
  return Object.hasOwn(REJECT_REASON_TEXT, reason) ? `${REJECT_REASON_TEXT[reason]}(${reason})` : reason;
}

// 결과 글 한 줄: entry = {phase, reason}
export function commandText(entry) {
  if (entry.phase === "rejected") return "거절: " + commandRejectText(entry.reason);
  if (entry.phase === "error") return `보내지 못함: ${entry.reason}`;
  return Object.hasOwn(COMMAND_TEXT, entry.phase) ? COMMAND_TEXT[entry.phase] : entry.phase;
}

export const COMMAND_LABEL = { force_partial: "일부 출고 강제 처리", fault_resolved: "장애 처리 완료" };
export const CONFIRM_TEXT = {
  force_partial: {
    lines: ["담은 것만 실은 채 출고합니다. 담은 것이 없으면 접수됨으로 되돌립니다.", "되돌릴 수 없습니다.",
            "처리 뒤 양팔 앱을 다시 켜기 전에는 [복구]를 누르지 마세요. (L-01)"],
    check: "팔이 멈췄고 작업 구역이 비었음을 확인했습니다",
  },
  fault_resolved: {
    lines: ["팔 장애를 처리했다고 fleet에 알립니다.", "되돌릴 수 없습니다."],
    check: "팔 주변이 비었고 장애 원인을 치웠음을 확인했습니다",
  },
};

// ---- 보류 사유 · 열린 알림 (S10) ----
export const HOLD_REASON_TEXT = { ARM_FAULT: "팔 장애", ROBOT_FAULT: "Pode 장애", FLEET_RESTART: "관제 재시작" };

// 사유가 없거나 표에 없으면 "보류"만
export function holdReasonText(reason) {
  return Object.hasOwn(HOLD_REASON_TEXT, reason) ? `보류 · ${HOLD_REASON_TEXT[reason]}` : "보류";
}

export const ALERT_CODE_TEXT = {
  COMMAND_UNCONFIRMED: "관리 명령 결과 모름", NEGATIVE_STOCK: "재고 부족 출고",
  STOCK_SHIP_FAILED: "출고 재고 빼기 실패", LATE_REPORT: "늦은 보고", LATE_COMMAND_RESULT: "늦은 명령 결과",
  DISPATCH_STALLED: "운반 건 넘기기 멈춤", LOW_STOCK: "재고 부족 주문 거절", CENTRAL_RESTART: "central 재시작",
};

// 표에 없으면 코드 그대로
export function alertCodeText(code) {
  return Object.hasOwn(ALERT_CODE_TEXT, code) ? ALERT_CODE_TEXT[code] : code;
}
