import { useEffect, useRef, useState, type FormEvent } from 'react';
import { RefreshCw } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type {
  MemoryCandidateBridge, MemoryCandidateRequest, MemoryCandidateView, MemoryDraft, MemoryReviewAction,
} from '../../../shared/memoryCandidates';
import { Modal } from './Modal';
import './MemoryCandidateReview.css';

const emptyDraft: MemoryDraft = { title: '', content: '', applies_when: '' };
const labels = {
  succeeded: '成功', failed: '失败', cancelled: '已取消',
  not_run: '未运行', passed: '通过', inconclusive: '无法确认',
  add: '新经验', duplicate: '已有相同记忆', conflict: '与现有记忆冲突', closed: '已处理',
} as const;
const failures: Readonly<Record<string, string>> = {
  MEMORY_NOT_AVAILABLE: '工作区、任务或候选已不可用。请刷新后重试。',
  MEMORY_CONFLICT: '适用文件、工作区配置或相关记忆已变化，无法保存该候选。',
  MEMORY_INSTANCE_CHANGED: '后端已重启。请重新打开记忆候选。',
  INVALID_REQUEST: '请检查草稿和工作区相对路径。',
  SENSITIVE_MEMORY: '草稿包含疑似敏感信息。请移除后重试。',
};
const reviewNotices: Readonly<Record<MemoryReviewAction, string>> = {
  accept: '经验已保存。', replace: '经验已保存。', keep_both: '经验已保存。',
  reject: '候选已拒绝。', keep_existing: '已保留原记忆。', forget_both: '原记忆和候选已删除。',
};
type ReviewRequest = Extract<MemoryCandidateRequest, { operation: 'review' }>;

function DraftFields({ value, onChange, disabled }: {
  value: MemoryDraft; onChange: (value: MemoryDraft) => void; disabled: boolean;
}) {
  const { t } = useTranslation();
  return <fieldset className="wb-memory-fields" disabled={disabled}>
    <label>{t('标题')}<input required maxLength={256} value={value.title}
      onChange={(event) => onChange({ ...value, title: event.target.value })} /></label>
    <label>{t('经验')}<textarea required rows={3} maxLength={4096} value={value.content}
      onChange={(event) => onChange({ ...value, content: event.target.value })} /></label>
    <label>{t('适用条件')}<textarea rows={2} maxLength={1024} value={value.applies_when}
      onChange={(event) => onChange({ ...value, applies_when: event.target.value })} /></label>
  </fieldset>;
}

