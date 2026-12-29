// 앞 행이 사라지면 먼저 제거해 뒤에 남은 버튼의 누름과 초점을 보존한다.
export function syncKeyedChildren(parent, rows, keyOf, createRow, updateRow) {
  const existing = new Map([...parent.children].map(el => [el.dataset.renderKey, el]));
  const keys = new Set(rows.map(keyOf));
  for (const [key, el] of existing) if (!keys.has(key)) el.remove();
  let next = parent.firstElementChild;
  for (const row of rows) {
    const key = keyOf(row);
    const el = existing.get(key) || createRow(row);
    if (!existing.has(key)) el.dataset.renderKey = key;
    updateRow(el, row);
    if (el !== next) parent.insertBefore(el, next);
    next = el.nextElementSibling;
  }
}

export function syncActionButtons(parent, buttons, enabled, onAction) {
  syncKeyedChildren(parent, buttons, b => b.command ? `${b.command}:${b.kind}` : b.kind, () => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "cmd-btn";
    return button;
  }, (button, b) => {
    if (button.textContent !== b.label) button.textContent = b.label;
    button.disabled = !enabled || !!b.disabled;
    button.onclick = () => onAction(b);
  });
}

// 현황 알림 목록: 키(알림 번호)로 그려 갱신 뒤에도 같은 버튼이 남음. 버튼은 alertItems의 targets
export function syncAlerts(parent, items, emptyText, onGo) {
  syncKeyedChildren(parent, items.length ? items : [null], a => a ? String(a.alertId) : "none", a => {
    const e = document.createElement(a ? "div" : "p");
    if (!a) { e.className = "none"; return e; }
    for (const cls of ["a-title", "a-text", "a-raw", "a-at", "a-btns"]) {
      e.appendChild(document.createElement("div")).className = cls;
    }
    return e;
  }, (e, a) => {
    if (!a) { e.textContent = emptyText; return; }
    e.className = "alert " + a.tone;
    const [title, text, raw, at, btns] = e.children;
    title.textContent = a.title;
    text.textContent = a.text;
    raw.textContent = raw.title = a.raw;
    at.textContent = a.at;
    syncKeyedChildren(btns, a.targets, t => `${t.kind}:${t.id}`, () => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "go-btn";
      return button;
    }, (button, t) => {
      if (button.textContent !== t.label) button.textContent = t.label;
      button.onclick = () => onGo(t.kind, t.id);
    });
  });
}
