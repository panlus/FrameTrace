import React from 'react';
import { createRoot } from 'react-dom/client';
import { CleanApp } from './CleanApp';
// Scope tokens and portaled controls to this opt-in document only.
document.documentElement.classList.add('dark', 'clean-root');
document.body.classList.add('ft-clean-theme', 'dark', 'm-0', 'bg-background', 'text-foreground', 'font-sans');
createRoot(document.getElementById('root')!).render(<React.StrictMode><CleanApp /></React.StrictMode>);
