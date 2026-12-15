import './cult-tailwind.css';
import "@radix-ui/themes/styles.css";
import { Theme } from "@radix-ui/themes";
import React from 'react';
import ReactDOM from 'react-dom/client';
import { App } from './App';
import './design-tokens.css';
import './styles.css';
import './halo-theme.css';
document.documentElement.classList.add('dark');

ReactDOM.createRoot(document.getElementById('root')!).render(<React.StrictMode><Theme className="ft-theme" accentColor="cyan" appearance="dark" grayColor="slate" radius="medium" hasBackground={false} scaling="100%"><App /></Theme></React.StrictMode>);
