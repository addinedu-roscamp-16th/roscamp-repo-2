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
  // 고장이 없을 때만: 재시작 뒤 바구니 확인을 기다리는 Pode (설계 4-3, contract robot_status BASKET_CHECK)
  if (robot.fault_reason === "BASKET_CHECK") return { text: "바구니 확인 대기", tone: "bad" };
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
  sending: "보내는 중…", waiting: "보내는 중…", accepted: "로봇 관제가 받음 · 결과 기다림",
  done: "처리됨", unknown: "결과 모름 (확인 필요)",
};
export const REJECT_REASON_TEXT = {
  ORDER_STATE: "상태가 맞지 않음", NOT_FOUND: "운반 건 없음", NOT_IMPLEMENTED: "처리 없음",
  UNKNOWN_TARGET: "대상이 아님", NOT_READY: "준비 안 됨", INVALID_REQUEST: "요청이 맞지 않음",
  NOT_STOPPED: "아직 움직이는 중 · 멈춘 뒤 다시 누르세요", LOCK_RELEASED: "락이 풀려 있음 · 락을 건 뒤 다시 누르세요",
  ALREADY_ASSIGNED: "이미 배정됨", HOLDING_ITEM: "팔이 상품을 쥐고 있음", NOT_TEST_MODE: "시험 모드가 아님",
  MODE_MISMATCH: "모드가 맞지 않음", BATTERY_LOW: "배터리 부족",
};

// 빈 사유 = fleet 서비스가 안 보여 보내지 않음. 표에 없으면 원래 값
export function commandRejectText(reason) {
  if (!reason) return "로봇 관제와 연결 안 됨";
  return Object.hasOwn(REJECT_REASON_TEXT, reason) ? `${REJECT_REASON_TEXT[reason]}(${reason})` : reason;
}

// 결과 글 한 줄: entry = {phase, reason, detail}. 거절이면 fleet이 보낸 까닭 글(detail)이 있을 때 뒤에 붙임
export function commandText(entry) {
  if (entry.phase === "rejected") return "거절: " + commandRejectText(entry.reason) + (entry.detail ? ` · ${entry.detail}` : "");
  if (entry.phase === "error") return `보내지 못함: ${entry.reason}`;
  return Object.hasOwn(COMMAND_TEXT, entry.phase) ? COMMAND_TEXT[entry.phase] : entry.phase;
}

export const COMMAND_LABEL = { force_partial: "일부 출고 강제 처리", fault_resolved: "장애 처리 완료", resume_fill: "담기 재개", manual_ship: "수동 출고 완료",
  force_ship: "강제 출고 처리", requeue_trip: "접수됨으로 되돌림",
  reinstate_empty: "다시 투입 · 빈 바구니", reinstate_none: "다시 투입 · 바구니 없음" };
// [보충 불가]는 resume_fill에 mark_missing을 실어 보내는 버튼 (C-03 설계 4-5)
export const MARK_MISSING_LABEL = "보충 불가";
// [다시 투입] 창에 덧붙는 줄: 그 Pode에 끝나지 않은 보류 건이 있을 때만(admin/state.js reinstateBlockedByHold)
export const REINSTATE_HOLD_LINE = "이 Pode에 끝나지 않은 보류 건이 있습니다. 그 건을 먼저 끝내야 다시 투입할 수 있습니다.";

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
  lines: ["상품마다 이번 주문에서 더 담지 않을 수를 넣습니다(0 ~ 남은 수).", "DB 재고는 바뀌지 않습니다."],
  again: "다시 배정해 담음",                        // 재배정 대기: 남은 상품을 다시 배정해 담음
  rest: "마저 담음",                                // 작업대 대기: 남은 상품을 마저 담음
  cancel: "담을 것이 없어 주문이 취소됩니다(결품).",
  partial: "담은 만큼 출고합니다(일부 출고).",
};

