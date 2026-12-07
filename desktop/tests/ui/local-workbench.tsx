import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { Workbench } from '../../src/renderer/features/workbench/Workbench';
import { initialData } from '../../src/renderer/features/workbench/fixtures';
import '../../src/renderer/i18n';
import '../../src/renderer/styles.css';

Object.assign(window, { localWorkbenchFixture: structuredClone(initialData) });
createRoot(document.getElementById('root')!).render(<StrictMode><Workbench /></StrictMode>);
