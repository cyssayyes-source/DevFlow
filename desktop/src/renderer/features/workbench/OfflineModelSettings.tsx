import { useEffect, useRef, useState } from 'react';
import { Download, File, FolderOpen, RefreshCw, Trash2, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { OfflineModelResult, OfflineModelView } from '../../../shared/offlineModel';
import './OfflineModelSettings.css';

const errors: Record<string, string> = {
  OFFLINE_MODEL_STORAGE_FAILED: '模型位置未能保存',
  OFFLINE_MODEL_MISMATCH: '模型文件与指定版本不匹配',
  OFFLINE_MODEL_CHANGED: '校验期间模型文件发生变化',
  OFFLINE_MODEL_NOT_READY: '模型文件不完整或无法读取',
  OFFLINE_MODEL_INVALID_SELECTION: '请选择模型目录或 model_optimized.onnx',
  OFFLINE_MODEL_CANCELLED: '操作已取消',
  OFFLINE_MODEL_TIMEOUT: '模型校验超时',
  OFFLINE_MODEL_BUSY: '模型操作尚未结束',
  OFFLINE_MODEL_DOWNLOAD_FAILED: '模型下载失败，可重试',
  OFFLINE_MODEL_CLEANUP_FAILED: '下载临时文件未能清理',
  INDEX_BACKEND_UNAVAILABLE: '索引服务未连接',
  INDEX_MODEL_NOT_READY: '模型尚未就绪',
  INDEX_MODEL_MISMATCH: '模型文件不匹配',
  INDEX_SETTINGS_REVISION_CONFLICT: '设置已变更，请重试',
  INDEX_MANAGEMENT_BUSY: '索引服务正忙',
  INDEX_TIMEOUT: '索引服务响应超时',
  INDEX_NETWORK_ERROR: '索引服务连接中断',
  INDEX_CANCELLED: '索引设置操作已取消',
  INDEX_INSTANCE_CHANGED: '索引服务已重启，请重试',
  SERVICE_UNAVAILABLE: '索引服务暂不可用',
};

export function OfflineModelSettings() {
  const { t } = useTranslation();
  const bridge = window.devflowDesktop;
  const [state, setState] = useState<OfflineModelView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const mounted = useRef(false);
  const apply = (result: OfflineModelResult) => {
    if (!mounted.current) return;
    if (result.ok) {
      setState((previous) => !previous || result.state.revision >= previous.revision ? result.state : previous);
    } else setError(result.code);
  };
  useEffect(() => {
    mounted.current = true;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      if (!bridge?.getOfflineModelState) return;
      try { const result = await bridge.getOfflineModelState(); if (!stopped) apply(result); }
      catch { if (!stopped) setError('OFFLINE_MODEL_UNAVAILABLE'); }
      if (!stopped) timer = setTimeout(() => { void poll(); }, 350);
    };
    void poll();
    return () => { stopped = true; mounted.current = false; clearTimeout(timer); };
  }, [bridge]);
  const act = async (operation: () => Promise<OfflineModelResult>, cancel = false) => {
    setError(null);
    if (cancel) setCancelling(true); else setPending(true);
    try { apply(await operation()); }
    catch { if (mounted.current) setError('OFFLINE_MODEL_UNAVAILABLE'); }
    finally { if (mounted.current) { if (cancel) setCancelling(false); else setPending(false); } }
  };
  const available = Boolean(bridge?.getOfflineModelState);
  const busy = pending || Boolean(state && state.phase !== 'idle');
  const status = state?.phase === 'downloading' ? '正在下载' : state?.phase === 'installing' ? '正在安装'
    : state?.phase === 'checking' ? '正在校验' : state?.phase === 'saving' ? '正在保存'
    : state?.phase === 'selecting' ? '正在选择' : state?.selection?.verification === 'verified' ? '文件已校验'
      : state?.selection?.verification === 'failed' ? '文件校验失败' : state?.selection ? '待重新校验' : '未选择';
  const failure = error ?? state?.errorCode ?? state?.backend.errorCode;
  const progress = state?.progress;
  return <section className="settings-group offline-model-settings" aria-labelledby="offline-model-title">
    <div className="offline-model-heading"><h3 id="offline-model-title">{t('本地语义模型')}</h3><span role="status">{t(available ? status : '桌面服务不可用')}</span></div>
    <p className="offline-model-name">{state?.model.name ?? 'sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2'}</p>
    <dl className="offline-model-facts"><div><dt>{t('语义检索')}</dt><dd><label className="settings-toggle" title={t('语义检索')}>
      <input type="checkbox" aria-label={t('语义检索')} checked={state?.backend.enabled ?? false}
        disabled={!bridge?.setOfflineModelEnabled || !state?.backend.connected || busy}
        onChange={(event) => { const enabled = event.currentTarget.checked; void act(() => bridge!.setOfflineModelEnabled(enabled)); }} /><span />
      </label><span>{t(!state?.backend.connected ? '未连接' : state.backend.enabled ? '已启用' : '未启用')}</span></dd></div>
      <div><dt>{t('索引服务')}</dt><dd>{t(state?.backend.connected ? '已连接' : '未连接')}</dd></div>
      <div><dt>{t('运行时模型')}</dt><dd>{t(state?.runtimeAvailable ? '已就绪' : state?.backend.modelSelected ? '未激活' : '尚未选择模型')}</dd></div></dl>
    {state?.selection && <div className="offline-model-location"><span>{t('模型目录')}</span><code>{state.selection.directory}</code></div>}
    {progress && ['checking', 'downloading'].includes(state!.phase) && <div className="offline-model-progress">
      <progress aria-label={t(state!.phase === 'downloading' ? '模型下载进度' : '模型校验进度')} max={progress.totalBytes} value={progress.checkedBytes} />
      <span>{Math.floor(progress.checkedBytes / progress.totalBytes * 100)}% · {progress.completedFiles}/{progress.totalFiles}</span>
      {progress.file && <code>{progress.file}</code>}
    </div>}
    <div className="offline-model-actions">
      <button type="button" className="wb-button" disabled={!bridge?.downloadOfflineModel || !state || busy}
        onClick={() => void act(() => bridge!.downloadOfflineModel(state!.model.manifestSha256))}><Download size={15} />{t('下载模型')}</button>
      <button type="button" className="wb-button" disabled={!available || busy} onClick={() => void act(() => bridge!.selectOfflineModel('directory'))}><FolderOpen size={15} />{t('选择目录')}</button>
      <button type="button" className="wb-button" disabled={!available || busy} onClick={() => void act(() => bridge!.selectOfflineModel('weight_file'))}><File size={15} />{t('选择权重文件')}</button>
      <button type="button" className="wb-icon" title={t('重新校验')} aria-label={t('重新校验')} disabled={!state?.selection || busy} onClick={() => void act(() => bridge!.verifyOfflineModelSelection())}><RefreshCw size={16} /></button>
      <button type="button" className="wb-icon" title={t('清除模型位置')} aria-label={t('清除模型位置')} disabled={!available || busy || (!state?.selection && !failure)} onClick={() => void act(() => bridge!.forgetOfflineModelSelection())}><Trash2 size={16} /></button>
      {state?.operationId && state.phase !== 'saving' && <button type="button" className="wb-icon" title={t('取消操作')} aria-label={t('取消操作')} disabled={cancelling} onClick={() => void act(() => bridge!.cancelOfflineModelOperation(state.operationId!), true)}><X size={16} /></button>}
    </div>
    {failure && <p role={failure === 'OFFLINE_MODEL_CANCELLED' ? 'status' : 'alert'} className="settings-feedback is-error">{t(errors[failure] ?? '模型操作失败')}</p>}
  </section>;
}
