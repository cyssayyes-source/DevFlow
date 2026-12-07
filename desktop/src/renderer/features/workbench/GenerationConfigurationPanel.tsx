import { useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { Check, LoaderCircle, RefreshCw, Save, SlidersHorizontal } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { FloatingPanel } from './FloatingPanel';
import { GenerationConfigurationModel, selectedGenerationModel } from './generationConfigurationModel';
import type { WorkbenchSettings } from './types';
import './GenerationConfigurationPanel.css';

const messages: Record<string, string> = {
  GENERATION_MODEL_NOT_SELECTED: '尚未选择模型', GENERATION_PROVIDER_UNSUPPORTED: '此供应商的任务执行尚未接入',
  GENERATION_CREDENTIAL_SOURCE_REQUIRED: '请先配置此供应商的凭据', GENERATION_PROFILE_REVOKED: '模型配置已撤销',
  GENERATION_PROFILE_NOT_ACTIVE: '模型配置尚未在当前服务启用', GENERATION_PROFILE_CHANGED: '模型配置已变化，请重新核对',
  GENERATION_PROFILE_RESOLVE_REQUIRED: '模型配置结果待核对', DESKTOP_PROFILE_IN_USE: '此模型仍有未结束的任务',
};

export function GenerationConfigurationPanel({ model, settings, onSettingsChange, available, sessionId }: {
  model: GenerationConfigurationModel; settings: WorkbenchSettings; available: boolean; sessionId: string;
  onSettingsChange: (patch: Partial<WorkbenchSettings>) => void;
}) {
  const { t } = useTranslation();
  const anchor = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const state = useSyncExternalStore(model.subscribe, model.snapshot);
  const deepseek = settings.providers.find((provider) => provider.id === settings.selectedProviderId)?.providerType === 'deepseek';
  const options = settings.generationOptions;
  // Task preferences can change without replacing the original model configuration selection.
  const selectionKey = JSON.stringify([settings.selectedProviderId, settings.modelName, settings.providers, deepseek, options]);
  const selected = useMemo(() => {
    try { return { value: selectedGenerationModel(settings, { thinking: deepseek && options.thinking, streaming: options.streaming }), error: null }; }
    catch (error) { return { value: null, error: error instanceof Error ? error.message : 'GENERATION_MODEL_NOT_SELECTED' }; }
  }, [selectionKey]);
  useLayoutEffect(() => {
    model.select(selected.value, available);
    return () => model.invalidate();
  }, [model, selected, available, sessionId]);
  useEffect(() => { setOpen(false); }, [sessionId, available]);
  const phase = !available ? 'unavailable' : selected.error ? 'rejected' : state.phase;
  const text = !available ? '模型配置服务未就绪' : selected.error ? messages[selected.error]
    : phase === 'checking' ? '正在核对模型配置' : phase === 'ready' ? '模型配置已登记'
      : phase === 'unknown' ? '模型配置结果待核对' : phase === 'rejected' ? messages[state.code ?? ''] ?? '模型配置未登记' : '模型配置未登记';
  const disabled = !available || !selected.value || state.busy;
  return <>
    <button ref={anchor} type="button" className="wb-icon generation-config-trigger" aria-label={t('模型配置')} title={t('模型配置')}
      aria-haspopup="dialog" aria-expanded={open} onClick={() => setOpen(!open)}>
      {state.busy ? <LoaderCircle size={16} className="settings-test-spinner" /> : <SlidersHorizontal size={16} />}
    </button>
    {open && <FloatingPanel anchor={anchor} onClose={() => setOpen(false)} label={t('模型配置')} align="end" width={320} className="generation-config-panel">
      <div className="wb-floating-heading">{t('模型配置')}</div>
      <label className="generation-config-option"><span>{t('流式输出')}</span><input type="checkbox" checked={options.streaming}
        onChange={(event) => onSettingsChange({ generationOptions: { ...options, streaming: event.target.checked } })} /></label>
      <label className="generation-config-option"><span>{t('DeepSeek 思考模式')}</span><input type="checkbox" checked={deepseek && options.thinking} disabled={!deepseek}
        onChange={(event) => onSettingsChange({ generationOptions: { ...options, thinking: event.target.checked } })} /></label>
      <div className="generation-config-state" role="status">{phase === 'ready' && <Check size={14} />}<span>{t(text ?? '模型配置未登记')}</span></div>
      {phase === 'ready' && state.profile && <dl className="generation-config-facts"><dt>{t('版本')}</dt><dd>{state.profile.record.profile_version}</dd>
        <dt>{t('供应商')}</dt><dd>{state.profile.record.proposal.provider_id}</dd><dt>{t('模型')}</dt><dd>{state.profile.record.proposal.model_id}</dd></dl>}
      {phase === 'rejected' && state.code && <code className="generation-config-code">{state.code}</code>}
      <button type="button" className="wb-floating-footer" disabled={disabled} onClick={() => {
        if (phase === 'unknown') void model.resolve(); else void model.synchronize();
      }}>{phase === 'unknown' ? <RefreshCw size={15} /> : <Save size={15} />}{t(phase === 'unknown' ? '核对原配置回执' : '应用模型配置')}</button>
    </FloatingPanel>}
  </>;
}