export function MemoryCandidateReview({ workspaceId, workspaceName, runId, bridge, onClose }: {
  workspaceId: string; workspaceName: string; runId?: string; bridge: MemoryCandidateBridge; onClose: () => void;
}) {
  const { t } = useTranslation();
  const [draft, setDraft] = useState(emptyDraft);
  const [paths, setPaths] = useState('');
  const [candidates, setCandidates] = useState<readonly MemoryCandidateView[] | null>(null);
  const [selected, setSelected] = useState<MemoryCandidateView | null>(null);
  const [edit, setEdit] = useState(emptyDraft);
  const [related, setRelated] = useState<MemoryDraft | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [retry, setRetry] = useState<ReviewRequest | null>(null);
  const [confirmForget, setConfirmForget] = useState(false);
  const mounted = useRef(false);
  const pending = useRef(false);

  const load = async () => {
    const result = await bridge.manageMemoryCandidates({ operation: 'list', workspaceId });
    if (!mounted.current) return;
    if (!result.ok || result.operation !== 'list') { setError('候选读取失败，请刷新后重试。'); return; }
    setCandidates(result.candidates);
    setSelected(null);
    setRelated(null);
  };

  useEffect(() => {
    mounted.current = true;
    let current = true;
    void bridge.manageMemoryCandidates({ operation: 'list', workspaceId }).then((result) => {
      if (!current) return;
      if (result.ok && result.operation === 'list') setCandidates(result.candidates);
      else setError('候选读取失败，请刷新后重试。');
    }).catch(() => { if (current) setError('候选读取失败，请刷新后重试。'); });
    return () => { current = false; mounted.current = false; };
  }, [workspaceId, bridge]);

  const perform = async (work: () => Promise<void>) => {
    if (pending.current) return;
    pending.current = true; setBusy(true); setError(''); setNotice('');
    try { await work(); }
    catch { if (mounted.current) setError('记忆服务暂不可用，请刷新后重试。'); }
    finally { pending.current = false; if (mounted.current) setBusy(false); }
  };

  const select = async (item: MemoryCandidateView) => {
    if (item.details === null) return;
    setSelected(item); setEdit(item.details); setRelated(null);
    if (!item.related) return;
    const [memoryId, revision] = item.related;
    const result = await bridge.manageMemoryCandidates({ operation: 'get', workspaceId, memoryId, revision });
    if (!mounted.current) return;
    if (result.ok && result.operation === 'get') setRelated(result.details);
    else setError('关联记忆已不可用。请刷新或拒绝此候选。');
  };

  const propose = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!runId) return;
    const sourcePaths = paths.split(/\r?\n/).map((path) => path.trim()).filter(Boolean);
    if (!sourcePaths.length || sourcePaths.length > 8) { setError('请输入一到八个工作区相对路径。'); return; }
    void perform(async () => {
      const result = await bridge.manageMemoryCandidates({ operation: 'propose', workspaceId, runId, sourcePaths, details: draft });
      if (!mounted.current) return;
      if (!result.ok) {
        setError(result.uncertain ? '候选提交结果待核实。请刷新，或重试相同草稿。'
          : (failures[result.code] ?? '候选提交失败，请重试。'));
        return;
      }
      if (result.operation !== 'propose') return;
      await load();
      if (!mounted.current) return;
      if (result.candidate.details !== null) {
        await select(result.candidate);
        if (mounted.current) setNotice('候选已提出，等待确认。');
      } else setNotice('这个任务的候选已处理。');
    });
  };

  const review = (action: MemoryReviewAction) => {
    if (!selected) return;
    const save = action === 'accept' || action === 'replace' || action === 'keep_both';
    const request = retry ?? { operation: 'review', workspaceId, candidateId: selected.id, action,
      requestId: crypto.randomUUID(), ...(save ? { edited: edit } : {}) };
    void perform(async () => {
      try {
        const result = await bridge.manageMemoryCandidates(request);
        if (!mounted.current) return;
        if (!result.ok) {
          setRetry(result.uncertain ? request : null);
          setError(result.uncertain ? '审查结果待核实，请重试原操作。'
            : (failures[result.code] ?? '候选确认失败，请重试。'));
          return;
        }
        setRetry(null);
        setCandidates((current) => current?.filter((item) => item.id !== selected.id) ?? null);
        setSelected(null);
        setRelated(null);
        setNotice(reviewNotices[request.action]);
      } catch {
        if (mounted.current) { setRetry(request); setError('审查结果待核实，请重试原操作。'); }
      }
    });
  };

  const blocked = busy || retry !== null || confirmForget;
  const canSave = !!selected?.sourcePaths.length && edit.title.trim() !== '' && edit.content.trim() !== ''
    && (selected.related === null || related !== null);
  return <Modal className="wb-memory-modal" title={`${t('记忆候选')} · ${workspaceName}`} onClose={() => { if (!busy) onClose(); }}>
    <div className="wb-memory-review" aria-busy={busy}>
      {runId && <details open={candidates !== null && !selected && !notice}>
        <summary>{t('提出任务经验')}<code>{runId}</code></summary>
        <form className="wb-dialog-form" onSubmit={propose}>
          <DraftFields value={draft} onChange={setDraft} disabled={blocked} />
          <label>{t('适用文件，每行一个工作区相对路径')}
            <textarea required rows={2} maxLength={1928} disabled={blocked} value={paths} onChange={(event) => setPaths(event.target.value)} />
          </label>
          <button type="submit" className="wb-button" disabled={blocked}>{t('提出候选')}</button>
        </form>
      </details>}
      <section aria-label={t('待确认候选')}>
        <div className="wb-memory-heading"><h3>{t('待确认候选')}</h3>
          <button type="button" className="wb-icon small" aria-label={t('刷新')} title={t('刷新')}
            disabled={blocked} onClick={() => void perform(load)}><RefreshCw size={15} /></button>
        </div>
        {candidates === null ? (!error && <p role="status">{t('正在读取候选…')}</p>)
          : candidates.length === 0 ? <p>{t('暂无待确认的候选。')}</p>
          : <ul className="wb-memory-list">{candidates.map((item) => <li key={item.id}>
            <button type="button" disabled={blocked} aria-pressed={selected?.id === item.id}
              onClick={() => void perform(() => select(item))}>
              <span>{item.details?.title}</span><small>{t(labels[item.review])}</small>
            </button>
          </li>)}</ul>}
      </section>
      {selected && <section className="wb-memory-detail" aria-label={t('审查记忆候选')}>
        <dl>
          <dt>{t('来源任务')}</dt><dd><code>{selected.source.runId}</code> · {t(labels[selected.source.status])}</dd>
          <dt>{t('验收状态')}</dt><dd>{t(labels[selected.source.validationStatus])}</dd>
          <dt>{t('正式结果')}</dt><dd><code>{selected.source.resultMessageId}</code></dd>
          <dt>{t('经验依据')}</dt><dd>{t('用户陈述')}</dd>
          <dt>{t('适用文件')}</dt><dd>{selected.sourcePaths.map((path) => <code key={path}>{path}</code>)}</dd>
        </dl>
        {related && <div className="wb-memory-existing"><h4>{t('现有记忆')} · v{selected.related?.[1]}</h4>
          <strong>{related.title}</strong><p>{related.content}</p>{related.applies_when && <p>{related.applies_when}</p>}
        </div>}
        {selected.review !== 'duplicate' && <DraftFields value={edit} onChange={setEdit} disabled={blocked} />}
        <div className="wb-memory-actions">
          {retry ? <button type="button" className="wb-button primary" disabled={busy}
            onClick={() => review(retry.action)}>{t('重试原操作')}</button> : confirmForget ? <>
            <p>{t('确认后将拒绝此候选，并删除原记忆及其修订。')}</p>
            <button type="button" className="wb-button" onClick={() => setConfirmForget(false)}>{t('取消')}</button>
            <button type="button" className="wb-button" onClick={() => {
              setConfirmForget(false);
              review('forget_both');
            }}>{t('确认忘记两条')}</button>
          </> : <>
            <button type="button" className="wb-button" disabled={busy} onClick={() => review('reject')}>{t('拒绝候选')}</button>
            {selected.related && <button type="button" className="wb-button" disabled={busy || related === null}
              onClick={() => review('keep_existing')}>{t('保留原记忆')}</button>}
            {related && <button type="button" className="wb-button" disabled={busy}
              onClick={() => setConfirmForget(true)}>{t('忘记两条')}</button>}
            {selected.review === 'conflict' && <button type="button" className="wb-button" disabled={busy || !canSave}
              onClick={() => review('keep_both')}>{t('保留两条')}</button>}
            {selected.review !== 'duplicate' && <button type="button" className="wb-button primary" disabled={busy || !canSave}
              onClick={() => review(selected.review === 'conflict' ? 'replace' : 'accept')}>
              {t(selected.review === 'conflict' ? '保存为新修订' : '接受候选')}
            </button>}
          </>}
        </div>
      </section>}
      {error && <p className="wb-error" role="alert">{t(error)}</p>}
      {notice && <p className="wb-memory-notice" role="status">{t(notice)}</p>}
    </div>
  </Modal>;
}
