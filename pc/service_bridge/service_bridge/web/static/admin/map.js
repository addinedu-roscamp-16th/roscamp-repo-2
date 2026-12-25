// ---- 관리자 지도: 좌표 변환 · 위치 믿음 판단 (TT-123, 설계 4-2 · 4-3) ----
import { robotWord, MAP_TEXT, STATION_TEXT } from "../common/words.js";

// 지도 상수는 이 한 곳에만 둔다(브리지 설정으로 바꾸지 않음)
export const MAP = Object.freeze({ w: 228, h: 128, res: 0.01, ox: -0.15, oy: -0.15 });

const EPS = 1e-6;                                   // 부동소수 비교 · 그림 경계 허용
const PODE_NUMBERS = { pode1: "①", pode2: "②", pode3: "③" };
const DIM_FAULTS = ["ERROR", "COMM_LOST", "RECOVERING"];   // D-1: 고장은 흐리게

// 실제 좌표(m, rad) -> 그림 좌표(px)와 화면 회전(도). 반 픽셀 보정 없음, 화살표 기본은 오른쪽(yaw 0)
export function mapPoint(x, y, yaw, map = MAP) {
  return {
    px: (x - map.ox) / map.res,
    py: map.h - (y - map.oy) / map.res,
    deg: (-yaw * 180) / Math.PI,
  };
}

// 그릴 수 없는 줄이면 true(위치를 믿을 수 없음). 판단 차례는 설계 4-3 그대로
function notTrusted(r, map) {
  if (!r.fsm_state || r.fsm_state === "LOCALIZING") return true;
  if (r.x === 0 && r.y === 0 && r.yaw === 0) return true;
  if (r.fault === "OUT_OF_SERVICE") return true;
  if (![r.x, r.y, r.yaw].every(Number.isFinite)) return true;
  const { px, py } = mapPoint(r.x, r.y, r.yaw, map);
  return px < -EPS || px > map.w + EPS || py < -EPS || py > map.h + EPS;
}