// ---- 재고 반출 창 (C-03 설계 4-5, PR ②) ----
// 사유 넷. 입력 실수(INPUT_ERROR)는 고칠 원래 기록을 골라야 해서 넣지 않음. 값은 브리지 OUTBOUND_REASONS와 같음
export const OUTBOUND_REASONS = [
  { value: "LOST", label: "분실" }, { value: "DAMAGED", label: "파손" },
  { value: "EXPIRED", label: "유통기한" }, { value: "OTHER", label: "기타" },
];
export const OUTBOUND_TEXT = {
  title: "재고 반출 등록",
  stockButton: "반출",                                      // 재고 줄 버튼
  headTrip: (tripId) => `운반 건 ${tripId} 보충 불가 뒤`,
  headStock: "재고 줄에서 연 반출",
  missing: "실제로 없는 상품이면 DB 재고를 빼 주세요.",
  skip: "창고에서 구할 수 있었던 경우라면 [건너뛰기]를 누르세요.",   // [보충 불가]에서 열었을 때만
  held: "진행 중 주문이 잡은 수는 출고 때 빠지므로 빼지 마세요.",
  cols: ["상품", "DB 재고", "진행 중", "뺄 수 (최대 = 가용)", "사유", "결과"],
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
};
const OUTBOUND_ERROR_TEXT = {
  STOCK_SHORT: "재고가 0 아래로 감", CLOSING: "마감 중에는 반출할 수 없음",
  IDEMPOTENCY_CONFLICT: "같은 키로 다른 내용이 이미 쓰임", NOT_ADMIN: "관리자 계정이 아님",
  UNKNOWN_ACCOUNT: "계정을 찾지 못함", UNKNOWN_PRODUCT: "모르는 상품", BAD_REQUEST: "요청이 맞지 않음",
};

// 반출 한 줄의 실패 글. retry(망 오류 · 503 · 5xx)면 같은 줄을 다시 보내라고 덧붙임
export function outboundErrorText(status, body, retry) {
  const code = (body && body.code) || "";
  if (retry) {
    const why = status === 0 ? "서버에 닿지 못함" : status === 503 ? "서버가 바쁨" : String(code || status);
    return `보내지 못함: ${why} · 같은 줄을 다시 보내세요`;
  }
  const d = (body && body.detail) || {};
  if (code === "OVER_AVAILABLE") return `거절: 가용 ${d.available_qty}보다 많이 뺄 수 없음(${code})`;
  if (Object.hasOwn(OUTBOUND_ERROR_TEXT, code)) return `거절: ${OUTBOUND_ERROR_TEXT[code]}(${code})`;
  return `거절: ${code || status}`;
}

// ---- 담기 일시 중지 카드 글 ----
export const PAUSE_HEAD_TEXT = { reassign: "재배정 대기 · Pode 풀림", bench: (robot) => `담기 일시 중지 · ${robot} 작업대 대기` };
export const ARM_UNKNOWN_TEXT = "팔 상태 모름";
export const PAUSE_REASON_TEXT = { RECOGNITION_ERROR: "인식 오류", PICK_FAILED: "집기 실패", OUT_OF_STOCK: "결품", ARM_FAULT: "팔 장애" };

// 사유가 없으면 빈 글, 표에 없으면 원래 값
export function pauseReasonText(reason) {
  if (!reason) return "";
  return Object.hasOwn(PAUSE_REASON_TEXT, reason) ? PAUSE_REASON_TEXT[reason] : reason;
}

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
  // fleet 사건 (ReportEvent, C-09a). 브리지 core/fleet_events.py ALERT_CODES와 같은 10개
  SWAP_FAILED: "바구니 교환 실패", FILL_FAILED: "담기 실패", ROBOT_ISOLATED: "Pode 격리",
  ARM_STATE_LOST: "팔 상태 모름", COMM_LOST: "Pode 통신 끊김", ARM_ERROR: "팔 고장",
  RECOGNITION_SHORT: "인식 부족", ROBOT_MODE_MISMATCH: "로봇 모드 다름",
  MODE_SWITCH_INCOMPLETE: "모드 전환 덜 끝남", RECOVERY_BLOCKED: "관제 재시작 뒤 배정 멈춤",
};

// 표에 없으면 코드 그대로
export function alertCodeText(code) {
  return Object.hasOwn(ALERT_CODE_TEXT, code) ? ALERT_CODE_TEXT[code] : code;
}
