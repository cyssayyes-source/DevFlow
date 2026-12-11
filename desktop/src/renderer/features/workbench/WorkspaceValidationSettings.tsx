import { useEffect, useRef, useState } from 'react';
import { Plus, RefreshCw, Save, Trash2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Modal } from './Modal';
import type { UnittestScope, WorkspaceValidationBridge, WorkspaceValidationRequest } from '../../../shared/workspaceValidation';
import './WorkspaceValidationSettings.css';

function newUnittestScope(): UnittestScope {
  const reportDirectory = '.devflow-validation';
  return { executable: '', selection: { scope_id: crypto.randomUUID(), roots: ['.'], required_files: [],
    excluded_roots: [reportDirectory, '.git', '.venv', 'node_modules'], version: 'validation-selection.v1' },
    environment: { distributions: [], environment_names: [], configuration: [], version: 'validation-selection.v1' },
    report_directory: reportDirectory, start_directory: 'tests', top_level_directory: '.', pattern: 'test*.py',
    timeout_seconds: 30, max_output_bytes: 65536,
    limits: { max_entries: 2000, max_depth: 32, max_file_bytes: 8388608, max_total_bytes: 67108864,
      max_document_bytes: 4194304, max_cases: 2000, max_distributions: 128 } };
}
const lines = (value: string) => value.split('\n');
const cleanLines = (values: readonly string[]) => values.map((value) => value.trim()).filter(Boolean);

