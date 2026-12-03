// ---- common/words.js 시험 ----
import { test, eq, ok } from "./harness.js";
import {
  PROGRESS_STEPS, progressIndex, adminColumn, adminStatusText,
  robotWord, productName, rejectMessage, modeText, centralText, commandRejectText, commandText,
  noticeText, SERVICE_PAUSED_TEXT, RUN_MODE_BUTTON, PAUSE_CONFIRM_TEXT,
  holdReasonText, alertCodeText,
} from "../common/words.js";

test("words: 진행 칸", () => { eq(progressIndex("준비 중"), 2); eq(progressIndex("일부 출고"), null); });
test("words: 관리자 칸 나누기", () => {
  eq(["FILLING_PAUSE","HELD","RECEIVED","ASSIGNED","FILLING","TRANSPORTING","SHIPPED","PARTIAL","CANCELLED"].map(adminColumn),
     ["action","action","received","progress","progress","progress","done","done","done"]);
});
test("words: 모르는 관리자 상태는 원래 값", () => eq(adminStatusText("NEW_STATE"), "NEW_STATE"));
test("words: 관리자 상태 이름", () => eq(adminStatusText("FILLING_PAUSE"), "담기 일시 중지"));
test("words: 오류 로봇", () => eq(robotWord({fsm_state: "IDLE", fault: "ERROR"}), {text: "오류", tone: "bad"}));
test("words: 정상 로봇과 모르는 상태", () => {
  eq(robotWord({fsm_state: "IDLE", fault: "NONE"}), {text: "대기", tone: "ok"});
  eq(robotWord({fsm_state: "XYZ", fault: "NONE"}), {text: "XYZ", tone: "busy"});
});
test("words: 작동 방식 말", () => { eq(modeText("NORMAL"), "실행 중"); eq(modeText("TEST"), "시험 모드"); });
test("words: central 상태 말 (네 값, 모르는 값은 원래 값)", () => {
  eq(["CONNECTING", "SYNCING", "RUNNING", "LOST"].map(centralText),
     ["central: 연결 중", "central: 주문판 갱신 중", "central: 실행 중", "central: 연결 안 됨"]);
  eq(centralText("NEW"), "central: NEW");
});
test("words: 이름 없는 상품", () => eq(productName({product_id: 3}), "상품 3"));
test("words: 재고 초과 문구", () => {
  const r = rejectMessage(422, {code: "OUT_OF_STOCK", detail: {items: [{product_id: 1, qty: 5, stock_qty: 2}]}}, {1: "미니멘토스 레인보우"});
  eq(r.action, "lower"); ok(r.text.includes("수량을 줄여 다시 주문해 주세요"));
  ok(r.text.includes("미니멘토스 레인보우") && r.text.includes("2개"), r.text);
});
test("words: 점검 중", () => eq(rejectMessage(503, {code: "MAINTENANCE"}, {}).action, "maintenance"));
test("words: 그 밖 거절은 코드를 보임", () => ok(rejectMessage(404, {code: "UNKNOWN_ACCOUNT"}, {}).text.includes("UNKNOWN_ACCOUNT")));
test("words: 고객 말에 내부 말 없음", () => {
  for (const w of PROGRESS_STEPS) ok(!/장애|보류|일시|마감|결품|배정|운반/.test(w), w);
});

test("words: fault가 없으면 정상으로 본다", () => {
  eq(robotWord({fsm_state: "IDLE"}), {text: "대기", tone: "ok"});
  eq(robotWord({fsm_state: "IDLE", fault: null}), {text: "대기", tone: "ok"});
});

test("words: 명령 거절 사유 말", () => {
  eq(commandRejectText(""), "fleet 연결 안 됨");
  eq(commandRejectText("ORDER_STATE"), "상태가 맞지 않음(ORDER_STATE)");
  eq(commandRejectText("WHATEVER"), "WHATEVER");
  eq(commandText({ phase: "error", reason: "BUSY" }), "보내지 못함: BUSY");
  eq(commandText({ phase: "accepted" }), "fleet이 받음 · 결과 기다림");
});

test("words: 주문 503 SERVICE_PAUSED", () => {
  eq(rejectMessage(503, { code: "SERVICE_PAUSED" }, {}), { text: "운영 준비 중입니다.", action: "paused" });
  eq(noticeText({ kind: "SERVICE_PAUSED", message: "아무 말" }), SERVICE_PAUSED_TEXT);
  eq(RUN_MODE_BUTTON, { RUN: "서비스 정지", PAUSE: "작업 시작" });
  ok(PAUSE_CONFIRM_TEXT.includes("운영 준비 중입니다."));
});

test("words: 보류 사유 말", () => {
  eq(holdReasonText("ARM_FAULT"), "보류 · 팔 장애");
  eq(holdReasonText("ROBOT_FAULT"), "보류 · Pode 장애");
  eq(holdReasonText("FLEET_RESTART"), "보류 · 관제 재시작");
  eq(holdReasonText(null), "보류");
  eq(holdReasonText("X"), "보류");
});

test("words: 알림 코드 말", () => {
  eq(alertCodeText("NEGATIVE_STOCK"), "재고 부족 출고");
  eq(alertCodeText("COMMAND_UNCONFIRMED"), "관리 명령 결과 모름");
  eq(alertCodeText("LOW_STOCK"), "재고 부족 주문 거절");
  eq(alertCodeText("CENTRAL_RESTART"), "central 재시작");
  eq(alertCodeText("WHATEVER"), "WHATEVER");
});
