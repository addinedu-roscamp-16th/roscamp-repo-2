// ---- 관리자 지도: 좌표 변환 · 위치 믿음 판단 (TT-123, 설계 4-2 · 4-3) ----
import { robotWord, MAP_TEXT } from "../common/words.js";

// 지도 상수는 이 한 곳에만 둔다(브리지 설정으로 바꾸지 않음)
export const MAP = Object.freeze({ w: 228, h: 128, res: 0.01, ox: -0.15, oy: -0.15 });

const EPS = 1e-6;                                   // 부동소수 비교 · 그림 경계 허용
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

// robots 줄 -> 지도에 그릴 표식과 "지도에 없는 Pode" 이름. POD만 보고, 같은 robot_id는 뒤 줄을 쓴다
export function mapView(robots, map = MAP) {
  const last = new Map();
  for (const r of robots) if (r.kind === "POD") last.set(r.robot_id, r);
  const ids = [...last.keys()].sort((a, b) => a.localeCompare(b, undefined, { numeric: true }));
  const markers = [];
  const missing = [];
  for (const id of ids) {
    const r = last.get(id);
    if (notTrusted(r, map)) { missing.push(id); continue; }
    markers.push({
      robotId: id, ...mapPoint(r.x, r.y, r.yaw, map),
      tone: robotWord(r).tone, dim: DIM_FAULTS.includes(r.fault),
    });
  }
  return { markers, missing, empty: ids.length === 0 };
}

// 연결됨이고 이번 연결에서 스냅샷을 받았을 때만 "지금 위치"
export function mapLive({ conn, fresh }) {
  return Boolean(conn && fresh);
}

// ---- 그리기 (설계 4-1 · 4-5) ----
export const MAP_IMAGE = new URL("../img/arena_v7_a1.png", import.meta.url).href;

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

// 처음 한 번: 안내 글을 지우고 골격(상태 줄 · SVG · 안내 줄)을 만듦. <image>는 여기서 한 번만 만든다
function buildFrame(box, view, src) {
  const root = svg("svg", { class: "map-svg", viewBox: `0 0 ${MAP.w} ${MAP.h}`,
    preserveAspectRatio: "xMidYMid meet", role: "img", "aria-label": "Pode 위치 지도" });
  const img = svg("image", { x: 0, y: 0, width: MAP.w, height: MAP.h, href: src });
  img.style.imageRendering = "pixelated";
  root.append(img, svg("g", { class: "map-marks" }));
  box.dataset.image = "loading";
  img.addEventListener("load", () => { if (box.dataset.image === "loading") box.dataset.image = "ok"; });
  img.addEventListener("error", () => {
    box.dataset.image = "error"; box.classList.add("map-img-error");
    drawMap(box, box._mapView, box._mapLive, src);   // 마지막으로 그린 내용으로 상태 줄을 다시 정함
  });
  box.replaceChildren(para("map-status"), root, para("map-missing"));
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

function markOf(m) {
  const g = svg("g", { class: "map-pode" + (m.dim ? " dim" : ""), "data-robot": m.robotId,
    transform: `translate(${m.px},${m.py})` });
  const body = svg("g", { transform: `rotate(${m.deg})`, class: `map-tone-${m.tone}` });
  body.append(svg("circle", { r: 6 }), svg("polygon", { points: "5,-5 12,0 5,5" }));
  const name = svg("text", { class: "map-name", x: 0, y: -10, "text-anchor": "middle" }, m.robotId);
  g.append(body, name);
  const last = m.dim ? svg("text", { class: "map-last", x: 0, y: 17, "text-anchor": "middle" }, MAP_TEXT.last) : null;
  if (last) g.append(last);
  return { g, texts: last ? [name, last] : [name] };
}

// box 안에 지도를 그림. 다시 부르면 표식과 두 줄만 바꿈(<image>는 그대로)
export function drawMap(box, view, live, src = MAP_IMAGE) {
  box._mapView = view; box._mapLive = live;
  if (!box.querySelector(":scope > .map-svg")) buildFrame(box, view, src);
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
  const marks = box.querySelector(".map-marks");
  marks.replaceChildren();
  const placed = view.markers.map(markOf);
  for (const { g } of placed) marks.append(g);
  placed.forEach(({ texts }, i) => { for (const t of texts) keepInside(t, view.markers[i].px, view.markers[i].py); });
}
