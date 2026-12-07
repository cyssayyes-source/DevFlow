import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ArrowLeft, Check, Copy, ExternalLink, FileCode2, Play, X } from 'lucide-react';
import highlight from 'highlight.js/lib/core';
import typescript from 'highlight.js/lib/languages/typescript';
import javascript from 'highlight.js/lib/languages/javascript';
import css from 'highlight.js/lib/languages/css';
import json from 'highlight.js/lib/languages/json';
import xml from 'highlight.js/lib/languages/xml';
import markdown from 'highlight.js/lib/languages/markdown';
import python from 'highlight.js/lib/languages/python';
import bash from 'highlight.js/lib/languages/bash';
import type { FileArtifact } from './types';
import './ResourcesPanel.css';

for (const [name, language] of Object.entries({ typescript, javascript, css, json, xml, markdown, python, bash })) {
  if (!highlight.getLanguage(name)) highlight.registerLanguage(name, language);
}

export interface ResourcesPanelProps {
  files: FileArtifact[];
  preview: boolean;
  selectedFile: FileArtifact | null;
  onSelectFile: (file: FileArtifact | null) => void;
  onClose: () => void;
}

type CopyStatus = 'idle' | 'copying' | 'copied' | 'error';

function filename(path: string) {
  return path.split(/[\\/]/).at(-1) || path;
}

export function ResourcesPanel({ files, preview, selectedFile, onSelectFile, onClose }: ResourcesPanelProps) {
  const { t } = useTranslation();
  const sectionId = useId();
  const copyRequest = useRef(0);
  const [copyStatus, setCopyStatus] = useState<CopyStatus>('idle');
  const highlighted = useMemo(() => {
    if (!selectedFile || selectedFile.content.length > 100_000 || !highlight.getLanguage(selectedFile.language)) return null;
    try {
      return highlight.highlight(selectedFile.content, { language: selectedFile.language, ignoreIllegals: true }).value;
    } catch {
      return null;
    }
  }, [selectedFile]);
  const lineNumbers = useMemo(() => selectedFile
    ? selectedFile.content.split(/\r\n|\r|\n/).map((_, index) => index + 1)
    : [], [selectedFile]);

  useEffect(() => {
    setCopyStatus('idle');
    return () => { copyRequest.current += 1; };
  }, [selectedFile?.id, selectedFile?.content]);

  useEffect(() => {
    if (copyStatus !== 'copied') return;
    const timer = window.setTimeout(() => setCopyStatus('idle'), 1800);
    return () => window.clearTimeout(timer);
  }, [copyStatus]);

  const copyCode = async () => {
    if (!selectedFile || copyStatus === 'copying') return;
    const request = ++copyRequest.current;
    setCopyStatus('copying');
    try {
      await navigator.clipboard.writeText(selectedFile.content);
      if (copyRequest.current === request) setCopyStatus('copied');
    } catch {
      if (copyRequest.current === request) setCopyStatus('error');
    }
  };

  const copyLabel = t(copyStatus === 'copied' ? '代码已复制' : copyStatus === 'copying' ? '正在复制代码' : '复制代码');

  return (
    <aside className="resources-panel" aria-label={t(selectedFile ? '文件查看器' : '资源')}>
      <header className="resources-panel-header">
        {selectedFile && (
          <button className="resources-icon-button" type="button" onClick={() => onSelectFile(null)} aria-label={t('返回文件列表')} title={t('返回文件列表')}>
            <ArrowLeft aria-hidden="true" size={16} />
          </button>
        )}
        <h2 title={selectedFile ? filename(selectedFile.path) : undefined}>
          {selectedFile ? filename(selectedFile.path) : t('资源')}
        </h2>
        {selectedFile && (
          <button className="resources-icon-button" type="button" onClick={() => void copyCode()} disabled={copyStatus === 'copying'} aria-label={copyLabel} title={copyLabel}>
            {copyStatus === 'copied' ? <Check aria-hidden="true" size={16} /> : <Copy aria-hidden="true" size={16} />}
          </button>
        )}
        <button className="resources-icon-button" type="button" onClick={onClose} aria-label={t('关闭资源面板')} title={t('关闭资源面板')}>
          <X aria-hidden="true" size={16} />
        </button>
      </header>

      {selectedFile ? (
        <>
          <p className="resources-file-path" title={selectedFile.path}>{selectedFile.path}</p>
          <div className="resources-code-scroll" tabIndex={0} role="region" aria-label={t('{{name}} 源代码', { name: filename(selectedFile.path) })} key={selectedFile.id}>
            <div className="resources-code-grid">
              <pre className="resources-line-numbers" aria-hidden="true">{lineNumbers.join('\n')}</pre>
              <pre className="resources-code">
                {highlighted === null
                  ? <code>{selectedFile.content}</code>
                  : <code dangerouslySetInnerHTML={{ __html: highlighted }} />}
              </pre>
            </div>
          </div>
          <footer className="resources-file-footer">
            <span className="resources-copy-status" role="status">
              {copyStatus === 'error' ? t('复制失败，请手动选择代码') : copyStatus === 'copied' ? t('代码已复制') : selectedFile.language || 'text'}
            </span>
            <span className="resources-line-count">{t('{{count}} 行', { count: lineNumbers.length })}</span>
          </footer>
        </>
      ) : (
        <div className="resources-list-scroll">
          <section className="resources-section" aria-labelledby={`${sectionId}-artifacts`}>
            <h3 id={`${sectionId}-artifacts`}>{t('产物')}</h3>
            {preview ? <a className="resources-list-item resources-preview-link" href="/?view=splash" target="_blank" rel="noopener noreferrer" aria-label={t('启动动画，在新标签页打开')}>
              <Play size={16} aria-hidden="true" />
              <span>{t('启动动画')}</span>
              <ExternalLink size={13} aria-hidden="true" />
            </a> : <p className="resources-empty">{t('暂无产物')}</p>}
          </section>
          <section className="resources-section" aria-labelledby={`${sectionId}-sources`}>
            <h3 id={`${sectionId}-sources`}>{t('源文件')}</h3>
            {files.length ? (
              <ul className="resources-file-list">
                {files.map((file) => (
                  <li key={file.id}>
                    <button className="resources-list-item" type="button" onClick={() => onSelectFile(file)} title={file.path} aria-label={t('查看 {{path}}', { path: file.path })}>
                      <FileCode2 size={16} aria-hidden="true" />
                      <span className="resources-file-summary">
                        <span className="resources-file-name">{filename(file.path)}</span>
                        <span className="resources-list-path">{file.path}</span>
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            ) : <p className="resources-empty">{t('暂无源文件')}</p>}
          </section>
        </div>
      )}
    </aside>
  );
}
