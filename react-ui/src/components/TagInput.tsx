import { Action } from './HaloControls';
import { HaloInput } from './ui/halo-input';
import { useId, useState } from 'react';

export function TagInput({ value, onChange, suggestions, disabled = false }: {
  value: string[]; onChange: (tags: string[]) => void;
  suggestions: { name: string; count: number }[]; disabled?: boolean;
}) {
  const [draft, setDraft] = useState('');
  const id = useId();
  const key = (tag: string) => tag.trim().toLocaleLowerCase();
  const add = (text: string) => {
    const result = [...value];
    for (const tag of text.split(/[,，\n]/).map(item => item.trim()).filter(Boolean)) {
      if (tag.length <= 50 && result.length < 30 && !result.some(item => key(item) === key(tag))) result.push(tag);
    }
    onChange(result); setDraft('');
  };
  const available = suggestions.filter(tag => !value.some(item => key(item) === key(tag.name)) && key(tag.name).includes(key(draft))).slice(0, 12);
  return <div className="ft-tag-input">
    <label htmlFor={id}>标签 <span className="muted">{value.length}/30</span></label>
    <div className="ft-tag-editor">
      {value.map(tag => <Action type="button" className="ft-tag" key={tag} disabled={disabled} aria-label={`移除标签 ${tag}`} onClick={() => onChange(value.filter(item => item !== tag))}>{tag}<span aria-hidden="true"> ×</span></Action>)}
      <HaloInput id={id} value={draft} maxLength={50} disabled={disabled} placeholder="输入标签，按 Enter 添加" onChange={event => setDraft(event.target.value)}
        onBlur={() => { if (draft.trim()) add(draft); }} onKeyDown={event => {
          if (event.nativeEvent.isComposing) return;
          if (event.key === 'Enter' || event.key === ',' || event.key === '，') { event.preventDefault(); add(draft); }
          if (event.key === 'Backspace' && !draft && value.length) onChange(value.slice(0, -1));
        }} />
    </div>
    <p className="field-hint">最多 30 个标签，每个 50 字。历史标签会保留，即使当前使用次数为 0。</p>
    {available.length > 0 && <div className="ft-tag-suggestions" aria-label="历史标签快捷添加">{available.map(tag => <Action type="button" key={tag.name} disabled={disabled || value.length >= 30} onMouseDown={event => event.preventDefault()} onClick={() => add(tag.name)}>+ {tag.name} <small>{tag.count}</small></Action>)}</div>}
  </div>;
}
