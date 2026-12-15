// A card-only folder picker. It calls the existing move callback and owns no data.
let activePicker = null;
let sequence = 0;

export function closeFolderPicker(restoreFocus = false) {
  activePicker?.close(restoreFocus);
}

export function createFolderPicker({ folders, value, disabled, label, onChange }, { el, icon, folderAppearance }) {
  const current = folders.find(folder => folder.id === value);
  const appearance = folderAppearance(current);
  const button = el('button', 'card-folder-button');
  button.type = 'button'; button.disabled = disabled; button.value = current ? String(current.id) : '';
  button.dataset.action = 'move'; button.dataset.folderColor = appearance.color;
  button.setAttribute('aria-label', label); button.setAttribute('aria-haspopup', 'listbox');
  button.setAttribute('aria-expanded', 'false');
  button.title = disabled ? '收藏后可选择收藏夹' : `所属收藏夹：${current?.name || '未分类'}`;
  button.append(icon(appearance.icon), el('span', 'card-folder-name', current?.name || '未分类'), icon('chevron'));
  let popup = null, options = [], activeIndex = 0, observer = null;
  const entries = [null, ...folders];

  function close(restoreFocus = true) {
    if (!popup) return;
    document.removeEventListener('pointerdown', outside, true);
    document.removeEventListener('focusin', focusOutside, true);
    document.removeEventListener('scroll', reposition, true);
    window.removeEventListener('resize', reposition);
    observer?.disconnect(); observer = null;
    popup.remove(); popup = null; options = [];
    button.setAttribute('aria-expanded', 'false'); button.removeAttribute('aria-controls');
    if (activePicker?.button === button) activePicker = null;
    if (restoreFocus && button.isConnected) button.focus({ preventScroll: true });
  }
  function outside(event) {
    if (!button.contains(event.target) && !popup?.contains(event.target)) close(false);
  }
  function focusOutside(event) {
    if (!button.contains(event.target) && !popup?.contains(event.target)) close(false);
  }
  function reposition(event) {
    if (!popup) return;
    if (!button.isConnected) { close(false); return; }
    if (event?.type === 'scroll' && popup.contains(event.target)) return;
    const anchor = button.getBoundingClientRect();
    const margin = 8, gap = 6;
    const width = Math.max(0, Math.min(300, window.innerWidth - margin * 2));
    const below = window.innerHeight - anchor.bottom - gap - margin;
    const above = anchor.top - gap - margin;
    const upward = below < 160 && above > below;
    const available = Math.max(0, Math.min(320, upward ? above : below));
    popup.style.width = `${width}px`; popup.style.maxHeight = `${available}px`;
    popup.style.left = `${Math.max(margin, Math.min(anchor.right - width, window.innerWidth - width - margin))}px`;
    const height = Math.min(popup.getBoundingClientRect().height, available);
    popup.style.top = `${Math.max(margin, Math.min(upward ? anchor.top - gap - height : anchor.bottom + gap, window.innerHeight - height - margin))}px`;
  }
  function activate(index) {
    activeIndex = (index + entries.length) % entries.length;
    options.forEach((option, i) => option.classList.toggle('is-active', i === activeIndex));
    popup.setAttribute('aria-activedescendant', options[activeIndex].id);
    options[activeIndex].scrollIntoView({ block: 'nearest' });
  }
  function choose(index) {
    const next = entries[index]?.id ?? null;
    close(true);
    if (next === (current?.id ?? null)) return;
    // Keep the displayed value unchanged until PATCH succeeds and the app redraws.
    onChange(next, button);
  }
  function keydown(event) {
    if (['ArrowDown', 'ArrowUp', 'Home', 'End', 'Enter', ' ', 'Escape'].includes(event.key)) event.preventDefault();
    if (event.key === 'ArrowDown') activate(activeIndex + 1);
    else if (event.key === 'ArrowUp') activate(activeIndex - 1);
    else if (event.key === 'Home') activate(0);
    else if (event.key === 'End') activate(entries.length - 1);
    else if (event.key === 'Enter' || event.key === ' ') choose(activeIndex);
    else if (event.key === 'Escape') { event.stopPropagation(); close(true); }
    else if (event.key === 'Tab') close(true);
  }
  function open() {
    if (button.disabled || popup) return;
    closeFolderPicker(false);
    popup = el('div', 'folder-picker-menu'); popup.id = `folder-picker-${++sequence}`;
    popup.dataset.folderColor = appearance.color; popup.setAttribute('role', 'listbox');
    popup.setAttribute('aria-label', label); popup.tabIndex = -1;
    // Native Popover puts the menu above card stacking; fixed body placement is the fallback.
    if (typeof popup.showPopover === 'function') popup.setAttribute('popover', 'manual');
    options = entries.map((folder, index) => {
      const look = folderAppearance(folder); const option = el('div', 'folder-picker-option');
      option.id = `${popup.id}-${index}`; option.dataset.folderColor = look.color;
      option.setAttribute('role', 'option'); option.setAttribute('aria-selected', String((folder?.id ?? null) === (current?.id ?? null)));
      option.title = folder?.name || '未分类';
      option.append(icon(look.icon), el('span', 'folder-picker-name', option.title), icon('check'));
      option.addEventListener('pointermove', () => activate(index));
      option.addEventListener('click', event => { event.stopPropagation(); choose(index); });
      popup.append(option); return option;
    });
    popup.addEventListener('keydown', keydown);
    document.body.append(popup);
    if (typeof popup.showPopover === 'function') popup.showPopover();
    activePicker = { button, close };
    button.setAttribute('aria-expanded', 'true'); button.setAttribute('aria-controls', popup.id);
    reposition(); popup.focus({ preventScroll: true });
    activate(Math.max(0, entries.findIndex(folder => (folder?.id ?? null) === (current?.id ?? null))));
    document.addEventListener('pointerdown', outside, true);
    document.addEventListener('focusin', focusOutside, true);
    document.addEventListener('scroll', reposition, true);
    window.addEventListener('resize', reposition);
    if (typeof MutationObserver !== 'undefined') {
      observer = new MutationObserver(() => { if (!button.isConnected) close(false); });
      observer.observe(document.body, { childList: true, subtree: true });
    }
  }
  button.addEventListener('click', event => { event.stopPropagation(); if (popup) close(true); else open(); });
  button.addEventListener('keydown', event => {
    if (['ArrowDown', 'ArrowUp', 'Enter', ' '].includes(event.key)) { event.preventDefault(); open(); }
    else if (event.key === 'Escape' && popup) { event.preventDefault(); close(true); }
  });
  return button;
}
