// ---- common/words.js 시험 ----
import { test, eq, ok } from "./harness.js";
import {
  PROGRESS_STEPS, progressIndex, adminColumn, adminStatusText,
  robotWord, productName, rejectMessage, modeText, centralText, commandRejectText, commandText,
  noticeText, SERVICE_PAUSED_TEXT, RUN_MODE_BUTTON, PAUSE_CONFIRM_TEXT,
  holdReasonText, alertCodeText, CONFIRM_TEXT, pauseReasonText, COMMAND_LABEL, MARK_MISSING_LABEL,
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
  eq(commandRejectText(""), "로봇 관제와 연결 안 됨");
  eq(commandRejectText("ORDER_STATE"), "상태가 맞지 않음(ORDER_STATE)");
  eq(commandRejectText("WHATEVER"), "WHATEVER");
  // [다시 투입]이 받는 사유(움직이는 중 · 락 풀림)도 코드만 보이지 않게(12-11)
  eq(commandRejectText("NOT_STOPPED"), "아직 움직이는 중 · 멈춘 뒤 다시 누르세요(NOT_STOPPED)");
  eq(commandRejectText("LOCK_RELEASED"), "락이 풀려 있음 · 락을 건 뒤 다시 누르세요(LOCK_RELEASED)");
  eq(commandText({ phase: "error", reason: "BUSY" }), "보내지 못함: BUSY");
  eq(commandText({ phase: "accepted" }), "로봇 관제가 받음 · 결과 기다림");
});

test("words: 거절 까닭(detail)은 사유 글 뒤에 붙임", () => {
  eq(commandText({ phase: "rejected", reason: "ORDER_STATE", detail: "팔 재시작 뒤 [복구]를 먼저 누르세요" }),
    "거절: 상태가 맞지 않음(ORDER_STATE) · 팔 재시작 뒤 [복구]를 먼저 누르세요");
  eq(commandText({ phase: "rejected", reason: "ORDER_STATE", detail: "" }), "거절: 상태가 맞지 않음(ORDER_STATE)");
  eq(commandText({ phase: "rejected", reason: "ORDER_STATE" }), "거절: 상태가 맞지 않음(ORDER_STATE)");
  eq(commandText({ phase: "done", reason: "", detail: "무엇이든" }), "처리됨");   // 거절일 때만 붙임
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
  eq(alertCodeText("SWAP_FAILED"), "바구니 교환 실패");
  eq(alertCodeText("RECOGNITION_SHORT"), "인식 부족");
  eq(alertCodeText("RECOVERY_BLOCKED"), "관제 재시작 뒤 배정 멈춤");
});
test("words: 일부 출고 강제 처리 확인 창은 0개를 재배정 대기로 알림", () => {
  const t = CONFIRM_TEXT.force_partial;
  ok(t.lines[0].includes("재배정 대기") && !t.lines[0].includes("취소"));
  ok(t.check.includes("바구니") && t.check.includes("쥔 상품"));
});

test("words: pause 사유 글", () => {
  eq(pauseReasonText("RECOGNITION_ERROR"), "인식 오류");
  eq(pauseReasonText("PICK_FAILED"), "집기 실패");
  eq(pauseReasonText("OUT_OF_STOCK"), "결품");
  eq(pauseReasonText("ARM_FAULT"), "팔 장애");
  eq(pauseReasonText("WHATEVER"), "WHATEVER");
  eq(pauseReasonText(null), "");
  eq(pauseReasonText(""), "");
});
test("words: [담기 재개] · [보충 불가] 버튼 글", () => {
  eq(COMMAND_LABEL.resume_fill, "담기 재개");
  eq(MARK_MISSING_LABEL, "보충 불가");
});
test("words: [수동 출고 완료] 창 글", () => {
  eq(COMMAND_LABEL.manual_ship, "수동 출고 완료");
  ok(CONFIRM_TEXT.manual_ship.lines[0].includes("[락 해제]"));
  ok(CONFIRM_TEXT.manual_ship.lines[0].includes("비상정지"));
  eq(CONFIRM_TEXT.manual_ship.check, null);
});

test("words: 바구니 확인 대기", () => {
  eq(robotWord({ fsm_state: "IDLE", fault: "NONE", fault_reason: "BASKET_CHECK" }), { text: "바구니 확인 대기", tone: "bad" });
  eq(robotWord({ fsm_state: "IDLE", fault_reason: "BASKET_CHECK" }), { text: "바구니 확인 대기", tone: "bad" });
  eq(robotWord({ fsm_state: "IDLE", fault: "OUT_OF_SERVICE", fault_reason: "BASKET_CHECK" }), { text: "오류", tone: "bad" });
});
test("words: 새 명령 이름", () => {
  eq(COMMAND_LABEL.force_ship, "강제 출고 처리");
  eq(COMMAND_LABEL.requeue_trip, "접수됨으로 되돌림");
});
