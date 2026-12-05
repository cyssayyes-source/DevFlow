import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { App } from './App';
import './styles.css';
import './i18n';

const rootElement = document.getElementById('root');

if (!rootElement) {
  throw new Error('The DevFlow root element is missing.');
}

createRoot(rootElement).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
