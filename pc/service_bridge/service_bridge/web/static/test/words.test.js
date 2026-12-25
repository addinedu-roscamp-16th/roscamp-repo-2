// ---- common/words.js 시험 ----
import { test, eq, ok } from "./harness.js";
import {
  PROGRESS_STEPS, progressIndex, adminColumn, adminStatusText,
  robotWord, productName, rejectMessage, modeText, centralText, commandRejectText, commandText,
  noticeText, SERVICE_PAUSED_TEXT, RUN_MODE_BUTTON, PAUSE_CONFIRM_TEXT,
  holdReasonText, alertCodeText, alertBodyText, alertTimeText, CONFIRM_TEXT, pauseReasonText, COMMAND_LABEL, MARK_MISSING_LABEL,
  rejectGuideText, MAP_TEXT, STATION_TEXT,
} from "../common/words.js";
import * as words from "../common/words.js";

test("words: 진행 칸", () => { eq(progressIndex("준비 중"), 2); eq(progressIndex("일부 출고"), null);
  eq(progressIndex("RL 상품 준비 중"), 3); });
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
test("words: 작동 방식 말", () => { eq(modeText("NORMAL"), "정상 운영"); eq(modeText("TEST"), "시험 모드"); });
test("words: central 상태 말 (네 값, 모르는 값은 원래 값)", () => {
  eq(["CONNECTING", "SYNCING", "RUNNING", "LOST"].map(centralText),
     ["주문 처리: 연결 중", "주문 처리: 주문판 갱신 중", "주문 처리: 실행 중", "주문 처리: 연결 안 됨"]);
  eq(centralText("NEW"), "주문 처리: NEW");
  ok(centralText("RUNNING").startsWith("주문 처리: ") && !/central/.test(centralText("RUNNING")));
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
  eq(commandText({ phase: "error", reason: "BAD_REQUEST" }), "보내지 못함: 요청이 맞지 않음(BAD_REQUEST)");   // M10
  eq(commandText({ phase: "error", reason: "NOT_ADMIN" }), "보내지 못함: 관리자 계정이 아님(NOT_ADMIN)");
  eq(commandText({ phase: "error", reason: "500" }), "보내지 못함: 500");
  eq(commandText({ phase: "accepted" }), "로봇 관제가 받음 · 결과 기다림");
});

test("words: 거절 까닭(detail)은 사유 글 뒤에 붙임", () => {
  eq(commandText({ phase: "rejected", reason: "ORDER_STATE", detail: "팔 재시작 뒤 [복구]를 먼저 누르세요" }),
    "거절: 상태가 맞지 않음(ORDER_STATE) · 팔 재시작 뒤 [복구]를 먼저 누르세요");
  eq(commandText({ phase: "rejected", reason: "ORDER_STATE", detail: "" }), "거절: 상태가 맞지 않음(ORDER_STATE)");
  eq(commandText({ phase: "rejected", reason: "ORDER_STATE" }), "거절: 상태가 맞지 않음(ORDER_STATE)");
  eq(commandText({ phase: "done", reason: "", detail: "무엇이든" }), "처리됨");   // 거절일 때만 붙임
});