export function WorkspaceValidationSettings({ workspaceId, workspaceName, bridge, onClose }: {
  workspaceId: string; workspaceName: string; bridge: WorkspaceValidationBridge; onClose: () => void;
}) {
  const { t } = useTranslation();
  const [scopes, setScopes] = useState<readonly UnittestScope[]>([]);
  const [version, setVersion] = useState<number | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [saved, setSaved] = useState(false);
  const [retry, setRetry] = useState<WorkspaceValidationRequest | null>(null);
  const mounted = useRef(true);
  const pending = useRef(false);
  const load = async () => {
    if (pending.current) return;
    pending.current = true; setBusy(true); setError('');
    try {
      const result = await bridge.getWorkspaceValidation(workspaceId);
      if (!mounted.current) return;
      if (!result.ok || result.workspaceId !== workspaceId) { setError(t('验收设置读取失败')); return; }
      setScopes(result.record?.scopes ?? []); setVersion(result.record?.version ?? null); setLoaded(true); setSaved(false);
    } catch { if (mounted.current) setError(t('验收设置读取失败')); }
    finally { pending.current = false; if (mounted.current) setBusy(false); }
  };
  useEffect(() => { mounted.current = true; void load(); return () => { mounted.current = false; }; }, [workspaceId, bridge]);
  const update = (index: number, scope: UnittestScope) => { setScopes((current) => current.map((item, at) => at === index ? scope : item)); setSaved(false); };
  const save = async () => {
    if (!loaded || pending.current) return;
    const request = retry ?? { workspaceId, expectedVersion: version, requestId: crypto.randomUUID(), scopes: scopes.map((scope) => ({ ...structuredClone(scope),
      selection: { ...scope.selection, roots: cleanLines(scope.selection.roots), required_files: cleanLines(scope.selection.required_files),
        excluded_roots: cleanLines(scope.selection.excluded_roots) }, environment: { ...scope.environment,
        distributions: cleanLines(scope.environment.distributions), environment_names: cleanLines(scope.environment.environment_names) } })) };
    pending.current = true; setBusy(true); setError(''); setSaved(false);
    try {
      const result = await bridge.saveWorkspaceValidation(request);
      if (!mounted.current) return;
      if (result.ok && result.workspaceId === workspaceId && result.record) {
        setScopes(result.record.scopes); setVersion(result.record.version); setRetry(null); setSaved(true);
      } else if (!result.ok) {
        setRetry(result.uncertain ? request : null);
        setError(t(result.uncertain ? '保存结果待核实，请重试原请求' : ['VALIDATION_POLICY_VERSION_CONFLICT', 'VALIDATION_POLICY_REQUEST_CONFLICT'].includes(result.code)
          ? '验收设置已更新，请刷新后重试' : '验收设置保存失败') + ` (${result.code})`);
      } else { setRetry(request); setError(t('保存结果待核实，请重试原请求')); }
    } catch { if (mounted.current) { setRetry(request); setError(t('保存结果待核实，请重试原请求')); } }
    finally { pending.current = false; if (mounted.current) setBusy(false); }
  };
  const disabled = busy || !loaded || !!retry;
  return <Modal title={`${t('工作区验收')} · ${workspaceName}`} onClose={() => { if (!busy) onClose(); }}>
    <form className="wb-dialog-form wb-validation-settings" onSubmit={(event) => { event.preventDefault(); void save(); }}>
      <div className="wb-validation-status"><span>{t(version === null ? '未配置必跑范围' : '工作区验收配置')}{version !== null && ` · v${version}`}</span>
        <button className="wb-icon small" type="button" title={t('刷新验收设置')} aria-label={t('刷新验收设置')} disabled={busy || !!retry} onClick={() => void load()}><RefreshCw size={16} /></button></div>
      {scopes.map((scope, index) => <fieldset key={scope.selection.scope_id} disabled={disabled} className="wb-validation-scope">
        <legend>{t('必跑范围')} {index + 1}</legend>
        <div className="wb-validation-field"><label htmlFor={`validation-python-${index}`}>{t('Python 解释器')}</label><input id={`validation-python-${index}`} required maxLength={4096} value={scope.executable} placeholder="C:\\project\\.venv\\Scripts\\python.exe" onChange={(event) => update(index, { ...scope, executable: event.target.value })} /></div>
        <div className="wb-validation-grid">
          <div className="wb-validation-field"><label htmlFor={`validation-start-${index}`}>{t('测试目录')}</label><input id={`validation-start-${index}`} required value={scope.start_directory} onChange={(event) => update(index, { ...scope, start_directory: event.target.value })} /></div>
          <div className="wb-validation-field"><label htmlFor={`validation-pattern-${index}`}>{t('文件匹配')}</label><input id={`validation-pattern-${index}`} required maxLength={256} value={scope.pattern} onChange={(event) => update(index, { ...scope, pattern: event.target.value })} /></div>
          <div className="wb-validation-field"><label htmlFor={`validation-top-${index}`}>{t('顶层目录')}</label><input id={`validation-top-${index}`} required value={scope.top_level_directory} onChange={(event) => update(index, { ...scope, top_level_directory: event.target.value })} /></div>
          <div className="wb-validation-field"><label htmlFor={`validation-timeout-${index}`}>{t('超时（秒）')}</label><input id={`validation-timeout-${index}`} type="number" required min={1} max={60} value={scope.timeout_seconds} onChange={(event) => update(index, { ...scope, timeout_seconds: Number(event.target.value) })} /></div>
        </div>
        <div className="wb-validation-field"><label htmlFor={`validation-roots-${index}`}>{t('验收文件范围')}</label><textarea id={`validation-roots-${index}`} required rows={2} value={scope.selection.roots.join('\n')} onChange={(event) => update(index, { ...scope, selection: { ...scope.selection, roots: lines(event.target.value) } })} /></div>
        <details><summary>{t('高级设置')}</summary><div className="wb-validation-grid">
          <div className="wb-validation-field"><label htmlFor={`validation-required-${index}`}>{t('必需文件')}</label><textarea id={`validation-required-${index}`} rows={2} value={scope.selection.required_files.join('\n')} onChange={(event) => update(index, { ...scope, selection: { ...scope.selection, required_files: lines(event.target.value) } })} /></div>
          <div className="wb-validation-field"><label htmlFor={`validation-excluded-${index}`}>{t('排除目录')}</label><textarea id={`validation-excluded-${index}`} rows={2} value={scope.selection.excluded_roots.join('\n')} onChange={(event) => update(index, { ...scope, selection: { ...scope.selection, excluded_roots: lines(event.target.value) } })} /></div>
          <div className="wb-validation-field"><label htmlFor={`validation-distributions-${index}`}>{t('依赖包')}</label><textarea id={`validation-distributions-${index}`} rows={2} value={scope.environment.distributions.join('\n')} onChange={(event) => update(index, { ...scope, environment: { ...scope.environment, distributions: lines(event.target.value) } })} /></div>
          <div className="wb-validation-field"><label htmlFor={`validation-environment-${index}`}>{t('环境变量名称')}</label><textarea id={`validation-environment-${index}`} rows={2} value={scope.environment.environment_names.join('\n')} onChange={(event) => update(index, { ...scope, environment: { ...scope.environment, environment_names: lines(event.target.value) } })} /></div>
          <div className="wb-validation-field"><label htmlFor={`validation-report-${index}`}>{t('报告目录')}</label><input id={`validation-report-${index}`} required value={scope.report_directory} onChange={(event) => update(index, { ...scope, report_directory: event.target.value })} /></div>
          <div className="wb-validation-field"><label htmlFor={`validation-output-${index}`}>{t('输出上限（字节）')}</label><input id={`validation-output-${index}`} type="number" required min={1} max={1048576} value={scope.max_output_bytes} onChange={(event) => update(index, { ...scope, max_output_bytes: Number(event.target.value) })} /></div>
        </div></details>
        <button type="button" className="wb-icon" title={t('移除此范围')} aria-label={`${t('移除此范围')} ${index + 1}`} onClick={() => { setScopes((current) => current.filter((_, at) => at !== index)); setSaved(false); }}><Trash2 size={16} /></button>
      </fieldset>)}
      <button type="button" className="wb-button" disabled={disabled || scopes.length >= 16} onClick={() => { setScopes((current) => [...current, newUnittestScope()]); setSaved(false); }}><Plus size={16} />{t('添加必跑范围')}</button>
      {error && <p className="wb-error" role="alert">{error}</p>}
      {saved && <p role="status">{t('验收设置已保存')}</p>}
      <footer><button type="button" className="wb-button" disabled={busy} onClick={onClose}>{t('关闭')}</button>
        <button type="submit" className="wb-button primary" disabled={busy || !loaded}><Save size={16} />{t(busy ? '正在保存' : retry ? '重试原请求' : '保存')}</button></footer>
    </form>
  </Modal>;
}
