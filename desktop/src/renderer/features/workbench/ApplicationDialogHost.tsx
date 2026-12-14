import { useEffect, useState } from 'react';
import { File, Folder, ChevronUp, RefreshCw } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { AppDialogRequest, AppDialogResult } from '../../../shared/appDialog';
import { Modal } from './Modal';

export function ApplicationDialogHost() {
  const { t } = useTranslation();
  const [queue, setQueue] = useState<AppDialogRequest[]>([]);
  const [path, setPath] = useState('');
  const [draftPath, setDraftPath] = useState('');
  const [entries, setEntries] = useState<readonly { name: string; path: string; kind: 'directory' | 'file' }[]>([]);
  const [parent, setParent] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [refresh, setRefresh] = useState(0);
  const current = queue[0];
  const picker = current?.kind === 'picker';
  const files = current?.pickerKind === 'file';
  const selectedEntry = entries.find((entry) => entry.path === selectedPath);
  const [selectedPath, setSelectedPath] = useState('');

  useEffect(() => {
    const unsubscribe = window.devflowDesktop?.onAppDialog((request) => setQueue((items) => [...items, request]));
    const unsubscribeCancel = window.devflowDesktop?.onAppDialogCancel((id) => setQueue((items) => items.filter((item) => item.id !== id)));
    const unsubscribeResolved = window.devflowDesktop?.onAppDialogResolved((id) => setQueue((items) => items.filter((item) => item.id !== id)));
    return () => { unsubscribe?.(); unsubscribeCancel?.(); unsubscribeResolved?.(); };
  }, []);

  useEffect(() => {
    if (!picker || !path) return;
    let active = true;
    const load = async () => {
      const result = current && await window.devflowDesktop?.listAppDialogDirectory(current.id, path);
      if (!active) return;
      if (!result?.ok || !result.path) { setError(t('无法读取此文件夹')); return; }
      setError(''); setPath(result.path); setParent(result.parent ?? null); setEntries(result.entries);
    };
    void load();
    return () => { active = false; };
  }, [current?.id, picker, path, refresh, t]);

  useEffect(() => { setPath(current?.initialPath ?? 'C:\\'); setSelectedPath(''); setError(''); }, [current?.id]);
  useEffect(() => { setDraftPath(path); }, [path]);

  const finish = (result: AppDialogResult) => {
    if (!current) return;
    void window.devflowDesktop?.respondAppDialog(current.id, result);
    setQueue((items) => items.slice(1));
  };
  const navigate = (nextPath: string) => { setSelectedPath(''); setPath(nextPath); };
  if (!current) return null;
  return <Modal title={current.title} onClose={() => finish({ response: 0, canceled: true })} className="app-native-dialog">
    <div className="app-dialog-content">
      {current.message && <p>{current.message}</p>}
      {current.detail && <pre className="app-dialog-detail">{current.detail}</pre>}
      {picker && <>
        <div className="app-picker-toolbar">
          <button className="wb-button" disabled={!parent} onClick={() => parent && navigate(parent)}><ChevronUp size={15} />{t('上一级')}</button>
          <button className="wb-button" onClick={() => navigate('__devflow_drives__')}>{t('此电脑')}</button>
          <input className="app-picker-path" aria-label={t('文件夹路径')} value={path === '__devflow_drives__' ? t('此电脑') : draftPath}
            onChange={(event) => setDraftPath(event.target.value)} onKeyDown={(event) => { if (event.key === 'Enter') navigate(draftPath); }} />
          <button className="wb-button app-picker-go" onClick={() => navigate(draftPath)}>{t('前往')}</button>
          <button className="wb-icon" title={t('刷新')} onClick={() => setRefresh((value) => value + 1)}><RefreshCw size={15} /></button>
        </div>
        <div className="app-picker-list" role="listbox" aria-label={current.title}>
          {entries.filter((entry) => entry.kind === 'directory' || files && (!current.extensions?.length || current.extensions.includes(entry.name.split('.').pop()?.toLowerCase() ?? '')))
            .map((entry) => <button key={entry.path} className={selectedPath === entry.path ? 'selected' : ''}
              onDoubleClick={() => entry.kind === 'directory' ? navigate(entry.path) : files && finish({ response: 1, filePaths: [entry.path] })}
              onClick={() => entry.kind === 'directory' && !files ? setSelectedPath(entry.path) : setSelectedPath(entry.path)}>
              {entry.kind === 'directory' ? <Folder size={16} /> : <File size={16} />}<span>{entry.name}</span>
            </button>)}
          {!entries.length && <p className="app-picker-empty">{t('此文件夹为空')}</p>}
        </div>
        {error && <p role="alert" className="wb-error">{error}</p>}
      </>}
      <footer>
        <button className="wb-button" onClick={() => finish({ response: 0, canceled: true })}>{t('取消')}</button>
        {picker && <button className="wb-button primary app-picker-choose" disabled={files ? selectedEntry?.kind !== 'file' : path === '__devflow_drives__'}
          onClick={() => finish({ response: 1, filePaths: [files ? selectedPath : selectedPath || path] })}>
          {files ? t('选择文件') : t('选择此文件夹')}
        </button>}
        {!picker && (current.buttons ?? [t('确定')]).map((label, index) => <button key={`${current.id}-${index}`}
          className={`wb-button ${index === (current.buttons?.length ?? 1) - 1 ? 'primary' : ''}`}
          onClick={() => finish({ response: index })}>{label}</button>)}
      </footer>
    </div>
  </Modal>;
}
