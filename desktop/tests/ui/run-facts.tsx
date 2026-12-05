import { StrictMode, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { RunFactsPanel } from '../../src/renderer/features/workbench/RunFactsPanel';
import type { RunStoreState } from '../../src/shared/runProjection';
import i18n from '../../src/renderer/i18n';
import mark from '../../src/renderer/assets/devflow-mark.svg';
import '../../src/renderer/styles.css';
import '../../src/renderer/features/workbench/Workbench.css';
import './human-interaction.css';

const fixtures = await fetch('/__run-facts').then((response) => response.json());
await i18n.changeLanguage('en');
function Preview() {
  const [state, setState] = useState<RunStoreState | null>(fixtures.active);
  Object.assign(window, { runFactsPreview: { fixtures, setState, language: (locale: string) => i18n.changeLanguage(locale) } });
  return <main className="hitl-preview"><header className="hitl-preview-brand"><img src={mark} alt="" /><h1>DevFlow</h1></header>
    <RunFactsPanel state={state} /></main>;
}
createRoot(document.getElementById('root')!).render(<StrictMode><Preview /></StrictMode>);
