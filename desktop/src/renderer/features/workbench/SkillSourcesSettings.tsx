import { useCallback, useEffect, useMemo, useState } from 'react';
import { Folder, RefreshCw, Sparkles } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { SkillSourceRecord } from '../../../shared/skillSources';
import type { Workspace } from './types';

export function SkillSourcesSettings({ workspaces, available }: { workspaces: readonly Workspace[]; available: boolean }) {
  const { t } = useTranslation();
  const bridge = window.devflowDesktop!;
  const [workspaceId, setWorkspaceId] = useState(workspaces[0]?.id ?? '');
  const [scope, setScope] = useState<'user' | 'workspace'>('user');
  const [sourceId, setSourceId] = useState('user-skills');
  const [selection, setSelection] = useState<{ selectionId: string; name: string } | null>(null);
  const [sources, setSources] = useState<readonly SkillSourceRecord[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const currentWorkspace = useMemo(() => workspaces.some((item) => item.id === workspaceId), [workspaces, workspaceId]);

  const refresh = useCallback(async () => {
    if (!available) { setSources([]); return; }
    setBusy(true);
    setError('');
    const result = await bridge.manageSkillSources({ operation: 'list', workspaceId: currentWorkspace ? workspaceId : null, includeDisabled: true });
    if (result.ok && 'sources' in result) setSources(result.sources);
    else if (!result.ok) setError(result.code);
    setBusy(false);
  }, [available, bridge, currentWorkspace, workspaceId]);

  useEffect(() => {
    if (!currentWorkspace && workspaces.length) setWorkspaceId(workspaces[0]!.id);
  }, [currentWorkspace, workspaces]);
  useEffect(() => { void refresh(); }, [refresh]);

  const chooseDirectory = async () => {
    setError('');
    try {
      const result = await bridge.selectSkillSourceDirectory();
      setSelection(result);
    } catch { setError('SKILL_SOURCE_DIRECTORY_SELECTION_FAILED'); }
  };

  const register = async () => {
    if (!selection || !/^[A-Za-z0-9_-]{1,64}$/.test(sourceId)
      || scope === 'workspace' && !currentWorkspace) return;
    setBusy(true);
    setError('');
    const previous = sources.find((item) => item.source_id === sourceId);
    const result = await bridge.manageSkillSources({ operation: 'register', selectionId: selection.selectionId,
      sourceId, scope, workspaceId: scope === 'workspace' ? workspaceId : null,
      expectedVersion: previous?.config_version ?? null });
    setSelection(null);
    if (result.ok && 'source' in result) {
      setSources((items) => [...items.filter((item) => item.source_id !== result.source.source_id), result.source]
        .sort((left, right) => left.source_id.localeCompare(right.source_id)));
    } else if (!result.ok) setError(result.code);
    setBusy(false);
  };

  const toggle = async (source: SkillSourceRecord) => {
    setBusy(true);
    setError('');
    const result = await bridge.manageSkillSources({ operation: 'setEnabled', sourceId: source.source_id,
      enabled: !source.enabled, expectedVersion: source.config_version });
    if (result.ok && 'source' in result) {
      setSources((items) => items.map((item) => item.source_id === source.source_id ? result.source! : item));
    } else if (!result.ok) setError(result.code);
    setBusy(false);
  };

  return <section className="settings-form" aria-label={t('技能来源')}>
    <p className="settings-applicability">{t('技能来源只授予受限的文本读取。包内脚本不会自动执行，工具与审批权限保持不变。')}</p>
    {!available && <p className="settings-feedback is-error" role="status">{t('请启动 Agent 模式后管理技能来源。')}</p>}
    <div className="settings-group">
      <h3>{t('登记来源')}</h3>
      <div className="settings-field">
        <label htmlFor="skill-source-workspace">{t('工作区')}</label>
        <select id="skill-source-workspace" value={workspaceId} disabled={!workspaces.length}
          onChange={(event) => setWorkspaceId(event.target.value)}>
          {workspaces.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select>
      </div>
      <div className="settings-field">
        <label htmlFor="skill-source-id">{t('来源 ID')}</label>
        <input id="skill-source-id" value={sourceId} maxLength={64} spellCheck={false}
          onChange={(event) => setSourceId(event.target.value)} />
      </div>
      <div className="settings-field">
        <label htmlFor="skill-source-scope">{t('适用范围')}</label>
        <select id="skill-source-scope" value={scope} onChange={(event) => setScope(event.target.value as 'user' | 'workspace')}>
          <option value="user">{t('所有工作区')}</option>
          <option value="workspace" disabled={!workspaces.length}>{t('仅当前工作区')}</option>
        </select>
      </div>
      <div className="settings-list-toolbar">
        {selection ? <span>{t('已选择目录')}: {selection.name}</span> : <span>{t('未选择目录')}</span>}
        <button className="wb-button" type="button" disabled={!available || busy} onClick={() => void chooseDirectory()}>
          <Folder size={15} />{t('选择目录')}
        </button>
        <button className="wb-button primary" type="button" disabled={!selection || busy || !sourceId.trim()}
          onClick={() => void register()}>{t('登记来源')}</button>
      </div>
    </div>
    <div className="settings-group">
      <div className="settings-list-toolbar"><h3>{t('已登记来源')}</h3>
        <button className="wb-icon" type="button" aria-label={t('刷新来源')} disabled={!available || busy}
          onClick={() => void refresh()}><RefreshCw size={15} /></button>
      </div>
      <div className="settings-item-list">
        {sources.map((source) => <div className="settings-list-row" key={source.source_id}>
          <div className="settings-provider-symbol"><Sparkles size={18} /></div>
          <div className="settings-list-description"><strong>{source.source_id}</strong>
            <span>{source.root_name} · {source.scope === 'user' ? t('所有工作区') : t('仅当前工作区')}</span>
            <small>{t(source.enabled ? '已启用' : '已停用')} · v{source.config_version}</small>
          </div>
          <label className="settings-toggle" title={t(source.enabled ? '已启用' : '已停用')}>
            <input type="checkbox" aria-label={t('启用来源 {{name}}', { name: source.source_id })}
              checked={source.enabled} disabled={!available || busy} onChange={() => void toggle(source)} />
            <span />
          </label>
        </div>)}
        {!sources.length && <div className="settings-empty"><Sparkles size={24} /><span>{t('尚未登记技能来源')}</span></div>}
      </div>
    </div>
    {error && <p className="settings-feedback is-error" role="alert">{t(error)}</p>}
  </section>;
}