// ---- 배터리 · 충전 자리 표시: 화면 혼자 짐작함 (2026-12-24 사용자 결정) ----
// 왜 화면이 짐작하나:
//   - 주행 관제가 "충전 대상으로 관리 중"을 알려 주는 칸이 없다. RobotStatus에 charging 칸을 더하는 안은
//     7회차 비상정지 토의(12-15, reports/스프린트_7회차/토의_비상정지_설계_2026-12-15.md 131행)에서 5:0으로
//     "넣지 않음"이었고, 12-24에도 contract를 바꾸지 않고 화면만으로 하기로 했다(메시지 타입 변경 · 전체 다시
//     빌드 · 주행 관제 파일 수정을 피함).
//   - 주행 관제의 ROBOT_BATTERY_LOW 사건(WARN)은 브리지까지 오지만 알림 코드(fleet_events.py ALERT_CODES)가
//     아니라 버려지고, 충전 끝 사건 ROBOT_CHARGED는 INFO라 브리지로 오지 않는다. 그래서 화면은 배터리 %와
//     위치만으로 판단한다.
// "충전 자리"는 실제 충전을 뜻하지 않는다. 전류 센서가 없어 충전 중인지 아무도 모른다. 충전 칸에 멈춰 있고
// 배터리가 다 차지 않았다는 뜻일 뿐이다.
//
// ⚠ 반드시 확인: 아래 값은 주행 관제 설정을 손으로 옮겨 적은 것이다. 그쪽이 바뀌면 여기도 같이 고쳐야 한다.
//   - BATTERY_LOW_PCT 20: pc/fleet_core/fleet_core/data/fleet_params_real.yaml battery_low_pct (실물 설정).
//     기능 목록 FLT-03(12-22)에 "판단 내용 35%와 실물 설정 20%가 달라 팀 확인 필요"가 남아 있다. 팀이 값을 정하면 여기도 고친다.
//     기본 fleet_params.yaml은 0(판단 끔)이라 시뮬에서는 주행 관제가 배터리 부족을 따지지 않는데 화면은 20%로 본다.
//   - BATTERY_FULL_PCT 80: 같은 파일 battery_charged_pct (이 값 이상이면 주행 관제가 다시 일을 줌).
//   - CHARGE_BAYS: pc/fleet_core/fleet_core/data/fleet_map_v7.yaml docks P-1 ~ P-3 (at 0.12 · 0.38 · 0.64,
//     칸 안 로봇 중심 y 0.103). 배치(fleet_map_*.yaml)를 바꾸면 이 좌표도 바꿔야 한다.
//   - 주행 관제는 배터리가 낮아도 Pode를 충전 칸으로 보내지 않는다(battery_low_pct 주석 "충전 자리로 보내지는
//     않는다"). 그래서 "배터리 낮음"이 떠도 사람이 충전 칸으로 옮기거나 충전해야 할 수 있다.
// 주행 관제와 어긋나는 점(알고 둠):
//   - 주행 관제는 20% 이하가 되면 80%가 될 때까지 새 일을 주지 않는다(progress.py _note_battery, 이력 기억).
//     화면은 그 기억이 없어, 충전 칸 밖에서 21 ~ 79%면 일을 못 받는 중이어도 "대기"로 보인다.
//   - 시험용 [충전 끝내기](end_charge)로 주행 관제의 충전 관리를 끝내도 화면은 배터리 %만 보므로 표시가 그대로다.
//   - 배터리 0 이하는 주행 관제처럼 판단에서 뺀다(_note_battery의 battery <= 0 → 값 없음으로 봄).
//     Pode는 배터리를 모를 때 -1을 보낸다(pode_fsm node.py UNKNOWN_BATTERY, battery_topic을 정하지 않은 기본값).
const BATTERY_LOW_PCT = 20;
const BATTERY_FULL_PCT = 80;
const CHARGE_BAYS = [[0.12, 0.103], [0.38, 0.103], [0.64, 0.103]];   // 충전 칸 안 로봇 중심(m, map)
const CHARGE_BAY_R = 0.08;   // 칸 중심에서 이 거리(m) 안이면 칸 안으로 봄. 칸 폭 0.24 m의 1/3 정도

function inChargeBay(r) {
  return CHARGE_BAYS.some(([x, y]) => Math.hypot(r.x - x, r.y - y) <= CHARGE_BAY_R);
}

// 차례: 로봇 카드가 빨강(bad)으로 보이는 상태 전부(고장 · 바구니 확인 · 비상정지 · 복구 중 등) > 충전 칸에 멈춤 · 덜 참 > 배터리 낮음 > 주행 > 그 밖의 상태 글
// "충전 칸에 멈춤"은 대기(IDLE) · 도킹됨(DOCKED)일 때만. 도킹 중 · 위치 확인 중 · 기다림은 원래 상태 글을 둔다
const PARKED_STATES = ["IDLE", "DOCKED"];
function markerState(r) {
  const word = robotWord(r);
  if (word.tone === "bad") return word;
  const battery = Number.isFinite(r.battery) && r.battery > 0 ? r.battery : null;   // null(모름) · 0 이하면 배터리 표시를 하지 않음
  if (PARKED_STATES.includes(r.fsm_state) && inChargeBay(r) && battery !== null && battery < BATTERY_FULL_PCT) {
    return { text: "충전 자리", tone: "charge" };
  }
  if (battery !== null && battery <= BATTERY_LOW_PCT) return { text: "배터리 낮음", tone: "warn" };
  if (r.fsm_state === "MOVING") return { text: "주행", tone: "busy" };
  return word;
}

