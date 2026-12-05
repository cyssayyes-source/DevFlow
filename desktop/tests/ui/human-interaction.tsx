import { StrictMode, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { HumanInteractionPanel } from '../../src/renderer/features/workbench/HumanInteractionPanel';
import { HumanInteractionModel } from '../../src/renderer/features/workbench/humanInteractionModel';
import type { RunStoreState } from '../../src/shared/runProjection';
import type { RunCommandResult } from '../../src/shared/runControl';
import i18n from '../../src/renderer/i18n';
import mark from '../../src/renderer/assets/devflow-mark.svg';
import '../../src/renderer/styles.css';
import '../../src/renderer/features/workbench/Workbench.css';
import './human-interaction.css';

const fixtures = await fetch('/__hitl-fixtures').then((response) => response.json());
let outcome: RunCommandResult = { outcome: 'unknown', code: 'COMMAND_OUTCOME_UNKNOWN' };
const calls: unknown[] = [];
const send = async (request: unknown): Promise<RunCommandResult> => { calls.push(structuredClone(request)); return structuredClone(outcome); };
const model = new HumanInteractionModel({ answerQuestion: send, decideApproval: send });
await i18n.changeLanguage('en');

function Preview() {
  const [state, setState] = useState<RunStoreState>(fixtures.question);
  const [visible, setVisible] = useState(true);
  const [available, setAvailable] = useState(true);
  Object.assign(window, { hitlPreview: { calls, model, setState, setVisible, setAvailable, fixtures,
    setOutcome: (value: RunCommandResult) => { outcome = value; }, language: (value: string) => i18n.changeLanguage(value) } });
  return <main className="hitl-preview"><header className="hitl-preview-brand"><img src={mark} alt="" /><h1>DevFlow</h1><span>Contract Preview</span></header>
    {visible && <HumanInteractionPanel state={state} model={model} controlAvailable={available} />}</main>;
}
createRoot(document.getElementById('root')!).render(<StrictMode><Preview /></StrictMode>);
