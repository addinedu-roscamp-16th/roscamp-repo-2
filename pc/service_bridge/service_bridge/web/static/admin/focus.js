// ---- 옮겨 간 대상 카드의 강조 · 안내 (TT-124). 시계 · 타이머는 부르는 쪽이 넣음 ----
const FLASH = "focus-flash";
let flash = null;          // {root, key, until}: 다시 그려도 끝 시각까지 강조를 잇기 위해 기억
const misses = new WeakMap();   // 안내 칸 → 비우는 타이머

const cardOf = (root, key) => root.querySelector(`[data-focus-key="${CSS.escape(key)}"]`);

// 지금 그 키의 요소에만 강조를 둠. 끝 시각이 지났으면 모두 떼고 잊음
export function keepFlash(now) {
  if (!flash) return;
  const card = now < flash.until ? cardOf(flash.root, flash.key) : null;
  for (const e of flash.root.querySelectorAll("." + FLASH)) if (e !== card) e.classList.remove(FLASH);
  card?.classList.add(FLASH);
  if (now >= flash.until) flash = null;
}

export function flashFocus(root, key, { now, ms = 3000 }) {
  const card = cardOf(root, key);
  if (!card) return false;
  if (flash) for (const e of flash.root.querySelectorAll("." + FLASH)) e.classList.remove(FLASH);
  flash = { root, key, until: now + ms };
  card.scrollIntoView({ block: "center" });
  card.setAttribute("tabindex", "-1");
  card.focus({ preventScroll: true });
  card.classList.add(FLASH);
  return true;
}

export function showMiss(el, text, { setTimer = setTimeout, ms = 5000 } = {}) {
  clearTimeout(misses.get(el));
  el.textContent = text;
  misses.set(el, setTimer(() => { el.textContent = ""; }, ms));
}