// 팔 이름은 config/robots.yaml 기준. Phody는 두 팔의 상태를 한 상태등에 모은다.
// ⚠ 반드시 확인: config/robots.yaml의 팔 이름(arm_ship · arm_left · arm_right)이나 자리(station)를 바꾸면 여기도 고친다.
//   이름이 어긋나면 그 판은 팔 줄을 찾지 못해 늘 "상태 미확인"으로 보인다.
// 팔 상태 값은 fleet_interfaces/msg/ArmState.msg의 STATE_* 와 같다. 값이 늘면 아래 두 목록에 넣는다(없으면 "상태 미확인").
const STATION_ARMS = { Phony: ["arm_ship"], Phody: ["arm_left", "arm_right"] };
const ARM_MOVING = ["PICKING", "PLACING", "RETRYING", "SWAPPING", "TAKING_FULL", "PUTTING_EMPTY"];
const ARM_WAITING = ["IDLE", "PICK_WAITING", "PLACE_WAITING", "TAKE_WAITING"];

// 위에 있는 상태가 우선한다(키 차례 = 우선순위). 두 팔 중 하나라도 장애가 나면 동작 등보다 먼저 보인다.
// 화면 글은 common/words.js STATION_TEXT. 이 목록은 차례만 정한다.
// 통신 끊김을 비상정지보다 앞에 둔다: 비상정지는 판 전체가 아는 상태지만, 끊긴 팔은 해제 뒤에도 움직일지 알 수 없다.
// Phody 두 팔이 하나는 비상정지 · 하나는 끊김이어도 끊김이 보인다(Playwright 교차 확인 12-24에서 찾음).
const STATION_STATUS = ["fault", "offline", "stopped", "paused", "unknown", "active", "idle"];

function armStatus(robot) {
  if (!robot) return "unknown";
  if (robot.fault === "COMM_LOST") return "offline";
  if (robot.fsm_state === "ESTOP") return "stopped";
  if ((robot.fault && robot.fault !== "NONE") || robot.fsm_state === "ERROR") return "fault";
  if (robot.fsm_state === "PAUSED") return "paused";
  if (ARM_MOVING.includes(robot.fsm_state)) return "active";
  if (ARM_WAITING.includes(robot.fsm_state)) return "idle";
  return "unknown";
}

// 같은 robot_id는 뒤 줄을 쓴다. Pode는 위치 표식, 팔은 고정 영역의 상태등에 쓴다.
export function mapView(robots, map = MAP) {
  const last = new Map();
  const arms = new Map();
  for (const r of robots) {
    if (r.kind === "POD") last.set(r.robot_id, r);
    if (r.kind === "ARM") arms.set(r.robot_id, r);
  }
  const ids = [...last.keys()].sort((a, b) => a.localeCompare(b, undefined, { numeric: true }));
  const markers = [];
  const missing = [];
  for (const id of ids) {
    const r = last.get(id);
    if (notTrusted(r, map)) { missing.push(id); continue; }
    const { text, tone } = markerState(r);
    const number = Object.hasOwn(PODE_NUMBERS, id) ? PODE_NUMBERS[id] : id;
    markers.push({
      robotId: id, label: `${number} ${text}`, ...mapPoint(r.x, r.y, r.yaw, map),
      tone, moving: r.fsm_state === "MOVING" && tone === "busy", dim: DIM_FAULTS.includes(r.fault),
    });
  }
  const stations = Object.fromEntries(Object.entries(STATION_ARMS).map(([name, ids]) => {
    const statuses = ids.map(id => armStatus(arms.get(id)));
    const status = STATION_STATUS.find(status => statuses.includes(status));
    return [name, status];
  }));
  return { markers, missing, stations, empty: ids.length === 0 };
}

// 연결됨이고 이번 연결에서 스냅샷을 받았을 때만 "지금 위치"
export function mapLive({ conn, fresh }) {
  return Boolean(conn && fresh);
}

// ---- 그리기 (설계 4-1 · 4-5) ----
export const MAP_IMAGE = new URL("../img/arena_v7_a1.png", import.meta.url).href;

