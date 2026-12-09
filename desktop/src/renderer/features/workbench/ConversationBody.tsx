import { useMemo, useRef, useState, type ReactNode } from 'react';
import { Check, Copy } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import highlight from 'highlight.js/lib/core';
import python from 'highlight.js/lib/languages/python';
import javascript from 'highlight.js/lib/languages/javascript';
import typescript from 'highlight.js/lib/languages/typescript';
import json from 'highlight.js/lib/languages/json';
import bash from 'highlight.js/lib/languages/bash';
import css from 'highlight.js/lib/languages/css';
import xml from 'highlight.js/lib/languages/xml';
import './ConversationBody.css';

for (const [name, grammar] of Object.entries({ python, javascript, typescript, json, bash, css, xml })) {
  if (!highlight.getLanguage(name)) highlight.registerLanguage(name, grammar);
}

function CopyButton({ text, label }: { text: () => string; label: string }) {
  const { t } = useTranslation();
  const [result, setResult] = useState<'idle' | 'copied' | 'failed'>('idle');
  return <span className="conversation-copy"><button type="button" className="wb-icon" title={t(label)} aria-label={t(label)} onClick={() => {
    void (async () => { try { await navigator.clipboard.writeText(text()); setResult('copied'); } catch { setResult('failed'); } })();
  }} onBlur={() => setResult('idle')}>{result === 'copied' ? <Check size={14} /> : <Copy size={14} />}</button>
    <span role="status">{result === 'failed' ? t('复制失败') : result === 'copied' ? t('已复制') : ''}</span></span>;
}

function CodeBlock({ children }: { children?: ReactNode }) {
  const content = useRef<HTMLPreElement>(null);
  return <div className="conversation-code"><div className="conversation-code-toolbar"><CopyButton text={() => content.current?.textContent ?? ''} label="复制代码" /></div>
    <pre ref={content} tabIndex={0}>{children}</pre></div>;
}

function Code({ className, children }: { className?: string; children?: ReactNode }) {
  const text = typeof children === 'string' ? children : null;
  const language = className?.startsWith('language-') ? className.slice(9) : '';
  const html = useMemo(() => text !== null && text.length <= 100_000 && language && highlight.getLanguage(language)
    ? highlight.highlight(text, { language, ignoreIllegals: true }).value : null, [language, text]);
  return html === null ? <code className={className}>{children}</code> : <code className={className} dangerouslySetInnerHTML={{ __html: html }} />;
}

/** Markdown remains inert: no raw HTML, remote images, executable links or local-file access. */
export function ConversationBody({ text, markdown = false }: { text: string; markdown?: boolean }) {
  return <div className="conversation-body">
    {markdown ? <div className="conversation-markdown"><ReactMarkdown remarkPlugins={[remarkGfm]}
      urlTransform={(url) => /^https?:\/\//i.test(url) ? url : ''}
      components={{ pre: CodeBlock, code: Code,
        a: ({ href, children }) => <span className="conversation-link">{children}{href && <><code>{href}</code><CopyButton text={() => href} label="复制链接" /></>}</span>,
        img: ({ alt }) => <span>{alt}</span>,
        table: ({ children }) => <div className="conversation-table"><table>{children}</table></div>,
      }}>{text}</ReactMarkdown></div> : <pre className="conversation-plain" tabIndex={0}>{text}</pre>}
    <CopyButton text={() => text} label="复制正文" />
  </div>;
}
