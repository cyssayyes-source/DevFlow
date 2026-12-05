import highlight from 'highlight.js/lib/core';
import c from 'highlight.js/lib/languages/c';
import cpp from 'highlight.js/lib/languages/cpp';
import java from 'highlight.js/lib/languages/java';
import go from 'highlight.js/lib/languages/go';
import python from 'highlight.js/lib/languages/python';
import typescript from 'highlight.js/lib/languages/typescript';
import rust from 'highlight.js/lib/languages/rust';
import { CONFIG } from './config';

highlight.registerLanguage('c', c);
highlight.registerLanguage('cpp', cpp);
highlight.registerLanguage('java', java);
highlight.registerLanguage('go', go);
highlight.registerLanguage('python', python);
highlight.registerLanguage('typescript', typescript);
highlight.registerLanguage('rust', rust);

export const LANGUAGES = [
  {
    id: 'c',
    name: 'C',
    source: '/* collect changes */ int count_changes(const int *changes, int length) { int total = 0; for (int i = 0; i < length; ++i) { total += changes[i] != 0; } return total; }',
  },
  {
    id: 'cpp',
    name: 'C++',
    source: 'template <typename T> constexpr T clamp(T value, T lower, T upper) { return value < lower ? lower : value > upper ? upper : value; }',
  },
  {
    id: 'java',
    name: 'Java',
    source: 'final class Context { static String resolve(String source) { String result = source.strip(); return result.isEmpty() ? "DevFlow" : result; } }',
  },
  {
    id: 'go',
    name: 'Go',
    source: 'package main; import "fmt"; func main() { context := "DevFlow"; tasks := []string{"parse", "plan", "apply"}; for _, task := range tasks { fmt.Println(context, task) } }',
  },
  {
    id: 'python',
    name: 'Python',
    source: 'from pathlib import Path; source = Path("agent.py").read_text(encoding="utf-8"); lines = source.splitlines(); context = [line.strip() for line in lines if line.strip()]',
  },
  {
    id: 'typescript',
    name: 'TypeScript',
    source: 'type Change = { path: string; content: string }; async function resolveContext(changes: readonly Change[]): Promise<string[]> { return Promise.all(changes.map(async ({ path, content }) => `${path}: ${content}`)); }',
  },
  {
    id: 'rust',
    name: 'Rust',
    source: 'fn apply_diff(source: &str, patch: &str) -> String { let mut result = String::from(source); if !patch.is_empty() { result.push_str(patch); } result }',
  },
] as const;

export interface CodeGlyph {
  character: string;
  color: string;
}

function tokenColor(element: Element, inherited: string): string {
  const classes = element.classList;
  if (classes.contains('hljs-comment')) return CONFIG.colors.comment;
  if (classes.contains('hljs-string') || classes.contains('hljs-regexp')) return CONFIG.colors.string;
  if (classes.contains('hljs-title') || classes.contains('hljs-function')) return CONFIG.colors.function;
  if (['hljs-keyword', 'hljs-type', 'hljs-built_in', 'hljs-literal', 'hljs-number'].some((name) => classes.contains(name))) {
    return CONFIG.colors.keyword;
  }
  return inherited;
}

export function codeGlyphs(source: string, language: string): CodeGlyph[] {
  if (!highlight.getLanguage(language)) {
    return Array.from(source, (character) => ({ character, color: CONFIG.colors.variable }));
  }

  const html = highlight.highlight(source, { language, ignoreIllegals: true }).value;
  const document = new DOMParser().parseFromString(html, 'text/html');
  const glyphs: CodeGlyph[] = [];

  // Read text nodes in order so escaped punctuation and every space survive highlighting.
  const visit = (node: Node, color: string): void => {
    if (node.nodeType === Node.TEXT_NODE) {
      for (const character of node.textContent ?? '') glyphs.push({ character, color });
      return;
    }
    const nextColor = node.nodeType === Node.ELEMENT_NODE ? tokenColor(node as Element, color) : color;
    for (const child of node.childNodes) visit(child, nextColor);
  };

  visit(document.body, CONFIG.colors.variable);
  return glyphs;
}