// 설치된 팔의 여백은 표시 영역에만 더한다. ROS 좌표는 원래 점유 지도 기준이다.
const VIEW = { width: 264, height: 146, top: -18 };
let frameId = 0;
const SVG_NS = "http://www.w3.org/2000/svg";
function svg(tag, attrs = {}, text) {
  const e = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (text != null) e.textContent = text;
  return e;
}
function para(cls) {
  const p = document.createElement("p");
  p.className = cls; p.hidden = true;
  return p;
}

// 하나의 점유 지도에서 상단 면과 아래쪽 두께를 그린다.
function terrain(img) {
  const maskId = `map-occupied-${++frameId}`;
  const filterId = `${maskId}-filter`;
  const filter = svg("filter", { id: filterId, "color-interpolation-filters": "sRGB" });
  const invert = svg("feComponentTransfer");
  invert.append(svg("feFuncR", { type: "discrete", tableValues: "1 0" }),
    svg("feFuncG", { type: "discrete", tableValues: "1 0" }),
    svg("feFuncB", { type: "discrete", tableValues: "1 0" }));
  filter.append(invert);
  img.setAttribute("filter", `url(#${filterId})`);
  const mask = svg("mask", { id: maskId, maskUnits: "userSpaceOnUse",
    x: 0, y: 0, width: MAP.w, height: MAP.h });
  mask.append(img);
  const defs = svg("defs");
  defs.append(filter, mask);
  const rect = (x, y, width, height, cls) => svg("rect", { x, y, width, height, class: cls });
  const layer = (side) => {
    const g = svg("g", { mask: `url(#${maskId})` });
    g.append(rect(0, 0, MAP.w, MAP.h, side ? "map-wall-side" : "map-wall-top"),
      rect(79, 32, 95, 46, side ? "map-shelf-side" : "map-shelf-top"));
    if (side) g.setAttribute("transform", "translate(1 2.4)");
    return g;
  };
  const g = svg("g", { class: "map-terrain" });
  g.append(defs, rect(10, 10, 208, 108, "map-floor"), layer(true), layer(false));
  return g;
}

function cobot(x, y, mirror = false) {
  const g = svg("g", { class: "map-cobot", transform: `translate(${x} ${y}) scale(${mirror ? -1 : 1} 1)` });
  g.append(svg("path", { d: "M-2.8 1.6v2.1q2.8 1.5 5.6 0V1.6 M-2.8 1.6q2.8-1.3 5.6 0-2.8 1.2-5.6 0" }),
    svg("path", { d: "M-.8 1V-2.8L3.5-7.2l3.7 1.5L9-6.6m-1.8.9L9-4.7" }),
    svg("circle", { cx: -.8, cy: -2.8, r: 1.1 }));
  return g;
}

function station(name, x, y, width, height, arms, labelX, labelY) {
  const g = svg("g", { class: "map-station", transform: `translate(${x} ${y})`,
    "data-station": name, role: "img" });
  const lamp = svg("g", { class: "map-beacon", transform: `translate(${width - 4.6} 4.6)`, "aria-hidden": "true" });
  lamp.append(svg("circle", { class: "map-beacon-core", r: 1.8 }),
    svg("circle", { class: "map-beacon-halo", r: 3 }));
  g.append(svg("rect", { class: "map-plaque-side", y: 1.7, width, height, rx: 1.3 }),
    svg("rect", { class: "map-plaque-front", width, height, rx: 1.3 }), ...arms, lamp,
    svg("text", { class: "map-station-name", x: labelX, y: labelY, "text-anchor": "middle" }, name),
    svg("text", { class: "map-station-state", x: labelX, y: labelY + 7.4, "text-anchor": "middle" }));   // 이름(6.8px)의 아래 끝과 겹치지 않는 간격
  return g;
}

