import { Component, lazy, Suspense, useCallback, useEffect, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import mark from './assets/devflow-mark.svg';
import './Startup.css';
import { ApplicationDialogHost } from './features/workbench/ApplicationDialogHost';

const Workbench = lazy(() => import('./features/workbench/Workbench').then((module) => ({ default: module.Workbench })));
const Splash = lazy(() => import('./components/splash/DevFlowSplash').then((module) => ({ default: module.DevFlowSplash })));

class StartupBoundary extends Component<{ onFailure: () => void; children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  componentDidCatch() { this.props.onFailure(); }
  render() { return this.state.failed ? null : this.props.children; }
}

export function App() {
  const splash = new URLSearchParams(window.location.search).get('view') === 'splash';
  const bridge = window.devflowDesktop;
  const [backendReady, setBackendReady] = useState(() => !bridge);
  const [animationFailed, setAnimationFailed] = useState(false);
  const [startupError, setStartupError] = useState<string | null>(null);
  const failAnimation = useCallback(() => setAnimationFailed(true), []);
  const finishStartup = useCallback(() => {
    const url = new URL(window.location.href);
    url.searchParams.delete('startup');
    window.history.replaceState(window.history.state, '', url);
    setBackendReady(true);
  }, []);
  useEffect(() => {
    if (!bridge || splash || backendReady) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const refresh = async () => {
      try {
        const state = await bridge.getBackendStatus();
        if (stopped) return;
        if (state.phase === 'ready' && !state.backendExit) { finishStartup(); return; }
        setStartupError(state.phase === 'failed' ? state.code ?? 'BACKEND_STARTUP_FAILED' : null);
      } catch {
        if (stopped) return;
        setStartupError('BACKEND_STATUS_UNAVAILABLE');
      }
      timer = setTimeout(() => { void refresh(); }, 250);
    };
    void refresh();
    return () => { stopped = true; clearTimeout(timer); };
  }, [backendReady, bridge, finishStartup, splash]);
  if (splash) return <Suspense fallback={null}><Splash /></Suspense>;
  return <>
    {!backendReady ? <StartupScreen animationFailed={animationFailed} startupError={startupError} onFailure={failAnimation} />
      : <Suspense fallback={<StartupScreen animationFailed={animationFailed} startupError={null} onFailure={failAnimation} connected />}><Workbench /></Suspense>}
    <ApplicationDialogHost />
  </>;
}

function StartupScreen({ animationFailed, startupError, onFailure, connected = false }: {
  readonly animationFailed: boolean;
  readonly startupError: string | null;
  readonly onFailure: () => void;
  readonly connected?: boolean;
}) {
  const { t } = useTranslation();
  return <main className="devflow-startup">
    <div className="devflow-startup-fallback"><img src={mark} alt="" /><strong>DevFlow</strong></div>
    {!animationFailed && <StartupBoundary onFailure={onFailure}><Suspense fallback={null}>
      <Splash />
    </Suspense></StartupBoundary>}
    <div className="devflow-startup-status" role={startupError ? 'alert' : 'status'}>
      <span>{t(startupError ? '本地服务未连接' : connected ? '本地服务已连接' : '本地服务启动中')}</span>
      {startupError && <code>{startupError}</code>}
    </div>
  </main>;
}
