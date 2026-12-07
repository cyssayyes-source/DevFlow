import { useEffect, useRef, useState } from 'react';
import { FolderOpen, FolderPlus } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Modal } from './Modal';
import type { WorkspaceDirectorySelection } from '../../../shared/workspaceDirectory';
import type { WorkbenchCreateResult, WorkspaceView } from '../../../shared/workbench';

export function WorkspaceDialog({ onAdd, onRegister, onClose }: {
  onAdd?: (name: string, path: string) => void;
  onRegister?: (name: string, selectionId: string) => Promise<WorkbenchCreateResult<WorkspaceView>>;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const [name, setName] = useState('');
  const [directory, setDirectory] = useState<WorkspaceDirectorySelection | null>(null);
  const [selecting, setSelecting] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [uncertain, setUncertain] = useState(false);
  const [error, setError] = useState('');
  const mounted = useRef(true);
  const pending = useRef(false);
  const desktop = window.devflowDesktop;

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      void window.devflowDesktop?.cancelWorkspaceDirectory?.().catch(() => undefined);
    };
  }, []);

  const selectDirectory = async () => {
    if (!desktop || pending.current) return;
    pending.current = true;
    setSelecting(true);
    setError('');
    try {
      const selected = await desktop.selectWorkspaceDirectory();
      if (!mounted.current || !selected) return;
      setName((current) => !current.trim() || current === directory?.name ? selected.name.slice(0, 100) : current);
      setDirectory(selected);
    } catch {
      if (mounted.current) setError('文件夹选择失败，请重试。');
    } finally {
      pending.current = false;
      if (mounted.current) setSelecting(false);
    }
  };

  const close = () => { if (!submitting) onClose(); };
  return <Modal title={t('添加工作区')} onClose={close}>
    <form className="wb-dialog-form" onSubmit={async (event) => {
      event.preventDefault();
      if (!directory || pending.current || uncertain) return;
      pending.current = true;
      setSubmitting(true);
      setError('');
      try {
        if (onRegister) {
          const result = await onRegister(name.trim(), directory.selectionId);
          if (!mounted.current) return;
          if (result.outcome === 'accepted') onClose();
          else {
            setDirectory(null);
            setUncertain(result.outcome === 'unknown');
            setError(result.outcome === 'unknown' ? '工作区创建结果待核实。请关闭此窗口并刷新列表，不要重复提交。'
              : result.code === 'WORKSPACE_CONFLICT' ? '此目录与已登记的工作区重叠。'
                : '工作区未创建，请重新选择文件夹后重试。');
          }
        } else { onAdd?.(name, directory.path); onClose(); }
      } catch (caught) {
        if (mounted.current) {
          if (onRegister) { setUncertain(true); setDirectory(null); }
          setError(onRegister ? '工作区创建结果待核实。请关闭此窗口并刷新列表，不要重复提交。'
            : caught instanceof Error ? caught.message : '操作失败，请重试。');
        }
      } finally { pending.current = false; if (mounted.current) setSubmitting(false); }
    }}>
      <label htmlFor="workspace-name">{t('名称')}</label>
      <input id="workspace-name" required maxLength={100} disabled={submitting || uncertain} value={name} onChange={(event) => setName(event.target.value)} placeholder="my-project" />
      <label htmlFor="workspace-directory">{t('工作区路径')}</label>
      <button id="workspace-directory" type="button" className={`wb-directory-picker ${directory ? 'has-value' : ''}`} title={directory?.path}
        aria-label={t(directory ? '更换文件夹' : '选择文件夹')} disabled={!desktop || selecting || submitting || uncertain} autoFocus
        onClick={() => void selectDirectory()}>
        <FolderOpen size={17} />
        <span>{selecting ? t('正在选择…') : directory?.path ?? t('选择文件夹')}</span>
      </button>
      {!desktop && <p className="wb-directory-hint" role="status">{t('请在 DevFlow 桌面版中选择本机文件夹。')}</p>}
      {error && <p role="alert" className="wb-error">{t(error)}</p>}
      <footer>
        <button className="wb-button" type="button" disabled={submitting} onClick={close}>{t(uncertain ? '关闭' : '取消')}</button>
        <button className="wb-button primary" type="submit" disabled={!directory || !name.trim() || selecting || submitting || uncertain}><FolderPlus size={15} />{t(submitting ? '正在创建' : '添加')}</button>
      </footer>
    </form>
  </Modal>;
}
