import '@fontsource-variable/inter';
import '@fontsource-variable/jetbrains-mono';
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { App } from '@/app/App';
import { applyThemeToDocument, getInitialTheme } from '@/hooks/useTheme';
import '@/styles/globals.css';

// Synchronize persisted dark/light preference before React mounts to prevent theme flash.
applyThemeToDocument(getInitialTheme());

const rootElement = document.getElementById('root');
if (!rootElement) {
  throw new Error('Root element "#root" not found');
}

createRoot(rootElement).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
