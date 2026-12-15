import { el } from './components.js';

// Server casefold is authoritative; common Latin folds keep editor toggles stable.
export const tagKey = value => String(value).trim().toLowerCase().replaceAll('ß', 'ss').replaceAll('ς', 'σ');
export function parseTags(value) {
  const seen = new Set();
  return String(value).split(/[,，]/).map(tag => tag.trim()).filter(tag => {
    const key = tagKey(tag);
    if (!key || seen.has(key)) return false;
    seen.add(key); return true;
  });
}
export function toggleTag(value, name) {
  const tags = parseTags(value); const key = tagKey(name);
  return (tags.some(tag => tagKey(tag) === key) ? tags.filter(tag => tagKey(tag) !== key) : [...tags, name]).join('，');
}
export function renderTagSuggestions(container, catalog, input, onChange = () => {}) {
  const selected = new Set(parseTags(input.value).map(tagKey));
  const focusedTag = document.activeElement?.dataset.tag;
  container.replaceChildren();
  if (!catalog.length) { container.append(el('span', 'tag-suggestion-empty', '输入自己的标签，保存后可在其他收藏中复用。')); return; }
  catalog.forEach(({ name, count }) => {
    const button = el('button', 'tag tag-suggestion', name); button.type = 'button'; button.dataset.tag = name;
    button.setAttribute('aria-pressed', String(selected.has(tagKey(name))));
    button.title = `${count || 0} 条收藏使用；点击添加或移除当前标签`;
    button.addEventListener('click', () => {
      input.value = toggleTag(input.value, name);
      renderTagSuggestions(container, catalog, input, onChange); onChange();
    });
    container.append(button);
  });
  if (focusedTag) [...container.children].find(button => button.dataset.tag === focusedTag)?.focus({ preventScroll: true });
}