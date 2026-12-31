import React from 'react';
import { createRoot } from 'react-dom/client';
import { CleanApp } from './CleanApp';
import { api } from '../api';
import { initializeLanguage } from './i18n';
// Scope tokens and portaled controls to this opt-in document only.
document.documentElement.classList.add('dark', 'clean-root');
document.body.classList.add('ft-clean-theme', 'dark', 'm-0', 'bg-background', 'text-foreground', 'font-sans');

// Resolve the first paint once, outside Strict Mode. A failed read falls back to
// the normal settings effect so a delayed service cannot keep the window blank.
async function start() {
  const settings = await api.settings(AbortSignal.timeout(2000)).catch(() => null);
  const migration = initializeLanguage(settings).then(() => true, () => false);
  createRoot(document.getElementById('root')!).render(
    <React.StrictMode><CleanApp initialSettings={settings} migration={migration} /></React.StrictMode>,
  );
}
void start();
