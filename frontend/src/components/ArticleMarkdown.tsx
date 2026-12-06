import { useMemo } from 'react';
import Markdown from 'react-markdown';
import type { Element, ElementContent, Root } from 'hast';
import { assetUrl } from '@/lib/api';
import { CLOSE, OPEN, markQuotes, splitMarkedSegments } from '@/lib/highlight';
import { cn } from '@/lib/utils';

export { markQuotes } from '@/lib/highlight';

/** 先解析 Markdown 后标记可见原句，标记不会进入链接地址或破坏原有加粗。 */
function segments(text: string, quotes: string[]) {
  return splitMarkedSegments(markQuotes(text, quotes)).map(s => ({
    marked: s.marked, text: s.marked ? s.text.slice(OPEN.length, -CLOSE.length) : s.text,
  }));
}

export function HighlightedText({text, quotes}: {text: string; quotes: string[]}) {
  if (!quotes.length) return text;
  return segments(text, quotes).map((s, i) => s.marked ? <mark key={i} title="审校标记的原句">{s.text}</mark> : s.text);
}

/** 一段可见文本可跨多个内联节点。先定位整段命中范围，再按原节点边界切回去。 */
function highlightBlock(block: Element, quotes: string[]) {
  const leaves: string[] = [];
  function collect(el: Element) {
    for (const child of el.children) {
      if (child.type === 'text') leaves.push(child.value);
      if (child.type === 'element') collect(child);
    }
  }
  collect(block);
  const runs = segments(leaves.join(''), quotes);
  let i = 0, offset = 0;
  function decorate(el: Element) {
    el.children = el.children.flatMap((child): ElementContent[] => {
      if (child.type === 'element') decorate(child);
      if (child.type !== 'text') return [child];
      const result: ElementContent[] = [];
      let consumed = 0;
      while (consumed < child.value.length && i < runs.length) {
        const run = runs[i], count = Math.min(child.value.length - consumed, run.text.length - offset);
        const text = {type: 'text' as const, value: child.value.slice(consumed, consumed + count)};
        result.push(run.marked ? {type:'element', tagName:'mark', properties:{title:'审校标记的原句'}, children:[text]} : text);
        consumed += count; offset += count;
        if (offset === run.text.length) { i++; offset = 0; }
      }
      return result;
    });
  }
  if (runs.some(s => s.marked)) decorate(block);
}

/**
 * `baseUrl` 用来把正文里 `/api/assets/xxx.png` 这种相对路径拼成可访问地址。
 * 后端插图以 `/api/assets/` 开头，不拼配置的后端地址就会裂图。
 */
export function ArticleMarkdown({markdown, quotes = [], className, baseUrl = ''}: {markdown: string; quotes?: string[]; className?: string; baseUrl?: string}) {
  const plugins = useMemo(() => quotes.length ? [() => (root: Root) => {
    function walk(parent: Root | Element) {
      for (const el of parent.children) {
        if (el.type !== 'element') continue;
        if (/^(p|h[1-6]|li|pre)$/.test(el.tagName)) highlightBlock(el, quotes);
        else walk(el);
      }
    }
    walk(root);
  }] : [], [quotes]);
  const components = useMemo(() => ({
    // 插图：圆角边框 + 居中 + 斜体图注（紧跟在图片后的 em 会被 FigCaption 样式接管）
    img: ({src, alt}: {src?: string; alt?: string}) => (
      <img className="output-figure" src={assetUrl(baseUrl, src ?? '')} alt={alt ?? ''} loading="lazy" />
    ),
  }), [baseUrl]);
  return (
    <div className={cn('output-markdown', className)}>
      <Markdown rehypePlugins={plugins} components={components}>{markdown}</Markdown>
    </div>
  );
}
