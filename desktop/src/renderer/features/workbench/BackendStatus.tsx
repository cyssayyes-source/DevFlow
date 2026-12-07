import { useEffect, useState } from 'react';
import { AlertTriangle, CircleCheck, CircleOff, LoaderCircle } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { BackendLifecycleState } from '../../../shared/backendLifecycle';
import './BackendStatus.css';

export function BackendStatus({ state: suppliedState }: { state?: BackendLifecycleState | null } = {}) {
  const { t } = useTranslation();
  const [observedState, setState] = useState<BackendLifecycleState | null>(null);
  const state = suppliedState === undefined ? observedState : suppliedState;
  useEffect(() => {
    const bridge = window.devflowDesktop;
    if (!bridge || suppliedState !== undefined) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const refresh = async () => {
      try { const value = await bridge.getBackendStatus(); if (!stopped) setState(value); }
      catch { if (!stopped) setState(null); }
      if (!stopped) timer = setTimeout(() => { void refresh(); }, 2000);
    };
    void refresh();
    return () => { stopped = true; clearTimeout(timer); };
  }, [suppliedState]);
  const label = state?.backendExit && state.phase !== 'stopped' ? '服务异常退出，下次启动须核对'
    : state?.phase === 'ready' ? '本地服务就绪' : state?.phase === 'starting' ? '本地服务启动中'
      : state?.phase === 'stopping' ? '正在核实停止状态' : state?.phase === 'reconciling' ? '正在核对恢复'
        : state?.phase === 'failed' ? '本地服务不可用' : state?.phase === 'stopped' ? '本地服务已停止' : '本地服务未连接';
  const busy = state && ['starting', 'stopping', 'reconciling'].includes(state.phase);
  const failed = state?.phase === 'failed' || Boolean(state?.backendExit && state.phase !== 'stopped');
  const Icon = failed ? AlertTriangle : busy ? LoaderCircle : state?.phase === 'ready' ? CircleCheck : CircleOff;
  const detail = state?.shutdown ? `${t(label)} · ${t('未结束任务：{{count}}', { count: state.shutdown.activeRuns })} · ${t('待核实项目：{{count}}', { count: state.shutdown.pendingDrain.length })}` : t(label);
  return <span className={`wb-backend-status${failed ? ' failed' : ''}`} role="status" aria-label={detail} title={detail}>
    <Icon size={15} /><span>{t(label)}</span></span>;
}