// 처음 한 번만 바닥과 팔을 만들고, 다음부터 위치 표식 · 상태등 · 안내를 갱신한다.
function buildFrame(box, src) {
  const root = svg("svg", { class: "map-svg", viewBox: `0 ${VIEW.top} ${VIEW.width} ${VIEW.height}`,
    width: VIEW.width, height: VIEW.height, role: "group", "aria-label": "로봇 운영 지도" });
  root.style.setProperty("--map-width-ratio", VIEW.width / MAP.h);
  const img = svg("image", { x: 0, y: 0, width: MAP.w, height: MAP.h, href: src });
  img.style.imageRendering = "pixelated";
  root.append(terrain(img),
    station("Phony", 16, -13, 52, 18, [cobot(9, 10)], 32, 7),   // 이름 · 상태 두 줄이 들어가는 높이
    station("Phody", 224, 46, 34, 36, [cobot(7, 15), cobot(27, 15, true)], 17, 27),
    svg("g", { class: "map-marks" }));
  box.dataset.image = "loading";
  img.addEventListener("load", () => { if (box.dataset.image === "loading") box.dataset.image = "ok"; });
  img.addEventListener("error", () => {
    box.dataset.image = "error"; box.classList.add("map-img-error");
    drawMap(box, box._mapView, box._mapLive, src);   // 마지막으로 그린 내용으로 상태 줄을 다시 정함
  });
  const viewport = document.createElement("div");
  viewport.className = "map-viewport";
  viewport.append(root);
  box.replaceChildren(para("map-status"), viewport, para("map-missing"));
  box.classList.add("map-on");
}

// 이름 글을 그림 안쪽으로 밀어 넣음(그려진 크기를 잴 수 있을 때만)
function keepInside(t, px, py) {
  let bb;
  try { bb = t.getBBox(); } catch { return; }
  if (!bb.width && !bb.height) return;
  let dx = 0, dy = 0;
  if (px + bb.x < 0) dx = -(px + bb.x);
  else if (px + bb.x + bb.width > MAP.w) dx = MAP.w - (px + bb.x + bb.width);
  if (py + bb.y < 0) dy = -(py + bb.y);
  else if (py + bb.y + bb.height > MAP.h) dy = MAP.h - (py + bb.y + bb.height);
  if (dx) t.setAttribute("x", Number(t.getAttribute("x")) + dx);
  if (dy) t.setAttribute("y", Number(t.getAttribute("y")) + dy);
}

// 이웃한 Pode의 이름표가 겹치면 뒤의 것을 한 줄 위로 올린다(그래도 겹치면 몸체 아래로). 충전 칸 P-1 ~ P-3은
// 26 cm 간격이라 "① 충전 자리" 같은 이름표(약 37 그림 단위)가 늘 겹친다(Playwright 교차 확인 12-24에서 찾음).
// 아래는 벽 · 충전 표시와 겹치므로 마지막 자리다. 옮긴 뒤 그림 밖으로 나가지 않게 keepInside를 다시 부른다.
const NAME_ROWS = [-24, 15.5];   // 기본 자리(-13.5) 다음에 차례로 시험하는 줄. 이름표 상자 높이가 약 10.1이라 한 줄 위는 -24
function boxOf(t, px, py) {
  let bb;
  try { bb = t.getBBox(); } catch { return null; }
  if (!bb.width && !bb.height) return null;
  return { l: px + bb.x, r: px + bb.x + bb.width, t: py + bb.y, b: py + bb.y + bb.height };
}
const hit = (a, b) => a.l < b.r && b.l < a.r && a.t < b.b && b.t < a.b;
function spreadNames(placed, markers) {
  const taken = [];
  const order = markers.map((m, i) => i).sort((a, b) => markers[a].px - markers[b].px);
  for (const i of order) {
    const { name, last } = placed[i];
    const { px, py } = markers[i];
    let box = boxOf(name, px, py);
    for (const row of NAME_ROWS) {
      if (!box || !taken.some(o => hit(o, box))) break;
      name.setAttribute("y", row);
      if (last && row > 0) last.setAttribute("y", row + 7);   // 아래로 내리면 "마지막으로 받은 위치" 글도 그만큼
      keepInside(name, px, py);
      if (last) keepInside(last, px, py);
      box = boxOf(name, px, py);
    }
    if (box) taken.push(box);
  }
}

