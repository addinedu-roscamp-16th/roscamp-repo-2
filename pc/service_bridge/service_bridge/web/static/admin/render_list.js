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