test("words: 늦음 글은 보내는 중 · 기다리는 중에만 (C-2)", () => {
  eq(words.COMMAND_TEXT.slow, "응답이 늦습니다. 다시 누르지 말고 기다려 주세요");
  eq(commandText({ phase: "sending", slow: true }), words.COMMAND_TEXT.slow);
  eq(commandText({ phase: "waiting", slow: true }), words.COMMAND_TEXT.slow);
  eq(commandText({ phase: "sending", slow: false }), "보내는 중…");
  eq(commandText({ phase: "waiting" }), "보내는 중…");
  eq(commandText({ phase: "accepted", slow: true }), "로봇 관제가 받음 · 결과 기다림");
  eq(commandText({ phase: "done", slow: true }), "처리됨");
  eq(commandText({ phase: "error", reason: "BUSY", slow: true }), "보내지 못함: BUSY");
  eq(commandText({ phase: "rejected", reason: "ORDER_STATE", slow: true }), "거절: 상태가 맞지 않음(ORDER_STATE)");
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
  eq(alertCodeText("CENTRAL_RESTART"), "주문 처리 다시 시작");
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

// 7회차 시험 모드 화면 글: 새 상수는 모두 여기 이름을 올려 검사한다(Ruling F14). 내부 이름 · 전문 용어를 쓰지 않음
const SWITCH_WORDS = ["SWITCH_CONFIRM_TEXT", "SWITCH_CANCEL_CONFIRM_TEXT", "TEST_BANNER_TEXT", "SWITCH_MISSING_TEXT",
  "SWITCH_PHASE_TEXT", "SWITCHING_TEXT", "SWITCH_BUTTON_LABEL", "SWITCH_MODE_NAME", "SWITCH_PHASE_OTHER_TEXT",
  "SWITCH_ERROR_TEXT", "SWITCH_UNAVAILABLE_TEXT", "SWITCH_PANEL_TEXT",
  "SWITCH_CANCEL_BUTTON_LABEL", "SWITCH_CANCEL_ERROR_TEXT",
  "ABORT_BUTTON_LABEL", "ABORT_STATEMENT", "ABORT_STAGES", "ABORT_CHECK_TEXT", "ABORT_DIALOG_TEXT", "ABORT_ERROR_TEXT", "ABORT_REJECT_TEXT",
  // 시험 화면 (TM-13). FORCE_KEYS는 화면 글이 아니라 키 표(서버와 같은 값)라 넣지 않음
  "FORCE_KEY_TEXT", "FORCE_VALUE_TEXT", "TEST_BUTTON_LABEL", "TEST_REJECT_TEXT", "TEST_ROBOT_REASON_TEXT", "TEST_ERROR_TEXT",
  "TEST_FORM_ERROR", "TEST_SCREEN_TEXT"];
function strings(v) {   // 값 안의 글을 모두 모음(표의 키는 내부 이름일 수 있어 값만 봄)
  if (typeof v === "string") return [v];
  if (typeof v === "function") return [];
  if (v && typeof v === "object") return Object.values(v).flatMap(strings);
  return [];
}
test("words: 모드 전환 화면 글에 내부 이름이 없음", () => {
  for (const name of SWITCH_WORDS) {
    ok(Object.hasOwn(words, name), `words.js에 ${name} 없음`);
    const all = strings(words[name]);
    ok(all.length > 0, `${name} 글 없음`);
    for (const t of all) ok(!/fleet|central|bridge|DB/i.test(t), `${name}: ${t}`);
  }
  eq(words.SWITCH_CANCEL_CONFIRM_TEXT, "전환을 그만둡니다. 지금 모드 그대로 멈춤 상태로 남습니다. 확인한 뒤 [작업 시작]을 누르세요.");
  eq(words.SWITCH_PHASE_TEXT, { PAUSING: "멈추는 중", WAITING: "진행 중인 작업이 끝나기를 기다리는 중",
    SWITCHING: "기록을 바꾸는 중", CONFIRMING: "주문 처리와 로봇이 따라오는지 확인하는 중" });
  eq(words.SWITCH_CANCEL_BUTTON_LABEL, "전환 취소");
  eq(words.SWITCH_CANCEL_ERROR_TEXT, { NOT_CANCELLABLE: "이미 기록을 바꾸기 시작해 그만둘 수 없습니다.", NOT_SWITCHING: "그만둘 전환이 없습니다." });
  eq(words.SWITCH_BUTTON_LABEL, { TEST: "시험 모드로", NORMAL: "정상 운영으로" });
});

test("words: [중단] 확인 글", () => {
  eq(words.ABORT_CHECK_TEXT, "팔이 멈추고 작업 구역이 빈 것을 눈으로 확인함");
  eq(words.ABORT_INTRO_TEXT(3), "담은 것 3개는 출고, 0개면 취소");
  ok(!/fleet|central|bridge|DB/i.test(words.ABORT_INTRO_TEXT(0)));
  eq(words.ABORT_REJECT_TEXT.ORDER_STATE, "지금은 중단할 수 없는 상태입니다. 실행 안내의 손 정리를 따르세요");
  eq(words.ABORT_REJECT_TEXT.NOT_FOUND, words.ABORT_REJECT_TEXT.ORDER_STATE);
});

test("words: [중단] 거절 글의 키는 실제로 오는 까닭만", () => {
  // fleet 거절 ORDER_STATE · NOT_FOUND(fleet_core commands.py), 웹 접수 404 UNKNOWN_TRIP. 옛 FORCE_* 키는 오지 않음
  eq(Object.keys(words.ABORT_REJECT_TEXT).sort(), ["NOT_FOUND", "ORDER_STATE", "UNKNOWN_TRIP"]);
  eq(words.ABORT_REJECT_TEXT.UNKNOWN_TRIP, words.ABORT_REJECT_TEXT.ORDER_STATE);
});

test("words: 다음 할 일 표는 사례 파일과 같음", async () => {
  const cases = await (await fetch("./next_step_cases.json")).json();
  ok(Array.isArray(cases), "사례 파일은 목록");
  eq(Object.keys(words.NEXT_STEP_TEXT).sort(), cases.map(c => c.key).sort());
  for (const c of cases) {
    eq(words.NEXT_STEP_TEXT[c.key], c.text, c.key);
    ok(/^pc\/[\w/.]+\.py:\d+$/.test(c.source), `${c.key} 근거: ${c.source}`);
  }
});

test("words: 다음 할 일 표에 원인이 여럿인 까닭 · 내부 말 없음", () => {
  for (const k of Object.keys(words.NEXT_STEP_TEXT)) {
    ok(/^[a-z_]+:[A-Z_]+$/.test(k), `키 모양: ${k}`);
    ok(!/:(ORDER_STATE|NOT_READY|INVALID_REQUEST)$/.test(k), `원인이 여럿인 까닭: ${k}`);
  }
  for (const t of Object.values(words.NEXT_STEP_TEXT)) ok(!/fleet|central|DB|[A-Z_]{4,}/.test(t), t);
  // 표에 없는 짝은 할 일 없음 · 거절 글은 그대로
  eq(words.nextStepText("reinstate", "ORDER_STATE"), null);
  eq(words.nextStepText("reinstate", ""), null);
  eq(commandText({ phase: "rejected", command: "reinstate", reason: "ORDER_STATE", detail: "x" }), "거절: 상태가 맞지 않음(ORDER_STATE) · x");
});

// 거절 안내 (B-07 설계 4-1 · 4-2). 사례 파일의 fleet 문장 조각은 tests/service_bridge/unit/test_reject_guide_source.py가 소스와 대조
test("words: 거절 안내 — 사례마다 글 전체", async () => {
  const cases = await (await fetch("./reject_guide_cases.json")).json();
  ok(cases.length >= 20, "사례 수");
  for (const c of cases) for (const cmd of c.commands)
    eq(commandText({ command: cmd, phase: "rejected", reason: c.reason, detail: c.sample }), c.expected, `${cmd} ${c.match}`);
});
test("words: 거절 안내 — 표와 사례 파일이 서로 빠짐없이 맞음", async () => {
  const cases = await (await fetch("./reject_guide_cases.json")).json();
  const key = (reason, match) => JSON.stringify([reason, match]);
  const caseCmds = new Map();
  for (const c of cases) {
    const k = key(c.reason, c.match);
    caseCmds.set(k, new Set([...(caseCmds.get(k) || []), ...c.commands]));
  }
  const rowCmds = new Map(words.REJECT_GUIDE.map(r => [key(r.reason, r.match), new Set(r.commands)]));
  eq([...rowCmds.keys()].sort(), [...caseCmds.keys()].sort());          // 표 줄마다 사례가 있고, 사례마다 표 줄이 있음
  for (const [k, cmds] of rowCmds) eq([...cmds].sort(), [...caseCmds.get(k)].sort(), k);   // 명령도 합집합이 같음
});
test("words: 거절 안내 — 맞지 않으면 지금 그대로", () => {
  eq(commandText({ command: "reinstate", phase: "rejected", reason: "NOT_READY", detail: "something new" }),
     "거절: 준비 안 됨(NOT_READY) · something new");                        // 원문 유지
  eq(commandText({ command: "reinstate", phase: "rejected", reason: "NOT_READY", detail: "" }),
     "거절: 준비 안 됨(NOT_READY)");                                          // 빈 문장: 지금 글
  eq(commandText({ command: "force_partial", phase: "rejected", reason: "ORDER_STATE", detail: "T-1: 담은 것이 없음" }),
     "거절: 상태가 맞지 않음(ORDER_STATE) · T-1: 담은 것이 없음");             // 한국어 그대로
  eq(rejectGuideText("confirm_clear", "NOT_READY", "pode1 is not on the map yet, wait until it reports"), null);  // 명령이 다름
  eq(rejectGuideText("reinstate", "ORDER_STATE", "pode1 is not on the map yet, wait until it reports"), null);   // 코드가 다름
  eq(rejectGuideText("reinstate", "NOT_READY", undefined), null);                                                // 문장 없음
  eq(rejectGuideText("confirm_clear", "NOT_STOPPED", "it may still be driving to the end of its base"),
     "아직 움직이고 있을 수 있습니다. 잠시 뒤 다시 누르세요.");                  // 초를 못 꺼냄
  eq(rejectGuideText("confirm_clear", "NOT_STOPPED", "pode1: it may still be driving to the end of its base for 0 s"),
     "아직 움직이고 있을 수 있습니다. 잠시 뒤 다시 누르세요.");                  // 0초는 "잠시 뒤"
  eq(commandText({ command: "reinstate", phase: "rejected", reason: "NOT_STOPPED", detail: "pode1 is moving" }),
     "거절: " + commandRejectText("NOT_STOPPED"));                            // 코드 글만
  eq(commandText({ command: "reinstate", phase: "rejected", reason: "LOCK_RELEASED", detail: "pode1 has its lock released, lock it first" }),
     "거절: " + commandRejectText("LOCK_RELEASED"));
  // 좁은 조각이 먼저: 다시 투입 ORDER_STATE의 "bound, clear it first"는 NOT_READY ", clear it first"와 섞이지 않음
  eq(rejectGuideText("reinstate", "NOT_READY", "pode1 is ERROR, clear it first"),
     "로봇 장애가 남아 있습니다. 현장에서 로봇 상태를 확인하고 [운행 복귀 확인]을 먼저 하세요.");
  // 안내 글에 영어 · 내부 이름 없음
  for (const row of words.REJECT_GUIDE) {
    const t = typeof row.text === "function" ? row.text("for 3 s") : row.text;
    ok(!/[A-Za-z]/.test(t.replaceAll("Pode", "")), t);   // 로봇 이름 Pode만 화면 말
  }
});

test("words: 시험 화면 글 (TM-13)", () => {
  eq(words.FORCE_KEY_TEXT, { nav_fail: "이동 실패 {n}회", ERROR: "고장", PAUSED: "일시 정지", hide_kind: "상품 숨기기", swap_fail: "교환 실패" });
  eq(Object.values(words.TEST_BUTTON_LABEL), ["조건 넣기", "상태 넣기", "강제 해제", "충전 끝내기"]);
  eq(Object.keys(words.TEST_BUTTON_LABEL), ["CONDITION", "STATE", "CLEAR", "CHARGE_END"]);
  eq(words.TEST_REJECT_TEXT.NOT_TEST_MODE, "로봇이 아직 시험 모드로 바뀌지 않았습니다");
  eq(words.TEST_REJECT_TEXT.ROBOT_REJECTED("받지 않는 키나 값"), "로봇이 거절했습니다: 받지 않는 키나 값");
  ok(!/fleet|central|bridge|DB/i.test(words.TEST_REJECT_TEXT.ROBOT_REJECTED("")));
  // 키 화면 말: n이 있으면 채우고, 없으면(로봇 forced 칸은 키만 옴) 횟수를 뺌. 모르는 키는 날 이름 대신 묶음 말
  eq(words.forceKeyText("nav_fail", "3"), "이동 실패 3회");
  eq(words.forceKeyText("nav_fail"), "이동 실패");
  eq(words.forceKeyText("ERROR"), "고장");
  eq(words.forceKeyText("battery"), words.TEST_SCREEN_TEXT.otherKey);
  // 키 표의 one_of 값마다 화면 말이 있음. hide_kind는 상품 목록의 이름을 씀(없으면 코드 그대로)
  for (const row of words.FORCE_KEYS.filter(r => r.rule.startsWith("one_of:") && r.key !== "hide_kind")) {
    for (const v of row.rule.slice("one_of:".length).split(",")) ok(Object.hasOwn(words.FORCE_VALUE_TEXT[row.key] || {}, v), `${row.key}=${v}`);
  }
  ok(!Object.hasOwn(words.FORCE_VALUE_TEXT, "hide_kind"));
  eq(words.forceValueText("hide_kind", "choco_ball", [{ kind: "choco_ball", name: "M&M's" }]), "M&M's");
  eq(words.forceValueText("hide_kind", "choco_ball", []), "choco_ball");
  eq(words.forceValueText("swap_fail", "TAKE_FULL", []), "찬 바구니 빼기");
  // 키 표의 키마다 화면 말이 있음
  for (const row of words.FORCE_KEYS) ok(Object.hasOwn(words.FORCE_KEY_TEXT, row.key), row.key);
});

test("words: zoneText", () => {
  eq(words.zoneText(["HALL", "WORK_DOCK"]), "복도(HALL) · 작업대 도크(WORK_DOCK)");
  eq(words.zoneText(["J_E"]), "급행 동쪽 입구(J_E)");
  eq(words.zoneText(["X1"]), "X1");
});
test("words: parseHolds", () => {
  eq(words.parseHolds("a; holds ['HALL', \"WORK_DOCK\"]"), ["HALL", "WORK_DOCK"]);
  eq(words.parseHolds("a; holds []"), []);
  eq(words.parseHolds("a; holds ['hall']"), null);
  eq(words.parseHolds("a; holds ['HALL'] x"), null);
  eq(words.parseHolds("no holds here"), null);
  eq(words.parseHolds(null), null);
  // 서버 규칙(코드 32자까지 · 8개까지)과 같게: 넘으면 읽지 않음 (M2)
  const code32 = "A" + "B".repeat(31);
  eq(words.parseHolds(`x; holds ['${code32}']`), [code32]);
  eq(words.parseHolds(`x; holds ['${code32}C']`), null);
  const ids = (n) => Array.from({ length: n }, (_, i) => `Z${i + 1}`);
  const holds = (n) => `x; holds [${ids(n).map(z => `'${z}'`).join(", ")}]`;
  eq(words.parseHolds(holds(8)), ids(8));
  eq(words.parseHolds(holds(9)), null);
});

test("words: 알림 본문 - 격리", () => {
  const a = { code: "ROBOT_ISOLATED", robot_id: "pode1", message: "ROBOT_ERROR (FORCED ); holds ['HALL']" };
  eq(alertBodyText(a), "pode1 · 멈춰 운행에서 빠졌습니다. 쥔 구역: 복도(HALL). 처리: 현장 확인 → 카드 [운행 복귀 확인] → [다시 투입]. 카드에 두 버튼이 없으면 이미 처리된 것입니다. (시험 강제 입력)");
  eq(alertBodyText({ ...a, message: "ROBOT_ERROR; holds [oops" }), "pode1 · 멈춰 운행에서 빠졌습니다. 처리: 현장 확인 → 카드 [운행 복귀 확인] → [다시 투입]. 카드에 두 버튼이 없으면 이미 처리된 것입니다.");
  eq(alertBodyText({ ...a, robot_id: null }), "멈춰 운행에서 빠졌습니다. 쥔 구역: 복도(HALL). 처리: 현장 확인 → 카드 [운행 복귀 확인] → [다시 투입]. 카드에 두 버튼이 없으면 이미 처리된 것입니다. (시험 강제 입력)");
});
test("words: 알림 본문 - 강제 입력은 구역을 못 읽어도 표시", () => {
  const a = { code: "ROBOT_ISOLATED", robot_id: "pode1", message: "ROBOT_ERROR (FORCED); holds [oops" };
  eq(alertBodyText(a), "pode1 · 멈춰 운행에서 빠졌습니다. 처리: 현장 확인 → 카드 [운행 복귀 확인] → [다시 투입]. 카드에 두 버튼이 없으면 이미 처리된 것입니다. (시험 강제 입력)");
});
test("words: 알림 본문 - 늦은 명령 결과 · 모르는 코드", () => {
  eq(alertBodyText({ code: "LATE_COMMAND_RESULT", robot_id: "pode1", message: "x" }), "pode1에 보낸 관리 명령의 결과가 늦게 왔습니다. 카드 상태가 맞으면 따로 할 일은 없습니다.");
  eq(alertBodyText({ code: "LATE_COMMAND_RESULT", robot_id: null, message: "x" }), "관리 명령의 결과가 늦게 왔습니다. 카드 상태가 맞으면 따로 할 일은 없습니다.");
  eq(alertBodyText({ code: "NEW_THING", robot_id: "pode2", message: "x" }), "pode2 · " + alertCodeText("NEW_THING"));
  eq(alertBodyText({ code: "NEW_THING", robot_id: null, message: "x" }), alertCodeText("NEW_THING"));
});
test("words: 알림 본문 - 나머지 코드는 화면 말", () => {
  const codes = Object.keys(words.ALERT_CODE_TEXT).filter(c => c !== "ROBOT_ISOLATED" && c !== "LATE_COMMAND_RESULT");
  eq(codes.length, 17);
  for (const code of codes) for (const robot_id of ["pode1", null]) {
    const t = alertBodyText({ code, robot_id, message: "RAW_MESSAGE_X", product_id: 3, order_id: "O-1" }, [{ product_id: 3, name: "사과" }]);
    ok(t.length > 0, code);
    ok(t !== "RAW_MESSAGE_X", code);
    ok(!/[A-Z]{3,}_[A-Z]/.test(t), code + ": " + t);
    ok(!/fleet|central|bridge|DB|undefined|null/.test(t), code + ": " + t);
  }
  ok(alertBodyText({ code: "LOW_STOCK", product_id: 3, message: "" }, [{ product_id: 3, name: "사과" }]).includes("사과"));
  ok(alertBodyText({ code: "LOW_STOCK", product_id: 3, message: "" }).includes("상품 3"));
  // M6: 상품을 모르면 "상품의"를 빼고 / M1: 로봇 이름 뒤에 조사를 붙이지 않음 / M4 · M5 · I2: 사실 · 버튼 이름 · 닫기 없음
  eq(alertBodyText({ code: "NEGATIVE_STOCK", product_id: null, message: "" }), "출고로 재고가 0 아래로 내려갔습니다. 실제 재고를 세어 [반출]이나 실사로 맞추세요.");
  eq(alertBodyText({ code: "LOW_STOCK", product_id: null, message: "" }), "재고가 모자라 주문을 받지 못했습니다. 재고를 채우거나 실제 재고를 확인하세요.");
  eq(alertBodyText({ code: "SWAP_FAILED", robot_id: "pode1", message: "" }), "pode1 · 바구니 교환에 실패했습니다. 바구니와 팔 상태를 현장에서 확인하세요.");
  ok(alertBodyText({ code: "FILL_FAILED", robot_id: "pode1", message: "" }).includes("[담기 재개]"));
  ok(alertBodyText({ code: "DISPATCH_STALLED", robot_id: null, message: "" }).includes("주문 처리 프로그램에 넘기지 못하고"));
  ok(!alertBodyText({ code: "DISPATCH_STALLED", robot_id: null, message: "" }).includes("접수됨으로"));
  for (const code of Object.keys(words.ALERT_CODE_TEXT)) {
    const t = alertBodyText({ code, robot_id: "pode1", product_id: 3, message: "x; holds ['HALL']" }, [{ product_id: 3, name: "사과" }]);
    ok(!/닫아도|닫으면/.test(t), code + ": " + t);
    ok(!/pode1[가는을를이은]\s/.test(t), code + ": " + t);
  }
});
test("words: 알림 시각", () => {
  const at = new Date(2026, 11, 16, 19, 24, 12);
  eq(alertTimeText(at.toISOString(), new Date(2026, 11, 16, 20, 0, 0)), "19:24:12");
  eq(alertTimeText(at.toISOString(), new Date(2026, 11, 17, 8, 0, 0)), "12-16 19:24");
  eq(alertTimeText(new Date(2026, 11, 15, 9, 5, 0).toISOString(), new Date(2026, 11, 16, 20, 0, 0)), "12-15 09:05");
  eq(alertTimeText("어제쯤", new Date()), "어제쯤");
});

test("words: 재고 반출 창 글에 DB 없음", () => {
  eq(words.OUTBOUND_TEXT.cols[1], "재고");
  const strs = [];
  const walk = (v) => { if (typeof v === "string") strs.push(v); else if (Array.isArray(v)) v.forEach(walk); else if (v && typeof v === "object") Object.values(v).forEach(walk); };
  walk(words.OUTBOUND_TEXT); walk(words.MARK_MISSING_TEXT);
  for (const t of strs) ok(!/DB/.test(t), t);
});

test("words: 비상정지 거절 글에 코드 · 원문이 붙지 않음", () => {
  eq(words.commandText({ phase: "rejected", reason: "ESTOP", detail: "estop active" }), "거절: 비상정지 중 · 해제 뒤 다시 누르세요");
  ok(words.commandText({ phase: "rejected", reason: "ORDER_STATE", detail: "" }).includes("(ORDER_STATE)"));   // 다른 사유는 지금 그대로
});

test("words: 비상정지 화면 글에 내부 이름이 없음", () => {
  const all = strings(words.ESTOP_TEXT);
  ok(all.length > 20);
  for (const t of all) ok(!/fleet|central|bridge|DB|ESTOP|HELD|PAUSE|UUID|브리지/i.test(t), t);
  eq(words.HOLD_REASON_TEXT.ESTOP, "비상정지");
  eq(words.FSM_TEXT.ESTOP, { text: "비상정지", tone: "bad" });
  eq(words.holdReasonText("ESTOP"), "보류 · 비상정지");
});

test("words: 재고 이력 글에 DB · central 없음", () => {
  const strs = [];
  const walk = (v) => { if (typeof v === "string") strs.push(v); else if (v && typeof v === "object") Object.values(v).forEach(walk); };
  walk(words.LEDGER_TYPE_TEXT); walk(words.LEDGER_REASON_TEXT); walk(words.LEDGER_TEXT);
  ok(strs.length > 20);
  for (const t of strs) ok(!/DB|central/.test(t), t);
});

test("words: [RL 바구니 준비] · RL 확인 창 글에 내부 이름 없음", () => {
  eq(COMMAND_LABEL.rl_basket_ready, "RL 바구니 준비");
  eq(words.PAUSE_HEAD_TEXT.rl, "담기 일시 중지 · RL 적재대");
  eq(words.RL_RECOVER_LINE, "팔이 HOME 밖에 있으면 먼저 팔이 멈췄는지와 주변을 확인하고, 팔을 HOME으로 옮겨 확인합니다.");
  for (const k of ["rl_basket_ready", "rl_requeue_trip", "rl_resume_fill", "rl_mark_missing"]) {
    const c = CONFIRM_TEXT[k];
    ok(c && c.lines.length === 3 && c.check, k);
    const all = [...c.lines, c.check, COMMAND_LABEL.rl_basket_ready, words.PAUSE_HEAD_TEXT.rl].join(" ");
    for (const bad of ["fleet", "arm_ship", "box_blue", "HOME_PENDING", "arm_home"]) ok(!all.includes(bad), `${k}: ${bad}`);
  }
  for (const k of ["rl_requeue_trip", "rl_resume_fill", "rl_mark_missing"]) eq(CONFIRM_TEXT[k].lines[1], words.RL_RECOVER_LINE);
});

test("words: 지도 글", () => {
  eq(MAP_TEXT.missing(["pode1", "pode3"]), "지도에 없는 Pode: pode1, pode3 (위치 모름)");
});

test("words: 출고 팔 · 운반 건이 있는 알림은 고래밥 복구 순서로 안내", () => {
  const rl = { robot_id: "arm_ship", trip_id: "T-5" };
  eq(alertBodyText({ ...rl, code: "ARM_ERROR" }),
    "출고 팔이 HOME 밖에 멈췄을 수 있습니다. 팔과 고래밥 상자 · 바구니를 확인해 정리하고 팔을 HOME으로 옮긴 뒤 [RL 바구니 준비]를 누르세요.");
  eq(alertBodyText({ ...rl, code: "FILL_FAILED" }),
    "출고 팔이 고래밥을 싣지 못했습니다. 팔과 상자를 확인한 뒤 [접수됨으로 되돌림]으로 다시 받으세요.");
  // 운반 건이 없는 출고 팔 알림(일반 운영의 교환 고장)과 Pode의 담기 실패는 지금 글 그대로
  eq(alertBodyText({ robot_id: "arm_ship", trip_id: null, code: "ARM_ERROR" }),
    "arm_ship의 팔에 고장이 났습니다. 팔을 점검하고 처리를 마친 뒤 [장애 처리 완료]를 누르세요.");
  eq(alertBodyText({ robot_id: "pode1", trip_id: "T-1", code: "FILL_FAILED" }),
    "pode1 · 상품 담기에 실패했습니다. 팔과 바구니를 확인한 뒤 [담기 재개]를 누르세요.");
});
test("words: 시간 한도 중 [강제 종료] 거절 안내", () => {
  eq(rejectGuideText("abort_trip", "ORDER_STATE", "T-5: timed out, waiting for the arm answer"),
    "팔 답을 기다리는 중입니다. 잠시 뒤 보류로 바뀌면 [접수됨으로 되돌림]으로 처리하세요.");
});

test("words: 팔 PAUSED는 팔 확인 필요(주의), 지도 상태등과 같은 말", () => {
  eq(robotWord({ fsm_state: "PAUSED", fault: "NONE" }), { text: "팔 확인 필요", tone: "warn" });
  eq(STATION_TEXT.paused, "팔 확인 필요");
  eq(STATION_TEXT.fault, robotWord({ fsm_state: "IDLE", fault: "ERROR" }).text);
});

test("words: 팔 상태(ArmState)는 모두 화면 말, 영문 코드가 그대로 보이지 않음", () => {
  const ARM_STATES = ["IDLE", "PICK_WAITING", "PICKING", "PLACE_WAITING", "PLACING", "RETRYING", "PAUSED",
    "SWAPPING", "TAKE_WAITING", "TAKING_FULL", "PUTTING_EMPTY", "ERROR", "ESTOP"];   // ArmState.msg STATE_*
  for (const st of ARM_STATES) {
    const w = robotWord({ fsm_state: st, fault: "NONE", kind: "ARM" });
    ok(w.text !== st && !/[A-Z_]{3,}/.test(w.text), `${st} → ${w.text}`);
  }
  eq(robotWord({ fsm_state: "TAKING_FULL", fault: "NONE" }).text, "찬 바구니 꺼내는 중");
});

test("words: 재고 표 · 입고 · 반출 글에 내부 이름이 없음", () => {
  const all = strings([words.STOCK_TABLE_TEXT, words.INBOUND_TEXT, words.INBOUND_REASONS.map(r => r.label),
    words.OUTBOUND_TEXT, words.OUTBOUND_REASONS.map(r => r.label), words.INBOUND_ERROR_TEXT, words.NOT_CORRECTABLE_TEXT]);
  all.push(words.INBOUND_TEXT.done(3), words.inboundErrorText(0, null), words.inboundErrorText(503, { code: "BUSY" }), words.inboundErrorText(500, null));
  ok(all.length > 30);
  for (const t of all) ok(!/fleet|central|bridge|DB|UUID|API|브리지|[A-Z]{2,}_|INBOUND|CLOSING/.test(t), t);
});

test("words: [복구] 기다림 알림 글 · 버튼 이름 (TT-124 설계 5-6 K-1)", () => {
  const t = alertBodyText({ code: "ARM_RESTARTED", robot_id: "arm_left", message: "x" });
  ok(t.startsWith("arm_left · 팔 앱이 담는 도중 다시 켜져"), t);
  ok(t.includes("[복구]") && t.includes("팔 앱 로그"), t);
  eq(words.COMMAND_LABEL.resume_arm, "복구");
  eq(alertCodeText("ARM_RESTARTED"), "팔 다시 켜짐 · 복구 기다림");
});