function markOf(m) {
  const g = svg("g", { class: "map-pode" + (m.dim ? " dim" : ""), "data-robot": m.robotId,
    transform: `translate(${m.px},${m.py})` });
  const body = svg("g", { transform: `rotate(${m.deg})`,
    class: `map-tone-${m.tone}${m.moving ? " map-driving" : ""}`, "aria-hidden": "true" });
  body.append(
    svg("rect", { class: "map-tire", x: -3.8, y: -5.8, width: 6.2, height: 2.6, rx: 1 }),
    svg("rect", { class: "map-tire", x: -3.8, y: 3.2, width: 6.2, height: 2.6, rx: 1 }),
    svg("rect", { class: "map-rover", x: -7, y: -4.7, width: 14, height: 9.4, rx: 2.8 }),
    svg("circle", { class: "map-lidar", cx: -3.6, cy: 0, r: 2.1 }),
    svg("path", { class: "map-sensor", d: "M4.6-2.1v4.2" }),
    svg("path", { class: "map-heading", d: "M9-2.8 11.8 0 9 2.8" }),
  );
  const name = svg("text", { class: "map-name", x: 0, y: -13.5,
    "text-anchor": "middle", "aria-label": `${m.robotId} ${m.label}` }, m.label);
  g.append(body, name);
  if (m.tone === "charge") {
    g.append(svg("path", { class: "map-bolt", d: "M9.1 3.8 5.6 8.6h2.1l-.6 4 4-5.3H8.6z",
      "aria-hidden": "true" }));
  }
  const last = m.dim ? svg("text", { class: "map-last", x: 0, y: 17, "text-anchor": "middle" }, MAP_TEXT.last) : null;
  if (last) g.append(last);
  return { g, name, last, texts: last ? [name, last] : [name] };
}

// box 안에 지도를 그림. 다시 부르면 실시간 상태와 안내를 바꾼다.
export function drawMap(box, view, live, src = MAP_IMAGE) {
  box._mapView = view; box._mapLive = live;
  if (!box.querySelector(":scope > .map-viewport")) buildFrame(box, src);
  const isLive = mapLive(live);
  const imgError = box.dataset.image === "error";
  box.classList.toggle("map-stale", !isLive);
  box.classList.toggle("map-img-error", imgError);
  const status = box.querySelector(":scope > .map-status");
  const text = !isLive ? MAP_TEXT.stale : imgError ? MAP_TEXT.imageError : view.empty ? MAP_TEXT.waiting : "";
  status.textContent = text; status.hidden = !text;
  const miss = box.querySelector(":scope > .map-missing");
  miss.textContent = view.missing.length ? MAP_TEXT.missing(view.missing) : "";
  miss.hidden = !view.missing.length;
  for (const station of box.querySelectorAll(".map-station")) {
    const name = station.dataset.station;
    // 비상정지는 팔 상태 위에 덮되, 오류 · 통신 끊김은 덮지 않는다(STATION_STATUS 차례: 오류 > 통신 끊김 > 비상정지).
    // 비상정지 중에 팔이 고장 나거나 끊기면 해제 전에도 보여야 사람이 해제 뒤 바로 움직일지 판단할 수 있다.
    const armStatusNow = view.stations[name];
    const masked = live.estopActive && !["fault", "offline"].includes(armStatusNow);
    const status = !isLive ? "unknown" : masked ? "stopped" : armStatusNow;
    if (station.dataset.status === status) continue;
    station.dataset.status = status;
    station.setAttribute("aria-label", `${name} · ${STATION_TEXT[status]}`);
    station.querySelector(".map-station-state").textContent = STATION_TEXT[status];
  }
  const marks = box.querySelector(".map-marks");
  marks.replaceChildren();
  const placed = view.markers.map(markOf);
  for (const { g } of placed) marks.append(g);
  placed.forEach(({ texts }, i) => { for (const t of texts) keepInside(t, view.markers[i].px, view.markers[i].py); });
  spreadNames(placed, view.markers);
}
