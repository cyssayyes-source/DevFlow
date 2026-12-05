import { Component, lazy, Suspense, useCallback, useState, type ReactNode } from 'react';
import { Workbench } from './features/workbench/Workbench';

const Splash = lazy(() => import('./components/splash/DevFlowSplash').then((module) => ({ default: module.DevFlowSplash })));

class StartupBoundary extends Component<{ onFailure: () => void; children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  componentDidCatch() { this.props.onFailure(); }
  render() { return this.state.failed ? null : this.props.children; }
}

export function App() {
  const splash = new URLSearchParams(window.location.search).get('view') === 'splash';
  const [starting, setStarting] = useState(() => Boolean(window.devflowDesktop) && new URLSearchParams(window.location.search).get('startup') === '1');
  const finishStartup = useCallback(() => {
    // Consume the launch marker so renderer reloads do not replay the introduction.
    const url = new URL(window.location.href);
    url.searchParams.delete('startup');
    window.history.replaceState(window.history.state, '', url);
    setStarting(false);
  }, []);
  if (splash) return <Suspense fallback={null}><Splash /></Suspense>;
  if (starting) return <StartupBoundary onFailure={finishStartup}><Suspense fallback={null}><Splash onComplete={finishStartup} /></Suspense></StartupBoundary>;
  return <Workbench />;
}
